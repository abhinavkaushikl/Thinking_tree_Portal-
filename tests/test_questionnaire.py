"""The questionnaire's parsing and validation layer.

Everything here guards the same thing: a paper the reader can trust. A
question with two right answers, a dead revise link, or an answer that is
always in slot B all teach something false, and none of them raise on their
own.
"""

from __future__ import annotations

import json

import pytest

from agents.nodes import (
    _clean_questions,
    _extract_json,
    _shuffle,
    build_questionnaire,
)
from prompts.templates import QUESTION_LEVELS, QUESTIONNAIRE_SYSTEM

TERMS = [
    {"term_id": "1", "parent_term_id": None, "term": "Self-Attention",
     "definition": "d", "explanation": "Self-attention weighs every token against every other."},
    {"term_id": "2", "parent_term_id": "1", "term": "Masking",
     "definition": "d", "explanation": "Masking hides future tokens during training."},
]


def options(correct_index: int = 0) -> list[dict]:
    return [
        {"text": f"option {i}", "correct": i == correct_index, "why": "because"}
        for i in range(4)
    ]


def question(**kw) -> dict:
    q = {
        "stem": "What does masking do?",
        "options": options(),
        "explanation": "It hides future tokens.",
        "revise": "Masking",
    }
    q.update(kw)
    return q


class TestExtractJson:
    def test_bare_object(self):
        assert _extract_json('{"questions": []}') == {"questions": []}

    def test_code_fence(self):
        assert _extract_json('```json\n{"questions": []}\n```') == {"questions": []}

    def test_unlabelled_fence(self):
        assert _extract_json('```\n{"questions": []}\n```') == {"questions": []}

    def test_preamble_and_trailing_prose(self):
        raw = 'Here is your paper:\n{"questions": []}\nHope that helps!'
        assert _extract_json(raw) == {"questions": []}

    def test_nested_braces_survive(self):
        """find/rfind must span the whole object, not stop at the first close."""
        payload = {"questions": [question()]}
        raw = f"Sure!\n{json.dumps(payload)}\nDone."
        assert len(_extract_json(raw)["questions"]) == 1

    def test_no_json_raises(self):
        with pytest.raises(ValueError):
            _extract_json("I cannot help with that.")


class TestCleanQuestions:
    def test_valid_question_survives(self):
        out = _clean_questions({"questions": [question()]}, {"Masking"})
        assert len(out) == 1
        assert out[0]["id"] == "q1"
        assert [o["id"] for o in out[0]["options"]] == ["a", "b", "c", "d"]

    def test_two_correct_answers_is_dropped(self):
        bad = question(options=[
            {"text": "a", "correct": True, "why": "w"},
            {"text": "b", "correct": True, "why": "w"},
            {"text": "c", "correct": False, "why": "w"},
            {"text": "d", "correct": False, "why": "w"},
        ])
        assert _clean_questions({"questions": [bad]}, {"Masking"}) == []

    def test_no_correct_answer_is_dropped(self):
        bad = question(options=[
            {"text": t, "correct": False, "why": "w"} for t in "abcd"
        ])
        assert _clean_questions({"questions": [bad]}, {"Masking"}) == []

    def test_wrong_option_count_is_dropped(self):
        assert _clean_questions({"questions": [question(options=options()[:3])]}, set()) == []

    def test_empty_stem_is_dropped(self):
        assert _clean_questions({"questions": [question(stem="  ")]}, {"Masking"}) == []

    def test_blank_option_text_is_dropped(self):
        opts = options()
        opts[2]["text"] = ""
        assert _clean_questions({"questions": [question(options=opts)]}, {"Masking"}) == []

    def test_invented_revise_target_is_cleared_not_dropped(self):
        """A dead deep-link is removed; the question itself is still good."""
        out = _clean_questions({"questions": [question(revise="Dropout")]}, {"Masking"})
        assert len(out) == 1
        assert out[0]["revise"] == ""

    def test_ids_renumber_after_a_drop(self):
        payload = {"questions": [question(stem="  "), question(stem="Good one?")]}
        out = _clean_questions(payload, {"Masking"})
        assert [q["id"] for q in out] == ["q1"]

    def test_every_option_keeps_its_why(self):
        out = _clean_questions({"questions": [question()]}, {"Masking"})
        assert all(o["why"] for o in out[0]["options"])

    def test_missing_questions_key(self):
        assert _clean_questions({}, set()) == []


