"""Evaluation: the four scored metrics over pipeline result files.

    python -m order.evaluate [results_dir]

Reads result JSONs in the ``ui/adapters/contract.js`` shape (default:
``ui/fixtures``, a single result file also works) and prints, per window and
in aggregate:

  top-1 / top-3 hit rate        the hidden cause ranked first / within the first three
  distractor-below-truth rate   every distractor-role candidate ranked below the truth
  obvious-hypothesis rejection  the pipeline's final answer is not the obvious cause
  citation validity             citations whose record_id resolves in the window's events
  runtime                       mean ``meta.runtime_ms`` across windows

Deterministic by construction: files are read in sorted order, ranking ties
break by candidate id, and no randomness enters the score, so two runs print
identical numbers.

The hidden cause of a window is resolved with this precedence:
  1. a candidate marked ``role: "true"`` (what real pipeline output should carry);
  2. a candidate whose ``cause`` equals the true candidate's description in
     ``scenarios/<id>.json``;
  3. the bundled mock fixtures carry neither, so the hidden cause is declared
     per fixture in ``TRUTH_BY_SCENARIO``.

Today's fixtures are mocks: their probabilities differ from the real runs
quoted in docs/devpost.md. Once #21 serves real output and #31 regenerates the
fixtures, the per-window ``truth p`` column reproduces that table
(0.96 / 0.81 / 0.95) with no change here.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from math import isfinite, log
from pathlib import Path

from .rank import LAMBDA_RARITY, MU_GENERICNESS, P_FLOOR, REFUTE_PENALTY
from .scenario import load as load_scenario

DEFAULT_RESULTS_DIR = Path("ui/fixtures")
SCENARIOS_DIR = Path("scenarios")

TRUTH_BY_SCENARIO = {
    "tuesday-ssh-patator": "c1",
    "wednesday-slowloris": "c1",
    "checkout-cache": "c1",
}

_scenario_truths: dict[str, str] | None = None


def _load_scenario_truths() -> dict[str, str]:
    """Scenario id -> true candidate description, cached; unreadable files are skipped."""
    global _scenario_truths
    if _scenario_truths is None:
        truths: dict[str, str] = {}
        if SCENARIOS_DIR.is_dir():
            for path in sorted(SCENARIOS_DIR.glob("*.json")):
                try:
                    scenario = load_scenario(path)
                except Exception:
                    continue
                truths[scenario.id] = scenario.true_candidate.description
        _scenario_truths = truths
    return _scenario_truths


def resolve_truth(result: dict) -> tuple[str | None, str]:
    """Hidden-cause candidate id, plus the source that decided it."""
    scenario_id = str((result.get("scenario") or {}).get("id") or "")
    candidates = result.get("candidates") or []
    for candidate in candidates:
        if isinstance(candidate, dict) and candidate.get("role") == "true":
            return str(candidate.get("id")), "role: true"
    truth_description = _load_scenario_truths().get(scenario_id)
    if truth_description is not None:
        for candidate in candidates:
            if isinstance(candidate, dict) and str(candidate.get("cause")) == truth_description:
                return str(candidate.get("id")), "scenario cause text"
    if scenario_id in TRUTH_BY_SCENARIO:
        return TRUTH_BY_SCENARIO[scenario_id], "fixture map"
    return None, "no ground truth found"


def candidate_score(candidate: dict, weights: dict) -> float:
    """Score of one candidate as rendered.

    Uses a precomputed numeric ``score`` when the result carries one, otherwise
    rebuilds the rank.py formula from the reported components.
    """
    score = candidate.get("score")
    if isinstance(score, (int, float)) and not isinstance(score, bool) and isfinite(score):
        return float(score)
    p = max(float(candidate.get("p_jev") or 0.0), P_FLOOR)
    lam = float(weights.get("lambda", LAMBDA_RARITY))
    mu = float(weights.get("mu", MU_GENERICNESS))
    refuted = 1.0 if candidate.get("refuted") else 0.0
    return (
        log(p)
        + lam * float(candidate.get("rarity") or 0.0)
        - mu * float(candidate.get("genericness") or 0.0)
        - REFUTE_PENALTY * refuted
    )


def rank_candidates(result: dict) -> list[tuple[str, dict, float]]:
    """(id, candidate, score) best first; ties break by id for determinism."""
    weights = result.get("weights") or {}
    ranked = [
        (str(candidate.get("id")), candidate, candidate_score(candidate, weights))
        for candidate in (result.get("candidates") or [])
        if isinstance(candidate, dict)
    ]
    return sorted(ranked, key=lambda item: (-item[2], item[0]))


@dataclass(frozen=True)
class WindowResult:
    name: str
    top1: bool | None = None
    top3: bool | None = None
    distractor_below: bool | None = None
    obvious_rejected: bool | None = None
    citations_valid: int = 0
    citations_total: int = 0
    runtime_ms: float | None = None
    truth_p: float | None = None
    notes: tuple[str, ...] = ()


def evaluate_result(result: dict, name: str = "<unnamed>") -> WindowResult:
    """Score one result object. ``None`` marks a metric that does not apply."""
    notes: list[str] = []
    candidates = [c for c in (result.get("candidates") or []) if isinstance(c, dict)]
    ranked = rank_candidates(result)
    truth_id, truth_source = resolve_truth(result)

    top1 = top3 = distractor_below = None
    truth_p = None
    if truth_id is None:
        notes.append(f"truth: {truth_source}")
    else:
        positions = {cid: i for i, (cid, _, _) in enumerate(ranked)}
        truth_pos = positions.get(truth_id)
        if truth_pos is None:
            notes.append(f"truth candidate {truth_id!r} not among candidates")
        else:
            top1 = truth_pos == 0
            top3 = truth_pos < 3
            truth_p = next(
                (float(c.get("p_jev") or 0.0) for cid, c, _ in ranked if cid == truth_id),
                None,
            )
            distractor_positions = [
                positions[str(c.get("id"))]
                for c in candidates
                if c.get("role") == "distractor" and str(c.get("id")) in positions
            ]
            if distractor_positions:
                distractor_below = all(pos > truth_pos for pos in distractor_positions)
            else:
                notes.append("no distractor-role candidate")

    obvious = result.get("obvious")
    obvious_rejected = None
    if isinstance(obvious, dict) and obvious.get("cause"):
        final_answer = str(
            (result.get("verdict") or {}).get("root_cause")
            or (ranked[0][1].get("cause") if ranked else "")
        )
        obvious_rejected = final_answer != str(obvious.get("cause"))
    elif obvious:
        notes.append("obvious block without a cause")

    citations = (result.get("verdict") or {}).get("citations") or result.get("citations") or []
    events = result.get("events") or {}
    citations_valid = sum(
        1 for c in citations if isinstance(c, dict) and c.get("record_id") in events
    )
    citations_total = len(citations)
    if citations_total == 0:
        notes.append("no citations")

    runtime = (result.get("meta") or {}).get("runtime_ms")
    runtime_ms = float(runtime) if isinstance(runtime, (int, float)) and not isinstance(runtime, bool) else None

    return WindowResult(
        name=name,
        top1=top1,
        top3=top3,
        distractor_below=distractor_below,
        obvious_rejected=obvious_rejected,
        citations_valid=citations_valid,
        citations_total=citations_total,
        runtime_ms=runtime_ms,
        truth_p=truth_p,
        notes=tuple(notes),
    )


@dataclass(frozen=True)
class Aggregate:
    windows: int
    top1_hits: int
    top1_total: int
    top3_hits: int
    top3_total: int
    distractor_hits: int
    distractor_total: int
    obvious_rejections: int
    obvious_total: int
    citations_valid: int
    citations_total: int
    runtime_ms: float | None


def aggregate(windows: list[WindowResult]) -> Aggregate:
    """Per-window checks -> hit/total pairs; `None` means not measurable and leaves the denominator."""
    def tally(attr: str) -> tuple[int, int]:
        """Count `True` results and non-`None` results (the denominator) for one check."""
        values = [getattr(w, attr) for w in windows]
        return sum(1 for v in values if v is True), sum(1 for v in values if v is not None)

    top1_hits, top1_total = tally("top1")
    top3_hits, top3_total = tally("top3")
    distractor_hits, distractor_total = tally("distractor_below")
    obvious_rejections, obvious_total = tally("obvious_rejected")
    runtimes = [w.runtime_ms for w in windows if w.runtime_ms is not None]
    return Aggregate(
        windows=len(windows),
        top1_hits=top1_hits,
        top1_total=top1_total,
        top3_hits=top3_hits,
        top3_total=top3_total,
        distractor_hits=distractor_hits,
        distractor_total=distractor_total,
        obvious_rejections=obvious_rejections,
        obvious_total=obvious_total,
        citations_valid=sum(w.citations_valid for w in windows),
        citations_total=sum(w.citations_total for w in windows),
        runtime_ms=sum(runtimes) / len(runtimes) if runtimes else None,
    )


def shape_errors(result: dict) -> list[str]:
    """The same boundary checks as ui/adapters/contract.js, for reporting."""
    errors: list[str] = []
    scenario = result.get("scenario")
    if not isinstance(scenario, dict):
        errors.append("scenario must be an object")
    else:
        if not isinstance(scenario.get("id"), str):
            errors.append("scenario.id must be a string")
        window = scenario.get("window") or {}
        if not (isinstance(window, dict) and window.get("start") and window.get("end")):
            errors.append("scenario.window.start/end are required")
    candidates = result.get("candidates")
    if not isinstance(candidates, list):
        errors.append("candidates must be an array")
    else:
        if not all(
            isinstance(c, dict)
            and isinstance(c.get("p_jev"), (int, float))
            and not isinstance(c.get("p_jev"), bool)
            and isfinite(c["p_jev"])
            for c in candidates
        ):
            errors.append("every candidate needs a numeric p_jev")
        if not all(
            isinstance(c, dict)
            and isinstance(c.get("score"), (int, float))
            and not isinstance(c.get("score"), bool)
            and isfinite(c["score"])
            for c in candidates
        ):
            errors.append("candidates[].score missing (computed from components here)")
    verdict = result.get("verdict")
    if not isinstance(verdict, dict):
        errors.append("verdict must be an object")
    else:
        if not isinstance(verdict.get("root_cause"), str):
            errors.append("verdict.root_cause must be a string")
    citations = verdict.get("citations") if isinstance(verdict, dict) else None
    if citations is None:
        citations = result.get("citations")
    if not isinstance(citations, list):
        errors.append("citations must be an array")
    else:
        for i, citation in enumerate(citations):
            if not isinstance(citation, dict) or not citation.get("record_id"):
                errors.append(f"citations[{i}]: missing record_id")
            elif not citation.get("claim"):
                errors.append(f"citations[{i}]: missing claim")
    if not isinstance(result.get("events"), dict):
        errors.append("events must be a record_id keyed object")
    if not isinstance(result.get("window"), list):
        errors.append("window must be an array of events")
    return errors


def _fmt_rate(hits: int, total: int) -> str:
    """`hits/total = rate`, or `n/a` when the check never ran."""
    if total == 0:
        return "n/a"
    return f"{hits}/{total} = {hits / total:.2f}"


def _fmt_yn(value: bool | None) -> str:
    """yes / NO / n/a for a tri-state check; the capital NO makes a miss visible in a table."""
    if value is None:
        return "n/a"
    return "yes" if value else "NO"


def print_report(windows: list[WindowResult], agg: Aggregate, source: str) -> None:
    """The human table plus aggregate: this text is what the demo and docs quote."""
    print(f"results: {agg.windows} window(s) from {source}")
    print()
    print(f"{'window':<26} {'top-1':<7} {'top-3':<7} {'distr':<7} {'obvious':<9} {'cit':<7} {'truth p':<8} runtime")
    for w in windows:
        truth_p = f"{w.truth_p:.2f}" if w.truth_p is not None else "n/a"
        runtime = f"{w.runtime_ms:.0f} ms" if w.runtime_ms is not None else "n/a"
        citations = f"{w.citations_valid}/{w.citations_total}" if w.citations_total else "n/a"
        print(
            f"{w.name:<26.26} {_fmt_yn(w.top1):<7} {_fmt_yn(w.top3):<7} "
            f"{_fmt_yn(w.distractor_below):<7} {_fmt_yn(w.obvious_rejected):<9} "
            f"{citations:<7} {truth_p:<8} {runtime}"
        )
        for note in w.notes:
            print(f"{'':<26} note: {note}")
    print()
    print(f"aggregate over {agg.windows} window(s):")
    print(f"  top-1 hit rate                {_fmt_rate(agg.top1_hits, agg.top1_total)}")
    print(f"  top-3 hit rate                {_fmt_rate(agg.top3_hits, agg.top3_total)}")
    print(f"  distractor-below-truth rate   {_fmt_rate(agg.distractor_hits, agg.distractor_total)}")
    print(f"  obvious-hypothesis rejection  {_fmt_rate(agg.obvious_rejections, agg.obvious_total)}")
    print(f"  citation validity             {_fmt_rate(agg.citations_valid, agg.citations_total)}")
    if agg.runtime_ms is None:
        print("  runtime (mean)                n/a")
    else:
        print(f"  runtime (mean)                {agg.runtime_ms:.0f} ms")


def main(argv: list[str]) -> int:
    """CLI entry: one result file or a directory of them -> report; non-zero if the path is missing."""
    path = Path(argv[1]) if len(argv) > 1 else DEFAULT_RESULTS_DIR
    if path.is_file():
        files = [path]
    elif path.is_dir():
        files = sorted(path.glob("*.json"))
    else:
        print(f"results path not found: {path}")
        return 1

    results: list[tuple[str, dict]] = []
    for file_path in files:
        try:
            data = json.loads(file_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            print(f"skipped {file_path.name}: {e}")
            continue
        if not isinstance(data, dict) or not isinstance(data.get("scenario"), dict):
            print(f"skipped {file_path.name}: not a result file")
            continue
        errors = shape_errors(data)
        if errors:
            print(f"shape: {file_path.name}: " + "; ".join(errors))
        name = str((data.get("scenario") or {}).get("id") or file_path.stem)
        results.append((name, data))

    if not results:
        print(f"no result files in {path}")
        return 1

    windows = [evaluate_result(data, name=name) for name, data in results]
    print_report(windows, aggregate(windows), str(path))

    engines = {str((data.get("meta") or {}).get("engine") or "") for _, data in results}
    if engines and engines <= {"mock-fixture"}:
        print()
        print("(mock fixtures - per-window probabilities differ from the real runs")
        print(" quoted in docs/devpost.md until fixtures are regenerated from real")
        print(" pipeline output)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
