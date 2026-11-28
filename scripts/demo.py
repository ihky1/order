"""Demo driver: obvious-only vs the full pipeline, captured as order.evaluate-ready artifacts.

    py scripts/demo.py                          # all scenarios, both modes, then score both sets
    py scripts/demo.py --scenario tuesday-ssh   # one scenario
    py scripts/demo.py --offline                # replay both model layers from the committed caches

One producer per story (#37): the `full` mode IS `order.runner.run_scenario` --
the same scenario load, the same event adapters, the same candidate pool
(authored + generated bursts), the same Jev/System 2 caches as `python -m order
run` and the UI fixtures. Candidate sets and cache keys cannot diverge because
there is nothing left to diverge.

Modes
  obvious-only  accept the obvious explanation - the story a human stops at.
                No model calls. In every shipped scenario that story is the
                distractor, so the baseline believes it (p=1.0) and the truth
                gets nothing. This encodes blind acceptance, not a measurement.
  full          the runner lane: System 1 (Jev, cached) -> anti-bias rank with
                the too-easy rule -> System 2 verdict with guard-validated
                overrides and validated citations. On a total System 2 outage
                the run keeps a mechanical artifact that cites nothing: the
                scenario's evidence belongs to the true cause, not to whatever
                leads the ranking, so decorating the verdict with it would be
                the exact mis-citation #37 removed.
  jev-only      raw System 1 (#43): the argmax of best_explanation.probabilities,
                score = log p, no anti-bias ranking, no too-easy promotion, no
                verification, citations []. Ships Jev's raw window-level
                answers too (`noul`, #44) - the doubt signals the lane exists
                to expose. The middle column that makes the pipeline's own
                contribution measurable: if raw Jev already picks the truth,
                the honest story is confidence + audit, not accuracy. It
                replays the full lane's cache entry -- the questions payload
                is byte-identical, so no model calls, no new cache files.

Artifacts land in docs/demo/artifacts/<mode>/<scenario>.json (the
ui/adapters/contract.js shape) and are scored with
    python -m order.evaluate docs/demo/artifacts/<mode>
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from math import log
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from order import candidates, jev, rank, runner, scenario  # noqa: E402
from order.events import by_record  # noqa: E402
from order.state import render as state_render  # noqa: E402
from order.verify import VerificationError  # noqa: E402

ARTIFACTS = ROOT / "docs" / "demo" / "artifacts"
CACHE_DIR = ROOT / "data" / "cache"


def load_dotenv() -> None:
    """Fill os.environ from `.env`; a value already in the process always wins (setdefault)."""
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip())


def event_payload(events: list, keep_ids) -> tuple[dict, list]:
    """Contract-shaped events map plus a time-ordered list for the kept ids; unknown ids drop, duplicates keep the first."""
    index = by_record(events)
    chosen = []
    seen: set[str] = set()
    for record_id in keep_ids:
        event = index.get(record_id)
        if event is not None and record_id not in seen:
            seen.add(record_id)
            chosen.append(event)
    chosen.sort(key=lambda e: e.timestamp)
    entries = [
        {
            "record_id": e.record_id,
            "timestamp": e.timestamp.isoformat(),
            "source": e.source,
            "entity": e.entity,
            "kind": e.kind,
            "message": e.message,
        }
        for e in chosen
    ]
    return {e["record_id"]: e for e in entries}, entries


def obvious_only_result(scn: scenario.Scenario, events: list) -> dict:
    """Blind acceptance, no model calls: the distractor story wins at p=1.0, everyone else gets 0.0 with score = log(P_FLOOR) so order.evaluate can rank without shape warnings -- the baseline's belief, not a measurement."""
    started = time.perf_counter()
    distractors = [c for c in scn.candidates if c.role == scenario.DISTRACTOR]
    rest = [c for c in scn.candidates if c.role != scenario.DISTRACTOR]
    ordered = distractors + rest
    candidates_out = []
    for i, c in enumerate(ordered):
        p = 1.0 if i == 0 else 0.0
        candidates_out.append(
            {
                "id": c.id,
                "cause": c.description,
                "role": c.role,
                "p_jev": p,
                "score": round(log(max(p, rank.P_FLOOR)), 4),
            }
        )
    events_map, window_list = event_payload(events, list(scn.evidence))
    return {
        "schema_version": 1,
        "scenario": {"id": scn.id, "window": {"start": scn.start.isoformat(), "end": scn.end.isoformat()}},
        "weights": {"lambda": rank.LAMBDA_RARITY, "mu": rank.MU_GENERICNESS},
        "obvious": {"cause": scn.obvious_explanation, "verdict": "accepted"},
        "candidates": candidates_out,
        "verdict": {
            "root_cause": scn.obvious_explanation,
            "confidence": 1.0,
            "citations": [],
        },
        "citations": [],
        "events": events_map,
        "window": window_list,
        "meta": {
            "engine": "demo-driver",
            "mode": "obvious-only",
            "offline": True,
            "runtime_ms": round((time.perf_counter() - started) * 1000, 1),
            "note": "blind acceptance of the obvious explanation; no model calls",
        },
    }


