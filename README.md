# Order

<p align="center">
  <a href="https://www.python.org/downloads/"><img alt="Python 3.13+" src="https://img.shields.io/badge/python-3.13%2B-3776AB?logo=python&logoColor=white"></a>&nbsp;
  <a href="docs/quality.md"><img alt="scoreboard floors" src="https://img.shields.io/badge/scoreboard-15%2F15%20floors-2EA043"></a>&nbsp;
  <a href="docs/hadoop-bench.md"><img alt="external benchmark" src="https://img.shields.io/badge/LogHub%20Hadoop-9--12%20of%2044%20external-E16F24"></a>&nbsp;
  <a href="#status"><img alt="automated checks" src="https://img.shields.io/badge/checks-83%20automated-8250DF"></a>
</p>

<p align="center">
  <img src="docs/img/board-checkout.png" alt="The Order board on the checkout cache-collision window: the obvious explanation is rejected, weak signals are ranked, and the verified cause opens into the records that prove it" width="100%">
  <br><em>The whole board, fixture mode: the trap is named and rejected (01), weak signals outrank it (02), the surviving cause carries its evidence chain (03).</em>
</p>

Hackathon prototype for the **"Dr. House"** challenge: when the first explanation looks obvious,
it is usually wrong. Order connects diverse, seemingly unrelated events, separates signal from
noise, and surfaces the hidden root cause with an evidence chain you can check.

## How it works

A dual-process pipeline over one normalized event timeline:

```mermaid
flowchart LR
    A["any event log<br/>(JSONL · CSV · flows · logs)"] --> B["one normalized<br/>failure window"]
    B --> C["System 1 — Jev<br/>calibrated scores,<br/>anti-bias ranking"]
    C --> D["System 2 — reasoner<br/>falsifies, then cites<br/>concrete records"]
    D --> E{"verdict"}
    E -->|holds| F["cause +<br/>evidence chain"]
    E -->|breaks / no signal| G["refusal —<br/>no confirmed cause"]
```

- **Adapters, not domain logic.** Any source plugs in as a thin adapter emitting
  `Event(timestamp, source, entity, kind, message, record_id)`; the core never knows what a "flow"
  or a "deploy" is, so the same engine runs on network data and on any other event log.
