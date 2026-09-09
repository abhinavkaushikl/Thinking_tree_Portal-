"""Small deterministic learner model, isolated for a future replacement."""

from __future__ import annotations


def next_mastery(current: float, *, exposure: bool = False, question: bool = False,
                 revisit: bool = False, exploration: bool = False) -> float:
    delta = 0.0
    if exposure:
        delta += 0.05
    if question:
        delta += 0.05
    if revisit:
        delta += 0.05
    if exploration:
        delta += 0.10
    return min(1.0, max(0.0, round(current + delta, 4)))


def status_for(mastery: float) -> str:
    if mastery >= 0.8:
        return "mastered"
    if mastery >= 0.5:
        return "familiar"
    if mastery > 0.05:
        return "learning"
    return "discovered"