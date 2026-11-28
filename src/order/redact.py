"""Redact addresses and secrets from anything about to leave the machine (#58).

One `Redactor` per run keeps placeholders stable: the same value always becomes the same
`<kind:n>`, so two hosts stay distinguishable to the model while neither address is sent.
The layer is a mitigation, not a guarantee — prose and unknown formats can still leak.
"""

from __future__ import annotations

import re
from typing import Any

# A placeholder this layer wrote; `restore` is the only thing that puts the raw value back.
PLACEHOLDER = re.compile(r"<(?:url|email|ip|uuid|token|id):\d+>")

# Ordered: a credential URL is rewritten before its IP, a UUID before the digit runs inside it.
RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("url", re.compile(r"\b[a-z][a-z0-9+.\-]*://[^\s/@:]+:[^\s/@]+@\S+", re.IGNORECASE)),
    ("email", re.compile(r"\b[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+\b")),
    ("ip", re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")),
    ("uuid", re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE)),
    ("token", re.compile(r"\b(?:[Bb]earer\s+|(?:token|api[_-]?key|apikey|secret|password)\s*[=:]\s*)\S+")),
    ("id", re.compile(r"\b\d{7,}\b")),
)


class Redactor:
    """Stable placeholders and per-kind counts for one run; not reusable across runs."""

    def __init__(self) -> None:
        self._seen: dict[str, str] = {}
        self._reverse: dict[str, str] = {}
        self._counts: dict[str, int] = {}

    def text(self, value: str) -> str:
        """Apply every rule in order; a placeholder is not re-matched by a later rule."""
        for kind, pattern in RULES:
            value = pattern.sub(lambda m, k=kind: self._slot(k, m.group(0)), value)
        return value

    def value(self, obj: Any) -> Any:
        """The same redaction over a JSON-ish payload, keys included.

        Keys matter: a candidate id is `{kind}:{entity}`, and that id is a Jev criteria key.
        Redacting values only left the host in the prompt (#61).
        """
        if isinstance(obj, str):
            return self.text(obj)
        if isinstance(obj, dict):
            return {self.text(key) if isinstance(key, str) else key: self.value(item) for key, item in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [self.value(item) for item in obj]
        return obj

    def restore(self, obj: Any) -> Any:
        """Put the real values back into a model's answer, keys included; unknown slots survive.

        Everything downstream compares real ids: `_probabilities` keys on the hypothesis id and
        `parse_verification` rejects an unknown `hypothesis_id`, so an unrestored answer is a
        false mismatch, not a wrong answer.
        """
        if isinstance(obj, str):
            return PLACEHOLDER.sub(lambda m: self._reverse.get(m.group(0), m.group(0)), obj)
        if isinstance(obj, dict):
            return {
                self.restore(key) if isinstance(key, str) else key: self.restore(item)
                for key, item in obj.items()
            }
        if isinstance(obj, (list, tuple)):
            return [self.restore(item) for item in obj]
        return obj

    def report(self) -> dict[str, int]:
        """Replacements per kind, sorted; empty means nothing matched (not that nothing leaked)."""
        return {kind: self._counts[kind] for kind in sorted(self._counts)}

    def _slot(self, kind: str, raw: str) -> str:
        """One placeholder per distinct value, numbered in first-seen order."""
        slot = self._seen.get(raw)
        if slot is None:
            self._counts[kind] = self._counts.get(kind, 0) + 1
            slot = self._seen[raw] = f"<{kind}:{self._counts[kind]}>"
            self._reverse[slot] = raw
        return slot
