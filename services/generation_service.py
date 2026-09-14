"""
Generation Service — records every generated response in PostgreSQL.

WHY THIS EXISTS
───────────────
Sessions live in Redis with a 1-hour TTL. That is fine for driving the
step-by-step flow, but it is not history: an hour later the response is gone.
The Response NLP Service needs a durable row to extract concepts from, and the
product needs an exploration tree that outlives a session.

WHY IT DOES NOT CALL THE NLP SERVICE
────────────────────────────────────
It writes one row and stops. A trigger on `generations` emits a
`response.created` outbox event inside the same transaction, and the NLP
service's consumer picks it up on its own.

So this module contains no event code, no HTTP client, and no knowledge that
the NLP service exists. That is deliberate: an HTTP call would make course
generation depend on the NLP service being up, and would block the user's
request behind concept extraction.

WHY FAILURES ARE SWALLOWED
──────────────────────────
The user's course was generated successfully. Failing their request because a
downstream analytics write failed would be the wrong trade — so every failure
here is logged and the response still goes out. The cost is a missing
generation row, not a broken product.

WHY asyncpg DIRECTLY
────────────────────
This service issues exactly one INSERT. Pulling in SQLAlchemy and a model
layer to express it would add a dependency and a second definition of a schema
that the NLP service already owns.
"""

import uuid
from typing import Any

import asyncpg

from utils.logger import get_logger

logger = get_logger(__name__)

# The row's own INSERT fires the trigger that emits response.created, so this
# statement is the entire integration with the NLP pipeline.
_ENSURE_SESSION = """
    INSERT INTO sessions (session_id, user_id, owner_id, title, status)
    VALUES ($1, 'anonymous', $3, $2, 'active')
    ON CONFLICT (session_id) DO NOTHING
"""

_INSERT = """
    INSERT INTO generations (
        session_id, parent_generation_id, user_query,
        response_text, model_name, prompt_version, metadata
    )
    VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb)
    RETURNING generation_id
"""


