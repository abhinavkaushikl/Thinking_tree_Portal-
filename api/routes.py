"""
API Routes — each endpoint = one step in the agent flow.

THE FLOW (as HTTP calls):
─────────────────────────────────────────────────────────────
Step  Endpoint              What happens
─────────────────────────────────────────────────────────────
1.    POST /sessions         Create session → get session_id
2.    POST /sessions/{id}/topic    Send topic → get clarifying questions
3.    POST /sessions/{id}/clarify  Send answers + level → get confirmed level
4.    POST /sessions/{id}/generate Wait → get full course structure
5.    POST /sessions/{id}/drill-down  Send section → get detailed content
─────────────────────────────────────────────────────────────

Each call:
1. Loads session from Redis
2. Validates the step (can't skip ahead)
3. Runs the agent node (async LLM call)
4. Saves updated state to Redis
5. Returns response
"""

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from agents.graph import AgentOrchestrator
from services.generation_service import GenerationService
from services.prompt_validator import prompt_validator
from api.dependencies import (
    get_cache,
    get_generation_service,
    get_orchestrator,
    get_session_service,
    get_explanation_service,
    get_transcription_service,
    get_learning_memory_service,
)
from api.guards import current_user, require_user
from services.auth.repository import UserRow
from services.learning_memory_service import LearningMemoryService
from models.schemas import (
    ExplainTermResponse,
    TermMarker,
    SessionSummaryResponse,
    QuestionnaireRequest,
    QuestionnaireResponse,
    TermsResponse,
    TermTreeNode,
    TermTreeResponse,
    TrailStep,
    ClarifyRequest,
    ClarifyResponse,
    CourseResponse,
    DrillDownRequest,
    HealthResponse,
    SessionResponse,
    TopicRequest,
    ExplainSelectionRequest,
    ExplainSelectionResponse,
    ExplanationPayload,
    TranscribeResponse,
    LearningSummaryResponse,
    LearningSessionSummary,
    LearningRecommendation,
)
from services.cache_service import CacheService
from services.explanation import (
    ExplanationError,
    ExplanationService,
    SelectionTooLongError,
    SelectionTooShortError,
)
from services.session_service import SessionService
from services.transcription_service import (
    AudioTooLargeError,
    EmptyAudioError,
    TranscriptionError,
    TranscriptionService,
)
from utils.config_loader import load_config
from utils.logger import get_logger

# Recorded on every generation row so a response stays attributable to the
# model that produced it after the config has moved on.
logger = get_logger(__name__)

MODEL_NAME = load_config()["llm"]["model"]

router = APIRouter(prefix="/api/v1")


@router.get("/health", response_model=HealthResponse)
async def health_check(cache: CacheService = Depends(get_cache)):
    """Health check — verifies Redis is connected."""
    config = load_config()
    redis_ok = await cache.ping()
    return HealthResponse(
        status="healthy" if redis_ok else "degraded",
        redis=redis_ok,
        version=config["app"]["version"],
    )


@router.post("/sessions", response_model=SessionResponse)
async def create_session(
    session_svc: SessionService = Depends(get_session_service),
    user: UserRow | None = Depends(current_user),
):
    """
    Step 0: Create a new learning session.
    Returns a session_id that the client uses for all subsequent calls.
    """
    session_id, _ = await session_svc.create(owner_id=str(user.id) if user else None)
    return SessionResponse(
        session_id=session_id,
        step="topic",
        message="Session created. Send your topic to get started.",
    )


