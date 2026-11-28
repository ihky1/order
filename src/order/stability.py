"""Perturbation runs: does the verdict survive the noise it claims to survive (#56)?

Four deterministic variants of the *same* window and the *same* candidate pool: extra
duplicates, one skewed clock, the rarest source dropped, and no obvious story in the pool.
Any variant that moves the leader is named, so "stable" is a measured claim, not a boast.
"""

from __future__ import annotations

import random
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .events import Event, timeline
from .jev import JevError
from .noise import DEFAULT_SEED, make_noisy
from .runner import DEFAULT_CACHE_DIR, RunError, load, load_events, prepare_events, run_scenario
from .scenario import Scenario
from .verify import VerificationError

PERTURBATIONS = ("duplicates", "skew", "drop_source", "no_distractor")
DUPLICATE_SHARE = 0.15
SKEW_SECONDS = 120


def with_duplicates(events: Sequence[Event], seed: int = DEFAULT_SEED) -> tuple[Event, ...]:
    """Every event kept plus ~15% replayed copies suffixed `~copy`; deterministic per seed.

    Suffixed locally, not through `make_noisy`: the base window may already hold `~dupN`
    copies and a second pass would reuse those ids, which is a duplicate-record error.
    """
    rng = random.Random(seed)
    ordered = timeline(events)
    copies = [replace(e, record_id=f"{e.record_id}~copy") for e in ordered if rng.random() < DUPLICATE_SHARE]
    return timeline(list(ordered) + copies)


def with_skewed_clock(events: Sequence[Event], seed: int = DEFAULT_SEED) -> tuple[Event, ...]:
    """One entity's clock shifted by two minutes; events pushed past the window end fall out."""
    return make_noisy(events, seed=seed, duplicates=0.0, skew_seconds=SKEW_SECONDS, unrelated_incident=False)


def rarest_source(window: Sequence[Event]) -> str | None:
    """The source with the fewest events in the window, or None when there is only one.

    Ties break on the name so the dropped source never depends on event order.
    """
    counts: dict[str, int] = {}
    for event in window:
        counts[event.source] = counts.get(event.source, 0) + 1
    if len(counts) < 2:
        return None
    return min(sorted(counts), key=lambda name: counts[name])


def without_source(events: Sequence[Event], source: str) -> tuple[Event, ...]:
    """The window minus every event of `source`; order is preserved, the rest is untouched."""
    return tuple(event for event in events if event.source != source)


def _variant(
    name: str,
    window: Sequence[Event],
    seed: int,
) -> tuple[tuple[Event, ...] | None, dict[str, Any], str | None]:
    """Events, extra `run_scenario` flags, and the reason a variant cannot run (or None)."""
    if name == "duplicates":
        return with_duplicates(window, seed), {}, None
    if name == "skew":
        return with_skewed_clock(window, seed), {}, None
    if name == "drop_source":
        source = rarest_source(window)
        if source is None:
            return None, {}, "the window has a single source"
        return without_source(window, source), {}, None
    if name == "no_distractor":
        return timeline(window), {"drop_distractor": True}, None
    raise ValueError(f"unknown perturbation {name!r}")


def _row(name: str, base: Mapping[str, Any], result: Mapping[str, Any], leader: Mapping[str, Any] | None) -> dict[str, Any]:
    """One variant's answer: who leads, how far the base leader moved, and which citations stayed.

    `holds` is top-1 equality with the base leader — a moved leader is the finding, not an error.
    """
    top = result["candidates"][0]["id"] if result["candidates"] else None
    scores = {c["id"]: c["score"] for c in result["candidates"]}
    base_ids = [c["record_id"] for c in base["citations"]]
    ids = [c["record_id"] for c in result["citations"]]
    shared = len(set(base_ids) & set(ids))
    leader_id = leader["id"] if leader else None
    return {
        "id": name,
        "top1": top,
        "leader_score": None if leader_id not in scores else round(scores[leader_id], 6),
        "delta": None if leader_id not in scores or leader is None else round(scores[leader_id] - leader["score"], 6),
        "verdict": result["verdict"]["root_cause"],
        "citations": len(ids),
        "citation_overlap": None if not base_ids else round(shared / len(base_ids), 3),
        "holds": bool(top and leader_id and top == leader_id),
    }


def _labelled(name: str, run: Callable[[], dict[str, Any]], *, announce: bool) -> dict[str, Any]:
    """One stability run with its name attached: in a progress line, and in any failure.

    A cache miss on a variant is the normal partial-recording case, and the cache hash alone
    names nothing — so the variant id travels with the error, not only with the success.
    """
    if announce:
        print(f"stability: {name} ...", file=sys.stderr, flush=True)
    try:
        return run()
    except (RunError, JevError, VerificationError) as e:
        raise type(e)(f"stability: {name} failed: {e}") from e


def stability(
    name_or_path: str | Path | Scenario,
    *,
    options: Mapping[str, Any] | None = None,
    offline: bool = False,
    events_path: str | Path | None = None,
    cache_dir: str | Path = DEFAULT_CACHE_DIR,
    root: Path = Path("."),
    seed: int = DEFAULT_SEED,
    jev_transport: Callable | None = None,
    llm_transport: Callable | None = None,
    events: Sequence[Event] | None = None,
    redact: bool = False,
    print_payload: bool = False,
) -> dict[str, Any]:
    """The normal result plus a `stability` block: `holds` of `of` variants kept the leader.

    Every variant is a real pipeline run, cached like any other, so `--offline` replays a
    recorded stability set and fails loudly on a variant that was never recorded.
    `redact` and `print_payload` apply to the base and every variant: a privacy flag that
    only covered one of five runs would be worse than no flag (#62).
    """
    scenario = name_or_path if isinstance(name_or_path, Scenario) else load(name_or_path, root)
    base_options = dict(options or {})
    if events is None:
        events = load_events(scenario, root=root, events_path=events_path, offline=offline)
    run = dict(
        options=base_options,
        offline=offline,
        cache_dir=cache_dir,
        root=root,
        seed=seed,
        jev_transport=jev_transport,
        llm_transport=llm_transport,
        redact=redact,
        print_payload=print_payload,
    )
    # Live runs cost model calls and tens of seconds per variant, so they announce themselves;
    # an offline replay is fast and its clean stderr is itself a signal.
    announce = not offline
    base = _labelled("base", lambda: run_scenario(scenario, events=events, **run), announce=announce)
    window = prepare_events(scenario, events, noise=bool(base_options.get("noise", True)), seed=seed)
    leader = base["candidates"][0] if base["candidates"] else None

    rows: list[dict[str, Any]] = []
    for name in PERTURBATIONS:
        variant, extra, skipped = _variant(name, window, seed)
        if variant is None:
            rows.append({"id": name, "skipped": skipped})
            continue
        result = _labelled(
            name,
            lambda: run_scenario(scenario, events=variant, noise_applied=True, **run, **extra),
            announce=announce,
        )
        rows.append(_row(name, base, result, leader))

    ran = [row for row in rows if "skipped" not in row]
    base["stability"] = {
        "holds": sum(1 for row in ran if row["holds"]),
        "of": len(ran),
        "broken": [row["id"] for row in ran if not row["holds"]],
        "variants": rows,
    }
    return base
