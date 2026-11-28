"""The quality scoreboard: one number line per labeled scenario, gated by hard floors (#55).

    python -m order scoreboard

Runs every scenario in ``scenarios/*.json`` through the recorded replay lane
(``run_scenario`` with ``offline=True`` - the same defaults as
``order run --scenario X --offline``), scores each result with the machinery
``order.evaluate`` already trusts, and writes ``docs/quality.json`` plus
``docs/quality.md``. The command exits non-zero when a floor fails:

  - a scenario whose ``role: true`` candidate loses top-1;
  - a citation whose ``record_id`` does not resolve in the result's events;
  - a citation that resolves a minute or more after its stated ``effect_at`` (only on windows
    where every claim states one - #74);
  - a scenario marked ``honest_no_cause`` whose verdict is not ``rejected``.

A scenario that cannot replay offline (missing raw events or cache entries) is
itself a floor failure: a labeled window that only works live is a regression.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from .evaluate import evaluate_result, rank_candidates, resolve_truth
from .jev import JevError
from .runner import RunError, SCENARIOS_DIR, load as load_scenario, run_scenario
from .scenario import Scenario, ScenarioError
from .verify import VerificationError

DEFAULT_QUALITY_JSON = Path("docs/quality.json")
DEFAULT_QUALITY_MD = Path("docs/quality.md")
NO_CAUSE_PREFIX = "No confirmed cause"

# Exactly the option dict `order run --scenario X --offline` builds, so every row is
# comparable with that command by construction (issue #55, check-by-hand item 1).
_RUN_OPTIONS = {"source": "all", "noise": True, "distractor": True}


@dataclass(frozen=True)
class Row:
    """One scenario's scoreboard line; `floors` carries every broken gate with its evidence."""

    scenario_id: str
    verdict: str  # "confirmed" | "rejected" | "error"
    top1_id: str | None
    truth_id: str | None
    truth_p: float | None
    score_margin: float | None
    citations_valid: int
    citations_total: int
    tokens: int | None
    runtime_ms: float | None
    honest_no_cause: bool = False
    floors: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    # #74: the temporal half of explainability - resolving claims that precede their effect, and
    # resolving claims the model left without `effect_at` (unstated, never counted as a pass).
    citations_preceded: int = 0
    citations_unstated: int = 0
    # the rest of the judge table (plan.md section 4), floored and reported since #72
    top3: bool | None = None
    distractor_below: bool | None = None
    obvious_rejected: bool | None = None
    noul: tuple[float, float] | None = None  # (fits_anything, explains_all), the bias numbers
    # #73: would a stop-at-the-obvious pipeline have named the truth? Derived from the
    # scenario file alone (the obvious explanation vs the labeled truth) - no model call.
    obvious_top1: bool = False


def verdict_status(result: dict) -> str:
    """`confirmed`/`rejected` from the verdict block; results recorded before the `status`
    field shipped only carry the documented `No confirmed cause` root_cause prefix."""
    verdict = result.get("verdict") or {}
    status = verdict.get("status")
    if status in ("confirmed", "rejected"):
        return str(status)
    root_cause = str(verdict.get("root_cause") or "")
    return "rejected" if root_cause.startswith(NO_CAUSE_PREFIX) else "confirmed"


