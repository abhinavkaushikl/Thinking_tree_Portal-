"""LLM semantic validation: contract, integrity, and failure modes."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from pydantic import ValidationError

from app.llm import MockLLMProvider, get_provider
from app.llm.base import (
    LLMProvider,
    LLMProviderError,
    LLMResponseError,
    LLMTimeoutError,
    reconcile_with_candidates,
)
from app.llm.openai_provider import OpenAIProvider
from app.llm.prompts import build_json_schema, build_user_prompt
from app.schemas.validation import (
    ConceptCandidate,
    ConceptType,
    ConceptValidationResult,
)

RESPONSE = "Transformers use self-attention. The encoder creates representations."
CANDIDATES = ["Transformer", "Self-Attention", "Encoder", "Token", "system", "thing"]


def concept(term: str, **kw: Any) -> ConceptCandidate:
    return ConceptCandidate(
        term=term,
        canonical_name=kw.pop("canonical_name", term),
        concept_type=kw.pop("concept_type", ConceptType.OTHER),
        explorable=kw.pop("explorable", True),
        confidence=kw.pop("confidence", 0.9),
        reason=kw.pop("reason", ""),
    )


def payload(items: list[dict]) -> str:
    return json.dumps({"concepts": items})


def item(term: str, **kw: Any) -> dict:
    return {
        "term": term,
        "canonical_name": kw.get("canonical_name", term),
        "concept_type": kw.get("concept_type", "technical_concept"),
        "explorable": kw.get("explorable", True),
        "confidence": kw.get("confidence", 0.9),
        "reason": kw.get("reason", "because"),
    }


class StubClient:
    """Stands in for AsyncOpenAI. Returns or raises whatever the test wants."""

    def __init__(self, content: str | None = None, error: Exception | None = None,
                 delay: float = 0.0, choices: bool = True) -> None:
        self.content, self.error, self.delay, self.choices = content, error, delay, choices
        self.calls = 0
        self.chat = self

    @property
    def completions(self) -> StubClient:
        return self

    async def create(self, **_: Any) -> Any:
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        message = type("M", (), {"content": self.content})()
        choice = type("C", (), {"message": message})()
        return type("R", (), {"choices": [choice] if self.choices else []})()


def provider_with(client: StubClient, **kw: Any) -> OpenAIProvider:
    p = OpenAIProvider(api_key="test-key", max_retries=kw.pop("max_retries", 0), **kw)
    p._client = client
    # Pin to a single model so retry counts stay independent of whatever
    # LLM_FALLBACK_MODELS the developer happens to have set. Tests that
    # exercise the chain set p.models explicitly.
    p.models = kw.pop("models", [p.model])
    return p


# --- mock provider -------------------------------------------------------


class TestMockProvider:
    async def test_works_without_an_api_key(self, monkeypatch):
        monkeypatch.delenv("LLM_API_KEY", raising=False)
        result = await MockLLMProvider().validate_concepts(RESPONSE, CANDIDATES)
        assert len(result) == len(CANDIDATES)

    async def test_satisfies_the_protocol(self):
        assert isinstance(MockLLMProvider(), LLMProvider)

    @pytest.mark.parametrize(
        "term", ["Transformer", "Self-Attention", "Encoder", "Token"],
    )
    async def test_spec_accepts(self, term):
        result = await MockLLMProvider().validate_concepts(RESPONSE, [term])
        assert result.concepts[0].explorable is True

    @pytest.mark.parametrize("term", ["system", "process", "information", "thing"])
    async def test_spec_rejects(self, term):
        result = await MockLLMProvider().validate_concepts(RESPONSE, [term])
        judged = result.concepts[0]
        assert judged.explorable is False
        assert judged.concept_type == ConceptType.GENERIC_TERM

    async def test_is_deterministic(self):
        a = await MockLLMProvider().validate_concepts(RESPONSE, CANDIDATES)
        b = await MockLLMProvider().validate_concepts(RESPONSE, CANDIDATES)
        assert a.model_dump() == b.model_dump()

    async def test_empty_candidates(self):
        assert (await MockLLMProvider().validate_concepts(RESPONSE, [])).concepts == []

    async def test_assigns_types(self):
        result = await MockLLMProvider().validate_concepts(
            RESPONSE, ["Transformer", "Encoder", "GPU", "OpenAI"]
        )
        by_term = {c.term: c.concept_type for c in result.concepts}
        assert by_term["Transformer"] == ConceptType.ARCHITECTURE
        assert by_term["Encoder"] == ConceptType.COMPONENT
        assert by_term["GPU"] == ConceptType.TECHNOLOGY
        assert by_term["OpenAI"] == ConceptType.ORGANIZATION


# --- valid output --------------------------------------------------------


class TestValidOutput:
    async def test_parses_a_well_formed_payload(self):
        client = StubClient(payload([item("Transformer"), item("Encoder")]))
        result = await provider_with(client).validate_concepts(
            RESPONSE, ["Transformer", "Encoder"]
        )
        assert isinstance(result, ConceptValidationResult)
        assert {c.term for c in result.explorable} == {"Transformer", "Encoder"}

    async def test_unknown_concept_type_degrades_to_other(self):
        """One bad label must not lose the whole batch."""
        client = StubClient(payload([item("Transformer", concept_type="wizardry")]))
        result = await provider_with(client).validate_concepts(RESPONSE, ["Transformer"])
        assert result.concepts[0].concept_type == ConceptType.OTHER

    async def test_boundary_confidences_are_accepted(self):
        client = StubClient(
            payload([item("Transformer", confidence=0.0), item("Encoder", confidence=1.0)])
        )
        result = await provider_with(client).validate_concepts(
            RESPONSE, ["Transformer", "Encoder"]
        )
        assert {c.confidence for c in result.concepts} == {0.0, 1.0}


# --- malformed output ----------------------------------------------------


class TestMalformedOutput:
    @pytest.mark.parametrize(
        "content",
        [
            "not json at all",
            "{broken",
            "",
            "[]",                       # array, not an object
            '"a string"',
            '{"wrong_key": []}',        # missing 'concepts'
            '{"concepts": "not a list"}',
            '{"concepts": [42]}',       # item is not an object
        ],
    )
    async def test_malformed_payloads_raise(self, content):
        client = StubClient(content)
        with pytest.raises(LLMResponseError):
            await provider_with(client).validate_concepts(RESPONSE, ["Transformer"])

    async def test_empty_message_raises(self):
        with pytest.raises(LLMResponseError):
            await provider_with(StubClient(None)).validate_concepts(RESPONSE, ["X"])

    async def test_no_choices_raises(self):
        client = StubClient(payload([item("X")]), choices=False)
        with pytest.raises(LLMResponseError):
            await provider_with(client).validate_concepts(RESPONSE, ["X"])

    async def test_malformed_output_is_not_retried(self):
        """Deterministic failures must not burn quota on retries."""
        client = StubClient("not json")
        with pytest.raises(LLMResponseError):
            await provider_with(client, max_retries=3).validate_concepts(RESPONSE, ["X"])
        assert client.calls == 1


# --- invalid confidence --------------------------------------------------


class TestInvalidConfidence:
    @pytest.mark.parametrize("bad", [1.5, -0.1, 2, -3, 100])
    async def test_out_of_range_confidence_raises(self, bad):
        client = StubClient(payload([item("Transformer", confidence=bad)]))
        with pytest.raises(LLMResponseError):
            await provider_with(client).validate_concepts(RESPONSE, ["Transformer"])

    async def test_non_numeric_confidence_raises(self):
        client = StubClient(payload([item("Transformer", confidence="high")]))
        with pytest.raises(LLMResponseError):
            await provider_with(client).validate_concepts(RESPONSE, ["Transformer"])

    @pytest.mark.parametrize("bad", [1.5, -0.1, float("nan")])
    def test_schema_rejects_at_the_model_boundary(self, bad):
        with pytest.raises(ValidationError):
            concept("X", confidence=bad)

    def test_nan_is_rejected(self):
        """NaN passes ge/le silently and would poison every threshold."""
        with pytest.raises(ValidationError):
            concept("X", confidence=float("nan"))


# --- hallucinated candidates --------------------------------------------


class TestHallucination:
    def test_invented_concept_is_dropped(self):
        kept = reconcile_with_candidates(
            [concept("Transformer"), concept("Quantum Blockchain")],
            ["Transformer"],
        )
        assert [c.term for c in kept] == ["Transformer"]

    async def test_dropped_end_to_end(self):
        client = StubClient(payload([item("Transformer"), item("Telepathy Engine")]))
        result = await provider_with(client).validate_concepts(RESPONSE, ["Transformer"])
        assert "Telepathy Engine" not in {c.term for c in result.concepts}

    def test_spelling_variants_are_not_hallucinations(self):
        """"Self-Attention" for the candidate "self attention" is correct.

        Strict string matching would discard it — the reconciler matches on the
        normalization key instead.
        """
        kept = reconcile_with_candidates([concept("Self-Attention")], ["self attention"])
        assert len(kept) == 1
        assert kept[0].term == "self attention"  # the term as supplied

    def test_expansion_can_be_enabled(self):
        kept = reconcile_with_candidates(
            [concept("Transformer"), concept("Invented")],
            ["Transformer"],
            allow_expansion=True,
        )
        assert {c.term for c in kept} == {"Transformer", "Invented"}

    def test_omitted_candidates_are_carried_through_as_rejected(self):
        """Rejected and never-judged must not be indistinguishable."""
        kept = reconcile_with_candidates([concept("Transformer")], ["Transformer", "Token"])
        token = next(c for c in kept if c.term == "Token")
        assert token.explorable is False
        assert "Not returned" in token.reason

    def test_result_is_total_over_the_input(self):
        kept = reconcile_with_candidates([concept("A")], ["A", "B", "C"])
        assert {c.term for c in kept} == {"A", "B", "C"}

    def test_duplicate_judgements_collapse(self):
        kept = reconcile_with_candidates(
            [concept("Transformer"), concept("transformers")], ["Transformer"]
        )
        assert len(kept) == 1


# --- timeout -------------------------------------------------------------


class TestTimeout:
    async def test_timeout_raises_llm_timeout_error(self):
        client = StubClient(payload([item("X")]), delay=0.3)
        with pytest.raises(LLMTimeoutError):
            await provider_with(client, timeout=0.05).validate_concepts(RESPONSE, ["X"])

    async def test_timeout_is_retried(self):
        client = StubClient(payload([item("X")]), delay=0.3)
        with pytest.raises(LLMTimeoutError):
            await provider_with(client, timeout=0.02, max_retries=2).validate_concepts(
                RESPONSE, ["X"]
            )
        assert client.calls == 3  # initial + 2 retries

    async def test_mock_latency_can_be_simulated(self):
        result = await MockLLMProvider(latency=0.01).validate_concepts(RESPONSE, ["X"])
        assert len(result) == 1


# --- provider failure ----------------------------------------------------


class TestProviderFailure:
    async def test_transport_error_becomes_provider_error(self):
        client = StubClient(error=ConnectionError("connection reset"))
        with pytest.raises(LLMProviderError):
            await provider_with(client).validate_concepts(RESPONSE, ["X"])

    async def test_transient_failure_is_retried(self):
        client = StubClient(error=RuntimeError("503"))
        with pytest.raises(LLMProviderError):
            await provider_with(client, max_retries=2).validate_concepts(RESPONSE, ["X"])
        assert client.calls == 3

    def test_missing_api_key_fails_fast(self, monkeypatch):
        monkeypatch.setattr("app.core.config.settings.llm_api_key", None)
        with pytest.raises(LLMProviderError, match="LLM_API_KEY"):
            OpenAIProvider()

    async def test_no_candidates_short_circuits_without_calling(self):
        client = StubClient(error=RuntimeError("must not be called"))
        result = await provider_with(client).validate_concepts(RESPONSE, [])
        assert result.concepts == []
        assert client.calls == 0


# --- prompt & schema -----------------------------------------------------


class TestPromptContract:
    def test_schema_is_strict_mode_compatible(self):
        schema = build_json_schema()
        items = schema["properties"]["concepts"]["items"]
        assert items["additionalProperties"] is False
        assert set(items["required"]) == set(items["properties"])

    def test_schema_enum_matches_the_concept_type_enum(self):
        enum = build_json_schema()["properties"]["concepts"]["items"]["properties"][
            "concept_type"
        ]["enum"]
        assert set(enum) == {t.value for t in ConceptType}

    def test_user_prompt_numbers_every_candidate(self):
        prompt = build_user_prompt(RESPONSE, CANDIDATES)
        for i, c in enumerate(CANDIDATES, 1):
            assert f"{i}. {c}" in prompt

    def test_factory_returns_the_configured_provider(self):
        assert isinstance(get_provider("mock"), MockLLMProvider)
        with pytest.raises(ValueError):
            get_provider("nonexistent")


class TestCompoundGenericity:
    """A compound inherits its head noun's emptiness."""

    @pytest.mark.parametrize(
        "term", ["Useful Information", "Learning Process", "Important Thing",
                 "General Approach", "Key Aspect"],
    )
    async def test_qualified_generic_is_rejected(self, term):
        result = await MockLLMProvider().validate_concepts(RESPONSE, [term])
        judged = result.concepts[0]
        assert judged.explorable is False
        assert judged.concept_type == ConceptType.GENERIC_TERM

    @pytest.mark.parametrize(
        "term", ["Attention Mechanism", "Gradient Descent Optimization",
                 "Contextual Representation", "Neural Network Architecture"],
    )
    async def test_real_compounds_survive(self, term):
        result = await MockLLMProvider().validate_concepts(RESPONSE, [term])
        assert result.concepts[0].explorable is True


