"""Scenario + ground-truth schema: the contract every adapter, test and UI writes to.

    python -m order.scenario check scenarios/*.json
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

TRUE = "true"
DISTRACTOR = "distractor"
ALTERNATIVE = "alternative"
ROLES = {TRUE, DISTRACTOR, ALTERNATIVE}


class ScenarioError(ValueError):
    pass


@dataclass(frozen=True)
class Candidate:
    id: str
    description: str
    role: str
    kinds: tuple[str, ...]


@dataclass(frozen=True)
class Scenario:
    id: str
    title: str
    sources: tuple[str, ...]
    start: datetime
    end: datetime
    obvious_explanation: str
    candidates: tuple[Candidate, ...]
    evidence: tuple[str, ...]
    duplicates: float = 0.0
    skew_seconds: int = 0
    unrelated_incident: bool = False
    # Presentation metadata for the demo board (never used by ranking or verification).
    domain: str = ""
    domain_label: str = ""
    description: str = ""
    background_kinds: tuple[str, ...] = ()
    illustrative: bool = False
    # #55: the window's honest answer is "no confirmed cause". The scoreboard floors such a
    # scenario to a `rejected` verdict instead of the top-1 floor; ranking and the UI ignore it.
    honest_no_cause: bool = False

    @property
    def true_candidate(self) -> Candidate | None:
        """The one `role: true` candidate, or None for an `honest_no_cause` window without one.

        Callers that need the truth for scoring must handle None: an absent truth is the
        honest shape of a window whose answer is "no confirmed cause" (#68).
        """
        return next((c for c in self.candidates if c.role == TRUE), None)

    @property
    def distractors(self) -> tuple[Candidate, ...]:
        """Every `role: distractor` candidate: the plausible wrong answers the truth must beat."""
        return tuple(c for c in self.candidates if c.role == DISTRACTOR)


def _require(data: dict, key: str, where: str) -> object:
    """Fetch a required key or fail with its JSON path, so the author sees which field is missing."""
    if key not in data:
        raise ScenarioError(f"{where}: missing '{key}'")
    return data[key]


def _timestamp(value: object, key: str, where: str) -> datetime:
    """ISO 8601 only, naive: scenario windows use the same local clock as the adapters.

    An offset is an author error, not something to convert: `timeline()` compares these against
    naive event timestamps, so a `Z` would surface there as a naive/aware TypeError far from here.
    """
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        raise ScenarioError(f"{where}.{key}: not an ISO timestamp: {value!r}") from None
    if parsed.tzinfo is not None:
        raise ScenarioError(
            f"{where}.{key}: must be naive local time, not {value!r} (drop the 'Z'/offset)"
        )
    return parsed


def parse(data: dict, where: str = "<scenario>") -> Scenario:
    """Validate a scenario dict into the dataclass; every rule the anti-bias layer needs is enforced here."""
    if not isinstance(data, dict):
        raise ScenarioError(f"{where}: top level must be an object")

    window = _require(data, "window", where)
    if not isinstance(window, dict):
        raise ScenarioError(f"{where}.window: must be an object with start/end")
    start = _timestamp(_require(window, "start", f"{where}.window"), "start", f"{where}.window")
    end = _timestamp(_require(window, "end", f"{where}.window"), "end", f"{where}.window")
    if start >= end:
        raise ScenarioError(f"{where}.window: start must be before end")

    raw_candidates = _require(data, "candidates", where)
    if not isinstance(raw_candidates, list) or not raw_candidates:
        raise ScenarioError(f"{where}.candidates: non-empty list required")
    candidates: list[Candidate] = []
    for i, raw in enumerate(raw_candidates):
        cw = f"{where}.candidates[{i}]"
        if not isinstance(raw, dict):
            raise ScenarioError(f"{cw}: must be an object")
        role = str(_require(raw, "role", cw))
        if role not in ROLES:
            raise ScenarioError(f"{cw}.role: must be one of {sorted(ROLES)}, got {role!r}")
        # kinds is required: without it a candidate gets rarity 0, can never be
        # temporally refuted and can never be a discriminator - the anti-bias
        # layer would switch itself off silently (issue #29).
        raw_kinds = raw.get("kinds")
        if not isinstance(raw_kinds, list) or not raw_kinds:
            raise ScenarioError(f"{cw}.kinds: required, non-empty list of event kinds")
        kinds = tuple(str(k) for k in raw_kinds)
        if not all(kinds):
            raise ScenarioError(f"{cw}.kinds: empty kind string")
        candidates.append(
            Candidate(
                id=str(_require(raw, "id", cw)),
                description=str(_require(raw, "description", cw)),
                role=role,
                kinds=kinds,
            )
        )
    if len({c.id for c in candidates}) != len(candidates):
        raise ScenarioError(f"{where}.candidates: duplicate ids")
    honest_no_cause = bool(data.get("honest_no_cause", False))
    truths = sum(c.role == TRUE for c in candidates)
    # An `honest_no_cause` window may omit the truth entirely: the whole point is that the
    # real cause is not among the candidates, so the pipeline can only refuse (#68). Every
    # other window still needs its one true candidate, because the top-1 floor scores it.
    if truths != 1 and not (honest_no_cause and truths == 0):
        raise ScenarioError(
            f"{where}.candidates: exactly one 'true' candidate required "
            "(zero allowed when honest_no_cause is true)"
        )
    if not any(c.role == DISTRACTOR for c in candidates):
        raise ScenarioError(f"{where}.candidates: at least one 'distractor' required")

    evidence = _require(data, "evidence", where)
    if not isinstance(evidence, list) or not evidence:
        raise ScenarioError(f"{where}.evidence: non-empty list of record ids required")

    noise = data.get("noise") or {}
    if not isinstance(noise, dict):
        raise ScenarioError(f"{where}.noise: must be an object")

    scenario = Scenario(
        id=str(_require(data, "id", where)),
        title=str(_require(data, "title", where)),
        sources=tuple(str(s) for s in _require(data, "sources", where)),
        start=start,
        end=end,
        obvious_explanation=str(_require(data, "obvious_explanation", where)),
        candidates=tuple(candidates),
        evidence=tuple(str(e) for e in evidence),
        duplicates=float(noise.get("duplicates", 0.0)),
        skew_seconds=int(noise.get("skew_seconds", 0)),
        unrelated_incident=bool(noise.get("unrelated_incident", False)),
        domain=str(data.get("domain", "")),
        domain_label=str(data.get("domain_label", "")),
        description=str(data.get("description", "")),
        background_kinds=tuple(str(k) for k in (noise.get("background_kinds") or [])),
        illustrative=bool(data.get("illustrative", False)),
        honest_no_cause=honest_no_cause,
    )
    if not scenario.sources:
        raise ScenarioError(f"{where}.sources: at least one adapter name required")
    if not 0.0 <= scenario.duplicates <= 1.0:
        raise ScenarioError(f"{where}.noise.duplicates: must be within [0, 1]")
    return scenario


def load(path: str | Path) -> Scenario:
    """Read and parse one scenario file; IO and JSON errors become ScenarioError with the path."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ScenarioError(f"{path}: {e}") from None
    return parse(data, where=str(path))


def check(paths: list[str]) -> int:
    """`check` subcommand: print ok/FAIL per file and return non-zero if any file failed."""
    failed = 0
    for p in paths:
        try:
            s = load(p)
        except ScenarioError as e:
            failed += 1
            print(f"FAIL {e}")
        else:
            print(f"ok   {p}: {s.id} ({len(s.candidates)} candidates, {len(s.evidence)} evidence)")
    return 1 if failed else 0


if __name__ == "__main__":
    if len(sys.argv) < 3 or sys.argv[1] != "check":
        raise SystemExit("usage: python -m order.scenario check <file> [<file> ...]")
    raise SystemExit(check(sys.argv[2:]))
