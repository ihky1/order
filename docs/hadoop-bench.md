# The 55-window Hadoop benchmark: what the pipeline does on labels nobody here wrote

This is the answer to "does it work on real data?" with no hand-sliced windows. Every other window
in this repo was cut around a story we wrote. Here **LogHub Hadoop's `abnormal_label.txt`** decides
both the window (an application's own span) and the answer (its class), the candidate pool is fixed
before the first run, and the script never reads a message pattern to help itself.

Result, in one line: **3 of 44 abnormal windows answered correctly (6.8 %); 46 of 55 runs ended in
an error rather than a verdict; and not one of the 11 normal windows returned the advertised
"no confirmed cause".**

Reproduce: `python -m order fetch --dataset hadoop` once, then `uv run python bench/hadoop.py`.
Raw rows and the per-window CSV are in `bench/results/`.

## The freeze

Set in `bench/hadoop.py` before the first run and unchanged since. The commit that adds the script
does not contain the results, so the order is visible in history — though the stronger claim (that
the run used exactly this file) is not provable, only checkable.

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
  stays low and every distractor stays `locked`. This is the strict configuration.
- Window = first and last event of the application. Evidence = first record of each non-progress
  kind, capped at four, by a rule.
- No retries beyond the built-in one repair, no re-runs after seeing a result, every window kept.

## What came back

| | |
|---|---|
| Windows | **55** — 44 abnormal (28 machine down, 9 disk full, 7 network), 11 normal |
| Runs that produced a verdict | **9** (3 rejected, 6 confirmed) |
| Runs that ended in an error | **46 (84 %)** |
| Correct on abnormal | **3/44 (6.8 %)** |
| Correct among the 6 confirmed verdicts | 3/6 (the other 3 confirmed a `progress:` burst) |
| First draw already correct | **12/44 (27 %)** |

By class, the picture is not one number:

| Label | First draw correct | Clean verdict | Published correct | Refused / rejected |
|---|---|---|---|---|
| Disk full (9) | **7 (78 %)** | 4 | 1 | 4 refused, 2 rejected, 2 confirmed a symptom |
| Network disconnection (7) | **5 (71 %)** | 3 | 2 | 4 refused, 1 rejected |
| Machine down (28) | **0 (0 %)** | 1 | 0 | 27 refused, 1 confirmed a symptom |
| Normal (11) | — | 0 | — | 11 refused, none said "no cause" |

Confusion matrix (published class × dataset label), refusals collapsed:

| Label \ answer | disk_full | network | machine_down | symptom | rejected | refused |
|---|---|---|---|---|---|---|
| Disk full | 1 | 0 | 0 | 2 | 2 | 4 |
| Network disconnection | 0 | 2 | 0 | 0 | 1 | 4 |
| Machine down | 0 | 0 | 0 | 1 | 0 | 27 |
| Normal | 0 | 0 | 0 | 0 | 0 | 11 |

## Where the answers died

Of the **12 windows whose first draw was already right**, only 3 were published:

- **5 ended in an error** — the repair pass re-confirmed the same candidate and failed the same
  guard again;
- **3 were rejected** — the repair pass changed its mind and confirmed nothing;
- **1 flipped to a `progress:` symptom.**

Error taxonomy across all 46 failures (`bench/results/hadoop-55.json`, `error` column):

| Reason | Count |
|---|---|
| `locked`: Jev scored the confirmed candidate as not accounting for the window | 25 |
| `_check_effect`: the chain cites only the cause's own kinds | 7 |
| `_check_rival`: no citation against the runner-up | 7 |
| `_check_override`: the discriminator is locked or missing | 5 |
| a generated `progress:` candidate refused on the same guards | 2 |

Two things follow. First, **the lock is doing most of the work**: in 25 of 46 failures the model had
confirmed a story Jev said explains nothing, and the pipeline refused to publish it. In that sense
the guards prevented 25 wrong answers — but they produced an error, not the honest "no cause". Second,
**the remaining guards destroy right answers**: 9 of 12 correct first draws did not survive.

## Why machine down scores zero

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
disk full, and even there `disk_error` appears in **1 of 9** applications: the adapter only emits it
for DiskChecker lines, and most disk-full runs surface as ordinary retries. The model still reaches
`disk_full` first in 7 of 9 by reading text — the anchor is not what saves it.

Network disconnection is visible as a *rate*: 7 of 7 windows carry the lease/renewal warnings, and
12 of 28 machine-down windows carry the same lines, which is why 11 machine-down windows were first
read as network.

## Cost and time

| | |
|---|---|
| Wall per window | mean **7.73 s** (55 windows ≈ 7 min) |
| System 2 calls | 111 for 55 windows (48 windows needed the one repair) |
| Tokens | 369 180 prompt, 141 385 completion (119 832 reasoning); Jev 276 785 input |
| Cost at list | **$0.044** low, **$0.152** typical |

## What this does and does not settle

1. **It settles the "author-written window" objection.** On 44 windows sliced and labelled by
   someone else, the published accuracy is **6.8 %**, not the 14/14 the scoreboard shows. The two
   numbers measure different things: the scoreboard measures the pipeline against its own ground
   truth; this measures it against a label nobody here wrote.
2. **It does not prove the idea is wrong — it shows the guards and the taxonomy are tuned for
   authored windows.** 27 % of first draws were right, and the guards threw away 9 of 12 of them.
   On curated data the same guards were the story. Here they are the bottleneck.
3. **The normal-window control failed completely.** 11 of 11 normal applications produced an error
   instead of `rejected`, because the model always confirms *something* and the lock then has
   nothing to do but refuse. A pipeline that cannot say "no cause" when its own candidate is locked
   is not the pipeline the README describes.
4. **Three windows confirmed a `progress:` burst as the root cause** — a background kind, a
   by-product of YARN, named as the reason. That is the worst failure mode and it is not guarded.
5. **One configuration only.** A different `obvious_explanation` would unlock the distractors and
   turn the 25 lock-refusals into 25 wrong answers: the answer rate would rise, the accuracy would
   not. The first-draw number (12/44) is the part independent of that choice.
6. **`machine_down` at 0/28 is a data fact, not a model fact.** The logs of a killed VM and a normal
   run differ less than the labels do; a 60-line render cannot recover a distinction the log never
   made.

## If this were to be fixed

In order of measured impact: give the pipeline a real "no confirmed cause" path when a confirmation
is blocked (fixes 11 normal windows and most of the 25); stop counting an absent kind as the rarest
one in `rank._stats`; let `_check_effect` and `_check_rival` accept a cited record of the same class
when the window has one kind for everything; and add the node-level facts (container host, lost
attempt) to the Hadoop adapter so machine-down exists in the timeline at all.

None of this is done here. The numbers above are the state of the repo at the commit that adds
this file.
