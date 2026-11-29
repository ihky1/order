"""Generate the synthetic-ward events.jsonl deterministically (no external dataset).

    PYTHONPATH=src python scenarios/synthetic-ward/generate.py

A telemetry gateway starts reporting lactate in mmol/L while the sepsis rule still
compares against mg/dL, so every value reads about 1.1 and no ward-3 alert fires.
The obvious "short-staffed night shift" is wrong: ward-5 runs the same rota and its
alerts fire normally, and the first ward-3 alert appears the moment the gateway is
rolled back. Committed output, auditable script.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

START = datetime(2026, 11, 29, 20, 0)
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
            "record_id": f"wd-{len(events) + 1:04d}",
        }
    )


def minute(offset: int, second: int = 0) -> datetime:
    """`offset` minutes after the 20:00 window start; wall clock only, no zone conversion."""
    return START + timedelta(minutes=offset, seconds=second)


# --- the night rota, and the gateway that changed the units --------------------
add(minute(40), "nursing", "ward-3", "staffing_change",
    "night rota: 4 nurses on ward-3, 6 on ward-5 (as every night this month)")
add(minute(55), "deploy", "telemetry-gateway", "unit_change",
    "telemetry-gateway v4.0 deployed: lactate reported in mmol/L; sepsis threshold left at 2.0 mg/dL")

# --- abnormal lactates that should have fired ---------------------------------
add(minute(70), "vitals", "P-1042", "lactate_high",
    "P-1042 lactate 4.8 mg/dL recorded as 1.1 (mmol/L); sepsis rule sees 1.1 < 2.0, no alert")
add(minute(80), "vitals", "P-1042", "deterioration",
    "P-1042 MAP 62 mmHg, HR 118, RR 28; no alert raised")
add(minute(95), "vitals", "P-1047", "lactate_high",
    "P-1047 lactate 5.2 mg/dL recorded as 1.2; no alert raised")
add(minute(110), "vitals", "P-1047", "deterioration",
    "P-1047 urine output 15 mL/h, GCS 14")

# --- the same rota elsewhere still alerts: staffing is not the cause -----------
add(minute(130), "alerts", "P-1055", "alert_raised",
    "ward-5 P-1055 sepsis alert fired (lactate 3.9 mg/dL, gateway v3 on ward-5)")
add(minute(200), "alerts", "P-1058", "alert_raised",
    "ward-5 P-1058 sepsis alert fired; ward-5 runs the same four-nurse rota")

# --- the ward notices the quiet, then the patient crashes ----------------------
add(minute(160), "nursing", "ward-3", "handover",
    "handover note: no sepsis alerts on ward-3 tonight, monitor still shows values")
add(minute(170), "vitals", "P-1051", "sensor_fault",
    "bedside probe on P-1051 lost contact for 40 s, reconnected; other probes on ward-3 reporting")
add(minute(225), "vitals", "P-1042", "deterioration",
    "P-1042 systolic 78 mmHg, unresponsive to fluids")
add(minute(240), "alerts", "P-1042", "rapid_response",
    "MET call for P-1042, 170 min after the first abnormal lactate")

# --- rollback; the alerts come back at once ----------------------------------
add(minute(300), "deploy", "telemetry-gateway", "unit_change",
    "telemetry-gateway rolled back to v3.9 (lactate in mg/dL)")
add(minute(305), "alerts", "P-1042", "alert_raised",
    "P-1042 re-scored on v3.9: lactate 4.8 mg/dL, sepsis alert fires immediately")
add(minute(310), "alerts", "P-1047", "alert_raised",
    "P-1047 re-scored: lactate 5.2 mg/dL, alert fires within one minute of rollback")
add(minute(320), "nursing", "ward-3", "handover",
    "two patients moved to ICU; rota unchanged, monitors unchanged, alerts restored")

# --- background: routine observations all night -------------------------------
for i in range(28):
    add(minute(5 + i * 10, 30), "vitals", f"P-{1100 + i}", "vitals_ok",
        f"P-{1100 + i}: HR {60 + i % 20}, SpO2 {95 + i % 4}%, lactate 0.9 mmol/L (normal)")

OUT.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events))
print(f"wrote {len(events)} events to {OUT}")
