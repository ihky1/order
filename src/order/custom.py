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
from pathlib import Path

from .adapters import logfile
from .events import Event, timeline
from .runner import RunError, run_scenario
from .scenario import DISTRACTOR, Candidate, Scenario

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_UPLOAD_ROWS = 5000
MAX_BLAME_CHARS = 300
ALLOWED_SUFFIXES = (".csv", ".jsonl", ".json")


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


def build_scenario(events: tuple[Event, ...], blame: str, name: str) -> Scenario:
    """Events + the user's blame line -> an in-memory scenario; no truth is invented.

    The blame candidate carries `kinds=()` on purpose: it keeps the pool's kind-cover
    filter from suppressing the generated bursts, and it is the honest shape for a story
    that claims the window as a whole (`rank._stats` returns 0/0 for it). `parse` would
    reject this shape (it demands one `true` candidate), and that is correct - this
    scenario is built for a live run, not for scoring.
    """
    stamps = [e.timestamp for e in events]
    sources = tuple(sorted({e.source for e in events}))
    return Scenario(
        id=f"upload-{_slug(name)}-{uuid.uuid4().hex[:6]}",
        title=f"Your incident — {Path(name).name}",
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
    redact: bool = False,
) -> dict:
    """One upload -> one contract-valid result, run live; offline replay never applies to user data.

    There are no recorded caches for a file that arrived seconds ago, so `offline=False`
    is not a flag here: an offline server must refuse the upload endpoint instead.
    `redact` stays opt-in until its effect on the verdict is measured (#58): turning it on
    rewrites the prompt, so an unmeasured default could break a live demo.
    The transports are injection points for tests (and mirror `run_scenario`'s).
    """
    blame = (blame or "").strip()
    if not blame:
        raise RunError("the blame line is required — what did humans blame first?")
    if len(blame) > MAX_BLAME_CHARS:
        raise RunError(f"the blame line is {len(blame)} characters; keep it under {MAX_BLAME_CHARS}")
    events = parse_events(name, text)
    scenario = build_scenario(events, blame, name)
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
