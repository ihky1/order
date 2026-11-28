"""Citations: every claim must point at an event that exists and does not come after the effect."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Iterable, Sequence

from .events import Event, by_record


class CitationError(ValueError):
    pass


@dataclass(frozen=True)
class Claim:
    text: str
    record_id: str
    effect_at: datetime | None = None


def _effect_at(value: object, where: str) -> datetime | None:
    """Parse `effect_at` and drop any offset: an offset must not shift a wall-clock comparison."""
    if value in (None, ""):
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise CitationError(f"{where}.effect_at: not an ISO timestamp: {value!r}") from None
    # The timeline is naive dataset-local time, so an offset is dropped, never converted: we do not
    # know the dataset's real zone, and a wall-clock answer is the only reading that adds no facts.
    if parsed.tzinfo is not None:
        parsed = parsed.replace(tzinfo=None)
    return parsed


def parse_chain(raw: object, where: str = "chain") -> tuple[Claim, ...]:
    """Validate the model's `chain` shape into Claims; errors name the failing item index."""
    if not isinstance(raw, list) or not raw:
        raise CitationError(f"{where}: non-empty list required")
    claims: list[Claim] = []
    for i, item in enumerate(raw):
        cw = f"{where}[{i}]"
        if not isinstance(item, dict):
            raise CitationError(f"{cw}: must be an object")
        for key in ("claim", "record_id"):
            if not str(item.get(key, "")).strip():
                raise CitationError(f"{cw}.{key}: required")
        claims.append(
            Claim(
                text=str(item["claim"]),
                record_id=str(item["record_id"]),
                effect_at=_effect_at(item.get("effect_at"), cw),
            )
        )
    return tuple(claims)


def validate_chain(claims: Sequence[Claim], events: Iterable[Event]) -> list[str]:
    """Empty list means every citation resolves and is ordered correctly.

    A cited record may sit up to a minute past the claimed effect: the reasoner can name the second
    an effect began, which is legitimately just before the line that reports it (#47). Anything a
    minute or more out is still an anachronism, and every cited record must resolve.
    """
    index = by_record(events)
    slack = timedelta(minutes=1)
    errors: list[str] = []
    for i, c in enumerate(claims):
        event = index.get(c.record_id)
        if event is None:
            errors.append(f"chain[{i}]: unknown record_id {c.record_id!r}")
            continue
        if c.effect_at is not None and event.timestamp - c.effect_at >= slack:
            errors.append(
                f"chain[{i}]: record {c.record_id!r} at {event.timestamp:%H:%M:%S} "
                f"comes after the claimed effect at {c.effect_at:%H:%M:%S}"
            )
    return errors