class GenerationService:
    def __init__(self, pool: asyncpg.Pool | None) -> None:
        self._pool = pool

    @property
    def enabled(self) -> bool:
        return self._pool is not None

    async def record(
        self,
        session_id: str,
        user_query: str,
        response_text: str,
        *,
        model: str,
        prompt_version: str,
        parent_generation_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        owner_id: str | None = None,
    ) -> str | None:
        """
        Persist one generation. Returns its id, or None if it could not be
        written — never raises.

        `depth` is not passed: the generations_enforce_tree trigger derives it
        from the parent, so a client-supplied value would only be a chance to
        disagree with the tree.
        """
        if self._pool is None:
            return None

        text = (response_text or "").strip()
        if not text:
            # generations has a CHECK rejecting a blank response; skip rather
            # than let a constraint violation surface as an error log.
            logger.debug("Skipping generation with empty response")
            return None

        import json

        try:
            async with self._pool.acquire() as conn:
                # Ensure a PostgreSQL session row exists — Redis sessions are
                # the source of truth, but generations FK to this table.
                await conn.execute(
                    _ENSURE_SESSION,
                    uuid.UUID(session_id),
                    (user_query or "")[:500] or None,
                    uuid.UUID(owner_id) if owner_id else None,
                )
                generation_id = await conn.fetchval(
                    _INSERT,
                    uuid.UUID(session_id),
                    uuid.UUID(parent_generation_id) if parent_generation_id else None,
                    (user_query or "")[:10000] or "(no query)",
                    text,
                    model,
                    prompt_version,
                    json.dumps(metadata or {}),
                )
        except Exception as exc:
            # Deliberately not re-raised — see the module docstring.
            logger.warning(
                "Could not record generation for session %s: %s: %s",
                session_id,
                type(exc).__name__,
                exc,
            )
            return None

        logger.info(
            "Recorded generation %s (session %s, parent %s)",
            generation_id,
            session_id,
            parent_generation_id or "root",
        )
        return str(generation_id)

    async def record_terms(self, generation_id: str, terms: list) -> int:
        """
        Persist the terminology the first call prepared. Returns rows written.

        Upserted on (generation_id, term), so regenerating a response refreshes
        its terms rather than duplicating them.

        Failures are swallowed for the same reason as `record`: the reader
        already has their course, and losing the terminology degrades the
        experience without breaking it.
        """
        if self._pool is None or not terms:
            return 0

        written = 0
        try:
            async with self._pool.acquire() as conn:
                async with conn.transaction():
                    for t in terms:
                        await conn.fetchval(
                            _UPSERT_TERM,
                            uuid.UUID(generation_id),
                            t.term,
                            t.definition or None,
                            t.relevance or None,
                            t.context or None,
                            t.difficulty,
                            t.position,
                        )
                        written += 1
        except Exception as exc:
            logger.warning(
                "Could not record terms for generation %s: %s: %s",
                generation_id,
                type(exc).__name__,
                exc,
            )
            return 0

        logger.info("Recorded %d terms for generation %s", written, generation_id)
        return written

    async def get_terms(self, session_id: str) -> list[dict]:
        """Every term prepared anywhere in this session."""
        if self._pool is None:
            return []
        try:
            async with self._pool.acquire() as conn:
                rows = await conn.fetch(_SELECT_TERMS, uuid.UUID(session_id))
        except Exception as exc:
            logger.warning("Could not load terms: %s: %s", type(exc).__name__, exc)
            return []
        return [
            {
                "term_id": str(r["term_id"]),
                "term": r["term"],
                "difficulty": r["difficulty"],
                "position": r["position"],
                "depth": r["depth"],
                # definition/relevance are deliberately NOT returned to the
                # reading view: the first page must stay clean, and shipping
                # them would invite the UI to render them inline.
                "has_explanation": r["explanation"] is not None,
            }
            for r in rows
        ]

    async def get_term_context(self, session_id: str, term: str) -> dict | None:
        """Everything the second agent needs, in one query."""
        if self._pool is None:
            return None
        try:
            async with self._pool.acquire() as conn:
                row = await conn.fetchrow(_SELECT_TERM, uuid.UUID(session_id), term)
        except Exception as exc:
            logger.warning("Could not load term context: %s: %s", type(exc).__name__, exc)
            return None
        return dict(row) if row else None

    async def session_term_index(self, session_id: str) -> dict:
        """{normalised term -> (term_id, depth)} for the whole session."""
        from services.term_tree import _key

        if self._pool is None:
            return {}
        try:
            async with self._pool.acquire() as conn:
                rows = await conn.fetch(_SESSION_TERM_INDEX, uuid.UUID(session_id))
        except Exception as exc:
            logger.warning("Term index unavailable: %s: %s", type(exc).__name__, exc)
            return {}
        return {_key(r["term"]): (str(r["term_id"]), r["depth"]) for r in rows}

    async def ancestry(self, term_id: str) -> list:
        """Breadcrumb from the page down to this term, shallowest first."""
        from services.term_tree import Ancestor

        if self._pool is None:
            return []
        try:
            async with self._pool.acquire() as conn:
                rows = await conn.fetch(_ANCESTRY, uuid.UUID(str(term_id)))
        except Exception as exc:
            logger.warning("Ancestry unavailable: %s: %s", type(exc).__name__, exc)
            return []
        return [Ancestor(str(r["term_id"]), r["term"], r["depth"]) for r in rows]

    async def get_term_by_id(self, term_id: str) -> dict | None:
        if self._pool is None:
            return None
        try:
            async with self._pool.acquire() as conn:
                row = await conn.fetchrow(_TERM_BY_ID, uuid.UUID(str(term_id)))
        except Exception as exc:
            logger.warning("Term lookup failed: %s: %s", type(exc).__name__, exc)
            return None
        return dict(row) if row else None

    async def get_children(self, term_id: str) -> list[dict]:
        """Terms found inside this term's explanation."""
        if self._pool is None:
            return []
        try:
            async with self._pool.acquire() as conn:
                rows = await conn.fetch(_CHILDREN, uuid.UUID(str(term_id)))
        except Exception as exc:
            logger.warning("Children lookup failed: %s: %s", type(exc).__name__, exc)
            return []
        return [
            {
                "term_id": str(r["term_id"]),
                "term": r["term"],
                "difficulty": r["difficulty"],
                "depth": r["depth"],
                "position": None,
                "has_explanation": r["explained"],
            }
            for r in rows
        ]

    async def term_tree(self, session_id: str) -> list[dict]:
        """Pages and explored terms as one connected tree."""
        if self._pool is None:
            return []
        try:
            async with self._pool.acquire() as conn:
                rows = await conn.fetch(_TERM_TREE, uuid.UUID(session_id))
        except Exception as exc:
            logger.warning("Term tree unavailable: %s: %s", type(exc).__name__, exc)
            return []
        return [
            {
                "id": r["id"],
                "parent_id": r["parent_id"],
                "kind": r["kind"],
                "label": r["label"],
                "depth": r["depth"],
                "difficulty": r["difficulty"],
                "explored": r["explored"],
            }
            for r in rows
        ]

    async def explored_terms(self, session_id: str) -> list[dict]:
        """What the reader opened, oldest first."""
        if self._pool is None:
            return []
        try:
            async with self._pool.acquire() as conn:
                rows = await conn.fetch(_EXPLORED_TERMS, uuid.UUID(session_id))
        except Exception as exc:
            logger.warning("Explored terms unavailable: %s: %s", type(exc).__name__, exc)
            return []
        return [
            {
                "term_id": str(r["term_id"]),
                "parent_term_id": str(r["parent_term_id"]) if r["parent_term_id"] else None,
                "term": r["term"],
                "definition": r["definition"],
                "explanation": r["explanation"],
                "depth": r["depth"],
                "page": r["page"],
            }
            for r in rows
        ]

    async def record_child_terms(
        self, generation_id: str, parent_term_id: str, terms: list
    ) -> list[dict]:
        """
        Persist the terms found inside one explanation.

        Only the ones the resolver marked `create` reach here — linked terms
        already exist shallower and must not be duplicated, which is the whole
        point of the rule.
        """
        if self._pool is None or not terms:
            return []

        written: list[dict] = []
        try:
            async with self._pool.acquire() as conn:
                async with conn.transaction():
                    for t in terms:
                        new_id = await conn.fetchval(
                            _INSERT_CHILD_TERM,
                            uuid.UUID(generation_id),
                            uuid.UUID(str(parent_term_id)),
                            t.term,
                            t.definition or None,
                            t.relevance or None,
                            t.context or None,
                            t.difficulty,
                            t.position,
                        )
                        written.append({"term_id": str(new_id), "term": t.term})
        except Exception as exc:
            logger.warning(
                "Could not record child terms under %s: %s: %s",
                parent_term_id, type(exc).__name__, exc,
            )
            return []

        logger.info("Recorded %d child terms under %s", len(written), parent_term_id)
        return written

    async def save_explanation(self, term_id: str, explanation: str) -> bool:
        """Cache the second agent's answer on the exact row it was built from."""
        if self._pool is None:
            return False
        try:
            async with self._pool.acquire() as conn:
                await conn.execute(
                    _SAVE_EXPLANATION, uuid.UUID(str(term_id)), explanation
                )
            return True
        except Exception as exc:
            logger.warning("Could not save explanation: %s: %s", type(exc).__name__, exc)
            return False


