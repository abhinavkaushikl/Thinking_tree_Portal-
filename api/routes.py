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

from fastapi import APIRouter, Depends, HTTPException

from agents.graph import AgentOrchestrator
from api.dependencies import get_cache, get_orchestrator, get_session_service
from models.schemas import (
    ClarifyRequest,
    ClarifyResponse,
    CourseResponse,
    DrillDownRequest,
    HealthResponse,
    SessionResponse,
    TopicRequest,
)
from services.cache_service import CacheService
from services.session_service import SessionService
from utils.config_loader import load_config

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
):
    """
    Step 0: Create a new learning session.
    Returns a session_id that the client uses for all subsequent calls.
    """
    session_id, _ = await session_svc.create()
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
):
    """
    Step 1: User sends a topic.
    Agent asks clarifying questions via LLM.
    Returns questions + available levels for the client to display.
    """
    state = await session_svc.get(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if state["step"] != "topic":
        raise HTTPException(
            status_code=400,
            detail=f"Invalid step. Current step: {state['step']}, expected: topic",
        )

    result = await orchestrator.handle_topic(state, request.topic)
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
):
    """
    Step 2: User sends clarification answers + level selection.
    Agent assesses level via LLM, then generates full course.
    Returns the complete course structure.
    """
    state = await session_svc.get(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found")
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
):
    """
    Step 3+: User drills into a specific section.
    Can be called multiple times — each time expands a different section.
    """
    state = await session_svc.get(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if state["step"] not in ("course", "drill_down"):
        raise HTTPException(
            status_code=400,
            detail=f"Generate a course first. Current step: {state['step']}",
        )

    result = await orchestrator.handle_drill_down(state, request.section)
    if result.get("error"):
        raise HTTPException(status_code=502, detail=result["error"])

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
):
    """Get current session state."""
    state = await session_svc.get(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return CourseResponse(
        session_id=session_id,
        step=state["step"],
        topic=state.get("topic", ""),
        level=state.get("level", ""),
        content=state.get("course_output", ""),
        error=state.get("error", ""),
    )