class TestTopicRelevance:
    """The topic is what lets the validator judge relevance, not just plausibility.

    Added when generated courses produced concepts like "Solid Understanding":
    without the user's question, the model can only ask "does this look
    technical?" — never "would someone exploring THIS want to click it?".
    """

    def test_prompt_carries_the_topic(self):
        prompt = build_user_prompt(RESPONSE, CANDIDATES, topic="What is GDP?")
        assert "What is GDP?" in prompt
        assert "TOPIC" in prompt

    def test_prompt_omits_the_topic_block_when_absent(self):
        """A caller with no topic must still get a valid prompt."""
        prompt = build_user_prompt(RESPONSE, CANDIDATES)
        assert "TOPIC THE READER ASKED ABOUT" not in prompt
        for i, c in enumerate(CANDIDATES, 1):
            assert f"{i}. {c}" in prompt

    def test_system_prompt_describes_categories_not_word_lists(self):
        """Scaffolding is rejected as a described class, so it generalises.

        A hardcoded list cannot be completed — every register invents new
        filler — so the prompt must describe the category instead.
        """
        from app.llm.prompts import SYSTEM_PROMPT

        assert (
            "language about the lesson rather than the subject"
            in SYSTEM_PROMPT.lower()
        )
        for hardcoded in ("solid understanding", "quick recap", "transformer", "gdp"):
            assert hardcoded not in SYSTEM_PROMPT.lower()

    async def test_providers_accept_the_topic_argument(self):
        """Both providers satisfy the widened Protocol."""
        result = await MockLLMProvider().validate_concepts(
            RESPONSE, ["Transformer"], "What is a Transformer?"
        )
        assert len(result) == 1

    async def test_topic_reaches_the_provider_call(self):
        client = StubClient(payload([item("Transformer")]))
        provider = provider_with(client)
        captured = {}

        original = provider._call

        async def spy(response, candidates, topic=None, **kwargs):
            captured["topic"] = topic
            return await original(response, candidates, topic, **kwargs)

        provider._call = spy
        await provider.validate_concepts(RESPONSE, ["Transformer"], "What is X?")
        assert captured["topic"] == "What is X?"


