"""Generate the synthetic-claims events.jsonl deterministically (no external dataset).

    PYTHONPATH=src python scenarios/synthetic-claims/generate.py

An eligibility feed switches date of birth to MM/DD/YYYY; dates with a day above
12 stop parsing, so valid members are auto-denied and the denial rate jumps. The
obvious "tighter fraud policy, shipped the same morning" is wrong: paid claims
continue and the denials track the birth-day digit. Committed output, auditable
script.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

DAY = datetime(2026, 11, 29)
START = DAY.replace(hour=7, minute=50)
OUT = Path(__file__).parent / "events.jsonl"

events: list[dict] = []


def add(when: datetime, source: str, entity: str, kind: str, message: str) -> None:
    """Append one event; record_id is the 1-based append order, so inserting mid-list renumbers the file."""
    events.append(
        {
            "timestamp": when.strftime("%Y-%m-%dT%H:%M:%S"),
            "source": source,
            "entity": entity,
            "kind": kind,
            "message": message,
            "record_id": f"ins-{len(events) + 1:04d}",
        }
    )


def minute(offset: int, second: int = 0) -> datetime:
    """`offset` minutes after the 07:50 window start — wall clock only, no zone conversion."""
    return START + timedelta(minutes=offset, seconds=second)


# --- two deploys five minutes apart: one real, one a decoy ---------------------
add(minute(0, 0), "deploy", "eligibility-feed", "feed_change",
    "eligibility-feed v3.2 deployed: DOB serialization changed from DD/MM/YYYY to MM/DD/YYYY")
add(minute(5, 0), "deploy", "claims-api", "policy_change",
    "claims-api v7 deployed: fraud velocity checks tightened (3 claims/24 h per member)")

# --- effects: denials, and they are not random --------------------------------
add(minute(15, 0), "claims", "CLM-1042", "claim_denied",
    "CLM-1042 denied: member DOB 13/07/1985 rejected as an invalid date")
add(minute(20, 0), "claims", "CLM-1043", "claim_denied",
    "CLM-1043 denied: member age computed as 4, pediatric rule not met (DOB 11/07/1985)")
add(minute(25, 0), "claims", "CLM-1044", "claim_denied",
    "CLM-1044 denied: eligibility lookup returned no active coverage")
add(minute(30, 0), "claims", "CLM-1045", "claim_denied",
    "CLM-1045 denied: member DOB 29/03/1990 rejected as an invalid date")
add(minute(35, 0), "claims", "CLM-1046", "claim_denied",
    "CLM-1046 denied: member DOB 31/12/1978 rejected as an invalid date")

add(minute(40, 0), "appeals", "APL-501", "appeal",
    "APL-501 filed: denial says invalid date of birth, card and ID both show 13/07/1985")
add(minute(55, 0), "calls", "support", "call",
    "member call: claim denied although coverage is active; DOB correct on the insurance card")
add(minute(65, 0), "appeals", "APL-502", "appeal",
    "APL-502 filed: same 'invalid date of birth' reason on a 62-year-old member")

# --- a second, plausible infrastructure story is not the cause -----------------
add(minute(50, 0), "eligibility", "bureau-b", "feed_timeout",
    "bureau-b lookup timeout 5 s, retried successfully in 90 ms")
add(minute(75, 0), "eligibility", "bureau-b", "feed_timeout",
    "bureau-b lookup timeout 5 s again, retry ok; 2 of 4,900 lookups affected")

# --- the pattern: paid claims continue, denials track the birth-day digit ------
add(minute(90, 0), "claims", "CLM-1050", "claim_paid",
    "CLM-1050 paid: member DOB 07/03/1988 (day <= 12) parsed as 1988-07-03")
add(minute(95, 0), "claims", "CLM-1051", "claim_paid",
    "CLM-1051 paid: member DOB 02/11/1979 parsed without error")
add(minute(100, 0), "eligibility", "eligibility-feed", "feed_error",
    "feed v3.2: 412 of 4,900 DOB values rejected as invalid (every rejected day-of-month is above 12)")

add(minute(110, 0), "calls", "support", "call",
    "third call about the same denial reason; support cannot override eligibility")
add(minute(120, 0), "appeals", "APL-503", "appeal",
    "APL-503 filed: member asks why a date that works on the portal fails in claims")

# --- rollback; paid rate returns ----------------------------------------------
add(minute(130, 0), "deploy", "eligibility-feed", "feed_change",
    "eligibility-feed rolled back to v3.1 (DD/MM/YYYY)")
add(minute(140, 0), "eligibility", "eligibility-feed", "feed_ok",
    "v3.1 reload complete: 4,900 of 4,900 DOB values parse correctly")
add(minute(150, 0), "claims", "CLM-1060", "claim_paid",
    "CLM-1060 paid after rollback; denial rate falling toward 4%")
add(minute(160, 0), "appeals", "APL-504", "appeal",
    "118 denied claims queued for automatic reversal and reprocessing")
add(minute(170, 0), "calls", "support", "call",
    "callbacks resolved; no member lost coverage")

# --- background: routine paid claims all morning, one per claim id -------------
for i in range(20):
    add(minute(10 + i * 8, 45), "claims", f"CLM-{2000 + i}", "claim_paid",
        f"CLM-{2000 + i} paid: routine outpatient claim, ${40 + i * 7}")

OUT.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events))
print(f"wrote {len(events)} events to {OUT}")
