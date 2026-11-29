"""Generate the synthetic-settlement events.jsonl deterministically (no external dataset).

    PYTHONPATH=src python scenarios/synthetic-settlement/generate.py

The settlement scheduler reads its cutoff as local time, and the host is UTC+4, so the
13:00 cutoff fires at 09:00 UTC and cuts the day in half; the acquirer rejects the
unbalanced files it receives. The obvious "acquirer outage" is wrong: acquirer and
ledger are green, the next file cut at the right hour is accepted first try.
Committed output, auditable script.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

START = datetime(2026, 11, 29, 8, 0)
OUT = Path(__file__).parent / "events.jsonl"

events: list[dict] = []


def add(when: datetime, source: str, entity: str, kind: str, message: str) -> None:
    """Append one event; record_id is the append order, so inserting mid-list renumbers the file."""
    events.append(
        {
            "timestamp": when.strftime("%Y-%m-%dT%H:%M:%S"),
            "source": source,
            "entity": entity,
            "kind": kind,
            "message": message,
            "record_id": f"st-{len(events) + 1:04d}",
        }
    )


def minute(offset: int, second: int = 0) -> datetime:
    """`offset` minutes after the 08:00 window start; wall clock only, no zone conversion."""
    return START + timedelta(minutes=offset, seconds=second)


# --- the scheduler change and the early cutoff -------------------------------
add(minute(55), "deploy", "settlement-scheduler", "cutoff_shift",
    "settlement-scheduler v5 reads `cutoff` as local time; host TZ is UTC+4, so 13:00 local = 09:00 UTC")
add(minute(62), "settlement", "batch B-11", "settlement_late",
    "batch B-11 cut at 09:00 UTC with 41% of the day's transactions; expected cutoff 23:59 UTC")
add(minute(70), "settlement", "batch B-11", "settlement_late",
    "B-11 sent at 09:01 UTC, 5 h 58 min earlier than every previous day this quarter")

# --- the visible failure: the acquirer rejects an unbalanced file ------------
add(minute(85), "acquirer", "batch B-11", "acquirer_error",
    "B-11 rejected: totals do not reconcile (missing 8 214 transactions)")
add(minute(95), "ops", "settlement", "alert",
    "ops alert: settlement file rejected, merchant funding delayed")
add(minute(100), "acquirer", "acquirer", "acquirer_ok",
    "acquirer status page: all endpoints operational; last file accepted 03:15 UTC")
add(minute(105), "ledger", "ledger", "ledger_ok",
    "ledger write lock free; posting latency 12 ms; nothing queued behind settlement")
add(minute(108), "ledger", "ledger", "ledger_lock",
    "ledger write lock held 90 s for a nightly checkpoint; settlement posting unaffected")

# --- the scheduler's own log shows the timezone arithmetic ------------------
add(minute(120), "settlement", "settlement-scheduler", "cutoff_shift",
    "scheduler log: cutoff evaluated as 13:00 local (UTC+4) = 09:00 UTC; 41% of transactions present")
add(minute(150), "settlement", "batch B-12", "settlement_late",
    "B-12 re-sent at 10:30 UTC; duplicates suppressed by idempotency key, still 41% of the day")

# --- the fix, and the same acquirer accepting the next file -----------------
add(minute(175), "deploy", "settlement-scheduler", "cutoff_shift",
    "v5.1 deployed: cutoff parsed as UTC; next run scheduled 23:59 UTC")
add(minute(185), "settlement", "batch B-13", "settlement_ok",
    "B-13 cut with 100% of the day's transactions, 4 902 records reconciled")
add(minute(190), "acquirer", "batch B-13", "acquirer_ok",
    "B-13 accepted first try by the same acquirer endpoint")
add(minute(200), "ops", "settlement", "alert",
    "backlog cleared: 8 214 transactions posted, funding window moved to 11:30 UTC")

# --- background: transactions settling normally all morning -----------------
for i in range(26):
    add(minute(10 + i * 9, 40), "transactions", f"TXN-{7000 + i}", "txn_ok",
        f"TXN-{7000 + i} authorised ${12 + i * 3}.{i:02d}, captured, settled in T+1 batch")

OUT.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events))
print(f"wrote {len(events)} events to {OUT}")
