# Order — demo UI

Static, dependency-free front end for the diagnostic board. No build step, no
npm, works offline (hackathon demo requirement).

```bash
python ui/serve.py --port 8765 --open
```

Then open <http://127.0.0.1:8765/>.

## What is here

| Issue | State | Where |
|---|---|---|
| #17 three panels on mock data | done | `index.html`, `components/panels.js`, `components/candidates.js`, `fixtures/*.json` |
| #18 scenario / source / noise / distractor switches | done | `state.js`, `app.js`, `components/panels.js` |
| #19 wire to real pipeline output | done | `adapters/`, `serve.py` (`/api/scenarios`, `/api/run`) |
| #31 fixtures vs demo story | done | `fixtures/`, `illustrative` badge in `app.js` |

Selection lives in the URL (`?scenario=…&source=…&noise=0&distractor=0`), so any
demo state is a shareable link and switching never reloads the page.

## The seam: one adapter, one contract

`app.js` never touches fixtures. It calls:

```js
adapter.listScenarios()            // -> [{ id, label, domain, domain_label }]
adapter.runScenario(state)         // -> result (see below)
```

`adapters/index.js` picks the implementation:

| URL | Adapter |
|---|---|
| `/` | `mock.js` — reads `fixtures/*.json` |
| `/?api=1` | `http.js` — core on the same origin |
| `/?api=http://host:8000` | `http.js` — core elsewhere |

### Result shape (validated at runtime)

`adapters/contract.js` checks every run. A mismatch renders a warning banner
listing the exact missing field instead of a broken board, so switching to real
core is a diagnostic, not a guessing game.

```jsonc
{
  "scenario": { "id", "label", "domain", "domain_label",
                "window": { "start", "end" } },
  "sources": [{ "id", "label", "kind" }],
  "weights": { "lambda", "mu" },
  "obvious": { "cause", "confidence", "reason", "verdict", "rejection_note" } | null,
  "candidates": [{ "id", "cause", "role", "p_jev", "rarity", "genericness",
                   "explains_all", "fits_anything", "score", "rank",
                   "supporting_event_ids" }],
  "too_easy": { "generic_id", "rare_id", ... } | null,
  "verdict": { "root_cause", "confidence", "reasoning", "alternatives": [...] },
  "citations": [{ "claim", "record_id", "timestamp", "source" }],
  "events": { "<record_id>": { "record_id", "timestamp", "source", "entity",
                               "kind", "message", "noise" } },
  "window": [ /* events after source/noise filters */ ],
  "options": { "source", "noise", "distractor", "breakCitation" },
  "meta": { "engine", "runtime_ms", "offline", "token_estimate", "generated_at" }
}
```

`events` is the click-through map, not a window copy (#39): it holds exactly the
records a citation, a candidate's supporting chip or a rejected alternative
points at, so every clickable id resolves while the fixture stays small
(`window` carries the full timeline the operator sees). `options` echoes the
run request; a core that omits it is legal and `app.js` normalizes it to
defaults (`noise: true, distractor: true, source: "all"`) — only a present-but-
malformed value, e.g. `options.noise: "yes"`, is named by the contract banner
(#38). `score` is computed as
`log p_jev + λ·rarity − μ·genericness` — in the mock it is recomputed from the
fixture weights, which is also how the real ranking should be displayed.

### Endpoints served by `serve.py`

```
GET  /api/scenarios   -> { scenarios: [{id, label, domain, domain_label}] }
POST /api/run         -> result shape above
     body: { scenario, source, noise, distractor, breakCitation }
```

Both call `order.runner`, the same code as `python -m order run`. The server
replays `data/cache/` by default (demo must work with Wi-Fi off) and accepts
`--live` to call Jev and System 2. `adapters/http.js` raises `AdapterError` on
transport, HTTP and JSON failures and the board shows the reason; it never falls
back to fixtures silently.

## Fixtures

Four scenarios: `tuesday-ssh`, `wednesday-slowloris`, `thursday-web` (the three
CIC-IDS windows in `docs/devpost.md`) and `checkout-cache` (a second domain,
which is what proves #18).

The three network fixtures are output of `python -m order run --offline`, so the
candidate probabilities, verdict and citations match the recorded run and the
devpost table:

```
python -m order run --scenario tuesday-ssh      --offline --out ui/fixtures/tuesday-ssh-patator.json
python -m order run --scenario wednesday-slowloris --offline --out ui/fixtures/wednesday-slowloris.json
python -m order run --scenario thursday-web     --offline --out ui/fixtures/thursday-web.json
```

(`--out` writes compact JSON; the files are machine-generated, and whitespace
doubled their size.) `checkout-cache` is a hand-curated timeline, not a captured
incident, so it carries `"illustrative": true` and the UI renders an
**illustrative** badge next to the domain chip. The flag is in the data, not a
hard-coded exception.

Dev flag `break citation` (`&break=1`) appends a citation to a record that does
not exist, to exercise the #19 error path.

### Citations back to raw rows

A CIC record id is the flow tuple plus its minute bucket
(`172.16.0.1-22-192.168.10.50-ssh_patator-20170704T1509`), stable across benign
sampling. To check a citation against the raw capture, grep the tuple and the
minute — the adapter aggregates one bucket out of many rows, so a cited
attack minute matches ~110 raw rows, not 1:

```
grep -c "172.16.0.1,.*,192.168.10.50,22,6,4/7/2017 3:09,.*SSH-Patator" \
  data/raw/Tuesday-WorkingHours.pcap_ISCX.csv   # -> 110
```

## Deliberate deviations

- **No Tailwind CDN** (project UI standard): the demo must run with the network
  unplugged. Tokens, semantic HTML, visible focus states and WCAG-AA contrast are
  kept by hand in `styles.css`.
- **No framework**: Node is not installed in this environment; a build step is a
  demo risk for no benefit at this size.

## Known gaps

- Panels were verified at 912×670 (single column). The 3-column demo layout
  (≥1100px) is CSS-only and not visually confirmed in this environment.
- `http.js` is exercised against `serve.py` manually; there is no browser test
  runner in this environment.
