# Order

Hackathon prototype for the **"Dr. House"** challenge: when the first explanation looks obvious,
it is usually wrong. Order connects diverse, seemingly unrelated events, separates signal from
noise, and surfaces the hidden root cause with an evidence chain you can check.

## How it works

A dual-process pipeline over one normalized event timeline:

- **Adapters, not domain logic.** Any source plugs in as a thin adapter emitting
  `Event(timestamp, source, entity, kind, message, record_id)`; the core never knows what a "flow"
  or a "deploy" is, so the same engine runs on network data and on any other event log.
- **System 1 — fast screening.** Jev (TypeSafe's hosted System One API) scores each candidate root
  cause against a compact structured failure window with calibrated probabilities, then our
  anti-bias ranking penalizes generic "obvious" explanations and promotes rare co-occurring signals.
- **System 2 — verification.** A reasoning LLM tests the top candidates, tries to falsify the
  obvious hypothesis, checks temporal/causal consistency, and returns a transparent chain of
  evidence tied to concrete records and timestamps.

## Status

Planning stage — this repository currently contains the implementation plan, not the code.

## Data

Demo dataset: **CIC-IDS-2017** network flows, from the verified
[`GeneratedLabelledFlows` mirror](https://huggingface.co/datasets/Mireu-Lab/CIC-IDS) of the
[original dataset](https://www.unb.ca/cic/datasets/ids-2017.html). A committed non-network scenario
proves the core is source-agnostic. See
[plan.md](plan.md#2-data-ground-truth--adapters) for sources, adapters, scenarios and the data
traps we hit.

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

