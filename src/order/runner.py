"""End-to-end pipeline and the one JSON object every lane agrees on (issue #21).

    python -m order run --scenario tuesday-ssh --noise on

The shape is the UI contract (`ui/adapters/contract.js`); `validate_result` below
mirrors it so a mismatch fails here, in the terminal, not in the browser.
"""

from __future__ import annotations

import json
import sys
import time
from contextlib import redirect_stdout
from datetime import datetime, timezone
from math import isfinite
from pathlib import Path
from typing import Any, Mapping, Sequence

from . import fetch
from .adapters import cicids, logfile
from .candidates import Hypothesis, generate, pool
from .events import Event, by_record, timeline
from .jev import JevClient, build_questions
from .noise import DEFAULT_SEED, make_noisy
from .redact import Redactor
from .rank import (
    LAMBDA_RARITY,
    MU_GENERICNESS,
    Ranked,
    probabilities_from_choice,
    promote,
    rank,
    too_easy,
)
from .scenario import Scenario, ScenarioError, load as load_scenario
from .state import TOKEN_BUDGET, render
from .verify import LLMClient, Verification, verify

SCENARIOS_DIR = Path("scenarios")
DEFAULT_CACHE_DIR = Path("data/cache")

# scenario id -> `python -m order fetch --day ...` slug (see fetch.DAYS)
CICIDS_DAY: dict[str, str] = {
    "tuesday-ssh": "tuesday",
    "wednesday-slowloris": "wednesday",
    "thursday-web": "thursday-morning",
}

SOURCE_META: dict[str, tuple[str, str]] = {
    "cicids": ("CIC-IDS flows", "network"),
    "checkout-api": ("checkout-api", "application"),
    "payments": ("Payment provider", "external"),
    "redis-cache": ("Redis cache", "application"),
    "deploy": ("Deploy history", "human"),
    "tickets": ("Support tickets", "human"),
    "sshd": ("sshd / auth", "host"),
    "hadoop": ("Hadoop job log", "batch"),
}

DOMAIN_META: dict[str, tuple[str, str]] = {
    "network": ("network", "Network / host"),
    "application": ("application", "Application / logs"),
}


class RunError(RuntimeError):
    """Anything that stops a run; always shown verbatim, never as an empty board."""


# --------------------------------------------------------------------------- scenarios


def scenario_path(name_or_path: str | Path, root: Path = Path(".")) -> Path:
    """Scenario id -> `scenarios/<id>.json`, or the path as given (a `.json` suffix or a file)."""
    candidate = Path(name_or_path)
    if candidate.suffix == ".json" or candidate.is_file():
        return candidate
    return root / SCENARIOS_DIR / f"{name_or_path}.json"


def load(name_or_path: str | Path, root: Path = Path(".")) -> Scenario:
    """Load a scenario by id or path; a missing file lists the ids that do exist."""
    path = scenario_path(name_or_path, root)
    if not path.is_file():
        known = sorted(p.stem for p in (root / SCENARIOS_DIR).glob("*.json") if not p.stem.startswith("_"))
        raise RunError(f"scenario {name_or_path!r} not found at {path}; known: {', '.join(known) or 'none'}")
    try:
        return load_scenario(path)
    except ScenarioError as e:
        raise RunError(str(e)) from None


def _domain(scenario: Scenario) -> tuple[str, str]:
    """Domain id + display label; falls back to `cicids` => network, anything else => application."""
    if scenario.domain:
        label = scenario.domain_label or DOMAIN_META.get(scenario.domain, ("", scenario.domain))[1]
        return scenario.domain, label
    kind = "network" if "cicids" in scenario.sources else "application"
    return DOMAIN_META[kind]


def scenario_card(scenario: Scenario) -> dict[str, str]:
    """The fields the UI's scenario picker needs, and nothing else."""
    domain, domain_label = _domain(scenario)
    return {
        "id": scenario.id,
        "label": scenario.title,
        "domain": domain,
        "domain_label": domain_label,
        "description": scenario.description,
    }


DEMO_ORDER = ("tuesday-ssh", "wednesday-slowloris", "thursday-web", "checkout-cache")


