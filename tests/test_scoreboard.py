"""Self-checks for the quality scoreboard. Run: uv run python tests/test_scoreboard.py"""
import json
import tempfile
from pathlib import Path

from order.runner import load as load_scenario
from order.scenario import parse as parse_scenario
from order.scoreboard import (
    baseline_aggregate,
    collect,
    failed_row,
    score_result,
    verdict_status,
    write_artifacts,
)


def raw_scenario() -> dict:
    """The authored shape: one true, one distractor; the result below must satisfy its floors."""
    return {
        "id": "demo",
        "title": "Demo",
        "sources": ["log"],
        "window": {"start": "2026-11-24T10:00:00", "end": "2026-11-24T11:00:00"},
        "obvious_explanation": "The obvious story",
        "evidence": ["r1"],
        "candidates": [
            {"id": "truth", "description": "The real cause", "role": "true", "kinds": ["k"]},
            {"id": "noise", "description": "The obvious story", "role": "distractor", "kinds": ["k"]},
        ],
    }


def base_scenario(**overrides):
    data = raw_scenario()
    data.update(overrides)
    return parse_scenario(data, "demo.json")


def base_result() -> dict:
    """A confirmed result whose role:true candidate is top-1 with every citation resolving."""
    return {
        "scenario": {"id": "demo"},
        "weights": {},
        "candidates": [
            {"id": "truth", "role": "true", "cause": "The real cause", "p_jev": 0.9, "score": 2.0},
            {"id": "noise", "role": "distractor", "cause": "The obvious story", "p_jev": 0.5, "score": 0.4},
        ],
        "verdict": {
            "status": "confirmed",
            "root_cause": "The real cause",
            "citations": [{"claim": "c1", "record_id": "r1"}],
        },
        "obvious": {"cause": "The obvious story", "confidence": 0.5},
        "noul": {"fits_anything": 0.4, "explains_all": 0.9},
        "citations": [{"claim": "c1", "record_id": "r1"}],
        "events": {"r1": {"record_id": "r1"}},
        "meta": {"token_estimate": 2754, "runtime_ms": 120},
    }


def check_happy_row():
    row = score_result(base_result(), base_scenario())
    assert row.verdict == "confirmed" and row.top1_id == "truth" and row.truth_id == "truth", row
    assert row.truth_p == 0.9 and abs(row.score_margin - 1.6) < 1e-9, row
    assert (row.citations_valid, row.citations_total) == (1, 1), row
    assert row.tokens == 2754 and row.runtime_ms == 120, row
    # the rest of the judge table (#72): all checks hold, the bias numbers ride along
    assert row.top3 is True and row.distractor_below is True and row.obvious_rejected is True, row
    assert row.noul == (0.4, 0.9), row
    # the #73 baseline: the demo truth ("The real cause") is not the obvious story
    assert row.obvious_top1 is False, row
    assert not row.floors and not row.notes, row


def check_top1_floor_names_both():
    """The floor names the truth AND the winner, so a regression names its cause."""
    result = base_result()
    result["candidates"][0]["score"] = 0.2  # truth loses
    row = score_result(result, base_scenario())
    assert any("lost top-1" in f and "'truth'" in f and "'noise'" in f for f in row.floors), row.floors


def check_citation_floor_names_record_id():
    result = base_result()
    result["verdict"]["citations"].append({"claim": "x", "record_id": "evt-missing-0000"})
    row = score_result(result, base_scenario())
    assert any("'evt-missing-0000'" in f for f in row.floors), row.floors


def check_distractor_floor_names_candidate():
    """The plan promises distractors ranked below the truth; a violation names the distractor."""
    result = base_result()
    result["candidates"][1]["score"] = 3.0  # the distractor outranks the truth
    row = score_result(result, base_scenario())
    assert any("'noise'" in f and "above the truth" in f for f in row.floors), row.floors


def check_obvious_floor():
    """A pipeline that answers with the obvious story fails the bias floor."""
    result = base_result()
    result["verdict"]["root_cause"] = "The obvious story"  # the obvious hypothesis won
    row = score_result(result, base_scenario())
    assert any("obvious hypothesis was not rejected" in f for f in row.floors), row.floors


