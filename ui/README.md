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
| #19 wire to real pipeline output | seam ready, mock by default | `adapters/` |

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
  "meta": { "engine", "runtime_ms", "offline", "token_estimate", "generated_at" }
}
```

`events` is the full map so citations can resolve; `window` is what the operator
sees after filters. `score` is computed as
`log p_jev + λ·rarity − μ·genericness` — in the mock it is recomputed from the
fixture weights, which is also how the real ranking should be displayed.

### Endpoints expected from core

```
GET  /api/scenarios   -> { scenarios: [...] }
POST /api/run         -> result shape above
     body: { scenario, source, noise, distractor, breakCitation }
```

`adapters/http.js` raises `AdapterError` on transport, HTTP and JSON failures and
the board shows the reason; it never falls back to fixtures silently.

## Fixtures

Three scenarios: `tuesday-ssh-patator`, `wednesday-slowloris`,
`checkout-cache` (a second domain, which is what proves #18). Each ships an
obvious distractor, a hidden cause, citations and the raw event map.

Dev flag `break citation` (`&break=1`) appends a citation to a record that does
not exist, to exercise the #19 error path.

## Deliberate deviations

- **No Tailwind CDN** (project UI standard): the demo must run with the network
  unplugged. Tokens, semantic HTML, visible focus states and WCAG-AA contrast are
  kept by hand in `styles.css`.
- **No framework**: Node is not installed in this environment; a build step is a
  demo risk for no benefit at this size.

## Known gaps

- Panels were verified at 912×670 (single column). The 3-column demo layout
  (≥1100px) is CSS-only and not visually confirmed in this environment.
- `http.js` is untested against a real core — it has no server yet (#21).
