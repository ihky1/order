# AGENTS.md

Rules for anyone — human or agent — changing this repo.

## 1. Sync first, before you read or edit anything

Teammates push straight to `main` while you work, so your checkout goes stale in minutes.

```bash
git fetch && git log --oneline HEAD..origin/main
```

- Commits listed? `git pull --ff-only`. Never force-push, never rewrite shared history.
- Re-read every file you are about to change. A function, line number or signature you were told
  about may have moved, or been rewritten, since you last looked.
- Never reopen a closed issue, and never close one to tidy the board. Close it only when its
  **Done when** holds in `main`, and name the commit that proves it.

## 2. Every function and method has a docstring

A docstring says what the function **guarantees**, plus the trap a reader needs to check it by hand.
One to three lines.

- Lead with behaviour: `"""Cache hit, offline miss, or a live call -> the raw answer body."""`
- Name the invariant, especially when a plausible edit would break it: "an offset must not shift a
  wall-clock comparison", "ids are expected unique, so a duplicate is a data bug", "refutations are
  judged against the best base score, not against each other".
- No "Args/Returns" boilerplate, no restating the signature, no `"""Do X."""` when the body already
  says X louder.
- Done when a reader can answer *"is this right?"* without reading the body.
- Do not add docstrings to `tests/` — the assert message is the docstring there.

## Checks before you push

```bash
for t in tests/*.py; do uv run python "$t"; done
```

Every suite prints `ok`; anything else is a stop, not a retry.
