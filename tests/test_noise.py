"""Self-checks for deterministic noise. Run: uv run python tests/test_noise.py"""
from datetime import datetime, timedelta

from order.events import Event, timeline
from order.noise import UNRELATED_KIND, make_noisy

START = datetime(2017, 7, 4, 14, 0)


def clean() -> list[Event]:
    events = [
        Event(START + timedelta(seconds=10 * i), "cicids", "h1", "flow", f"flow {i}", f"f-{i}")
        for i in range(20)
    ]
    events += [
        Event(START + timedelta(minutes=5, seconds=i), "app", "h2", "silent", f"stall {i}", f"s-{i}")
        for i in range(5)
    ]
    return events


def check_off_is_clean():
    events = clean()
    assert make_noisy(events) == timeline(events)
    assert make_noisy(events, duplicates=0, skew_seconds=0, unrelated_incident=False) == tuple(sorted(
        events, key=lambda e: (e.timestamp, e.record_id)
    ))


def check_deterministic():
    a = make_noisy(clean(), seed=7, duplicates=0.3, skew_seconds=30, unrelated_incident=True)
    b = make_noisy(clean(), seed=7, duplicates=0.3, skew_seconds=30, unrelated_incident=True)
    c = make_noisy(clean(), seed=8, duplicates=0.3, skew_seconds=30, unrelated_incident=True)
    assert a == b, "same seed must give the same output"
    assert a != c, "a different seed must change something"


def check_duplicates():
    noisy = make_noisy(clean(), seed=1, duplicates=1.0)
    ids = [e.record_id for e in noisy]
    assert len(ids) == len(set(ids)), "duplicated records still need unique ids"
    assert len(noisy) == 50, len(noisy)
    assert {"f-0", "f-0~dup0"} <= set(ids)


def check_skew_is_one_source():
    events = clean()
    noisy = make_noisy(events, seed=3, skew_seconds=45)
    moved = {
        e.record_id for e in noisy
        if e.timestamp != next(x.timestamp for x in events if x.record_id == e.record_id)
    }
    sources = {next(x.source for x in events if x.record_id == r) for r in moved}
    assert len(sources) == 1, f"exactly one clock should be off, got {sources}"
    assert moved, "a non-zero skew must move something"


def check_unrelated_incident():
    events = clean()
    noisy = make_noisy(events, seed=0, unrelated_incident=True)
    extra = [e for e in noisy if e.kind == UNRELATED_KIND]
    assert len(extra) == 8
    assert {e.source for e in extra} == {"unrelated"}
    assert UNRELATED_KIND not in {e.kind for e in events}, "the incident must be a new kind"
    assert len(noisy) == len(events) + 8


if __name__ == "__main__":
    check_off_is_clean()
    check_deterministic()
    check_duplicates()
    check_skew_is_one_source()
    check_unrelated_incident()
    print("noise: ok")
