# Order — Implementation Plan

**Challenge: "Dr. House"** — find the hidden root cause when the first explanation looks obvious.
Connect diverse, seemingly unrelated data, challenge the superficial hypothesis, separate signal
from noise, and back the conclusion with an explainable chain of evidence.

---

## 1. Core Concept & Dual-Process Architecture

Two systems, borrowed from dual-process theory: a fast screener proposes, a slow reasoner verifies.

### System 1 — fast intuitive screening & candidate retrieval

**Model: [Contrastive-LM (CLM-8B)](https://github.com/Contrastive-LM/CLM)** — an open-source
(Apache-2.0, code and weights) contrastive state–action model explicitly built as a System One.
A frozen Qwen3-8B encoder plus a 20M-parameter projection head, trained with a bidirectional
InfoNCE objective on state–action pairs: it scores how well a candidate action explains a state.
States and actions are embedded separately and cached, so repeated scoring is a dot product.

- **Why it fits:** it is literally a System-1 scorer, returns calibrated probabilities (softmax
  over candidate scores), needs one encoder pass per new event, and its heads can be fine-tuned
  on our scenarios in minutes on a frozen encoder.
- **How we call it:** `pip install contrastive-lm`, then
  - `POST /v1/rank` with `{context, question, answers}` — one call ranks all candidate root causes
    for a failure window; or
  - `POST /v1/systemone` with typed questions for hypothesis-shaped checks, e.g.
    `Noul("The outage was caused by the disk filling up")` → `p_true`, or
    `Choice` over competing causes.
- **State / action mapping:** state = a compact **prose** failure window (one `source | timestamp |
  entity | message` line per event — CLM is trained on prose, never JSON); action = one candidate
  root-cause statement. Windows are capped at ~1.5k tokens (default truncation is 2048, raise
  `--max-tokens` only if the GPU allows), which forces us to keep only the evidence that matters.
- **Anti-bias layer (ours, not CLM's):** CLM gives alignment, not novelty. A generic cause that
  "explains everything" scores high, so final ranking is
  `log p_CLM + λ·rarity − μ·genericness`, where rarity is inverse document frequency of the
  candidate's supporting event types and genericness penalizes candidates matching a large share
  of the timeline. This is what pushes the obvious distractor down and the rare hidden cause up.
- **Serving locally:** `vllm serve Qwen/Qwen3-8B --runner pooling --port 8090` for the encoder and
  `clm-serve` on `:8700` for the heads (head is a 75 MB checkpoint, downloaded on first run).
  The 8B encoder wants a GPU (reference runs on one RTX 4090); no GPU → `tools/playground_mock.py`
  fake encoder for UI work, or fall back to the `bge-m3` embeddings available on the hackathon
  endpoint with the same scoring interface.
- **Adaptation:** fine-tune only the projection heads on our labelled scenarios
  (`{"state", "candidates", "label"}` records, `choice` task) — one embedding pass plus seconds of
  head training, no encoder training.
- **Output:** a short list of candidate root causes, each with the events that pulled it up and a
  score breakdown (CLM probability, rarity, temporal proximity).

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

Stand up CLM locally (vLLM encoder + `clm-serve`), render each failure window as prose, and call
`/v1/rank` once per window with the scenario's candidate causes. Apply the rarity / genericness
adjustment on top of CLM's probabilities. Output top-N candidates with their evidence windows and
score breakdown. Evaluate: did the true root cause land in the top-N, and did the distractor rank
lower? If CLM cannot be served in time, the same interface runs on `bge-m3` embeddings.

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
- No encoder fine-tuning — only CLM's projection heads may be trained on our scenarios.
- No broad dataset zoo — three solid scenarios beat thirty shaky ones.
