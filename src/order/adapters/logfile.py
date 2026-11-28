"""Generic log adapter: any timestamped JSONL/CSV -> Event via a small field map (issue #8).

A new source costs a config line, not core code:

    >>> from order.adapters.logfile import FieldMap, load_all
    >>> events, problems = load_all("checkout-api.jsonl", FieldMap())

A malformed row never crashes the stream: it is skipped and reported with its line
number, so one broken line cannot silently drop its neighbours.

#59 adds the declarative surface on top of the same rows: `connectors/<name>.json`
-> `read_connector` -> `run_connector`, which feeds the identical `_events_from_rows`
loop as a Python `load` call, so the config file and the API cannot drift apart.
"""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from io import StringIO
from pathlib import Path
from urllib.request import urlopen

from ..events import Event


class ConnectorError(ValueError):
    """A connector config is invalid; the message names the exact config field."""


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


@dataclass(frozen=True)
class KindRule:
    """One ordered kind rule: every condition must match, first match wins; a default matches everything.

    A condition value is an exact string or `/pattern/flags` (search; flags from `ims`).
    A condition on a missing or null field never matches - the rule is skipped, not the row.
    """

    conditions: tuple[tuple[str, object], ...]  # (field, exact str | compiled regex)
    kind: str
    is_default: bool = False


_REGEX_SYNTAX = re.compile(r"^/(.+)/([ims]*)$", re.DOTALL)


def _condition(field: str, raw: object, where: str) -> tuple[str, object]:
    """One compiled condition; a bad regex is a ConnectorError naming the rule and the field."""
    if not isinstance(raw, str) or not raw:
        raise ConnectorError(f"{where}.{field}: must be a non-empty string or /regex/")
    wrapped = _REGEX_SYNTAX.match(raw)
    if not wrapped:
        return field, raw
    body, flags = wrapped.group(1), wrapped.group(2)
    compiled = (re.I if "i" in flags else 0) | (re.M if "m" in flags else 0) | (re.S if "s" in flags else 0)
    try:
        return field, re.compile(body, compiled)
    except re.error as exc:
        raise ConnectorError(f"{where}.{field}: bad regex /{body}/{flags}: {exc}") from None


def parse_kind_rules(raw: object) -> tuple[KindRule, ...]:
    """Config list -> ordered rules; every malformation raises ConnectorError naming `kind_rules[i]`."""
    if not isinstance(raw, list) or not raw:
        raise ConnectorError("kind_rules: must be a non-empty list of rules")
    rules: list[KindRule] = []
    for i, item in enumerate(raw):
        where = f"kind_rules[{i}]"
        if not isinstance(item, dict):
            raise ConnectorError(f"{where}: must be an object")
        if "default" in item:
            extra = sorted(k for k in item if k != "default")
            if extra:
                raise ConnectorError(f"{where}: 'default' cannot be combined with conditions {extra}")
            fallback = item["default"]
            if not isinstance(fallback, str) or not fallback.strip():
                raise ConnectorError(f"{where}.default: required, a non-empty kind")
            if i != len(raw) - 1:
                raise ConnectorError(f"{where}: 'default' must be the last rule (later rules can never match)")
            rules.append(KindRule((), fallback.strip(), True))
            continue
        kind = item.get("kind")
        if not isinstance(kind, str) or not kind.strip():
            raise ConnectorError(f"{where}.kind: required, a non-empty string")
        conditions = tuple(_condition(k, v, where) for k, v in item.items() if k != "kind")
        if not conditions:
            raise ConnectorError(f"{where}: no conditions (a field match or 'default' is required)")
        rules.append(KindRule(conditions, kind.strip()))
    return tuple(rules)


def apply_kind_rules(record: Mapping[str, object], rules: tuple[KindRule, ...]) -> str | None:
    """First matching rule's kind, or None when nothing matched (the caller skips the row)."""
    for rule in rules:
        if rule.is_default:
            return rule.kind
        for field, pattern in rule.conditions:
            value = record.get(field)
            if value is None:
                break
            text = str(value)
            if isinstance(pattern, re.Pattern):
                if not pattern.search(text):
                    break
            elif text != pattern:
                break
        else:
            return rule.kind
    return None


