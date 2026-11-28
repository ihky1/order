"""Demo driver: obvious-only vs full pipeline, captured as order.evaluate-ready artifacts.

    py scripts/demo.py                          # all scenarios, both modes, then score both sets
    py scripts/demo.py --scenario tuesday-ssh   # one scenario
    py scripts/demo.py --offline                # cached Jev answers only, no network

Assembles the existing core pieces exactly as the pipeline defines them:
state.render -> jev.build_questions -> JevClient.system_one (cached) ->
rank.rank (anti-bias, temporal refutation) -> verify.verify (System 2,
validated citations). The one-command runner (#21) will supersede the run
part; until then this driver is the demo harness.

Modes
  obvious-only  accept the obvious explanation - the story a human stops at.
                No Jev, no ranking. In every shipped scenario that story is
                the distractor, so the baseline believes it (p=1.0) and the
                truth gets nothing. This encodes blind acceptance, not a
                measurement.
  full          System 1 (Jev choice, cached) + anti-bias ranking + mechanical
                temporal refutation + System 2 verdict whose citation chain is
                validated against the events by verify.py itself.

Artifacts land in docs/demo/artifacts/<mode>/<scenario>.json (the
ui/adapters/contract.js shape) and are scored with
    python -m order.evaluate docs/demo/artifacts/<mode>
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from math import log
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from order import candidates, jev, rank, scenario, verify  # noqa: E402
from order.adapters import cicids, logfile  # noqa: E402
from order.citations import Claim, validate_chain  # noqa: E402
from order.events import by_record  # noqa: E402
from order.state import render as state_render  # noqa: E402

ARTIFACTS = ROOT / "docs" / "demo" / "artifacts"

DAY_FILES = {
    "tuesday-ssh": "Tuesday-WorkingHours.pcap_ISCX.csv",
    "wednesday-slowloris": "Wednesday-workingHours.pcap_ISCX.csv",
    "thursday-web": "Thursday-WorkingHours-Morning-WebAttacks.pcap_ISCX.csv",
}
LINE_NUMBER = re.compile(r"^\[(\d+)\]")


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


def load_events(scenario: scenario.Scenario) -> list:
    """The whole source file, not just the scenario window: window filtering happens later, in state.render."""
    if scenario.id in DAY_FILES:
        path = ROOT / "data" / "raw" / DAY_FILES[scenario.id]
        if not path.exists():
            raise SystemExit(f"{scenario.id}: raw day file missing, run: python -m order fetch first ({path})")
        return list(cicids.load(path))
    if scenario.id == "checkout-cache":
        return list(logfile.load(ROOT / "scenarios" / "checkout-cache" / "events.jsonl"))
    raise SystemExit(f"no adapter mapping for scenario {scenario.id!r}")


def seed_hypotheses(scn: scenario.Scenario):
    """The scenario's own candidates as hypotheses (no generated bursts: the
    captured runs quote the same three-cause methodology as docs/devpost.md)."""
    return candidates.pool(scn, (), ())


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


def rendered_record_ids(rendered: dict) -> list[str]:
    """Record ids actually shown in the rendered state, parsed back from the numbered lines via id_map."""
    ids = []
    for line in rendered["state"]["events"]:
        match = LINE_NUMBER.match(line)
        if match:
            ids.append(rendered["id_map"][match.group(1)])
    return ids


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
    keep = list(scn.evidence)
    events_map, window_list = event_payload(events, keep)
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
    """Cached Jev -> anti-bias rank -> System 2 with guard-validated overrides; returns (artifact, warnings). A VerificationError never kills the run: the mechanical leader stands with scenario-evidence citations."""
    warnings: list[str] = []
    started = time.perf_counter()

    seeds = seed_hypotheses(scn)
    rendered = state_render(scn, events, scn.evidence)
    questions = jev.build_questions(seeds, scn.obvious_explanation)
    client = jev.JevClient(offline=offline)
    answer = client.system_one(rendered["state"], questions)
    answers = answer.get("answers", answer)

    probabilities = rank.probabilities_from_choice(answers["best_explanation"])
    ranked = rank.rank(seeds, probabilities, events)
    fits_anything = float(answers["fits_anything"]["noul"])
    explains_all = float(answers["explains_all"]["noul"])

    verdict_id = ranked[0].id
    confidence = ranked[0].p
    claims: tuple[Claim, ...] = ()
    try:
        # Jev replays from the shared cache (offline); System 2 is cache-first
        # and goes live on a miss, recording its answers so later runs replay.
        llm = verify.LLMClient(cache_dir=ROOT / "data" / "cache" / "verify")
        verification = verify.verify(scn, ranked, events, llm)
        verdict_id = verification.hypothesis_id
        confidence = verification.confidence
        claims = verification.claims
        if verification.hypothesis_id != ranked[0].id:
            ranked = rank.promote(ranked, verification.hypothesis_id)
    except Exception as e:  # noqa: BLE001 - the demo must produce an artifact regardless
        warnings.append(f"System 2 unavailable, mechanical verdict kept: {type(e).__name__}: {e}")
        claims = tuple(
            Claim(f"Scenario evidence supporting {verdict_id}", record_id, None)
            for record_id in scn.evidence
        )
        errors = validate_chain(claims, events)
        if errors:
            warnings.append(f"fallback citations invalid: {errors}")

    confirmed = next(c for c in scn.candidates if c.id == verdict_id)
    if claims:
        cited_ids = [c.record_id for c in claims]
    else:
        cited_ids = []
    keep = list(dict.fromkeys(list(scn.evidence) + cited_ids + rendered_record_ids(rendered)))
    events_map, window_list = event_payload(events, keep)

    candidates_out = []
    for c, r in zip(scn.candidates, [next(x for x in ranked if x.id == c.id) for c in scn.candidates]):
        candidates_out.append(
            {
                "id": c.id,
                "cause": c.description,
                "role": c.role,
                "p_jev": r.p,
                "rarity": round(r.rarity, 4),
                "genericness": round(r.genericness, 4),
                "score": round(r.score, 4),
                "refuted": r.refuted,
            }
        )

    result = {
        "schema_version": 1,
        "scenario": {"id": scn.id, "window": {"start": scn.start.isoformat(), "end": scn.end.isoformat()}},
        "weights": {"lambda": rank.LAMBDA_RARITY, "mu": rank.MU_GENERICNESS},
        "obvious": {"cause": scn.obvious_explanation},
        "candidates": candidates_out,
        "verdict": {
            "root_cause": confirmed.description,
            "confidence": confidence,
            "citations": [
                {"claim": c.text, "record_id": c.record_id, "effect_at": c.effect_at.isoformat() if c.effect_at else None}
                for c in claims
            ],
        },
        "citations": [
            {"claim": c.text, "record_id": c.record_id, "effect_at": c.effect_at.isoformat() if c.effect_at else None}
            for c in claims
        ],
        "events": events_map,
        "window": window_list,
        "meta": {
            "engine": "demo-driver",
            "mode": "full",
            "offline": offline,
            "runtime_ms": round((time.perf_counter() - started) * 1000, 1),
            "jev": {
                "model": answer.get("model", ""),
                "fits_anything": fits_anything,
                "explains_all": explains_all,
                "shown_events": rendered["shown"],
                "total_events": rendered["total"],
                "estimated_tokens": rendered["estimated_tokens"],
            },
            "system2": "verified" if claims and not warnings else "fallback",
        },
    }
    return result, warnings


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
    parser = argparse.ArgumentParser(description="Demo driver: obvious-only vs full pipeline")
    parser.add_argument("--scenario", action="append", help="scenario id (repeatable); default: all four")
    parser.add_argument("--mode", choices=["obvious-only", "full", "both"], default="both")
    parser.add_argument("--out", type=Path, default=ARTIFACTS)
    parser.add_argument("--offline", action="store_true", help="fail instead of calling the API on a cache miss")
    args = parser.parse_args(argv)

    load_dotenv()
    ids = args.scenario or ["tuesday-ssh", "wednesday-slowloris", "thursday-web", "checkout-cache"]
    modes = ["obvious-only", "full"] if args.mode == "both" else [args.mode]

    for scenario_id in ids:
        scn = scenario.load(ROOT / "scenarios" / f"{scenario_id}.json")
        events = load_events(scn)
        print(f"[{scenario_id}] {len(events)} events loaded")
        for mode in modes:
            out_dir = args.out / mode
            out_dir.mkdir(parents=True, exist_ok=True)
            if mode == "obvious-only":
                result = obvious_only_result(scn, events)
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
