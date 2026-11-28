"""System 2: falsify the obvious hypothesis, compare alternatives, return a cited verdict."""

from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from .citations import CitationError, Claim, parse_chain, validate_chain
from .events import Event, by_record
from .rank import Ranked
from .scenario import Scenario
from .state import render

DEFAULT_BASE_URL = "https://api.telit-hackathon2026.com/v1"
DEFAULT_MODEL = "gpt-oss-120b"
MAX_CANDIDATES = 5

ChatTransport = Callable[[list[dict], str, str, str, float], str]


class VerificationError(RuntimeError):
    pass


@dataclass(frozen=True)
class Verification:
    hypothesis_id: str
    verdict: str
    confidence: float
    rejected: tuple[str, ...]
    claims: tuple[Claim, ...]
    discriminator: str | None = None

    @property
    def explained(self) -> bool:
        """True only for `confirmed`: a rejection is a finding, not a failure of the run."""
        return self.verdict == "confirmed"


VERDICTS = {"confirmed", "rejected"}


def build_messages(scenario: Scenario, ranked: Sequence[Ranked], events: Sequence[Event]) -> tuple[list[dict], dict[str, str]]:
    """System + user prompt, plus the [n] -> record_id map the answer is translated through."""
    window = render(scenario, tuple(events), scenario.evidence)
    candidates = "\n".join(
        f"- {r.id}: p={r.p:.2f}, rarity={r.rarity:.2f}, genericity={r.genericness:.2f}"
        for r in ranked[:MAX_CANDIDATES]
    )
    timing = "\n".join(window["state"]["events"])
    refutations = [f"- {r.id}: {r.refuted}" for r in ranked if r.refuted]
    findings = "\n".join(refutations) if refutations else "- none"
    messages = [
        {
            "role": "system",
            "content": (
                "You are a root-cause analyst. Candidates are listed in ranked order, best first. "
                "State the obvious hypothesis and try to falsify it.\n"
                "Return JSON only:\n"
                '{"hypothesis_id": str, "verdict": "confirmed"|"rejected", "confidence": 0..1, '
                '"rejected": [str], "discriminator": str|null, '
                '"chain": [{"claim": str, "record_id": str, "effect_at": ISO8601}]}\n'
                "Each timeline line starts with a bracketed number. `record_id` and `discriminator` "
                "must be such a number copied from the timeline.\n"
                "Only pick a candidate other than the first-ranked one if one timeline event is "
                "unexplained by the first and explained by your pick; that event is `discriminator`. "
                "If nothing discriminates them, `hypothesis_id` must be the first-ranked candidate "
                "and `discriminator` null. No prose outside the JSON."
            ),
        },
        {
            "role": "user",
            "content": (
                f"Window: {window['state']['window']}\n"
                f"Obvious explanation: {scenario.obvious_explanation}\n"
                f"Candidates:\n{candidates}\n\n"
                f"Mechanical timing check (cannot be overridden):\n{findings}\n\n"
                f"Timeline ({window['shown']} of {window['total']} events, numbered by position):\n{timing}"
            ),
        },
    ]
    return messages, window["id_map"]


def _http_chat(messages: list[dict], base_url: str, api_key: str, model: str, timeout: float) -> str:
    """One chat completion -> its text; HTTP and response-shape errors become VerificationError."""
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/chat/completions",
        data=json.dumps({"model": model, "messages": messages, "temperature": 0}).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise VerificationError(f"llm HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:300]}") from None
    try:
        return body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise VerificationError(f"unexpected llm response: {str(body)[:300]}") from None