_UPSERT_TERM = """
    INSERT INTO generation_terms (
        generation_id, term, definition, relevance, context, difficulty, position
    )
    VALUES ($1, $2, $3, $4, $5, $6, $7)
    ON CONFLICT ON CONSTRAINT generation_term_uq DO UPDATE
       SET definition = EXCLUDED.definition,
           relevance  = EXCLUDED.relevance,
           context    = EXCLUDED.context,
           difficulty = EXCLUDED.difficulty,
           position   = EXCLUDED.position,
           updated_at = now()
    RETURNING term_id
"""

# Session-scoped, not generation-scoped.
#
# current_generation_id tracks the LAST thing generated, but the reading view
# renders whichever tree node the reader opened — after a drill-down those are
# different generations, so generation-scoped terms were matched against text
# they did not come from and nothing lined up.
#
# Returning every term in the session is safe because the frontend matcher only
# marks words that actually appear in the rendered text; a term from another
# node simply never matches. DISTINCT ON keeps the most recent definition when
# the same word was prepared for two different passages.
_SELECT_TERMS = """
    SELECT DISTINCT ON (lower(t.term))
           t.term_id, t.term, t.definition, t.relevance, t.context,
           t.difficulty, t.position, t.explanation, t.depth
      FROM generation_terms t
      JOIN generations g USING (generation_id)
     WHERE g.session_id = $1 AND t.depth = 0
     ORDER BY lower(t.term), t.created_at DESC
"""

# Also session-scoped, for the same reason: the reader can click a term that
# was prepared for a passage other than the one that generated it last.
_SELECT_TERM = """
    SELECT t.generation_id, t.term_id, t.term, t.definition, t.relevance,
           t.context, t.difficulty, t.explanation,
           g.user_query, g.response_text AS full_response
      FROM generation_terms t
      JOIN generations g USING (generation_id)
     WHERE g.session_id = $1 AND lower(t.term) = lower($2)
     ORDER BY t.created_at DESC
     LIMIT 1
"""

# Every term already surfaced in this session, shallowest first. Feeds the
# "shallowest home wins" resolver — DISTINCT ON keeps the shallowest row when
# the same word exists at several depths.
_SESSION_TERM_INDEX = """
    SELECT DISTINCT ON (lower(t.term))
           t.term_id, t.term, t.depth
      FROM generation_terms t
      JOIN generations g USING (generation_id)
     WHERE g.session_id = $1
     ORDER BY lower(t.term), t.depth ASC, t.created_at ASC
"""

# The breadcrumb: walk up parent_term_id to the page. Recursive CTE, the same
# shape as the generation tree walk.
_ANCESTRY = """
    WITH RECURSIVE up AS (
        SELECT term_id, parent_term_id, term, depth
          FROM generation_terms WHERE term_id = $1
        UNION ALL
        SELECT p.term_id, p.parent_term_id, p.term, p.depth
          FROM generation_terms p JOIN up ON up.parent_term_id = p.term_id
    )
    SELECT term_id, term, depth FROM up ORDER BY depth
"""

