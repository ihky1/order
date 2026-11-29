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
from .noise import UNRELATED_KIND
from .rank import Ranked
from .scenario import Scenario
from .state import render

DEFAULT_BASE_URL = "https://api.telit-hackathon2026.com/v1"
DEFAULT_MODEL = "gpt-oss-120b"
MAX_CANDIDATES = 5

ChatTransport = Callable[[list[dict], str, str, str, float], str]
Prepare = Callable[[list[dict]], list[dict]]
Restore = Callable[[object], object]


class VerificationError(RuntimeError):
    pass


class NoConfirmedCause(VerificationError):
    """The ranking refused every confirmation the model could defend; the answer is "no cause".

    Raised only when the last refusal is a `locked` candidate: the model may not confirm a story
    Jev scored as not accounting for the window, and the repair prompt already told it to pick a
    candidate the events leave standing. Two attempts later there is nothing it is allowed to
    confirm, which is a verdict, not a crash (#79). A guard that fails on evidence - a missing
    citation, a circular chain - still raises `VerificationError`: that is a broken answer, not a
    finding.
    """

    def __init__(self, message: str, hypothesis_id: str = "") -> None:
        """Carry the blocked candidate so the rejection can name what it refused."""
        super().__init__(message)
        self.hypothesis_id = hypothesis_id


@dataclass(frozen=True)
class Verification:
    hypothesis_id: str
    verdict: str
    confidence: float
    rejected: tuple[str, ...]
    claims: tuple[Claim, ...]
    discriminator: str | None = None
    # Set only when no model was asked at all: `rejected` normally means "the model tried and
    # failed", and the result must not claim a falsification that never happened.
    note: str = ""

    @property
    def explained(self) -> bool:
        """True only for `confirmed`: a rejection is a finding, not a failure of the run."""
        return self.verdict == "confirmed"


VERDICTS = {"confirmed", "rejected"}


