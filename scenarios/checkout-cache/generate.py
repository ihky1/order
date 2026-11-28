"""Generate the checkout-cache events.jsonl deterministically (issue #6).

    PYTHONPATH=src python scenarios/checkout-cache/generate.py

One deploy ships a bad redis eviction policy 40 minutes before the incident; the
obvious "payment provider outage" is wrong. The output is committed, so the
scenario never needs regenerating - the script exists to make the data auditable.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

DAY = datetime(2026, 11, 27)
START = DAY.replace(hour=10, minute=0)
END = DAY.replace(hour=11, minute=20)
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
            "record_id": f"chk-{len(events) + 1:04d}",
        }
    )


def minute(offset: int, second: int = 0) -> datetime:
    """`offset` minutes after the 10:00 window start — all times are wall clock, never UTC-shifted."""
    return START + timedelta(minutes=offset, seconds=second)


# --- the deploy that matters: 40 minutes before the incident -------------------
add(minute(0), "deploy", "checkout-api", "deploy",
    "checkout-api v1.9.2 released by alice; redis config change: maxmemory-policy allkeys-lru -> volatile-ttl, maxmemory 512mb")

# --- quiet phase 10:00-10:37: healthy cache, healthy payments ------------------
for m in range(0, 38):
    ratio = 96 - (m % 3)
    add(minute(m, 5), "redis-cache", "redis-cache", "cache_hit",
        f"hit ratio {ratio}% over 4,100 lookups (baseline)")
    add(minute(m, 25), "checkout-api", "checkout-edge", "http_200",
        "checkout 200 rate 99.8%, p95 180 ms")
    if True:
        add(minute(m, 45), "payments", "payments-api", "payment_ok",
            f"{112 + (m * 7) % 14} charges ok, p95 {200 + (m * 13) % 30} ms, 0 rate limits")

# --- incident 10:40-11:01: mass evictions, misses flood the payments API -------
for m in range(40, 62):
    if m == 40:
        add(minute(m, 0), "redis-cache", "redis-cache", "eviction",
            "12,904 keys expired within 60 s (volatile-ttl reached steady state)")
    ratio = 62 if m == 40 else 12 + (m - 41) % 4
    add(minute(m, 5), "redis-cache", "redis-cache", "cache_miss",
        f"hit ratio collapsed to {ratio}%; 3,900 lookups missed cache in 60 s")
    add(minute(m, 15), "payments", "payments-api", "payment_error",
        f"provider returned 429 rate-limit on {30 + (m - 40) * 4}/118 charges, p95 latency 4.1 s")
    add(minute(m, 25), "checkout-api", "checkout-edge", "http_5xx",
        f"checkout 5xx rate {4 + (m - 40) * 0.4:.1f}% (baseline 0.2%)")

# --- the human layer: the obvious blame, then the facts ------------------------
add(minute(44), "payments", "payments-provider", "status",
    "provider status page: degraded performance, elevated latency on charge endpoints")
for i, user in enumerate(("user_a", "user_b", "user_c", "user_d", "user_e")):
    add(minute(45 + i * 2, 30), "tickets", user, "ticket",
        "card payment fails at checkout, error mentions the payment provider")
add(minute(50), "checkout-api", "oncall", "oncall_note",
    "provider API answers: all systems operational; 429 means rate limiting, not outage")
add(minute(55), "checkout-api", "oncall", "oncall_note",
    "redis evicted_keys counter spiked at 10:40; v1.9.2 diff shows maxmemory-policy allkeys-lru -> volatile-ttl")

# --- the fix and the recovery ---------------------------------------------------
add(minute(60), "deploy", "checkout-api", "deploy",
    "checkout-api v1.9.3 released by alice; rollback: maxmemory-policy restored to allkeys-lru")
for i, ratio in enumerate((38, 57, 71, 82, 90, 94)):
    add(minute(61 + i * 2, 5), "redis-cache", "redis-cache", "cache_hit",
        f"hit ratio recovered to {ratio}% (baseline 96%)")
add(minute(62), "payments", "payments-api", "payment_ok",
    "rate limits cleared: 0 of 121 charges rejected, p95 back to 220 ms")
add(minute(70, 25), "checkout-api", "checkout-edge", "http_200",
    "checkout 5xx rate 0.2% - back to baseline")
add(minute(75, 30), "tickets", "user_b", "ticket",
    "payments work again (follow-up from earlier ticket)")

events = [e for e in events if e["timestamp"] <= END.strftime("%Y-%m-%dT%H:%M:%S")]

with OUT.open("w", encoding="utf-8", newline="\n") as out:
    for event in events:
        out.write(json.dumps(event, ensure_ascii=False) + "\n")

print(f"wrote {OUT} ({len(events)} events)")
