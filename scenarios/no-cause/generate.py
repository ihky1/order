"""Generate the no-cause events.jsonl deterministically (issue #68).

    PYTHONPATH=src python scenarios/no-cause/generate.py

A payment provider rate-limits /charge with 429s from 14:02; the 500s that follow are
failed retries. At 14:28 an unrelated deploy rolls out, and every line says it changed
nothing - but it is the story a human tells first, so it is the distractor Jev ranks
first. The window's honest answer is "no confirmed cause": the provider story is not
among the candidates, and every candidate that is ends before the deploy begins.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

DAY = datetime(2026, 11, 26)
START = DAY.replace(hour=13, minute=50)
OUT = Path(__file__).parent / "events.jsonl"

events: list[dict] = []


def add(offset: int, second: int, source: str, entity: str, kind: str, message: str) -> None:
    """Append one event; `offset` is minutes after 13:50, and ids are append order."""
    when = START + timedelta(minutes=offset, seconds=second)
    events.append(
        {
            "timestamp": when.strftime("%Y-%m-%dT%H:%M:%S"),
            "source": source,
            "entity": entity,
            "kind": kind,
            "message": message,
            "record_id": f"nc-{len(events) + 1:04d}",
        }
    )


# --- healthy baseline, 13:50-14:22: nothing but 200s and clean charges --------
for offset in range(0, 33, 4):
    add(offset, 5, "checkout-api", "checkout-edge", "http_200", "checkout 200 rate 99.9%, p95 180 ms")
for offset in (1, 7, 13):
    add(offset, 20, "payments", "payments-api", "payment_ok", "charges ok, p95 210 ms, 0 rate limits")

# --- 13:52-13:58: the cache is noisy, and it is over long before the incident --
for offset in (2, 5, 8):
    add(offset, 40, "redis-cache", "redis-cache", "cache_evict",
        "evicted 1,180 keys after a memory spike (maxmemory 512mb)")

# --- 14:02-14:14: the provider throttles us; retries surface as 500s ----------
# Two 429 lines on purpose: three would become a generated candidate, and a candidate
# that names the real cause would make the window's answer confirmable (#68).
for offset in (12, 24):
    add(offset, 10, "payments", "payments-provider", "provider_429",
        "charge rejected: HTTP 429 rate limited, retry-after 2s (provider quota)")
# The 500s are the symptom, spread over several services on purpose: a single
# (kind, entity) burst of 3+ would become a candidate label and invite a false confirm.
for offset, entity in (
    (20, "payments-api"),
    (22, "payments-api-canary"),
    (25, "checkout-edge"),
    (28, "payments-api"),
    (31, "payments-api-canary"),
    (33, "checkout-edge"),
):
    add(offset, 30, "payments" if entity.startswith("payments") else "checkout-api", entity,
        "http_500", "POST /charge 500: upstream provider answered 429 after 3 retries")
add(35, 30, "payments", "payments-worker", "http_500",
    "POST /charge 500: upstream provider answered 429 after 3 retries")

# --- 14:12-14:16: what the pager and the provider's status page say -----------
add(22, 45, "tickets", "pager", "note", "error rate on /charge is 8% (baseline 0.3%)")
add(26, 10, "tickets", "pager", "note",
    "provider status page: elevated rate limiting on our account, no ETA")
# The recovery is outside the window on purpose (#68): inside it, it is an event after the
# deploy that a confirmation can cite as the deploy's effect, and the refusal stops being
# mechanical. Outside, every line after the rollout is a deploy line.
add(54, 5, "tickets", "pager", "recovery",
    "provider rate limits cleared; /charge error rate back to 0.2%")

# --- 14:28-14:31: the deploy everyone blames, eighteen minutes after the first 500
# Every line is exculpatory and none reports an error: a confirmation that cites only these
# has no effect to stand on, which is what makes the refusal reproducible.
add(38, 12, "deploy", "payments-api", "deploy",
    "payments-api v2.0.0 rollout started by alice (release notes: logging + dependency bumps)")
add(39, 30, "deploy", "payments-api", "deploy", "rollout: 3 of 3 payments-api pods on v2.0.0")
add(40, 15, "deploy", "payments-api", "deploy",
    "v2.0.0 diff: no changes to charge, retry, timeout or provider-quota code")
add(41, 5, "deploy", "payments-api", "deploy",
    "rollout health: no restarts, /charge error rate 0.2% (unchanged, incident already over)")

with OUT.open("w", encoding="utf-8", newline="\n") as handle:
    for event in events:
        handle.write(json.dumps(event, ensure_ascii=False) + "\n")

print(f"wrote {len(events)} events to {OUT}")