class LLMClient:
    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        transport: ChatTransport | None = None,
        timeout: float = 120.0,
        cache_dir: Path | str | None = None,
        offline: bool = False,
    ) -> None:
        """Resolve base URL, key and model from arguments or the environment."""
        self.base_url = (
            base_url
            or os.environ.get("ORDER_LLM_BASE_URL")
            or os.environ.get("LLM_BASE_URL")
            or DEFAULT_BASE_URL
        )
        self.api_key = api_key or os.environ.get("ORDER_LLM_API_KEY") or os.environ.get("PERUN_API_KEY", "")
        self.model = model or os.environ.get("ORDER_LLM_MODEL") or os.environ.get("LLM_MODEL") or DEFAULT_MODEL
        self.timeout = timeout
        self._transport = transport
        self.cache_dir = Path(cache_dir) if cache_dir is not None else None
        self.offline = offline

    def _cache_path(self, messages: list[dict]) -> Path | None:
        """sha256 of model + messages: an offline replay reuses exactly the answer it recorded."""
        if self.cache_dir is None:
            return None
        payload = json.dumps({"model": self.model, "messages": messages}, sort_keys=True, ensure_ascii=False)
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]
        return self.cache_dir / f"{digest}.json"

    def chat(self, messages: list[dict]) -> str:
        """Cache hit, offline miss, or one completion; raises when no key is set."""
        path = self._cache_path(messages)
        if path is not None and path.exists():
            return json.loads(path.read_text(encoding="utf-8"))["content"]
        if path is not None and self.offline:
            raise VerificationError(f"offline and no cached reasoning answer for {path.name}")

        if self._transport is not None:
            content = self._transport(messages, self.base_url, self.api_key, self.model, self.timeout)
        else:
            if not self.api_key:
                raise VerificationError("no LLM api key: set ORDER_LLM_API_KEY or PERUN_API_KEY")
            content = _http_chat(messages, self.base_url, self.api_key, self.model, self.timeout)

        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps({"model": self.model, "content": content}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        return content


def _parse_json(text: str) -> dict:
    """Parse the answer, tolerating a ```-fenced block; anything but a JSON object is an error."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[1] if "\n" in cleaned else ""
        cleaned = cleaned.rsplit("```", 1)[0]
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as e:
        raise VerificationError(f"answer is not JSON: {e}") from None
    if not isinstance(data, dict):
        raise VerificationError("answer must be a JSON object")
    return data


def parse_verification(data: dict, ranked: Sequence[Ranked]) -> Verification:
    """Validate the answer's shape and vocabulary; the semantic checks run later in `verify`."""
    hypothesis_id = str(data.get("hypothesis_id", ""))
    known = {r.id for r in ranked}
    if hypothesis_id not in known:
        raise VerificationError(f"hypothesis_id {hypothesis_id!r} is not one of {sorted(known)}")
    verdict = str(data.get("verdict", ""))
    if verdict not in VERDICTS:
        raise VerificationError(f"verdict must be one of {sorted(VERDICTS)}")
    try:
        confidence = float(data.get("confidence", -1))
    except (TypeError, ValueError):
        raise VerificationError("confidence must be a number") from None
    if not 0.0 <= confidence <= 1.0:
        raise VerificationError("confidence must be within [0, 1]")
    rejected = data.get("rejected") or []
    if not isinstance(rejected, list):
        raise VerificationError("rejected must be a list of candidate ids")
    try:
        claims = parse_chain(data.get("chain"))
    except CitationError as e:
        raise VerificationError(str(e)) from None
    discriminator = data.get("discriminator")
    if discriminator in ("", "null"):
        discriminator = None
    return Verification(
        hypothesis_id=hypothesis_id,
        verdict=verdict,
        confidence=confidence,
        rejected=tuple(str(r) for r in rejected),
        claims=claims,
        discriminator=None if discriminator is None else str(discriminator),
    )


def _translate(verification: Verification, id_map: dict[str, str]) -> Verification:
    """Bracketed timeline numbers -> real record ids. Anything not a number is left as-is."""
    claims = tuple(
        Claim(c.text, id_map.get(c.record_id, c.record_id), c.effect_at) for c in verification.claims
    )
    discriminator = verification.discriminator
    return Verification(
        hypothesis_id=verification.hypothesis_id,
        verdict=verification.verdict,
        confidence=verification.confidence,
        rejected=verification.rejected,
        claims=claims,
        discriminator=None if discriminator is None else id_map.get(discriminator, discriminator),
    )


def _check_override(verification: Verification, ranked: Sequence[Ranked], events: Sequence[Event]) -> None:
    """Bias guard: leaving the top-ranked candidate needs an event the top cannot explain.

    "Explains" is the candidate's declared `kinds`: a discriminator must be an event whose kind the
    pick covers and the top-ranked candidate does not. The reasoner cannot just assert separation.
    """
    if not ranked or verification.hypothesis_id == ranked[0].id:
        return
    top = ranked[0]
    pick = next(r for r in ranked if r.id == verification.hypothesis_id)
    if verification.discriminator is None:
        raise VerificationError(
            f"{pick.id!r} is not the top-ranked {top.id!r}; "
            "overriding the ranking requires a `discriminator` event id from the timeline"
        )
    event = by_record(events).get(verification.discriminator)
    if event is None:
        raise VerificationError(f"discriminator {verification.discriminator!r} is not in the timeline")
    if event.kind not in pick.kinds:
        raise VerificationError(
            f"discriminator {verification.discriminator!r} is a {event.kind!r} event, "
            f"which {pick.id!r} does not cover (it covers {list(pick.kinds)})"
        )
    if event.kind in top.kinds:
        raise VerificationError(
            f"discriminator {verification.discriminator!r} is a {event.kind!r} event, "
            f"which the top-ranked {top.id!r} already covers — it does not discriminate"
        )
    # shortcut: proves the top does not cover this event, not that the pick is the only cause.
    # Upgrade to per-candidate predicted-vs-observed checks if scenario authors need it.


def _check_refuted(verification: Verification, ranked: Sequence[Ranked]) -> None:
    """Reject a pick whose own evidence is temporally impossible in this window."""
    pick = next((r for r in ranked if r.id == verification.hypothesis_id), None)
    if pick is not None and pick.refuted:
        raise VerificationError(
            f"{pick.id!r} is temporally impossible in this window: {pick.refuted}"
        )


def verify(
    scenario: Scenario,
    ranked: Sequence[Ranked],
    events: Sequence[Event],
    llm: LLMClient,
    attempts: int = 2,
) -> Verification:
    """Ask, check mechanically, and re-ask once with the error: the model gets one repair attempt."""
    messages, id_map = build_messages(scenario, ranked, events)
    last_error = ""
    for attempt in range(attempts):
        answer = llm.chat(messages)
        try:
            verification = parse_verification(_parse_json(answer), ranked)
            verification = _translate(verification, id_map)
            errors = validate_chain(verification.claims, events)
            if errors:
                raise VerificationError("; ".join(errors))
            _check_override(verification, ranked, events)
            _check_refuted(verification, ranked)
            return verification
        except VerificationError as e:
            last_error = str(e)
            if attempt == attempts - 1:
                break
            messages = messages + [
                {"role": "assistant", "content": answer},
                {
                    "role": "user",
                    "content": f"That answer is invalid: {last_error}. Return the same JSON shape and nothing else.",
                },
            ]
    raise VerificationError(f"verification failed after {attempts} attempts: {last_error}")
