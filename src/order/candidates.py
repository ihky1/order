"""Generic candidate generation: no domain vocabulary, only event kinds and structure.

A hypothesis is "this kind of event, on this entity, is the root cause". Support, rarity and
genericity are computed from the timeline itself, so a new dataset needs no new code.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

from .events import Event
from .scenario import Candidate, Scenario


@dataclass(frozen=True)
class Hypothesis:
    id: str
    description: str
    kinds: tuple[str, ...]
    support: tuple[str, ...]
    burst: int
    seed: bool = False


def _describe(kind: str, entity: str) -> str:
    """Readable label for a generated hypothesis; used in prompts and reports."""
    return f"{kind.replace('_', ' ')} affecting {entity}"


def generate(
    events: Iterable[Event],
    min_support: int = 3,
    max_support_ids: int = 50,
    limit: int = 12,
) -> tuple[Hypothesis, ...]:
    """Bursts of one kind on one entity, most frequent first, capped at `limit`."""
    buckets: dict[tuple[str, str], list[str]] = {}
    for e in events:
        buckets.setdefault((e.kind, e.entity), []).append(e.record_id)
    found = [
        Hypothesis(
            id=f"{kind}:{entity}",
            description=_describe(kind, entity),
            kinds=(kind,),
            support=tuple(ids[:max_support_ids]),
            burst=len(ids),
        )
        for (kind, entity), ids in buckets.items()
        if len(ids) >= min_support
    ]
    return tuple(sorted(found, key=lambda h: (-h.burst, h.id))[:limit])


def _seed(c: Candidate) -> Hypothesis:
    """Wrap an authored scenario candidate as a hypothesis with no measured support."""
    return Hypothesis(
        id=c.id,
        description=c.description,
        kinds=c.kinds,
        support=(),
        burst=0,
        seed=True,
    )


def pool(scenario: Scenario, events: Sequence[Event], generated: Sequence[Hypothesis]) -> tuple[Hypothesis, ...]:
    """Scenario candidates (named, human-authored) plus generated bursts they do not already cover."""
    seeds = [_seed(c) for c in scenario.candidates]
    covered = {k for h in seeds for k in h.kinds}
    extra = [h for h in generated if not (set(h.kinds) & covered)]
    return tuple(seeds + extra)