class TestModelFallback:
    """The chain the parent app already has, now in the NLP service."""

    def test_chain_is_primary_then_fallbacks(self):
        p = OpenAIProvider(api_key="k", model="primary")
        p.models = ["primary", "second", "third"]
        assert p.models[0] == "primary"

    def test_rate_limit_falls_back(self):
        assert OpenAIProvider._should_fall_back(Exception("429 rate limit reached"))
        assert OpenAIProvider._should_fall_back(Exception("model_not_found"))
        assert OpenAIProvider._should_fall_back(Exception("503 over capacity"))

    def test_bad_request_does_not(self):
        """A malformed request fails identically on every model — don't burn the chain."""
        assert not OpenAIProvider._should_fall_back(Exception("400 invalid api key"))
        assert not OpenAIProvider._should_fall_back(Exception("context length exceeded"))

    async def test_second_model_serves_when_first_is_rate_limited(self):
        p = provider_with(StubClient(payload([item("Transformer")])))
        p.models = ["down", "up"]
        used = []

        async def flaky(response, candidates, topic=None, model=None):
            used.append(model)
            if model == "down":
                raise RuntimeError("429 rate limit reached")
            return payload([item("Transformer")])

        p._call = flaky
        result = await p.validate_concepts(RESPONSE, ["Transformer"], None)

        assert used == ["down", "up"]
        assert len(result) == 1

    async def test_single_model_still_raises(self):
        p = provider_with(StubClient(payload([])))
        p.models = ["only"]

        async def dead(response, candidates, topic=None, model=None):
            raise RuntimeError("429 rate limit reached")

        p._call = dead
        with pytest.raises(LLMProviderError):
            await p.validate_concepts(RESPONSE, ["Transformer"], None)