def build_messages(
    scenario: Scenario,
    ranked: Sequence[Ranked],
    events: Sequence[Event],
    falsified: Sequence[str] = (),
) -> tuple[list[dict], dict[str, str]]:
    """System + user prompt, plus the [n] -> record_id map the answer is translated through."""
    window = render(scenario, tuple(events), scenario.evidence)
    # The candidate's `kinds` stay out of the prompt: a listed kind set reads as "what the cause
    # explains", so the model overrides the ranking on any event of another kind (#78; measured on
    # checkout-cache: 2/2 runs right without this line, 2/2 wrong with it). The guards still check
    # kinds; the model must reason, not read a list.
    candidates = "\n".join(
        f"- {r.id}: p={r.p:.2f}, rarity={r.rarity:.2f}, genericity={r.genericness:.2f}"
        for r in ranked[:MAX_CANDIDATES]
    )
    timing = "\n".join(window["state"]["events"])
    refutations = [f"- {r.id}: {r.refuted}" for r in ranked if r.refuted]
    findings = "\n".join(refutations) if refutations else "- none"
    already = (
        f"Already falsified in this run (do not pick again): {', '.join(falsified)}\n\n"
        if falsified
        else ""
    )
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
                "Each timeline line starts with a bracketed number and a time of day; the window "
                "header gives the date. `record_id` and `discriminator` must be such a number "
                "copied from the timeline. `effect_at` is the time of the consequence named in "
                "`claim`, written as the header date plus a time of a later timeline line. The "
                "cited record is the evidence, so `effect_at` is always later than that record: "
                "cite the record that proves the cause happened, and name the later event it "
                "produced.\n"
                "A confirmed chain cites at least two different records: one that supports your "
                "pick, and one that rules out the next-ranked candidate. `claim` says what each "
                "record proves, so a reader can check it without re-deriving it. Never cite a "
                "record from the unrelated incident: it explains none of the candidates.\n"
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
                f"{already}"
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
    except (urllib.error.URLError, OSError) as e:
        raise VerificationError(f"llm unreachable: {e}") from None
    except json.JSONDecodeError as e:
        raise VerificationError(f"llm returned non-JSON: {e}") from None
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
        """Cache hit, offline miss, or one completion.

        A cache file that does not parse is a **miss** while online (the answer is fetched again
        and the file rewritten). Offline it raises `VerificationError` naming the file: there is
        nothing left to fall back to, and a raw `KeyError` would escape the repair loop.
        """
        path = self._cache_path(messages)
        if path is not None and path.exists():
            cached = _read_cached(path)
            if cached is not None:
                return cached
            if self.offline:
                raise VerificationError(
                    f"offline and cached reasoning answer {path.name} is unreadable"
                )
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
            # tmp + replace, like jev.py: a crash must not leave a half-written answer to be read.
            temporary = path.with_suffix(".part")
            temporary.write_text(
                json.dumps({"model": self.model, "content": content}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            temporary.replace(path)
        return content


def _read_cached(path: Path) -> str | None:
    """The cached answer text, or None when the file is unreadable or is not an answer."""
    try:
        content = json.loads(path.read_text(encoding="utf-8"))["content"]
    except (OSError, json.JSONDecodeError, KeyError, TypeError):
        return None
    return content if isinstance(content, str) else None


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
    """Bracketed timeline numbers -> record ids; a number that is not a rendered line is an error.

    `id_map` holds only the lines the model was shown, so an invented number cannot resolve to a
    real record the prompt never contained. Anything not a pure number is left for `validate_chain`.
    """

    def resolve(number: str, where: str) -> str:
        """One bracket number -> record id, or an error naming the line that was never shown."""
        if number in id_map:
            return id_map[number]
        if number.isdigit():
            raise VerificationError(
                f"{where}: cited [{number}], which is not one of the {len(id_map)} timeline lines "
                "shown; copy a bracket number from the timeline"
            )
        return number

    claims = tuple(
        Claim(c.text, resolve(c.record_id, f"chain[{i}]"), c.effect_at)
        for i, c in enumerate(verification.claims)
    )
    discriminator = verification.discriminator
    return Verification(
        hypothesis_id=verification.hypothesis_id,
        verdict=verification.verdict,
        confidence=verification.confidence,
        rejected=verification.rejected,
        claims=claims,
        discriminator=None if discriminator is None else resolve(discriminator, "discriminator"),
    )


def _check_override(
    verification: Verification,
    ranked: Sequence[Ranked],
    events: Sequence[Event],
    locked: Sequence[str] = (),
) -> None:
    """Bias guard: no confirmation of the story Jev rejected, and no silent override of the ranking.

    `locked` holds the candidates whose explanation Jev already scored as insufficient for the
    window (`explains_all` at or below the too-easy threshold), so confirming one contradicts the
    ranking the answer itself rests on. This is the exact hole the kind test leaves: when the
    obvious story's kinds are disjoint from the top's, every event of its own kind "discriminates"
    (measured on checkout-cache: the distractor won 6 of 6 live runs while the prompt listed the
    top candidate's kinds). Elsewhere "explains" is the candidate's declared `kinds`: a
    discriminator must be an event whose kind the pick covers and the top-ranked candidate does
    not. The reasoner cannot just assert separation.
    """
    if verification.verdict != "confirmed":
        return  # rejecting a candidate is never an override: nothing is being asserted as the cause
    if verification.hypothesis_id in locked:
        raise NoConfirmedCause(
            f"Jev scored the explanation behind {verification.hypothesis_id!r} as not accounting "
            "for this window, so no answer may confirm it; confirm the candidate its events leave "
            "standing instead",
            verification.hypothesis_id,
        )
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
    if verification.discriminator not in {claim.record_id for claim in verification.claims}:
        raise VerificationError(
            f"discriminator {verification.discriminator!r} is not cited in the chain; an override "
            "must rest on a record the answer shows"
        )
    # shortcut: proves the top does not cover this event, not that the pick is the only cause.
    # Upgrade to per-candidate predicted-vs-observed checks if scenario authors need it.


def _check_refuted(verification: Verification, ranked: Sequence[Ranked]) -> None:
    """Refuse to confirm a pick whose own evidence is temporally impossible in this window."""
    if verification.verdict != "confirmed":
        return
    pick = next((r for r in ranked if r.id == verification.hypothesis_id), None)
    if pick is not None and pick.refuted:
        raise VerificationError(
            f"{pick.id!r} is temporally impossible in this window: {pick.refuted}"
        )


def _check_chain(verification: Verification) -> None:
    """A confirmation needs two different cited records: one observation is not a chain.

    Two claims that both cite the same record look longer without showing anything new, so the
    count is over distinct ids. A single claim cannot show that anything followed the cause, so
    the answer is refused and the model gets its one repair attempt. Rejections are exempt: one
    falsifying record can be enough.
    """
    if verification.verdict != "confirmed":
        return
    if len({claim.record_id for claim in verification.claims}) < 2:
        raise VerificationError(
            "a confirmation needs at least two different cited records, one for the cause and "
            f"one for what followed it (got {len(verification.claims)})"
        )


def _check_effect(
    verification: Verification,
    ranked: Sequence[Ranked],
    events: Sequence[Event],
    scenario: Scenario,
) -> None:
    """A confirmation must cite at least one effect the picked cause does not itself emit (#76).

    The cause's own lines prove the cause happened; they say nothing about what followed, so a
    chain of only those kinds is circular and is refused. Background and injected `unrelated`
    kinds are not evidence, so they do not count as the required effect. When the window's only
    failing kinds are the pick's own (a symptom that is its own kind, e.g. auth failures or disk
    errors), there is no effect to demand and the guard steps aside.
    """
    if verification.verdict != "confirmed":
        return
    pick = next((r for r in ranked if r.id == verification.hypothesis_id), None)
    if pick is None:
        return
    failing = {
        event.kind
        for event in events
        if event.kind not in pick.kinds
        and event.kind not in scenario.background_kinds
        and event.kind != UNRELATED_KIND
        and event.source != "unrelated"
    }
    if not failing:
        return
    index = by_record(events)
    cited = [index[claim.record_id] for claim in verification.claims if claim.record_id in index]
    if any(event.kind not in pick.kinds for event in cited):
        return
    examples = ", ".join(repr(kind) for kind in sorted(failing)[:4])
    raise VerificationError(
        f"confirmation of {pick.id!r} cites only its own kinds {list(pick.kinds)}; "
        f"a confirmation needs at least one cited record of another failing kind ({examples})"
    )


def _check_rival(
    verification: Verification,
    ranked: Sequence[Ranked],
    events: Sequence[Event],
) -> None:
    """A confirmation must reject the next-ranked candidate and cite what it cannot explain.

    The ranker already penalises the obvious story, but a chain of shared symptoms supports every
    candidate equally, and naming the rival is the difference between "it fits" and "the other
    story does not". When the pick declares a kind the next-ranked candidate does not cover, one
    such record has to be cited; otherwise the answer asserts a separation its citations never
    show. If the rival covers every picked kind there is nothing to cite, so only the rejection
    is required. An override is left to `_check_override`, which demands its discriminator.
    """
    if verification.verdict != "confirmed" or len(ranked) < 2:
        return
    pick = next((r for r in ranked if r.id == verification.hypothesis_id), None)
    if pick is None or pick.id != ranked[0].id:
        return
    rival = ranked[1]
    present = {event.kind for event in events}
    # A rival with no record of its own kind in this window is unsupported already: there is
    # nothing it explains, so a confirmation need not cite a record against it (the Hadoop
    # benchmark refused four network windows here over a disk-full story the log never supports).
    if not (set(rival.kinds) & present):
        return
    # The pick may declare a kind the window never shows - disk_full's `disk_error` is absent from
    # 8 of 9 disk-full runs. Demanding that citation made the answer unprovable, not wrong.
    distinctive = (set(pick.kinds) - set(rival.kinds)) & present
    if not distinctive:
        return
    index = by_record(events)
    cited = {index[c.record_id].kind for c in verification.claims if c.record_id in index}
    if distinctive & cited:
        return
    raise VerificationError(
        f"confirmation of {pick.id!r} never cites evidence against {rival.id!r}: it needs a "
        f"record of kind {sorted(distinctive)}, which {rival.id!r} does not cover"
    )


def _check_grounded(verification: Verification, events: Sequence[Event]) -> None:
    """A confirmation must place one effect after its evidence, at a time the window contains.

    `effect_at` is model-reported, so when the prompt let it equal the cited record's own time
    every claim passed the precedence check by construction and proved nothing. One strictly
    later, real timeline time makes the ordering a claim about the incident. A cited `unrelated`
    record is refused too: the injected incident explains none of the candidates.
    """
    if verification.verdict != "confirmed":
        return
    index = by_record(events)
    for claim in verification.claims:
        event = index.get(claim.record_id)
        if event is not None and event.kind == UNRELATED_KIND:
            raise VerificationError(
                f"chain cites {claim.record_id!r} from the unrelated incident; it is not evidence "
                "for any candidate"
            )
    times = {event.timestamp.replace(microsecond=0) for event in events}
    if any(
        claim.effect_at is not None
        and claim.record_id in index
        and claim.effect_at.replace(microsecond=0)
        > index[claim.record_id].timestamp.replace(microsecond=0)
        and claim.effect_at.replace(microsecond=0) in times
        for claim in verification.claims
    ):
        return
    raise VerificationError(
        "a confirmation needs one claim whose `effect_at` is a later timeline event: the cited "
        "record proves the cause, the later event is what followed it"
    )


def _ask(
    scenario: Scenario,
    ranked: Sequence[Ranked],
    events: Sequence[Event],
    llm: LLMClient,
    attempts: int,
    falsified: Sequence[str],
    prepare: Prepare | None = None,
    restore: Restore | None = None,
    locked: Sequence[str] = (),
) -> Verification:
    """One candidate pool: ask, check mechanically, re-ask once with the error as feedback.

    `llm.chat` sits inside the `try` on purpose: a 429 or a network blip gets the same one
    repair attempt as a malformed answer instead of killing the run.
    """
    messages, id_map = build_messages(scenario, ranked, events, falsified)
    last_error = ""
    blocked_id = ""  # the pick of the last attempt, when the only refusal was the lock
    for attempt in range(attempts):
        answer = None
        try:
            answer = llm.chat(prepare(messages) if prepare else messages)
            data = _parse_json(answer)
            if restore is not None:
                # The prompt held placeholders, so the id the model chose has to be mapped back
                # before `parse_verification` can recognise it (#61).
                data = restore(data)
            verification = parse_verification(data, ranked)
            verification = _translate(verification, id_map)
            errors = validate_chain(verification.claims, events)
            if errors:
                raise VerificationError("; ".join(errors))
            _check_chain(verification)
            _check_refuted(verification, ranked)
            _check_override(verification, ranked, events, locked)
            _check_effect(verification, ranked, events, scenario)
            _check_rival(verification, ranked, events)
            _check_grounded(verification, events)
            return verification
        except VerificationError as e:
            last_error = str(e)
            blocked_id = e.hypothesis_id if isinstance(e, NoConfirmedCause) else ""
            if attempt == attempts - 1:
                break
            repair = [
                {
                    "role": "user",
                    "content": f"That answer is invalid: {last_error}. Return the same JSON shape and nothing else.",
                }
            ]
            if answer is not None:
                repair.insert(0, {"role": "assistant", "content": answer})
            messages = messages + repair
    if blocked_id:
        raise NoConfirmedCause(last_error, blocked_id)
    raise VerificationError(f"verification failed after {attempts} attempts: {last_error}")


def verify(
    scenario: Scenario,
    ranked: Sequence[Ranked],
    events: Sequence[Event],
    llm: LLMClient,
    attempts: int = 2,
    candidates_to_try: int = 2,
    prepare: Prepare | None = None,
    restore: Restore | None = None,
    locked: Sequence[str] = (),
) -> Verification:
    """Falsify the top candidate; if it is rejected, ask about the next one (max two).

    A rejection is an answer, not a dead end: when every candidate is rejected, the
    best-ranked rejection is returned with its reason instead of raising. `prepare` rewrites
    the outgoing messages last — after the prompt is built, before the cache key is taken (#58).
    `locked` candidates come from the ranking, not the model, so no answer may confirm them.
    """
    ordered = list(ranked)
    if not ordered:
        raise VerificationError("nothing to verify: the candidate list is empty")
    first_rejection: Verification | None = None
    for index in range(min(candidates_to_try, len(ordered))):
        try:
            verification = _ask(
                scenario,
                ordered[index:],
                events,
                llm,
                attempts,
                falsified=tuple(r.id for r in ordered[:index]),
                prepare=prepare,
                restore=restore,
                locked=locked,
            )
        except NoConfirmedCause as e:
            # Nothing in the pool may be confirmed, so the pool's honest answer is "no cause".
            # The next pool holds only more locked candidates: a third call would be theatre.
            return Verification(
                hypothesis_id=e.hypothesis_id,
                verdict="rejected",
                confidence=0.0,
                rejected=(e.hypothesis_id,) if e.hypothesis_id else (),
                claims=(),
            )
        except VerificationError:
            if first_rejection is not None:
                return first_rejection  # keep the answer we already have
            raise
        if verification.verdict != "rejected":
            return verification
        if first_rejection is None:
            first_rejection = verification
    return first_rejection
