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
    """Rarity (mean log inverse frequency) and genericness (share of the timeline) of a candidate."""
    if not kinds or not total:
        return 0.0, 0.0
    rarity = sum(log(total / max(counts.get(k, 1), 1)) for k in kinds) / len(kinds)
    genericness = sum(counts.get(k, 0) for k in kinds) / total
    return rarity, genericness


def temporal_refutations(
    hypotheses: Sequence[Hypothesis], events: Iterable[Event], anchor: str
) -> dict[str, str]:
    """Candidates whose evidence is over before the leading explanation's evidence begins.

    Anchored on the leading candidate on purpose: with two sequential incidents, the earlier one
    would otherwise be 'refuted' by the later one even though it explains its own phase. What we
    reject is a cause that cannot have produced the events the leading story rests on.
    """
    event_list = list(events)
    spans: dict[str, tuple] = {}
    for h in hypotheses:
        stamps = [e.timestamp for e in event_list if e.kind in h.kinds]
        if stamps:
            spans[h.id] = (min(stamps), max(stamps))
    if anchor not in spans:
        return {}
    anchor_start = spans[anchor][0]

    refuted: dict[str, str] = {}
    for h_id, (_, h_end) in spans.items():
        if h_id == anchor:
            continue
        if (anchor_start - h_end).total_seconds() >= MIN_REFUTE_GAP_SECONDS:
            refuted[h_id] = (
                f"its evidence ends at {h_end:%H:%M}, before the leading explanation's evidence "
                f"starts at {anchor_start:%H:%M} — it cannot produce those events"
            )
    return refuted


def rank(
    hypotheses: Sequence[Hypothesis],
    probabilities: dict[str, float],
    events: Iterable[Event],
    lam: float = LAMBDA_RARITY,
    mu: float = MU_GENERICNESS,
    explains_all: float | None = None,
) -> list[Ranked]:
    """Base score = log p + λ·rarity − μ·genericness.

    Refutations are judged against the best base score, not against each other. When
    `explains_all` is given the too-easy rule is applied here, so verification and the
    result agree on which candidate is first.
    """
    missing = [h.id for h in hypotheses if h.id not in probabilities]
    if missing:
        raise ValueError(f"no probability for candidate(s): {', '.join(missing)}")
    event_list = list(events)
    counts: dict[str, int] = {}
    total = 0
    for e in event_list:
        counts[e.kind] = counts.get(e.kind, 0) + 1
        total += 1

    def score_for(h: Hypothesis, reason: str | None) -> float:
        """One candidate's score; a refutation subtracts a fixed penalty instead of zeroing the score."""
        p = max(float(probabilities.get(h.id, 0.0)), P_FLOOR)
        rarity, genericness = _stats(h.kinds, counts, total)
        return log(p) + lam * rarity - mu * genericness - (REFUTE_PENALTY if reason else 0.0)

    # Two passes: the leading story is the best base score, then refutations are judged against it.
    base = sorted(hypotheses, key=lambda h: (-score_for(h, None), h.id))
    if not base:
        return []
    refuted = temporal_refutations(hypotheses, event_list, anchor=base[0].id)

    ranked = []
    for h in hypotheses:
        reason = refuted.get(h.id)
        rarity, genericness = _stats(h.kinds, counts, total)
        ranked.append(
            Ranked(
                id=h.id,
                p=max(float(probabilities.get(h.id, 0.0)), P_FLOOR),
                rarity=rarity,
                genericness=genericness,
                score=score_for(h, reason),
                kinds=h.kinds,
                refuted=reason,
            )
        )
    ordered = sorted(ranked, key=lambda r: (-r.score, r.id))
    if explains_all is None:
        return ordered
    return promote(ordered, too_easy(explains_all, ordered))


def too_easy(explains_all: float, ranked: Sequence[Ranked], threshold: float = 0.7, floor: float = 0.2) -> str | None:
    """The obvious explanation accounts for everything while a rare candidate still holds probability."""
    if explains_all <= threshold:
        return None
    rare = [r for r in ranked if r.p >= floor]
    if not rare:
        return None
    return max(rare, key=lambda r: (r.rarity, -r.genericness)).id


def promote(ranked: Sequence[Ranked], promoted_id: str | None) -> list[Ranked]:
    """Move the chosen candidate first and keep the rest by score; no-op when nothing is promoted."""
    if not promoted_id:
        return list(ranked)
    return sorted(ranked, key=lambda r: (r.id != promoted_id, -r.score, r.id))


def probabilities_from_choice(answer: dict) -> dict[str, float]:
    """`best_explanation` answer -> {candidate_id: probability}."""
    probs = answer.get("probabilities")
    if not isinstance(probs, dict):
        raise ValueError("choice answer without probabilities")
    return {str(k): float(v) for k, v in probs.items()}