class TestShuffle:
    def test_deterministic_for_a_given_question(self):
        """A reload must not move the answers, and cache must match a rerun."""
        a = _shuffle(options(), "q1:stem")
        b = _shuffle(options(), "q1:stem")
        assert [o["text"] for o in a] == [o["text"] for o in b]

    def test_different_questions_shuffle_differently(self):
        orders = {
            tuple(o["text"] for o in _shuffle(options(), f"q{i}:stem"))
            for i in range(12)
        }
        assert len(orders) > 1

    def test_answer_is_not_always_in_one_slot(self):
        """The positional tell this exists to remove."""
        slots = {
            next(i for i, o in enumerate(_shuffle(options(), f"q{n}:s")) if o["correct"])
            for n in range(40)
        }
        assert len(slots) >= 3

    def test_no_option_is_lost_or_duplicated(self):
        out = _shuffle(options(), "seed")
        assert sorted(o["text"] for o in out) == [f"option {i}" for i in range(4)]
        assert sum(o["correct"] for o in out) == 1


class FakeLLM:
    def __init__(self, reply: str):
        self.reply = reply
        self.system = ""
        self.user = ""

    async def invoke(self, system_prompt: str, user_prompt: str, **kw) -> str:
        self.system, self.user = system_prompt, user_prompt
        self.kwargs = kw
        return self.reply


class TestBuildQuestionnaire:
    async def test_level_rubric_reaches_the_prompt(self):
        llm = FakeLLM(json.dumps({"questions": [question()]}))
        await build_questionnaire(llm, topic="T", terms=TERMS, level="pro")
        assert QUESTION_LEVELS["pro"] in llm.system
        assert QUESTION_LEVELS["beginner"] not in llm.system

    async def test_unknown_level_falls_back_to_intermediate(self):
        """A corrupt session must not produce a paper with no difficulty at all."""
        llm = FakeLLM(json.dumps({"questions": [question()]}))
        await build_questionnaire(llm, topic="T", terms=TERMS, level="wizard")
        assert QUESTION_LEVELS["intermediate"] in llm.system

    async def test_focus_adds_the_single_concept_note(self):
        llm = FakeLLM(json.dumps({"questions": [question()]}))
        await build_questionnaire(
            llm, topic="T", terms=TERMS, level="pro", focus="Masking"
        )
        assert "ONE concept" in llm.system
        assert "Masking" in llm.system

    async def test_no_focus_leaves_the_note_out(self):
        llm = FakeLLM(json.dumps({"questions": [question()]}))
        await build_questionnaire(llm, topic="T", terms=TERMS, level="pro")
        assert "ONE concept" not in llm.system

    async def test_tree_and_explanations_reach_the_prompt(self):
        llm = FakeLLM(json.dumps({"questions": [question()]}))
        await build_questionnaire(llm, topic="T", terms=TERMS, level="pro")
        assert "Masking" in llm.user
        assert "hides future tokens" in llm.user

    async def test_unreadable_response_raises_valueerror(self):
        llm = FakeLLM("I'd rather not.")
        with pytest.raises(ValueError):
            await build_questionnaire(llm, topic="T", terms=TERMS, level="pro")

    async def test_all_questions_invalid_raises(self):
        """Better a clear failure than a paper of one broken question."""
        llm = FakeLLM(json.dumps({"questions": [question(stem="")]}))
        with pytest.raises(ValueError):
            await build_questionnaire(llm, topic="T", terms=TERMS, level="pro")

    async def test_partial_validity_still_returns_a_paper(self):
        llm = FakeLLM(json.dumps({"questions": [question(stem=""), question()]}))
        out = await build_questionnaire(llm, topic="T", terms=TERMS, level="pro")
        assert len(out) == 1


