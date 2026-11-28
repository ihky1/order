"""Generic log adapter: any timestamped JSONL/CSV -> Event via a small field map (issue #8).

A new source costs a config line, not core code:

    >>> from order.adapters.logfile import FieldMap, load_all
    >>> events, problems = load_all("checkout-api.jsonl", FieldMap())

A malformed row never crashes the stream: it is skipped and reported with its line
number, so one broken line cannot silently drop its neighbours.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..events import Event


@dataclass(frozen=True)
class FieldMap:
    """Which raw fields carry the canonical Event fields."""

    timestamp: str = "timestamp"
    entity: str = "entity"
    kind: str = "kind"
    message: str = "message"
    record_id: str = "record_id"
    source: str = "source"  # optional in the data; falls back to `source_name`
    time_format: str | None = None  # None -> ISO 8601 via fromisoformat

    def signature(self) -> tuple[str, ...]:
        """Raw field names a source must provide."""
        return (self.timestamp, self.entity, self.kind, self.message, self.record_id)


def _parse_ts(raw: str, mapping: FieldMap) -> datetime:
    """ISO 8601 by default, or the field map's explicit format; an offset is dropped, never converted."""
    parsed = datetime.strptime(raw, mapping.time_format) if mapping.time_format else datetime.fromisoformat(raw)
    # Event requires naive local time, and a silent per-row skip would be data loss (#24).
    return parsed.replace(tzinfo=None) if parsed.tzinfo is not None else parsed


def load(
    path: str | Path,
    mapping: FieldMap | None = None,
    *,
    source_name: str | None = None,
    problems: list[str] | None = None,
) -> Iterator[Event]:
    """Yield Events from a JSONL or CSV file; malformed rows are reported, never fatal.

    `problems`, when given, receives one string per skipped row (`line 12: ...`).
    """
    mapping = mapping or FieldMap()
    path = Path(path)
    notes = problems if problems is not None else []

    if path.suffix.lower() == ".csv":
        rows = _csv_rows(path, notes)
    else:
        rows = _jsonl_rows(path, notes)

    for line_no, record in rows:
        try:
            for field in mapping.signature():
                if field not in record or not str(record[field]).strip():
                    raise ValueError(f"missing field {field!r}")
            timestamp = _parse_ts(str(record[mapping.timestamp]).strip(), mapping)
            # per-record source wins (mixed logs); source_name is the single-file fallback
            source = str(record.get(mapping.source, "")).strip() or source_name or path.stem
            yield Event(
                timestamp=timestamp,
                source=source,
                entity=str(record[mapping.entity]).strip(),
                kind=str(record[mapping.kind]).strip(),
                message=str(record[mapping.message]).strip(),
                record_id=str(record[mapping.record_id]).strip(),
            )
        except (ValueError, KeyError, TypeError) as exc:
            notes.append(f"line {line_no}: {exc}")


def load_all(
    path: str | Path,
    mapping: FieldMap | None = None,
    **kwargs: object,
) -> tuple[list[Event], list[str]]:
    """Read a whole file: (events, problems). The two-way contract tests and CLIs use."""
    problems: list[str] = []
    events = list(load(path, mapping, problems=problems, **kwargs))  # type: ignore[arg-type]
    return events, problems


def _jsonl_rows(path: Path, notes: list[str]) -> Iterator[tuple[int, dict]]:
    """Yield (line number, record) per JSON object; bad lines go to `notes`, not to the caller."""
    with path.open(encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                notes.append(f"line {line_no}: not valid JSON ({exc.msg})")
                continue
            if not isinstance(record, dict):
                notes.append(f"line {line_no}: expected a JSON object, got {type(record).__name__}")
                continue
            yield line_no, record


def _csv_rows(path: Path, notes: list[str]) -> Iterator[tuple[int, dict]]:
    """Yield (line number, record) with stripped names; line 1 is the header, data starts at 2."""
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        reader.fieldnames = [name.strip() for name in (reader.fieldnames or [])]
        if reader.fieldnames is None:
            notes.append("line 1: empty file")
            return
        for line_no, record in enumerate(reader, start=2):  # line 1 is the header
            record = {(k or "").strip(): (v or "").strip() for k, v in record.items() if k is not None}
            yield line_no, record
