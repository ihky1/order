"""Turn one LogHub Hadoop application into this scenario's window (issue #47).

    python -m order fetch --dataset hadoop     # once, a 3.4 MB zip
    python scenarios/hadoop-disk-full/generate.py

`application_1445182159119_0002` is labelled **Disk full** in the dataset's `abnormal_label.txt`:
one map attempt cannot find a writable local directory, YARN retries it elsewhere, and the job
still succeeds — which is why nobody looks again. Every diagnostic line is kept; only every third
routine progress line is, because those benign reports are the mass that hides the failure.
The output is committed, so the scenario never needs regenerating — the script exists to make the
conversion auditable.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from order.adapters.hadoop import parse_app

APP = "application_1445182159119_0002"
OUT = Path(__file__).parent / "events.jsonl"
ZIP = Path(__file__).resolve().parents[2] / "data" / "raw" / "Hadoop.zip"
PROGRESS_EVERY = 3
MAX_MESSAGE = 120  # the head of a Hadoop line carries the signature; HDFS paths past it cost tokens


def main() -> None:
    """Write `events.jsonl` sorted by time, reporting what was kept and what was sampled out."""
    rows = parse_app(ZIP, APP)
    for row in rows:
        if len(row["message"]) > MAX_MESSAGE:
            row["message"] = row["message"][: MAX_MESSAGE - 1] + "…"
    counts = Counter(row["kind"] for row in rows)
    kept = [
        row for index, row in enumerate(rows) if row["kind"] != "progress" or index % PROGRESS_EVERY == 0
    ]
    with OUT.open("w", encoding="utf-8", newline="\n") as out:
        for row in kept:
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
    ids = {row["record_id"] for row in kept}
    assert len(ids) == len(kept), "record ids must be unique"
    assert {row["kind"] for row in kept} == {row["kind"] for row in rows}, "sampling must not drop a kind"
    print(f"parsed {len(rows)} events from {APP}: {dict(counts)}")
    print(f"wrote {OUT} ({len(kept)} events, {len(rows) - len(kept)} routine progress lines sampled out)")


if __name__ == "__main__":
    main()
