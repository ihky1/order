"""Self-check for the evaluator. Run: uv run python tests/test_evaluate.py"""
import copy

from order.evaluate import aggregate, candidate_score, evaluate_result


def result_a() -> dict:
    """Truth marked with role "true"; distractor has the higher Jev probability."""
    return {
        "scenario": {
            "id": "synthetic-a",
            "window": {"start": "2026-01-01T10:00:00", "end": "2026-01-01T11:00:00"},
        },
        "weights": {"lambda": 0.35, "mu": 0.6},
        "obvious": {"cause": "The obvious story", "verdict": "rejected"},
        "candidates": [
            {"id": "t", "role": "true", "cause": "The real cause",
             "p_jev": 0.9, "rarity": 0.8, "genericness": 0.1},
            {"id": "d", "role": "distractor", "cause": "The obvious story",
             "p_jev": 0.95, "rarity": 0.1, "genericness": 0.9},
        ],
        "verdict": {
            "root_cause": "The real cause, with detail",
            "citations": [
                {"claim": "c1", "record_id": "e1"},
                {"claim": "c2", "record_id": "missing"},
            ],
        },
        "events": {"e1": {"record_id": "e1"}},
        "window": [],
        "meta": {"runtime_ms": 100},
    }


def result_b() -> dict:
    """No role "true": truth comes from the fixture map (checkout-cache -> c1),
    and the pipeline answers with the obvious cause instead of the truth."""
    data = copy.deepcopy(result_a())
    data["scenario"]["id"] = "checkout-cache"
    truth, distractor = data["candidates"]
    truth["id"] = "c1"
    truth.pop("role")
    truth["p_jev"] = 0.2
    distractor["id"] = "c2"
    distractor["p_jev"] = 0.99
    data["verdict"]["root_cause"] = "The obvious story"
    data["verdict"]["citations"] = [{"claim": "x", "record_id": "nope"}]
    data["meta"]["runtime_ms"] = 300
    return data


def check_window_a():
    w = evaluate_result(result_a(), name="synthetic-a")
    assert w.top1 is True and w.top3 is True, w
    assert w.distractor_below is True, w
    assert w.obvious_rejected is True, w
    assert (w.citations_valid, w.citations_total) == (1, 2), w
    assert w.runtime_ms == 100, w
    assert w.truth_p == 0.9, w


def check_window_b_distractor_wins():
    w = evaluate_result(result_b(), name="checkout-cache")
    assert w.top1 is False, w
    assert w.top3 is True, w
    assert w.distractor_below is False, w
    assert w.obvious_rejected is False, w
    assert (w.citations_valid, w.citations_total) == (0, 1), w
    assert w.runtime_ms == 300, w
    assert w.truth_p == 0.2, w


def check_aggregate():
    agg = aggregate([evaluate_result(result_a()), evaluate_result(result_b())])
    assert agg.windows == 2
    assert (agg.top1_hits, agg.top1_total) == (1, 2), agg
    assert (agg.top3_hits, agg.top3_total) == (2, 2), agg
    assert (agg.distractor_hits, agg.distractor_total) == (1, 2), agg
    assert (agg.obvious_rejections, agg.obvious_total) == (1, 2), agg
    assert (agg.citations_valid, agg.citations_total) == (1, 3), agg
    assert agg.runtime_ms == 200, agg


def check_metric_excluded_when_not_applicable():
    data = copy.deepcopy(result_a())
    data.pop("obvious")
    w = evaluate_result(data)
    assert w.obvious_rejected is None, w
    agg = aggregate([w])
    assert (agg.obvious_rejections, agg.obvious_total) == (0, 0), agg


def check_deterministic():
    assert evaluate_result(result_a()) == evaluate_result(result_a())
    assert evaluate_result(result_b()) == evaluate_result(result_b())


def check_score_precedence():
    assert candidate_score({"id": "x", "p_jev": 0.5, "score": -1.5}, {}) == -1.5
    computed = candidate_score({"id": "x", "p_jev": 0.5, "rarity": 0.5, "genericness": 0.5}, {})
    import math

    assert math.isclose(computed, math.log(0.5) + 0.3 * 0.5 - 1.0 * 0.5), computed
    assert candidate_score({"id": "x", "p_jev": 0.5, "refuted": "ends too early"}, {}) < computed - 4.0


if __name__ == "__main__":
    check_window_a()
    check_window_b_distractor_wins()
    check_aggregate()
    check_metric_excluded_when_not_applicable()
    check_deterministic()
    check_score_precedence()
    print("evaluate: ok")
