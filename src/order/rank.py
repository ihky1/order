"""Anti-bias ranking: Jev's alignment, corrected for rarity and for "explains everything"."""

from __future__ import annotations

from dataclasses import dataclass
from math import log
from typing import Iterable, Sequence

from .candidates import Hypothesis
from .events import Event

LAMBDA_RARITY = 0.3
MU_GENERICNESS = 1.0
P_FLOOR = 1e-6
REFUTE_PENALTY = 5.0
MIN_REFUTE_GAP_SECONDS = 60


@dataclass(frozen=True)
class Ranked:
    id: str
    p: float
    rarity: float
    genericness: float
    score: float
    kinds: tuple[str, ...] = ()
    refuted: str | None = None


def _stats(kinds: tuple[str, ...], counts: dict[str, int], total: int) -> tuple[float, float]:
    if not kinds or not total:
        return 0.0, 0.0
    rarity = sum(log(total / max(counts.get(k, 1), 1)) for k in kinds) / len(kinds)
    genericness = sum(counts.get(k, 0) for k in kinds) / total
    return rarity, genericness


def temporal_refutations(
    hypotheses: Sequence[Hypothesis], events: Iterable[Event]
) -> dict[str, str]:
    """Candidates whose evidence is over before another candidate's evidence begins.

    Complete temporal separation means the cause cannot produce the later events, whatever the
    story says. This is the mechanical anti-bias check; it needs no domain knowledge.
    """
    event_list = list(events)
    spans: dict[str, tuple] = {}
    for h in hypotheses:
        stamps = [e.timestamp for e in event_list if e.kind in h.kinds]
        if stamps:
            spans[h.id] = (min(stamps), max(stamps))

    refuted: dict[str, str] = {}
    for h_id, (_, h_end) in spans.items():
        for other_id, (other_start, _) in spans.items():
            gap = (other_start - h_end).total_seconds()
            if h_id != other_id and gap >= MIN_REFUTE_GAP_SECONDS:
                refuted[h_id] = (
                    f"its evidence ends at {h_end:%H:%M}, before {other_id!r} evidence starts "
                    f"at {other_start:%H:%M} — it cannot produce those events"
                )
                break
    return refuted


def rank(
    hypotheses: Sequence[Hypothesis],
    probabilities: dict[str, float],
    events: Iterable[Event],
    lam: float = LAMBDA_RARITY,
    mu: float = MU_GENERICNESS,
) -> list[Ranked]:
    event_list = list(events)
    counts: dict[str, int] = {}
    total = 0
    for e in event_list:
        counts[e.kind] = counts.get(e.kind, 0) + 1
        total += 1

    refuted = temporal_refutations(hypotheses, event_list)
    ranked = []
    for h in hypotheses:
        p = max(float(probabilities.get(h.id, 0.0)), P_FLOOR)
        rarity, genericness = _stats(h.kinds, counts, total)
        reason = refuted.get(h.id)
        ranked.append(
            Ranked(
                id=h.id,
                p=p,
                rarity=rarity,
                genericness=genericness,
                score=log(p) + lam * rarity - mu * genericness - (REFUTE_PENALTY if reason else 0.0),
                kinds=h.kinds,
                refuted=reason,
            )
        )
    return sorted(ranked, key=lambda r: (-r.score, r.id))


def too_easy(explains_all: float, ranked: Sequence[Ranked], threshold: float = 0.7, floor: float = 0.2) -> str | None:
    """The obvious explanation accounts for everything while a rare candidate still holds probability."""
    if explains_all <= threshold:
        return None
    rare = [r for r in ranked if r.p >= floor]
    if not rare:
        return None
    return max(rare, key=lambda r: (r.rarity, -r.genericness)).id


def promote(ranked: Sequence[Ranked], promoted_id: str | None) -> list[Ranked]:
    if not promoted_id:
        return list(ranked)
    return sorted(ranked, key=lambda r: (r.id != promoted_id, -r.score, r.id))


def probabilities_from_choice(answer: dict) -> dict[str, float]:
    """`best_explanation` answer -> {candidate_id: probability}."""
    probs = answer.get("probabilities")
    if not isinstance(probs, dict):
        raise ValueError("choice answer without probabilities")
    return {str(k): float(v) for k, v in probs.items()}