def list_scenarios(root: Path = Path(".")) -> list[dict[str, str]]:
    """Demo scenarios in `DEMO_ORDER`, then any others by id; templates (`_*.json`) are skipped."""
    cards = []
    for path in sorted((root / SCENARIOS_DIR).glob("*.json")):
        if path.stem.startswith("_"):  # templates like `_example.json` are not demo cases
            continue
        try:
            cards.append(scenario_card(load_scenario(path)))
        except ScenarioError:
            continue
    order = {name: index for index, name in enumerate(DEMO_ORDER)}
    cards.sort(key=lambda card: (order.get(card["id"], len(order)), card["id"]))
    return cards


# --------------------------------------------------------------------------- events


def load_events(
    scenario: Scenario,
    *,
    root: Path = Path("."),
    events_path: str | Path | None = None,
    offline: bool = False,
    report: dict[str, int] | None = None,
) -> tuple[Event, ...]:
    """Scenario -> one normalized timeline. Explicit error when the raw input is absent."""
    if events_path is not None:
        return _load_any(Path(events_path), scenario)

    local = root / SCENARIOS_DIR / scenario.id
    for name in ("events.jsonl", "events.csv"):
        path = local / name
        if path.exists():
            return _load_any(path, scenario)

    if "cicids" in scenario.sources:
        day = CICIDS_DAY.get(scenario.id)
        if day is None:
            raise RunError(f"no CIC-IDS day mapped for scenario {scenario.id!r}")
        name = fetch.DAYS[day]
        path = root / fetch.RAW_DIR / name
        if not path.exists():
            if offline:
                raise RunError(
                    f"{path} is missing; run `python -m order fetch --day {day}` before going offline"
                )
            try:
                # fetch() reports progress on stdout; `run` must keep stdout pure JSON.
                with redirect_stdout(sys.stderr):
                    path = fetch.fetch(day, raw_dir=root / fetch.RAW_DIR)
            except Exception as e:  # network errors must stay readable at the CLI
                raise RunError(f"cannot fetch {day!r}: {e}") from None
        stats = report if report is not None else {}
        return tuple(cicids.load(path, report=stats))

    raise RunError(
        f"no event source for scenario {scenario.id!r}: expected {local / 'events.jsonl'} "
        "or a .csv passed with --events"
    )


def _load_any(path: Path, scenario: Scenario) -> tuple[Event, ...]:
    """Read a .jsonl/.csv file through the generic log adapter; no events is an error, not a run."""
    if not path.is_file():
        raise RunError(f"event file not found: {path}")
    if path.suffix.lower() in (".jsonl", ".json", ".csv"):
        events, problems = logfile.load_all(path, source_name=scenario.sources[0] if scenario.sources else None)
        if problems:
            # A scenario's event file is committed data (#70): the run's determinism and the
            # scoreboard floors assume the exact window, so a lost row must fail the run, not
            # shorten it behind a stderr line nobody reads. The user-data lane (convert,
            # upload) keeps skip-and-report because one broken row there must not kill a file.
            detail = "; ".join(problems[:3]) + (f"; +{len(problems) - 3} more" if len(problems) > 3 else "")
            raise RunError(f"{path}: {len(problems)} row(s) skipped as malformed: {detail}")
        if not events:
            raise RunError(f"{path} produced no events")
        return tuple(events)
    raise RunError(f"unsupported event file {path}; expected .jsonl or .csv")


def prepare_events(
    scenario: Scenario,
    events: Sequence[Event],
    *,
    noise: bool,
    seed: int = DEFAULT_SEED,
) -> tuple[Event, ...]:
    """Optional noise, then cut to the scenario window; an empty window fails loudly."""
    injected = (
        make_noisy(
            events,
            seed=seed,
            duplicates=scenario.duplicates,
            skew_seconds=scenario.skew_seconds,
            unrelated_incident=scenario.unrelated_incident,
        )
        if noise
        else timeline(events)
    )
    window = timeline(injected, scenario.start, scenario.end)
    if not window:
        raise RunError(
            f"scenario {scenario.id!r} window {scenario.start:%Y-%m-%d %H:%M} → "
            f"{scenario.end:%H:%M} contains no events"
        )
    return window


