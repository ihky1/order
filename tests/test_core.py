"""Self-checks for the core. Run: uv run python tests/test_core.py"""
import json
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from order.candidates import generate, pool
from order.citations import Claim, parse_chain, validate_chain
from order.events import Event, MissingEvidence, resolve, timeline
from order.jev import JevClient, JevError, build_questions
from order.rank import Ranked, promote, rank, too_easy
from order.scenario import parse
from order.state import render
from order.verify import LLMClient, VerificationError, verify

START = datetime(2017, 7, 4, 14, 0)
CANDIDATES = [
    {"id": "hidden", "role": "true", "kinds": ["silent"],
     "description": "Requests stall silently with no errors."},
    {"id": "obvious", "role": "distractor", "kinds": ["burst"],
     "description": "A burst of traffic from the backup job."},
    {"id": "other", "role": "alternative", "kinds": ["flow"],
     "description": "Ordinary traffic volume."},
]
SCENARIO_DATA = {
    "id": "unit",
    "title": "unit fixture",
    "sources": ["fixture"],
    "window": {"start": "2017-07-04T14:00:00", "end": "2017-07-04T15:30:00"},
    "obvious_explanation": "The nightly backup is saturating the link.",
    "candidates": CANDIDATES,
    "evidence": ["silent-0", "burst-0"],
}
PROBS = {"obvious": 0.45, "hidden": 0.35, "other": 0.20}


def fixture_events() -> list[Event]:
    events = []
    for i in range(100):
        events.append(Event(START + timedelta(seconds=i), "fixture", "svc", "burst", f"burst event {i}", f"burst-{i}"))
    for i in range(98):
        events.append(Event(START + timedelta(seconds=200 + i), "fixture", "svc", "flow", f"flow event {i}", f"flow-{i}"))
    for i in range(2):
        events.append(Event(START + timedelta(minutes=5 + i), "fixture", "gateway", "silent",
                            f"tls handshake stalled #{i}", f"silent-{i}"))
    return events


def check_events(events):
    ordered = timeline(events)
    assert len(ordered) == 200
    assert ordered[0].timestamp <= ordered[-1].timestamp
    assert len(timeline(events, START + timedelta(minutes=1), START + timedelta(minutes=2))) == 40
    assert resolve(events, ["silent-0"])[0].kind == "silent"
    try:
        resolve(events, ["silent-0", "nope"])
    except MissingEvidence as e:
        assert "nope" in str(e)
    else:
        raise AssertionError("unknown evidence id must raise")

    # #24: one id must mean one event, and a timestamp must be a naive datetime at construction.
    twin = Event(START, "f", "svc", "k", "m", "same")
    try:
        timeline([twin, twin])
    except ValueError as e:
        assert "duplicate" in str(e)
    else:
        raise AssertionError("a duplicate record id must raise, not silently pick one")
    for bad in ("2017-07-04T14:00:00", datetime(2017, 7, 4, 14, 0, tzinfo=datetime.now().astimezone().tzinfo)):
        try:
            Event(bad, "f", "svc", "k", "m", "x")
        except ValueError:
            continue
        raise AssertionError(f"Event accepted a bad timestamp: {bad!r}")


def check_scenario_kinds():
    s = parse(SCENARIO_DATA)
    assert s.candidates[0].kinds == ("silent",)
    assert s.true_candidate.id == "hidden"


def check_candidates(events, scenario):
    generated = generate(events)
    assert generated[0].id == "burst:svc" and generated[0].burst == 100, generated[0]
    hypotheses = pool(scenario, events, generated)
    assert [h.id for h in hypotheses] == ["hidden", "obvious", "other"], [h.id for h in hypotheses]
    assert all(h.seed for h in hypotheses)

    many = [
        Event(START, "f", f"entity-{i}", "flow", "ok", f"e{i}-{j}")
        for i in range(30)
        for j in range(5)
    ]
    capped = generate(many)
    assert len(capped) == 12, len(capped)
    assert all(h.burst == 5 for h in capped)
    assert [h.id for h in capped] == sorted(h.id for h in capped), "ties break by id, deterministically"


