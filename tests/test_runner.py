"""Self-checks for the one-command runner and the UI contract. Run: python tests/test_runner.py"""
import json
import re
import tempfile
from pathlib import Path

from datetime import datetime

from order.env import load_dotenv
from order.events import Event
from order.evaluate import shape_errors
from order.jev import JevError
from order.runner import RunError, list_scenarios, load, load_events, run_scenario, validate_result
from order.scenario import Candidate, Scenario
from order.verify import VerificationError

SCENARIO = {
    "id": "demo",
    "title": "Demo — quiet stall",
    "description": "A tiny window used by the runner tests.",
    "domain": "application",
    "domain_label": "Application / test",
    "sources": ["fixture"],
    "window": {"start": "2017-07-04T14:00:00", "end": "2017-07-04T14:10:00"},
    "obvious_explanation": "The backup job saturated the link.",
    "candidates": [
        {"id": "stall", "role": "true", "kinds": ["silent"], "description": "Requests stall silently."},
        {"id": "burst", "role": "distractor", "kinds": ["flow"], "description": "A backup burst saturates the link."},
        {"id": "other", "role": "alternative", "kinds": ["flow"], "description": "Ordinary traffic."},
    ],
    "evidence": ["s-1"],
    "noise": {"duplicates": 0.0, "skew_seconds": 0, "unrelated_incident": False, "background_kinds": ["flow"]},
}

EVENTS = [
    {"timestamp": "2017-07-04T14:00:00", "source": "fixture", "entity": "svc", "kind": "flow",
     "message": "background flow 1", "record_id": "f-1"},
    {"timestamp": "2017-07-04T14:01:00", "source": "fixture", "entity": "svc", "kind": "flow",
     "message": "background flow 2", "record_id": "f-2"},
    {"timestamp": "2017-07-04T14:02:00", "source": "fixture", "entity": "gateway", "kind": "silent",
     "message": "tls handshake stalled", "record_id": "s-1"},
    {"timestamp": "2017-07-04T14:03:00", "source": "fixture", "entity": "gateway", "kind": "silent",
     "message": "pool exhausted", "record_id": "s-2"},
    {"timestamp": "2017-07-04T14:04:00", "source": "fixture", "entity": "gateway", "kind": "silent",
     "message": "requests still queued", "record_id": "s-3"},
    {"timestamp": "2017-07-04T14:05:00", "source": "fixture", "entity": "svc", "kind": "flow",
     "message": "background flow 3", "record_id": "f-3"},
]


def workspace(tmp: Path) -> Path:
    (tmp / "scenarios" / "demo").mkdir(parents=True)
    (tmp / "scenarios" / "demo.json").write_text(json.dumps(SCENARIO), encoding="utf-8")
    (tmp / "scenarios" / "demo" / "events.jsonl").write_text(
        "\n".join(json.dumps(row) for row in EVENTS) + "\n", encoding="utf-8"
    )
    return tmp


def jev_transport(payload):
    criteria = payload["questions"]["best_explanation"]["criteria"]
    probabilities = {key: (0.9 if key == "stall" else 0.06 if key == "burst" else 0.0) for key in criteria}
    return 200, {
        "model": "test-jev",
        "answers": {
            "best_explanation": {"type": "choice", "choice": "stall", "confidence": 0.9, "probabilities": probabilities},
            "fits_anything": {"type": "noul", "noul": 0.8},
            "explains_all": {"type": "noul", "noul": 0.05},
        },
    }


def llm_transport(messages, *_):
    return json.dumps(
        {
            "hypothesis_id": "stall",
            "verdict": "confirmed",
            "confidence": 0.86,
            "rejected": ["burst"],
            "discriminator": None,
            "chain": [
                {"claim": "TLS handshakes stall before the burst ends.", "record_id": "s-1",
                 "effect_at": "2017-07-04T14:04:00"},
                # #78: a confirmation needs a second, distinct record; the queue follows the stall.
                {"claim": "Requests stay queued after the handshakes stall.", "record_id": "s-3",
                 "effect_at": "2017-07-04T14:04:00"},
            ],
        }
    )


