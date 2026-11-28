# Order

Hackathon prototype for the **"Dr. House"** challenge: when the first explanation looks obvious,
it is usually wrong. Order connects diverse, seemingly unrelated events, separates signal from
noise, and surfaces the hidden root cause with an evidence chain you can check.

## How it works

A dual-process pipeline:

- **System 1 — fast screening.** Jev (TypeSafe's hosted System One API) scores each candidate root
  cause against a compact structured failure window with calibrated probabilities, then our
  anti-bias ranking penalizes generic "obvious" explanations and promotes rare co-occurring signals.
- **System 2 — verification.** A reasoning LLM tests the top candidates, tries to falsify the
  obvious hypothesis, checks temporal/causal consistency, and returns a transparent chain of
  evidence tied to concrete records and timestamps.

## Status

Planning stage — this repository currently contains the implementation plan, not the code.

## Data

Built on **CIC-IDS-2017** network flows, fetched from a
[timestamped mirror](https://huggingface.co/datasets/bvk/CICIDS-2017) of the
[original dataset](https://www.unb.ca/cic/datasets/ids-2017.html) — see
[plan.md](plan.md#2-dataset--ground-truth) for the source repo, mirrors and slicing policy.

## Run

Nothing to run yet. The reproducible run command will land here once Step 6 of the plan is done.
Configuration so far: put `TYPESAFE_API_KEY` in `.env` (git-ignored).

## Plan

See [plan.md](plan.md) for the architecture, dataset and ground-truth setup, the step-by-step
build plan, and how the demo maps to the judging criteria.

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