def load(
    path: str | Path,
    mapping: FieldMap | None = None,
    *,
    source_name: str | None = None,
    problems: list[str] | None = None,
    kind_rules: tuple[KindRule, ...] | None = None,
) -> Iterator[Event]:
    """Yield Events from a JSONL or CSV file; malformed rows are reported, never fatal.

    `problems`, when given, receives one string per skipped row (`line 12: ...`).
    With `kind_rules`, the kind comes from the first matching rule and the data needs
    no kind column; without them, `mapping.kind` is required in the data.
    """
    mapping = mapping or FieldMap()
    notes = problems if problems is not None else []
    path = Path(path)
    rows = _csv_rows(path, notes) if path.suffix.lower() == ".csv" else _jsonl_rows(path, notes)
    yield from _events_from_rows(rows, mapping, kind_rules, source_name or path.stem, notes)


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
    # utf-8-sig, same as the connector surface: a BOM is a Windows editor artifact,
    # and the two surfaces of this parser must not disagree about it (#59)
    with path.open(encoding="utf-8-sig") as handle:
        yield from _jsonl_lines(handle, notes)


def _jsonl_lines(lines: Iterator[str], notes: list[str]) -> Iterator[tuple[int, dict]]:
    """The JSONL parser over any line source (file, URL body); line 1 is the first line."""
    for line_no, line in enumerate(lines, start=1):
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
    # utf-8-sig, same as the connector surface (see _jsonl_rows)
    with path.open(encoding="utf-8-sig", newline="") as handle:
        yield from _csv_lines(handle, notes)


def _csv_lines(lines: Iterator[str], notes: list[str]) -> Iterator[tuple[int, dict]]:
    """The CSV parser over any line source; line 1 is the header, data starts at 2."""
    reader = csv.DictReader(lines)
    reader.fieldnames = [name.strip() for name in (reader.fieldnames or [])]
    if reader.fieldnames is None:
        notes.append("line 1: empty file")
        return
    for line_no, record in enumerate(reader, start=2):  # line 1 is the header
        record = {(k or "").strip(): (v or "").strip() for k, v in record.items() if k is not None}
        yield line_no, record


def _rule_view(record: Mapping[str, object], mapping: FieldMap) -> dict[str, object]:
    """The raw row plus the canonical `source`/`entity`/`message` names, so a rule works even when field_map renames its column."""
    view = dict(record)
    for canonical, column in (("source", mapping.source), ("entity", mapping.entity), ("message", mapping.message)):
        if column in record:
            view[canonical] = record[column]
    return view


def _events_from_rows(
    rows: Iterator[tuple[int, dict]],
    mapping: FieldMap,
    kind_rules: tuple[KindRule, ...] | None,
    fallback_source: str,
    notes: list[str],
) -> Iterator[Event]:
    """The one row loop every surface (file, URL, connector) shares; rows without a kind are named and skipped.

    With `kind_rules` the required signature drops `mapping.kind` - the kind is derived, not read.
    """
    required = mapping.signature() if kind_rules is None else tuple(
        f for f in mapping.signature() if f != mapping.kind
    )
    for line_no, record in rows:
        try:
            for field in required:
                if field not in record or not str(record[field]).strip():
                    raise ValueError(f"missing field {field!r}")
            timestamp = _parse_ts(str(record[mapping.timestamp]).strip(), mapping)
            if kind_rules is None:
                kind = str(record[mapping.kind]).strip()
            else:
                kind = apply_kind_rules(_rule_view(record, mapping), kind_rules) or ""
            if not kind:
                raise ValueError("no kind rule matched")
            # per-record source wins (mixed logs); the fallback is the connector's or the file's name
            source = str(record.get(mapping.source, "")).strip() or fallback_source
            yield Event(
                timestamp=timestamp,
                source=source,
                entity=str(record[mapping.entity]).strip(),
                kind=kind,
                message=str(record[mapping.message]).strip(),
                record_id=str(record[mapping.record_id]).strip(),
            )
        except (ValueError, KeyError, TypeError) as exc:
            notes.append(f"line {line_no}: {exc}")


_FIELD_MAP_KEYS = ("timestamp", "entity", "kind", "message", "record_id", "source", "time_format")


@dataclass(frozen=True)
class Connector:
    """A validated connector config (#59): where the rows come from and how they become Events.

    `kind_rules is None` means the data carries the kind column itself (`field_map.kind`).
    """

    name: str
    input: str  # a path, a glob, or an http(s) URL
    field_map: FieldMap
    kind_rules: tuple[KindRule, ...] | None
    source_name: str | None
    format: str | None  # "jsonl" | "csv" | None -> by suffix (jsonl for URLs without .csv)