def is_noise(event: Event, scenario: Scenario) -> bool:
    """True for injected duplicates, the unrelated incident, and the scenario's declared background kinds."""
    return (
        "~dup" in event.record_id
        or event.source == "unrelated"
        or event.kind == "unrelated"
        or event.kind in scenario.background_kinds
    )


# --------------------------------------------------------------------------- result


def _iso(value: datetime) -> str:
    """Second-precision UTC with a `Z` suffix: the format `ui/adapters/contract.js` expects."""
    return value.replace(microsecond=0).isoformat() + "Z"


def _noul(answers: Mapping[str, Any], key: str) -> float:
    """Read one of Jev's `noul` answers; missing or non-finite is a RunError, never a silent 0."""
    node = answers.get(key)
    value = node.get("noul") if isinstance(node, Mapping) else None
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise RunError(f"Jev answer {key!r} has no numeric `noul`") from None
    if not isfinite(number):
        raise RunError(f"Jev answer {key!r} is not finite")
    return number


def _probabilities(answers: Mapping[str, Any], hypotheses: Sequence[Hypothesis]) -> dict[str, float]:
    """`best_explanation` -> {id: p}; a candidate Jev failed to score stops the run (#27)."""
    node = answers.get("best_explanation")
    if not isinstance(node, Mapping):
        raise RunError("Jev answer has no `best_explanation`")
    try:
        probs = probabilities_from_choice(dict(node))
    except ValueError as e:
        raise RunError(str(e)) from None
    missing = [h.id for h in hypotheses if h.id not in probs]
    if missing:
        raise RunError(f"Jev did not score every candidate; missing: {', '.join(missing)}")
    return probs


def _evidence_gap(scenario: Scenario, window: Sequence[Event]) -> str | None:
    """The pool's declared kinds when none of them appears in the window, else None.

    A cause whose evidence the window never names cannot be ranked, only guessed: any confirmation
    would cite a record of some other kind. This is deliberately a presence test on the pool's own
    `kinds`, not a reading of messages - text can still carry the answer (a disk-full run with no
    `disk_error` line is readable), so the gate never names a cause and stays a refusal.
    """
    if not scenario.candidates:
        return None
    present = {event.kind for event in window}
    if any(present & set(candidate.kinds) for candidate in scenario.candidates):
        return None
    return ", ".join(sorted({kind for candidate in scenario.candidates for kind in candidate.kinds}))


def _citations(
    verification: Verification,
    window: Sequence[Event],
    *,
    break_citation: bool,
    fallback_at: datetime,
) -> list[dict[str, Any]]:
    """Verified claims -> UI rows; `break_citation` appends a bogus id so the UI can show a failure.

    `effect_at` is carried through (#74) so the result itself says when the claimed effect happened:
    `order.evaluate` and the scoreboard score precedence from it, instead of trusting the gate that
    already ran. Claims the model left without `effect_at` keep `None` - unstated, not assumed.
    """
    index = by_record(window)
    out: list[dict[str, Any]] = []
    for claim in verification.claims:
        record = index.get(claim.record_id)
        if record is None:
            raise RunError(f"verified claim cites {claim.record_id!r}, which is not in the window")
        out.append(
            {
                "claim": claim.text,
                "record_id": record.record_id,
                "timestamp": _iso(record.timestamp),
                "source": record.source,
                "effect_at": None if claim.effect_at is None else _iso(claim.effect_at),
            }
        )
    if break_citation:
        out.append(
            {
                "claim": "Injected test citation that points at a record the window never contained.",
                "record_id": "evt-missing-0000",
                "timestamp": _iso(fallback_at),
                "source": "unknown",
                "effect_at": None,
            }
        )
    return out