def check_dotenv(tmp: Path):
    env_path = tmp / "vars.env"
    env_path.write_text(
        "# comment\nexport FOO=from-file\nBAR='quoted value'\nBAZ=\"also quoted\"\nbroken line\n", encoding="utf-8"
    )
    loaded = load_dotenv(env_path)
    import os

    assert loaded["FOO"] == "from-file" and os.environ["FOO"] == "from-file"
    assert os.environ["BAR"] == "quoted value" and os.environ["BAZ"] == "also quoted"
    assert "broken line" not in loaded


def check_live_and_replay(tmp: Path):
    root = workspace(tmp)
    cache = tmp / "cache"
    live = run_scenario(
        "demo",
        root=root,
        cache_dir=cache,
        options={"noise": True, "distractor": True},
        jev_transport=jev_transport,
        llm_transport=llm_transport,
    )
    assert validate_result(live) == []
    assert live["scenario"]["id"] == "demo"
    assert live["candidates"][0]["id"] == "stall", live["candidates"]
    assert live["verdict"]["confidence"] == 0.86
    assert live["citations"][0]["record_id"] == "s-1"
    # #74: the claimed effect time rides into the result, so evaluate can score precedence.
    assert live["citations"][0]["effect_at"] == "2017-07-04T14:04:00Z", live["citations"][0]
    assert live["events"]["s-1"]["kind"] == "silent"
    assert live["obvious"]["cause"] == "A backup burst saturates the link."
    assert any(row["noise"] for row in live["window"]), "background flow must be labelled noise"
    # `events` is the click-through map, not a copy of the window (#39): exactly the records
    # a citation, a supporting chip or a rejected alternative points at, all inside `window`.
    referenced = {c["record_id"] for c in live["citations"]}
    referenced |= {rid for c in live["candidates"] for rid in c["supporting_event_ids"]}
    referenced |= {rid for alt in live["verdict"]["alternatives"] for rid in alt["evidence_ids"]}
    assert set(live["events"]) == referenced, (set(live["events"]), referenced)
    assert referenced <= {row["record_id"] for row in live["window"]}

    replayed = run_scenario(
        "demo",
        root=root,
        cache_dir=cache,
        options={"noise": True, "distractor": True},
        offline=True,
    )
    assert replayed["verdict"]["root_cause"] == live["verdict"]["root_cause"]
    assert replayed["meta"]["offline"] is True
    assert replayed["citations"][0]["effect_at"] == live["citations"][0]["effect_at"]
    assert [c["id"] for c in replayed["candidates"]] == [c["id"] for c in live["candidates"]]

    # A missing cache is an explicit error, never an empty board.
    try:
        run_scenario("demo", root=root, cache_dir=tmp / "empty", options={"noise": True}, offline=True)
    except JevError as e:
        assert "offline" in str(e)
    else:
        raise AssertionError("offline with an empty cache must raise")


def check_options(tmp: Path):
    root = workspace(tmp)
    cache = tmp / "cache"
    run_scenario(
        "demo", root=root, cache_dir=cache, options={"noise": True, "distractor": True},
        jev_transport=jev_transport, llm_transport=llm_transport,
    )
    no_distractor = run_scenario(
        "demo", root=root, cache_dir=cache, offline=True,
        options={"noise": True, "distractor": False},
    )
    assert no_distractor["obvious"] is None
    assert all(c["role"] != "distractor" for c in no_distractor["candidates"])
    assert no_distractor["candidates"][0]["rank"] == 1

    noisy = run_scenario(
        "demo", root=root, cache_dir=cache, offline=True,
        options={"noise": True, "distractor": True, "source": "fixture"},
    )
    assert all(event["source"] == "fixture" for event in noisy["window"])

    broke = run_scenario(
        "demo", root=root, cache_dir=cache, offline=True,
        options={"noise": True, "breakCitation": True},
    )
    assert broke["citations"][-1]["record_id"] == "evt-missing-0000"
    assert validate_result(broke) == [], "a broken citation is still a valid contract shape"
    assert "evt-missing-0000" not in broke["events"], "the UI shows this as a visible error"

    noise_off = run_scenario(
        "demo", root=root, cache_dir=cache, offline=True,
        options={"noise": False, "distractor": True},
    )
    assert all(not event["noise"] for event in noise_off["window"])


