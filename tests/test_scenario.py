"""Self-check for the scenario schema. Run: uv run python tests/test_scenario.py"""
import copy
import json
from pathlib import Path

from order.scenario import ScenarioError, load, parse

EXAMPLE = Path(__file__).resolve().parents[1] / "scenarios" / "_example.json"
BASE = json.loads(EXAMPLE.read_text(encoding="utf-8"))


def rejects(mutate):
    data = copy.deepcopy(BASE)
    mutate(data)
    try:
        parse(data)
    except ScenarioError:
        return
    raise AssertionError(f"expected ScenarioError, got a valid scenario for {mutation_name(mutate)}")


def mutation_name(fn):
    return fn.__name__


def check_accepted():
    s = load(EXAMPLE)
    assert s.true_candidate.id == "ssh_patator", s.true_candidate
    assert [c.role for c in s.candidates].count("distractor") == 1
    assert s.start < s.end


def check_rejections():
    rejects(lambda d: d.pop("window"))
    rejects(lambda d: d["window"].update(end="2017-07-04T13:00:00"))
    rejects(lambda d: d["candidates"].append({"id": "x", "role": "true", "description": "dup"}))
    rejects(lambda d: d["candidates"][0].pop("kinds"))
    rejects(lambda d: d["candidates"][0].update(kinds=[]))
    rejects(lambda d: d["candidates"][0].update(kinds=None))
    rejects(lambda d: d["candidates"][0].update(kinds="auth_failure"))
    rejects(lambda d: d.update(candidates=[c for c in d["candidates"] if c["role"] != "distractor"]))
    rejects(lambda d: d.update(candidates=[dict(c, role="nonsense") for c in d["candidates"]]))
    rejects(lambda d: d.update(evidence=[]))
    rejects(lambda d: d.update(noise={"duplicates": 2}))
    rejects(lambda d: d.update(window={"start": "not-a-date", "end": "2017-07-04T15:20:00"}))


def check_aware_window():
    """#41: an offset in a window is refused at parse time, with the field named."""
    data = copy.deepcopy(BASE)
    data["window"]["start"] = "2017-07-04T14:00:00Z"
    try:
        parse(data)
    except ScenarioError as e:
        assert "window.start" in str(e) and "naive" in str(e), str(e)
    else:
        raise AssertionError("a 'Z' window must not reach timeline(), where it is a TypeError")
    rejects(lambda d: d["window"].update(end="2017-07-04T15:20:00+03:00"))


def check_honest_no_cause_without_truth():
    data = copy.deepcopy(BASE)
    data["honest_no_cause"] = True
    data["candidates"] = [c for c in data["candidates"] if c["role"] != "true"]
    scenario = parse(data)
    assert scenario.honest_no_cause is True and scenario.true_candidate is None, scenario
    marked = parse({**copy.deepcopy(BASE), "honest_no_cause": True})
    assert marked.true_candidate is not None, "one truth stays legal on a marked window"

    rejects(lambda d: d.update(candidates=[c for c in d["candidates"] if c["role"] != "true"]))


if __name__ == "__main__":
    check_accepted()
    check_rejections()
    check_aware_window()
    check_honest_no_cause_without_truth()
    print("scenario schema: ok")
