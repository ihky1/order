"""Self-checks for perturbation runs (#56). Run: python tests/test_stability.py"""
import json
import re
import tempfile
from pathlib import Path

from order.custom import build_scenario, parse_events

from order.jev import JevError
from order.runner import RunError, load, load_events, prepare_events, run_scenario, validate_result
from order.verify import VerificationError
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


def check_miss_names_variant():
    _load()
    with tempfile.TemporaryDirectory() as raw:
        # Record the base run only: every variant is then an offline miss.
        run_scenario(SCENARIO, cache_dir=Path(raw), jev_transport=stub_jev, llm_transport=stub_llm)
        try:
            stability(SCENARIO, cache_dir=Path(raw), offline=True)
        except (RunError, JevError, VerificationError) as e:
            text = str(e)
            assert "stability: duplicates failed" in text, text
            assert "no cached" in text, text
        else:
            raise AssertionError("an unrecorded variant must fail loudly, naming itself")


HOST_CSV = (
    "record_id,timestamp,source,entity,kind,message,noise\n"
    "h-1,2026-01-01T10:00:00,app,10.1.2.3,http_200,baseline ok,false\n"
    "h-2,2026-01-01T10:03:00,db,10.1.2.3,timeout,connection timeout,false\n"
    "h-3,2026-01-01T10:03:10,db,10.1.2.3,timeout,connection timeout 2,false\n"
    "h-4,2026-01-01T10:03:20,db,10.1.2.3,timeout,connection timeout 3,false\n"
)


def jev_any(payload):
    criteria = list(payload["questions"]["best_explanation"]["criteria"])
    choice = next((key for key in criteria if "timeout" in key), criteria[0])
    return 200, {
        "model": "test-jev",
        "answers": {
            "best_explanation": {
                "type": "choice",
                "choice": choice,
                "confidence": 0.9,
                "probabilities": {key: (0.9 if key == choice else 0.1) for key in criteria},
            },
            "fits_anything": {"type": "noul", "noul": 0.7},
            "explains_all": {"type": "noul", "noul": 0.05},
        },
    }


def llm_any(messages, *_):
    candidate = re.findall(r"^- (\S+): p=", messages[-1]["content"], re.MULTILINE)
    return json.dumps(
        {
            "hypothesis_id": candidate[0],
            "verdict": "confirmed",
            "confidence": 0.8,
            "rejected": [],
            "discriminator": None,
            "chain": [
                {"claim": "The timeouts follow the failed connection.", "record_id": "1",
                 "effect_at": "2026-01-01T10:03:20"}
            ],
        }
    )


def check_redaction_threaded():
    events = parse_events("host.csv", HOST_CSV)
    scenario = build_scenario(events, "the deploy broke it", "host.csv")
    sent = []

    def jev(payload):
        sent.append(json.dumps(payload))
        return jev_any(payload)

    def llm(messages, *_):
        sent.append(json.dumps(messages))
        return llm_any(messages)

    with tempfile.TemporaryDirectory() as raw:
        result = stability(scenario, events=events, cache_dir=Path(raw), redact=True,
                           jev_transport=jev, llm_transport=llm)
    assert result["meta"]["redacted"], result["meta"]
    assert sent, "no payload was captured"
    assert all("10.1.2.3" not in payload for payload in sent), "a stability run sent the raw host"
    assert result["stability"]["of"] == 4, result["stability"]


if __name__ == "__main__":
    check_perturbations()
    check_single_source_skips()
    check_stability_block()
    check_miss_names_variant()
    check_redaction_threaded()
    print("stability: ok")
