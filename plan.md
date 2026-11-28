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

**Decision: we build on CIC-IDS-2017**, via the mirror repo
[`rokibulroni/CIC-IDS-2017-Dataset`](https://github.com/rokibulroni/CIC-IDS-2017-Dataset)
(flows from the Canadian Institute for Cybersecurity, originally
[UNB CIC-IDS-2017](https://www.unb.ca/cic/datasets/ids-2017.html)).

Useful to know before Step 1: that repo is a pointer, not data — its direct download links are dead
(they 301 to the UNB index page), and its `.git` holds only readmes. So we fetch from working
mirrors, pinned by name:

| Source | What it is | Role |
|---|---|---|
| `bvk/CICIDS-2017` (Hugging Face) | 5 day CSVs, `monday.csv`…`friday.csv`, ~790 MB, 89 columns: `Src IP`, `Dst IP`, `Protocol`, `Timestamp`, `Label`, `Attempted Category` | **primary** — the only mirror with timestamps, so it is what the timeline is built from |
| `c01dsnap/CIC-IDS2017` (Hugging Face) | the original 8 `*_ISCX.csv` files, ~1 GB, 79 flow features, **no timestamp** | feature reference / cross-check only |
| PCAPs (7.7–12 GB per day) | raw packets | not used |

Attack families available as labels: `BENIGN`, `DoS Hulk`, `DoS GoldenEye`, `DoS slowloris`,
`DoS Slowhttptest`, `DDoS`, `PortScan`, `FTP-Patator`, `SSH-Patator`, `Bot`,
`Web Attack – Brute Force / XSS / Sql Injection`, `Infiltration`, `Heartbleed`.

**Loading and slicing.** `scripts/fetch_data.py` downloads the day CSVs with `huggingface_hub`,
checks size, and caches them in `data/raw/` (git-ignored); it then writes per-scenario subsets to
`data/processed/` (git-ignored). Only the scenario definitions, ground-truth JSON and a tiny sample
are committed — never the 790 MB of raw data.

**Subset policy — three scenarios, one attack family each:**

1. Tuesday `SSH-Patator` — obvious: "a user keeps mistyping the password"; hidden: coordinated
   brute force from many source IPs.
2. Wednesday `DoS slowloris` — obvious: "traffic spike, it's the nightly backup"; hidden: slow-read
   exhaustion with almost no bandwidth change.
3. Thursday `Infiltration` / `Web Attack – XSS` — obvious: "certificate expiry / a flaky deploy";
   hidden: the rare, low-volume signal. This is where the rarity penalty earns its keep.

Each window: attack period ±30–60 min, benign traffic from the same day downsampled with a fixed
seed, ~30–100k flows per window.

**Known data traps** (they go straight into the ingestion step): `Inf`/`NaN` in `Flow Bytes/s` and
`Flow Packets/s`; duplicate rows; near-constant columns; inconsistent label spelling and casing;
`BENIGN` dominates (~80%); extreme imbalance (`Heartbleed` 11 rows, `Infiltration` 36) — we never
quote accuracy on classes that small. `Timestamp` in this mirror is day-relative (`MM:SS.s`), so the
timeline keys on `(day, timestamp)`.

**Multi-source timeline.** CIC-IDS-2017 gives flows only, so the other sources are **deterministic
synthetic** records derived from the flows and the scenario definitions: auth/sshd log lines for
Patator flows, app/error logs and a short deploy history around the window, one human ticket.
They are generated by script, committed as small CSVs, and marked synthetic. Ground truth never
comes from the synthetic text — only from dataset labels plus window bounds.

**Ground truth per scenario:** true label/family, the distractor, attack start/end taken from the
labels, and the evidence flow IDs with timestamps. Every scenario file also carries a `distractor`
flag on the candidate causes so ranking can be scored against it.

---

## 3. Step-by-Step Build Plan (Thin Slice First)

### Step 1 — Define 2–3 concrete scenarios

Pick the attack windows from CIC-IDS-2017 (see section 2) and write each scenario file: obvious
hypothesis, hidden root cause, candidate causes with a `distractor` flag, ground-truth label,
attack window, and the evidence flow IDs. Commit them before writing any pipeline code.

### Step 2 — Data ingestion & timeline normalization

Fetch the day CSVs, clean them (drop `Inf`/`NaN` rows, dedupe, normalize labels, derive `day`), cut
the scenario windows with seeded benign downsampling, then generate the synthetic auth/app/deploy
sources and normalize every source onto one event schema (timestamp, source, entity, type, message,
raw record ID). Add noise injection (duplicates, clock skew, overlapping unrelated incidents) as a
toggleable pass so scenarios can be replayed noisy or clean.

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
