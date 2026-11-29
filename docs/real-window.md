# The one window whose failure label came from outside this repo

Every other labelled window here was written by me: I chose the story, then wrote the events that
tell it. This one is different. **LogHub Hadoop** ships `abnormal_label.txt`, where
`application_1445144423722_0020` is filed under **Network disconnection**. The events are the
application's own container logs, the label is the dataset author's, and I only chose how to split
that label into candidates. That makes it the closest thing in this repo to a held-out test — and
the only place where the pipeline can be wrong in a way I did not design.

## The window

PageRank on a five-node cluster, 2015-10-18 18:01–18:29 UTC. From 18:05 the DFSClient reports
`Address change detected. Old: msra-sa-41/10.190.173.170:9000 New: msra-sa-41:9000`, and in the
same millisecond lease renewals start failing with `java.net.NoRouteToHostException`. Block readers
cannot reach a DataNode, `ERROR IN CONTACTING RM` repeats 147 times, task cleanup fails with
`UnknownHostException`, and nothing recovers before the log ends 24 minutes later.

`scenarios/hadoop-no-route/generate.py` keeps every non-progress line and samples routine progress
one in four: 7 930 raw rows → **4 379 committed events**. `hadoop.kind_of` puts every WARN in one
bucket, so this generator re-reads three kinds from the message text — `address_change` (1 549),
`no_route` (1 417), `rm_unreachable` (152) — because a single bucket would merge the three stories
the window contains. The overlay is local to this scenario; the disk-full window keeps the
adapter's own kinds.

| Candidate | Role | Kind(s) | The claim |
|---|---|---|---|
| `no_route` | true | `no_route` | the worker lost its route to the cluster: lease renewals, block reads and RM calls all fail with NoRouteToHost |
| `readdress` | distractor | `address_change` | the NameNode was re-addressed from an IP to a bare hostname, so clients holding the old address cannot reconnect |
| `rm_restart` | alternative | `rm_unreachable`, `task_retry` | the ResourceManager restarted and forgot the attempt |

`--noise` is on, but this window's card sets duplicates 0, skew 0 and no unrelated incident: the
data is real and injecting anything into it would make the result impossible to attribute.

## What happened, 6 live runs

Two batches of three, each with a fresh cache directory, Jev and System 2 live, no recorded
answers:

| Batch | Run | First draw | Why it was refused | Repair draw | Published | Wall |
|---|---|---|---|---|---|---|
| 1 | 1 | `readdress` 0.78 | locked distractor (`explains_all` 0.10) | `no_route` 0.65 | **yes** | 9.20 s |
| 1 | 2 | `readdress` | locked distractor | `no_route` | no — `_check_effect` | 6.80 s |
| 1 | 3 | `readdress` | locked distractor | `no_route` | no — `_check_effect` | 8.96 s |
| 2 | 1 | `readdress` 0.85 | locked distractor | `no_route` 0.78 | **yes** | 8.42 s |
| 2 | 2 | `readdress` 0.78 | locked distractor | `no_route` 0.84 | **yes** | 8.20 s |
| 2 | 3 | `readdress` 0.85 | locked distractor | `no_route` 0.80 | **yes** | 9.38 s |

- **The obvious story won the first draw 6 times out of 6.** The model read the address-change line
  — the most frequent line in the window — and confirmed it, with the address record as its
  discriminator. On real data the bias this project exists to fight is alive and unanimous.
- **What stopped it was the lock, not the reasoning.** Jev said the obvious explanation accounts
  for 0.10 of the window, so `locked` refused to publish a confirmation of it. The repair draw then
  reached the truth every time.
- **Two of six runs still produced no answer.** The repair confirmed `no_route` but cited only
  `no_route` records, so `_check_effect` refused: a chain of the cause's own symptoms, with no
  consequence. That is the guard doing its job — and it means a third of the live attempts on this
  window end in an error, not a verdict.
- **The truth won by 0.18 of a point** (`truth p` 0.53, distractor 0.47, margin 0.18) — the
  narrowest in the repo by an order of magnitude. The disk-full window's margin is 3.37.
- Answers: 4/4 top-1, confidence 0.65–0.84, two citations each, wall mean **8.49 s** over all six
  runs (8.80 s over the answered four).

## Cost

| | |
|---|---|
| System 2 per request | 7 828–7 846 prompt, 2 763–3 273 completion (2 385–2 934 reasoning) |
| Jev per request | 5 560 input, 193 output |
| Cost per request (list) | **$0.00088–$0.00096** low, **$0.0031–$0.0034** typical |
| Cost of the 3 measured requests | $0.00275 low, $0.00957 typical |

About **2.2× a synthetic window** ($0.00042 / $0.00139): the state is 7.8k prompt tokens instead of
2–3k, and every run spends two System 2 calls because the first draw is always refused.

## What this does not show — no sugar on it

1. **"The obvious story was wrong" is my framing, not the dataset's.** The dataset files the whole
   application under one label. An address change from `host/ip:9000` to `host:9000` and a
   subsequent `NoRouteToHostException` are plausibly *one* incident seen at two layers — DNS then
   routing. The card forces them apart, and only then does the model's answer become "wrong". A
   fair reading is: the model described the incident more narrowly than the card allows, not that
   it missed the fault.
2. **The signal is a rate, not a presence.** `Address change detected` and lease renewals also
   appear in a labelled-normal application (2 lines) and a labelled-machine-down one (34); here
   they appear 2 937 times. The discriminating fact is 24 minutes of one repeated line — and the
   60-line render flattens rates into counts. That is what a 0.18 margin costs.
3. **The committed cache is a selected run.** `data/cache/verify` holds the first batch's first
   acceptable run (confidence 0.65), while the measured batch answered 0.78–0.84. The recorded
   answer is *worse* than the average, but it is still a retry, not a first draw.
4. **One window, one label class.** The archive holds 55 applications, 34 labelled abnormal. I ran
   one. Nothing here says how the pipeline does on "Machine down", which looks the same in these
   logs.
5. **The window is over the render budget.** 60 of 4 379 events render to ~3 258 proxy tokens
   against a 3 000 budget (8.6 % over) — the only window in the repo that trips it. Long Java
   exception tails tokenize denser than the 3-chars-per-token estimate.
6. **Still no check that a claim's prose matches its record.** `_check_effect` proves a cited
   record has a kind the cause does not emit; it cannot prove the sentence says what the record
   shows.

The honest summary for a judge: on the only window whose label is per application rather than
per flow, the pipeline answered
4 of 6 times and was right 4 of 4 — but its first instinct was the obvious story every single
time, and the margin was 0.18.

## The rest of the archive

This is one window, read closely. The same dataset at 55 applications — every label in
`abnormal_label.txt`, one frozen candidate pool, no message patterns re-read — is
[docs/hadoop-bench.md](hadoop-bench.md): before the two fixes the pipeline published the right
class on **3 of 44** abnormal windows and 46 of 55 runs ended in an error; after them, **9 and 12 of
44** with 13–14 errors, and that spread is partly sampling. That is the number to quote next to this
one.

The six live runs above were measured **before** those fixes, so the two refusals by the citation
guard in this window would not necessarily happen today. Nothing here was re-measured.
