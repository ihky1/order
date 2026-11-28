"""Render a failure window as the state Jev sees: prose lines, named fields, token budget."""

from __future__ import annotations

import json
from math import ceil

from .events import Event, timeline
from .scenario import Scenario

MAX_EVENTS = 60
MAX_MESSAGE = 160
TOKEN_BUDGET = 2500


def _line(n: int, e: Event) -> str:
    """One numbered timeline line; the bracket number is the only citation the reasoner can copy."""
    message = e.message if len(e.message) <= MAX_MESSAGE else e.message[: MAX_MESSAGE - 1] + "…"
    return f"[{n}] {e.timestamp:%H:%M:%S} [{e.source}] {e.entity}: {message}"


def render(
    scenario: Scenario,
    events: list[Event] | tuple[Event, ...],
    evidence_ids: tuple[str, ...] = (),
    max_events: int = MAX_EVENTS,
    budget: int = TOKEN_BUDGET,
) -> dict:
    """Evidence events are always kept; the rest are evenly sampled. Truncation is reported."""
    window = timeline(events, scenario.start, scenario.end)
    position = {e.record_id: i for i, e in enumerate(window)}

    keep = {position[r] for r in evidence_ids if r in position}
    if len(keep) < max_events and len(window) > max_events:
        rest = [i for i in range(len(window)) if i not in keep]
        slots = max_events - len(keep)
        step = max(1, ceil(len(rest) / slots))
        keep.update(rest[::step][:slots])
    elif len(window) <= max_events:
        keep.update(range(len(window)))

    chosen = sorted(keep)
    counts: dict[str, int] = {}
    for e in window:
        counts[e.kind] = counts.get(e.kind, 0) + 1

    # Models copy short numbers reliably but invent long record ids; the number in brackets is
    # the only citation the reasoner ever sees, and it maps back here.
    # Only rendered lines are citable: a number outside `chosen` was never shown to the model,
    # so resolving it would let a hallucinated bracket "prove" a record the prompt never held.
    id_map = {str(i + 1): window[i].record_id for i in chosen}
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