class TestPromptContract:
    def test_system_prompt_formats_with_every_level(self):
        for rubric in QUESTION_LEVELS.values():
            assert "{level_rubric}" not in QUESTIONNAIRE_SYSTEM.format(level_rubric=rubric)

    def test_json_example_survives_formatting(self):
        """The braces in the JSON example must be escaped, or format() eats them."""
        rendered = QUESTIONNAIRE_SYSTEM.format(level_rubric=QUESTION_LEVELS["pro"])
        assert '"questions"' in rendered
        assert '"correct"' in rendered


class TestSalvage:
    """A response cut off mid-array must still yield the questions that arrived."""

    def _truncated(self, whole: int) -> str:
        payload = {"questions": [question(stem=f"Q{i}?") for i in range(whole)]}
        text = json.dumps(payload)
        # Cut inside the last object, the way an output ceiling does.
        return text[: text.rindex("{") + 40]

    def test_complete_questions_are_recovered(self):
        out = _extract_json(self._truncated(5))
        assert len(out["questions"]) == 4

    def test_recovered_questions_still_validate(self):
        payload = _extract_json(self._truncated(4))
        assert len(_clean_questions(payload, {"Masking"})) == 3

    def test_braces_inside_option_text_do_not_confuse_the_scan(self):
        q = question(stem="What does {n} mean in O({n})?")
        text = json.dumps({"questions": [q, question()]})
        assert len(_extract_json(text[: text.rindex("{") + 30])["questions"]) == 1

    def test_escaped_quotes_survive(self):
        q = question(stem='He said "masking" — what does it do?')
        text = json.dumps({"questions": [q, question()]})
        out = _extract_json(text[: text.rindex("{") + 30])
        assert out["questions"][0]["stem"] == 'He said "masking" — what does it do?'

    def test_nothing_salvageable_still_raises(self):
        with pytest.raises(ValueError):
            _extract_json('{"questions": [ {"stem": "cut off mid')

    def test_intact_json_never_takes_the_salvage_path(self):
        payload = {"questions": [question(), question()]}
        assert len(_extract_json(json.dumps(payload))["questions"]) == 2


class TestMaxTokensPlumbing:
    async def test_questionnaire_asks_for_headroom(self):
        """The failure that made this necessary was a paper truncated at 4096."""
        seen = {}

        class Recording(FakeLLM):
            async def invoke(self, system_prompt, user_prompt, **kw):
                seen.update(kw)
                return await super().invoke(system_prompt, user_prompt)

        await build_questionnaire(
            Recording(json.dumps({"questions": [question()]})),
            topic="T", terms=TERMS, level="pro",
        )
        assert seen.get("max_tokens", 0) >= 8192


class TestCount:
    async def test_extra_questions_are_trimmed(self):
        """Groq returned 11 for a request of 10; the UI must not say '1 of 11'."""
        payload = {"questions": [question(stem=f"Q{i}?") for i in range(14)]}
        llm = FakeLLM(json.dumps(payload))
        out = await build_questionnaire(
            llm, topic="T", terms=TERMS, level="pro", count=10
        )
        assert len(out) == 10
        assert [q["id"] for q in out] == [f"q{i}" for i in range(1, 11)]

    async def test_fewer_than_asked_is_returned_as_is(self):
        payload = {"questions": [question(), question()]}
        out = await build_questionnaire(
            FakeLLM(json.dumps(payload)), topic="T", terms=TERMS, level="pro", count=10
        )
        assert len(out) == 2
