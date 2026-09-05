"""The four extractors, each tested in isolation.

Deterministic: a fixed model, fixed sentences, no randomness, no network.
"""

from __future__ import annotations

import pytest

from app.nlp.entity_extractor import extract_entities
from app.nlp.noun_extractor import extract_nouns
from app.nlp.phrase_extractor import extract_noun_phrases
from app.nlp.pipeline import load_model
from app.nlp.terminology_extractor import build_matcher, extract_terminology
from app.schemas.candidate import CandidateSource

SPEC_TEXT = (
    "Transformers use self-attention to model relationships between\n"
    "tokens. The encoder creates contextual representations."
)


@pytest.fixture(scope="module")
def nlp():
    return load_model()


@pytest.fixture(scope="module")
def matcher(nlp):
    return build_matcher(nlp)


def terms(candidates) -> set[str]:
    return {c.term for c in candidates}


# --- 1. noun extraction --------------------------------------------------


class TestNounExtraction:
    def test_extracts_nouns_and_propns(self, nlp):
        found = terms(extract_nouns(nlp(SPEC_TEXT)))
        assert {"Transformer", "Encoder", "Token", "Relationship"} <= found

    def test_only_noun_pos_is_emitted(self, nlp):
        doc = nlp("The model quickly learns useful representations.")
        found = terms(extract_nouns(doc))
        assert "Model" in found and "Representation" in found
        # verbs / adverbs / adjectives must not appear
        assert not {"Learn", "Quickly", "Useful"} & found

    def test_source_is_tagged(self, nlp):
        for c in extract_nouns(nlp(SPEC_TEXT)):
            assert c.source == CandidateSource.NOUN

    def test_hyphen_fragments_are_not_emitted(self, nlp):
        """"self-attention" must not yield "Self" and "Attention" separately."""
        found = terms(extract_nouns(nlp("Transformers use self-attention here.")))
        assert "Self" not in found

    def test_stopwords_and_numbers_excluded(self, nlp):
        found = terms(extract_nouns(nlp("The model has 12 layers and 768 dimensions.")))
        assert not {"12", "768", "The"} & found
        assert "Layer" in found


# --- 2. noun phrases -----------------------------------------------------


class TestNounPhraseExtraction:
    def test_extracts_multiword_phrases(self, nlp, matcher):
        doc = nlp("A neural network architecture uses contextual representations.")
        found = terms(extract_noun_phrases(doc))
        assert any("Neural Network" in t for t in found)

    def test_determiner_is_stripped(self, nlp):
        """"the encoder" must become "Encoder", not "The Encoder"."""
        found = terms(extract_noun_phrases(nlp("The encoder creates output.")))
        assert "Encoder" in found
        assert not any(t.lower().startswith("the ") for t in found)

    def test_pronoun_chunks_are_skipped(self, nlp):
        found = terms(extract_noun_phrases(nlp("It uses them for this.")))
        assert not {"It", "Them", "This"} & found

    def test_source_is_tagged(self, nlp):
        for c in extract_noun_phrases(nlp(SPEC_TEXT)):
            assert c.source == CandidateSource.NOUN_PHRASE


# --- 3. named entities ---------------------------------------------------


class TestEntityExtraction:
    def test_extracts_organisations(self, nlp):
        doc = nlp("OpenAI and Google DeepMind published research on Transformers.")
        found = terms(extract_entities(doc))
        assert found, "expected at least one entity"
        assert any("Openai" in t or "OpenAI" in t or "Google" in t for t in found)

    def test_numeric_entity_labels_are_excluded(self, nlp):
        """DATE/PERCENT/CARDINAL are facts in a sentence, not concepts."""
        doc = nlp("In 2017 the model improved accuracy by 15 percent.")
        found = terms(extract_entities(doc))
        assert not {"2017", "15 Percent", "15"} & found

    def test_source_is_tagged(self, nlp):
        doc = nlp("OpenAI released GPT models.")
        for c in extract_entities(doc):
            assert c.source == CandidateSource.ENTITY


# --- 4. terminology ------------------------------------------------------


class TestTerminologyExtraction:
    @pytest.mark.parametrize(
        ("sentence", "expected"),
        [
            ("A convolutional neural network is powerful.", "Convolutional Neural Network"),
            ("This uses distributed computing.", "Distributed Computing"),
            ("The self-attention mechanism is key.", "Self-Attention Mechanism"),
            ("It applies gradient descent optimization.", "Gradient Descent Optimization"),
            ("We rely on supervised learning.", "Supervised Learning"),
            ("The model uses contextual representations.", "Contextual Representation"),
        ],
    )
    def test_patterns(self, nlp, matcher, sentence, expected):
        assert expected in terms(extract_terminology(nlp(sentence), matcher))

    def test_longest_match_wins(self, nlp, matcher):
        """"convolutional neural network" must not also yield "neural network"."""
        found = terms(
            extract_terminology(nlp("A convolutional neural network is powerful."), matcher)
        )
        assert "Convolutional Neural Network" in found
        assert "Neural Network" not in found

    def test_known_limitation_verb_final_sentences(self, nlp, matcher):
        """Documents a real en_core_web_sm failure rather than hiding it.

        In "A convolutional neural network works." the small model tags the
        verb "works" as NOUN and even chunks the whole clause as one noun
        phrase, so the term absorbs it. No POS or dependency signal separates
        them — the parse is simply wrong.

        Left as over-generation on purpose: this layer is a candidate
        generator, and a spurious candidate is discarded by the later judging
        stage, whereas contorting the patterns to special-case one parser error
        would cost correct matches elsewhere. Upgrading to en_core_web_trf
        would fix it; if that happens, this test fails and should be deleted.
        """
        doc = nlp("A convolutional neural network works.")
        assert doc[4].text == "works"
        assert doc[4].pos_ == "NOUN"  # the mistag itself
        assert "Convolutional Neural Network Work" in terms(
            extract_terminology(doc, matcher)
        )

    def test_participle_pattern_is_load_bearing(self, nlp, matcher):
        """spaCy tags attributive past participles VERB/VBN, not ADJ.

        Without the VBN rule these terms are invisible to every ADJ pattern.
        """
        # Tagged in a sentence, not as a bare fragment: out of context spaCy
        # reads "distributed" as a past-tense VBD, which is not the case the
        # pattern targets.
        assert nlp("We use distributed computing.")[2].tag_ == "VBN"
        assert "Distributed Computing" in terms(
            extract_terminology(nlp("We use distributed computing."), matcher)
        )

    def test_source_is_tagged(self, nlp, matcher):
        for c in extract_terminology(nlp(SPEC_TEXT), matcher):
            assert c.source == CandidateSource.TERMINOLOGY
