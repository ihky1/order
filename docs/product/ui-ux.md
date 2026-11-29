# Order — UI/UX spec

Companion to `docs/product/roadmap.md`. Two modes: **today** (what is in `ui/`) and **target**
(what Phase 1 adds). Anything marked target is a design decision, not a claim that it exists.

## Thesis

The product is a **courtroom for hypotheses**, not a chat with logs. The screen has one job: make the
distance between "the story everyone believes" and "what the data supports" impossible to miss, and
make every step of that distance clickable down to a raw record.

The board's three panels are the product's argument:

```
01 obvious story  ->  02 ranked causes  ->  03 falsified + cited
   (the trap)          (anti-bias score)      (what survived)
```

## Principles

1. **Evidence over prose.** Every claim rendered anywhere opens a record with time, source, entity
   and message. No sentence is trusted because a model wrote it.
2. **Never dress emptiness as confidence.** If no candidate fits, the headline says "no confirmed
   cause"; if a source is missing or the run was offline, the screen says so before the verdict.
3. **The obvious story is a first-class object.** It is shown, scored ("explains N% of the window")
   and rejected in public — not hidden in a prompt.
4. **Every number has a plain-language reading.** `p_Jev`, rarity, genericity, score, token cost —
   hover/focus gives the sentence the code would say. No decoration.
5. **A human frames the question.** The system does not invent the incident or the blame story; it
   tests candidates a person can edit. Generated bursts fill gaps, they do not replace the framing.
6. **Deterministic by default.** The same inputs produce the same screen; a run is a snapshot with
   a permalink, not a live feed.
7. **Read-only.** Nothing on the screen can change production.

## Information architecture

```
Incident (window + sources + blame story)
   |
   +-- Board ............ what the data says (default, shareable)
   +-- Workbench ........ edit the question: obvious story + candidates
   +-- Evidence ......... the exact window the model saw; every citation
   +-- Report ........... the artifact you attach to the ticket
   +-- Library .......... saved scenarios, runs, "did it disappear?" (Phase 2)
```

