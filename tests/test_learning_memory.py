from services.learning_memory_service import normalize_concept
from services.mastery_service import next_mastery, status_for


def test_concept_normalization_collapses_case_spacing_and_hyphens():
    values = {
        normalize_concept("Self Attention"),
        normalize_concept("self-attention"),
        normalize_concept(" SELF   ATTENTION "),
    }
    assert values == {"self-attention"}


def test_mastery_is_deterministic_and_clamped():
    assert next_mastery(0.0, exposure=True, exploration=True) == 0.15
    assert next_mastery(0.98, exposure=True, exploration=True) == 1.0
    assert status_for(0.05) == "discovered"
    assert status_for(0.5) == "familiar"
    assert status_for(0.8) == "mastered"
