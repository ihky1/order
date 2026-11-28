# 2 - vcdPR1M3

**Find the hidden root cause when the obvious answer sounds right.**

---

## Inspiration

The "Dr. House" challenge asks you to look past the first explanation. We found something worse: the reasoning model itself believes the first explanation.

Given a timeline that *refuted* "the backup saturated the link", it confidently confirmed it anyway — twice, with citations pointing at the wrong records. So we built a pipeline that refuses to be talked into a story.

## What it does

Any source plugs in as a thin adapter emitting one shape, and nothing else reaches the core:

```python
Event(timestamp, source, entity, kind, message, record_id)
```

The engine never learns what a *flow*, a *deploy* or a *patient* is.

**System 1 — Jev** (TypeSafe's hosted System One API) answers three typed questions about a failure window in one call: which candidate explains it, whether *any* candidate does, and whether the obvious explanation alone accounts for everything.

**Between the systems — our anti-bias ranking:**

$$
\text{score}(c) = \log p_{\text{Jev}}(c) + \lambda\cdot\text{rarity}(c) - \mu\cdot\text{genericness}(c) - 5\cdot\mathbb{1}[\text{refuted}(c)]
$$

A candidate is **refuted** when its evidence ends before the leading explanation's evidence begins: it cannot have produced those events, whatever the story says.

**System 2 — verification.** A reasoning model must falsify the obvious hypothesis, may override the ranking only by naming a `discriminator` event the top candidate cannot explain, and must cite a real record whose timestamp precedes the claimed effect.

## How we built it

- Python 3.13, `uv`, **standard library only** — no pandas, no framework.
- **22 atomic GitHub issues** in four parallel lanes: data, core, UI, demo. Every issue had a measurable "done when".
- **Seven small modules** for the core, each covered by fast, assert-based tests.
- Data: **CIC-IDS-2017**, validated on the real attack windows instead of hand-made fixtures.

## Challenges we ran into

**The dataset fought back.** One mirror ships hour-stripped timestamps (157k of 322k rows out of order). The usable one uses a 12-hour clock without AM/PM, `latin-1` where `0x96` is a control character — a lookup written with a real dash silently drops all 2,180 attack rows — and 288,602 all-NaN padding rows.

**The model was the bias.** Prompt wording did nothing. A computed contradiction did.

**Our own fixes had bugs.** The first refutation rule rejected the *earlier* of two sequential attacks just for ending first, so we anchored it on the leading explanation. And our first fixture never actually separated the hypotheses — the model wasn't wrong, our test was.

## Accomplishments that we're proud of

Three real, untouched windows, no retuning:

| Window | Hidden cause | Jev | System 2 |
|---|---|:--:|:--:|
| Tue — SSH brute force | `ssh_patator` | **0.96** | confirmed 0.96 |
| Wed — slowloris | `slowloris` | **0.81** | confirmed 0.85 |
| Thu — web attacks | `xss` | **0.95** | confirmed 0.92 |

Distractor probability never exceeded **0.07**, and every citation resolved to a real record — enforced by code, not by trust.

## What we learned

If a constraint matters, **compute it**. `explains_all = 0.02` is a fact; "please be objective" is a wish.

The model is a storyteller. The pipeline is the skeptic.

And data cleaning *is* the project — every trap above would have looked like a model failure at demo time.

## What's next for 2 - vcdPR1M3

- Commit the three CIC scenarios as first-class files, plus a hand-curated **non-network** timeline (a checkout outage where "the payment provider is down" is wrong) to prove the core is domain-agnostic.
- A three-panel demo: the obvious explanation, the weak signals System 1 surfaced, and the verified cause with a clickable chain of evidence.
- An evaluation script printing the four scored metrics, so these numbers reproduce on a clean checkout.
- Adapters for logs, metrics and tickets — any incident timeline, not just network flows.
