# Recorded responses

`--offline` and `python ui/serve.py` replay these files; they never touch the network.

- `jev/<sha>.json` — one System 1 (`POST /v1/systemone`) response, keyed by the
  request payload (model + rendered state + questions). Written by `JevClient`.
- `verify/<sha>.json` — one System 2 chat response, keyed by the exact messages
  sent to the reasoning model. Written by `LLMClient(cache_dir=...)`.

A **live run** writes a new file after each successful call. `--offline` reads a
file and raises an explicit error when the key is missing — it never degrades to
"no explanation".

The committed `jev/` and `verify/` entries are the **recorded demo run** behind
the numbers in [`docs/devpost.md`](../../docs/devpost.md) (Tuesday 0.96,
Wednesday 0.81, Thursday 0.95) plus the hand-curated checkout scenario. They are
demo artifacts, not a substitute for a live run: the keys are content hashes, so
editing a scenario, the rendering, or the prompt invalidates them on purpose.

To re-record after a prompt or scenario change:

```bash
python -m order run --scenario tuesday-ssh --noise on > /dev/null   # live, writes caches
python -m order run --scenario tuesday-ssh --noise on --offline     # must match
```

Do not edit these by hand. If a cache miss happens during judging, the command
prints the missing file name; run the same command once with network access.

`--stability` (#56) is four ordinary runs over perturbed windows, so its variants are
cached here too: a recorded set replays with `--offline --stability`
(`checkout-cache`, `hadoop-disk-full`). The variant whose window was never recorded raises
the usual explicit miss.

`--redact` (#58) rewrites the payload *before* the key is taken, so a redacted run
never reads an unredacted answer. Both halves are recorded: the five shipped
windows have an unredacted entry (what the demo replays) and a redacted one
(`--offline --redact`, measured in `docs/redaction.md`, #67), and the candidate id
is a payload key too, so a redacted entry stores `<ip:n>` where the raw text had an
address (#61).
