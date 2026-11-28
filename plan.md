# Order — Implementation Plan

**Challenge: "Dr. House"** — find the hidden root cause when the first explanation looks obvious.
Connect diverse, seemingly unrelated data, challenge the superficial hypothesis, separate signal
from noise, and back the conclusion with an explainable chain of evidence.

---

## 1. Core Concept & Dual-Process Architecture

Two systems, borrowed from dual-process theory: a fast screener proposes, a slow reasoner verifies.

### System 1 — fast intuitive screening & candidate retrieval

**Model: [Jev](https://docs.typesafe.ai) (TypeSafe System One API)** — a hosted System One model
that answers typed questions about a supplied state with calibrated probabilities. No GPU, no
local inference, no model server: one HTTPS call per failure window.

- **How we call it:** `POST https://api.typesafe.ai/v1/systemone`, `Authorization: Bearer
  $TYPESAFE_API_KEY`, `model: jev-latest`. State is a structured failure window; every question is
  answered in one request, in parallel, with the state paid once.
- **Questions per window** (named, so answers map back by key):
  - `best_explanation` — a `choice` over the candidate root causes, each described by when it
    applies; option names are descriptive (`disk_full`, `expired_tls_cert`, `bad_deploy`), never
    `A`/`B`/`C`.
  - `fits_anything` — a `noul`: "Does any candidate explain the events in `window`?" Catches the
    case where the real cause is not in the candidate list; a low value means widen the pool.
  - `explains_all` — a `noul` on the obvious explanation: would it alone account for every event
    in the window? An easy "yes" is the anti-bias alarm.
- **State design:** named fields (`window`, `events[]` with `timestamp`, `source`, `entity`,
  `message`, plus `obvious_explanation`), only what a person would need to judge the window.
  ~1.5k tokens per window; long-context requests need the `TypeSafe-Danger-Zone-Long-Context`
  header, so we stay small instead.
- **Who generates candidates:** our code, from event-type templates plus entity/time proximity. Jev
  judges a shortlist; it is not a retriever and never sees the raw firehose.
- **Anti-bias layer (ours, not Jev's):** Jev gives alignment, not novelty. Final ranking is
  `log p_Jev + λ·rarity − μ·genericness`, where rarity is inverse document frequency of the
  candidate's supporting event types and genericness penalizes candidates matching a large share of
  the timeline. Plus an explicit rule: `explains_all > 0.7` while a rare candidate holds
  `p > 0.2` marks the window as "too-easy" and promotes the rare candidate for System 2.
- **Reading answers:** top `choice` option by default; for `noul`, > 0.7 reads yes, < 0.3 no, the
  band between means undecided and gets its own row in the logic. `confidence` is never a gate.
- **Failure handling:** an API error is an error, never "no explanation". Responses are cached per
  scenario so the demo replays without the network.
- **Secrets:** `TYPESAFE_API_KEY` lives in `.env` (git-ignored), server-side only — never in the
  demo frontend, never in a committed file.
- **Fallback:** if the API is unavailable, self-hosted CLM-8B behind the same scoring interface
  (needs a GPU box; see git history for the research).
- **Output:** a short list of candidate root causes, each with the events that pulled it up and a
  score breakdown (Jev probability, rarity, temporal proximity).

### System 2 — hypothesis verification & explainability

- **Model:** the local AI API / model endpoint's reasoning model (OpenAI-compatible chat endpoint).
- **What it does:** takes the top System 1 candidates plus the surrounding timeline and:
  - states the **obvious hypothesis** and actively tries to falsify it;
  - tests **alternative hypotheses** against the same evidence;
  - checks **temporal and causal consistency** (cause precedes effect, no impossible gaps,
    correlation vs. causation);
  - returns a verdict with confidence and a **chain of evidence**: each claim tied to a concrete
    record ID and timestamp.
- **Guardrails:** every assertion in the explanation must cite at least one event from the input;
  unsupported claims are rejected and the hypothesis is re-checked. No free-form storytelling.

### Handoff

Our pipeline narrows thousands of noisy events to a handful of candidates and Jev scores that
shortlist; System 2 never sees the raw firehose, only the candidate plus its evidence window. That
keeps reasoning fast and grounded.

---

## 2. Dataset & Ground Truth

Start small and reproducible, not broad and unreproducible.

- **Primary dataset:** a curated / semi-synthetic multi-source event timeline with known ground-truth
  root causes, built to mirror the structure of CIC-IDS2017 (network events, alerts, host logs) but
  small enough to inspect by hand. A CIC-IDS2017 CSV subset is a fallback / realism check.
- **Sources per scenario:** at least three (e.g. network flow logs, application/error logs, and a
  human-facing source such as tickets or deploy history), with distinct schemas that must be
  normalized onto one timeline.
- **Noise:** benign-but-suspicious events, duplicates, clock skew, and unrelated incidents that
  overlap the failure window.
- **Obvious distractor:** every scenario ships with a plausible, high-frequency explanation that is
  wrong — the anti-bias test is whether the system rejects it.
- **Labels:** per scenario — the true root cause, the distractor, the event IDs that constitute
  evidence, and the timestamps bounding cause and effect.

---

## 3. Step-by-Step Build Plan (Thin Slice First)

### Step 1 — Define 2–3 concrete scenarios

Each scenario gets: an obvious hypothesis, a hidden root cause, ground-truth labels, and the
evidence event IDs. Ship scenario files before writing any pipeline code.

### Step 2 — Data ingestion & timeline normalization

Load all sources into one normalized event schema (timestamp, source, entity, type, message,
raw record ID). Add noise injection / filtering and a clock-skew normalization pass so scenarios
can be replayed with noise on or off.

### Step 3 — System 1 candidate generation & anti-bias ranking

Generate candidates from event-type templates plus entity/time proximity, render each failure
window as a structured state, and make one `POST /v1/systemone` call per window with
`best_explanation`, `fits_anything` and `explains_all`. Apply the rarity / genericness adjustment
and the "too-easy" rule on top of Jev's probabilities. Output top-N candidates with their evidence
windows and score breakdown. Evaluate: did the true root cause land in the top-N, and did the
distractor rank lower? Cache each response so the demo can replay offline.

### Step 4 — System 2 hypothesis checker & evidence chain

Prompt the reasoning model with candidates + evidence windows. Enforce structured JSON output:
hypothesis, verdict, confidence, rejected alternatives, and an evidence chain of
`{claim, record_id, timestamp}`. Validate that every cited record exists and precedes its claimed
effect; retry or downgrade confidence when validation fails.

### Step 5 — Interactive demo UI

One screen, three panels:
1. the obvious explanation (what a human would guess first),
2. weak signals surfaced by System 1,
3. verified root cause and the evidence chain, with citations.

Controls: switch scenario, toggle noise / distractor on and off, re-run.

### Step 6 — Reproducible run & demo evidence

One documented command to run everything (with mocks when the model endpoint is unavailable),
setup notes, and a short demo script mapping results to the judging criteria. Capture
before/after evidence for each scenario: obvious-only vs. full pipeline.

---

## 4. Judging Criteria Alignment

| Criterion | How we demonstrate it |
|---|---|
| Detection accuracy | Top-N hit rate for the true root cause; distractor ranked below it across scenarios |
| Hypothesis testing | System 2 explicitly falsifies the obvious hypothesis and compares alternatives |
| Explainability | Every conclusion cites concrete records and timestamps; unsupported claims rejected |
| Prototype | Working end-to-end demo with scenario switching and noise toggle |

---

## 5. Non-Goals (for the hackathon slice)

- No production-scale streaming ingestion, no real-time alerting.
- No self-hosted model infrastructure — System 1 is the hosted Jev API.
- No broad dataset zoo — three solid scenarios beat thirty shaky ones.