def read_connector(path: str | Path) -> Connector:
    """Config file -> Connector; every malformation raises ConnectorError naming the exact field.

    Pure: no input I/O here - `input` is validated only when the connector runs or checks.
    """
    path = Path(path)
    try:
        # utf-8-sig: a BOM is a Windows editor artifact, never a config error
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ConnectorError(f"{path}: not valid JSON ({exc.msg} at line {exc.lineno})") from None
    if not isinstance(raw, dict):
        raise ConnectorError(f"{path}: must be a JSON object")

    # Top-level keys are validated like field_map's (#71): `kind_rule` instead of
    # `kind_rules` must fail here, not silently switch the connector to kind-column mode.
    # Keys starting with '_' are reserved for annotations (`_comment`) and never rejected.
    expected = ("input", "format", "field_map", "kind_rules", "source")
    unknown = sorted(key for key in raw if key not in expected and not key.startswith("_"))
    if unknown:
        raise ConnectorError(
            f"unknown top-level key(s) {unknown} (expected {list(expected)}; "
            "keys starting with '_' are reserved for annotations)"
        )

    spec = raw.get("input")
    if not isinstance(spec, str) or not spec.strip():
        raise ConnectorError("input: required (a path, a glob, or an http(s) URL)")

    fmt = raw.get("format")
    if fmt is not None and fmt not in ("jsonl", "csv"):
        raise ConnectorError(f"format: must be 'jsonl' or 'csv', got {fmt!r}")

    raw_map = raw.get("field_map", {})
    if not isinstance(raw_map, dict):
        raise ConnectorError("field_map: must be an object")
    unknown = sorted(set(raw_map) - set(_FIELD_MAP_KEYS))
    if unknown:
        raise ConnectorError(f"field_map: unknown key(s) {unknown} (expected {list(_FIELD_MAP_KEYS)})")

    values = {key: raw_map.get(key, key) for key in _FIELD_MAP_KEYS if key != "time_format"}
    for key, value in values.items():
        if not isinstance(value, str) or not value.strip():
            raise ConnectorError(f"field_map.{key}: must be a non-empty column name")
    time_format = raw_map.get("time_format")
    if time_format is not None and not isinstance(time_format, str):
        raise ConnectorError("field_map.time_format: must be a strptime format string")

    kind_column = values.pop("kind")
    rules: tuple[KindRule, ...] | None = None
    if "kind_rules" in raw:
        if "kind" in raw_map:
            raise ConnectorError("field_map.kind: not used when kind_rules are given (kinds come from the rules)")
        rules = parse_kind_rules(raw["kind_rules"])

    source_name = raw.get("source")
    if source_name is not None and (not isinstance(source_name, str) or not source_name.strip()):
        raise ConnectorError("source: must be a non-empty string when present")

    mapping = FieldMap(
        timestamp=values["timestamp"],
        entity=values["entity"],
        kind=kind_column,
        message=values["message"],
        record_id=values["record_id"],
        source=values["source"],
        time_format=time_format,
    )
    return Connector(
        name=path.stem,
        input=spec.strip(),
        field_map=mapping,
        kind_rules=rules,
        source_name=source_name,
        format=fmt,
    )


def _resolve_sources(config: Connector, root: Path) -> list[str | Path]:
    """The input spec -> concrete sources: the URL itself, one path, or a sorted file list for a glob."""
    spec = config.input
    if spec.startswith("http://") or spec.startswith("https://"):
        return [spec]
    target = Path(spec)
    path = target if target.is_absolute() else root / target
    if any(ch in spec for ch in "*?["):
        matches = sorted(p for p in path.parent.glob(path.name) if p.is_file())
        if not matches:
            raise ConnectorError(f"input: no file matches '{spec}' (searched {path.parent})")
        return matches
    return [path]


def _rows_for(source: str | Path, config: Connector, notes: list[str]) -> Iterator[tuple[int, dict]]:
    """One source's raw rows; a URL is fetched (utf-8) and parsed by the same line parsers as files."""
    if isinstance(source, str):  # an http(s) URL
        try:
            with urlopen(source, timeout=30) as response:
                text = response.read().decode("utf-8-sig")
        except OSError as exc:
            notes.append(f"{source}: unreachable ({exc})")
            return
        except UnicodeDecodeError as exc:
            notes.append(f"{source}: body is not valid UTF-8 ({exc})")
            return
        fmt = config.format or ("csv" if source.split("?")[0].endswith(".csv") else "jsonl")
        lines: Iterator[str] = StringIO(text)
    else:
        # utf-8-sig: a BOM is a Windows editor artifact, never a data error (#59)
        fmt = config.format or ("csv" if source.suffix.lower() == ".csv" else "jsonl")
        lines = source.open(encoding="utf-8-sig", newline="")
    try:
        yield from (_csv_lines(lines, notes) if fmt == "csv" else _jsonl_lines(lines, notes))
    finally:
        lines.close()