class TestRetryTimesFallback:
    """Retries and the model chain multiply — the bound matters."""

    async def test_each_model_gets_its_own_retry_budget(self):
        """2 retries over 3 models is 9 upstream calls on a total outage.

        Bounded and deliberate: a model that is merely saturated deserves its
        retries before the chain gives up on it. Documented here so the
        multiplication is a decision rather than a surprise in a bill.
        """
        client = StubClient(error=RuntimeError("503"))
        p = provider_with(client, max_retries=2)
        p.models = ["a", "b", "c"]

        with pytest.raises(LLMProviderError):
            await p.validate_concepts(RESPONSE, ["X"])

        assert client.calls == 9


class TestCandidateBatching:
    """200+ candidates in one request is what broke the real provider."""

    async def test_large_list_is_split(self):
        seen = []

        p = provider_with(StubClient(payload([])))
        p.batch_size = 10

        async def fake(response, candidates, topic=None):
            seen.append(list(candidates))
            return ConceptValidationResult(
                concepts=[ConceptCandidate(**item(c)) for c in candidates]
            )

        p._validate_batch = fake
        result = await p.validate_concepts(RESPONSE, [f"t{i}" for i in range(25)])

        assert [len(b) for b in seen] == [10, 10, 5]
        # Order survives the split, so callers can still zip against input.
        assert [c.term for c in result.concepts] == [f"t{i}" for i in range(25)]

    async def test_small_list_is_not_split(self):
        calls = []
        p = provider_with(StubClient(payload([])))
        p.batch_size = 40

        async def fake(response, candidates, topic=None):
            calls.append(candidates)
            return ConceptValidationResult(concepts=[])

        p._validate_batch = fake
        await p.validate_concepts(RESPONSE, ["a", "b"])
        assert len(calls) == 1

    async def test_one_bad_batch_does_not_lose_the_others(self):
        """A partial concept list beats none — the whole point of splitting."""
        p = provider_with(StubClient(payload([])))
        p.batch_size = 2

        async def flaky(response, candidates, topic=None):
            if "boom" in candidates:
                raise LLMProviderError("batch exploded")
            return ConceptValidationResult(
                concepts=[ConceptCandidate(**item(c)) for c in candidates]
            )

        p._validate_batch = flaky
        result = await p.validate_concepts(RESPONSE, ["a", "b", "boom", "d", "e", "f"])

        assert [c.term for c in result.concepts] == ["a", "b", "e", "f"]

    async def test_every_batch_failing_still_raises(self):
        p = provider_with(StubClient(payload([])))
        p.batch_size = 2

        async def dead(response, candidates, topic=None):
            raise LLMProviderError("down")

        p._validate_batch = dead
        with pytest.raises(LLMProviderError, match="batches failed"):
            await p.validate_concepts(RESPONSE, ["a", "b", "c", "d"])