def check_state(scenario, events):
    out = render(scenario, events, scenario.evidence, max_events=5)
    assert out["shown"] == 5 and out["total"] == 200 and out["truncated"] is True
    assert out["estimated_tokens"] > 0 and out["over_budget"] is False
    text = "\n".join(out["state"]["events"])
    assert "tls handshake stalled #0" in text and "burst event 0" in text
    numbers = [line.split("]")[0].lstrip("[") for line in out["state"]["events"]]
    assert all(n in out["id_map"] for n in numbers), "every line must be citable by its bracket"
    assert {"silent-0", "burst-0"} <= set(out["id_map"].values())
    assert out["state"]["event_counts"]["burst"] == 100

    # #26: a rare kind must survive truncation instead of vanishing behind 1,200 routine events.
    crowd = [
        Event(START + timedelta(seconds=4 * i), "f", "svc", "flow", f"routine {i}", f"f-{i}")
        for i in range(1200)
    ]
    for j, i in enumerate((7, 500, 1100)):
        crowd[i] = Event(START + timedelta(seconds=4 * i), "f", "gw", "rare", f"rare event {j}", f"r-{j}")
    crowded = render(scenario, crowd)
    lines = "\n".join(crowded["state"]["events"])
    assert crowded["shown"] == 60 and crowded["total"] == 1200
    assert all(f"rare event {j}" in lines for j in range(3)), lines


def check_rank(scenario, events):
    hypotheses = pool(scenario, events, generate(events))
    ranked = rank(hypotheses, PROBS, events)
    assert ranked[0].id == "hidden", [(r.id, round(r.score, 2)) for r in ranked]
    assert ranked[-1].id == "obvious", [(r.id, round(r.score, 2)) for r in ranked]
    assert ranked[-1].refuted, "a burst that ends before the stalls begin cannot be the cause"
    promoted = too_easy(0.95, ranked)
    assert promoted == "hidden", promoted
    assert too_easy(0.2, ranked) is None
    reordered = promote(ranked, "other")
    assert reordered[0].id == "other"

    # A candidate Jev never scored must fail loudly (#27), not score -14 and disappear.
    try:
        rank(hypotheses, {"hidden": 0.7}, events)
    except ValueError as e:
        assert "obvious" in str(e) and "other" in str(e), e
    else:
        raise AssertionError("a missing probability must raise, not become P_FLOOR")

    # The too-easy rule lifts the rare candidate above the better-scoring generic one (#28).
    lifted = rank(hypotheses, PROBS, events, explains_all=0.95)
    assert lifted[0].id == "hidden", [(r.id, round(r.score, 2)) for r in lifted]


def check_citations():
    events = [Event(START, "f", "svc", "x", "boom", "r-1")]
    ok = [Claim("boom happened", "r-1", START + timedelta(minutes=1))]
    assert validate_chain(ok, events) == []
    assert validate_chain([Claim("boom", "r-missing")], events)
    after = [Claim("boom", "r-1", START - timedelta(minutes=1))]
    assert "comes after" in validate_chain(after, events)[0]
    aware = parse_chain([{"claim": "boom", "record_id": "r-1", "effect_at": "2017-07-04T14:00:30Z"}])
    assert validate_chain(aware, events) == [], "an offset-aware effect_at must still compare"
    # An offset is read as wall-clock time, not converted: 14:05+03:00 is 14:05 in the timeline.
    wall = parse_chain([{"claim": "boom", "record_id": "r-1", "effect_at": "2017-07-04T14:05:00+03:00"}])
    assert validate_chain(wall, events) == [], "the offset must not shift the comparison by hours"
    early = parse_chain([{"claim": "boom", "record_id": "r-1", "effect_at": "2017-07-04T13:55:00+03:00"}])
    assert "comes after" in validate_chain(early, events)[0], "a real violation must still be caught"


def check_jev():
    calls = []

    def transport(payload):
        calls.append(payload)
        return 200, {"model": "jev-latest", "answers": {"fits_anything": {"type": "noul", "noul": 0.9}}, "usage": {}}

    with tempfile.TemporaryDirectory() as tmp:
        s = parse(SCENARIO_DATA)
        hypotheses = pool(s, fixture_events(), generate(fixture_events()))
        questions = build_questions(hypotheses, s.obvious_explanation)
        assert set(questions) == {"best_explanation", "fits_anything", "explains_all"}
        assert set(questions["best_explanation"]["criteria"]) == {"hidden", "obvious", "other"}

        client = JevClient(api_key="k", cache_dir=tmp, transport=transport)
        first = client.system_one({"events": []}, questions)
        second = client.system_one({"events": []}, questions)
        assert first == second and len(calls) == 1, "second call must come from cache"

        offline = JevClient(api_key="k", cache_dir=Path(tmp) / "other", offline=True)
        try:
            offline.system_one({"events": []}, questions)
        except JevError as e:
            assert "offline" in str(e)
        else:
            raise AssertionError("offline miss must raise")


