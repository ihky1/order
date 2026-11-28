# Order — product roadmap

Status: **hackathon prototype**, demo-day polish in flight. This document is the direction *after*
demo day; it adds no scope to the demo itself. Phase 0 lists the work that is already open and
owned; Phase 1 issues were created from this document.

## What exists today

| Piece | State |
|---|---|
| Pipeline | adapters -> canonical events -> System 1 (Jev) -> anti-bias rank -> System 2 falsification -> cited verdict |
| Datasets | CIC-IDS2017 (network flows, 3 windows) and LogHub Hadoop (MapReduce logs, 1 window) |
| Scenarios | 5 committed: `tuesday-ssh`, `wednesday-slowloris`, `thursday-web`, `checkout-cache`, `hadoop-disk-full` |
| Input | `scenarios/<id>.json` (authored) and **bring your own incident** (#50: events file + one blame line, ephemeral scenario) |
| Output | one JSON contract consumed by the CLI and the board; every citation resolves to a record |
| Reproducibility | recorded `data/cache`, `--offline` replay, deterministic render, six suites |
| UI | 3-panel board (obvious / ranked / verified), window view, record drawer, guide, permalink, trust badge, upload |

## The product in one paragraph

A **diagnostic workspace for incidents**: a human states the explanation everyone already believes
(the alert, the runbook), the system tests it against a fixed, noisy window of normalized events
from several sources, ranks competing causes with a computed anti-bias score, forces a reasoning
model to try to *falsify* the leader, and returns a verdict where every claim opens the raw record.
When the data cannot separate the candidates, it says so. Same input, same output — an artifact you
can attach to a postmortem.

## Who it is for

1. **On-call SRE / platform engineer (primary).** Has an alert and a first guess; needs to know
   within minutes whether the guess survives the data, and what in the data contradicts it.
2. **Observability / integration engineer (builder).** Connects sources, maps fields, owns the
   hypothesis templates for their services. Without this person, the product has no data.
3. **Incident reviewer / postmortem author (reader).** Needs a checkable chain — not a chat log —
   to attach to the incident record.

**Not the user:** someone who uploads an archive and asks a free-text question. Without a window,
sources and a candidate set, the system degenerates into an LLM chat with unverifiable answers.

## What it promises — and refuses

**Promises:** a cause the data can prove, or an explicit "no confirmed cause"; every claim cited to a
record; robustness under noise and under a bad "obvious" story; replayable results.

**Refuses:** auto-remediation, log search/storage, multi-tenant SaaS before the privacy story,
free-text answers without candidates, and "we always find the cause" (see the Hadoop machine-down
counterexample in #47).

## Phase 0 — demo day (open, already owned)

Do not add scope here. These make the existing story land:

| Issue | Owner | State |
|---|---|---|
| #43 third demo lane: raw Jev | WalkerIvan | open |
| #44 Jev's window-level answers on the board | WhatTheMeg | closed |
| #45 token budget is violated by every network window | ihky1 | closed `da6a479` |
| #46 Windows loopback flake in `check_transports` | ihky1 | closed `da6a479` |
| #48 guided first run | WhatTheMeg | closed |
| #49 plain-language tooltips | WhatTheMeg | closed |
| #50 bring your own incident | WhatTheMeg | closed |
| #51 permalink, trust badge, 3-column layout | WhatTheMeg | open |

## Phase 1 — product MVP (weeks, issues created)

The goal: a stranger with a real incident can go from their data to a cited verdict without reading
this repository, and the team can prove the quality did not regress.

| Work | Outcome | Owner | Issue |
|---|---|---|---|
| Hypothesis workbench | the "question" step is editable: obvious story + candidates, not a hand-written JSON | WhatTheMeg | #52 |
| Evidence explorer | see the exact 60-line window the model scored, every citation highlighted | WhatTheMeg | #53 |
| Verdict report | one-click Markdown artifact for the ticket/postmortem, incl. the no-cause case | WhatTheMeg | #54 |
| Quality scoreboard | one command: top-1, citation validity, rejection rate, cost, over all labeled windows | WalkerIvan | #55 |
| Stability run | the verdict re-tested under duplicates, skew, a dropped source and no distractor | ihky1 | #56 closed `da6a479` |

Phase 1 is done when all five exist and a person outside the team completes the loop without help.
Stability landed first: `checkout-cache` holds 4 of 4, `hadoop-disk-full` 3 of 3 (`drop_source`
skipped, one source), both replayable with `--stability --offline`. The "no confirmed cause" case
landed in `c47d114` (`scenarios/no-cause.json`, on the board and floored by the scoreboard):
the truth is not in the pool, so the recorded answer is a refusal, not a wrong name.

## Phase 2 — production (months)

Gated on Phase 1. The three near-term items below are already issued (#57-#59) because they block
any external pilot; the rest stay unissued until Phase 1 settles. Redaction shipped in `da6a479`
(#58) and is now measured (#67, `f071c8c`, `docs/redaction.md`): live on all five windows, no
paired window changed its cause because of it, and `run_upload` defaults to `redact=True` — the
UI's "Run my incident" sends `<ip:n>`, not the user's addresses. The recorded demo lane keeps it
opt-in, because its caches are pinned to the unredacted payload.

- **Privacy before the prompt.** Redaction of emails/IPs/tokens/IDs before anything leaves the
  machine, and a self-hosted model option. Hard blocker for any external pilot. (#58, #67)
- **Connectors by configuration.** Declarative source + field map instead of a Python adapter;
  file/HTTP first, then Loki/Elastic/OTel. (#59)
- **Alert intake.** Webhook/PagerDuty/Slack -> prefilled incident (service, window, obvious story).
  `POST /api/incident` shipped in `a3b22e3`; the form prefills and never auto-runs.
- **Incident integrations.** Jira/PagerDuty export, permalink to a frozen run, ownership.
- **Library and regression.** Save a scenario, rerun it after the fix ("did the cause disappear?"),
  keep the confirmed label; the labeled corpus is the moat.
- **Scale.** Windows of 10^5+ events without sending a 60-line excerpt that hides the cause;
  aggregation and per-source quotas with measured accuracy.
- **Accessibility hardening**: keyboard, live announcements, focus-visible explanations and
  grayscale-safe semantics (#57). The 3-column layout verification stays with #51.
- **Evaluation beyond public datasets.** Truth exists for CIC-IDS/Hadoop; user data has none.
  Decide how the product reports confidence without ground truth (stability, falsification,
  citation coverage — never a fake accuracy number).

## Success metrics

**Phase 1**
- time from data to first verdict <= 5 min for a 5k-row upload;
- 100% of rendered citations resolve; zero unsupported claims on screen;
- top-1 on every labeled window whose truth has a distinguishing signature, plus one recorded
  "no confirmed cause" case;
- the verdict holds under >= 3 of 4 perturbations, and the result says which one broke it;
- a committed quality artifact, compared run to run, with a hard floor that fails the build.

**Phase 2**
- median time-to-cause on pilot incidents (before/after);
- share of verdicts with at least one discriminating citation;
- cost per run and per confirmed incident;
- calibration: promised confidence vs observed hit rate (requires labels).

## Deliberate non-goals

- Becoming a log store or search engine (we read a window, we do not own the data).
- Replacing the on-call's judgment: the product frames and tests hypotheses, it does not page anyone.
- Auto-remediation.
- A chat box as the primary interface.
- "Accuracy" on unlabeled user data.

## Risks and open questions

1. **Privacy.** A 60-line excerpt goes to a hosted System One today. Uploads now redact by default
   (#67), which covers the addresses we know how to find; free text and unknown formats can still
   leak, and a self-hosted model is the only complete answer. This remains the largest product risk.
2. **Hypothesis authoring is the hard UX.** Too much freedom produces unusable hypotheses; too
   little turns the product back into a fixed demo. Phase 1 must find the middle.
3. **Accuracy ceiling.** When the true cause has no distinguishing signature, the salient generic
   story wins (Hadoop machine down: 0.39 truth vs 0.61 OOM). The promise must stay "provable cause",
   not "any cause".
4. **No truth for user data.** Without labels, quality can only be argued through stability,
   falsification and citation coverage.
5. **Model drift vs recorded caches.** Replays are deterministic only against the recorded model
   version, and the measurement behind #67 showed System 1's answer is sampled even at one version:
   a fresh unredacted run moved on 2 of 5 windows. A product needs versioned runs, a "live" badge,
   and a stability sample rather than a single draw.

## How this document is maintained

One row per work item; the issue is the source of truth for the *how*. When an issue closes, update
its row with the commit that proves it. Do not add Phase 0 scope here.
