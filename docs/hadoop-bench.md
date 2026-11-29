# The 55-window Hadoop benchmark: what the pipeline does on labels nobody here wrote

This is the answer to "does it work on real data?" with no hand-sliced windows. Every other window
in this repo was cut around a story we wrote. Here **LogHub Hadoop's `abnormal_label.txt`** decides
both the window (an application's own span) and the answer (its class), the candidate pool is fixed
before the first run, and the script never reads a message pattern to help itself.

Result after the two fixes below, in one line: **9 of 44 abnormal windows published the dataset's
class (20.5 %), 28 of 55 runs answered "no confirmed cause", 14 of 55 ended in an error, and 7 of the
11 normal windows returned the advertised "no cause" instead of a crash.**

The same script on the same data, before those two fixes, published **3 of 44 (6.8 %)**, answered
3 windows, and errored on 46. Both runs are committed: `bench/results/hadoop-55-before.{json,csv}`
and `bench/results/hadoop-55.{json,csv}`.

Reproduce: `python -m order fetch --dataset hadoop` once, then `uv run python bench/hadoop.py`.

## The freeze

Set in `bench/hadoop.py` before the first run and unchanged since (commit `e7cd1e5`, which contains
no results). The stronger claim — that both runs used exactly this file — is checkable, not proven.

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

## The two fixes, and the fact that they were tuned on this benchmark

Both changes were derived from the first run's failure list. The 20.5 % is therefore **not a
holdout** — it is what happens when you repair the pipeline against these errors and run again. The
untouched part (machine down) stays where it was, which is the only internal control there is.

1. **A real "no confirmed cause" path** (`verify.NoConfirmedCause`, #79). When the model confirms a
   candidate the lock forbids and the repair attempt does the same, the run now returns a `rejected`
   verification with no claims instead of raising. Everything else still raises: a missing citation
   or a circular chain is a broken answer, not a finding. Before, the 25 lock-refusals were errors,
   so the pipeline could not say "no cause" even when its own ranking had already said it.
2. **`_check_rival` asks for a citation only where one can exist.** A rival whose kinds have no
   record in the window is already unsupported, so the confirmation is not required to cite against
   it; and a pick's distinctive kinds are intersected with the window, because `disk_full` declares
   `disk_error`, which 8 of 9 disk-full runs never show. Before, the guard demanded a record of a
   kind the window did not contain and refused a correct answer as unprovable.

## What came back

| | Before | After |
|---|---|---|
| Windows | 55 — 44 abnormal (28 machine down, 9 disk full, 7 network), 11 normal | same |
| Confirmed verdicts | 6 | **13** |
| "No confirmed cause" (rejected) | 3 | **28** |
| Runs that ended in an error | **46 (84 %)** | **14 (25 %)** |
| Correct on abnormal | **3/44 (6.8 %)** | **9/44 (20.5 %)** |
| Correct among confirmed | 3/6 | **9/13** |
| First draw already correct | 12/44 | 12/44 (unchanged) |
| Normal windows that said "no cause" | 0/11 | **7/11** |
| Normal windows that confirmed something | 0 | **1** (`progress:TaskAttemptImpl`) |
| Normal windows that errored | 11 | 3 |

By class:

| Label | First draw correct | Published correct, before → after | After: rejected | After: error |
|---|---|---|---|---|
| Disk full (9) | 7 (78 %) | 1 → **3** | 2 | 2 |
| Network disconnection (7) | 5 (71 %) | 2 → **5** | 1 | 1 |
| Machine down (28) | 0 (0 %) | 0 → **1** | 18 | 8 |
| Normal (11) | — | — → 1 false positive | **7** | 3 |

Confusion matrix, after (published class × dataset label):

| Label \ answer | disk_full | network | machine_down | a `progress:` burst | rejected | error |
|---|---|---|---|---|---|---|
| Disk full | 3 | 0 | 0 | 2 | 2 | 2 |
| Network disconnection | 0 | 5 | 0 | 0 | 1 | 1 |
| Machine down | 0 | 0 | 1 | 1 | 18 | 8 |
| Normal | 0 | 0 | 0 | 1 | 7 | 3 |

The first draw is identical in both runs (12/44, and 7/9, 5/7, 0/28 per class) because the first
prompt did not change and temperature is 0. That is a determinism check, not a second sample.

## Where the answers died

Of the 12 windows whose first draw was already right, **6 are now published** (was 3), 3 are
rejected, 3 still error. The other 3 of the 9 correct answers were **not believed on the first
draw**: the model named `disk_full`, the guard refused it, and the repair attempt found
`network_disconnection` (twice) or `machine_down` (once). So "9 of 44" includes 3 answers the model
only reached after being contradicted.

The remaining 14 errors:

| Reason | Count |
|---|---|
| `_check_effect`: the chain cites only the cause's own kinds | 6 |
| `_check_override`: the discriminator is a kind the pick does not cover, or not the top-ranked candidate | 6 |
| `_check_rival`: no citation against the runner-up (where one was possible) | 1 |
| the model cited a record that is not in the 60-line render | 1 |

And **4 windows confirmed a `progress:` burst** as the root cause — a background kind, YARN's own
churn, named as the reason. One of them is a normal window, i.e. the only false positive the
pipeline produced on the control set. That failure mode is still unguarded.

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

The single machine-down success (`application_1445094324383_0001`, confidence 0.73) came on the
repair attempt after the model first blamed `disk_full`. One of 28, reached only after a
contradiction, is not evidence that the class is now detectable.

## Cost and time

| | Before | After |
|---|---|---|
| Wall per window | mean 7.73 s | mean **7.58 s** (55 windows ≈ 7 min) |
| System 2 calls | 111 | 108 |
| Tokens | 369 180 prompt, 141 385 completion (119 832 reasoning); Jev 276 785 input | 359 437 prompt, 137 319 completion (116 375 reasoning); Jev 276 785 input |
| Cost at list | $0.044 low / $0.152 typical | **$0.043 low / $0.148 typical** |

## What this does and does not settle

1. **It settles the "author-written window" objection only partly.** On 44 windows sliced and
   labelled by someone else, the published accuracy is **20.5 %**, not the 15/15 the scoreboard
   shows — and 3 of the 9 were reached after the model was contradicted. The scoreboard measures the
   pipeline against its own ground truth; this measures it against a label nobody here wrote.
2. **The 20.5 % is not a generalization estimate.** Both fixes were chosen by reading this
   benchmark's failures (`docs/hadoop-bench.md` before the fixes listed them in this order). A
   different dataset would find its own failure modes. What is fair to say: the fixes behaved as
   predicted — the normal windows (7/11) and the rival guard (7 errors → 1) were named in advance.
3. **The normal control is now mostly honest, not correct.** 7 of 11 normal applications say "no
   confirmed cause"; 3 still error; 1 confirms a `progress:` burst. The pipeline can now decline,
   but it also still invents a cause on 1 of 11 quiet windows.
4. **The truth is now sometimes rejected.** 3 windows where the model had named the right class end
   as "no confirmed cause": the repair attempt changed its mind. That is an honest verdict, and it
   still costs a right answer.
5. **`machine_down` at 1/28 remains a data fact, not a model fact.** The logs of a killed VM and a
   normal run differ less than the labels do; a 60-line render cannot recover a distinction the log
   never made.
6. **Nothing else in the pipeline was touched after seeing the results**, and the scoreboard is
   unchanged: `order scoreboard` = 15/15 floors PASS on the committed recordings.

## If this were to be fixed further

In order of measured impact: stop counting an absent kind as the rarest one in `rank._stats`; refuse
to confirm a `progress:` candidate at all (4 wrong answers, including the only normal false
positive); let `_check_effect` accept a same-class record when the window has one kind for
everything (6 errors); and add node-level facts (container host, lost attempt) to the Hadoop adapter
so machine-down exists in the timeline at all — that last one is the only way the largest class
could ever be read.

None of this is done here. The numbers above are the state of the repo at the commit that adds
this file.
