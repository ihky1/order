"""Turn one LogHub Hadoop PageRank application into this scenario's window.

    python -m order fetch --dataset hadoop     # once, a 3.4 MB zip
    PYTHONPATH=src python scenarios/hadoop-no-route/generate.py

`application_1445144423722_0020` is labelled **Network disconnection** in the dataset's
`abnormal_label.txt`, and the lines say it plainly: from 18:05 the DFSClient cannot renew its
lease ("No route to host"), cannot open a block reader and cannot contact the ResourceManager,
and nothing recovers before the log ends at 18:28. This is the one real window in the repo whose
failure label was assigned by someone else.

`hadoop.kind_of` puts every WARN in one `warning` bucket, which would hide the three distinct
stories inside this window, so the three kinds below are re-read from the message text. The
overlay is local to this scenario: the disk-full window keeps the adapter's own kinds.
Every non-progress line is kept; only routine progress is sampled, because those benign reports
are the mass that hides the failure.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from order.adapters.hadoop import parse_app

APP = "application_1445144423722_0020"
OUT = Path(__file__).parent / "events.jsonl"
ZIP = Path(__file__).resolve().parents[2] / "data" / "raw" / "Hadoop.zip"
PROGRESS_EVERY = 4
MAX_MESSAGE = 160  # state._line shows 160, so keeping more would only inflate the committed file


def classify(row: dict) -> str:
    """One kind per real line, read from the message; a line no rule matches keeps the adapter's kind.

    `address_change` and `no_route` must stay apart: the re-addressing is what the window looks
    like, the missing route is what actually happened, and a single bucket would merge them.
    """
    message = row["message"]
    if message.startswith("Address change detected"):
        return "address_change"
    if "NoRouteToHost" in message or "No route to host" in message:
        return "no_route"
    if "ERROR IN CONTACTING RM" in message or "Could not contact RM" in message or "Failure sending status update" in message:
        return "rm_unreachable"
    return row["kind"]


def main() -> None:
    """Write `events.jsonl` sorted by time, reporting what was kept and what was sampled out."""
    rows = parse_app(ZIP, APP)
    for row in rows:
        row["kind"] = classify(row)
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
