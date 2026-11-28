"""Deterministic noise: duplicated records, one skewed clock, one unrelated incident.

Applied before the scenario window is cut, so noise can push events in and out of it.
Same seed and same input give the same tuple, always.
"""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import timedelta
from typing import Iterable

from .events import Event, timeline

DEFAULT_SEED = 0
UNRELATED_KIND = "unrelated"
UNRELATED_COUNT = 8


def make_noisy(
    events: Iterable[Event],
    seed: int = DEFAULT_SEED,
    duplicates: float = 0.0,
    skew_seconds: int = 0,
    unrelated_incident: bool = False,
) -> tuple[Event, ...]:
    """Duplicates + one skewed clock + one unrelated incident, re-sorted; deterministic per seed."""
    ordered = timeline(events)
    rng = random.Random(seed)
    noisy: list[Event] = list(ordered)

    if duplicates > 0:
        noisy += [
            replace(e, record_id=f"{e.record_id}~dup{i}")
            for i, e in enumerate(ordered)
            if rng.random() < duplicates
        ]

    entities = sorted({e.entity for e in ordered})
    if skew_seconds and entities:
        # One host's clock is off, not every event independently. Keyed by entity, not by
        # source: the CIC adapter folds a whole day into one source, and shifting it would
        # move every event in the window instead of one broken clock.
        entity = entities[rng.randrange(len(entities))]
        shift = timedelta(seconds=skew_seconds * (1 if rng.random() < 0.5 else -1))
        noisy = [replace(e, timestamp=e.timestamp + shift) if e.entity == entity else e for e in noisy]

    if unrelated_incident and ordered:
        start = ordered[len(ordered) // 2].timestamp
        noisy += [
            Event(
                timestamp=start + timedelta(seconds=30 * i),
                source="unrelated",
                entity="unrelated-service",
                kind=UNRELATED_KIND,
                message=f"health probe failed ({i + 1}/{UNRELATED_COUNT})",
                record_id=f"noise-{i}",
            )
            for i in range(UNRELATED_COUNT)
        ]

    return timeline(noisy)