@dataclass(frozen=True)
class ConnectorResult:
    """All events from one connector run plus per-row problems, labeled when the input has several files."""

    events: list[Event]
    problems: list[str]


def run_connector(config: Connector, *, root: Path = Path(".")) -> ConnectorResult:
    """Convert every source the config names; a single plain file keeps the plain `line N` problem shape."""
    sources = _resolve_sources(config, root)
    events: list[Event] = []
    problems: list[str] = []
    labeled = len(sources) > 1
    for source in sources:
        file_problems: list[str] = []
        rows = _rows_for(source, config, file_problems)
        if config.source_name:
            fallback = config.source_name
        elif isinstance(source, str):
            fallback = source.rsplit("/", 1)[-1].split("?")[0] or config.name
        else:
            fallback = source.stem
        events.extend(_events_from_rows(rows, config.field_map, config.kind_rules, fallback, file_problems))
        if labeled:
            label = source if isinstance(source, str) else source.name
            file_problems = [f"{label}: {problem}" for problem in file_problems]
        problems.extend(file_problems)
    return ConnectorResult(events=events, problems=problems)


def check_connector(config: Connector, *, root: Path = Path(".")) -> list[str]:
    """Validate the config against the first source; each error names the exact config field.

    A malformed sample row is data, not a config error: it is skipped and counted - that is
    the converter's job. Every sample row failing to parse its timestamp IS a config error
    (the format cannot be right), and so is a referenced column missing from all rows.
    """
    try:
        sources = _resolve_sources(config, root)
    except ConnectorError as exc:
        return [str(exc)]
    first = sources[0]
    if isinstance(first, Path) and not first.exists():
        return [f"input: no such file '{config.input}'"]

    file_problems: list[str] = []
    rows = list(_rows_for(first, config, file_problems))
    fields: set[str] = set()
    for _, record in rows:
        fields.update(record)

    errors: list[str] = []
    mapping = config.field_map
    signature_keys = ("timestamp", "entity", "message", "record_id") if config.kind_rules else (
        "timestamp",
        "entity",
        "kind",
        "message",
        "record_id",
    )
    columns = ", ".join(sorted(fields)[:10]) or "none"
    for key in signature_keys:
        column = getattr(mapping, key)
        if column not in fields:
            errors.append(f"field_map.{key}: no column '{column}' in the sample (columns: {columns})")
    # rules may name the canonical source/entity/message too - the rule view carries them when mapped
    overlay = {name for name in ("source", "entity", "message") if getattr(mapping, name) in fields}
    for i, rule in enumerate(config.kind_rules or ()):
        for field, _ in rule.conditions:
            if field not in fields and field not in overlay:
                errors.append(f"kind_rules[{i}]: no column '{field}' in the sample (columns: {columns})")

    ts_rows = [(n, str(r[mapping.timestamp]).strip()) for n, r in rows if mapping.timestamp in r]
    parsed = 0
    first_bad: tuple[int, str] | None = None
    for line_no, value in ts_rows:
        try:
            _parse_ts(value, mapping)
            parsed += 1
        except ValueError:
            if first_bad is None:
                first_bad = (line_no, value)
    if ts_rows and parsed == 0 and first_bad is not None:
        expected = f"'{mapping.time_format}'" if mapping.time_format else "ISO 8601"
        errors.append(
            f"field_map.time_format: expected {expected} but '{first_bad[1]}' (line {first_bad[0]}) "
            "does not parse - no sample row does"
        )

    events = list(
        _events_from_rows(iter(rows), mapping, config.kind_rules, config.source_name or config.name, file_problems)
    )
    unmatched = [p for p in file_problems if "no kind rule matched" in p]
    if unmatched:
        errors.append(
            f"kind_rules: {len(unmatched)} sample row(s) match no rule, first {unmatched[0]} "
            "(a filter on purpose, or add a default rule)"
        )
    if not events:
        skipped = f", {len(file_problems)} row(s) skipped" if file_problems else ""
        errors.append(f"input: converted 0 events from {first}{skipped}")
    return errors