def _support(hypothesis: Hypothesis, window: Sequence[Event], limit: int = 5) -> list[str]:
    """Up to `limit` evidence ids; an authored candidate gets none rather than random same-kind events."""
    if hypothesis.support:
        return list(hypothesis.support[:limit])
    if hypothesis.seed:
        # Scenario candidates name a cause, not its evidence. Inventing "support" from the
        # first events of the same kind would put random benign flows under the distractor.
        return []
    return [e.record_id for e in window if e.kind in hypothesis.kinds][:limit]


def _ranked_candidates(
    ranked: Sequence[Ranked],
    hypotheses: Sequence[Hypothesis],
    scenario: Scenario,
    window: Sequence[Event],
    *,
    fits_anything: float,
    explains_all: float,
    include_distractor: bool,
) -> list[dict[str, Any]]:
    """Ranked rows in final order with roles and the too-easy inputs; the distractor can be hidden."""
    by_id = {h.id: h for h in hypotheses}
    roles = {c.id: c.role for c in scenario.candidates}
    # Keep the incoming order: `rank()` sorts by score and `promote()` may lift a rare
    # candidate above the obvious one when the too-easy rule fires.
    rows = [r for r in ranked if include_distractor or roles.get(r.id) != "distractor"]

    out = []
    for position, item in enumerate(rows, start=1):
        hypothesis = by_id[item.id]
        role = roles.get(item.id, "candidate")
        out.append(
            {
                "id": item.id,
                "cause": hypothesis.description,
                "role": role,
                "p_jev": round(item.p, 6),
                "rarity": round(item.rarity, 6),
                "genericness": round(item.genericness, 6),
                "explains_all": round(explains_all if role == "distractor" else 0.0, 6),
                "fits_anything": round(fits_anything, 6),
                "score": round(item.score, 6),
                "rank": position,
                "supporting_event_ids": _support(hypothesis, window),
            }
        )
    return out


def _obvious(
    scenario: Scenario,
    candidates: Sequence[dict[str, Any]],
    ranked: Sequence[Ranked],
    verification: Verification,
) -> dict[str, Any] | None:
    """The rejected obvious explanation with the strongest reason the run can defend."""
    distractor = next((c for c in scenario.candidates if c.role == "distractor"), None)
    if distractor is None:
        return None
    row = next((c for c in candidates if c["id"] == distractor.id), None)
    rank_row = next((r for r in ranked if r.id == distractor.id), None)
    rejection = (
        rank_row.refuted
        if rank_row is not None and rank_row.refuted
        else "System 2 rejected it after trying to falsify it."
        if distractor.id in verification.rejected
        else f"It ranked #{row['rank']} of {len(candidates)} once the anti-bias penalty was applied."
        if row is not None
        else "It did not survive the anti-bias ranking."
    )
    return {
        "cause": distractor.description,
        "confidence": round(rank_row.p if rank_row is not None else 0.0, 6),
        "reason": f'"{scenario.obvious_explanation}" is the first explanation a human reaches for.',
        "verdict": "rejected",
        "rejection_note": rejection,
    }


def _alternatives(
    ranked: Sequence[Ranked],
    hypotheses: Sequence[Hypothesis],
    verification: Verification,
    window: Sequence[Event],
) -> list[dict[str, Any]]:
    """Everyone who lost, each with the reason the run can defend."""
    by_id = {h.id: h for h in hypotheses}
    picked = verification.hypothesis_id
    out = []
    for item in ranked:
        if item.id == picked:
            continue
        hypothesis = by_id[item.id]
        if item.refuted:
            reason = item.refuted
        elif item.id in verification.rejected:
            reason = "System 2 rejected this hypothesis after failing to confirm it."
        else:
            reason = f"Ranked below the confirmed cause (rank #{next(i for i, r in enumerate(ranked, 1) if r.id == item.id)}, score {item.score:.2f})."
        out.append(
            {
                "cause": hypothesis.description,
                "rejected_because": reason,
                "evidence_ids": _support(hypothesis, window, limit=3),
            }
        )
    return out