PROMO_SCENARIO = {
    "id": "promo",
    "title": "Promo — rare signal vs generic cause",
    "sources": ["fixture"],
    "window": {"start": "2017-07-04T14:00:00", "end": "2017-07-04T14:10:00"},
    "obvious_explanation": "Normal traffic volume did it.",
    "candidates": [
        {"id": "rare", "role": "true", "kinds": ["rare"], "description": "A rare fault."},
        {"id": "generic", "role": "distractor", "kinds": ["flow"], "description": "Ordinary traffic."},
    ],
    "evidence": ["r-1"],
    # routine flow lines are background here, so the rare fault has no other failing kind to cite
    "noise": {"background_kinds": ["flow"]},
}

# 7 routine events + 2 rare ones: the generic cause scores higher, the rare one must still win.
PROMO_EVENTS = [
    {"timestamp": f"2017-07-04T14:0{i}:00", "source": "fixture", "entity": "svc", "kind": "flow",
     "message": f"routine flow {i}", "record_id": f"f-{i}"}
    for i in range(7)
] + [
    {"timestamp": "2017-07-04T14:07:00", "source": "fixture", "entity": "gateway", "kind": "rare",
     "message": "unexpected state change", "record_id": "r-1"},
    {"timestamp": "2017-07-04T14:08:00", "source": "fixture", "entity": "gateway", "kind": "rare",
     "message": "state change repeated", "record_id": "r-2"},
]


def promo_jev_transport(payload):
    criteria = payload["questions"]["best_explanation"]["criteria"]
    probabilities = {key: (0.21 if key == "rare" else 0.79) for key in criteria}
    return 200, {
        "model": "test-jev",
        "answers": {
            "best_explanation": {"type": "choice", "choice": "generic", "confidence": 0.79, "probabilities": probabilities},
            "fits_anything": {"type": "noul", "noul": 0.7},
            "explains_all": {"type": "noul", "noul": 0.9},
        },
    }


def promo_llm_transport(messages, *_):
    return json.dumps(
        {
            "hypothesis_id": "rare",
            "verdict": "confirmed",
            "confidence": 0.8,
            "rejected": ["generic"],
            "discriminator": None,
            "chain": [
                {"claim": "The state change precedes the stall.", "record_id": "r-1",
                 "effect_at": "2017-07-04T14:08:00"},
                {"claim": "The state change repeats a minute later.", "record_id": "r-2"},
            ],
        }
    )


def check_too_easy(tmp: Path):
    root = tmp / "promo-root"
    (root / "scenarios" / "promo").mkdir(parents=True)
    (root / "scenarios" / "promo.json").write_text(json.dumps(PROMO_SCENARIO), encoding="utf-8")
    (root / "scenarios" / "promo" / "events.jsonl").write_text(
        "\n".join(json.dumps(row) for row in PROMO_EVENTS) + "\n", encoding="utf-8"
    )
    result = run_scenario(
        "promo", root=root, cache_dir=tmp / "promo-cache",
        options={"noise": False},
        jev_transport=promo_jev_transport, llm_transport=promo_llm_transport,
    )
    by_id = {c["id"]: c for c in result["candidates"]}
    assert by_id["generic"]["score"] > by_id["rare"]["score"], by_id
    assert result["candidates"][0]["id"] == "rare", "the too-easy rule must lift the rare candidate"
    assert result["too_easy"]["rare_id"] == "rare"
    assert result["too_easy"]["generic_explains_all"] == 0.9

    quiet = run_scenario(
        "promo", root=root, cache_dir=tmp / "promo-cache", offline=True, options={"noise": False}
    )
    assert quiet["too_easy"] is not None, "the replay must reproduce the promoted order"


def check_scenario_list(tmp: Path):
    root = workspace(tmp)
    cards = list_scenarios(root)
    assert [card["id"] for card in cards] == ["demo"], cards
    assert cards[0]["domain_label"] == "Application / test"


def check_missing_scenario(tmp: Path):
    try:
        run_scenario("nope", root=tmp, cache_dir=tmp / "cache", offline=True)
    except RunError as e:
        assert "not found" in str(e)
    else:
        raise AssertionError("an unknown scenario must raise RunError")


