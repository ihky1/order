# Order

Hackathon prototype for the **"Dr. House"** challenge: when the first explanation looks obvious,
it is usually wrong. Order connects diverse, seemingly unrelated events, separates signal from
noise, and surfaces the hidden root cause with an evidence chain you can check.

## How it works

A dual-process pipeline:

- **System 1 — fast screening.** Contrastive-LM (CLM-8B), an open-source contrastive state–action
  model, scores each candidate root cause against a compact prose timeline, then our anti-bias
  ranking penalizes generic "obvious" explanations and promotes rare co-occurring signals.
- **System 2 — verification.** A reasoning LLM tests the top candidates, tries to falsify the
  obvious hypothesis, checks temporal/causal consistency, and returns a transparent chain of
  evidence tied to concrete records and timestamps.

## Status

Planning stage — this repository currently contains the implementation plan, not the code.

## Run

Nothing to run yet. The reproducible run command will land here once Step 6 of the plan is done.

## Plan

See [plan.md](plan.md) for the architecture, dataset and ground-truth setup, the step-by-step
build plan, and how the demo maps to the judging criteria.
