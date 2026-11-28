"""CIC-IDS-2017 CSV flows -> Events, with every measured trap handled here (issue #7).

Traps (plan.md §2.1), all handled in this file and never anywhere else:

1. 12-hour clock without AM/PM: hours 1-7 are PM ("2:09" means 14:09).
2. `latin-1` encoding (en-dash inside `Web Attack – XSS` breaks a UTF-8 read).
3. All-NaN padding rows (drop rows without a label).
4. `Inf`/`NaN` in numeric columns (sanitized to 0.0, never rendered).
5. Duplicate rows (dropped).
6. Seeded benign downsampling (attacks are always kept in full).

Flows are aggregated into per-minute sentences because System 1 reasons over
language, not columns: "80 flows from 192.168.10.14 to 192.168.10.50:22 in 60 s,
mean 12 pkts, 0 payload bytes".
"""

from __future__ import annotations

import csv
import math
import random
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

from ..events import Event

SOURCE = "cicids"

# label -> coarse kind (domain knowledge lives here, never in the core)
_KIND_BY_LABEL: tuple[tuple[str, str], ...] = (
    ("patator", "auth_failure"),
    ("dos", "dos"),
    ("heartbleed", "dos"),
    ("portscan", "scan"),
    ("web attack", "web_attack"),
    ("brute force", "web_attack"),
    ("sql injection", "web_attack"),
    ("infiltration", "infiltration"),
)


def kind_for_label(label: str) -> str:
    """Map a dataset label to a coarse event kind; the only place domain words live."""
    lowered = label.strip().lower()
    for needle, kind in _KIND_BY_LABEL:
        if needle in lowered:
            return kind
    return "flow"


def parse_timestamp(raw: str) -> datetime:
    """`4/7/2017 8:54` (D/M/Y, 12-hour clock without AM/PM) -> real datetime.

    The mirror writes day first: `4/7/2017` is 4 July 2017 -- a Tuesday, which is
    exactly what the `Tuesday-WorkingHours` file name claims. A month-first read
    would turn every day into the 7th of March/April/May/June/July.
    """
    date_part, _, time_part = raw.strip().partition(" ")
    day, month, year = (int(p) for p in date_part.split("/"))
    pieces = time_part.split(":")
    hour, minute = int(pieces[0]), int(pieces[1])
    second = int(pieces[2]) if len(pieces) > 2 else 0
    if 1 <= hour <= 7:  # the published attacks all happened in the afternoon
        hour += 12
    return datetime(year, month, day, hour, minute, second)


def _finite(value: str, column: str, fixes: list[str]) -> float:
    """Parse a numeric cell; `Inf`/`NaN` become 0.0 and are recorded in `fixes`."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        fixes.append(f"{column}={value!r} not numeric")
        return 0.0
    if not math.isfinite(number):
        fixes.append(f"{column}={value!r} not finite")
        return 0.0
    return number


def _record_id(src: str, dst: str, dport: str, label: str, bucket: datetime) -> str:
    """Stable across sampling settings: derived from the flow tuple, not row numbers."""
    slug = "".join(ch if ch.isascii() and ch.isalnum() else "_" for ch in label.lower().replace(" ", "_"))
    while "__" in slug:
        slug = slug.replace("__", "_")
    return f"{src}-{dport}-{dst}-{slug.strip('_')}-{bucket:%Y%m%dT%H%M}"


def _message(count: int, src: str, dst: str, dport: str, mean_pkts: float, bytes_total: float, bucket_seconds: int) -> str:
    """One per-bucket sentence for Jev; raises if a non-finite value would reach the text."""
    text = (
        f"{count} flows from {src} to {dst}:{dport} in {bucket_seconds} s, "
        f"mean {mean_pkts:.0f} pkts, {bytes_total:.0f} payload bytes"
    )
    for part in text.split(", "):
        if "inf" in part.lower() or "nan" in part.lower():
            raise ValueError(f"non-finite value leaked into rendered text: {text!r}")
    return text


def load(
    path: str | Path,
    *,
    source: str = SOURCE,
    bucket_seconds: int = 60,
    benign_keep: float = 0.05,
    seed: int = 20170704,
    report: dict[str, int] | None = None,
) -> Iterator[Event]:
    """Yield aggregated, trap-cleaned Events from one day CSV.

    `report`, when given, collects trap counters (dropped rows, sanitized values, ...).
    """
    stats = report if report is not None else {}
    fixes: list[str] = []
    rows_seen = rows_dropped_unlabeled = rows_dropped_duplicate = benign_dropped = 0

    buckets: dict[tuple, list] = {}
    seen_rows: set[tuple] = set()
    rng = random.Random(seed)

    with open(path, encoding="latin-1", newline="") as handle:
        reader = csv.reader(handle)
        header = [name.strip() for name in next(reader)]
        index = {name: i for i, name in enumerate(header)}
        for column in ("Source IP", "Destination IP", "Destination Port", "Timestamp", "Label"):
            if column not in index:
                raise ValueError(f"{path}: required column {column!r} missing; have {header[:8]}...")

        def col(row: list[str], name: str) -> str:
            """Whitespace-stripped cell by column name; the header carries stray spaces."""
            return row[index[name]].strip()

        for row in reader:
            rows_seen += 1
            label = col(row, "Label")
            if not label:
                rows_dropped_unlabeled += 1
                continue
            key = tuple(row)
            if key in seen_rows:
                rows_dropped_duplicate += 1
                continue
            seen_rows.add(key)

            if label.lower() == "benign" and rng.random() > benign_keep:
                benign_dropped += 1
                continue

            when = parse_timestamp(col(row, "Timestamp"))
            bucket = when.replace(second=0, microsecond=0) + timedelta(
                seconds=(when.second // bucket_seconds) * bucket_seconds
            )
            src, dst, dport = col(row, "Source IP"), col(row, "Destination IP"), col(row, "Destination Port")
            group_key = (src, dst, dport, label, bucket)
            pkts = (
                _finite(col(row, "Total Fwd Packets"), "Total Fwd Packets", fixes)
                + _finite(col(row, "Total Backward Packets"), "Total Backward Packets", fixes)
            )
            payload = (
                _finite(col(row, "Total Length of Fwd Packets"), "Total Length of Fwd Packets", fixes)
                + _finite(col(row, "Total Length of Bwd Packets"), "Total Length of Bwd Packets", fixes)
            )
            entry = buckets.setdefault(group_key, [0, 0.0, 0.0])
            entry[0] += 1
            entry[1] += pkts
            entry[2] += payload

    stats.update(
        rows_seen=rows_seen,
        rows_dropped_unlabeled=rows_dropped_unlabeled,
        rows_dropped_duplicate=rows_dropped_duplicate,
        benign_dropped=benign_dropped,
        numeric_fixes=len(fixes),
        events=len(buckets),
    )

    for (src, dst, dport, label, bucket), (count, pkts_sum, payload_sum) in buckets.items():
        yield Event(
            timestamp=bucket,
            source=source,
            entity=f"{dst}:{dport}",
            kind=kind_for_label(label),
            message=_message(count, src, dst, dport, pkts_sum / count, payload_sum, bucket_seconds),
            record_id=_record_id(src, dst, dport, label, bucket),
        )
