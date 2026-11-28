"""The only shape the core ever reads: a normalized event."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Sequence


@dataclass(frozen=True, slots=True)
class Event:
    timestamp: datetime
    source: str
    entity: str
    kind: str
    message: str
    record_id: str

    def __post_init__(self) -> None:
        """Reject empty identity fields at construction, where the bad adapter row is created."""
        for name in ("source", "entity", "kind", "message", "record_id"):
            if not str(getattr(self, name)).strip():
                raise ValueError(f"Event.{name} must not be empty")


class MissingEvidence(LookupError):
    pass


def timeline(
    events: Iterable[Event],
    start: datetime | None = None,
    end: datetime | None = None,
) -> tuple[Event, ...]:
    """Events inside [start, end], ordered by time then record id (stable, deterministic)."""
    kept = (
        e
        for e in events
        if (start is None or e.timestamp >= start) and (end is None or e.timestamp <= end)
    )
    return tuple(sorted(kept, key=lambda e: (e.timestamp, e.record_id)))


def by_record(events: Iterable[Event]) -> dict[str, Event]:
    """record_id -> first event; ids are expected unique, so a duplicate is a data bug."""
    index: dict[str, Event] = {}
    for e in events:
        index.setdefault(e.record_id, e)
    return index


def resolve(events: Sequence[Event] | Iterable[Event], record_ids: Iterable[str]) -> tuple[Event, ...]:
    """Evidence ids -> events. Raises instead of silently dropping unknown ids."""
    index = by_record(events)
    wanted = list(record_ids)
    missing = [r for r in wanted if r not in index]
    if missing:
        raise MissingEvidence(f"unknown record ids: {missing[:5]}{'...' if len(missing) > 5 else ''}")
    return tuple(index[r] for r in wanted)
