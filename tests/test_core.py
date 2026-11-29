"""Self-checks for the core. Run: uv run python tests/test_core.py"""
import json
import os
import socket
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from datetime import datetime, timedelta
from pathlib import Path

from order.candidates import generate, pool
from order.citations import Claim, parse_chain, validate_chain
from order.events import Event, MissingEvidence, resolve, timeline
from order.jev import DEFAULT_BASE_URL, JevClient, JevError, build_questions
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
    # #45: the budget is a real cap, so a window over it must still say so.
    assert render(scenario, events, scenario.evidence, budget=10)["over_budget"] is True
    text = "\n".join(out["state"]["events"])
    assert "tls handshake stalled #0" in text and "burst event 0" in text
    numbers = [line.split("]")[0].lstrip("[") for line in out["state"]["events"]]
    assert all(n in out["id_map"] for n in numbers), "every line must be citable by its bracket"
    assert {"silent-0", "burst-0"} <= set(out["id_map"].values())
    assert out["state"]["event_counts"]["burst"] == 100

    # #26: 1,200 routine events and 3 rare ones — the rare kind must not survive only as a count.
    routine = [
        Event(START + timedelta(seconds=i), "fixture", "svc", "flow", f"routine event {i}", f"routine-{i}")
        for i in range(1200)
    ]
    rare = [
        Event(START + timedelta(seconds=600 + i), "fixture", "web", "sqli", f"rare event {i}", f"rare-{i}")
        for i in range(3)
    ]
    mixed = render(scenario, routine + rare)
    lines = mixed["state"]["events"]
    assert all(any(f"rare event {j}" in line for line in lines) for j in range(3)), lines
    assert sum("routine event" in line for line in lines) >= 50, "the routine mass must survive too"

    # A window where the even slice already covers every kind must stay byte-identical: the
    # recorded Jev answers are keyed by this state, so remixing them would break every replay.
    covered = render(scenario, events, scenario.evidence)
    window = timeline(events, scenario.start, scenario.end)
    position = {e.record_id: i for i, e in enumerate(window)}
    keep = {position[r] for r in scenario.evidence}
    rest = [i for i in range(len(window)) if i not in keep]
    step = max(1, -(-len(rest) // (60 - len(keep))))
    keep.update(rest[::step][: 60 - len(keep)])
    assert covered["state"]["events"] == [f"[{i + 1}] {window[i].timestamp:%H:%M:%S} [{window[i].source}] "
                                          f"{window[i].entity}: {window[i].message}" for i in sorted(keep)]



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
    # #47: a claimed effect a second before the line that reports it is not an anachronism.
    just_before = [Claim("boom", "r-1", START - timedelta(seconds=1))]
    assert validate_chain(just_before, events) == []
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
        criteria = payload["questions"]["best_explanation"]["criteria"]
        return 200, {
            "model": "jev-latest",
            "answers": {
                "best_explanation": {
                    "type": "choice",
                    "choice": "hidden",
                    "confidence": 0.6,
                    "probabilities": {key: 1 / len(criteria) for key in criteria},
                },
                "fits_anything": {"type": "noul", "noul": 0.9},
                "explains_all": {"type": "noul", "noul": 0.1},
            },
            "usage": {},
        }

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


def check_jev_base_url():
    saved = os.environ.get("JEV_BASE_URL")
    try:
        os.environ["JEV_BASE_URL"] = "http://127.0.0.1:1"
        assert JevClient().base_url == "http://127.0.0.1:1", "the documented env override must win over the default"
        assert JevClient(base_url="http://localhost:9").base_url == "http://localhost:9", "an explicit argument beats env"
    finally:
        if saved is None:
            os.environ.pop("JEV_BASE_URL", None)
        else:
            os.environ["JEV_BASE_URL"] = saved
    assert JevClient().base_url == DEFAULT_BASE_URL, "without the env var the default applies"


def _answer(hypothesis_id="hidden", record_id="silent-0", discriminator=None, verdict="confirmed"):
    return json.dumps({
        "hypothesis_id": hypothesis_id,
        "verdict": verdict,
        "confidence": 0.8,
        "rejected": ["obvious"],
        "discriminator": discriminator,
        "chain": [
            {"claim": "Silence precedes the burst", "record_id": record_id,
             "effect_at": "2017-07-04T14:06:00"},
            # #76: one effect outside the cause's own kind; a chain of only `silent` is refused.
            {"claim": "Flows continued through the stall", "record_id": "flow-0",
             "effect_at": "2017-07-04T14:06:00"},
        ],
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

    # #78: once Jev says the obvious story leaves the window unexplained, confirming it asserts a
    # cause with no account of what happened. The kind test alone accepts this very answer above.
    # #79: with nothing left to confirm, the answer is a rejection, not a crash - so a caller can
    # publish "no confirmed cause" instead of hiding a blocked confirmation behind an error.
    blocked = verify(
        scenario, ranked, events,
        LLMClient(transport=lambda *a: _answer(hypothesis_id="other", discriminator="flow-0")),
        locked=("other",),
    )
    assert blocked.verdict == "rejected", blocked.verdict
    assert blocked.hypothesis_id == "other" and blocked.claims == (), blocked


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
    assert ok.hypothesis_id == "hidden" and ok.explained and len(ok.claims) == 2

    # #76: a confirmation citing only the cause's own kind is circular and is refused, while the
    # same answer with one effect line of another kind (above) is accepted.
    own_only = json.loads(_answer())
    own_only["chain"] = own_only["chain"][:1] + [
        {"claim": "The stall repeated on the next request.", "record_id": "silent-1",
         "effect_at": "2017-07-04T14:30:00"},
    ]
    try:
        verify(
            scenario, ranked, events,
            LLMClient(transport=lambda *a: json.dumps(own_only)), candidates_to_try=1,
        )
    except VerificationError as e:
        assert "own kinds" in str(e) and "silent" in str(e) and "flow" in str(e), str(e)
    else:
        raise AssertionError("a chain of only the candidate's own kinds must be refused")

    # #78: a confirmation with one cited record is refused before any kind check; it is not a chain.
    one_claim = json.loads(_answer())
    one_claim["chain"] = one_claim["chain"][:1]
    try:
        verify(
            scenario, ranked, events,
            LLMClient(transport=lambda *a: json.dumps(one_claim)), candidates_to_try=1,
        )
    except VerificationError as e:
        assert "at least two" in str(e), str(e)
    else:
        raise AssertionError("a one-record confirmation must be refused: it shows no consequence")

    # The reasoner cites the bracketed timeline number; it must come back as a real record id.
    id_map = render(scenario, events, scenario.evidence)["id_map"]
    number = next(n for n, rid in id_map.items() if rid == "silent-0")
    translated = verify(scenario, ranked, events, LLMClient(transport=lambda *a: _answer(record_id=number)))
    assert translated.claims[0].record_id == "silent-0", translated.claims[0]

    replies = [_answer(record_id="ghost"), _answer()]
    retried = verify(scenario, ranked, events, LLMClient(transport=lambda *a: replies.pop(0)))
    assert retried.explained

    # #34: the window is 200 events but only 60 lines are rendered. A number that exists in the
    # window yet was never shown must be rejected — it is not a citation, it is a guess.
    shown = set(id_map)
    assert shown == {line.split("]")[0].lstrip("[") for line in render(scenario, events, scenario.evidence)["state"]["events"]}
    unshown = next(str(i) for i in range(1, len(events) + 1) if str(i) not in shown)
    repair = [_answer(record_id=unshown), _answer(record_id=number)]
    repaired = verify(scenario, ranked, events, LLMClient(transport=lambda *a: repair.pop(0)))
    assert repaired.claims[0].record_id == "silent-0", "the repair attempt must be answered, not skipped"
    try:
        verify(
            scenario, ranked, events,
            LLMClient(transport=lambda *a: _answer(record_id=unshown)), candidates_to_try=1,
        )
    except VerificationError as e:
        assert unshown in str(e) and "not one of" in str(e), str(e)
    else:
        raise AssertionError("a citation of an unshown line must be rejected")

    try:
        verify(scenario, ranked, events, LLMClient(transport=lambda *a: _answer(hypothesis_id="nope")))
    except VerificationError as e:
        assert "hypothesis_id" in str(e)
    else:
        raise AssertionError("invalid hypothesis id must raise after retries")

    # #32: a rejection is not a dead end — the next candidate gets its own call.
    stages = [_answer(hypothesis_id="hidden", verdict="rejected"), _answer(hypothesis_id="other")]
    second = verify(scenario, ranked, events, LLMClient(transport=lambda *a: stages.pop(0)))
    assert second.hypothesis_id == "other" and second.explained, second

    # A rejection is not an override: the guard only applies to confirmations (#32).
    non_top = verify(
        scenario, ranked, events,
        LLMClient(transport=lambda *a: _answer(hypothesis_id="other", verdict="rejected")),
    )
    assert non_top.verdict == "rejected" and non_top.hypothesis_id == "other"

    # Both rejected: return the best-ranked rejection with its reason instead of raising.
    rejected = verify(
        scenario, ranked, events,
        LLMClient(transport=lambda *a: _answer(hypothesis_id="hidden", verdict="rejected")),
    )
    assert rejected.verdict == "rejected" and rejected.hypothesis_id == "hidden"
    assert rejected.claims, "a rejection still carries the chain that falsified it"


def _serve(body: bytes, status: int = 200):
    """A throwaway local endpoint, so a transport test never touches the network."""
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_response(status)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    # #46: the accept loop may not be scheduling yet, and Windows AV/firewall sometimes aborts
    # the first loopback connection. Wait for a real accept here; `_retry_abort` covers the abort.
    for _ in range(200):
        try:
            socket.create_connection(("127.0.0.1", server.server_port), timeout=0.1).close()
            break
        except OSError:
            time.sleep(0.01)
    return server


def _retry_abort(call):
    """#46: retry once the loopback abort Windows AV/firewall injects into the first connection.

    Only that abort is retried; a real regression still fails on the first attempt.
    """
    try:
        return call()
    except (JevError, VerificationError) as e:
        text = str(e).lower()
        if not any(mark in text for mark in ("10053", "10054", "connection abort", "connection reset")):
            raise
        return call()


def check_transports():
    # #25: a bad body is an explicit JevError, is never cached, and never looks like "no cause".
    with tempfile.TemporaryDirectory() as tmp:
        def garbage(payload):
            return 200, {"model": "jev-latest"}
        try:
            JevClient(api_key="k", cache_dir=tmp, transport=garbage).system_one({"s": 1}, {})
        except JevError as e:
            assert "answers" in str(e) or "best_explanation" in str(e), str(e)
        else:
            raise AssertionError("an answer without probabilities must raise")
        assert list(Path(tmp).glob("*.json")) == [], "a rejected body must not be cached"

        # A gateway page with status 200.
        server = _serve(b"<html>gateway</html>")
        try:
            client = JevClient(api_key="k", base_url=f"http://127.0.0.1:{server.server_port}",
                               cache_dir=Path(tmp) / "x", timeout=2)
            _retry_abort(lambda: client.system_one({"s": 1}, {}))
        except JevError as e:
            assert "non-JSON" in str(e), str(e)
        else:
            raise AssertionError("non-JSON with status 200 must raise JevError")
        finally:
            server.shutdown()
            server.server_close()

        # A 500 from the API.
        server = _serve(b'{"detail": "boom"}', status=500)
        try:
            client = JevClient(api_key="k", base_url=f"http://127.0.0.1:{server.server_port}",
                               cache_dir=Path(tmp) / "y", timeout=2)
            _retry_abort(lambda: client.system_one({"s": 1}, {}))
        except JevError as e:
            assert "HTTP 500" in str(e), str(e)
        else:
            raise AssertionError("a 500 must raise JevError")
        finally:
            server.shutdown()
            server.server_close()

        # Network down: the module's error, not a raw URLError.
        try:
            JevClient(api_key="k", base_url="http://127.0.0.1:1", cache_dir=Path(tmp) / "z",
                      timeout=1).system_one({"s": 1}, {})
        except JevError as e:
            assert "unreachable" in str(e), str(e)
        else:
            raise AssertionError("a dead port must raise JevError")

    # Same for System 2: a gateway page is a VerificationError, and chat is retried inside verify.
    server = _serve(b"<html>gateway</html>")
    try:
        llm = LLMClient(base_url=f"http://127.0.0.1:{server.server_port}", api_key="k", model="m", timeout=2)
        try:
            _retry_abort(lambda: llm.chat([{"role": "user", "content": "hi"}]))
        except VerificationError as e:
            assert "non-JSON" in str(e), str(e)
        else:
            raise AssertionError("non-JSON chat must raise VerificationError")
    finally:
        server.shutdown()
        server.server_close()


def check_llm_cache():
    """#42: a poisoned System 2 cache entry is a miss online and a named error offline."""
    with tempfile.TemporaryDirectory() as tmp:
        calls = []

        def transport(*_args):
            calls.append(1)
            return _answer()

        client = LLMClient(transport=transport, cache_dir=tmp)
        first = client.chat([{"role": "user", "content": "hi"}])
        assert first == _answer() and len(calls) == 1
        path = next(Path(tmp).glob("*.json"))
        assert json.loads(path.read_text(encoding="utf-8"))["content"] == _answer()
        assert not list(Path(tmp).glob("*.part")), "no temp file may survive a completed write"

        # Half a file on disk: online it must be a miss (fetch + rewrite), not a KeyError.
        path.write_text('{"model": "m", "con', encoding="utf-8")
        second = client.chat([{"role": "user", "content": "hi"}])
        assert second == _answer() and len(calls) == 2, "a corrupt entry must be a miss online"
        assert json.loads(path.read_text(encoding="utf-8"))["content"] == _answer(), "the miss must rewrite it"

        # Offline nothing can replace it: the error names the file instead of escaping raw.
        path.write_text("not json at all", encoding="utf-8")
        offline = LLMClient(transport=transport, cache_dir=tmp, offline=True)
        try:
            offline.chat([{"role": "user", "content": "hi"}])
        except VerificationError as e:
            assert path.name in str(e) and "unreadable" in str(e), str(e)
        else:
            raise AssertionError("a corrupt cache entry offline must raise VerificationError")
        assert len(calls) == 2, "offline must not call the transport"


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
    check_jev_base_url()
    check_verify(scenario, events)
    check_bias_guard(scenario, events)
    check_refutation_threshold()
    check_transports()
    check_llm_cache()
    print("core: ok")
