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
| #44 Jev's window-level answers on the board | done | `components/noul.js`, `noul` in the contract, caveat in panel 03 |
| #48 guided first run | done | `components/guide.js` — one dismissible line, hover spotlights the panel |
| #49 plain-language tooltips | done | `title` attrs in `candidates.js`/switches; the legend sentence lives in the window header |
| #50 bring your own incident | done | `#upload-box`, `adapters/*.js upload()`, `serve.py /api/upload`, `src/order/custom.py` |
| #51 permalink, trust badge, layout check | done | `#copy-link`, `renderCitationSummary`, "Known gaps" below |

Selection lives in the URL (`?scenario=…&source=…&noise=0&distractor=0`), so any
demo state is a shareable link and switching never reloads the page; the
**Copy link** button next to *Run* just advertises it (#51).

Permalink honesty (#65): an uploaded incident cannot travel in a URL — its
events are not re-fetchable, so while one is on screen the Scenario picker shows
a disabled **uploaded incident — `<file>`** option instead of a scenario id the
board is not displaying, and Copy link refuses out loud ("This run cannot be
shared — an uploaded incident lives only in this tab") instead of copying a link
that would silently show the last *picked* scenario. Reloading lands on that
picked scenario with a one-time note that the uploaded board is gone. Encoding
the upload itself (sessionStorage + URL marker) is a Phase 2 idea.

## Bring your own incident (#50)

**Bring your own incident** above the board takes any `.csv`, `.jsonl` or
`.json` file plus one line — *what did humans blame first?*. The form carries
its own format guide (**What should the file look like?**): the required columns,
an example row in both formats, the limits (≤5,000 rows, ≤5 MB) and a
[`template-incident.csv`](template-incident.csv) download. The guide and the
template work offline; only **Run my incident** needs a live server.

| Column | Required | Meaning |
|---|---|---|
| `timestamp` | yes | ISO-8601 local wall time (`2026-11-28T14:05:27`); an offset is dropped, never converted. |
| `source` | no | Who emitted it; missing → the file name. |
| `entity` | yes | Host, service or user the event is about. |
| `kind` | yes | Your coarse event class (`http_500`, `deploy`, `cache_eviction`); the ranking counts these. |
| `message` | yes | One human-readable sentence; quote it if it contains commas. |
| `record_id` | yes | Unique in the file — a citation must resolve to exactly one row. |

As soon as a file is picked, the form checks it locally (`ui/lib/dataset.js`):
row count, missing columns, JSONL parse errors and duplicate `record_id`s with
line numbers, before the server's authoritative parse. A broken row still fails
the upload with its own reason — a silently partial analysis is worse than a named
error.

`order.custom` builds an ephemeral scenario from the file: the blame line becomes
the obvious explanation and the only seeded candidate (a distractor with no
declared event kinds — a story that claims the whole window), the candidates are
generated bursts, and everything downstream (Jev → anti-bias rank → System 2 →
citations) runs unchanged. No truth is invented; the result is labeled
`domain_label: "your data"`.

Uploads need the **live** pipeline (`python ui/serve.py --live`, board with
`?api=1`) because user data has no recorded caches to replay; an offline server
refuses `/api/upload` with that reason. The form is visible in every mode: in
mock and offline replay the format guide and template stay usable, and
**Run my incident** is disabled with the reason on the box where the hint lives
(#66). Uploads are **redacted by default** (#67): addresses, tokens, long ids and
the candidate ids built from them leave the machine as `<kind:n>` placeholders,
and the real ids are restored from the answer before the board renders — measured
on the shipped windows in `docs/redaction.md`. The shipped `sample-incident.csv`
(93 rows: a deploy everyone blames, a redis eviction burst nobody noticed) is one
click away via **Use sample file**; the 8-row `template-incident.csv` shows the
smallest shape that runs.

### Alert intake (#69)

An alert can prefill the form instead of a human retyping it:

```bash
curl -X POST localhost:8765/api/incident -d '{"service":"checkout","window_start":"2026-11-28T14:00","window_end":"2026-11-28T14:30","blame":"provider outage"}'
# -> {"incident": {...}, "url": "/?api=1&service=checkout&from=2026-11-28T14%3A00%3A00&to=..."}
```

The answer is a link; opening it fills **Service**, **From**, **To** and the blame
line from `?service=&from=&to=&blame=`, and nothing runs until the human chooses
the file and presses **Run my incident** — the events are not in the URL, so the
link can never analyze a file the person did not pick. A bad field answers 400
with `"field": "window_start"` and the form stays untouched; timestamps are naive
local ISO-8601 (an offset is rejected, not silently shifted). `from`/`to` trim
the file to the alert's window — an export often covers more than the incident.
The prefill mapping is `ui/lib/prefill.js`, checked with `node --test ui/tests/`.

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
  "noul": { "fits_anything", "explains_all" },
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
POST /api/upload      -> the same result shape, for a user's own file (#50)
     body: { name, blame, events (file text), service?, window_start?, window_end? }   — --live only
POST /api/incident    -> { incident, url } — an alert's fields become a prefilled form link (#69)
     body: { service, window_start, window_end, blame? }   — never runs a file
```

Both call `order.runner`, the same code as `python -m order run`. The server
replays `data/cache/` by default (demo must work with Wi-Fi off) and accepts
`--live` to call Jev and System 2. `adapters/http.js` raises `AdapterError` on
transport, HTTP and JSON failures and the board shows the reason; it never falls
back to fixtures silently.

## Fixtures

Five scenarios: `tuesday-ssh`, `wednesday-slowloris`, `thursday-web` (the three
CIC-IDS windows in `docs/devpost.md`), `checkout-cache` (a second domain, which
is what proves #18), and `no-cause` (the window whose recorded answer is "no
confirmed cause", #68).

The three network fixtures and the `no-cause` window are output of
`python -m order run --offline`, so the candidate probabilities, verdict and
citations match the recorded run and the devpost table:

```
python -m order run --scenario tuesday-ssh      --offline --out ui/fixtures/tuesday-ssh-patator.json
python -m order run --scenario wednesday-slowloris --offline --out ui/fixtures/wednesday-slowloris.json
python -m order run --scenario thursday-web     --offline --out ui/fixtures/thursday-web.json
python -m order run --scenario no-cause         --offline --out ui/fixtures/no-cause.json
```

(`--out` writes compact JSON; the files are machine-generated, and whitespace
doubled their size.) `checkout-cache` and `no-cause` are hand-curated timelines,
not captured incidents, so they carry `"illustrative": true` and the UI renders
an **illustrative** badge next to the domain chip. The flag is in the data, not
a hard-coded exception.

Dev flag `break citation` (`&break=1`) appends a citation to a record that does
not exist, to exercise the #19 error path. It is URL-only by design (spec,
Screen 1): the header carries demo controls, not dev flags, and the status bar
gains a "broken citation injected" chip only while it is on.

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

- Layout check (#51): the ≤1100px single-column stacking was verified visually at
  1000 CSS px (panels expand, `max-height` released). The 3-column board at
  ≥1100px is still CSS-only: this environment's browser cannot open a 1920px
  window, so confirm it once on the demo machine — open any scenario fullscreen
  and check the three panels sit side by side.
- `http.js` is exercised against `serve.py` manually; there is no browser test
  runner in this environment.
- Uploads were verified through `order.custom` end-to-end with stubbed model
  transports (`tests/test_custom.py`) and through the UI in mock mode (the named
  "needs the live pipeline" error); a real live upload needs API keys, which this
  environment does not have (see `data/cache/README.md`).
