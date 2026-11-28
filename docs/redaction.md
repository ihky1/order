# Redaction, measured (#67)

`--redact` (#58) rewrites every outgoing payload — emails, IPs, credential URLs,
UUIDs, tokens and 7+ digit ids become stable `<kind:n>` placeholders, keys included —
before the payload is cached or sent. It shipped opt-in because nobody had measured
what it does to the verdicts. This is that measurement, on all five shipped windows:
live calls (Jev `jev-1.14.0`, System 2 `gpt-oss-120b`), 2026-11-28.

```bash
for s in tuesday-ssh wednesday-slowloris thursday-web checkout-cache hadoop-disk-full; do
  python -m order run --scenario "$s" --redact
done
```

## The recorded answer vs a redacted live run

| window | recorded (unredacted, pinned) | redacted live | same cause? | `meta.redacted` |
|---|---|---|---|---|
| tuesday-ssh | `ssh_patator` 0.96 p, 0.96 conf, 3 cit | `ssh_patator` 0.98 p, 0.96 conf, 2 cit | yes | `{id: 1, ip: 60}` |
| wednesday-slowloris | `slow_read` 0.81 p, 0.85 conf, 3 cit | **`backup_spike`** 0.80 p, 0.92 conf, 1 cit | **no** | `{ip: 55}` |
| thursday-web | `xss_attack` 0.95 p, 0.92 conf, 5 cit | **`unrelated:unrelated-service`** (leader `xss_attack` 0.28 p), 0.90 conf, 1 cit | **no** | `{ip: 45}` |
| checkout-cache | `cache_eviction` 0.98 p, 0.97 conf, 9 cit | `cache_eviction` 0.98 p, 0.97 conf, 9 cit | yes | `{}` (no addresses) |
| hadoop-disk-full | `disk_full` 0.95 p, 0.95 conf, 5 cit | `disk_full` 0.91 p, 0.92 conf, 1 cit | yes | `{id: 51}` |

Two of five disagree. That table alone cannot say whether redaction or the model
caused it, because the recorded answers are single samples pinned months apart from
the live call.

## Same window, same session: redacted vs unredacted

The control is a fresh unredacted run per window (scratch cache directory, so the
pinned answer cannot answer for it):

| window | unredacted live (control) | redacted live | same cause? |
|---|---|---|---|
| tuesday-ssh | `ssh_patator` 0.97 p, 0.97 conf, 2 cit | `ssh_patator` 0.98 p, 0.96 conf, 2 cit | yes |
| wednesday-slowloris | `backup_spike` 0.97 p, 0.96 conf, 3 cit | `backup_spike` 0.80 p, 0.92 conf, 1 cit | yes |
| thursday-web | run failed: guard rejected the override (`flaky_deploy` cannot cite a `web_attack` discriminator) | `unrelated:unrelated-service`, 0.90 conf, 1 cit | no pair |
| checkout-cache | `cache_eviction` 0.97 p, 0.85 conf, 1 cit | `cache_eviction` 0.98 p, 0.97 conf, 9 cit | yes |
| hadoop-disk-full | `disk_full` 0.93 p, 0.94 conf, 3 cit | `disk_full` 0.91 p, 0.92 conf, 1 cit | yes |

Where a pair exists, redaction changed no window's cause: the same candidate wins,
with the same confidence band and a chain that still resolves. The wednesday truth
loses in **both** arms — the unredacted control confirms `backup_spike` too — so
that disagreement belongs to the model, not to redaction. Checkout's chain shrank
from 9 citations (recorded) to 1 (control) without any redaction at all, which is
the same point from the other direction.

The model's answers are sampled: identical prompts, same reported Jev version,
different probabilities and different citation chains. That is why the demo
replays committed caches instead of re-asking (see the variance note in
`docs/demo.md`). Thursday is the one window with no valid pair, and its redacted
run confirmed a generated noise candidate — the pipeline's weakest answer in this
set, on either arm.

## Decision

`run_upload` (the upload lane and therefore the UI's "Run my incident") now
**defaults to `redact=True`**. No paired window changed its cause or lost its
citing chain, and the unpaired window's alternative was a failed run; the privacy
risk is the project's largest, so a default that hides user addresses costs
nothing measurable here.

`order run --scenario ...` keeps `--redact` opt-in: the five redacted recordings
are committed, so `--offline --redact` replays exactly what the table shows, and
the unredacted recordings still replay exactly what the demo shows. A redacted
payload and an unredacted one never share a cache entry (the key is taken after
redaction, #58).

Limits worth stating: one live draw per arm; the model's sampling is larger than
any redaction effect we could measure this way; and redaction is a mitigation, not
a guarantee — free text and unknown formats can still leak.

## Reproduce

```bash
# the redacted recordings replay offline
for s in tuesday-ssh wednesday-slowloris thursday-web checkout-cache hadoop-disk-full; do
  python -m order run --scenario "$s" --redact --offline
done

# the control arm: same windows, unredacted, without touching the committed caches
python -m order run --scenario tuesday-ssh --cache-dir /tmp/fresh
```
