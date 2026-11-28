"""Render a failure window as the state Jev sees: prose lines, named fields, token budget."""

from __future__ import annotations

import json
from math import ceil

from .events import Event, timeline
from .scenario import Scenario

MAX_EVENTS = 60
MAX_MESSAGE = 160
# Re-based on measurement (#45): the longest shipped window renders to 2,754 proxy tokens at 60
# lines, and the real request for that same window measured 4,759 input tokens including the
# questions (plan.md) — far below the long-context header threshold. A cap of 2500 was a guess
# that fired on every real window, which made it noise; 3000 keeps ~9% headroom and still trips
# on a runaway window. Proxy tokens are JSON characters / 3, not model tokens.
TOKEN_BUDGET = 3000
PER_KIND = 3


def _line(n: int, e: Event) -> str:
    """One numbered timeline line; the bracket number is the only citation the reasoner can copy."""
    message = e.message if len(e.message) <= MAX_MESSAGE else e.message[: MAX_MESSAGE - 1] + "…"
    return f"[{n}] {e.timestamp:%H:%M:%S} [{e.source}] {e.entity}: {message}"


def _even(indexes: list[int], n: int) -> list[int]:
    """Up to `n` of the indexes, evenly spread: the first and last of a kind are usually its best."""
    if n >= len(indexes):
        return list(indexes)
    step = len(indexes) / n
    return [indexes[int(i * step)] for i in range(n)]


def render(
    scenario: Scenario,
    events: list[Event] | tuple[Event, ...],
    evidence_ids: tuple[str, ...] = (),
    max_events: int = MAX_EVENTS,
    budget: int = TOKEN_BUDGET,
) -> dict:
    """Evidence is always kept; the rest is an even slice, plus up to `PER_KIND` lines of any kind
    the slice misses — a kind that survives only as a count is the defect this project exists for.
    """
    window = timeline(events, scenario.start, scenario.end)
    position = {e.record_id: i for i, e in enumerate(window)}

    keep = {position[r] for r in evidence_ids if r in position}
    if len(window) <= max_events:
        keep.update(range(len(window)))
    elif len(keep) < max_events:
        rest = [i for i in range(len(window)) if i not in keep]
        slots = max_events - len(keep)
        step = max(1, ceil(len(rest) / slots))
        uniform = rest[::step][:slots]
        kinds = {e.kind for e in window}
        covered = {window[i].kind for i in keep} | {window[i].kind for i in uniform}
        # A kind the even slice misses reaches the model as a count with no example (#26).
        # Only the missing kinds cost slots: remixing kinds that are already shown measurably
        # hurt accuracy on Thursday, and a window with nothing missing must not change at all.
        missing: dict[str, list[int]] = {}
        for kind in kinds - covered:
            missing[kind] = [i for i in rest if window[i].kind == kind]
        quota = sum(min(len(indexes), PER_KIND) for indexes in missing.values())
        if missing:
            slots = max(slots - quota, 0)
            step = max(1, ceil(len(rest) / slots)) if slots else 1
            uniform = rest[::step][:slots]
        keep.update(uniform)
        # Rarest kinds first, so a one-off status line is not crowded out by the busiest kind.
        for indexes in sorted(missing.values(), key=len):
            keep.update(_even(indexes, PER_KIND)[: max_events - len(keep)])
        # Shrinking the slice above can drop a kind the *first* slice covered by luck; the quota
        # estimate never counted it. Top up the leftovers, rarest first (#47).
        remaining = {k: [i for i in rest if window[i].kind == k] for k in kinds - {window[i].kind for i in keep}}
        for indexes in sorted(remaining.values(), key=len):
            keep.update(_even(indexes, PER_KIND)[: max_events - len(keep)])
        if max_events >= len(kinds):
            assert {window[i].kind for i in keep} == kinds, "every kind must keep an example"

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