def full_result(scn: scenario.Scenario, events: list, offline: bool) -> tuple[dict, list[str]]:
    """The runner lane verbatim; returns (artifact, warnings). A total System 2 outage degrades to mechanical_result -- Jev errors and data errors stay loud."""
    try:
        result = runner.run_scenario(
            scn.id,
            root=ROOT,
            events=events,
            offline=offline,
            cache_dir=CACHE_DIR,
            options={"noise": True, "distractor": True},
        )
        return result, []
    except verify.VerificationError as e:
        warning = f"System 2 unavailable, mechanical verdict kept: {type(e).__name__}: {e}"
        return mechanical_result(scn, events, offline), [warning]


def pipeline_answers(scn: scenario.Scenario, events: list, offline: bool) -> tuple[list, list, dict]:
    """The runner's exact prelude - prepare -> pool -> render -> questions -> cached System 1 - shared by every degraded lane, so their questions payload is byte-identical to the full lane's and hits the same cache entry (#37, #43)."""
    window = runner.prepare_events(scn, events, noise=True)
    hypotheses = candidates.pool(scn, window, candidates.generate(window))
    rendered = state_render(scn, window, scn.evidence)
    questions = jev.build_questions(hypotheses, scn.obvious_explanation)
    body = jev.JevClient(cache_dir=CACHE_DIR / "jev", offline=offline).system_one(
        rendered["state"], questions
    )
    answers = body.get("answers", body)
    return window, hypotheses, answers


def mechanical_result(scn: scenario.Scenario, events: list, offline: bool) -> dict:
    """The runner's exact steps minus System 2, so candidate sets and cache keys still cannot diverge (#37)."""
    started = time.perf_counter()
    window, hypotheses, answers = pipeline_answers(scn, events, offline)
    probabilities = rank.probabilities_from_choice(answers["best_explanation"])
    explains_all = float(answers["explains_all"]["noul"])
    ranked = rank.rank(hypotheses, probabilities, window, explains_all=explains_all)

    roles = {c.id: c.role for c in scn.candidates}
    descriptions = {h.id: h.description for h in hypotheses}
    leader = ranked[0]
    return {
        "schema_version": 1,
        "scenario": {"id": scn.id, "window": {"start": scn.start.isoformat(), "end": scn.end.isoformat()}},
        "weights": {"lambda": rank.LAMBDA_RARITY, "mu": rank.MU_GENERICNESS},
        "obvious": {"cause": scn.obvious_explanation},
        "candidates": [
            {
                "id": r.id,
                "cause": descriptions[r.id],
                "role": roles.get(r.id, "candidate"),
                "p_jev": round(r.p, 6),
                "score": round(r.score, 6),
            }
            for r in ranked
        ],
        # No citations on purpose: the scenario's evidence supports the true cause,
        # not whatever leads mechanically - the old fallback mis-cited exactly that (#37).
        "verdict": {"root_cause": descriptions[leader.id], "confidence": round(leader.p, 6), "citations": []},
        "citations": [],
        "events": {},
        "window": [],
        "meta": {
            "engine": "demo-driver (mechanical fallback)",
            "mode": "full",
            "offline": offline,
            "runtime_ms": round((time.perf_counter() - started) * 1000, 1),
            "system2": "fallback",
        },
    }


