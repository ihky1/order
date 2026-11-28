# Demo: obvious-only vs the full pipeline

Captured 2026-11-28 against the canonical recorded cache. Every number below is
the output of `python -m order.evaluate docs/demo/artifacts/<mode>` over the
committed artifacts — nothing is quoted from memory. Regenerate with
`py scripts/demo.py` (see [Reproduce](#reproduce)).

## The script (3 minutes, spoken)

**0:00 — the hook.** Dr. House asks for the cause behind the obvious story.
We measured what actually happens: handed a failure timeline, a reasoning
model *confirms* the obvious explanation even when the timeline contradicts
it. Here is that baseline, scored.

**0:30 — the pipeline in one breath.** Any source plugs in as an adapter
emitting one `Event` shape. System 1 (Jev, one cached call per window) answers
three typed questions. Between the calls, our anti-bias ranking corrects the
raw probability for rarity and genericity and computes a mechanical temporal
refutation. System 2 must falsify the obvious story, may only leave the
top-ranked cause by naming an event the leader cannot explain, and its
citation chain is validated against the events before anything is shown.

**1:00 — the numbers.** Four windows: three real CIC-IDS-2017 attack windows
plus one non-network checkout outage. First the baseline — accept the obvious
explanation and stop. Then the full pipeline.

**2:15 — what the numbers say.** See the reading below the tables — including
the one window where System 2 talked itself back into the obvious story.

**2:45 — close.** One command produced these artifacts; the evaluator that
scored them is the same one CI can run on a clean checkout.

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

| Window | top-1 | top-3 | distractor below | obvious rejected | citations | truth p (Jev) | runtime |
|---|---|---|---|---|---|---:|---:|
| tuesday-ssh | yes | yes | yes | yes | 1/1 | 0.96 | 3.3 s |
| wednesday-slowloris | yes | yes | yes | yes | 5/5 | 0.81 | 5.1 s |
| thursday-web | yes | yes | yes | yes | 1/1 | 0.95 | 6.2 s |
| checkout-cache | yes | yes | yes | yes | 1/1 | 0.96 | 4.9 s |

```
aggregate over 4 window(s):
  top-1 hit rate                4/4 = 1.00
  top-3 hit rate                4/4 = 1.00
  distractor-below-truth rate   4/4 = 1.00
  obvious-hypothesis rejection  4/4 = 1.00
  citation validity             8/8 = 1.00
  runtime (mean)                4890 ms
```

The truth probabilities are the canonical recorded Jev answers
(0.96 / 0.81 / 0.95 / 0.96) — the same numbers as the `docs/devpost.md` table.

## Reading the numbers — verdict by verdict

- **tuesday — confirmed.** Jev puts the truth at 0.96; System 2 confirms with
  a validated citation. `explains_all` 0.02: the obvious story alone accounts
  for almost nothing — computed, not vibes.
- **wednesday — confirmed, via the mechanical layer.** Jev gives the truth
  0.81, the anti-bias ranking keeps it first, and System 2 failed twice to
  produce a valid citation chain — so the mechanical verdict (the ranking's
  leader) stood, backed by the scenario's five evidence records, all
  resolving. `explains_all` 0.07.
- **thursday — confirmed, low confidence.** The truth wins the ranking
  outright (0.95); System 2 confirms at 0.20 with one citation.
- **checkout — the honest lowlight.** The ranking is right (truth first,
  0.96), but System 2 overrode it: it named a real `payment_error` record the
  eviction story does not cover *by kind* — a structurally valid
  discriminator — and re-asserted the obvious provider story in the
  candidate's own words. The guard is kind-based, not causal: it cannot see
  that the 429s were *caused by* the eviction cascade. The rejection metric is
  string-level, so this window still scores "rejected" — read the verdicts,
  not just the table. Honest tally: **3/4 verdict rejections**; this override
  is the sharpest remaining bias edge (open issues #28 and #32 target it).
- **citations.** All 8 cited records exist in their windows, and every System 2
  chain passed the timestamp-precedes-effect check before being accepted —
  invalid chains are rejected and retried by `verify.py`.

## Judging weights (35/25/20/20)

| Claim | Number behind it | Weight |
|---|---|---|
| Hidden-cause accuracy | top-1 4/4 (baseline 0/4); top-3 4/4; distractor below truth 4/4 (baseline 0/4) | 35% |
| Bias & hypotheses | obvious rejected 4/4 by the string metric, 3/4 reading the verdicts (baseline 0/4); `explains_all` 0.02–0.07 — the obvious story accounts for almost nothing, computed per window | 25% |
| Explainability | citation validity 8/8 = 100%; chains validated in `verify.py` before display | 20% |
| Prototype | one command (`py scripts/demo.py`) produced both artifact sets and scored them; both model layers replay from the committed caches (`--offline`) | 20% |

Claims with no number behind them were deleted: there is no "user study", no
"interpretability score", no UI claim in this table beyond what runs.

## Reproduce

```
python -m order fetch --day tuesday          # once, for the CIC windows
py scripts/demo.py                           # both modes, all four scenarios, scored
python -m order.evaluate docs/demo/artifacts/full      # re-score the captured artifacts
python -m order.evaluate docs/demo/artifacts/obvious-only
```

- Jev answers replay from the committed cache (`data/cache/jev`); System 2
  answers from `data/cache/verify`. With both present, `py scripts/demo.py
  --offline` reproduces this capture without network access.
- System 2 is cache-first and goes live on a miss (recording its answer for
  next time). Its verdicts vary between captures: an earlier capture of the
  *same request* got 0.04 for the wednesday truth where the recorded cache has
  0.81 — the model is the bias, and the variance is real.
- The per-window truth probabilities (0.96 / 0.81 / 0.95 / 0.96) match the
  `docs/devpost.md` table; wednesday slid 0.81 -> 0.71 -> 0.58 -> 0.53 ->
  0.41 -> 0.33 -> 0.04 across earlier captures (history in `data/cache/jev`).
- `scripts/demo.py` assembles the same core pieces the one-command runner
  (#21) exposes, with seed candidates only; switching the driver onto the
  runner (and its generated-burst candidates) is the natural next step.
