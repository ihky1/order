# Demo: obvious-only vs raw Jev vs the full pipeline

Captured 2026-11-28 with **one producer per story** (#37) and **three lanes**
(#43): the `full` mode is `order.runner.run_scenario` itself — the same
scenario load, event adapters, candidate pool and model caches as
`python -m order run` and the UI fixtures; the `jev-only` mode replays the
full lane's System 1 cache entry, so it costs zero model calls. Every number
below is the output of
`python -m order.evaluate docs/demo/artifacts/<mode>` over the committed
artifacts — nothing is quoted from memory. Regenerate with
`py scripts/demo.py` (see [Reproduce](#reproduce)).

## The script (3 minutes, spoken)

**0:00 — the hook.** Dr. House asks for the cause behind the obvious story.
We measured what actually happens: handed a failure timeline, a reasoning
model *confirms* the obvious explanation even when the timeline contradicts
it. Here is that baseline, scored.

**0:30 — the pipeline in one breath.** Any source plugs in as an adapter
emitting one `Event` shape. System 1 (Jev, one cached call per window) answers
three typed questions over a pool of authored candidates plus generated
per-kind bursts. Our anti-bias ranking corrects the raw probability for
rarity and genericness, applies the too-easy rule before verification, and
computes a mechanical temporal refutation. System 2 must falsify the obvious
story, may only leave the top-ranked cause by naming a rendered event the
leader cannot explain, and its citation chain is validated against the events
before anything is shown.

**1:00 — the numbers.** Four windows: three real CIC-IDS-2017 attack windows
plus one non-network checkout outage. First the baseline — accept the obvious
explanation and stop. Then the same windows with nothing but raw System 1 —
no ranking, no verification (#43) — to show how much of the work was already
done. Then the full pipeline.

**2:15 — what the numbers say.** See the reading below the tables: raw
System 1 already ranks the truth first everywhere on these recorded answers,
System 2 falsified the obvious story in all four windows, and every window's
final answer is the true cause. The pipeline's contribution here is not
accuracy — it is the falsification, the guard and the auditable chain.

**2:45 — close.** One command produced these artifact sets; the evaluator
that scored them is the same one CI can run on a clean checkout, and the
candidate ids are identical to `ui/fixtures` — one recorded run per scenario,
no forked canon.

## Baseline: obvious-only (accept the obvious story)

```
aggregate over 4 window(s):
  top-1 hit rate                0/4 = 0.00
  top-3 hit rate                4/4 = 1.00
  distractor-below-truth rate   0/4 = 0.00
  obvious-hypothesis rejection  0/4 = 0.00
  citation validity             n/a
  citation precedence           n/a
  citation effect unstated      0 claim(s) without effect_at
  runtime (mean)                3 ms
```

The baseline never ranks the true cause first, never puts the distractor below
it, and never rejects the obvious story. In every window the truth gets
probability 0.00 — it is not even in the story.

## Middle lane: raw Jev (no ranking, no System 2)

The argmax of `best_explanation.probabilities`, `score = log p`, no
anti-bias correction, no too-easy rule, no verification, no citations. It
replays the full lane's cache entry — the questions payload is byte-identical,
so this column costs zero model calls (#43).

| Window | raw winner | raw p | runner-up | raw p | margin |
|---|---|---:|---|---:|---:|
| tuesday-ssh | ssh_patator | 0.96 | user_typo | 0.04 | 0.92 |
| wednesday-slowloris | slow_read | 0.81 | flash_crowd | 0.12 | 0.69 |
| thursday-web | xss_attack | 0.95 | flaky_deploy | 0.04 | 0.91 |
| checkout-cache | cache_eviction | 0.98 | provider_outage | 0.02 | 0.96 |

```
aggregate over 4 window(s):
  top-1 hit rate                4/4 = 1.00
  top-3 hit rate                4/4 = 1.00
  distractor-below-truth rate   4/4 = 1.00
  obvious-hypothesis rejection  4/4 = 1.00
  citation validity             n/a
  citation precedence           n/a
  citation effect unstated      0 claim(s) without effect_at
  runtime (mean)                60 ms
```

The honest reading: **on the recorded answers, raw System 1 already picks the
truth everywhere.** The pipeline's contribution on this capture is therefore
not accuracy — it is the falsification-backed rejection of the obvious story,
the calibrated confidence, and the auditable citation chain that raw Jev does
not produce. The middle lane exists so that the day raw Jev wavers shows up
as a number instead of a claim: today the closest margin is wednesday's 0.81
vs `flash_crowd` 0.12. Jev's own window-level answers (`noul`, shipped raw in
these artifacts) agree from inside the model: `explains_all` — the obvious
story alone accounting for every event — sits at 0.02–0.06 per window, and
`fits_anything` ranges from 0.19 (thursday, where even the pipeline's own
doubt caveat fires in the UI) to 0.64 (checkout).

## Full pipeline

| Window | top-1 | top-3 | distractor below | obvious rejected | citations | truth p (Jev) | confidence |
|---|---|---|---|---|---|---:|---:|
| tuesday-ssh | yes | yes | yes | yes | 3/3 | 0.96 | 0.96 |
| wednesday-slowloris | yes | yes | yes | yes | 3/3 | 0.81 | 0.85 |
| thursday-web | yes | yes | yes | yes | 5/5 | 0.95 | 0.92 |
| checkout-cache | yes | yes | yes | yes | 9/9 | 0.98 | 0.97 |

```
aggregate over 4 window(s):
  top-1 hit rate                4/4 = 1.00
  top-3 hit rate                4/4 = 1.00
  distractor-below-truth rate   4/4 = 1.00
  obvious-hypothesis rejection  4/4 = 1.00
  citation validity             20/20 = 1.00
  citation precedence           0/20 = 0.00
  citation effect unstated      20 claim(s) without effect_at
  runtime (mean)                54 ms
```

The offline replay runs in milliseconds; a live run is dominated by the two
model calls per window.

## Reading the numbers — verdict by verdict

- **tuesday — confirmed at 0.96.** The obvious story (mistyped password) was
  falsified: System 2 rejected `user_typo` and `expired_key` after trying to
  falsify them. `explains_all` 0.02 — the obvious story alone accounts for
  almost nothing, computed per window.
- **wednesday — confirmed at 0.85.** The backup story did not survive
  falsification (`backup_spike`, `flash_crowd` rejected), and the mechanical
  timing check plus the ranked leader agreed with System 2. `explains_all`
  0.06. The committed answer is the **sixth** live attempt, not the first: the
  five before it confirmed `backup_spike`, and the `locked` guard refused each,
  because Jev scores the backup story as not accounting for the window. This is
  the weak window — `checkout` and `tuesday` answer correctly on the first draw.
- **thursday — confirmed at 0.92.** The flaky-deploy story was rejected and
  the low-and-slow XSS probe won with five validated citations. `explains_all`
  0.02.
- **checkout — confirmed at 0.97 with a nine-claim chain.** System 2
  rejected `provider_outage`, `ticket:user_b`, `payment_ok:payments-api` and
  `traffic_spike` after falsification, and every one of the nine cited
  records resolves in the window. `explains_all` 0.04. The history of this
  window is the demo's honest lowlight turned three ways: on the seeds-only
  pool, System 2 overrode the correct ranking with a causally wrong
  discriminator; the runner's pool (authored candidates plus generated bursts)
  closed that override (#37); and #26's windowing change then moved the
  recorded Jev answer from 0.93 to 0.98 and grew the chain from 3 claims to 9.
  Each step is a committed cache entry — `data/cache/jev` keeps all of them.
- **the middle lane's verdict on all of this.** Raw Jev already scores the
  obvious story at 0.02–0.07 and ranks the truth first in all four windows.
  What the full pipeline adds is visible by comparing the columns: rejected
  alternatives with named falsifications, a guard-validated verdict, and 20
  citations where the middle lane offers none.
- **citations.** All 20 cited records resolve in their windows, and every
  chain passed the timestamp-precedes-effect check before being accepted —
  invalid chains are rejected and retried by `verify.py`, so validity is
  enforced by code, not trust.

## When the data cannot answer — the refusal window

The board and the scoreboard ship a fifth window, `no-cause` (#68), and it is not
in the tables above on purpose: its point is the verdict that has no winner. A
payment provider rate-limits `/charge` from 14:02 (429s, then the 500s that are
failed retries), the pager reports 8% errors from 14:12, and at 14:28 — eighteen
minutes after the first 500 — operations roll out `payments-api v2.0.0`. Every
line about the rollout is exculpatory: the diff touches no charge, retry or
timeout code, there are no restarts, and the error rate is 0.2% when it lands.
The candidate pool holds only what the window could support — the deploy, an
earlier Redis eviction that ended at 13:58, and generated per-kind bursts — so
the real cause (the provider's quota) is nowhere in the pool. Jev still puts the
deploy first (p=0.59) and is only 0.62 that any candidate fits the window;
`explains_all` is 0.02. System 2 falsifies the deploy with a dated citation: the
rollout started at 14:28, the errors at 14:10, so it cannot be their cause, and
the other candidates are refuted the same way (`their evidence ends at 13:58,
before 14:28`). The confirmation guard (#76) closes the other door: a verdict
for the deploy must cite at least one record of a kind the deploy does not
itself emit, so a chain of deploy lines alone can never confirm it. The verdict
is `rejected` at 0.92 — "No confirmed cause: The
v2.0.0 payments deploy broke charge requests was falsified" — the board's panel
01 keeps the story the humans told first and panel 03 shows the refusal with its
reasons. The refusal is the correct answer because nothing in the pool produces
a 429 or a 500; naming any of them would be a guess dressed as a proof. The
contrast is measured, not asserted: with the provider story added as a candidate
in a scratch copy, the same window confirms at 0.97 with six cited records.
`honest_no_cause: true` in `scenarios/no-cause.json` floors that: the scoreboard
fails the build if this window ever returns `confirmed`.

## Judging weights (35/25/20/20)

| Claim | Number behind it | Weight |
|---|---|---|
| Hidden-cause accuracy | top-1 4/4 (baseline 0/4, raw Jev also 4/4); top-3 4/4; distractor below truth 4/4 (baseline 0/4) | 35% |
| Bias & hypotheses | obvious rejected 4/4 (baseline 0/4), each by explicit falsification, not by score alone; raw Jev's own `noul.explains_all` puts the obvious story at 0.02–0.06 per window — it accounts for almost nothing | 25% |
| Explainability | citation validity 20/20 = 100%; precedence is measured since #74 - the scoreboard has 15 claims resolving and preceding their `effect_at`, and 31 more (the recorded demo artifacts and the three CIC cache entries) state none, so their precedence is reported as unstated, never as a pass; chains validated in `verify.py` before display; only rendered lines are citable (#34) | 20% |
| Prototype | one command (`py scripts/demo.py`) produced all three artifact sets and scored them; both model layers replay from the committed caches (`--offline`) from any working directory; the middle lane adds zero model calls (byte-identical payload, same cache entry) | 20% |

Claims with no number behind them were deleted: there is no "user study", no
"interpretability score", no UI claim in this table beyond what runs.

## Reproduce

```
# only to re-extract the committed scenario excerpts; the demo itself needs no raw data
python -m order fetch --day tuesday && python scripts/export_cic_scenarios.py
python scripts/demo.py                        # all three lanes, all four scenarios, scored
python -m order.evaluate docs/demo/artifacts/obvious-only
python -m order.evaluate docs/demo/artifacts/jev-only
python -m order.evaluate docs/demo/artifacts/full
```

The committed artifact sets were recorded before #74 added `effect_at` to citation
rows, so their aggregate reports `citation precedence 0/20` with 20 unstated
claims; rerunning the demo on current code records the field (the full lane then
reports 9/20, 11 unstated).

- Both model layers replay from the committed caches (`data/cache/jev`,
  `data/cache/verify`): `py scripts/demo.py --offline` reproduces this capture
  without network access, from any working directory — the cache resolves
  against the repo root, never the CWD (#37).
- The `full` artifacts are the runner lane: their candidate ids and verdicts
  match `ui/fixtures/*.json` record for record (checkout was re-synced after
  #26's windowing change moved the recorded answer). The `obvious-only` and
  `jev-only` modes are the two custom producers; neither needs a model call
  the full lane did not already make.
- Jev probabilities on this capture (0.96 / 0.81 / 0.95 / 0.98) differ from
  the devpost table only on checkout (0.96 → 0.98, via 0.93 in the #37
  capture): the pool now includes generated per-kind bursts and #26's
  windowing change altered the rendered state, so Jev answered a slightly
  different question. Wednesday has been the contested window across every
  historical capture (0.81 → 0.71 → 0.58 → 0.53 → 0.41 → 0.33 → 0.04 on the
  seeds-only pool; history in `data/cache/jev`) — the variance of identical
  prompts is real, which is why the caches are committed and replayed, not
  re-asked.
- This capture was taken while `TOKEN_BUDGET` was 2500, so it includes an
  over-budget warning for the three CIC windows (~2.6–2.8k tokens). #45 re-based
  the cap to 3000 on measurement and the warning is silent for every shipped
  window; `order.evaluate` scores identically before and after, because the
  budget only sets the flag and never changes the rendered state.