@router.post("/sessions/{session_id}/topic", response_model=ClarifyResponse)
async def submit_topic(
    session_id: str,
    request: TopicRequest,
    session_svc: SessionService = Depends(get_session_service),
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
    user: UserRow | None = Depends(current_user),
):
    """
    Step 1: User sends a topic.
    Agent asks clarifying questions via LLM.
    Returns questions + available levels for the client to display.
    """
    state = await session_svc.get(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found")
    _check_session_owner(state, user)
    if state["step"] != "topic":
        raise HTTPException(
            status_code=400,
            detail=f"Invalid step. Current step: {state['step']}, expected: topic",
        )

    # Sanitize BEFORE the topic reaches the first LLM call. Kept in a service
    # rather than the route so every future entry point gets the same
    # treatment, and so a direct POST cannot bypass it the way a UI check can.
    validation = prompt_validator.validate(request.topic)
    if not validation.ok:
        raise HTTPException(
            status_code=422,
            detail=f"Could not read a topic from that input. {validation.reason}",
        )
    if validation.was_modified:
        logger.info(
            "Topic sanitized for session %s: %s",
            session_id,
            ", ".join(validation.changes),
        )

    result = await orchestrator.handle_topic(state, validation.cleaned)
    if result.get("error"):
        raise HTTPException(status_code=502, detail=result["error"])

    await session_svc.update(session_id, result)

    config = load_config()
    levels = [
        {"value": k, **v} for k, v in config["levels"].items()
    ]

    return ClarifyResponse(
        session_id=session_id,
        step="clarify",
        topic=request.topic,
        questions=result["clarification_questions"],
        available_levels=levels,
    )


@router.post("/sessions/{session_id}/clarify", response_model=CourseResponse)
async def submit_clarification(
    session_id: str,
    request: ClarifyRequest,
    session_svc: SessionService = Depends(get_session_service),
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
    generations: GenerationService = Depends(get_generation_service),
    memory: LearningMemoryService = Depends(get_learning_memory_service),
    user: UserRow | None = Depends(current_user),
):
    """
    Step 2: User sends clarification answers + level selection.
    Agent assesses level via LLM, then generates full course.
    Returns the complete course structure.
    """
    state = await session_svc.get(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found")
    _check_session_owner(state, user)
    if state["step"] != "clarify":
        raise HTTPException(
            status_code=400,
            detail=f"Invalid step. Current step: {state['step']}, expected: clarify",
        )

    state = await orchestrator.handle_clarify(
        state, request.answers, request.level.value
    )
    if state.get("error"):
        raise HTTPException(status_code=502, detail=state["error"])

    state = await orchestrator.handle_generate(state)
    if state.get("error"):
        raise HTTPException(status_code=502, detail=state["error"])

    # The ROOT generation of this session's exploration tree: no parent, so the
    # trigger assigns depth 0. Recording it is what makes the NLP service fire —
    # nothing here talks to that service directly.
    generation_id = await generations.record(
        session_id,
        state["topic"],
        state["course_output"],
        model=MODEL_NAME,
        prompt_version=f"course@{state['level']}",
        metadata={"level": state["level"], "step": "course"},
        owner_id=str(user.id) if user else None,
    )
    if generation_id:
        state = {**state, "current_generation_id": generation_id}
        # Terminology is persisted but NOT returned here — the first page
        # renders the course alone. The frontend fetches markers separately,
        # so a slow or failed term write never delays the reading content.
        await generations.record_terms(
            generation_id, _pending_terms(state)
        )
        if user:
            await memory.record_generation(
                owner_id=str(user.id), session_id=session_id, generation_id=generation_id,
                topic=state["topic"], query=state["topic"],
                terms=[t.term for t in _pending_terms(state)], event_type="COURSE_GENERATED",
            )
    state = {**state, "pending_terms": []}

    await session_svc.update(session_id, state)

    return CourseResponse(
        session_id=session_id,
        step="course",
        topic=state["topic"],
        level=state["level"],
        content=state["course_output"],
    )


@router.post("/sessions/{session_id}/drill-down", response_model=CourseResponse)
async def drill_down_section(
    session_id: str,
    request: DrillDownRequest,
    session_svc: SessionService = Depends(get_session_service),
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
    generations: GenerationService = Depends(get_generation_service),
    memory: LearningMemoryService = Depends(get_learning_memory_service),
    user: UserRow | None = Depends(current_user),
):
    """
    Step 3+: User drills into a specific section.
    Can be called multiple times — each time expands a different section.
    """
    state = await session_svc.get(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found")
    _check_session_owner(state, user)
    if state["step"] not in ("course", "drill_down"):
        raise HTTPException(
            status_code=400,
            detail=f"Generate a course first. Current step: {state['step']}",
        )

    result = await orchestrator.handle_drill_down(state, request.section)
    if result.get("error"):
        raise HTTPException(status_code=502, detail=result["error"])

    # A CHILD generation. The parent is whichever generation the user was
    # looking at, so repeated drill-downs build a tree rather than a flat list.
    # The client may name the parent explicitly — needed for drilling into two
    # sections of the same course, which should produce siblings, not a chain.
    parent_id = (
        getattr(request, "parent_generation_id", None)
        or state.get("current_generation_id")
    )
    generation_id = await generations.record(
        session_id,
        request.section,
        result["course_output"],
        model=MODEL_NAME,
        prompt_version=f"drill_down@{state.get('level', 'beginner')}",
        parent_generation_id=parent_id,
        metadata={"section": request.section, "step": "drill_down"},
        owner_id=str(user.id) if user else None,
    )
    if generation_id:
        result = {**result, "current_generation_id": generation_id}
        # Same as the course path: persisted, never returned to the page.
        await generations.record_terms(generation_id, _pending_terms(result))
        if user:
            await memory.record_generation(
                owner_id=str(user.id), session_id=session_id, generation_id=generation_id,
                topic=state.get("topic", ""), query=request.section,
                terms=[t.term for t in _pending_terms(result)], event_type="DRILL_DOWN",
            )
    result = {**result, "pending_terms": []}

    await session_svc.update(session_id, result)

    return CourseResponse(
        session_id=session_id,
        step="drill_down",
        topic=state["topic"],
        level=state["level"],
        content=result["course_output"],
    )


@router.get("/sessions/{session_id}", response_model=CourseResponse)
async def get_session(
    session_id: str,
    session_svc: SessionService = Depends(get_session_service),
    user: UserRow | None = Depends(current_user),
):
    """Get current session state."""
    state = await session_svc.get(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found")
    _check_session_owner(state, user)
    return CourseResponse(
        session_id=session_id,
        step=state["step"],
        topic=state.get("topic", ""),
        level=state.get("level", ""),
        content=state.get("course_output", ""),
        error=state.get("error", ""),
    )


# =============================================================================
#  Terminology endpoints
# =============================================================================


def _pending_terms(state) -> list:
    """Rehydrate parsed terms from agent state for persistence."""
    from services.term_parser import TermMetadata

    return [TermMetadata(**t) for t in (state.get("pending_terms") or [])]


def _check_session_owner(state: dict, user: UserRow | None) -> None:
    owner_id = state.get("owner_id")
    if owner_id is None:
        return
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in to continue.")
    if str(owner_id) != str(user.id):
        raise HTTPException(status_code=404, detail="Session not found")


@router.get(
    "/sessions/{session_id}/terms",
    response_model=TermsResponse,
    summary="Terms available in the current response (markers only)",
)
async def get_terms(
    session_id: str,
    session_svc: SessionService = Depends(get_session_service),
    generations: GenerationService = Depends(get_generation_service),
    user: UserRow | None = Depends(current_user),
):
    """
    Markers for the current response — term, difficulty and position, nothing
    more. No definitions are returned: the reading page must stay clean, and
    withholding them here makes rendering one inline impossible by construction.

    Returns an empty list rather than an error when nothing was prepared, so a
    terminology failure never surfaces as a broken page.
    """
    state = await session_svc.get(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found")
    _check_session_owner(state, user)

    rows = await generations.get_terms(session_id)
    return TermsResponse(
        generation_id=state.get("current_generation_id"),
        count=len(rows),
        terms=[TermMarker(**r) for r in rows],
    )


@router.post(
    "/sessions/{session_id}/terms/{term}/explain",
    response_model=ExplainTermResponse,
    summary="Second agent — contextual explanation, and the terms inside it",
)
async def explain_term_endpoint(
    session_id: str,
    term: str,
    term_id: str | None = None,
    session_svc: SessionService = Depends(get_session_service),
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
    generations: GenerationService = Depends(get_generation_service),
    user: UserRow | None = Depends(current_user),
):
    """
    Runs ONLY when a reader asks. Never during page generation.

    Returns the explanation AND the terms found inside it, so the panel is
    itself explorable — the recursion.

    `term_id` identifies exactly WHICH node was clicked. Every marker this API
    returns carries its own id, so the client always has it. It is the
    difference between "explain the thing I clicked" and "explain something
    with this name somewhere in the session" — the same word can legitimately
    exist at several places in the tree, and resolving by name alone picks an
    arbitrary one.

    Three guards keep the tree finite and cheap, all in services/term_tree:
    a term already known shallower is linked rather than regenerated, a term in
    the reader's own ancestry is suppressed, and the depth is capped.
    """
    from services.term_tree import _key, at_ceiling, resolve

    state = await session_svc.get(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found")
    _check_session_owner(state, user)

    # Resolve which node was clicked. The id is exact; the name is a fallback
    # for callers that do not have one yet.
    record = None
    if term_id:
        record = await generations.get_term_by_id(term_id)
    if record is None:
        record = await generations.get_term_context(session_id, term)
    if record is None:
        raise HTTPException(
            status_code=404, detail=f"'{term}' was not prepared for this response"
        )
    if str(record.get("session_id")) != session_id:
        raise HTTPException(status_code=404, detail="Term not found")

    term_id = str(record["term_id"])
    depth = int(record.get("depth") or 0)
    ancestors = await generations.ancestry(term_id)
    trail = [TrailStep(term_id=a.term_id, term=a.term, depth=a.depth) for a in ancestors]

    async def offer(explanation: str) -> list[TermMarker]:
        """Terms to make clickable inside this explanation.

        Its own children, PLUS every page-level term in the session.

        The page-level ones are the "shallowest home wins" links, and they are
        included here rather than stored as child rows because storing them
        would be the duplication the rule exists to prevent. The frontend
        matcher only marks words that actually appear in the text, so shipping
        the whole page vocabulary costs nothing and — unlike computing the
        links once at generation time — survives the cached path too.
        """
        own = await generations.get_children(term_id)
        seen = {_key(c["term"]) for c in own} | {_key(a.term) for a in ancestors}
        for page_term in await generations.get_terms(session_id):
            if _key(page_term["term"]) not in seen:
                own.append(page_term)
        return [TermMarker(**c) for c in own]

    # A stored explanation short-circuits the LLM entirely; its children are
    # already persisted, so the whole subtree is free on revisit.
    if record.get("explanation"):
        return ExplainTermResponse(
            term_id=term_id,
            term=record["term"],
            explanation=record["explanation"],
            cached=True,
            depth=depth,
            at_ceiling=at_ceiling(depth),
            trail=trail,
            terms=await offer(record["explanation"]),
        )

    try:
        explanation, found = await orchestrator.handle_explain_term(
            term=record["term"],
            topic=record.get("user_query") or state.get("topic", ""),
            level=state.get("level", "beginner"),
            context=record.get("context") or "",
            definition=record.get("definition") or "",
            relevance=record.get("relevance") or "",
            trail=[a.term for a in ancestors[:-1]],
        )
    except Exception as e:
        # 502, not 500: the failure is upstream, and the panel shows a retry
        # rather than the reader losing their page.
        logger.error("Term explanation failed for %r: %s", term, e)
        raise HTTPException(
            status_code=502, detail="Could not explain this term right now"
        ) from e

    await generations.save_explanation(term_id, explanation)

    # --- the recursion, guarded ---
    if found and not at_ceiling(depth):
        decision = resolve(
            [t.term for t in found],
            ancestry=ancestors,
            known=await generations.session_term_index(session_id),
            current_depth=depth,
        )
        # Only genuinely-new terms become rows. A term that already lives
        # shallower is offered by `offer()` instead, pointing at the node that
        # already exists — no duplicate row, no second LLM call, ever.
        await generations.record_child_terms(
            str(record["generation_id"]),
            term_id,
            [t for t in found if t.term in decision.create],
        )

    return ExplainTermResponse(
        term_id=term_id,
        term=record["term"],
        explanation=explanation,
        depth=depth,
        at_ceiling=at_ceiling(depth),
        trail=trail,
        terms=await offer(explanation) if not at_ceiling(depth) else [],
    )


@router.get(
    "/sessions/{session_id}/term-tree",
    response_model=TermTreeResponse,
    summary="The reader's exploration map — every term they opened, as a tree",
)
async def get_term_tree(
    session_id: str,
    session_svc: SessionService = Depends(get_session_service),
    generations: GenerationService = Depends(get_generation_service),
    user: UserRow | None = Depends(current_user),
):
    """
    Powers tree mode.

    Returns PAGES and the terms the reader engaged with, as one connected
    tree. Pages are the spine, so a term opened on page 3 sits under page 3 —
    the map shows where you were standing when you clicked, which is the whole
    point of drawing it.
    """
    state = await session_svc.get(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found")
    _check_session_owner(state, user)

    nodes = await generations.term_tree(session_id)
    return TermTreeResponse(
        topic=state.get("topic", ""),
        count=len(nodes),
        nodes=[TermTreeNode(**n) for n in nodes],
    )


@router.post(
    "/sessions/{session_id}/summary",
    response_model=SessionSummaryResponse,
    summary="Recap what the reader explored this session",
)
async def summarize_session(
    session_id: str,
    session_svc: SessionService = Depends(get_session_service),
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
    generations: GenerationService = Depends(get_generation_service),
    user: UserRow | None = Depends(current_user),
):
    """
    On demand only, from tree mode.

    Written from the terms the reader OPENED, in the order they opened them —
    not from every term extracted. A recap of vocabulary they never looked at
    would be a recap of the article, which they already read.

    Returns an empty summary rather than an error when nothing has been
    explored, so the button can say "nothing yet" instead of failing.
    """
    state = await session_svc.get(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found")
    _check_session_owner(state, user)

    topic = state.get("topic", "")
    terms = await generations.explored_terms(session_id)
    if not terms:
        return SessionSummaryResponse(topic=topic, term_count=0, summary="")

    try:
        summary = await orchestrator.handle_summarize(topic=topic, terms=terms)
    except Exception as e:
        # 502: the failure is upstream, and tree mode shows a retry rather
        # than losing the map behind it.
        logger.error("Session summary failed for %s: %s", session_id, e)
        raise HTTPException(
            status_code=502, detail="Could not write your recap right now"
        ) from e

    return SessionSummaryResponse(
        topic=topic, term_count=len(terms), summary=summary
    )


@router.post(
    "/sessions/{session_id}/questionnaire",
    response_model=QuestionnaireResponse,
    summary="Test the reader on what they explored, at the level they chose",
)
async def questionnaire(
    session_id: str,
    request: QuestionnaireRequest,
    session_svc: SessionService = Depends(get_session_service),
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
    generations: GenerationService = Depends(get_generation_service),
    user: UserRow | None = Depends(current_user),
):
    """
    On demand from tree mode, like the recap.

    The difficulty comes from the session, not the request body. The reader
    picked their level at /clarify and the paper honours it — a client cannot
    ask for an easier one, because a self-selected easy paper would tell them
    nothing about what they actually know.

    Returns an empty paper rather than an error when nothing has been opened,
    so the button can say "explore something first" instead of failing.
    """
    state = await session_svc.get(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found")
    _check_session_owner(state, user)

    topic = state.get("topic", "")
    level = state.get("level", "") or "intermediate"

    terms = await generations.explored_terms(session_id)
    if not terms:
        return QuestionnaireResponse(topic=topic, level=level, questions=[])

    focus = request.focus.strip()
    if focus:
        # Scope down to that concept and everything reached from inside it:
        # a paper on one term should still be able to ask how it connects.
        known = {t["term"].lower(): t for t in terms}
        anchor = known.get(focus.lower())
        if anchor is None:
            raise HTTPException(
                status_code=404, detail=f"'{focus}' was not explored this session"
            )
        keep = {anchor["term_id"]}
        for t in terms:  # oldest-first, so parents precede their children
            if t["parent_term_id"] in keep:
                keep.add(t["term_id"])
        terms = [t for t in terms if t["term_id"] in keep]
        focus = anchor["term"]

    try:
        questions = await orchestrator.handle_questionnaire(
            topic=topic,
            terms=terms,
            level=level,
            count=request.count,
            focus=focus,
        )
    except ValueError as e:
        # The model answered, but not usably. Distinct from it being down.
        logger.error("Questionnaire unusable for %s: %s", session_id, e)
        raise HTTPException(
            status_code=502, detail="Could not set your questions right now"
        ) from e
    except Exception as e:
        logger.error("Questionnaire failed for %s: %s", session_id, e)
        raise HTTPException(
            status_code=502, detail="Could not set your questions right now"
        ) from e

    return QuestionnaireResponse(
        topic=topic, level=level, focus=focus, questions=questions
    )


# ---------------------------------------------------------------- learning memory


@router.get("/learning/summary", response_model=LearningSummaryResponse)
async def learning_summary(
    user: UserRow = Depends(require_user),
    memory: LearningMemoryService = Depends(get_learning_memory_service),
):
    return LearningSummaryResponse(**await memory.summary(str(user.id)))


@router.get("/learning/history", response_model=list[LearningSessionSummary])
async def learning_history(
    user: UserRow = Depends(require_user),
    memory: LearningMemoryService = Depends(get_learning_memory_service),
):
    return [LearningSessionSummary(**row) for row in await memory.history(str(user.id))]


@router.get("/learning/recommendations", response_model=list[LearningRecommendation])
async def learning_recommendations(
    user: UserRow = Depends(require_user),
    memory: LearningMemoryService = Depends(get_learning_memory_service),
):
    return [LearningRecommendation(**row) for row in await memory.recommendations(str(user.id))]


# ---------------------------------------------------------------- selector


@router.post(
    "/explain-selection",
    response_model=ExplainSelectionResponse,
    summary="Explain a highlighted passage as a story",
)
async def explain_selection(
    request: ExplainSelectionRequest,
    explanation_svc: ExplanationService = Depends(get_explanation_service),
):
    """Turn a passage the reader highlighted into an intuitive explanation.

    Not a summary. The service re-teaches the underlying idea through an
    everyday analogy and then maps that analogy back onto the concept — see
    services/explanation.

    Sessionless on purpose. A reader can select any text in front of them, and
    requiring a session id here would tie an explanation to a course that the
    passage may not have come from. `document_id` and `paragraph_id` are
    accepted and logged but not required, so the same endpoint keeps working
    when retrieval or history is added behind it.

    The route does three things and no more: validate, delegate, translate the
    outcome. There is no prompting here.
    """
    try:
        result = await explanation_svc.explain(
            selected_text=request.selected_text,
            context=request.context,
        )
    except SelectionTooShortError:
        # 422 rather than 400: the body parsed, the value is unusable.
        raise HTTPException(status_code=422, detail="No text was selected.")
    except SelectionTooLongError as e:
        raise HTTPException(
            status_code=422,
            detail=(
                f"That selection is too long to explain in one go "
                f"({e.length} characters; the limit is {e.limit}). "
                "Try selecting a smaller passage."
            ),
        )
    except ExplanationError:
        # Already logged with its cause inside the service. The reader gets a
        # sentence they can act on, and a 200 with success=false so the panel
        # renders a retry rather than a network error.
        return ExplainSelectionResponse(
            success=False,
            error="Unable to generate explanation",
            selected_text=request.selected_text,
        )

    return ExplainSelectionResponse(
        success=True,
        explanation=ExplanationPayload(**result.model_dump()),
        selected_text=request.selected_text,
    )


@router.post(
    "/transcribe",
    response_model=TranscribeResponse,
    summary="Speech to text — the spoken topic on the landing page",
)
async def transcribe_audio(
    audio: UploadFile = File(..., description="A recorded clip. webm, m4a, wav, mp3."),
    transcription_svc: TranscriptionService | None = Depends(get_transcription_service),
):
    """Turn a recorded clip into text.

    Nothing more. It does not start a session, does not interpret the phrase as
    a topic and does not call a model beyond Whisper — the client decides what
    to do with the words. That keeps voice input usable anywhere later without
    this endpoint growing an opinion.

    Runs locally, so there is no key and no cost. If the weights failed to load
    at startup the dependency is None and this reports itself unavailable
    rather than 500-ing, because the rest of the API is unaffected.
    """
    if transcription_svc is None:
        return TranscribeResponse(
            success=False, error="Voice input is not available on this server."
        )

    data = await audio.read()

    try:
        text = await transcription_svc.transcribe(data)
    except EmptyAudioError:
        # Not a failure worth a red error — the reader pressed and released, or
        # said nothing. The client shows a hint and stays put.
        return TranscribeResponse(success=False, error="I didn\'t catch that. Try again.")
    except AudioTooLargeError as e:
        raise HTTPException(
            status_code=413,
            detail=f"That recording is too long ({e.size // 1000}KB; the limit is {e.limit // 1000}KB).",
        )
    except TranscriptionError:
        return TranscribeResponse(success=False, error="Could not understand the audio")

    return TranscribeResponse(success=True, text=text)
