# The 55-window Hadoop benchmark: what the pipeline does on labels nobody here wrote

This is the answer to "does it work on real data?" with no hand-sliced windows. Every other window
in this repo was cut around a story we wrote. Here **LogHub Hadoop's `abnormal_label.txt`** decides
both the window (an application's own span) and the answer (its class), the candidate pool is fixed
before the first run, and the script never reads a message pattern to help itself.

Three runs, same data, same frozen pool:

| Run | Code | Correct on abnormal | Errors | Normal windows saying "no cause" |
|---|---|---|---|---|
| 1 | as first frozen | **3/44 (6.8 %)** | 46/55 | 0/11 |
| 2 | + the two guards fixes | **9/44 (20.5 %)** | 14/55 | 7/11 |
| 3 | + no-evidence gate | **12/44 (27.3 %)** | 13/55 | 7/11 |

**The best number is 12 of 44, and it is not a clean measurement of anything.** Between runs 2 and 3
— identical prompts, temperature 0 — **35 of 55 windows changed outcome**; between runs 1 and 2, 45
of 55 did. The endpoint is not reproducible, so a single run moves by about ±3 correct windows on
its own. Read the three runs as samples, and read the gate's own effect (below) separately: it is
exact, because it fires on a fixed set of windows.

Reproduce: `python -m order fetch --dataset hadoop` once, then `uv run python bench/hadoop.py`.
Raw rows: `bench/results/hadoop-55-before.{json,csv}` (run 1), `-guards` (run 2), `hadoop-55`
(run 3).

## The freeze

Set in `bench/hadoop.py` before the first run and unchanged since (commit `e7cd1e5`, which contains
no results). The stronger claim — that every run used exactly this file — is checkable, not proven.

| Dataset label | Candidate id | `kinds` | The claim shown to Jev |
|---|---|---|---|
| Disk full | `disk_full` | `disk_error` | a worker's local disk could not hold a task's output; the DiskChecker found no valid directory and the attempt died |
| Machine down | `machine_down` | `task_retry` | a node went down: its containers were lost, its attempts killed, the work retried elsewhere |
| Network disconnection | `network_disconnection` | `warning` | a worker lost its connection to the NameNode, a DataNode or the ResourceManager |
| Normal | — (no true candidate, `honest_no_cause`) | — | the three above, all as distractors |

- `kinds` are the Hadoop adapter's own kinds. **No message overlay** — turning `NoRouteToHost` into
  a `no_route` kind would encode the answer and is exactly what this benchmark must not do.
- One `obvious_explanation` for all 55 windows: *"The job's temporary output directories were
  misconfigured, so its commit failed."* It is not any candidate's story, so Jev's `explains_all`
  stays low and every distractor stays `locked`.
- Window = first and last event of the application. Evidence = first record of each non-progress
  kind, capped at four, by a rule.
- No retries beyond the built-in one repair, no re-runs after seeing a result, every window kept.

## The two guards fixes, and the fact that they were tuned on this benchmark

Both were derived from run 1's failure list. Run 2 is therefore **not a holdout** — it is what
happens when you repair the pipeline against these errors and run again.

1. **A real "no confirmed cause" path** (`verify.NoConfirmedCause`, #79). When the model confirms a
   candidate the lock forbids and the repair attempt does the same, the run now returns a `rejected`
   verification with no claims instead of raising. Evidence failures (a missing citation, a circular
   chain) still raise: that is a broken answer, not a finding. Deterministic effect: `locked`
   errors 25 → 0, all of them now honest refusals.
2. **`_check_rival` asks for a citation only where one can exist.** A rival whose kinds have no
   record in the window is already unsupported; and a pick's distinctive kinds are intersected with
   the window, because `disk_full` declares `disk_error`, which 8 of 9 disk-full runs never show.
   Deterministic effect: `rival` errors 7 → 1.

Those two counts are properties of the code and hold on every run. The accuracy delta does not: see
the next section.

## No evidence, no guess (run 3)

`runner._evidence_gap`: if **none** of the scenario's candidates has a single record of its own
declared kinds in the window, the run returns `rejected` with a note — no reasoning call, no
ranking story, no cause. The result says `No model was asked: none of the candidates has a record of
its own kind in this window (looked for …)`.

It fires on **3 of 55** windows, and its effect is exactly:

| Window | Run 2 | Run 3 |
|---|---|---|
| `…2159119_0001` (disk full) | confirmed a `progress:` burst — a wrong answer | honest refusal |
| `…2159119_0005` (disk full) | already refused | refusal (unchanged) |
| `…076437777_0001` (machine down) | error | honest refusal |

**Correct answers gained: zero. Errors removed: one. Wrong answers removed: one.** That is the whole
of it. It does not touch the other 25 machine-down windows, because `task_retry` *is* present in 26
of 28 of them — presence cannot tell routine YARN churn from a dead node. And it is deliberately a
presence test, not a text reading: at least one of those 3 windows carries "connection forcibly
closed" inside lines the adapter calls `progress`, so a text-based gate would have named the answer.

## What came back

| | Run 1 | Run 2 | Run 3 |
|---|---|---|---|
| Windows | 55 — 44 abnormal (28 machine down, 9 disk full, 7 network), 11 normal | same | same |
| Confirmed verdicts | 6 | 13 | 13 |
| "No confirmed cause" (rejected) | 3 | 28 | 29 |
| Runs that ended in an error | **46** | 14 | 13 |
| Correct on abnormal | **3/44** | **9/44** | **12/44** |
| Correct among confirmed | 3/6 | 9/13 | 12/13 |
| First draw already correct | 12/44 | 12/44 | 11/44 |
| Normal: "no cause" / confirmed / error | 0 / 0 / 11 | 7 / 1 / 3 | 7 / 0 / 4 |

Run 3 by class:

| Label | First draw correct | Published correct | Rejected | Error |
|---|---|---|---|---|
| Disk full (9) | 5 (56 %) | **4** | 4 | 1 |
| Network disconnection (7) | 6 (86 %) | **6** | 0 | 1 |
| Machine down (28) | 0 (0 %) | **2** | 18 | 7 |
| Normal (11) | — | 0 (one run-2 false positive is gone) | **7** | 4 |

Confusion matrix, run 3 (published class × dataset label):

| Label \ answer | disk_full | network | machine_down | a `progress:` burst | rejected | error |
|---|---|---|---|---|---|---|
| Disk full | 4 | 0 | 0 | 0 | 4 | 1 |
| Network disconnection | 0 | 6 | 0 | 0 | 0 | 1 |
| Machine down | 0 | 0 | 2 | 1 | 18 | 7 |
| Normal | 0 | 0 | 0 | 0 | 7 | 4 |

Of the 11 windows whose first draw was right: **8 are published** (5 network, 3 disk), 1 rejected,
2 errored. The other 4 of the 12 correct answers were not believed on the first draw — the model
named one class, the guard refused it, and the repair found another.

The two machine-down successes both came on a repair attempt after the model first blamed
`disk_full`. First draw for that class is still **0 of 28**.

Remaining errors in run 3: 7 `_check_effect` (the chain cites only the cause's own kinds), 4
`_check_override` (the discriminator is a kind the pick does not cover, or not the top candidate), 1
`_check_rival`, 1 the model cited a record outside the 60-line render.

## Variance: the number that is not stable

With identical prompts, identical pool and temperature 0, this endpoint still gives different
answers between runs:

| Comparison | First draws that differ | Window outcomes that differ |
|---|---|---|
| Run 1 → run 2 | 15 / 55 | 45 / 55 |
| Run 2 → run 3 | 16 / 55 | 35 / 55 |

Run 1 and run 2 happened to land on the same aggregate (12 first draws right, 12/44), which an
earlier version of this file called a determinism check. That was wrong: the per-window answers
differed in 15 windows and the totals matched by coincidence. Consequences:

- **Do not quote 27.3 % as the pipeline's accuracy.** The three runs give 6.8 %, 20.5 % and 27.3 %,
  and the last two differ by pure sampling. A defensible statement is "roughly 9–12 of 44 on the
  fixed pipeline, against 3 of 44 frozen".
- **The `progress:`-burst failure mode is real but its frequency is a sample**: 4 in run 2, 1 in
  run 3, including one normal window in run 2 and none in run 3.
- **The normal control is 7 of 11 in both fixed runs** — that one is stable, and it is the part the
  `NoConfirmedCause` fix was written for.

## Why machine down is still 0/28 first draws

The label is a VM-level injection; the container logs do not say "a node is gone". Across the 55
applications:

| Label | apps with `disk_error` | with `warning` | with `cleanup_warning` | with `task_retry` |
|---|---|---|---|---|
| Disk full (9) | **1** | 2 | 7 | 7 |
| Machine down (28) | 0 | 12 | 26 | 26 |
| Network disconnection (7) | 0 | 7 | 6 | 6 |
| Normal (11) | 0 | 5 | 10 | 10 |

`cleanup_warning` and `task_retry` are in nearly every window of every class, including normal ones
— they are YARN's routine churn, not a failure signal. The only class with an anchor of its own is
disk full, and even there `disk_error` appears in **1 of 9** applications. Network disconnection is
visible as a *rate*: 7 of 7 windows carry lease/renewal warnings, and 12 of 28 machine-down windows
carry the same lines, which is why 11 machine-down windows were first read as network.

## Cost and time

| | Run 1 | Run 2 | Run 3 |
|---|---|---|---|
| Wall per window | mean 7.73 s | 7.58 s | 7.58 s (55 windows ≈ 7 min) |
| System 2 calls | 111 | 108 | **105** (3 windows gated) |
| Tokens | 369 180 / 141 385 (119 832 reasoning) | 359 437 / 137 319 (116 375) | 349 020 / 134 643 (114 408) |
| Jev input | 276 785 | 276 785 | 276 785 |
| Cost at list | $0.044 / $0.152 | $0.043 / $0.148 | **$0.042 / $0.145** |

## What this does and does not settle

1. **It settles the "author-written window" objection only partly.** On 44 windows sliced and
   labelled by someone else, the fixed pipeline published **9 and 12** of 44 in two runs, and 3 of
   44 before the fixes. Nothing here supports a number above ~30 %.
2. **The fixes' aggregate effect cannot be separated from sampling.** Their *mechanisms* are
   deterministic and hold every run (25 lock errors → 0, 7 rival errors → 1); the accuracy delta
   (+6 to +9 windows) is within the run-to-run spread plus a real improvement — two samples cannot
   split the two.
3. **The normal control is now mostly honest, not correct.** 7 of 11 normal applications say "no
   confirmed cause" in both fixed runs; 4 still error; 1 confirmed a `progress:` burst in run 2 and
   none did in run 3.
4. **The truth is sometimes rejected.** Where the model names the right class and the repair
   changes its mind, the verdict is "no confirmed cause": honest, and still a lost answer.
5. **The no-evidence gate is small and exact.** 3 windows, one wrong answer and one error removed.
   It is the correct behaviour, not a measurable accuracy gain.
6. **`machine_down` at 2/28 remains a data fact, not a model fact.** The logs of a killed VM and a
   normal run differ less than the labels do.
7. **The scoreboard is unchanged**: `order scoreboard` = 15/15 floors PASS on the committed
   recordings, because it replays them offline and never re-runs the model.

## If this were to be fixed further

In order of measured impact: stop counting an absent kind as the rarest one in `rank._stats`
(unsupported candidates still compete and can win); refuse to confirm a `progress:` candidate at all
(1 wrong answer in run 3, 4 in run 2); let `_check_effect` accept a same-class record when the
window has one kind for everything (7 errors); and add node-level facts (container host, lost
attempt) to the Hadoop adapter, which is the only way the largest class could ever be read.

None of this is done here. The numbers above are the state of the repo at the commit that adds
this file.
