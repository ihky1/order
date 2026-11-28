"""System 1 transport: one System One call per window, cached, with explicit errors."""

from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Sequence

from .candidates import Hypothesis

DEFAULT_BASE_URL = "https://api.typesafe.ai"
DEFAULT_MODEL = "jev-latest"
DEFAULT_CACHE_DIR = Path("data/cache/jev")

Transport = Callable[[dict], tuple[int, dict]]


class JevError(RuntimeError):
    pass


def build_questions(hypotheses: Sequence[Hypothesis], obvious_explanation: str) -> dict:
    """The three judgments: which candidate fits, whether anything fits, and whether the obvious one suffices."""
    if not hypotheses:
        raise ValueError("need at least one hypothesis")
    return {
        "best_explanation": {
            "type": "choice",
            "instructions": "Which candidate cause explains the events in `events`?",
            "criteria": {h.id: h.description for h in hypotheses},
        },
        "fits_anything": {
            "type": "noul",
            "instructions": "At least one of the candidate causes in `best_explanation` explains the events in `events`.",
            "criteria": {
                "true": "The events are explained by one of those causes.",
                "false": "The events need a cause that is not among them.",
            },
        },
        "explains_all": {
            "type": "noul",
            "instructions": "`obvious_explanation` alone accounts for every event in `events`.",
            "criteria": {
                "true": "Nothing in the window is left unexplained by it.",
                "false": "Some events contradict it or remain unexplained.",
            },
        },
    }


def _http_transport(payload: dict, api_key: str, base_url: str, timeout: float) -> tuple[int, dict]:
    """One POST to System One: (status, body); HTTP errors come back as bodies, not raises."""
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/v1/systemone",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:300]
        return e.code, {"detail": body}
    except (urllib.error.URLError, OSError) as e:
        # URLError and a raw socket error are the same story for the caller: no answer.
        raise JevError(f"systemone unreachable: {e}") from None
    except json.JSONDecodeError as e:
        # A gateway page with status 200 is not an answer, and must never reach the cache.
        raise JevError(f"systemone returned non-JSON: {e}") from None


def _validate_answer(body: object) -> dict:
    """Refuse anything the ranking cannot read, before it is cached or trusted.

    Without this, a 200 with a gateway page or a partial body is replayed forever and
    `probabilities_from_choice` fails far away from the actual cause.
    """
    if not isinstance(body, dict):
        raise JevError("systemone answer is not an object")
    answers = body.get("answers")
    if not isinstance(answers, dict):
        raise JevError("systemone answer has no `answers` object")
    choice = answers.get("best_explanation")
    if not isinstance(choice, dict) or not isinstance(choice.get("probabilities"), dict):
        raise JevError("systemone answer has no best_explanation.probabilities")
    for key in ("fits_anything", "explains_all"):
        node = answers.get(key)
        if not isinstance(node, dict) or not isinstance(node.get("noul"), (int, float)):
            raise JevError(f"systemone answer has no numeric {key}.noul")
    return body


class JevClient:
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str = DEFAULT_MODEL,
        cache_dir: Path | str = DEFAULT_CACHE_DIR,
        offline: bool = False,
        transport: Transport | None = None,
        timeout: float = 60.0,
    ) -> None:
        """Configure the client; `api_key` falls back to TYPESAFE_API_KEY, `base_url` to JEV_BASE_URL/ORDER_JEV_BASE_URL then the default, answers cache on disk."""
        self.api_key = api_key or os.environ.get("TYPESAFE_API_KEY", "")
        self.base_url = base_url or os.environ.get("JEV_BASE_URL") or os.environ.get("ORDER_JEV_BASE_URL") or DEFAULT_BASE_URL
        self.model = model
        self.cache_dir = Path(cache_dir)
        self.offline = offline
        self.timeout = timeout
        self._transport = transport

    def _cache_path(self, payload: dict) -> Path:
        """sha256 of the exact payload, so a changed state or question never reuses an answer."""
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()[:32]
        return self.cache_dir / f"{digest}.json"

    def system_one(self, state: dict, questions: dict) -> dict:
        """Cache hit, offline miss, or a live call -> the raw answer body."""
        payload = {"model": self.model, "state": state, "questions": questions}
        path = self._cache_path(payload)
        if path.exists():
            return _validate_answer(json.loads(path.read_text(encoding="utf-8")))
        if self.offline:
            raise JevError(f"offline and no cached answer for {path.name}")

        if self._transport is not None:
            status, body = self._transport(payload)
        else:
            if not self.api_key:
                raise JevError("TYPESAFE_API_KEY is not set")
            status, body = _http_transport(payload, self.api_key, self.base_url, self.timeout)
        if status != 200:
            raise JevError(f"systemone failed with HTTP {status}: {body.get('detail', body)}")

        body = _validate_answer(body)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        # tmp + replace: two parallel scenario runs must never leave a half-written answer.
        temporary = path.with_suffix(".part")
        temporary.write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)
        return body
