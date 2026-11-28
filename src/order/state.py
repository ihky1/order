"""Render a failure window as the state Jev sees: prose lines, named fields, token budget."""

from __future__ import annotations

import json

from .events import Event, timeline
from .scenario import Scenario

MAX_EVENTS = 60
MAX_MESSAGE = 160
TOKEN_BUDGET = 2500
PER_KIND = 3


def _line(n: int, e: Event) -> str:
    """One numbered timeline line; the bracket number is the only citation the reasoner can copy."""
    message = e.message if len(e.message) <= MAX_MESSAGE else e.message[: MAX_MESSAGE - 1] + "…"
    return f"[{n}] {e.timestamp:%H:%M:%S} [{e.source}] {e.entity}: {message}"


def _even(indexes: list[int], count: int) -> list[int]:
    """`count` evenly spaced picks; exact, so a truncated window is never short by one or two."""
    if count >= len(indexes) or count <= 0:
        return indexes[:count] if count > 0 else []
    if count == 1:
        return [indexes[0]]
    step = (len(indexes) - 1) / (count - 1)
    return [indexes[round(k * step)] for k in range(count)]


def render(
    scenario: Scenario,
    events: list[Event] | tuple[Event, ...],
    evidence_ids: tuple[str, ...] = (),
    max_events: int = MAX_EVENTS,
    budget: int = TOKEN_BUDGET,
) -> dict:
    """Evidence events are always kept; every kind gets a quota, then the rest is sampled evenly."""
    window = timeline(events, scenario.start, scenario.end)
    position = {e.record_id: i for i, e in enumerate(window)}

    keep = {position[r] for r in evidence_ids if r in position}
    if len(window) <= max_events:
        keep.update(range(len(window)))
    elif len(keep) < max_events:
        slots = max_events - len(keep)
        by_kind: dict[str, list[int]] = {}
        for i, event in enumerate(window):
            if i not in keep:
                by_kind.setdefault(event.kind, []).append(i)
        # Rarest kinds first: three SQLi lines must not vanish behind 3,000 routine flows.
        picks: list[int] = []
        for indexes in sorted(by_kind.values(), key=len):
            picks.extend(_even(indexes, PER_KIND))
        keep.update(picks[:slots])
        # Fill what is left from everything not chosen yet, still evenly spaced.
        if len(keep) < max_events:
            leftover = [i for i in range(len(window)) if i not in keep]
            keep.update(_even(leftover, max_events - len(keep)))

    chosen = sorted(keep)
    counts: dict[str, int] = {}
    for e in window:
        counts[e.kind] = counts.get(e.kind, 0) + 1

    # Models copy short numbers reliably but invent long record ids; the number in brackets is
    # the only citation the reasoner ever sees, and it maps back here.
    id_map = {str(i + 1): e.record_id for i, e in enumerate(window)}
    state = {
        "window": f"{scenario.start:%Y-%m-%d %H:%M} → {scenario.end:%Y-%m-%d %H:%M}",
        "event_counts": dict(sorted(counts.items(), key=lambda kv: -kv[1])),
        "events": [_line(i + 1, window[i]) for i in chosen],
        "obvious_explanation": scenario.obvious_explanation,
    }
    # 3 chars/token, not 4: timestamps, IPs and counts tokenize denser than prose.
    tokens = len(json.dumps(state, ensure_ascii=False)) // 3
    return {
        "state": state,
        "id_map": id_map,
        "shown": len(chosen),
        "total": len(window),
        "truncated": len(chosen) < len(window),
        "estimated_tokens": tokens,
        "over_budget": tokens > budget,
    }
