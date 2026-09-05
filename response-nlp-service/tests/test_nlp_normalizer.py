"""Normalization and the identity key."""

from __future__ import annotations

import pytest

from app.nlp.normalizer import normalization_key, normalize, singularize


class TestNormalize:
    @pytest.mark.parametrize(
        "surface",
        ["Transformers", "transformer", "TRANSFORMER", "transformers", "  Transformer  "],
    )
    def test_transformer_variants_collapse(self, surface):
        """The exact case the spec calls out."""
        assert normalize(surface) == "Transformer"

    @pytest.mark.parametrize(
        "surface",
        ["self attention", "Self Attention", "self-attention", "SELF-ATTENTION",
         "Self-attention", "self  attention"],
    )
    def test_self_attention_variants_collapse(self, surface):
        assert normalize(surface) == "Self-Attention"

    @pytest.mark.parametrize(
        ("surface", "expected"),
        [
            ("neural networks", "Neural Network"),
            ("neural network architecture", "Neural Network Architecture"),
            ("contextual representations", "Contextual Representation"),
            ("distributed computing", "Distributed Computing"),
            ("multi head attention", "Multi-Head Attention"),
            ("word embeddings", "Word Embedding"),
        ],
    )
    def test_phrases(self, surface, expected):
        assert normalize(surface) == expected

    @pytest.mark.parametrize(
        ("surface", "expected"),
        [("gpu", "GPU"), ("nlp", "NLP"), ("bert", "BERT"),
         ("pytorch", "PyTorch"), ("BERT", "BERT")],
    )
    def test_known_casings_are_preserved(self, surface, expected):
        assert normalize(surface) == expected

    def test_empty_input(self):
        assert normalize("") == ""
        assert normalize("   ") == ""

    def test_is_idempotent(self):
        """normalize(normalize(x)) == normalize(x) — required for stable keys."""
        for surface in ["Transformers", "self attention", "neural networks", "gpu"]:
            once = normalize(surface)
            assert normalize(once) == once


class TestSingularize:
    @pytest.mark.parametrize(
        ("plural", "singular"),
        [("transformers", "transformer"), ("networks", "network"),
         ("embeddings", "embedding"), ("policies", "policy"),
         ("classes", "class"), ("indices", "index"), ("matrices", "matrix")],
    )
    def test_plurals(self, plural, singular):
        assert singularize(plural).lower() == singular

    @pytest.mark.parametrize(
        "word", ["analysis", "bias", "data", "series", "physics", "status", "corpus"],
    )
    def test_invariant_nouns_are_untouched(self, word):
        """Guards against "analysi", "bia", "serie"."""
        assert singularize(word) == word


class TestNormalizationKey:
    def test_variants_share_a_key(self):
        keys = {normalization_key(s) for s in
                ["self attention", "Self-Attention", "SELF ATTENTION", "self_attention"]}
        assert len(keys) == 1

    def test_different_concepts_keep_different_keys(self):
        """The conservative half: near-synonyms must NOT merge."""
        assert normalization_key("self-attention") != normalization_key("cross-attention")
        assert normalization_key("encoder") != normalization_key("decoder")
        assert normalization_key("neural network") != normalization_key("bayesian network")

    def test_key_is_never_displayed_form(self):
        assert normalization_key("Self-Attention") == "selfattention"


class TestIdentifiers:
    """Codes, model numbers and standards must survive verbatim.

    Found in review: the hyphen rule that correctly turns "self attention" into
    "Self-Attention" was destroying every part number and standard it touched —
    IC-0909 became "Ic 0909", SHA-256 became "Sha 256", CVE-2021-44228 became
    "Cve 2021 44228". A reader who wants to click a code needs the exact string.
    """

    @pytest.mark.parametrize(
        "code",
        [
            "IC-0909", "GPT-4", "SHA-256", "CVE-2021-44228", "RFC 2616",
            "ISO 27001", "T5", "BRCA1", "IPv6", "BERT-base", "H.264",
        ],
    )
    def test_codes_pass_through_unchanged(self, code):
        assert normalize(code) == code

    @pytest.mark.parametrize("name", ["A*", "C++", "C#", "F#"])
    def test_operator_suffixed_names_survive(self, name):
        """A* is a search algorithm; stripping the asterisk gives "A"."""
        assert normalize(name) == name

    @pytest.mark.parametrize(
        ("shouted", "expected"),
        [("TRANSFORMER", "Transformer"), ("SELF-ATTENTION", "Self-Attention")],
    )
    def test_shouting_is_still_normalised(self, shouted, expected):
        """The acronym rule must not swallow ordinary words in caps.

        Bounded at 6 characters and anchored to the whole token, so a long
        all-caps word is emphasis rather than an initialism.
        """
        assert normalize(shouted) == expected

    def test_identifiers_are_detected_per_token(self):
        """A mixed phrase counts as an identifier if any token is one."""
        from app.nlp.normalizer import is_identifier

        assert is_identifier("ISO 27001 standard") is True
        assert is_identifier("self attention") is False

    def test_markdown_is_not_mistaken_for_an_operator_name(self):
        """"Term**" is a stray emphasis marker, not a language called Term."""
        assert normalize("**Bold Term**") == "Bold Term"
        assert normalize("*italic*") == "Italic"
