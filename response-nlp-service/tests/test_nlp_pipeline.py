"""End-to-end pipeline: dedup, filtering, positions, determinism."""

from __future__ import annotations

import pytest

from app.nlp.candidate_filter import is_noise, strip_leading_determiner
from app.nlp.normalizer import normalization_key
from app.nlp.pipeline import CandidateExtractor, extract_candidates
from app.schemas.candidate import (
    CandidateExtractionResult,
    CandidateSource,
    CandidateTerm,
)

SPEC_TEXT = (
    "Transformers use self-attention to model relationships between\n"
    "tokens. The encoder creates contextual representations."
)


@pytest.fixture(scope="module")
def extractor():
    return CandidateExtractor()


# --- 6. deduplication ----------------------------------------------------


class TestDeduplication:
    def test_no_duplicate_terms(self, extractor):
        result = extractor.extract(SPEC_TEXT)
        assert len(result.terms) == len(set(result.terms))

    def test_no_two_candidates_share_a_normalization_key(self, extractor):
        """The stronger property: "Self-Attention" and "self attention" cannot
        both survive, even though they are different strings."""
        result = extractor.extract(SPEC_TEXT)
        keys = [normalization_key(c.term) for c in result.candidates]
        assert len(keys) == len(set(keys))

    def test_case_variants_collapse_across_a_document(self, extractor):
        text = (
            "Transformers changed NLP. A transformer uses attention. "
            "The TRANSFORMER architecture is deep."
        )
        result = extractor.extract(text)
        assert sum(1 for t in result.terms if t == "Transformer") == 1

    def test_repeated_mentions_keep_the_first_position(self, extractor):
        text = "The encoder is useful. The encoder creates representations."
        result = extractor.extract(text)
        encoder = [c for c in result.candidates if c.term == "Encoder"]
        assert len(encoder) == 1
        assert encoder[0].start_position == text.index("encoder")

    def test_higher_priority_source_wins(self, extractor):
        """A term found by several extractors is attributed to the most
        specific one, not to whichever ran last."""
        result = extractor.extract("The self-attention mechanism is powerful.")
        term = next(c for c in result.candidates if c.term == "Self-Attention Mechanism")
        assert term.source == CandidateSource.TERMINOLOGY


# --- 7. filtering --------------------------------------------------------


class TestFiltering:
    @pytest.mark.parametrize(
        "noise", ["the", "a", "thing", "way", "part", "result", "information",
                  "something", "it", "this"],
    )
    def test_spec_noise_words_are_rejected(self, noise):
        assert is_noise(noise) is True

    @pytest.mark.parametrize(
        "term", ["transformer", "self-attention", "neural network", "encoder",
                 "GPU", "backpropagation", "gradient descent"],
    )
    def test_technical_terms_survive(self, term):
        assert is_noise(term) is False

    @pytest.mark.parametrize(
        "junk", ["...", "!!!", "---", "42", "3.14", "100%", "http://example.com",
                 "https://a.io/b", "www.site.com", "user@example.com", "x", ""],
    )
    def test_punctuation_urls_numbers_rejected(self, junk):
        assert is_noise(junk) is True

    def test_noise_words_absent_from_pipeline_output(self, extractor):
        text = "The thing is that this way of doing the result gives information."
        terms_lower = {t.lower() for t in extractor.extract(text).terms}
        assert not terms_lower & {"thing", "way", "result", "information", "the", "this"}

    def test_urls_absent_from_pipeline_output(self, extractor):
        result = extractor.extract("Read https://arxiv.org/abs/1706.03762 about Transformers.")
        assert not any("http" in t.lower() or "arxiv" in t.lower() for t in result.terms)

    def test_phrase_containing_a_generic_word_survives(self):
        """"attention mechanism" must not die because "mechanism" is generic."""
        assert is_noise("attention mechanism") is False
        assert is_noise("learning process") is False

    def test_determiner_stripping(self):
        assert strip_leading_determiner("the encoder") == "encoder"
        assert strip_leading_determiner("a neural network") == "neural network"
        assert strip_leading_determiner("encoder") == "encoder"


# --- 8. character positions ---------------------------------------------


class TestCharacterPositions:
    def test_every_span_is_well_formed(self, extractor):
        for c in extractor.extract(SPEC_TEXT).candidates:
            assert c.start_position is not None
            assert c.end_position is not None
            assert 0 <= c.start_position < c.end_position <= len(SPEC_TEXT)

    def test_spans_point_at_real_surface_text(self, extractor):
        """The offsets must slice to the *surface* form.

        They deliberately do not equal `term`: the text may read
        "Transformers" where the canonical term is "Transformer". What must
        hold is that the slice is non-empty, untrimmed text — otherwise a UI
        highlight lands on the wrong characters.
        """
        for c in extractor.extract(SPEC_TEXT).candidates:
            surface = SPEC_TEXT[c.start_position : c.end_position]
            assert surface == surface.strip() != ""

    def test_normalized_term_and_surface_share_an_identity(self, extractor):
        """Every span's surface text must normalize back to its own term.

        This is the invariant that proves positions were not shifted onto a
        neighbouring token during determiner-stripping.
        """
        for c in extractor.extract(SPEC_TEXT).candidates:
            surface = SPEC_TEXT[c.start_position : c.end_position]
            assert normalization_key(surface) == normalization_key(c.term)

    def test_known_offsets(self, extractor):
        text = "Transformers use self-attention."
        result = extractor.extract(text)
        by_term = {c.term: c for c in result.candidates}
        assert by_term["Transformer"].start_position == 0
        assert by_term["Transformer"].end_position == 12
        assert by_term["Self-Attention"].start_position == text.index("self-attention")

    def test_positions_survive_newlines(self, extractor):
        """SPEC_TEXT wraps mid-sentence; offsets must count the newline."""
        result = extractor.extract(SPEC_TEXT)
        encoder = next(c for c in result.candidates if c.term == "Encoder")
        assert SPEC_TEXT[encoder.start_position : encoder.end_position] == "encoder"


