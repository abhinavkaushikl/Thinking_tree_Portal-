"""Full pipeline, persisted:

    Response -> NLP -> LLM -> concepts + generation_concepts in PostgreSQL

    python scripts/demo_persistence.py

Writes a fixed generation (G001) and commits. Re-running it is safe and
proves idempotency: the second run creates nothing new.
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import delete, select, text  # noqa: E402

from app.db.models import Concept, Generation, GenerationConcept  # noqa: E402
from app.db.session import SessionFactory, engine  # noqa: E402
from app.llm import get_provider  # noqa: E402
from app.nlp import extract_candidates  # noqa: E402
from app.services import ConceptPersistenceService  # noqa: E402

G001 = uuid.UUID("01950002-0000-7000-8000-000000000001")
SESSION_ID = uuid.UUID("01950001-0000-7000-8000-000000000001")

RESPONSE = (
    "Transformers use self-attention to model relationships between tokens. "
    "The encoder creates contextual representations."
)
RULE = "=" * 78


async def seed(session) -> None:
    await session.execute(delete(GenerationConcept).where(
        GenerationConcept.generation_id == G001))
    await session.execute(delete(Generation).where(Generation.generation_id == G001))
    session.add(
        Generation(
            generation_id=G001,
            session_id=SESSION_ID,
            full_response=RESPONSE,
            user_query="How does a Transformer work?",
            depth=0,
            model="openai/gpt-oss-120b",
            prompt_version="explain@v3",
        )
    )
    await session.flush()


async def main() -> None:
    async with SessionFactory() as session:
        await seed(session)

        extraction = extract_candidates(RESPONSE)
        validation = await get_provider().validate_concepts(RESPONSE, extraction.terms)

        service = ConceptPersistenceService(session)
        first = await service.persist(G001, validation, extraction=extraction)
        second = await service.persist(G001, validation, extraction=extraction)
        await session.commit()

        print(RULE)
        print(f"PIPELINE   G001 = {G001}")
        print(RULE)
        print(f"  response          {len(RESPONSE)} chars")
        print(f"  NLP candidates    {len(extraction)}")
        print(f"  LLM explorable    {len(validation.explorable)}")
        print()
        print(f"  run 1: created={first.concepts_created} reused={first.concepts_reused} "
              f"links={first.links_written}")
        print(f"  run 2: created={second.concepts_created} reused={second.concepts_reused} "
              f"links={second.links_written}   <- idempotent")

    # Read back through a fresh connection: proof it is in PostgreSQL, not
    # merely in the session identity map.
    async with SessionFactory() as session:
        rows = (
            await session.execute(
                select(
                    Concept.canonical_name,
                    Concept.concept_type,
                    GenerationConcept.relevance_score,
                    GenerationConcept.start_position,
                    GenerationConcept.end_position,
                    GenerationConcept.extraction_method,
                )
                .join(Concept, Concept.concept_id == GenerationConcept.concept_id)
                .where(GenerationConcept.generation_id == G001)
                .order_by(GenerationConcept.relevance_score.desc())
            )
        ).all()

        print()
        print(RULE)
        print(f"IN POSTGRESQL   generation_concepts JOIN concepts   ({len(rows)} rows)")
        print(RULE)
        print(f"  {'CONCEPT':<30} {'TYPE':<20} {'SCORE':<7} SPAN")
        print(f"  {'-'*30} {'-'*20} {'-'*7} {'-'*10}")
        for name, ctype, score, start, end, _ in rows:
            span = f"[{start},{end}]" if start is not None else "-"
            print(f"  {name:<30} {ctype:<20} {score:<7.2f} {span}")

        print()
        print(f"  extraction_method = {rows[0][5]}")
        total = await session.scalar(select(text("count(*)")).select_from(Concept))
        print(f"  concepts table now holds {total} canonical concepts")
        print()
        print("  G001")
        for name, *_ in rows:
            print(f"   -> {name}")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