def check_broken_row(tmp: Path):
    root = workspace(tmp)
    path = root / "scenarios" / "demo" / "events.jsonl"
    rows = [json.dumps(EVENTS[0]), "{not json", json.dumps(EVENTS[2])]
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    try:
        run_scenario("demo", root=root, cache_dir=tmp / "broken-cache", offline=True)
    except RunError as e:
        assert "1 row(s) skipped" in str(e) and "line 2" in str(e), str(e)
    else:
        raise AssertionError("a malformed row in a scenario's events must fail the run, not shrink it")


def check_contract_mirror():
    result = {
        "scenario": {"id": "x", "window": {"start": "a", "end": "b"}},
        "scenario.id": "x",
        "candidates": [{"cause": "c", "p_jev": 0.5, "score": 1.0}],
        "verdict": {"root_cause": "c", "citations": [{"record_id": "r", "claim": "c"}]},
        "events": {},
        "window": [],
        "options": {"noise": True, "distractor": True},
    }
    assert validate_result(result) == []
    broken = dict(result, candidates=[{"cause": "c"}])
    errors = validate_result(broken)
    assert any("p_jev" in error for error in errors) and any("score" in error for error in errors)
    # A malformed value must be named by the mirror, not silently accepted (issue #38).
    # A *missing* options object stays legal: the UI defaults it (normalizeResult), and
    # recorded results that predate the field must keep passing (check_contract_files).
    malformed = dict(result, options={"noise": "yes", "distractor": True})
    assert any("options.noise" in error for error in validate_result(malformed))
    missing = {k: v for k, v in result.items() if k != "options"}
    assert validate_result(missing) == []


def check_contract_files():
    """#36: one contract, one port — every recorded result passes both, and a removed field is named."""
    files = sorted(Path("ui/fixtures").glob("*.json")) + sorted(
        Path("docs/demo/artifacts").rglob("*.json")
    )
    checked = 0
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or "candidates" not in data:
            continue  # ui/fixtures/index.json is the scenario list, not a result
        errors = validate_result(data)
        assert errors == shape_errors(data) == [], f"{path}: {errors}"
        checked += 1
    assert checked >= 4, f"only {checked} result files were checked"

    # The two ports already disagreed on strictness; now the second one is the first one.
    data = json.loads((Path("ui/fixtures") / "tuesday-ssh-patator.json").read_text(encoding="utf-8"))
    broken = json.loads(json.dumps(data))
    del broken["candidates"][0]["score"]
    assert shape_errors(broken) == validate_result(broken) != []
    assert validate_result(broken)[0] == "candidates[].score: every candidate needs a numeric score", (
        validate_result(broken)
    )


    # The JS table is the authority. #38 added three `options` checks, so compare the label sets
    # directly instead of hoping both sides move together in the same commit.
    js = set(re.findall(r'\["([^"]+)",', (Path("ui/adapters") / "contract.js").read_text(encoding="utf-8")))
    broken_docs = (
        {},
        {
            "scenario": {}, "candidates": [{"cause": 1, "p_jev": "x", "score": None}],
            "verdict": {}, "events": 1, "window": 1,
            "options": {"noise": "x", "distractor": 1},
        },
        {"options": "x"},
        # #44 added the noul checks; a malformed value must be named by both ports.
        {"noul": "x"},
        {"noul": {"fits_anything": "x"}},
        {"noul": {"explains_all": "x"}},
    )
    py = {e.split(": ", 1)[0] for doc in broken_docs for e in validate_result(doc)}
    assert py == js, f"only in contract.js: {sorted(js - py)}; only in Python: {sorted(py - js)}"