def _finite(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _floor_check(floors: list[str], value: bool | None, *, failed: str, unmeasurable: str) -> None:
    """Tri-state gate: True passes, False floors with `failed`, None floors as unmeasurable."""
    if value is True:
        return
    floors.append(failed if value is False else unmeasurable)


def score_result(result: dict, scenario: Scenario) -> Row:
    """One offline result -> one row; the floors are judged here so no caller can forget them.

    The judge-table floors (#72) are waived for `honest_no_cause` scenarios: with no confirmed
    cause, "truth on top", "distractor below" and "obvious rejected" lose their meaning - only
    the verdict is floored there. An honest window may also carry no truth candidate at all
    (#68), which lands here as `truth_id=None` and the same waiver.
    """
    window = evaluate_result(result, name=scenario.id)
    ranked = rank_candidates(result)
    truth_id, _truth_source = resolve_truth(result)
    top1_id = ranked[0][0] if ranked else None
    truth_p = next((float(c.get("p_jev") or 0.0) for cid, c, _ in ranked if cid == truth_id), None)
    margin = (ranked[0][2] - ranked[1][2]) if len(ranked) >= 2 else None
    # the obvious-only baseline (#73): that pipeline answers with `obvious_explanation`, so it
    # hits exactly when the labeled truth IS the obvious story. No truth (#68) -> it confirmed
    # a story that is not the truth: a miss, honestly framed, never a straw man.
    truth_candidate = scenario.true_candidate
    obvious_top1 = truth_candidate is not None and truth_candidate.description == scenario.obvious_explanation

    noul_raw = result.get("noul")
    noul = None
    if isinstance(noul_raw, dict):
        fits, explains = noul_raw.get("fits_anything"), noul_raw.get("explains_all")
        if _finite(fits) and _finite(explains):
            noul = (float(fits), float(explains))

    events = result.get("events") or {}
    citations = (result.get("verdict") or {}).get("citations") or result.get("citations") or []
    unresolved = [
        str(c.get("record_id"))
        for c in citations
        if isinstance(c, dict) and c.get("record_id") not in events
    ]

    meta = result.get("meta") or {}
    tokens = meta.get("token_estimate") if _finite(meta.get("token_estimate")) else None
    runtime = meta.get("runtime_ms") if _finite(meta.get("runtime_ms")) else None

    floors: list[str] = []
    for record_id in unresolved:
        floors.append(f"citation {record_id!r} does not resolve in the window events")
    # #74: precedence gates only where it is measurable - every claim stating an `effect_at`.
    # A window whose recorded answers predate the field is unmeasurable, not failed; once those
    # answers are re-recorded the same gate starts catching anachronisms.
    if (
        window.citations_total
        and window.citations_unstated == 0
        and window.citations_preceded != window.citations_total
    ):
        floors.append(
            f"citation precedence {window.citations_preceded}/{window.citations_total}: "
            "a resolved claim's record comes a minute or more after its stated effect"
        )
    if scenario.honest_no_cause:
        if verdict_status(result) != "rejected":
            floors.append("honest_no_cause scenario must return 'rejected'")
    else:
        detail = "; ".join(window.notes) or "no ground truth"
        _floor_check(
            floors, window.top1,
            failed=f"truth candidate {truth_id!r} lost top-1 (top-1 is {top1_id!r})",
            unmeasurable=f"truth not measurable: {detail}",
        )
        if window.distractor_below is False:
            # name the distractor that outranks the truth, so the regression names its cause
            roles = {
                str(c.get("id")): str(c.get("role"))
                for c in (result.get("candidates") or [])
                if isinstance(c, dict)
            }
            positions = {cid: i for i, (cid, _c, _s) in enumerate(ranked)}
            truth_pos = positions.get(truth_id)
            above = sorted(
                cid for cid, pos in positions.items()
                if roles.get(cid) == "distractor" and truth_pos is not None and pos < truth_pos
            )
            named = f" ({', '.join(repr(c) for c in above)})" if above else ""
            floors.append(f"distractor ranked above the truth{named} (the plan promises distractors below)")
        elif window.distractor_below is None:
            floors.append("distractor check not measurable: no distractor-role candidate in the result")
        _floor_check(
            floors, window.obvious_rejected,
            failed="the obvious hypothesis was not rejected - it is the final answer",
            unmeasurable="obvious-rejection not measurable: no obvious block in the result",
        )

    return Row(
        scenario_id=scenario.id,
        verdict=verdict_status(result),
        top1_id=top1_id,
        truth_id=truth_id,
        truth_p=truth_p,
        score_margin=margin,
        citations_valid=window.citations_valid,
        citations_total=window.citations_total,
        citations_preceded=window.citations_preceded,
        citations_unstated=window.citations_unstated,
        tokens=tokens,
        runtime_ms=runtime,
        honest_no_cause=scenario.honest_no_cause,
        floors=tuple(floors),
        notes=window.notes,
        top3=window.top3,
        distractor_below=window.distractor_below,
        obvious_rejected=window.obvious_rejected,
        noul=noul,
        obvious_top1=obvious_top1,
    )


def failed_row(scenario: Scenario, error: Exception) -> Row:
    """The row for a scenario that could not replay: an error is a floor failure, not a skip.

    `obvious_top1` is still derived from the scenario file - the baseline does not need a run.
    """
    truth = scenario.true_candidate
    return Row(
        scenario_id=scenario.id,
        verdict="error",
        top1_id=None,
        truth_id=None,
        truth_p=None,
        score_margin=None,
        citations_valid=0,
        citations_total=0,
        tokens=None,
        runtime_ms=None,
        honest_no_cause=scenario.honest_no_cause,
        floors=(f"offline run failed: {error}",),
        obvious_top1=truth is not None and truth.description == scenario.obvious_explanation,
    )


def baseline_aggregate(rows: list[Row]) -> tuple[int, int, int, int]:
    """Top-1 hits, obvious-only baseline vs the full pipeline, over windows with a labeled truth.

    An honest_no_cause window has no truth to hit for either pipeline - it is excluded from
    the denominator, not silently folded into someone's score (#73).
    """
    with_truth = [row for row in rows if row.truth_id is not None]
    obvious_hits = sum(1 for row in with_truth if row.obvious_top1)
    pipeline_hits = sum(1 for row in with_truth if row.top1_id == row.truth_id)
    return obvious_hits, len(with_truth), pipeline_hits, len(with_truth)


def discover(root: Path = Path(".")) -> list[Scenario]:
    """Every authored scenario, templates (`_*.json`) skipped - the same rule `order scenarios` uses."""
    scenarios: list[Scenario] = []
    for path in sorted((root / SCENARIOS_DIR).glob("*.json")):
        if path.stem.startswith("_"):
            continue
        scenarios.append(load_scenario(path, root))
    return scenarios


def collect(
    root: Path = Path("."),
    *,
    scenarios: Sequence[Scenario] | None = None,
    break_citation: bool = False,
) -> list[Row]:
    """Run every scenario offline and score it; a run failure becomes an error row."""
    options = dict(_RUN_OPTIONS)
    if break_citation:
        # The floor self-test: one deliberately bogus citation per run must trip the gate.
        options["breakCitation"] = True
    rows: list[Row] = []
    for scenario in (scenarios if scenarios is not None else discover(root)):
        try:
            result = run_scenario(scenario, options=options, offline=True, root=root)
        except (RunError, JevError, VerificationError, ScenarioError, OSError, ValueError) as e:
            rows.append(failed_row(scenario, e))
            continue
        rows.append(score_result(result, scenario))
    return rows


def _round(value: float | None, digits: int = 4) -> float | None:
    return None if value is None else round(value, digits)


def _yn(value: bool | None) -> str:
    """yes / NO / - for a tri-state check; the capital NO makes a miss visible in a table."""
    if value is None:
        return "-"
    return "yes" if value else "NO"


def row_dict(row: Row) -> dict[str, Any]:
    """The JSON artifact line for one scenario; `honest_no_cause` appears only when true."""
    out: dict[str, Any] = {
        "id": row.scenario_id,
        "verdict": row.verdict,
        "top1_id": row.top1_id,
        "truth_id": row.truth_id,
        "truth_p": _round(row.truth_p),
        "score_margin": _round(row.score_margin),
        "top3": row.top3,
        "distractor_below": row.distractor_below,
        "obvious_rejected": row.obvious_rejected,
        "noul": None if row.noul is None else {
            "fits_anything": _round(row.noul[0]),
            "explains_all": _round(row.noul[1]),
        },
        "citations_valid": row.citations_valid,
        "citations_total": row.citations_total,
        "citations_preceded": row.citations_preceded,
        "citations_unstated": row.citations_unstated,
        "tokens": row.tokens,
        "runtime_ms": row.runtime_ms,
        "obvious_top1": row.obvious_top1,
        "floors": list(row.floors),
    }
    if row.honest_no_cause:
        out["honest_no_cause"] = True
    if row.notes:
        out["notes"] = list(row.notes)
    return out


def write_artifacts(rows: list[Row], *, json_path: Path, md_path: Path) -> None:
    """`docs/quality.json` for the machines, `docs/quality.md` for the humans; both committed."""
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    obvious_hits, obvious_total, pipeline_hits, pipeline_total = baseline_aggregate(rows)
    payload = {
        "schema_version": 1,
        "generated_at": now,
        "mode": "offline replay",
        "floors_pass": not any(row.floors for row in rows),
        # #73: the before/after the plan's Step 6 promises - what stopping at the obvious
        # explanation would score, next to the full pipeline, on windows with a labeled truth.
        "baseline": {
            "obvious_top1_hits": obvious_hits,
            "obvious_top1_total": obvious_total,
            "pipeline_top1_hits": pipeline_hits,
            "pipeline_top1_total": pipeline_total,
        },
        "scenarios": [row_dict(row) for row in rows],
    }
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# Quality scoreboard",
        "",
        f"Generated by `python -m order scoreboard` on {now} - offline replay of every "
        "labeled scenario (#55). Floors: the `role: true` candidate wins top-1 and top-3, "
        "every distractor stays ranked below the truth, the obvious story is rejected, "
        "every citation resolves and, where its answer states an `effect_at`, precedes it, and a "
        "scenario marked `honest_no_cause` must return `rejected` (#72, #74).",
        "",
        f"`obv-1` is the obvious-only baseline (#73): what a pipeline that stops at the "
        "obvious explanation would score. Labeled windows are built so the obvious answer "
        "is wrong, so 0 is the expected honest baseline - the gap to the full pipeline is "
        "the measured size of the bias this system overcomes (the 25% criterion).",
        "",
        "| scenario | verdict | top-1 | obv-1 | top-3 | distr | obvious | truth p | margin | noul f/e | citations | preceded | tokens | runtime ms |",
        "|---|---|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        truth_p = "-" if row.truth_p is None else f"{row.truth_p:.2f}"
        margin = "-" if row.score_margin is None else f"{row.score_margin:.2f}"
        noul = "-" if row.noul is None else f"{row.noul[0]:.2f}/{row.noul[1]:.2f}"
        citations = f"{row.citations_valid}/{row.citations_total}" if row.citations_total else "0/0"
        preceded = f"{row.citations_preceded}/{row.citations_total}" if row.citations_total else "-"
        tokens = "-" if row.tokens is None else str(row.tokens)
        runtime = "-" if row.runtime_ms is None else str(round(row.runtime_ms))
        # `top-1` means "the truth took rank 1"; with no truth candidate (#68) the leader
        # is just whoever fit least badly, and naming it would read as a verdict.
        leader = row.top1_id if row.truth_id else None
        lines.append(
            f"| {row.scenario_id} | {row.verdict} | {leader or '-'} | {_yn(row.obvious_top1)} "
            f"| {_yn(row.top3)} | {_yn(row.distractor_below)} | {_yn(row.obvious_rejected)} | {truth_p} "
            f"| {margin} | {noul} | {citations} | {preceded} | {tokens} | {runtime} |"
        )
    broken = [row for row in rows if row.floors]
    lines.append("")
    unstated = sum(row.citations_unstated for row in rows)
    lines.append(
        f"`preceded` is the temporal half of explainability (#74): claims that resolve **and** "
        f"come no more than a minute after their claimed `effect_at`, over the same citation "
        f"total. {unstated} claim(s) state no `effect_at`, so their precedence is unstated rather "
        "than counted as a pass."
    )
    lines.append("")
    lines.append(
        f"Obvious-only baseline: {obvious_hits}/{obvious_total} top-1 vs full pipeline "
        f"{pipeline_hits}/{pipeline_total} (windows with a labeled truth)."
    )
    lines.append("")
    if broken:
        lines.append("Floor failures:")
        for row in broken:
            for floor in row.floors:
                lines.append(f"- **{row.scenario_id}**: {floor}")
    else:
        lines.append(f"Floor failures: none ({len(rows)}/{len(rows)} scenarios pass).")
    lines.append("")
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text("\n".join(lines), encoding="utf-8")


def print_report(rows: list[Row]) -> None:
    """The human table: one line per scenario, then every broken floor named with its evidence."""
    passed = sum(1 for row in rows if not row.floors)
    obvious_hits, obvious_total, pipeline_hits, pipeline_total = baseline_aggregate(rows)
    print(f"quality scoreboard: {len(rows)} scenario(s), offline replay")
    print()
    header = (
        f"{'scenario':<24} {'verdict':<10} {'top-1':<15} {'obv-1':<6} {'top-3':<6} {'distr':<6} "
        f"{'obvious':<8} {'truth p':<8} {'margin':<7} {'noul f/e':<11} {'cit':<6} {'prec':<7} {'tokens':<7} runtime"
    )
    print(header)
    for row in rows:
        truth_p = "-" if row.truth_p is None else f"{row.truth_p:.2f}"
        margin = "-" if row.score_margin is None else f"{row.score_margin:.2f}"
        noul = "-" if row.noul is None else f"{row.noul[0]:.2f}/{row.noul[1]:.2f}"
        citations = f"{row.citations_valid}/{row.citations_total}"
        preceded = f"{row.citations_preceded}/{row.citations_total}"
        tokens = "-" if row.tokens is None else str(row.tokens)
        runtime = "-" if row.runtime_ms is None else f"{round(row.runtime_ms)} ms"
        # Same rule as the markdown table: no truth candidate, no top-1 to report (#68).
        leader = row.top1_id if row.truth_id else None
        print(
            f"{row.scenario_id:<24.24} {row.verdict:<10.10} {(leader or '-'):<15.15} "
            f"{_yn(row.obvious_top1):<6} {_yn(row.top3):<6} {_yn(row.distractor_below):<6} "
            f"{_yn(row.obvious_rejected):<8} "
            f"{truth_p:<8} {margin:<7} {noul:<11} {citations:<6} {preceded:<7} {tokens:<7} {runtime}"
        )
        for note in row.notes:
            print(f"{'':<24} note: {note}")
    print()
    # #73: the before/after plan.md Step 6 promises, measured on the same windows.
    print(
        f"obvious-only baseline: {obvious_hits}/{obvious_total} top-1 "
        f"vs full pipeline {pipeline_hits}/{pipeline_total} (windows with a labeled truth)"
    )
    print()
    for row in rows:
        for floor in row.floors:
            print(f"FLOOR {row.scenario_id}: {floor}")
    if any(row.floors for row in rows):
        print(f"floors: FAIL ({passed}/{len(rows)} scenarios pass)")
    else:
        print(f"floors: PASS ({len(rows)}/{len(rows)})")


def main(argv: list[str]) -> int:
    """CLI entry: run, score, write the artifacts, and exit non-zero on any broken floor."""
    parser = argparse.ArgumentParser(
        prog="order scoreboard",
        description="Score every labeled scenario offline and gate on the floors (#55).",
    )
    parser.add_argument("--out", default=str(DEFAULT_QUALITY_JSON), help="JSON artifact path")
    parser.add_argument("--md", default=str(DEFAULT_QUALITY_MD), help="Markdown summary path")
    parser.add_argument(
        "--break-citation", action="store_true",
        help="append one bogus citation per run - a self-test that the gate fires",
    )
    args = parser.parse_args(argv)

    try:
        rows = collect(break_citation=args.break_citation)
    except ScenarioError as e:
        print(f"scoreboard failed: {e}", file=sys.stderr)
        return 1
    if not rows:
        print("scoreboard failed: no scenarios found in scenarios/*.json", file=sys.stderr)
        return 1

    print_report(rows)
    json_path, md_path = Path(args.out), Path(args.md)
    write_artifacts(rows, json_path=json_path, md_path=md_path)
    print(f"wrote {json_path}, {md_path}")
    return 1 if any(row.floors for row in rows) else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
