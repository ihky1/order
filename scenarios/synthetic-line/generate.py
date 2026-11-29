"""Generate the synthetic-line events.jsonl deterministically (no external dataset).

    PYTHONPATH=src python scenarios/synthetic-line/generate.py

A CNC line's coolant filter clogs, the spindle heats up and bores drift out of
tolerance on shift B. The obvious "bad steel lot" and "new operator" are wrong:
line L1 runs the same lot and the same operator at a 0.3% reject rate. The output
is committed, so the scenario never needs regenerating - the script exists to make
the data auditable.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

DAY = datetime(2026, 11, 29)
START = DAY.replace(hour=6, minute=0)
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
            "record_id": f"mfg-{len(events) + 1:04d}",
        }
    )


def minute(offset: int, second: int = 0) -> datetime:
    """`offset` minutes after the 06:00 shift start — wall clock only, no zone conversion."""
    return START + timedelta(minutes=offset, seconds=second)


# --- shift start: new operator, new steel lot, both plausible and both innocent -
add(minute(0, 0), "hr", "op-22", "operator_change",
    "shift B start: operator op-22 logged in at line L2 (first shift after training)")
add(minute(5, 0), "mes", "L1", "material_lot",
    "steel lot STL-441 loaded on L1 and L2; hardness cert 214 HB (spec 200-230)")

# --- the cause: coolant pressure falls on L2 before anything else moves --------
add(minute(12, 0), "plc", "L2", "coolant",
    "L2 coolant pressure 4.1 bar, flow 24 L/min (nominal)")
add(minute(20, 0), "plc", "L2", "coolant",
    "L2 coolant pressure 2.6 bar, flow 11 L/min (low-pressure warning)")
add(minute(35, 0), "plc", "L2", "spindle_temp",
    "L2 spindle temperature 52.4 C (baseline 41.5 C, +10.9 C)")

# --- the effects: oversize bores on L2 only ------------------------------------
add(minute(50, 0), "qc", "P-1001", "dim_out_of_spec",
    "P-1001 bore 25.041 mm, tolerance 25.000 +/- 0.010 (L2)")
add(minute(58, 0), "qc", "P-1002", "dim_out_of_spec",
    "P-1002 bore 25.038 mm, tolerance 25.000 +/- 0.010 (L2)")
add(minute(65, 0), "mes", "L2", "reject",
    "L2 reject rate 8.2% over 96 parts (baseline 0.4%)")
add(minute(72, 0), "mes", "L1", "part_ok",
    "L1 first-pass yield 99.7% on the same lot STL-441")

add(minute(80, 0), "qc", "L2", "qc_hold",
    "L2 batch B-2291 placed on quality hold pending dimensional review")
add(minute(90, 0), "qc", "STL-441", "material_lot",
    "lot STL-441 hardness re-checked on 3 samples: 209, 213, 218 HB, within spec")
add(minute(100, 0), "plc", "L2", "alarm",
    "L2 alarm A-117: coolant filter differential pressure 1.8 bar (limit 1.2)")
add(minute(115, 0), "mes", "L2", "scrap",
    "41 parts scrapped on L2, 63 moved to rework")

# --- maintenance replaces the filter; temperatures and bores recover ------------
add(minute(120, 0), "maintenance", "L2", "maintenance",
    "coolant filter replaced on L2 after differential-pressure alarm")
add(minute(130, 0), "plc", "L2", "coolant",
    "L2 coolant pressure 4.1 bar, flow 23 L/min restored")
add(minute(140, 0), "plc", "L2", "spindle_temp",
    "L2 spindle temperature 41.8 C, back to baseline")
add(minute(155, 0), "qc", "P-1009", "part_ok",
    "P-1009 bore 25.002 mm, in tolerance after rework (L2)")
add(minute(160, 0), "qc", "L2", "qc_release",
    "L2 batch B-2291 released after rework; 100% dimensional inspection passed")

add(minute(190, 0), "hr", "op-22", "operator_change",
    "op-22 moved to line L1 at 09:10; L1 reject rate unchanged at 0.3%")

# --- background: good parts on both lines all shift ----------------------------
for i in range(28):
    add(minute(8 + i * 7, 30), "qc", f"P-{2000 + i}", "part_ok",
        f"P-{2000 + i} bore 25.{i % 9:03d} mm, in tolerance (line {'L1' if i % 2 else 'L2'})")

OUT.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events))
print(f"wrote {len(events)} events to {OUT}")