- **System 1 — fast screening.** Jev (TypeSafe's hosted System One API) scores each candidate root
  cause against a compact structured failure window with calibrated probabilities, then our
  anti-bias ranking penalizes generic "obvious" explanations and promotes rare co-occurring signals.
- **System 2 — verification.** A reasoning LLM tests the top candidates, tries to falsify the
  obvious hypothesis, checks temporal/causal consistency, and returns a transparent chain of
  evidence tied to concrete records and timestamps.

## What it looks like

| **Confirmed — cited** | **Refused — first-class** |
|---|---|
| <img src="docs/img/panel-verified.png" alt="Panel 03 with a confirmed verdict, a verified-confidence meter and citations that open the records they name" width="420"> | <img src="docs/img/panel-refusal.png" alt="Panel 03 rendering a refusal: no confirmed cause, a rejection-confidence meter, no pass dressed up" width="420"> |

<p align="center">
  <img src="docs/img/board-ssh.png" alt="Tuesday — SSH brute force window on the Order board" width="720">
  <br><em>A network window: a loud external scan is the obvious story; the ranked weak signal wins and every citation opens its record.</em>
</p>

<p align="center">
  <img src="docs/img/board-no-cause.png" alt="Payments — no confirmed cause window on the Order board" width="720">
  <br><em>The refusal window end to end: the deploy everyone blames shipped eighteen minutes after the first 500 and changed nothing — the pipeline declines instead of inventing a cause.</em>
</p>

## What it accepts

One row per event is the whole input contract. Adapters, connectors and the scenario card exist
only to produce this row:

```json
{"timestamp": "2026-11-29T18:05:27", "source": "vpn", "entity": "concentrator-1",
 "kind": "tls_error", "message": "handshake failed: unknown CA", "record_id": "vp-0042"}
```

All six fields are required and non-empty; `timestamp` is naive local time (an offset is dropped,
never converted); `record_id` is unique inside one window, because a citation has to resolve to
exactly one row. `kind` is yours to define — it is what the ranking counts and what the "cite a
record outside your own kinds" guard checks.

| Your data | Way in | Command |
|---|---|---|
| Already JSONL/CSV with those columns | `--events` | `order run --scenario <card> --events my.jsonl` |
| JSONL/CSV with other column names, a glob or an HTTP URL | a connector config: input, field map, kind rules | `order convert --connector <name> --out scenarios/<id>/events.jsonl` |
| CICFlowMeter CSV | `cicids` adapter | `scripts/export_cic_scenarios.py` |
| LogHub Hadoop application logs | `hadoop` adapter, reads the ZIP in place | `scenarios/hadoop-disk-full/generate.py` |
| Anything else | ~40 lines in `src/order/adapters/` | `adapters/logfile.py` is the template |

A dataset fits if one line can answer *when, who, what kind, what happened*. It does not fit if a
row has no timestamp of its own (multi-line XML dumps, database dumps, PCAP) or if timestamps mix
zones — normalise those upstream, because the core compares local clocks and nothing else.

What the data cannot supply comes from a scenario card: window start/end, the candidate causes with
disjoint `kinds` and a role (`true` / `distractor` / `alternative`), the obvious explanation, and
the evidence ids. `order scenario check scenarios/*.json` validates it.

## Status

The core, the CLI and the UI talk through one contract (`ui/adapters/contract.js`):

**Where it stands** — every number below is from a committed run, not a projection:

| | |
|---|---|
| Labeled windows replayed by `order scoreboard` | **15/15 floors pass** |
| Obvious-only baseline vs full pipeline | **0/14 vs 14/14** top-1 |
| Synthetic windows (two per theme) | **8**, each with a deterministic generator and a committed offline recording |
| Live model requests on those windows | **24** (3 per window): 23 answered, 23/23 top-1, 0 repairs in the second batch |
| Window whose failure label came from outside this repo | **1** — LogHub Hadoop `application_1445144423722_0020`, labelled "Network disconnection"; 6 live attempts: 4 answered, 4/4 truth, 2 refused by the citation guard |
| Live requests on real / curated windows | 13 — CIC-IDS-2017 (3), LogHub Hadoop disk-full (1), Hadoop network-disconnection (6), curated checkout, `no-cause`, `example` |
| Refusal as a first-class verdict | panel 03 renders **"No confirmed cause"** — and **"Refused before asking a model"** when the window holds no evidence for any candidate — instead of dressing a refusal up as a verification |
| Automated checks | **83** `check_*` functions across 11 suites + 2 UI tests |
| External benchmark: 55 LogHub Hadoop applications, labels from the dataset | **9 and 12 of 44** in two runs after the fixes (20.5–27 %); the frozen run before them was **3/44**. 13–14 of 55 runs end in an error, **7/11** normal windows answer "no cause" |
| Wall time per request | mean **4.46 s** on the synthetic windows, **8.49 s** on the real Hadoop window (System 1 + System 2, no cache) |
| Cost per request | **$0.0004–$0.0022** synthetic, **$0.0009–$0.0034** on the real window, at list price; $0 out of pocket on the hackathon key |

### What the numbers mean (read before judging)

Two different tests sit behind the headline numbers, and mixing them up is the main way demo
projects lie. Both are committed; neither is a projection.

| Number | Measured against | What it actually tests |
|---|---|---|
| **15/15** floors, **0/14 vs 14/14** top-1 | 15 windows authored in this repo, their truths written by the same hand | the mechanism: ranking, falsification, citation resolution, deterministic offline replay. It cannot show generalization — the answers were authored to be findable |
| **9 and 12 of 44** (two runs; **3 of 44** frozen) | 55 LogHub Hadoop applications, windows and classes labelled by the dataset's own `abnormal_label.txt` | the only external check. 16 of the 44 abnormal windows carry a signal the logs contain (disk full, network disconnection); the other 28 (machine down) do not — the label is a VM-level injection the container logs never mention |
| **7 of 11** normal windows say "no confirmed cause" | the 11 `Normal` applications of the same dataset | the refusal path. The first frozen run scored **0/11** here — every quiet window crashed instead of declining; the fix is measured, not assumed |
| **4.46 s / 8.49 s** wall, **$0.0004–$0.0034** per window | Jev + System 2, list price, no cache | the 55-window benchmark costs ≈ 7 min and **$0.04–$0.15** end to end |

**Why the two accuracies differ — the honest version.** The 15/15 measures the pipeline against
truths written to be findable; the 9–12/44 measures it against labels nobody here chose. Three
things sit between those numbers, and all three are documented rather than hidden:

1. **The model endpoint is not reproducible.** With identical prompts and temperature 0, 35 of 55
   windows changed outcome between two runs (45 of 55 between the first pair). A single run moves
   by about **±3 correct windows** on its own, so any one-run accuracy is a sample, not a score.
   That is also why an earlier claim of "deterministic first draws" in these docs was wrong and was
   retracted in place.
2. **The fixes were tuned on the benchmark.** The two guard changes and the no-evidence gate were
   derived from the first run's failure list, so 9–12 of 44 is a repair of a known list, not a
   holdout. What *is* deterministic is the mechanism: lock-refusals went from 25 errors to 0
   (honest "no cause" verdicts), rival-guard errors from 7 to 1.
3. **A third of the labels are not in the data the pipeline sees.** `machine_down` is 0 of 28 on
   the first draw (the 2 published successes came after the model was contradicted); a killed VM
   and a busy YARN cluster leave nearly the same container-log traces.

**Real limitations, each measured:**

- 13–14 of 55 benchmark runs end in an **error** — a crash, not an answer (`_check_effect` 7,
  `_check_override` 4, the rest rare).
- The model sometimes names **background churn as the cause**: a `progress:` burst was confirmed on
  4 windows in one run, 1 in another, once on a normal window. Unguarded.
- **No guard checks a claim's prose against its record**: the citation resolves, the sentence can
  still overstate what the record shows.
- The real Hadoop window renders **3 258 tokens against the 3 000 budget** (8.6 % over).
- First-draw accuracy on the signal-bearing classes is the ceiling: 12 of 16 right on the first
  draw, 8 of 16 published — the guards cost correct answers as well as wrong ones.

The per-window runs, confusion matrices, cost tables and the retraction log are in
[docs/synthetic-batch.md](docs/synthetic-batch.md), [docs/real-window.md](docs/real-window.md),
[docs/hadoop-bench.md](docs/hadoop-bench.md); the scoreboard itself is
[docs/quality.md](docs/quality.md).

**Setup** (once, from a fresh clone; no API key needed):

```bash
uv sync                    # creates .venv and installs the `order` package
source .venv/bin/activate
```

**Run one scenario end to end** — offline, with no download and no key: every
shipped scenario carries its event timeline and recorded model answers in the repo.

```bash
python -m order run --scenario tuesday-ssh --offline --noise on --pretty
python -m order run --scenario checkout-cache --offline --noise on
python -m order scenarios
```

The command prints exactly one JSON object — the same shape `python ui/serve.py`
serves and the UI validates at runtime. Errors go to stderr and are explicit
(missing data, missing key, cache miss), never an empty board.

**Live calls** happen only on a cache miss — a new scenario, changed options, a
re-record. The commands above, and `order run` without `--offline`, are served
from the committed caches when the payload matches, so the judge path needs no
key at all. For the real Jev + System 2 calls, put `TYPESAFE_API_KEY` and
`ORDER_LLM_API_KEY` in `.env` (see Configuration) and nothing else is needed.
The three CIC scenarios ship their whole normalized day as
`scenarios/<id>/events.jsonl` (regenerate with
`python scripts/export_cic_scenarios.py` when `data/raw/` is present), so no
271 MB fetch sits on the demo path.

**Offline replay** never touches the network: `--offline` reads `data/cache/jev/`
(System 1) and `data/cache/verify/` (System 2) and fails loudly on a miss. A live
run fills both. See [data/cache/README.md](data/cache/README.md).

**Quality scoreboard** replays every labeled scenario offline and gates on hard
floors (#55, #72, #74): the `role: true` candidate wins top-1 and top-3, every
distractor stays ranked below the truth, the obvious story is rejected, every
citation resolves (and, where the answer states an `effect_at`, precedes it), and
a scenario marked `honest_no_cause` returns `rejected`.
It prints one line per scenario (verdict, top-1, obvious-only baseline, top-3,
distractor, obvious, truth p, margin, noul bias numbers, citations, precedence,
tokens, runtime) and writes the committed artifact `docs/quality.json` /
`docs/quality.md`; a floor failure exits non-zero and names the scenario. The
obvious-only baseline (#73) is what a pipeline that stops at the obvious
explanation would score - labeled windows are built so the obvious answer is
wrong, so the gap to the full pipeline is the measured size of the bias this
system overcomes (the 25% criterion).

```bash
python -m order scoreboard
```

**What leaves the machine** — `--redact` replaces emails, IPs, credential URLs,
UUIDs, tokens and 7+ digit ids with stable `<kind:n>` placeholders in every payload,
keys included (a candidate id becomes `timeout:<ip:1>`, and the real id is restored
from the model's answer), before it is cached or sent; the report lands in
`meta.redacted`. `--print-payload` prints each outgoing payload to stderr exactly as
it would be sent, and warns when `--redact` is off.

```bash
python -m order run --scenario checkout-cache --redact --print-payload > /dev/null
```

Redaction is a mitigation, not a guarantee (free text and unknown formats can still
leak). It is **on by default for uploads** (`run_upload` and the UI's "Run my
incident"): measured live on all five windows, no paired window changed its cause
because of it — the numbers are in [docs/redaction.md](docs/redaction.md) (#67).
`order run` keeps it opt-in because the committed caches are keyed on the
unredacted payload; `--offline --redact` replays the committed redacted pair.
Never quote the addresses it replaces.

**Is the verdict stable?** `--stability` re-runs the same window under four deterministic
perturbations — extra duplicates, one skewed clock, the rarest source dropped, and no obvious
story in the candidate pool — and adds a `stability` block: `holds` of `of`, the breaking variant
named, and per variant the leader, its score delta against the base leader and how many citations
overlap. Variants are ordinary runs, so `--offline` replays a recorded set.

```bash
python -m order run --scenario checkout-cache --stability --offline   # 4 of 4 hold
python -m order run --scenario hadoop-disk-full --stability --offline # 3 of 3; drop_source skipped (one source)
```

**Demo UI + API** (stdlib only, no build step):

```bash
python ui/serve.py --port 8765 --open
# open http://127.0.0.1:8765/?api=1 for the real pipeline
# leave the query off for the mock fixtures
```

`/api/scenarios` and `/api/run` call the same runner as the CLI. The server
replays caches by default; `--live` calls Jev/System 2. See
[ui/README.md](ui/README.md).

Configuration: put `TYPESAFE_API_KEY` (System 1) and `ORDER_LLM_API_KEY`
(System 2) in `.env` (git-ignored). `.env.example` lists the optional overrides.

## Data

Demo dataset: **CIC-IDS-2017** network flows, from the verified
[`GeneratedLabelledFlows` mirror](https://huggingface.co/datasets/Mireu-Lab/CIC-IDS) of the
[original dataset](https://www.unb.ca/cic/datasets/ids-2017.html). A second public dataset —
**LogHub Hadoop** (MapReduce logs; two labelled windows — disk-full, and a network disconnection
whose label this repo did not write) — and a curated checkout timeline
prove the core is source-agnostic; eight generated windows (clinical lab, manufacturing line,
insurance claims, DNS, hospital ward, stamping press, card settlement, VPN access) show the same
core on non-IT domains, with live runs and cost per request recorded in
[docs/synthetic-batch.md](docs/synthetic-batch.md); the one externally labelled window, including
the runs where it fails, in [docs/real-window.md](docs/real-window.md); and all 55 Hadoop
applications against the dataset's own labels in [docs/hadoop-bench.md](docs/hadoop-bench.md). See
[plan.md](plan.md#2-data-ground-truth--adapters) for sources, adapters, scenarios and the data
traps we hit.

Each CIC scenario ships its normalized day as `scenarios/<id>/events.jsonl` (1.4–3.6 MB), so a
fresh clone replays offline with zero downloads and the recorded caches stay byte-identical. The
raw inputs (`data/raw/`, a 271 MB zip / ~1.2 GB extracted) are gitignored and only needed to
re-extract the excerpts (`python scripts/export_cic_scenarios.py`) or to re-record live; the
Hadoop and curated scenarios carry deterministic generators in their own directories.

## Plan

See [plan.md](plan.md) for the architecture, dataset and ground-truth setup, the step-by-step
build plan, and how the demo maps to the judging criteria.

Post-hackathon direction lives in [docs/product/roadmap.md](docs/product/roadmap.md) (phases,
personas, issue map) and [docs/product/ui-ux.md](docs/product/ui-ux.md) (screens, states,
accessibility).

## Agent workflow

`.opencode/` vendors the **developer** profile of
[OpenAgents Control](https://github.com/darrenhinde/OpenAgentsControl) (MIT): plan-first agents
with approval gates, specialist subagents, slash commands and a shared context system. It is
committed so every teammate gets the same setup — just open the repo in OpenCode.

- Primary agents: `core/opencoder` (complex work) and `core/openagent` (small tasks), e.g.
  `opencode --agent core/opencoder`.
- Commands: `/add-context` (record project patterns), `/commit`, `/test`, `/context`, `/clean`.
- Team patterns live in `.opencode/context/project/` — edit and commit them like code.

OAC currently targets OpenCode v1; on v2 the agent ids are path-based (as above), so upstream
commands like `--agent OpenAgent` and short-name subagent delegation may not resolve. Re-run the
upstream installer to update.

