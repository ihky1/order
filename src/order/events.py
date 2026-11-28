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
        if not isinstance(self.timestamp, datetime):
            raise ValueError(
                f"Event.timestamp must be a datetime, got {type(self.timestamp).__name__}"
            )
        if self.timestamp.tzinfo is not None:
            raise ValueError("Event.timestamp must be naive local time; drop the offset in the adapter")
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
    """Events inside [start, end], ordered by time then record id; duplicate ids raise.

    A duplicate id makes one citation answer for two events, which validates the wrong one.
    """
    kept = (
        e
        for e in events
        if (start is None or e.timestamp >= start) and (end is None or e.timestamp <= end)
    )
    ordered = tuple(sorted(kept, key=lambda e: (e.timestamp, e.record_id)))
    seen: set[str] = set()
    duplicates: set[str] = set()
    for e in ordered:
        (duplicates if e.record_id in seen else seen).add(e.record_id)
    if duplicates:
        shown = ", ".join(sorted(duplicates)[:5])
        raise ValueError(f"duplicate record ids: {shown}{'...' if len(duplicates) > 5 else ''}")
    return ordered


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