def check_locked_distractor(tmp: Path):
    # #78: when Jev says the obvious story leaves events unexplained, no answer may confirm it.
    # `burst` and `stall` have disjoint kinds, so the discriminator test alone would accept this
    # answer; the lock comes from `explains_all: 0.05` in `jev_transport`, not from the claim.
    root = workspace(tmp / "locked")

    def confirms_the_obvious_story(messages, *_):
        return json.dumps(
            {
                "hypothesis_id": "burst",
                "verdict": "confirmed",
                "confidence": 0.8,
                "rejected": ["stall"],
                "discriminator": "f-1",
                "chain": [
                    {"claim": "Flows start before the stall.", "record_id": "f-1",
                     "effect_at": "2017-07-04T14:02:00"},
                    {"claim": "Flows continue after it.", "record_id": "f-3",
                     "effect_at": "2017-07-04T14:05:00"},
                ],
            }
        )

    # #79: a confirmation the lock forbids is a "no confirmed cause" verdict, not a crash.
    result = run_scenario(
        "demo",
        root=root,
        cache_dir=tmp / "locked-cache",
        options={"noise": False, "distractor": True},
        jev_transport=jev_transport,
        llm_transport=confirms_the_obvious_story,
    )
    assert result["verdict"]["status"] == "rejected", result["verdict"]["status"]
    assert result["verdict"]["root_cause"].startswith("No confirmed cause"), result["verdict"]["root_cause"]


def check_no_evidence(tmp: Path):
    """#80: a pool whose evidence is nowhere in the window is refused without a reasoning call."""
    started = datetime(2017, 7, 4, 14, 0)
    events = [
        Event(started, "fixture", "svc", "flow", "background flow", "f-1"),
        Event(started.replace(minute=5), "fixture", "svc", "flow", "background flow", "f-2"),
    ]
    scenario = Scenario(
        id="blank",
        title="blank",
        sources=("fixture",),
        start=events[0].timestamp,
        end=events[-1].timestamp,
        obvious_explanation="The backup job saturated the link.",
        candidates=(
            Candidate("memory", "The heap filled up.", "true", ("gc_pause",)),
            Candidate("lease", "A lease expired.", "distractor", ("lease_expiry",)),
        ),
        evidence=("f-1",),
    )

    def never_called(*_):
        raise AssertionError("no reasoning call may happen when no candidate has evidence")

    def flat_jev(payload):
        criteria = payload["questions"]["best_explanation"]["criteria"]
        share = 1.0 / len(criteria)
        return 200, {
            "model": "test-jev",
            "answers": {
                "best_explanation": {
                    "type": "choice", "choice": next(iter(criteria)),
                    "confidence": share, "probabilities": {key: share for key in criteria},
                },
                "fits_anything": {"type": "noul", "noul": 0.5},
                "explains_all": {"type": "noul", "noul": 0.5},
            },
        }

    result = run_scenario(
        scenario,
        events=events,
        cache_dir=tmp / "evidence-cache",
        jev_transport=flat_jev,
        llm_transport=never_called,
    )
    verdict = result["verdict"]
    assert verdict["status"] == "rejected", verdict["status"]
    assert "none of the candidates has a record" in verdict["root_cause"], verdict["root_cause"]
    assert "No model was asked" in verdict["reasoning"], verdict["reasoning"]
    assert verdict["citations"] == [], verdict["citations"]
    assert validate_result(result) == [], validate_result(result)


def check_shipped_scenarios_have_events():
    """#75: every shipped scenario loads its committed timeline, so a fresh clone needs no fetch."""
    for card in list_scenarios():
        scenario = load(card["id"])
        events = load_events(scenario, offline=True)
        assert events, f"{card['id']}: no committed events and no raw day in a fresh clone"


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        check_dotenv(tmp)
        check_contract_mirror()
        check_contract_files()
        with tempfile.TemporaryDirectory() as inner:
            check_live_and_replay(Path(inner))
        with tempfile.TemporaryDirectory() as inner:
            check_options(Path(inner))
        with tempfile.TemporaryDirectory() as inner:
            check_scenario_list(Path(inner))
        with tempfile.TemporaryDirectory() as inner:
            check_too_easy(Path(inner))
        with tempfile.TemporaryDirectory() as inner:
            check_locked_distractor(Path(inner))
        with tempfile.TemporaryDirectory() as inner:
            check_no_evidence(Path(inner))
        check_missing_scenario(tmp)
        with tempfile.TemporaryDirectory() as inner:
            check_broken_row(Path(inner))
    check_shipped_scenarios_have_events()
    print("runner: ok")