# --- determinism & contract ---------------------------------------------


class TestDeterminism:
    def test_repeated_runs_are_identical(self, extractor):
        a = extractor.extract(SPEC_TEXT)
        b = extractor.extract(SPEC_TEXT)
        assert a.model_dump() == b.model_dump()

    def test_two_extractors_agree(self):
        assert (
            CandidateExtractor().extract(SPEC_TEXT).terms
            == CandidateExtractor().extract(SPEC_TEXT).terms
        )

    def test_output_is_in_document_order(self, extractor):
        positions = [c.start_position for c in extractor.extract(SPEC_TEXT).candidates]
        assert positions == sorted(positions)


class TestContract:
    def test_empty_and_whitespace_input(self, extractor):
        assert extractor.extract("").candidates == []
        assert extractor.extract("   \n  ").candidates == []

    def test_result_shape(self, extractor):
        result = extractor.extract(SPEC_TEXT)
        assert isinstance(result, CandidateExtractionResult)
        assert all(isinstance(c, CandidateTerm) for c in result.candidates)
        assert all(c.source in set(CandidateSource) for c in result.candidates)

    def test_module_level_entry_point(self):
        assert extract_candidates(SPEC_TEXT).candidates

    def test_span_validation_rejects_half_set_offsets(self):
        with pytest.raises(ValueError):
            CandidateTerm(term="x", source=CandidateSource.NOUN, start_position=5)

    def test_span_validation_rejects_inverted_offsets(self):
        with pytest.raises(ValueError):
            CandidateTerm(
                term="x", source=CandidateSource.NOUN,
                start_position=10, end_position=3,
            )

    def test_spec_example_yields_the_expected_concepts(self, extractor):
        """The worked example from the batch specification."""
        found = set(extractor.extract(SPEC_TEXT).terms)
        assert {"Transformer", "Self-Attention", "Encoder"} <= found
        assert any("Representation" in t for t in found)


class TestMarkdownArtifacts:
    """LLM responses are markdown; the formatting must not become concepts.

    Found in production data: "## Module", "# Output Layer", "* Plan" and
    "(e.g., FTC Rule" were all stored as concepts. spaCy has no idea "#" is a
    heading marker rather than a word, so no amount of POS tagging catches it.
    """

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("## Module 4", "Module 4"),
            ("# Output Layer", "Output Layer"),
            ("* Plan", "Plan"),
            ("1. Introduction", "Introduction"),
            ("> Note", "Note"),
            ("**Bold Term**", "Bold Term"),
            ("- Gradient Descent", "Gradient Descent"),
        ],
    )
    def test_markdown_is_stripped_not_stored(self, raw, expected):
        from app.nlp.normalizer import normalize

        assert normalize(raw) == expected

    @pytest.mark.parametrize(
        "fragment", ["(e.g., FTC Rule", "(open-access PDF", "[see below", "footnote)"],
    )
    def test_unbalanced_fragments_are_rejected(self, fragment):
        """A span cut mid-parenthetical is half a phrase, not a term."""
        assert is_noise(fragment) is True

    @pytest.mark.parametrize(
        "term", ["Backpropagation", "Gradient Descent", "Asymmetric Dominance"],
    )
    def test_real_terms_are_untouched(self, term):
        from app.nlp.normalizer import normalize

        assert is_noise(term) is False
        assert normalize(term) == term

    def test_markdown_only_input_is_noise(self):
        for junk in ("###", "***", "---", "|||"):
            assert is_noise(junk) is True

    def test_pipeline_output_has_no_markdown(self, extractor):
        """End to end, on markdown that mirrors a real LLM course response."""
        text = (
            "## Module 1: Backpropagation\n"
            "* Gradient descent optimization adjusts the weights.\n"
            "1. The **encoder** produces contextual representations.\n"
            "> See (e.g., Goodfellow et al.) for detail.\n"
        )
        terms = extractor.extract(text).terms
        assert terms
        for term in terms:
            assert not any(ch in term for ch in "#*`_~|[]"), f"markdown in {term!r}"
            assert not term.startswith("("), f"unbalanced fragment {term!r}"
        assert any("Backpropagation" in t for t in terms)
