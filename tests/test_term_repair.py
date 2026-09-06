"""The repair path for a model that skips the terminology block.

This exists because of a real failure: with the primary rate-limited, the
fallback model returned a complete course and no terms block, so the reader
got a page where nothing was clickable — the side panel, the breadcrumb and
the tree all silently gone, exactly when the service was already degraded.
"""

from __future__ import annotations

import json

import pytest

from agents.nodes import _terms_or_repair
from prompts.templates import TERMS_DELIMITER
from services.term_parser import parse as parse_generation

CONTENT = (
    "Backpropagation computes gradients through the network. "
    "A ReLU activation zeroes negative inputs."
)


def terms_block(*names: str) -> str:
    return json.dumps(
        {
            "terms": [
                {
                    "term": n,
                    "definition": "d",
                    "relevance": "r",
                    "context": "c",
                    "difficulty": "medium",
                }
                for n in names
            ]
        }
    )


class Spy:
    def __init__(self, reply: str = ""):
        self.reply = reply
        self.calls = 0

    async def invoke(self, system_prompt: str, user_prompt: str, **kw) -> str:
        self.calls += 1
        self.system, self.user = system_prompt, user_prompt
        return self.reply


class TestRepairTriggers:
    async def test_terms_present_means_no_second_call(self):
        parsed = parse_generation(
            f"{CONTENT}\n{TERMS_DELIMITER}\n{terms_block('Backpropagation')}"
        )
        llm = Spy()
        out = await _terms_or_repair(llm, parsed, topic="T", level="beginner", what="x")
        assert llm.calls == 0
        assert [t.term for t in out] == ["Backpropagation"]

    async def test_missing_block_is_repaired(self):
        """The exact failure: a course, no delimiter, nothing clickable."""
        parsed = parse_generation(CONTENT)
        assert parsed.terms == []

        llm = Spy(terms_block("Backpropagation", "ReLU"))
        out = await _terms_or_repair(llm, parsed, topic="T", level="beginner", what="x")

        assert llm.calls == 1
        assert sorted(t.term for t in out) == ["Backpropagation", "ReLU"]

    async def test_repair_sees_the_generated_text(self):
        llm = Spy(terms_block("ReLU"))
        await _terms_or_repair(
            llm, parse_generation(CONTENT), topic="Neural nets", level="pro", what="x"
        )
        assert "ReLU activation zeroes" in llm.user
        assert "Neural nets" in llm.user

    async def test_level_reaches_the_repair_prompt(self):
        llm = Spy(terms_block("ReLU"))
        await _terms_or_repair(
            llm, parse_generation(CONTENT), topic="T", level="pro", what="x"
        )
        assert "pro level" in llm.system

    async def test_empty_content_is_not_worth_a_call(self):
        llm = Spy(terms_block("ReLU"))
        out = await _terms_or_repair(
            llm, parse_generation(""), topic="T", level="pro", what="x"
        )
        assert llm.calls == 0
        assert out == []


class TestRepairIsSafe:
    async def test_invented_terms_are_still_dropped(self):
        """Repair reuses the parser, so anti-hallucination still applies."""
        llm = Spy(terms_block("ReLU", "Quantum Entanglement"))
        out = await _terms_or_repair(
            llm, parse_generation(CONTENT), topic="T", level="beginner", what="x"
        )
        assert [t.term for t in out] == ["ReLU"]

    async def test_repair_failure_leaves_the_page_readable(self):
        """A degraded feature, never a failed request."""
        class Dead(Spy):
            async def invoke(self, *a, **kw):
                self.calls += 1
                raise RuntimeError("429 rate limit reached")

        llm = Dead()
        out = await _terms_or_repair(
            llm, parse_generation(CONTENT), topic="T", level="beginner", what="x"
        )
        assert llm.calls == 1
        assert out == []

    async def test_unusable_repair_output_is_not_fatal(self):
        llm = Spy("I'm afraid I can't do that.")
        out = await _terms_or_repair(
            llm, parse_generation(CONTENT), topic="T", level="beginner", what="x"
        )
        assert out == []

    async def test_fenced_repair_output_still_parses(self):
        llm = Spy(f"```json\n{terms_block('ReLU')}\n```")
        out = await _terms_or_repair(
            llm, parse_generation(CONTENT), topic="T", level="beginner", what="x"
        )
        assert [t.term for t in out] == ["ReLU"]
