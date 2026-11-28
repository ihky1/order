# Order — Implementation Plan

**Challenge: "Dr. House"** — find the hidden root cause when the first explanation looks obvious.
Connect diverse, seemingly unrelated data, challenge the superficial hypothesis, separate signal
from noise, and back the conclusion with an explainable chain of evidence.

---

## 1. Core Concept & Dual-Process Architecture

Two systems, borrowed from dual-process theory: a fast screener proposes, a slow reasoner verifies.

### System 1 — fast intuitive screening & candidate retrieval

- **Model:** open-source contrastive bi-encoder / Contrastive-LM-style (CLM) scoring, e.g. a
  bi-encoder such as `bge-m3` (available as an embedding model on the local AI endpoint) or a
  sentence-transformer baseline. One encoder pass per event, cached vectors, cheap repeated scoring.
- **What it does:** scores semantic and contextual relatedness between heterogeneous events
  (logs, alerts, tickets, metrics) without an LLM in the loop, so it can run over the whole noisy
  timeline.
- **Anti-bias by construction:** a candidate that "explains everything" is usually the obvious
  distractor. Ranking combines similarity with **rarity / inverse frequency** and penalizes
  explanations that are too generic, so frequent, superficial causes sink and rare co-occurring
  signals surface.
- **Output:** a short list of candidate root causes, each with the events that pulled it up and a
  score breakdown (similarity, rarity, temporal proximity).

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

System 1 narrows thousands of noisy events to a handful of candidates; System 2 never sees the
raw firehose, only the candidate plus its evidence window. That keeps reasoning fast and grounded.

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

### Step 3 — System 1 retrieval & anti-bias ranking

Embed events, score candidate-to-evidence similarity, then rank candidates with the rarity /
inverse-frequency penalty. Output top-N candidates with their evidence windows and score
breakdown. Evaluate: did the true root cause land in the top-N, and did the distractor rank lower?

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
- No fine-tuning; pretrained encoders + prompting only.
- No broad dataset zoo — three solid scenarios beat thirty shaky ones.