def _answer(hypothesis_id="hidden", record_id="silent-0", discriminator=None):
    return json.dumps({
        "hypothesis_id": hypothesis_id,
        "verdict": "confirmed",
        "confidence": 0.8,
        "rejected": ["obvious"],
        "discriminator": discriminator,
        "chain": [{"claim": "Silence precedes the burst", "record_id": record_id,
                   "effect_at": "2017-07-04T14:30:00"}],
    })


def check_bias_guard(scenario, events):
    ranked = rank(pool(scenario, events, generate(events)), PROBS, events)
    assert ranked[0].id == "hidden"

    try:
        verify(scenario, ranked, events, LLMClient(transport=lambda *a: _answer(hypothesis_id="other")))
    except VerificationError as e:
        assert "discriminator" in str(e)
    else:
        raise AssertionError("overriding the top-ranked candidate without evidence must fail")

    ok = verify(
        scenario, ranked, events,
        LLMClient(transport=lambda *a: _answer(hypothesis_id="other", discriminator="flow-0")),
    )
    assert ok.hypothesis_id == "other" and ok.discriminator == "flow-0"

    try:
        verify(
            scenario, ranked, events,
            LLMClient(transport=lambda *a: _answer(hypothesis_id="other", discriminator="ghost")),
        )
    except VerificationError as e:
        assert "not in the timeline" in str(e)
    else:
        raise AssertionError("a discriminator that does not exist must fail")

    try:
        verify(
            scenario, ranked, events,
            LLMClient(transport=lambda *a: _answer(hypothesis_id="other", discriminator="silent-0")),
        )
    except VerificationError as e:
        assert "does not cover" in str(e), str(e)
    else:
        raise AssertionError("citing an event the pick does not explain must fail")

    # The distractor's evidence is fully over before the stalls start, so no story can save it.
    try:
        verify(
            scenario, ranked, events,
            LLMClient(transport=lambda *a: _answer(hypothesis_id="obvious", discriminator="burst-0")),
        )
    except VerificationError as e:
        assert "temporally impossible" in str(e), str(e)
    else:
        raise AssertionError("a temporally refuted candidate must not be confirmable")


def check_refutation_threshold():
    from order.candidates import Hypothesis
    from order.rank import temporal_refutations

    burst = Hypothesis("spike", "backup burst", ("burst",), (), 10)
    stall = Hypothesis("stall", "stalls", ("silent",), (), 3)
    t0 = START
    events = [
        Event(t0, "f", "s", "burst", "burst", "b-0"),
        Event(t0 + timedelta(seconds=1), "f", "s", "silent", "stall", "s-0"),
    ]
    assert temporal_refutations([burst, stall], events, anchor="stall") == {}, "1 s is not separation"
    later = [Event(t0, "f", "s", "burst", "burst", "b-0"),
             Event(t0 + timedelta(minutes=5), "f", "s", "silent", "stall", "s-0")]
    refuted = temporal_refutations([burst, stall], later, anchor="stall")
    assert "spike" in refuted and "stall" not in refuted, refuted
    assert temporal_refutations([burst, stall], later, anchor="spike") == {}, (
        "the leading story is never refuted, and a later phase does not refute it"
    )


def check_verify(scenario, events):
    hypotheses = pool(scenario, events, generate(events))
    ranked = rank(hypotheses, PROBS, events)

    ok = verify(scenario, ranked, events, LLMClient(transport=lambda *a: _answer()))
    assert ok.hypothesis_id == "hidden" and ok.explained and len(ok.claims) == 1

    # The reasoner cites the bracketed timeline number; it must come back as a real record id.
    id_map = render(scenario, events, scenario.evidence)["id_map"]
    number = next(n for n, rid in id_map.items() if rid == "silent-0")
    translated = verify(scenario, ranked, events, LLMClient(transport=lambda *a: _answer(record_id=number)))
    assert translated.claims[0].record_id == "silent-0", translated.claims[0]

    replies = [_answer(record_id="ghost"), _answer()]
    retried = verify(scenario, ranked, events, LLMClient(transport=lambda *a: replies.pop(0)))
    assert retried.explained

    try:
        verify(scenario, ranked, events, LLMClient(transport=lambda *a: _answer(hypothesis_id="nope")))
    except VerificationError as e:
        assert "hypothesis_id" in str(e)
    else:
        raise AssertionError("invalid hypothesis id must raise after retries")


if __name__ == "__main__":
    events = fixture_events()
    scenario = parse(SCENARIO_DATA)
    check_events(events)
    check_scenario_kinds()
    check_candidates(events, scenario)
    check_state(scenario, events)
    check_rank(scenario, events)
    check_citations()
    check_jev()
    check_verify(scenario, events)
    check_bias_guard(scenario, events)
    check_refutation_threshold()
    print("core: ok")