def check_unmeasurable_judge_checks():
    """A result without an obvious block or a distractor role floors as unmeasurable, not as pass."""
    result = base_result()
    del result["obvious"]
    result["candidates"][1]["role"] = "alternative"
    row = score_result(result, base_scenario())
    assert any("obvious-rejection not measurable" in f for f in row.floors), row.floors
    assert any("distractor check not measurable" in f for f in row.floors), row.floors


def check_judge_floors_waived_for_honest():
    """With no confirmed cause, top-1/distractor/obvious lose their meaning - only the verdict floors."""
    scenario = base_scenario(honest_no_cause=True)
    result = base_result()
    result["verdict"]["status"] = "rejected"
    result["verdict"]["root_cause"] = "No confirmed cause: The real cause was falsified"
    result["verdict"]["citations"] = []
    result["citations"] = []
    result["candidates"][0]["score"] = 0.1  # truth loses top-1 AND sits below the distractor
    row = score_result(result, scenario)
    assert row.verdict == "rejected" and not row.floors, row.floors


def check_verdict_fallback_prefix():
    """Results recorded before `verdict.status` shipped: the documented root_cause prefix decides."""
    result = base_result()
    del result["verdict"]["status"]
    assert verdict_status(result) == "confirmed", result["verdict"]
    result["verdict"]["root_cause"] = "No confirmed cause: The real cause was falsified"
    assert verdict_status(result) == "rejected"
    assert score_result(result, base_scenario()).verdict == "rejected"


def check_honest_no_cause_floor():
    """A marked scenario must be rejected; its top-1 loss is expected (falsification demotes it)."""
    scenario = base_scenario(honest_no_cause=True)
    result = base_result()
    result["verdict"]["status"] = "rejected"
    result["verdict"]["root_cause"] = "No confirmed cause: The real cause was falsified"
    result["verdict"]["citations"] = []
    result["citations"] = []
    result["candidates"][0]["score"] = 0.1  # truth loses top-1: fine here, no floor
    row = score_result(result, scenario)
    assert row.verdict == "rejected" and not row.floors, row.floors

    row = score_result(base_result(), scenario)  # same top-1 shape, but the marker demands rejection
    assert any("honest_no_cause" in f and "rejected" in f for f in row.floors), row.floors


def check_marker_parses():
    assert base_scenario().honest_no_cause is False
    marked = parse_scenario({**raw_scenario(), "honest_no_cause": True}, "marked.json")
    assert marked.honest_no_cause is True


def twin_scenario():
    """A window whose labeled truth IS the obvious explanation - the baseline must score it."""
    data = raw_scenario()
    data["candidates"] = [
        {"id": "truth", "description": "The obvious story", "role": "true", "kinds": ["k"]},
        {"id": "noise", "description": "A different wrong story", "role": "distractor", "kinds": ["k"]},
    ]
    return parse_scenario(data, "twin.json")


def no_truth_scenario():
    """An honest_no_cause window with no truth candidate (#68): outside the baseline denominator."""
    data = raw_scenario()
    data["honest_no_cause"] = True
    data["candidates"] = [c for c in data["candidates"] if c["role"] != "true"]
    return parse_scenario(data, "no-truth.json")


def check_obvious_baseline_math():
    """#73's required math: when the truth IS the obvious story, the baseline scores 1, not 0."""
    assert score_result(base_result(), twin_scenario()).obvious_top1 is True
    assert score_result(base_result(), base_scenario()).obvious_top1 is False


def check_baseline_aggregate():
    """Denominator counts windows with a labeled truth; a no-truth window (#68) is excluded."""
    rows = [
        score_result(base_result(), twin_scenario()),  # obvious-only hits
        score_result(base_result(), base_scenario()),  # obvious-only misses
        failed_row(no_truth_scenario(), RuntimeError("cache miss")),  # no truth: excluded
    ]
    assert baseline_aggregate(rows) == (1, 2, 2, 2), baseline_aggregate(rows)


