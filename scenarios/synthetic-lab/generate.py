"""Generate the synthetic-lab events.jsonl deterministically (no external dataset).

    PYTHONPATH=src python scenarios/synthetic-lab/generate.py

A chemistry analyzer returns from maintenance without recalibration; its potassium
channel drifts high, so normal samples are reported critical, auto-repeated and held.
The obvious "the new reagent lot is bad" is wrong: the same lot on AU-1 reads normal.
The output is committed, so the scenario never needs regenerating - the script exists
to make the data auditable.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

DAY = datetime(2026, 11, 29)
START = DAY.replace(hour=7, minute=30)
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
            "record_id": f"lab-{len(events) + 1:04d}",
        }
    )


def minute(offset: int, second: int = 0) -> datetime:
    """`offset` minutes after the 07:30 window start — all times are wall clock, never UTC-shifted."""
    return START + timedelta(minutes=offset, seconds=second)


# --- quiet baseline: both analyzers read normally before the maintenance --------
add(minute(1, 10), "analyzer", "S-1090", "result_normal",
    "chemistry panel S-1090 on AU-2: potassium 4.0 mmol/L, sodium 140 normal")
add(minute(3, 25), "analyzer", "S-1091", "result_normal",
    "chemistry panel S-1091 on AU-1: potassium 4.2 mmol/L, sodium 139 normal")

# --- the cause: a return from service with no post-maintenance calibration ------
add(minute(5, 0), "maintenance", "AU-2", "maintenance",
    "preventive maintenance completed on chemistry analyzer AU-2: sample probe and pump seal replaced; analyzer returned to service")
add(minute(18, 0), "maintenance", "AU-2", "calibration",
    "post-maintenance calibration deferred: reagent probe flagged in use, next scheduled slot 16:00")

# --- the decoy: a new reagent lot arrives just before the first bad QC ----------
add(minute(32, 0), "lis", "LIS", "reagent_lot",
    "chemistry reagent lot LOT-7C (expiry 2027-03) loaded on AU-1 and AU-2; QC scheduled 08:10")

add(minute(40, 0), "qc", "AU-2", "qc_flag",
    "QC level 2 potassium 5.8 mmol/L (target 4.2), 1-2s warning; sodium 139 within limits")

# --- the effects: only AU-2 drifts; AU-1 reads normal on the same lot ----------
add(minute(50, 0), "lis", "S-1042", "result_high",
    "critical potassium 6.1 mmol/L reported for S-1042 (ref 3.5-5.1); sodium 139 normal; analyzer AU-2")
add(minute(58, 0), "analyzer", "S-1043", "result_normal",
    "chemistry panel S-1043 on AU-1: potassium 4.1 mmol/L normal (same LOT-7C)")
add(minute(63, 0), "analyzer", "S-1044", "result_normal",
    "chemistry panel S-1044 on AU-1: potassium 4.3 mmol/L normal (same LOT-7C)")

add(minute(65, 0), "analyzer", "S-1050", "hemolysis",
    "specimen S-1050 flagged hemolyzed on receipt; potassium result suppressed")

add(minute(70, 0), "lis", "S-1042", "repeat_test",
    "critical potassium auto-repeated on the same specimen: 6.0 mmol/L")
add(minute(82, 0), "lis", "S-1042", "repeat_test",
    "fresh draw S-1042R: potassium 5.9 mmol/L - not a specimen artifact")
add(minute(95, 0), "tickets", "helpdesk", "callback",
    "clinician callback on S-1042: potassium 6.1 in an asymptomatic patient; asks whether the analyzer is calibrated")

add(minute(102, 0), "lis", "S-1051", "result_high",
    "critical potassium 5.9 mmol/L reported for S-1051; sodium 140 normal; analyzer AU-2")
add(minute(110, 0), "lis", "S-1052", "result_high",
    "critical potassium 6.2 mmol/L reported for S-1052; analyzer AU-2")
add(minute(120, 0), "lis", "S-1051", "repeat_test",
    "repeat on a fresh draw S-1051R: potassium 5.8 mmol/L")

add(minute(130, 0), "qc", "AU-2", "qc_flag",
    "QC level 3 potassium 6.0, 1-3s reject; sodium within limits")
add(minute(140, 0), "lis", "LIS", "result_delay",
    "38 chemistry results held pending QC review (release blocked)")
add(minute(150, 0), "lis", "LIS", "result_delay",
    "52 chemistry results held; median release delay 41 min")

# --- the lab blames the lot; the analyzer is recalibrated and recovers ----------
add(minute(160, 0), "lis", "LIS", "reagent_lot",
    "LOT-7C quarantined for investigation by the lab supervisor")
add(minute(170, 0), "analyzer", "S-1055", "result_normal",
    "chemistry panel S-1055 on AU-1: potassium 4.4 mmol/L normal (same LOT-7C)")

add(minute(180, 0), "maintenance", "AU-2", "calibration",
    "recalibration of the AU-2 potassium channel: photometer drift +0.42 mV (outside +/-0.15)")
add(minute(195, 0), "qc", "AU-2", "qc_ok",
    "QC level 2 potassium 4.2 within limits after recalibration")
add(minute(210, 0), "qc", "AU-2", "qc_ok",
    "QC level 3 potassium 4.3 within limits; held results released")
add(minute(215, 0), "analyzer", "S-1060", "result_normal",
    "chemistry panel S-1060 on AU-2 after recalibration: potassium 4.0 mmol/L")
add(minute(220, 0), "tickets", "helpdesk", "callback",
    "repeat callbacks resolved; no patient treated for hyperkalemia")

# --- background traffic: routine panels, one per sample, so no burst is invented
for i in range(30):
    add(minute(20 + i * 7, 13), "analyzer", f"S-{1100 + i}", "result_normal",
        f"chemistry panel S-{1100 + i}: potassium {3.6 + (i % 8) / 10:.1f} mmol/L, sodium {138 + i % 4} normal")

OUT.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events))
print(f"wrote {len(events)} events to {OUT}")
