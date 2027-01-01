"""Thin judge interface and deterministic deliverable check helper."""

from __future__ import annotations

from typing import Protocol


class JudgeGate(Protocol):
    """Protocol for independent judges that score artifacts before handoff."""

    judge_id: str

    def evaluate(self, content: str) -> tuple[bool, float, list[str]]:
        """Return (passed, score_out_of_10, plain_language_reasons)."""
        ...


def evaluate_deliverable_rules(
    content: str,
    *,
    required_phrases: list[str] | None = None,
    banned_phrases: list[str] | None = None,
    min_words: int = 20,
    pass_score: float = 7.0,
) -> tuple[bool, float, list[str]]:
    """Deterministic rule-based deliverable scorer used in demos and tests."""
    reasons: list[str] = []
    score = 10.0
    lower = content.lower()
    words = len(content.split())

    if words < min_words:
        score -= 2.5
        reasons.append(f"Too short ({words} words; need at least {min_words}).")

    for phrase in required_phrases or []:
        if phrase.lower() not in lower:
            score -= 2.0
            reasons.append(f"Missing required detail: '{phrase}'.")

    for banned in banned_phrases or []:
        if banned.lower() in lower:
            score -= 2.5
            reasons.append(f"Contains disallowed wording: '{banned}'.")

    score = max(0.0, round(score, 2))
    passed = score >= pass_score and not reasons
    if passed:
        reasons.append("All required proof items present and no disallowed wording found.")
    return passed, score, reasons
