"""Self-checks for perturbation runs (#56). Run: python tests/test_stability.py"""
import json
import tempfile
from pathlib import Path

from order.runner import load, load_events, prepare_events, validate_result
from order.stability import (
    PERTURBATIONS,
    _variant,
    rarest_source,
    stability,
    with_duplicates,
    with_skewed_clock,
    without_source,
)

SCENARIO = "checkout-cache"
TRUTH = "cache_eviction"
STATE = {}


def _load():
    scenario = load(SCENARIO)
    window = prepare_events(scenario, load_events(scenario), noise=True)
    STATE.update(scenario=scenario, window=window)
    return scenario, window


def stub_jev(payload):
    criteria = payload["questions"]["best_explanation"]["criteria"]
    rest = max(1, len(criteria) - 1)
    probabilities = {key: (0.8 if key == TRUTH else round(0.2 / rest, 4)) for key in criteria}
    return 200, {
        "model": "test-jev",
        "answers": {
            "best_explanation": {
                "type": "choice",
                "choice": TRUTH,
                "confidence": 0.8,
                "probabilities": probabilities,
            },
            "fits_anything": {"type": "noul", "noul": 0.66},
            "explains_all": {"type": "noul", "noul": 0.05},
        },
    }


def stub_llm(_messages, *_):
    # Line 1 is rendered in every variant, and the window end is never before it.
    return json.dumps(
        {
            "hypothesis_id": TRUTH,
            "verdict": "confirmed",
            "confidence": 0.8,
            "rejected": ["provider_outage"],
            "discriminator": None,
            "chain": [
                {
                    "claim": "The eviction wave precedes the first miss.",
                    "record_id": "1",
                    "effect_at": STATE["scenario"].end.isoformat(),
                }
            ],
        }
    )


def check_perturbations():
    _, window = _load()
    doubled = with_duplicates(window, seed=0)
    assert doubled == with_duplicates(window, seed=0), "a perturbation must be deterministic"
    assert len(doubled) > len(window), "duplicates must add records"
    assert len({e.record_id for e in doubled}) == len(doubled), "copies need distinct ids"

    skewed = with_skewed_clock(window, seed=0)
    before = {e.record_id: e.timestamp for e in window}
    moved = {e.entity for e in skewed if e.timestamp != before[e.record_id]}
    assert len(moved) == 1, f"exactly one clock may be off, got {moved}"
    assert len(skewed) == len(window), "a skew moves records, it does not delete them"

    rarest = rarest_source(window)
    assert rarest is not None and rarest in {e.source for e in window}, rarest
    dropped = without_source(window, rarest)
    assert len(dropped) == len(window) - sum(e.source == rarest for e in window)
    assert rarest not in {e.source for e in dropped}


def check_single_source_skips():
    scenario = load("hadoop-disk-full")
    window = prepare_events(scenario, load_events(scenario), noise=True)
    assert rarest_source(window) is None, "hadoop folds to one source"
    events, extra, skipped = _variant("drop_source", window, 0)
    assert events is None and extra == {} and "single source" in skipped, (events, extra, skipped)


def check_stability_block():
    _load()
    with tempfile.TemporaryDirectory() as raw:
        result = stability(
            SCENARIO,
            cache_dir=Path(raw),
            jev_transport=stub_jev,
            llm_transport=stub_llm,
        )
    assert validate_result(result) == [], validate_result(result)
    block = result["stability"]
    assert [row["id"] for row in block["variants"]] == list(PERTURBATIONS), block["variants"]
    assert block["of"] == 4, block
    assert block["holds"] + len(block["broken"]) == block["of"], block
    for row in block["variants"]:
        assert "skipped" not in row, row
        assert row["top1"] in {c["id"] for c in result["candidates"]}, row
        assert isinstance(row["delta"], float), row
        assert row["citations"] >= 1 and 0.0 <= row["citation_overlap"] <= 1.0, row
    assert block["broken"] == [row["id"] for row in block["variants"] if not row["holds"]]


if __name__ == "__main__":
    check_perturbations()
    check_single_source_skips()
    check_stability_block()
    print("stability: ok")