def jev_only_result(scn: scenario.Scenario, events: list, offline: bool) -> dict:
    """Raw System 1 (#43): the argmax of best_explanation.probabilities; score = log p with no lambda/mu, no too-easy promotion, no verification. Replays the full lane's cache entry, so it costs no model calls."""
    started = time.perf_counter()
    _, hypotheses, answers = pipeline_answers(scn, events, offline)
    probabilities = rank.probabilities_from_choice(answers["best_explanation"])
    missing = [h.id for h in hypotheses if h.id not in probabilities]
    if missing:
        raise ValueError(f"Jev did not score candidate(s): {', '.join(missing)}")
    roles = {c.id: c.role for c in scn.candidates}
    descriptions = {h.id: h.description for h in hypotheses}
    rows = sorted(((h.id, float(probabilities[h.id])) for h in hypotheses), key=lambda item: (-item[1], item[0]))
    leader_id, leader_p = rows[0]
    return {
        "schema_version": 1,
        "scenario": {"id": scn.id, "window": {"start": scn.start.isoformat(), "end": scn.end.isoformat()}},
        "weights": {"lambda": 0.0, "mu": 0.0},
        "obvious": {"cause": scn.obvious_explanation},
        # Jev's own window-level answers, read exactly like the runner's `_noul`
        # (#44): the raw doubt signals the lane exists to expose.
        "noul": {
            "fits_anything": round(runner._noul(answers, "fits_anything"), 6),
            "explains_all": round(runner._noul(answers, "explains_all"), 6),
        },
        "candidates": [
            {
                "id": h_id,
                "cause": descriptions[h_id],
                "role": roles.get(h_id, "candidate"),
                "p_jev": round(p, 6),
                "score": round(log(max(p, rank.P_FLOOR)), 4),
            }
            for h_id, p in rows
        ],
        "verdict": {"root_cause": descriptions[leader_id], "confidence": round(leader_p, 6), "citations": []},
        "citations": [],
        "events": {},
        "window": [],
        "meta": {
            "engine": "demo-driver (jev-only)",
            "mode": "jev-only",
            "offline": offline,
            "runtime_ms": round((time.perf_counter() - started) * 1000, 1),
            "note": "raw System 1: argmax of best_explanation.probabilities; no ranking, no System 2",
        },
    }


def score(mode_dir: Path) -> str:
    """Re-score a captured dir with order.evaluate via subprocess (PYTHONPATH=src); stdout+stderr verbatim."""
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    proc = subprocess.run(
        [sys.executable, "-m", "order.evaluate", str(mode_dir)],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(ROOT),
        timeout=120,
    )
    return proc.stdout + proc.stderr


def main(argv: list[str] | None = None) -> int:
    """Run scenarios x modes, write artifacts, print the evaluate tables; returns 0 even when System 2 fell back -- failures travel as WARNING lines, the artifact is the deliverable."""
    parser = argparse.ArgumentParser(description="Demo driver: obvious-only vs jev-only vs the full pipeline")
    parser.add_argument("--scenario", action="append", help="scenario id (repeatable); default: all four")
    parser.add_argument(
        "--mode",
        choices=["obvious-only", "jev-only", "full", "all"],
        default="all",
        help="one lane or all three (default)",
    )
    parser.add_argument("--out", type=Path, default=ARTIFACTS)
    parser.add_argument("--offline", action="store_true", help="fail instead of calling the API on a cache miss")
    args = parser.parse_args(argv)

    load_dotenv()
    ids = args.scenario or ["tuesday-ssh", "wednesday-slowloris", "thursday-web", "checkout-cache"]
    modes = ["obvious-only", "jev-only", "full"] if args.mode == "all" else [args.mode]

    for scenario_id in ids:
        scn = runner.load(scenario_id, root=ROOT)
        events = runner.load_events(scn, root=ROOT, offline=args.offline)
        print(f"[{scenario_id}] {len(events)} events loaded")
        for mode in modes:
            out_dir = args.out / mode
            out_dir.mkdir(parents=True, exist_ok=True)
            if mode == "obvious-only":
                result = obvious_only_result(scn, events)
                warnings: list[str] = []
            elif mode == "jev-only":
                result = jev_only_result(scn, events, offline=args.offline)
                warnings: list[str] = []
            else:
                result, warnings = full_result(scn, events, offline=args.offline)
            out_path = out_dir / f"{scenario_id}.json"
            out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            verdict = result["verdict"]
            try:
                shown = out_path.relative_to(ROOT)
            except ValueError:  # --out outside the repo: show the absolute path
                shown = out_path
            print(f"  {mode:<13} -> {shown}")
            print(
                f"                verdict: {verdict['root_cause'][:80]}"
                + (f" (confidence {verdict['confidence']:.2f})" if isinstance(verdict["confidence"], float) else "")
            )
            for warning in warnings:
                print(f"                WARNING: {warning}")

    print()
    for mode in modes:
        print(f"=== order.evaluate on {args.out / mode} ===")
        print(score(args.out / mode))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