def build_result(
    scenario: Scenario,
    window: Sequence[Event],
    *,
    answers: Mapping[str, Any],
    hypotheses: Sequence[Hypothesis],
    ranked: Sequence[Ranked],
    verification: Verification,
    token_estimate: int,
    options: Mapping[str, Any],
    offline: bool,
    runtime_ms: int,
) -> dict[str, Any]:
    """Assemble the one object every lane shares, and fail here if it breaks the UI contract."""
    fits_anything = _noul(answers, "fits_anything")
    explains_all = _noul(answers, "explains_all")
    promoted = too_easy(explains_all, ranked)
    ordered = promote(ranked, promoted)

    include_distractor = bool(options.get("distractor", True))
    candidates = _ranked_candidates(
        ordered,
        hypotheses,
        scenario,
        window,
        fits_anything=fits_anything,
        explains_all=explains_all,
        include_distractor=include_distractor,
    )
    citations = _citations(
        verification,
        window,
        break_citation=bool(options.get("breakCitation", False)),
        fallback_at=scenario.end,
    )
    description = {h.id: h.description for h in hypotheses}
    root_cause = description.get(verification.hypothesis_id, verification.hypothesis_id)
    if verification.verdict == "rejected":
        # An answer of "no confirmed cause" must not read as if the falsified hypothesis won.
        root_cause = (
            f"No confirmed cause: {verification.note}"
            if verification.note
            else f"No confirmed cause: {root_cause} was falsified"
        )
    reasoning_parts = [
        f"No model was asked: {verification.note}."
        if verification.note
        else f"System 2 {verification.verdict} '{root_cause}' at confidence {verification.confidence:.2f}.",
    ]
    if verification.discriminator:
        reasoning_parts.append(f"Discriminating record: {verification.discriminator}.")
    if verification.rejected:
        reasoning_parts.append(f"Rejected after falsification: {', '.join(verification.rejected)}.")
    reasoning_parts.append(
        f"{len(citations)} claim(s) resolve to records in the window; the obvious explanation "
        f"fits everything with probability {explains_all:.2f}."
    )

    domain, domain_label = _domain(scenario)
    sources = [
        {"id": name, "label": SOURCE_META.get(name, (name, "log"))[0], "kind": SOURCE_META.get(name, (name, "log"))[1]}
        for name in scenario.sources
    ]
    candidates.sort(key=lambda c: c["rank"])
    alternatives = _alternatives(ordered, hypotheses, verification, window)

    noise_off = not bool(options.get("noise", True))
    source_filter = str(options.get("source", "all"))
    visible = [
        _event_row(e, scenario)
        for e in window
        if (not noise_off or not is_noise(e, scenario))
        and (source_filter == "all" or e.source == source_filter)
    ]

    generic_id = next((c["id"] for c in candidates if c["role"] == "distractor"), candidates[0]["id"] if candidates else "")
    too_easy_info = (
        {
            "generic_id": generic_id,
            "rare_id": promoted,
            "generic_explains_all": round(explains_all, 6),
            "rare_p_jev": next((r.p for r in ordered if r.id == promoted), 0.0),
            "note": "A candidate that explains almost everything was demoted in favour of a rare signal.",
        }
        if promoted
        else None
    )

    # `events` is the click-through map: every record id the UI resolves outside the
    # rendered `window` — citations, candidates' supporting chips, rejected alternatives'
    # evidence. Shipping the whole window here duplicated it (2.2 MB fixtures) for rows
    # the board never opens through this map (#39). The window array itself stays complete.
    clickable = {c["record_id"] for c in citations}
    clickable.update(rid for c in candidates for rid in c["supporting_event_ids"])
    clickable.update(rid for alt in alternatives for rid in alt["evidence_ids"])
    events = {e.record_id: _event_row(e, scenario) for e in window if e.record_id in clickable}
    result = {
        "schema_version": 1,
        "scenario": {
            "id": scenario.id,
            "label": scenario.title,
            "domain": domain,
            "domain_label": domain_label,
            "description": scenario.description,
            "illustrative": scenario.illustrative,
            "window": {"start": _iso(scenario.start), "end": _iso(scenario.end)},
        },
        "sources": sources,
        "weights": {"lambda": LAMBDA_RARITY, "mu": MU_GENERICNESS},
        # Jev's two window-level answers (#44): they qualify the whole window, not any
        # single candidate, so burying them in candidate rows (where `fits_anything` was
        # duplicated for the UI) read as per-candidate numbers. The source/noise filters
        # are applied later, in `visible` below — both values describe the *unfiltered*
        # window and the UI must label them that way.
        "noul": {"fits_anything": round(fits_anything, 6), "explains_all": round(explains_all, 6)},
        "options": {
            "source": source_filter,
            "noise": not noise_off,
            "distractor": include_distractor,
            "breakCitation": bool(options.get("breakCitation", False)),
        },
        "obvious": _obvious(scenario, candidates, ordered, verification) if include_distractor else None,
        "candidates": candidates,
        "too_easy": too_easy_info,
        "verdict": {
            # #55: the confirmed/rejected word itself, so the scoreboard (and the UI) never
            # have to parse it out of `root_cause`. Additive: older results simply lack it.
            "status": verification.verdict,
            # Set only for a refusal made before any model call, so the board can say "we did
            # not ask" instead of showing a 0 % confidence that looks like a considered verdict.
            "note": verification.note,
            "root_cause": root_cause,
            "confidence": round(verification.confidence, 6),
            "reasoning": " ".join(reasoning_parts),
            "alternatives": alternatives,
            "citations": citations,
        },
        "citations": citations,
        "events": events,
        "window": visible,
        "meta": {
            "engine": "order/0.1 (Jev + System 2)",
            "runtime_ms": runtime_ms,
            "offline": offline,
            "token_estimate": token_estimate,
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            "jev_model": answers.get("model", "jev-latest"),
            "evidentiary": "recorded replay" if offline else "live run",
        },
    }
    errors = validate_result(result)
    if errors:
        raise RunError("pipeline produced output that breaks the UI contract: " + "; ".join(errors))
    return result


