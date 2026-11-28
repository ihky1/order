# Order — Implementation Plan

**Challenge #2: "Dr. House"** — the obvious answer is usually the wrong one. Build a system that
connects diverse or seemingly unrelated data, pushes past the superficial explanation, survives
noisy/incomplete/misleading input, and explains the chain of evidence behind its conclusion.

**Scoring:** accuracy of the hidden cause 35% · overcoming bias & hypothesis work 25% ·
explainability 20% · technical execution 20%. Every section below maps to one of those.

**Non-negotiable constraint:** the **core is domain-agnostic**. It consumes a normalized event
timeline and returns ranked hypotheses with evidence — it knows nothing about networks, disks or
patients. Domain knowledge lives only in thin adapters. CIC-IDS2017 is one adapter, not the system.

---

## 1. Core Concept & Dual-Process Architecture

Two systems, borrowed from dual-process theory: a fast screener proposes, a slow reasoner verifies.

```
any sources ──► adapters ──► canonical events ──► System 1 (rank) ──► System 2 (verify) ──► evidence chain
                (per source)     (the only core input)      Jev            reasoning LLM         JSON + UI
```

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
  ~2.75k proxy tokens of state per window (proxy = JSON chars / 3; measured: 60 events from a real
  CIC window cost 4,759 input tokens including the questions); long-context requests need the
  `TypeSafe-Danger-Zone-Long-Context` header, so we stay small instead. `TOKEN_BUDGET` is 3,000
  proxy tokens — the longest shipped window is 2,754, and `render` flags anything above the cap.
- **Who generates candidates:** our code, from generic signals — event-type templates, entity and
  time proximity, burst/rarity of an event class — never from domain-specific rules. Jev judges a
  shortlist; it is not a retriever and never sees the raw firehose.