def check_error_row_fails():
    row = failed_row(base_scenario(), RuntimeError("cache miss"))
    assert row.verdict == "error" and row.floors and "cache miss" in row.floors[0], row
    assert row.obvious_top1 is False, row  # the demo truth is not the obvious story


def check_artifacts(tmp: Path):
    rows = [score_result(base_result(), base_scenario())]
    write_artifacts(rows, json_path=tmp / "quality.json", md_path=tmp / "quality.md")
    payload = json.loads((tmp / "quality.json").read_text(encoding="utf-8"))
    row_json = payload["scenarios"][0]
    assert payload["floors_pass"] is True and row_json["id"] == "demo", payload
    assert "honest_no_cause" not in row_json, row_json
    # the judge table rides in the artifact (#72)
    assert row_json["top3"] is True and row_json["distractor_below"] is True, row_json
    assert row_json["obvious_rejected"] is True, row_json
    assert row_json["noul"] == {"fits_anything": 0.4, "explains_all": 0.9}, row_json
    assert row_json["obvious_top1"] is False, row_json
    # the #73 baseline block: obvious-only vs full pipeline on the labeled windows
    assert payload["baseline"] == {
        "obvious_top1_hits": 0,
        "obvious_top1_total": 1,
        "pipeline_top1_hits": 1,
        "pipeline_top1_total": 1,
    }, payload["baseline"]
    md = (tmp / "quality.md").read_text(encoding="utf-8")
    assert "| demo | confirmed | truth | NO | yes | yes | yes | 0.90 | 1.60 | 0.40/0.90 |" in md, md
    assert "Obvious-only baseline: 0/1 top-1 vs full pipeline 1/1" in md, md

    broken = failed_row(base_scenario(), RuntimeError("cache miss"))
    write_artifacts(rows + [broken], json_path=tmp / "q2.json", md_path=tmp / "q2.md")
    payload2 = json.loads((tmp / "q2.json").read_text(encoding="utf-8"))
    assert payload2["floors_pass"] is False, payload2
    md2 = (tmp / "q2.md").read_text(encoding="utf-8")
    assert "- **demo**: offline run failed: cache miss" in md2, md2


def check_live_replay():
    """One real lane end to end: the committed cache replays offline and passes its floors.

    The full five-scenario run is `python -m order scoreboard` (a documented command,
    roughly a minute of CSV loading); here one lane proves the live wiring.
    """
    rows = collect(scenarios=[load_scenario("checkout-cache")])
    assert len(rows) == 1, rows
    row = rows[0]
    assert row.verdict == "confirmed" and row.top1_id == "cache_eviction", (row.verdict, row.top1_id)
    assert row.truth_p is not None and 0.0 < row.truth_p <= 1.0, row
    assert row.citations_total > 0 and row.citations_valid == row.citations_total, row
    # the judge-table floors hold on the real lane (#72)
    assert row.top3 is True and row.distractor_below is True and row.obvious_rejected is True, row
    assert row.noul is not None and 0.0 <= row.noul[0] <= 1.0 and 0.0 <= row.noul[1] <= 1.0, row
    # the shipped windows are built so the obvious answer is wrong - the baseline scores 0 (#73)
    assert row.obvious_top1 is False, row
    assert not row.floors, row.floors
    assert row.tokens and row.tokens > 0 and row.runtime_ms is not None, row


def check_live_gate_fires():
    """`--break-citation` on the real lane: the gate must fire naming the bogus record id."""
    rows = collect(scenarios=[load_scenario("checkout-cache")], break_citation=True)
    assert any("'evt-missing-0000'" in f for f in rows[0].floors), rows[0].floors


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        check_happy_row()
        check_top1_floor_names_both()
        check_citation_floor_names_record_id()
        check_distractor_floor_names_candidate()
        check_obvious_floor()
        check_unmeasurable_judge_checks()
        check_verdict_fallback_prefix()
        check_honest_no_cause_floor()
        check_marker_parses()
        check_obvious_baseline_math()
        check_baseline_aggregate()
        check_error_row_fails()
        check_artifacts(tmp)
        check_live_replay()
        check_live_gate_fires()
    print("scoreboard: ok")
