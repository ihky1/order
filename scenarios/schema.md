# Scenario schema

One JSON file per scenario. It is the contract between data, the engine, the UI and the evaluator:
if it is not in here, the core does not see it.

```json
{
  "id": "tuesday-ssh",
  "title": "Tuesday: SSH brute force",
  "description": "Login failures during a noisy scanning window.",
  "domain": "network",
  "domain_label": "Network / host",
  "sources": ["cicids", "sshd", "deploy"],
  "window": { "start": "2017-07-04T14:00:00", "end": "2017-07-04T15:20:00" },
  "obvious_explanation": "A user keeps mistyping the password.",
  "candidates": [
    { "id": "ssh_patator", "role": "true", "kinds": ["auth_failure"],
      "description": "Automated SSH password guessing from one host at machine rate." },
    { "id": "user_typo", "role": "distractor", "kinds": ["flow"],
      "description": "One user repeatedly failing their own password." },
    { "id": "expired_key", "role": "alternative", "kinds": ["tls_error"],
      "description": "An expired client key rejecting logins." }
  ],
  "evidence": ["192.168.10.50-22-192.168.10.14-49222-6"],
  "noise": { "duplicates": 0.05, "skew_seconds": 30, "unrelated_incident": false }
}
```

## Rules (enforced by `python -m order.scenario check`)

| Field | Rule |
|---|---|
| `id` | non-empty, unique per file; used in the UI and cache keys |
| `sources` | ≥1 adapter name |
| `window` | ISO timestamps, `start < end` |
| `obvious_explanation` | non-empty; the hypothesis a human would stop at |
| `candidates` | unique `id`s; **exactly one** `role: "true"` (zero allowed when `honest_no_cause` is true, #68); **≥1** `role: "distractor"`; rest `"alternative"` |
| `candidates[].kinds` | **required**, non-empty list; event `kind`s that support this cause. Drives rarity and genericity in ranking, temporal refutation and discriminators. Without it the anti-bias layer would switch itself off silently (rarity 0, nothing to refute), so the file is rejected. A `confirmed` chain must also cite at least one event of another failing kind, so a cause's own lines cannot confirm themselves (#76) |
| `evidence` | ≥1 `record_id`; every id must resolve in the sources |
| `noise` | optional; defaults `duplicates=0`, `skew_seconds=0`, `unrelated_incident=false`, `background_kinds=[]` |
| `noise.background_kinds` | event `kind`s that are background traffic (benign flows, 200s); the `--noise off` view hides them |
| `domain`, `domain_label`, `description` | optional presentation metadata; never used by ranking or verification |
| `illustrative` | optional; `true` when the timeline is hand-curated rather than captured (the UI shows a badge) |
| `honest_no_cause` | optional; `true` marks a window whose honest answer is "no confirmed cause". Such a window may omit the `role: true` candidate entirely (the truth is not in the pool, #68). The scoreboard floors it to a `rejected` verdict instead of the top-1 floor (#55); ranking and the UI ignore it |

Ground truth never comes from generated text — only from dataset labels plus window bounds.

## Event files

If `scenarios/<id>/events.jsonl` exists, `order run` reads it and never fetches raw data — every
shipped scenario has one. For the three CIC scenarios the file is the whole normalized day, because
the noise pass runs before the window is cut: a window-only excerpt would pick different duplicates
and skews and change the run. Regenerate the CIC files with
`python scripts/export_cic_scenarios.py` (needs `data/raw/`); the Hadoop, checkout and no-cause
directories carry deterministic `generate.py` scripts instead.