def _event_row(event: Event, scenario: Scenario) -> dict[str, Any]:
    """One event in the UI's shape: ISO timestamp plus the noise flag."""
    return {
        "record_id": event.record_id,
        "timestamp": _iso(event.timestamp),
        "source": event.source,
        "entity": event.entity,
        "kind": event.kind,
        "message": event.message,
        "noise": is_noise(event, scenario),
    }


def _finite(value: object) -> bool:
    """A number as `contract.js`'s Number.isFinite sees it: a bool or NaN is not a number."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def validate_result(result: Mapping[str, Any]) -> list[str]:
    """Mirror of `ui/adapters/contract.js`; the header there names this function's test.

    Errors are `"<check name>: <message>"` in the same order as the JS `CHECKS` table, so a
    broken result reads identically in the browser banner and in a Python log.
    """
    scenario = result.get("scenario") if isinstance(result.get("scenario"), Mapping) else {}
    window = scenario.get("window") if isinstance(scenario.get("window"), Mapping) else {}
    candidates = result.get("candidates") if isinstance(result.get("candidates"), list) else []
    verdict = result.get("verdict") if isinstance(result.get("verdict"), Mapping) else {}
    # `options` is the run request echoed back; a core may omit it and the UI defaults it
    # (issue #38), so absence is legal — only a present-but-malformed value is named here.
    options = result.get("options") if isinstance(result.get("options"), Mapping) else {}
    citations = verdict.get("citations")
    if citations is None:
        citations = result.get("citations")

    checks: list[tuple[str, bool, str]] = [
        ("scenario", isinstance(result.get("scenario"), Mapping), "scenario must be an object"),
        ("scenario.id", isinstance(scenario.get("id"), str), "scenario.id must be a string"),
        (
            "scenario.window",
            bool(window.get("start")) and bool(window.get("end")),
            "scenario.window.start/end are required",
        ),
        ("candidates", isinstance(result.get("candidates"), list), "candidates must be an array"),
        (
            "candidates[].cause",
            all(isinstance(c, Mapping) and isinstance(c.get("cause"), str) for c in candidates),
            "every candidate needs a cause string",
        ),
        (
            "candidates[].p_jev",
            all(isinstance(c, Mapping) and _finite(c.get("p_jev")) for c in candidates),
            "every candidate needs a numeric p_jev",
        ),
        (
            "candidates[].score",
            all(isinstance(c, Mapping) and _finite(c.get("score")) for c in candidates),
            "every candidate needs a numeric score",
        ),
        ("verdict", isinstance(result.get("verdict"), Mapping), "verdict must be an object"),
        (
            "verdict.root_cause",
            isinstance(verdict.get("root_cause"), str),
            "verdict.root_cause must be a string",
        ),
        ("verdict.citations", isinstance(citations, list), "citations must be an array"),
        ("events", isinstance(result.get("events"), Mapping), "events must be a record_id keyed object"),
        ("window", isinstance(result.get("window"), list), "window must be an array of events"),
        ("options", result.get("options") is None or isinstance(result.get("options"), Mapping), "options must be an object when present"),
        (
            "options.noise",
            "noise" not in options or isinstance(options.get("noise"), bool),
            "options.noise must be a boolean when present",
        ),
        (
            "options.distractor",
            "distractor" not in options or isinstance(options.get("distractor"), bool),
            "options.distractor must be a boolean when present",
        ),
        # Jev's window-level answers (#44); absent is legal (recorded results predate
        # the field), a present-but-malformed value is named, same rule as `options`.
        ("noul", result.get("noul") is None or isinstance(result.get("noul"), Mapping), "noul must be an object when present"),
        (
            "noul.fits_anything",
            not isinstance(result.get("noul"), Mapping) or "fits_anything" not in result["noul"] or _finite(result["noul"]["fits_anything"]),
            "noul.fits_anything must be a number when present",
        ),
        (
            "noul.explains_all",
            not isinstance(result.get("noul"), Mapping) or "explains_all" not in result["noul"] or _finite(result["noul"]["explains_all"]),
            "noul.explains_all must be a number when present",
        ),
    ]
    errors = [f"{name}: {message}" for name, ok, message in checks if not ok]
    for index, citation in enumerate(citations if isinstance(citations, list) else []):
        if not isinstance(citation, Mapping) or not citation.get("record_id"):
            errors.append(f"citations[{index}]: missing record_id")
        if not isinstance(citation, Mapping) or not citation.get("claim"):
            errors.append(f"citations[{index}]: missing claim")
    return errors


# --------------------------------------------------------------------------- run


def run_scenario(
    name_or_path: str | Path | Scenario,
    *,
    options: Mapping[str, Any] | None = None,
    offline: bool = False,
    events_path: str | Path | None = None,
    cache_dir: str | Path = DEFAULT_CACHE_DIR,
    root: Path = Path("."),
    events: Sequence[Event] | None = None,
    jev_transport=None,
    llm_transport=None,
    seed: int = DEFAULT_SEED,
    redact: bool = False,
    print_payload: bool = False,
    noise_applied: bool = False,
    drop_distractor: bool = False,
) -> dict[str, Any]:
    """The whole pipeline for one scenario: load -> window -> Jev -> rank -> verify -> result.

    `name_or_path` may be an already-built `Scenario` (the upload lane, #50): the pipeline
    never re-reads authored scenario files for it, so `events` must be given too.
    `redact` rewrites every outgoing payload before it is cached or sent (#58), so a redacted
    run can never be served from an unredacted cache entry and vice versa. `noise_applied` says
    `events` is already the perturbed list, so noise must not be injected twice (#56), and
    `drop_distractor` removes the obvious story from the candidate pool, not just the board.
    """
    started = time.perf_counter()
    options = dict(options or {})
    scenario = name_or_path if isinstance(name_or_path, Scenario) else load(name_or_path, root)
    window = prepare_events(
        scenario,
        events if events is not None else load_events(scenario, root=root, events_path=events_path, offline=offline),
        noise=bool(options.get("noise", True)) and not noise_applied,
        seed=seed,
    )

    hypotheses = pool(scenario, window, generate(window))
    if drop_distractor:
        # Roles live on the scenario, not on the hypothesis: filter by id.
        distractors = {c.id for c in scenario.candidates if c.role == "distractor"}
        hypotheses = tuple(h for h in hypotheses if h.id not in distractors)
        if not hypotheses:
            raise RunError(f"scenario {scenario.id!r} has only the obvious candidate")
    state = render(scenario, window, scenario.evidence)
    if state["over_budget"]:
        # Sending anyway is a judgement call, but it must not be silent: a trimmed state is the
        # first thing to check when the answer looks thin (#26).
        print(
            f"warning: {scenario.id}: {state['shown']} of {state['total']} events render to "
            f"~{state['estimated_tokens']} tokens, over the {TOKEN_BUDGET} budget",
            file=sys.stderr,
        )
    cache = Path(cache_dir)
    jev = JevClient(
        cache_dir=cache / "jev",
        offline=offline,
        transport=jev_transport,
    )
    questions = build_questions(hypotheses, scenario.obvious_explanation)
    redactor = Redactor() if redact else None
    payload_state = redactor.value(state["state"]) if redactor else state["state"]
    payload_questions = redactor.value(questions) if redactor else questions
    if print_payload:
        print(
            json.dumps({"endpoint": "systemone", "state": payload_state, "questions": payload_questions},
                       ensure_ascii=False),
            file=sys.stderr,
        )
    body = jev.system_one(payload_state, payload_questions)
    answers = body.get("answers", body) if isinstance(body, Mapping) else body
    if not isinstance(answers, Mapping):
        raise RunError("Jev returned no `answers` object")
    if redactor is not None:
        # The model answered with placeholders; only the ids it echoed need the real values back.
        answers = redactor.restore(answers)
    probabilities = _probabilities(answers, hypotheses)
    answers = dict(answers)
    answers.setdefault("model", body.get("model", "jev-latest") if isinstance(body, Mapping) else "jev-latest")
    # The too-easy rule runs here, not in build_result, so System 2 verifies the promoted order.
    explains_all = _noul(answers, "explains_all")
    ranked = rank(hypotheses, probabilities, window, explains_all=explains_all)
    # Jev's own verdict on the obvious story: once it "explains everything", the story is fair game;
    # while it does not, confirming it asserts a cause whose account of the window is missing. The
    # kind test alone lets this through whenever the distractor's kinds are disjoint from the top's
    # (checkout-cache: it won 6 of 6 live runs once the prompt showed those kinds).
    locked = (
        ()
        if too_easy(explains_all, ranked)
        else tuple(c.id for c in scenario.candidates if c.role == "distractor")
    )

    gap = _evidence_gap(scenario, window)
    if gap:
        # No hypothesis has a record to stand on, so there is nothing to falsify: asking would
        # only invite a story about a cause this window cannot show (#80).
        verification = Verification(
            hypothesis_id="",
            verdict="rejected",
            confidence=0.0,
            rejected=(),
            claims=(),
            note=f"none of the candidates has a record of its own kind in this window (looked for {gap})",
        )
    else:
        llm = LLMClient(
            cache_dir=cache / "verify",
            offline=offline,
            transport=llm_transport,
        )
        def prepare(messages: list[dict]) -> list[dict]:
            """Redact, then optionally report, exactly what the reasoning call would send."""
            prepared = redactor.value(messages) if redactor else messages
            if print_payload:
                print(json.dumps({"endpoint": "chat", "messages": prepared}, ensure_ascii=False), file=sys.stderr)
            return prepared

        verification = verify(
            scenario,
            ranked,
            window,
            llm,
            prepare=prepare if (redactor or print_payload) else None,
            restore=redactor.restore if redactor else None,
            locked=locked,
        )

    runtime_ms = round((time.perf_counter() - started) * 1000)
    result = build_result(
        scenario,
        window,
        answers=answers,
        hypotheses=hypotheses,
        ranked=ranked,
        verification=verification,
        token_estimate=state["estimated_tokens"],
        options=options,
        offline=offline,
        runtime_ms=runtime_ms,
    )
    if redactor is not None:
        # Additive only: `validate_result` ran inside `build_result`, and no other lane reads it.
        result["meta"]["redacted"] = redactor.report()
        print(f"redacted {sum(redactor.report().values())} value(s): {redactor.report()}", file=sys.stderr)
    return result