Entry points: a scenario in the picker, a permalink, the upload box (#50), and later an alert
webhook. All of them land on the **Board**.

## Screen 1 — Board (today)

```
+--------------------------------------------------------------------------------+
| ORDER  root cause, not the obvious one        [scenario v] [source v] [noise]  |
|                                               [distractor] [Run] [Copy link]  |
+--------------------------------------------------------------------------------+
| [ How it works: 1 the story -> 2 ranked -> 3 falsified ]        (dismissible)  |
| [ Bring your own incident: file + "what did humans blame first?" ]             |
+--------------------------------------------------------------------------------+
| 01 OBVIOUS EXPLANATION | 02 WEAK SIGNALS        | 03 VERIFIED                  |
| "provider outage"      | disk_full      0.95    | disk_full, confidence 0.92   |
| explains 31%           | memory_pressure 0.05   | "5/5 citations resolve"      |
| [rejected]             | [why this score]       | claim -> record -> drawer    |
+--------------------------------------------------------------------------------+
| Window: 1198 events, 60 shown, ~2614 tokens   | legend | source chips          |
+--------------------------------------------------------------------------------+
```

Rules already true: state lives in the URL (`?scenario=&source=&noise=&distractor=`), the record
drawer traps focus and returns it, panels carry verdict semantics, the trust badge counts resolved
citations, the upload refuses a broken row by line number.

Target refinements (Phase 1): the evidence line opens the **Evidence** screen; the candidate card
gains "edit this hypothesis" (goes to **Workbench** with it prefilled); the verdict gets
**Copy report**.

## Screen 2 — Hypothesis workbench (target)

The missing "question" step. One row per candidate, the obvious story above, run below.

```
+--------------------------------------------------------------------------------+
| Incident: [ window 10:20 -> 11:00 ]   Sources: [checkout-api] [redis] [deploy] |
|                                                                                |
| What did humans blame first?                                                    |
| [ the payment provider is having an outage                                ]     |
|                                                                                |
| Candidates                                      role        kinds (required)    |
| +--------------------------------------------------------------------------+   |
| | cache_eviction   [deploy changed eviction policy ...]  (true)  cache_miss |   |
| | provider_outage  [provider is degraded ...]            (trap)  payment_error | |
| | traffic_spike    [campaign overloaded checkout ...]    (alt)   http_5xx   |   |
| +--------------------------------------------------------------------------+   |
| [+ add candidate]   generated bursts: 6 (auto-filled if nothing covers them)    |
|                                                                                |
| Validation: exactly one true; >=1 trap; kinds must exist in the window          |
| [ Run on this draft ]  [ Save as scenario ]                                     |
+--------------------------------------------------------------------------------+
```

Behaviour:
- kind suggestions come from the window's own `event_counts`; a candidate whose kinds match zero
  events is flagged inline ("no event of this kind in the window") rather than failing at run time.
- the description is the text System 1 scores — the help copy says so ("write the mechanism, not
  'X is bad'").
- `Save as scenario` writes a normal `scenarios/<id>.json` (Phase 2: a UI that can also delete).
- the draft is session state; only an explicit save or a run permalink leaves the browser.
- invalid states disable Run with a reason next to the offending row (one true, >=1 trap, non-empty
  kinds, non-empty evidence set chosen automatically from the true candidate's kinds).

## Screen 3 — Evidence explorer (target)

"Show me exactly what you showed the model."

```
+--------------------------------------------------------------------------------+
| The window the model saw          60 of 1198 lines  ~2614 tokens  [over budget] |
| [x] cited only   source: [all v]   kind: [all v]   [copy as text]                |
+--------------------------------------------------------------------------------+
| [956] 14:26:28 [hadoop] YarnChild: Exception running child : DiskChecker ...    |
| [957] 14:26:28 [hadoop] TaskAttemptListenerImpl: Task ... exited : DiskChecker  |
| ...                                                                            |
| non-cited lines are dimmed; every line opens the raw record                      |
+--------------------------------------------------------------------------------+
| Why these lines: 3 evidence (guaranteed) + 52 even slice + 5 rare-kind quota     |
+--------------------------------------------------------------------------------+
```

This is a trust surface, not a log viewer: it renders the numbered `state.events` sent to System 1
and the `id_map`, marks the cited ones, and explains the sampling. Requires the run result to carry
the rendered lines (contract addition; see the issue).

## Screen 4 — Report (target)

A printable/copyable artifact, no interactivity required.

```
+--------------------------------------------------------------------------------+
| Order — incident report                      run 2026-11-28T19:04Z (offline)    |
| Window: 2026-11-27 10:00 -> 11:20   Sources: checkout-api, payments, deploy     |
| Obvious story: provider outage — rejected, explains 31% of the window           |
| Verdict: cache_eviction — confidence 0.92                                       |
| Evidence:                                                                       |
|   1. 10:12 redis cache_miss: hit ratio 12% -> record chk-0116                   |
|   2. 10:41 deploy: v1.9.2 eviction policy -> record chk-0117                    |
| Checks: 5/5 citations resolve; no temporal violations; 60/1198 lines shown      |
| Caveat: when no candidate fits, the report says "no confirmed cause" and lists  |
| the rejection reasons instead of a verdict.                                     |
+--------------------------------------------------------------------------------+
```

Copy as Markdown is the first version; Jira/Slack blocks are Phase 2. The report is the only output
expected to survive outside the app, so it carries the run mode, the caveats and the checks — not
just the headline.

## Screen 5 — Library / history (Phase 2)

Saved scenarios with their last run, the confirmed label after the fix, and a diff of two runs
("did the cause disappear?"). Not designed further until Phase 1 lands.

## States and copy

| State | What the user sees |
|---|---|
| First visit | 3-step guide strip; step hover spotlights the matching panel; dismissal persists |
| Loading | skeleton per panel, Run disabled, "running ..." announced in a live region |
| Offline run | "replayed from recorded caches" chip next to the verdict; the upload form stays visible (format guide and template still work) and only *Run my incident* is disabled, with the reason on the box |
| Over budget | amber line in the window header ("60 lines ~3.2k tokens, budget 3000") — never a silent trim |
| No candidate fits | headline "No confirmed cause"; the rejection reason and the open question ("the cause is not among these") |
| Citation broken | red banner naming the record id; the rest of the board stays readable |
| Contract drift | banner listing the missing field (`ui/adapters/contract.js`), never a blank board |
| Upload error | the file's line number and the reason; nothing partial is analyzed |
| Degraded System 2 | verdict marked "unverified" with the reason; citations still open |

Copy rules: sentence case; no model names in headlines (engine names live in a details line);
"trap" not "distractor" in visible copy; "the story a human stops at" on first run; never
"AI found" — the board says what was computed.

## Components

- **Candidate card** — id, one-line cause, role badge, p_Jev, rarity, genericity, score bar,
  supporting chips, tooltip per metric, "edit" (target).
- **Role badges** — true / alternative / trap, text + icon, never color alone.
- **Citation chip** — bracketed number or record id; opens the drawer; broken state is explicit.
- **Trust badge** — "N/M citations resolve" near the chain, with a broken variant.
- **Evidence drawer** — record fields, "copy id", "show in window".
- **Window header** — shown/total, tokens, budget state, legend.
- **Run controls** — scenario, source, noise, distractor, Run, Copy link, upload.
- **Guide strip** — 3 steps, dismissible, reopenable from the header.

## Interaction and keyboard

- `Run` on `Cmd/Ctrl+Enter`; `Esc` closes the drawer and returns focus to the trigger (exists).
- All controls reachable by Tab in visual order; skip link to the board (exists).
- Selecting a scenario or toggling a switch updates the URL without reload (exists); Copy link
  copies it.
- Tooltips must work on focus, not only hover (`aria-describedby`, not only `title`).
- The board never auto-runs on load with live models; a run is explicit.

## Accessibility

- Contrast: WCAG AA on the dark theme; verify the amber/red verdict colors on the projector.
- Semantics are text + icon, not hue: "trap", "rejected", "no confirmed cause".
- Run completion announced in a polite live region; the verdict headline is a heading.
- The drawer is a dialog with a focus trap and a labelled close button.
- Charts/bars have `aria-label` with the value and range (exists for the score bar).
- Reduced-motion respected for the guide spotlight.
- 3-column layout (>=1100px) must be visually verified; today it is CSS-only.

## Responsive

Desktop-first: 3 columns >=1100px, 2 columns 700-1100px, single column below 700px. On a phone the
board is read-only summary + evidence drawer; running is a desktop action. The projector is the
primary target; the laptop at 1280x800 is the minimum for the 3-column story.

## UX metrics

- time from landing to first verdict (upload flow);
- citations opened per run (trust: >0 means people check);
- share links copied per session;
- workbench: candidates edited before run, runs per session, validation errors;
- abandonment on the upload form (by step);
- percentage of runs that end in "no confirmed cause" (honesty signal, not a failure).

## Anti-goals (do not ship these)

- a single chat input as the main interface;
- auto-running live models on page load;
- hiding the mechanical checks or the token/sampling facts;
- showing an accuracy number on user data without labels;
- color-only verdicts or hover-only explanations.