_INSERT_CHILD_TERM = """
    INSERT INTO generation_terms (
        generation_id, parent_term_id, term, definition, relevance,
        context, difficulty, position
    )
    VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
    ON CONFLICT ON CONSTRAINT generation_term_uq DO UPDATE
       SET definition = EXCLUDED.definition,
           relevance  = EXCLUDED.relevance,
           context    = EXCLUDED.context,
           updated_at = now()
    RETURNING term_id
"""

# The reader's exploration map: PAGES and TERMS in one tree.
#
# Pages form the spine — a drill-down hangs off the page it was opened from,
# via generations.parent_generation_id. Terms hang off whichever page they were
# clicked on, and nested terms off their parent term.
#
# The earlier version rooted every page-level term on parent_term_id IS NULL,
# which flattened terms from three different pages into one ring and threw away
# the thing that makes this a map: WHERE the reader was standing when they
# clicked. A term opened on page 3 belongs under page 3.
_TERM_TREE = """
    SELECT 'page'                         AS kind,
           g.generation_id::text          AS id,
           g.parent_generation_id::text   AS parent_id,
           COALESCE(NULLIF(btrim(g.user_query), ''), 'Untitled') AS label,
           g.depth                        AS depth,
           'medium'                       AS difficulty,
           TRUE                           AS explored
      FROM generations g
     WHERE g.session_id = $1

    UNION ALL

    SELECT 'term'                         AS kind,
           t.term_id::text                AS id,
           -- A nested term hangs off its parent term; a page-level term hangs
           -- off the page it was found on.
           COALESCE(t.parent_term_id::text, t.generation_id::text) AS parent_id,
           t.term                         AS label,
           t.depth                        AS depth,
           t.difficulty                   AS difficulty,
           (t.explanation IS NOT NULL)    AS explored
      FROM generation_terms t
      JOIN generations g USING (generation_id)
     WHERE g.session_id = $1
       -- Only terms the reader engaged with, plus anything hanging off one.
       -- Every extracted term would draw a map of the vocabulary rather than
       -- of the journey.
       AND (t.explanation IS NOT NULL
            OR t.parent_term_id IS NOT NULL
            OR EXISTS (SELECT 1 FROM generation_terms c
                        WHERE c.parent_term_id = t.term_id))

    ORDER BY 1 DESC, 5, 4
"""

# Everything the reader actually read, with the structure that connects it.
#
# The full explanation is fetched, not just the definition: the document is
# meant to revise what they read, and a one-line definition cannot support a
# claim about how two concepts bind. parent_term_id comes along so the shape of
# the journey can be handed to the model as well as its contents.
_EXPLORED_TERMS = """
    SELECT t.term_id, t.parent_term_id, t.term, t.definition, t.explanation,
           t.depth, t.explained_at, g.generation_id, g.user_query AS page
      FROM generation_terms t
      JOIN generations g USING (generation_id)
     WHERE g.session_id = $1 AND t.explanation IS NOT NULL
     ORDER BY t.explained_at
"""

_TERM_BY_ID = """
    SELECT t.term_id, t.term, t.definition, t.relevance, t.context,
           t.difficulty, t.explanation, t.depth, t.parent_term_id,
           t.generation_id, g.user_query, g.session_id
      FROM generation_terms t JOIN generations g USING (generation_id)
     WHERE t.term_id = $1
"""

_CHILDREN = """
    SELECT term_id, term, difficulty, depth, (explanation IS NOT NULL) AS explained
      FROM generation_terms
     WHERE parent_term_id = $1
     ORDER BY position NULLS LAST, term
"""

_SAVE_EXPLANATION = """
    UPDATE generation_terms
       SET explanation = $2, explained_at = now(), updated_at = now()
     WHERE term_id = $1
"""


async def create_pool(dsn: str, *, min_size: int = 1, max_size: int = 5):
    """
    Build the connection pool, or return None if PostgreSQL is unreachable.

    Returning None rather than raising keeps the API bootable without
    PostgreSQL: course generation still works, and only the durable history is
    lost. A hard failure here would make an optional dependency mandatory.
    """
    try:
        pool = await asyncpg.create_pool(
            dsn,
            min_size=min_size,
            max_size=max_size,
            command_timeout=10,
            # Supabase transaction pooler (Supavisor) does not support prepared
            # statements — each query may land on a different backend connection.
            statement_cache_size=0,
        )
        async with pool.acquire() as conn:
            await conn.execute("SELECT 1")
        logger.info("Connected to PostgreSQL for generation history")
        return pool
    except Exception as exc:
        logger.warning(
            "PostgreSQL unavailable (%s: %s) — generations will not be recorded, "
            "so the NLP service will have nothing to process",
            type(exc).__name__,
            exc,
        )
        return None