- **Anti-bias layer (ours, not Jev's):** Jev gives alignment, not novelty. Final ranking is
  `log p_Jev + λ·rarity − μ·genericness`, where rarity is inverse document frequency of the
  candidate's supporting event types and genericness penalizes candidates matching a large share of
  the timeline. Plus an explicit rule: `explains_all > 0.7` while a rare candidate holds
  `p > 0.2` marks the window as "too-easy" and promotes the rare candidate for System 2.
- **Mechanical refutation (the part that survived contact with the model):** if a candidate's
  evidence *ends* before the **leading explanation's** evidence *begins*, it cannot have produced
  those events, so it is ranked out and System 2 may not confirm it. Anchoring on the leading
  candidate matters: with two sequential incidents the earlier one is not "refuted" by the later
  one, it just explains its own phase. Computed from timestamps only — no domain knowledge. On a
  live run the reasoning model confirmed the obvious "backup saturation" cause twice despite the
  data, and only this check stopped it.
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

## 2. Data, Ground Truth & Adapters

### 2.1 Demo dataset: CIC-IDS-2017, verified source

The mirror repo [`rokibulroni/CIC-IDS-2017-Dataset`](https://github.com/rokibulroni/CIC-IDS-2017-Dataset)
is a pointer with dead download links (they 301 to the UNB index page), and the common
`bvk/CICIDS-2017` mirror is **unusable for a timeline**: its `Timestamp` is `MM:SS.s` with the hour
and date stripped, and 157,839 of 322,078 rows break chronological order.

What we actually use — **`Mireu-Lab/CIC-IDS` on Hugging Face → `ZIP/GeneratedLabelledFlows.zip`**
(271 MB, 8 day CSVs, ~1.2 GB unzipped, 85 columns with `Flow ID`, IPs, `Timestamp`, `Label`).
Measured on the real files:

| Day | Rows | Labels present |
|---|---|---|
| Tuesday | 445,909 | BENIGN 432,074 · FTP-Patator 7,938 · SSH-Patator 5,897 |
| Wednesday | 692,703 | BENIGN 440,031 · DoS Hulk 231,073 · GoldenEye 10,293 · slowloris 5,796 · Slowhttptest 5,499 · Heartbleed 11 |
| Thursday AM | 170,366 valid | Brute Force 1,507 · XSS 652 · SQLi 21 (+288,602 empty padding rows) |
| Thursday PM | 288,602 | BENIGN 288,566 · Infiltration 36 |

Timestamps are real datetimes at minute resolution (`4/7/2017 8:54`).

**Traps, all confirmed by inspection** (each becomes an ingestion task, not a surprise at demo time):

1. **12-hour clock without AM/PM.** `2:09` means 14:09. Hours 1–7 must be mapped to PM and every
   window cross-checked against the published attack times, or the attack "happens at 3 AM".
2. **`latin-1` encoding** in the Thursday files (`0x96` inside `Web Attack – XSS`): a UTF-8
   read crashes, plain `grep -c "XSS"` prints `0` because the file looks binary, and `awk`/`sort`
   need `LC_ALL=C`. Match bytes, never a typographic dash.
3. **Empty padding rows** in Thursday AM (288,602 of 458,968, every field blank) — drop rows without a label.
4. **Rare classes are tiny**: Infiltration 36 rows, Heartbleed 11, SQLi 21. Fine as the "rare hidden
   signal" story; never as an accuracy claim.
5. **`Inf`/`NaN` in `Flow Bytes/s`** (63 Tuesday, 189 Thursday PM); duplicate rows (4 / 142).
6. **Disk**: 1.2 GB unzipped — fetch one day at a time, keep the zip.

### 2.2 The core input: one canonical event schema

Every adapter emits this and nothing else reaches the core:

```python
Event(timestamp: datetime, source: str, entity: str, kind: str, message: str, record_id: str)
```

- `source` — adapter/system name (`cicids`, `sshd`, `deploy`, `checkout-api`, …).
- `entity` — the thing the event is about (host, service, user, account); drives proximity grouping.
- `kind` — coarse event class (`flow`, `auth_failure`, `deploy`, `error`, `ticket`); drives rarity.
- `message` — one human-readable sentence, the only text Jev sees.
- `record_id` — stable id back to the raw row, so every citation resolves.

**Adapter contract** — a source is one file exporting `load(path) -> Iterator[Event]` plus a
`signature()` of required columns. Adding a source never touches core code:

```
adapters/
  cicids.py     # CSV flows → Event (incl. 12h clock fix, latin-1, NaN drops, flow→text renderer)
  logfile.py    # generic JSONL/CSV logs → Event (works on any app/host log; zero new code per source)
```

The flow adapter must **render numbers into text** (`"80 flows from 192.168.10.14 to :80 in 60 s,
mean 12 pkts, 0 payload bytes"`), because System 1 reasons over language, not columns.

### 2.3 Scenarios & ground truth

Each scenario is a JSON file: window bounds, sources, candidate causes (each with `distractor` or
`true` flag), the evidence `record_id`s, and the obvious explanation. Ground truth comes from
dataset labels + window bounds, never from generated text.

CIC scenarios (the domain demo):
1. **Tuesday SSH-Patator** — obvious: "a user keeps mistyping the password"; hidden: automated
   password guessing. Measured: 5,897 attempts in 63 minutes (mean 94/min, max 110) from the single
   host `172.16.0.1` against one target `192.168.10.50:22`. The rate, not a crowd of source IPs, is
   what makes the "mistyping" story impossible — no person types 94 passwords a minute for an hour.
2. **Wednesday DoS slowloris / Slowhttptest** — obvious: "traffic spike, it's the nightly backup";
   hidden: slow-read exhaustion with almost no bandwidth change.
3. **Thursday XSS / Brute Force** — obvious: "certificate expiry / a flaky deploy"; hidden: the
   low-volume web attack. (Infiltration stays as a 36-row "rare trace" cameo, not an accuracy case.)

**Genericity scenario (the proof the core is not a network tool):** one committed, hand-curated
non-network timeline (~200–400 events, JSON) with the same shape — e.g. a checkout outage across
`checkout-api`, `payments`, `redis-cache` and `deploy` logs, where the obvious "payment provider
outage" is wrong and the real cause is a cache-eviction setting shipped in a deploy 40 minutes
earlier. Same core, same UI, only `--source` differs. No new dependency, no new model call.

**Noise & bias injection:** duplicates, clock skew, an overlapping unrelated incident, and the
obvious distractor, all toggleable per scenario so the demo can show noisy vs clean.

---

## 3. Step-by-Step Build Plan (Thin Slice First)

### Step 1 — Scenarios and ground truth first

Write the 3 CIC scenario files plus the non-network genericity scenario, each with candidate causes,
`distractor`/`true` flags, evidence ids and window bounds. Nothing else starts until these exist:
they define what "correct" means for the 35% accuracy criterion.

### Step 2 — Ingestion, adapters and timeline normalization

Implement `Event` + the adapter loader, `cicids.py` (12h clock fix, latin-1, NaN/Inf/dedupe, seeded
benign downsampling, flow→text renderer) and `logfile.py`. Every scenario loads through the same
`load_scenario(path)` and produces one sorted timeline. Add the noise-injection pass
(duplicates, skew, overlapping incident) as a toggle.

### Step 3 — System 1 candidate generation & anti-bias ranking

Generate candidates from generic signals (event-type templates, entity/time proximity, burst and
rarity of a kind), render each window as a structured state, and make one `POST /v1/systemone` call
per window with `best_explanation`, `fits_anything`, `explains_all`. Apply the rarity/genericness
adjustment and the "too-easy" rule. Cache each response so the demo replays offline.

### Step 4 — System 2 hypothesis checker & evidence chain

Prompt the reasoning model with candidates + evidence windows. Enforce structured JSON: hypothesis,
verdict, confidence, rejected alternatives, and an evidence chain of
`{claim, record_id, timestamp}`. Validate that every cited record exists and precedes its claimed
effect; retry or downgrade confidence when validation fails.

### Step 5 — Interactive demo UI

One screen, three panels: (a) the obvious explanation, (b) weak signals surfaced by System 1,
(c) verified root cause and the evidence chain with citations. Controls: switch scenario, switch
**source/domain**, toggle noise and distractor, re-run.

### Step 6 — Reproducible run, evaluation and demo evidence

One command per scenario (`python -m order run --scenario tuesday-ssh --noise on`), offline cache,
and an evaluation script that prints the four scores below. Capture before/after per scenario:
obvious-only vs. full pipeline.

**Measured, not asserted** (these are the numbers we show the judges):

| Judge weight | Metric |
|---|---|
| Accuracy 35% | top-1 / top-3 hit rate of the true cause; distractor ranked below it |
| Bias & hypotheses 25% | share of windows where the obvious hypothesis is rejected; `explains_all` correctness vs. ground truth |
| Explainability 20% | % of chain claims whose `record_id` exists and whose timestamp precedes the effect |
| Prototype 20% | single-command run, offline replay, UI with source/scenario/noise switches |

---

## 4. Judging Criteria Alignment

| Criterion | Weight | How we demonstrate it |
|---|---|---|
| Hidden-cause accuracy | 35% | top-1/top-3 hit rate across 3 CIC + 1 non-network scenario; distractor always ranked below the truth |
| Bias & hypotheses | 25% | System 1 flags "too-easy" windows; System 2 explicitly falsifies the obvious hypothesis and compares alternatives |
| Explainability | 20% | every conclusion cites concrete records and timestamps; unsupported claims rejected and counted |
| Prototype | 20% | working end-to-end demo, one command, offline replay, switchable sources/scenarios |

---

## 5. Non-Goals (for the hackathon slice)

- No production-scale streaming ingestion, no real-time alerting.
- No self-hosted model infrastructure — System 1 is the hosted Jev API.
- No broad dataset zoo — four solid scenarios beat thirty shaky ones.
- No domain logic in the core. If a fix needs to know what a "flow" or a "deploy" is, it belongs in
  an adapter.
