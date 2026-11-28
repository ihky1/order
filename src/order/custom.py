"""Bring your own incident (#50): a user's event file plus one blame line -> a runnable scenario.

The user has no labeled ground truth, so the ephemeral scenario never invents one: their
blame line ("what did humans blame first?") becomes the obvious explanation and the only
seeded candidate - a distractor with no declared event kinds, exactly because a story like
"the deploy broke it" claims the whole window rather than a kind. With no seed kinds, the
anti-bias pool keeps every mechanically generated burst, and the blame row is scored by
Jev on its description alone (rarity/genericity 0 - there is nothing to measure). It must
never reach `order.evaluate`: without a `role: true` candidate `true_candidate` raises.
"""

from __future__ import annotations

import re
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from .adapters import logfile
from .events import Event, timeline
from .runner import RunError, run_scenario
from .scenario import DISTRACTOR, Candidate, Scenario

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_UPLOAD_ROWS = 5000
MAX_BLAME_CHARS = 300
MAX_SERVICE_CHARS = 80
ALLOWED_SUFFIXES = (".csv", ".jsonl", ".json")


class IncidentError(RunError):
    """A bad alert field: `field` names the one the sender must fix, and only that one."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field


def _stamp(raw: Any, field: str) -> datetime:
    """One ISO-8601 value -> a naive local timestamp; the bad field is named, never guessed.

    The core's events are naive wall time, so an offset is rejected rather than
    silently shifted into a zone the caller never chose.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise IncidentError(field, f"`{field}` is required (ISO-8601, e.g. 2026-11-28T14:00)")
    try:
        value = datetime.fromisoformat(raw.strip())
    except ValueError:
        raise IncidentError(field, f"`{field}` must be an ISO-8601 timestamp, got {raw!r}") from None
    if value.tzinfo is not None:
        raise IncidentError(field, f"`{field}` must be local wall time without an offset, got {raw!r}")
    return value


def parse_incident(payload: dict) -> dict:
    """An alert body -> the upload-form prefill; every bad field raises with its own name.

    `blame` is optional because a webhook often knows the window but not the human
    story; the form still requires it before a run, so nothing is guessed.
    """
    if not isinstance(payload, dict):
        raise IncidentError("body", "the alert body must be a JSON object")
    service = payload.get("service")
    if not isinstance(service, str) or not service.strip():
        raise IncidentError("service", "`service` is required (a non-empty string)")
    service = service.strip()
    if len(service) > MAX_SERVICE_CHARS:
        raise IncidentError("service", f"`service` is {len(service)} characters; keep it under {MAX_SERVICE_CHARS}")
    start = _stamp(payload.get("window_start"), "window_start")
    end = _stamp(payload.get("window_end"), "window_end")
    if end <= start:
        raise IncidentError(
            "window_end",
            f"`window_end` must be after `window_start` (got {start.isoformat()} -> {end.isoformat()})",
        )
    blame = payload.get("blame") or ""
    if not isinstance(blame, str):
        raise IncidentError("blame", "`blame` must be a string (what did humans blame first?)")
    blame = blame.strip()
    if len(blame) > MAX_BLAME_CHARS:
        raise IncidentError("blame", f"`blame` is {len(blame)} characters; keep it under {MAX_BLAME_CHARS}")
    return {
        "service": service,
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "blame": blame,
    }


def incident_url(incident: dict) -> str:
    """A prefilled board URL for an alert; `api=1` pins the request to the HTTP adapter.

    The window travels as `from`/`to` because the UI's names are short; the API's
    `window_start`/`window_end` would leak into the address bar.
    """
    return "/?" + urlencode(
        {
            "api": "1",
            "service": incident["service"],
            "from": incident["window_start"],
            "to": incident["window_end"],
            "blame": incident["blame"],
        }
    )


def _slug(name: str) -> str:
    """Filename -> a safe scenario-id fragment; an unusable name becomes 'incident'."""
    stem = Path(name).stem.lower()
    slug = re.sub(r"[^a-z0-9]+", "-", stem).strip("-")[:32]
    return slug or "incident"


