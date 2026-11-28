# Demo: obvious-only vs the full pipeline

Captured 2026-11-28. Every number below is the output of
`python -m order.evaluate docs/demo/artifacts/<mode>` over the committed
artifacts — nothing is quoted from memory. Regenerate with
`py scripts/demo.py` (see [Reproduce](#reproduce)).

## The script (3 minutes, spoken)

**0:00 — the hook.** Dr. House asks for the cause behind the obvious story.
We measured what actually happens: a reasoning model, handed a failure
timeline, *confirms* the obvious explanation even when the timeline
contradicts it. Here is that baseline, scored.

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

**2:15 — what the numbers say.** See the reading below the tables.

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
| tuesday-ssh | yes | yes | yes | yes | 1/1 | 0.97 | 2.8 s |
| wednesday-slowloris | **NO** | yes | **NO** | yes | 5/5 | 0.04 | 5.5 s |
| thursday-web | yes | yes | yes | yes | 5/5 | 0.12 | 4.9 s |
| checkout-cache | yes | yes | yes | yes | 10/10 | 0.96 | 4.2 s |

```
aggregate over 4 window(s):
  top-1 hit rate                3/4 = 0.75
  top-3 hit rate                4/4 = 1.00
  distractor-below-truth rate   3/4 = 0.75
  obvious-hypothesis rejection  4/4 = 1.00
  citation validity             21/21 = 1.00
  runtime (mean)                4328 ms
```

## Reading the numbers

- **tuesday / checkout — System 1 gets it.** Jev itself puts the truth at
  0.97 and 0.96; System 2 confirms both with validated citations (10/10 on
  checkout). The `explains_all` check says the obvious story alone accounts
  for almost nothing: 0.02 and 0.05.
- **thursday — the anti-bias layer wins one for the machinery.** Jev gave the
  true cause only **0.12** (the flaky-deploy story got 0.82). Rarity vs
  genericness still ranked the truth first, and when System 2 tried to leave
  the leader citing an event the leader *does* cover, the discriminator guard
  rejected the override — twice — so the mechanical verdict stood. Right
  answer, rescued by computation, not by prompt wording.
- **wednesday — the honest loss.** System 1 itself was primed by the obvious
  story: 0.95 for the backup, 0.04 for the truth. The anti-bias layer cut the
  gap (score -1.04 vs -1.72) but could not close it; System 2's override
  attempt was rejected by the guard for citing an event its pick does not
  cover. The falsification signal was there all along (`explains_all` 0.07 —
  the obvious story explains almost nothing) but nothing in today's ranking
  consumes it: wiring the too-easy rule into the ranking is exactly open
  issue #28. This window is our live demonstration of the thesis — the model
  is the bias.
- **citations.** All 21 cited records exist in their windows; every System 2
  chain additionally passed the timestamp-precedes-effect check — invalid
  chains are rejected and retried by `verify.py`, so validity is enforced by
  code, not trust.

## Judging weights (35/25/20/20)

| Claim | Number behind it | Weight |
|---|---|---|
| Hidden-cause accuracy | top-1 3/4 (baseline 0/4); top-3 4/4; distractor below truth 3/4 (baseline 0/4) | 35% |
| Bias & hypotheses | obvious rejected in 4/4 windows (baseline 0/4); `explains_all` 0.02–0.07 — the obvious story accounts for almost nothing, computed per window | 25% |
| Explainability | citation validity 21/21 = 100%; chains validated in `verify.py` before display | 20% |
| Prototype | one command (`py scripts/demo.py`) produced both artifact sets and scored them; Jev answers replay offline from the cache (`--offline`) | 20% |

Claims with no number behind them were deleted: there is no "user study", no
"interpretability score", no UI claim in this table beyond what runs.

## Reproduce

```
python -m order fetch --day tuesday          # once, for the CIC windows
py scripts/demo.py                           # both modes, all four scenarios, scored
python -m order.evaluate docs/demo/artifacts/full      # re-score the captured artifacts
python -m order.evaluate docs/demo/artifacts/obvious-only
```

- Jev answers are cached under `data/cache/jev`; with the cache present the
  captured probabilities are byte-stable (`--offline` refuses to go online).
- System 2 is a live call (temperature 0) and has no capture cache yet, so its
  confidence varies slightly between captures; its citation chains are
  validated either way. Atomic caching of both transports is open issue #25.
- The per-window Jev probabilities on this capture (0.97 / 0.04 / 0.12 / 0.96)
  differ from the earlier capture quoted in `docs/devpost.md`
  (0.96 / 0.81 / 0.95): the scenarios were rewritten since. Wednesday has been
  the contested window in every capture on record — its Jev probability slid
  0.81 -> 0.71 -> 0.58 -> 0.53 -> 0.41 -> 0.33 -> 0.04 across scenario
  revisions (see the history in `data/cache/jev`).
- `scripts/demo.py` assembles the same core pieces the one-command runner
  (#21) will expose; when the runner lands, the driver switches to it.
