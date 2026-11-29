"""Generate the synthetic-dns events.jsonl deterministically (no external dataset).

    PYTHONPATH=src python scenarios/synthetic-dns/generate.py

One workstation starts beaconing over DNS TXT records; resolver latency, NXDOMAIN
bursts, an EDR alert and blocked egress follow. The obvious "the new EDR agent
broke DNS" is wrong: 1,239 other hosts on the same agent resolve normally, and the
anomaly is one host's TXT traffic. Committed output, auditable script.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

DAY = datetime(2026, 11, 28)
START = DAY.replace(hour=21, minute=40)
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
            "record_id": f"dns-{len(events) + 1:04d}",
        }
    )


def minute(offset: int, second: int = 0) -> datetime:
    """`offset` minutes after the 21:40 window start — wall clock only, no zone conversion."""
    return START + timedelta(minutes=offset, seconds=second)


# --- the decoy: an agent rollout five minutes before the first bad query -------
add(minute(5, 0), "edr", "WS-331", "agent_update",
    "EDR agent 7.4 pushed to 1,240 hosts; DNS inspection enabled by default")
add(minute(10, 0), "dns", "resolver-1", "dns_ok",
    "resolver-1 health: A-query p95 12 ms, 0 timeouts")

# --- the cause: one workstation queries the same name every minute -------------
add(minute(25, 0), "dns", "WS-331", "dns_txt",
    "WS-331 TXT query for sync.cdn-telemetry.example (TTL 180 s)")
add(minute(26, 0), "dns", "WS-331", "beacon",
    "WS-331 query pattern: 62 queries to the same name in 60 min, 58-63 s apart")

# --- effects: latency only on TXT, NXDOMAIN bursts, an alert, blocked egress ---
add(minute(30, 0), "dns", "resolver-1", "dns_latency",
    "TXT resolution p95 380 ms (baseline 14 ms) on resolver-1")
add(minute(40, 0), "dns", "resolver-1", "nxdomain",
    "NXDOMAIN burst 96/min: random subdomains of cdn-telemetry.example")
add(minute(45, 0), "dns", "resolver-1", "dns_ok",
    "A-query p95 13 ms across 1,238 hosts; only TXT queries are slow")
add(minute(60, 0), "edr", "WS-331", "edr_alert",
    "WS-331: svchost.exe spawned an unsigned DLL; DNS TXT volume anomaly")
add(minute(80, 0), "soc", "helpdesk", "ticket",
    "ticket opened: 'DNS latency on the office VLAN', assigned to network team")
add(minute(90, 0), "edr", "HS-0001", "dns_ok",
    "agent 7.4 DNS telemetry normal on 1,239 hosts; WS-331 is the only outlier")
add(minute(110, 0), "netflow", "WS-331", "egress",
    "WS-331 outbound 46 MB to 45.13.x.x:443 over the last 24 h (baseline 2 MB)")
add(minute(150, 0), "proxy", "WS-331", "egress_block",
    "blocked: sync.cdn-telemetry.example matches threat intelligence feed")

# --- the alternative: the upstream resolver does time out twice ----------------
add(minute(160, 0), "dns", "resolver-1", "resolver_error",
    "resolver-1 upstream timeout, 3 queries failed and retried successfully")
add(minute(170, 0), "dns", "resolver-1", "resolver_error",
    "resolver-1 upstream timeout again, 1 query failed; A-queries unaffected")

add(minute(200, 0), "soc", "helpdesk", "ticket",
    "host WS-331 isolated from the network pending forensics")
add(minute(210, 0), "dns", "WS-331", "dns_txt",
    "WS-331 TXT queries stop after isolation")
add(minute(220, 0), "dns", "resolver-1", "dns_latency",
    "TXT resolution p95 14 ms; latency back to baseline")

# --- background: healthy lookups across the fleet, one per host ----------------
for i in range(24):
    add(minute(15 + i * 9, 20), "dns", f"HS-{1000 + i}", "dns_ok",
        f"HS-{1000 + i} A-query resolved in {9 + i % 7} ms")

OUT.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events))
print(f"wrote {len(events)} events to {OUT}")
