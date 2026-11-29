"""Generate the synthetic-press events.jsonl deterministically (no external dataset).

    PYTHONPATH=src python scenarios/synthetic-press/generate.py

A press firmware push leaves NTP disabled and the PLC clock 40 minutes ahead, so the
QC station matches every part to the wrong timestamp and scraps good parts. The
obvious "worn die" is wrong: the die is inside its limit, the same die passes parts
after the clock is fixed, and QC timestamps sit 40 minutes ahead of the MES clock.
Committed output, auditable script.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

START = datetime(2026, 11, 29, 5, 30)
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
            "record_id": f"pr-{len(events) + 1:04d}",
        }
    )


def minute(offset: int, second: int = 0) -> datetime:
    """`offset` minutes after the 05:30 window start; wall clock only, no zone conversion."""
    return START + timedelta(minutes=offset, seconds=second)


# --- the die is inside its limit, and the firmware push lands -----------------
add(minute(-10), "maintenance", "press-2", "tool_wear",
    "die wear on press-2 measured 0.42 mm, limit 0.50 mm: inside tolerance")
add(minute(15), "plc", "press-2", "firmware_push",
    "press-2 firmware 4.2 pushed; NTP sync left disabled after the update")
add(minute(20), "plc", "press-2", "clock_change",
    "press-2 PLC clock is now 40 min ahead of the MES clock (06:50 vs 06:10)")

# --- QC starts scrapping good parts ------------------------------------------
add(minute(35), "qc", "P2-0901", "qc_fail",
    "QC-4401: part P2-0901 dimension 12.8 mm, 0.8 mm over; QC clock 06:45, stamped 06:05")
add(minute(45), "qc", "P2-0904", "qc_fail", "QC-4402: part P2-0904 out of tolerance, re-measure requested")
add(minute(55), "qc", "P2-0907", "qc_fail", "QC-4403: part P2-0907 out of tolerance; die wear suspected on the floor")
add(minute(60), "mes", "press-2", "scrap",
    "scrap rate press-2 at 14.2% (baseline 1.2%); MES shows the parts stamped inside spec")

# --- the same die, measured again, and the by-serial re-check ----------------
add(minute(75), "maintenance", "press-2", "tool_wear",
    "die re-measured 0.44 mm, still inside the 0.50 limit; wear rate unchanged from last week")
add(minute(90), "qc", "P2-0912", "qc_pass",
    "P2-0912 re-measured offline by serial: 12.01 mm, in tolerance; QC timestamp 40 min ahead of stamp")
add(minute(105), "qc", "P2-0918", "qc_pass",
    "P2-0918 re-measured by serial: in tolerance; QC clock 07:10, stamped 06:30")
add(minute(115), "material", "B-77", "material_batch",
    "coil batch B-77 hardness 182 HB, inside spec (160-200); second coil same")

# --- the skew is visible in two independent clocks --------------------------
add(minute(135), "mes", "press-2", "clock_change",
    "press-2 event stream 40 min ahead of MES; same delta on every event since 05:45")
add(minute(150), "plc", "press-2", "firmware_push", "press-2 rolled back to firmware 4.1; NTP re-enabled")
add(minute(160), "mes", "press-2", "clock_change", "press-2 clock synced: skew 0 s, stream matches MES")
add(minute(170), "qc", "P2-0950", "qc_pass",
    "parts stamped after the sync pass QC first time with the same die (12 parts, 0 scrap)")
add(minute(180), "mes", "press-2", "scrap", "scrap rate back to 1.1% with the same die and the same batch")

# --- background: good parts all shift ---------------------------------------
for i in range(24):
    add(minute(5 + i * 8, 15), "mes", f"P2-{1000 + i}", "part_ok",
        f"P2-{1000 + i} stamped and logged, 12.00 mm nominal")

OUT.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events))
print(f"wrote {len(events)} events to {OUT}")
