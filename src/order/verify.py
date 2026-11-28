"""System 2: falsify the obvious hypothesis, compare alternatives, return a cited verdict."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, Sequence

from .citations import CitationError, Claim, parse_chain, validate_chain
from .events import Event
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

    @property
    def explained(self) -> bool:
        return self.verdict == "confirmed"


VERDICTS = {"confirmed", "rejected"}


def build_messages(scenario: Scenario, ranked: Sequence[Ranked], events: Sequence[Event]) -> list[dict]:
    window = render(scenario, tuple(events), scenario.evidence)
    candidates = "\n".join(
        f"- {r.id}: p={r.p:.2f}, rarity={r.rarity:.2f}, genericity={r.genericness:.2f}"
        for r in ranked[:MAX_CANDIDATES]
    )
    timing = "\n".join(window["state"]["events"])
    return [
        {
            "role": "system",
            "content": (
                "You are a root-cause analyst. State the obvious hypothesis, try to falsify it, "
                "then test the alternatives against the evidence. Return JSON only:\n"
                '{"hypothesis_id": str, "verdict": "confirmed"|"rejected", "confidence": 0..1, '
                '"rejected": [str], "chain": [{"claim": str, "record_id": str, "effect_at": ISO8601}]}\n'
                "Every claim must cite a record_id from the timeline. No prose outside the JSON."
            ),
        },
        {
            "role": "user",
            "content": (
                f"Window: {window['state']['window']}\n"
                f"Obvious explanation: {scenario.obvious_explanation}\n"
                f"Candidates:\n{candidates}\n\n"
                f"Timeline ({window['shown']} of {window['total']} events):\n{timing}"
            ),
        },
    ]


def _http_chat(messages: list[dict], base_url: str, api_key: str, model: str, timeout: float) -> str:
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
    ) -> None:
        self.base_url = base_url or os.environ.get("ORDER_LLM_BASE_URL", DEFAULT_BASE_URL)
        self.api_key = api_key or os.environ.get("ORDER_LLM_API_KEY") or os.environ.get("PERUN_API_KEY", "")
        self.model = model or os.environ.get("ORDER_LLM_MODEL", DEFAULT_MODEL)
        self.timeout = timeout
        self._transport = transport

    def chat(self, messages: list[dict]) -> str:
        if self._transport is not None:
            return self._transport(messages, self.base_url, self.api_key, self.model, self.timeout)
        if not self.api_key:
            raise VerificationError("no LLM api key: set ORDER_LLM_API_KEY or PERUN_API_KEY")
        return _http_chat(messages, self.base_url, self.api_key, self.model, self.timeout)


def _parse_json(text: str) -> dict:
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
    return Verification(
        hypothesis_id=hypothesis_id,
        verdict=verdict,
        confidence=confidence,
        rejected=tuple(str(r) for r in rejected),
        claims=claims,
    )


def verify(
    scenario: Scenario,
    ranked: Sequence[Ranked],
    events: Sequence[Event],
    llm: LLMClient,
    attempts: int = 2,
) -> Verification:
    messages = build_messages(scenario, ranked, events)
    last_error = ""
    for attempt in range(attempts):
        answer = llm.chat(messages)
        try:
            verification = parse_verification(_parse_json(answer), ranked)
            errors = validate_chain(verification.claims, events)
            if errors:
                raise VerificationError("; ".join(errors))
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
