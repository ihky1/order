"""LogHub Hadoop adapter: one MapReduce application's container logs -> event rows (issue #47).

A MapReduce application is a folder of per-container `.log` files inside the LogHub archive,
in a format no other source in this repo emits:

    2015-10-19 14:26:28,977 WARN [main] org.apache.hadoop.mapred.YarnChild: Exception running child : ...

`parse_app` turns one folder into the same `{timestamp, source, entity, kind, message, record_id}`
rows `logfile.FieldMap` already reads, so the core needs no Hadoop knowledge:

    >>> from order.adapters.hadoop import parse_app
    >>> rows = parse_app("data/raw/Hadoop.zip", "application_1445182159119_0002")

Continuation lines (stack-trace frames) are folded into the event above them: dropping them
would delete the exception that explains the failure.
"""

from __future__ import annotations

import re
import zipfile
from datetime import datetime
from pathlib import Path

# `2015-10-19 14:26:28,977 WARN [main] org.apache...Class: message`
LOG_LINE = re.compile(
    r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3}) (INFO|WARN|ERROR|FATAL|DEBUG|TRACE) "
    r"(\[[^\]]*\]) ([^:]+): (.*)$"
)
MAX_MESSAGE = 300


def kind_of(level: str, message: str) -> str:
    """One event kind per line; specific messages win over the level, routine output stays `progress`.

    The level alone is not enough: Hadoop reports a dead task attempt at INFO. `progress` must stay
    the overwhelming majority — and it must include the routine churn that looks like a fault: the
    ApplicationMaster killing speculative duplicates ("Container killed by the ApplicationMaster",
    "Exit code is 137"), its `KILLING attempt` cleanup, and YarnChild's 0 ms IPC retry loop. Reading
    that churn as memory pressure is the mistake this scenario exists to catch.
    """
    if "DiskChecker" in message or "Could not find any valid local directory" in message:
        return "disk_error"
    if "Could not delete" in message:
        return "cleanup_warning"
    if "to FAILED" in message or "to KILLED" in message:
        return "task_retry"
    if level in ("ERROR", "FATAL"):
        return "error"
    if level == "WARN":
        return "warning"
    return "progress"


def component(logger: str) -> str:
    """The emitting class, e.g. `MRAppMaster` — who saw this, which is what an entity means here."""
    return logger.rsplit(".", 1)[-1].split("$", 1)[0]


def parse_lines(text: str, *, container: str, source: str = "hadoop") -> list[dict]:
    """One container's log text -> rows, with record ids unique per container line.

    A line that does not match `LOG_LINE` is a stack frame: it is appended to the event above it,
    because the frame names the exception's cause. A frame before the first event has no parent and
    is dropped — the archive has no such file, and inventing an event would be a silent edit.
    """
    rows: list[dict] = []
    for line_no, raw in enumerate(text.splitlines(), start=1):
        match = LOG_LINE.match(raw)
        if match is None:
            if rows and raw.strip():
                parent = rows[-1]
                if len(parent["message"]) < MAX_MESSAGE:
                    parent["message"] = f"{parent['message']} | {raw.strip()}"[:MAX_MESSAGE]
            continue
        stamp, level, _thread, logger, message = match.groups()
        rows.append(
            {
                "timestamp": datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S,%f").isoformat(timespec="milliseconds"),
                "source": source,
                "entity": component(logger),
                "kind": kind_of(level, message),
                "message": message.strip()[:MAX_MESSAGE],
                "record_id": f"hdp-{container}-{line_no:05d}",  # container carries the app attempt (_01_000009)
            }
        )
    return rows


def parse_app(archive: str | Path, application: str, *, source: str = "hadoop") -> list[dict]:
    """Every container log of one application -> rows sorted by time; ValueError if it is missing.

    Reads from the zip directly so the 48 MiB of logs are never extracted; `application` must be the
    top-level folder name (`application_1445182159119_0002`), not a container.
    """
    archive = Path(archive)
    with zipfile.ZipFile(archive) as zf:
        members = sorted(
            name for name in zf.namelist() if name.startswith(f"{application}/") and name.endswith(".log")
        )
        if not members:
            raise ValueError(
                f"{application} is not in {archive}; run `python -m order fetch --dataset hadoop`"
            )
        rows: list[dict] = []
        for name in members:
            # Container ids restart at 000001 on every app attempt, so `_01_000009` and `_02_000009`
            # are different containers; keeping only the last part would merge their record ids.
            container = "-".join(Path(name).stem.split("_")[-2:])
            rows.extend(parse_lines(zf.read(name).decode("utf-8", "replace"), container=container, source=source))
    return sorted(rows, key=lambda row: row["timestamp"])
