# Demo: obvious-only vs the full pipeline

Captured 2026-11-28 with **one producer per story** (#37): the `full` mode is
`order.runner.run_scenario` itself — the same scenario load, event adapters,
candidate pool and model caches as `python -m order run` and the UI fixtures.
Every number below is the output of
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
explanation and stop. Then the full pipeline.

**2:15 — what the numbers say.** See the reading below the tables: System 2
falsified the obvious story in all four windows, and every window's final
answer is the true cause.

**2:45 — close.** One command produced these artifacts; the evaluator that
scored them is the same one CI can run on a clean checkout, and the candidate
ids are identical to `ui/fixtures` — one recorded run per scenario, no forked
canon.

## Baseline: obvious-only (accept the obvious story)

```
aggregate over 4 window(s):
  top-1 hit rate                0/4 = 0.00
  top-3 hit rate                4/4 = 1.00
  distractor-below-truth rate   0/4 = 0.00
  obvious-hypothesis rejection  0/4 = 0.00
  citation validity             n/a
  runtime (mean)                3 ms
```

The baseline never ranks the true cause first, never puts the distractor below
it, and never rejects the obvious story. In every window the truth gets
probability 0.00 — it is not even in the story.

## Full pipeline

| Window | top-1 | top-3 | distractor below | obvious rejected | citations | truth p (Jev) | confidence |
|---|---|---|---|---|---|---:|---:|
| tuesday-ssh | yes | yes | yes | yes | 3/3 | 0.96 | 0.96 |
| wednesday-slowloris | yes | yes | yes | yes | 3/3 | 0.81 | 0.85 |
| thursday-web | yes | yes | yes | yes | 5/5 | 0.95 | 0.92 |
| checkout-cache | yes | yes | yes | yes | 3/3 | 0.93 | 0.90 |

```
aggregate over 4 window(s):
  top-1 hit rate                4/4 = 1.00
  top-3 hit rate                4/4 = 1.00
  distractor-below-truth rate   4/4 = 1.00
  obvious-hypothesis rejection  4/4 = 1.00
  citation validity             14/14 = 1.00
  runtime (mean)                70 ms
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
  0.06.
- **thursday — confirmed at 0.92.** The flaky-deploy story was rejected and
  the low-and-slow XSS probe won with five validated citations. `explains_all`
  0.02.
- **checkout — confirmed at 0.90, and the honest lowlight of the previous
  capture is gone.** On the seeds-only pool of the earlier capture, System 2
  overrode the correct ranking with a structurally valid but causally wrong
  discriminator and re-asserted the obvious provider story. On the runner's
  pool (authored candidates plus generated bursts) Jev returns a different
  answer set, and System 2 confirms the true deploy/redis story, rejecting
  `provider_outage` after falsification. The override is a property of the
  weaker prompt, not of the pipeline — the guard, the too-easy rule and the
  per-kind pools together closed it. `explains_all` 0.03.
- **citations.** All 14 cited records resolve in their windows, and every
  chain passed the timestamp-precedes-effect check before being accepted —
  invalid chains are rejected and retried by `verify.py`, so validity is
  enforced by code, not trust.

## Judging weights (35/25/20/20)

| Claim | Number behind it | Weight |
|---|---|---|
| Hidden-cause accuracy | top-1 4/4 (baseline 0/4); top-3 4/4; distractor below truth 4/4 (baseline 0/4) | 35% |
| Bias & hypotheses | obvious rejected 4/4 (baseline 0/4), each by explicit falsification, not by score alone; `explains_all` 0.02–0.06 — the obvious story accounts for almost nothing, computed per window | 25% |
| Explainability | citation validity 14/14 = 100%; chains validated in `verify.py` before display; only rendered lines are citable (#34) | 20% |
| Prototype | one command (`py scripts/demo.py`) produced both artifact sets and scored them; both model layers replay from the committed caches (`--offline`), from any working directory | 20% |

Claims with no number behind them were deleted: there is no "user study", no
"interpretability score", no UI claim in this table beyond what runs.

## Reproduce

```
python -m order fetch --day tuesday          # once, for the CIC windows
py scripts/demo.py                           # both modes, all four scenarios, scored
python -m order.evaluate docs/demo/artifacts/full      # re-score the captured artifacts
python -m order.evaluate docs/demo/artifacts/obvious-only
```

- Both model layers replay from the committed caches (`data/cache/jev`,
  `data/cache/verify`): `py scripts/demo.py --offline` reproduces this capture
  without network access, from any working directory — the cache resolves
  against the repo root, never the CWD (#37).
- The `full` artifacts are the runner lane: their candidate ids and verdicts
  match `ui/fixtures/checkout-cache.json` and friends record for record. The
  `obvious-only` mode is the one custom producer left — the baseline needs no
  model calls by definition.
- Jev probabilities on this capture (0.96 / 0.81 / 0.95 / 0.93) differ from
  the devpost table only on checkout (0.96 → 0.93): the pool now includes
  generated per-kind bursts, so Jev answers a slightly different question.
  Wednesday has been the contested window across every historical capture
  (0.81 → 0.71 → 0.58 → 0.53 → 0.41 → 0.33 → 0.04 on the seeds-only pool;
  history in `data/cache/jev`) — the variance of identical prompts is real,
  which is why the caches are committed and replayed, not re-asked.
- The runner prints an over-budget warning for the three CIC windows (~2.6–2.8k
  tokens against the 2500 budget, #26's upstream problem); the capture still
  resolves every citation, so the warning is recorded here rather than
  silently dropped.