def parse_events(name: str, text: str) -> tuple[Event, ...]:
    """Uploaded file text -> events; any malformed row fails the upload with its line number.

    The generic adapter skips bad rows with a note (one broken line must not drop its
    neighbours in a fetched log), but an upload is a finished artifact: silently analyzing
    a file the user believes is complete is worse than asking them to fix row 17.
    """
    if len(text.encode("utf-8")) > MAX_UPLOAD_BYTES:
        raise RunError(f"upload is over the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit")
    suffix = Path(name).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise RunError(f"unsupported event file {name!r}; expected .csv or .jsonl")

    with tempfile.TemporaryDirectory() as raw:
        path = Path(raw) / f"upload{suffix}"
        path.write_text(text, encoding="utf-8")
        events, problems = logfile.load_all(path, source_name=Path(name).stem)

    if problems:
        shown = "; ".join(problems[:3])
        more = f" (+{len(problems) - 3} more)" if len(problems) > 3 else ""
        raise RunError(f"{name}: {len(problems)} broken row(s) — fix them and re-upload: {shown}{more}")
    if not events:
        raise RunError(f"{name}: no events found — every row needs timestamp/source/entity/kind/message/record_id")
    if len(events) > MAX_UPLOAD_ROWS:
        raise RunError(f"{name}: {len(events)} events is over the {MAX_UPLOAD_ROWS}-row limit")
    try:
        return timeline(events)
    except ValueError as e:  # duplicate record ids: one citation would answer for two events
        raise RunError(f"{name}: {e}") from None


def build_scenario(events: tuple[Event, ...], blame: str, name: str, service: str | None = None) -> Scenario:
    """Events + the user's blame line -> an in-memory scenario; no truth is invented.

    The blame candidate carries `kinds=()` on purpose: it keeps the pool's kind-cover
    filter from suppressing the generated bursts, and it is the honest shape for a story
    that claims the window as a whole (`rank._stats` returns 0/0 for it). `parse` would
    reject this shape (it demands one `true` candidate), and that is correct - this
    scenario is built for a live run, not for scoring. An alert's `service` labels the
    board; it never becomes a candidate, because a service name claims nothing.
    """
    stamps = [e.timestamp for e in events]
    sources = tuple(sorted({e.source for e in events}))
    label = f"Your incident — {service}" if service else f"Your incident — {Path(name).name}"
    return Scenario(
        id=f"upload-{_slug(name)}-{uuid.uuid4().hex[:6]}",
        title=label,
        sources=sources,
        start=min(stamps),
        end=max(stamps),
        obvious_explanation=blame,
        candidates=(Candidate(id="obvious-blame", description=blame, role=DISTRACTOR, kinds=()),),
        evidence=(),
        domain="custom",
        domain_label="your data",
        description=f"Uploaded from {Path(name).name}; the blame line is the user's, the candidates are generated from the window.",
    )


def run_upload(
    name: str,
    text: str,
    blame: str,
    *,
    cache_dir: str | Path = Path("data/cache"),
    jev_transport=None,
    llm_transport=None,
    redact: bool = True,
    service: str | None = None,
    window_start: str | None = None,
    window_end: str | None = None,
) -> dict:
    """One upload -> one contract-valid result, run live; offline replay never applies to user data.

    There are no recorded caches for a file that arrived seconds ago, so `offline=False`
    is not a flag here: an offline server must refuse the upload endpoint instead.
    `redact` is on by default: user logs carry addresses and tokens, and the measurement in
    `docs/redaction.md` (#67) found no paired window whose cause changed because of it -
    only the model's own sampling moves.
    `window_start`/`window_end` trim the file to an alert's window: an export often covers
    more than the incident, and a burst outside it was never part of the claim. An empty
    window fails with its bounds named instead of analyzing nothing.
    The transports are injection points for tests (and mirror `run_scenario`'s).
    """
    blame = (blame or "").strip()
    if not blame:
        raise RunError("the blame line is required — what did humans blame first?")
    if len(blame) > MAX_BLAME_CHARS:
        raise RunError(f"the blame line is {len(blame)} characters; keep it under {MAX_BLAME_CHARS}")
    events = parse_events(name, text)
    if window_start or window_end:
        start = _stamp(window_start, "window_start") if window_start else None
        end = _stamp(window_end, "window_end") if window_end else None
        if start and end and end <= start:
            raise IncidentError(
                "window_end",
                f"`window_end` must be after `window_start` (got {start.isoformat()} -> {end.isoformat()})",
            )
        events = timeline(events, start, end)
        if not events:
            raise IncidentError(
                "window_start",
                f"no events between {window_start or 'the file start'} and {window_end or 'the file end'}",
            )
    scenario = build_scenario(events, blame, name, service=(service or "").strip() or None)
    return run_scenario(
        scenario,
        events=events,
        offline=False,
        cache_dir=cache_dir,
        options={"noise": True, "distractor": True, "source": "all", "breakCitation": False},
        jev_transport=jev_transport,
        llm_transport=llm_transport,
        redact=redact,
    )
