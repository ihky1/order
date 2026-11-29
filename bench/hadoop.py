"""The Hadoop benchmark: 55 LogHub applications, the dataset's label, one frozen candidate pool.

    uv run python bench/hadoop.py --dry-run        # the freeze: pool, mapping, 55 windows, no calls
    uv run python bench/hadoop.py                  # live, writes bench/results/hadoop-55.{json,csv}

Every other window in this repo was sliced by hand around a story we wrote. Here the dataset's
`abnormal_label.txt` decides both the window and the answer, the candidate pool is fixed before
the first run, and the script touches events only to cut them to the application's own span and to
pick evidence by a rule. A wrong answer here cannot be a scenario we tuned.

The pool is deliberately generic: each class maps to a kind the Hadoop adapter already emits, and
no message pattern is re-read (an overlay like `NoRouteToHost -> no_route` would encode the answer
and inflate the score). So `machine down` and `network disconnection` can only be separated by what
the reasoning model reads, not by kind counts. That is the point: these numbers are a lower bound
with no hand-tuned help.

Cost model, same as docs/synthetic-batch.md: Jev input $0.042/1M; System 2 $0.03/$0.15 per 1M
tokens low, $0.15/$0.60 typical.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import tempfile
import time
import urllib.request
import zipfile
from collections import Counter
from datetime import datetime
from pathlib import Path

from order.adapters.hadoop import parse_app
from order.env import load_dotenv
from order.events import Event
from order.runner import run_scenario
from order.scenario import Candidate, Scenario

ZIP = Path("data/raw/Hadoop.zip")
LABEL_FILE = "abnormal_label.txt"

# Frozen before the first run; printed by --dry-run and quoted in docs/hadoop-bench.md.
LABEL_TO_CAUSE = {
    "Disk full": "disk_full",
    "Machine down": "machine_down",
    "Network disconnection": "network_disconnection",
}
CAUSES = (
    (
        "disk_full",
        ("disk_error",),
        "A worker's local disk could not hold a task's output: the DiskChecker found no valid "
        "local directory and the attempt died there.",
    ),
    (
        "machine_down",
        ("task_retry",),
        "A node went down in the middle of the job: the containers on it were lost, its task "
        "attempts were killed, and the same work was retried elsewhere.",
    ),
    (
        "network_disconnection",
        ("warning",),
        "A worker lost its network connection to the cluster: it could not reach the NameNode, a "
        "DataNode or the ResourceManager, and the operations it attempted failed.",
    ),
)
OBVIOUS = "The job's temporary output directories were misconfigured, so its commit failed."
JEV_PER_INPUT = 0.042 / 1e6


def read_labels(text: str) -> dict[str, str]:
    """`app -> label` from abnormal_label.txt; a `### ` heading is a family, a `Label:` line a class.

    The file nests classes under families and lists applications as `+ app`. An application listed
    twice would be a data bug: the first label wins here and `--dry-run` shows the count per class.
    """
    labels: dict[str, str] = {}
    current = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("###") or line.startswith("#"):
            continue
        if line.startswith("+"):
            labels.setdefault(line.lstrip("+ "), current)
        elif line.endswith(":"):
            current = line.rstrip(":")
    missing = {app: label for app, label in labels.items() if not label}
    if missing:
        raise ValueError(f"applications with no label class: {sorted(missing)[:3]}")
    return labels


def as_events(rows: list[dict]) -> list[Event]:
    """Adapter rows -> the core's Event; the adapter already emits exactly these six fields."""
    return [
        Event(
            timestamp=datetime.fromisoformat(row["timestamp"]),
            source=row["source"],
            entity=row["entity"],
            kind=row["kind"],
            message=row["message"],
            record_id=row["record_id"],
        )
        for row in rows
    ]


def evidence_of(events: list[Event], limit: int = 4) -> tuple[str, ...]:
    """First record of each non-progress kind, in order; a progress-only app cites its first line.

    A rule, not a judgement: the ids exist so the render always keeps one example of every kind,
    which is the same reason `scenario.evidence` exists for authored windows.
    """
    kinds: list[str] = []
    for event in events:
        if event.kind != "progress" and event.kind not in kinds:
            kinds.append(event.kind)
    picked = [next(e.record_id for e in events if e.kind == kind) for kind in kinds[:limit]]
    return tuple(picked) or (events[0].record_id,)


def build(app: str, label: str, events: list[Event]) -> Scenario:
    """One card per application, by rule: window = the application's own span, no hand edits.

    Roles come from the dataset's label alone. A `Normal` application has no true candidate and is
    marked `honest_no_cause`, so a confirmation there is a false positive, not a miss.
    """
    truth = LABEL_TO_CAUSE.get(label)
    candidates = tuple(
        Candidate(
            id=cid,
            description=text,
            role="true" if cid == truth else "distractor",
            kinds=kinds,
        )
        for cid, kinds, text in CAUSES
    )
    return Scenario(
        id=app,
        title=f"Hadoop {app}",
        sources=("hadoop",),
        start=events[0].timestamp,
        end=events[-1].timestamp,
        obvious_explanation=OBVIOUS,
        candidates=candidates,
        evidence=evidence_of(events),
        background_kinds=("progress",),
        domain="batch",
        domain_label="Batch / MapReduce",
        description=f"LogHub Hadoop {app}: {len(events)} events.",
        honest_no_cause=truth is None,
    )


def usage_transport(calls: list[dict]):
    """The same call LLMClient makes, keeping `usage` (the shipped client throws it away)."""

    def transport(messages, base_url, api_key, model, timeout):
        request = urllib.request.Request(
            f"{base_url.rstrip('/')}/chat/completions",
            data=json.dumps({"model": model, "messages": messages, "temperature": 0}).encode("utf-8"),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.loads(response.read().decode("utf-8"))
        calls.append(body.get("usage") or {})
        return body["choices"][0]["message"]["content"]

    return transport


def attempt_ids(cache: Path) -> list[str]:
    """Reasoning answers in the order they were written, so the first draw is not confused with a repair."""
    files = sorted((cache / "verify").glob("*.json"), key=lambda p: p.stat().st_mtime)
    picked = []
    for path in files:
        try:
            picked.append(json.loads(json.loads(path.read_text())["content"])["hypothesis_id"])
        except (ValueError, KeyError):
            continue
    return picked


def cause_of(result: dict) -> str | None:
    """Which candidate the published verdict names; None when the pipeline refused."""
    text = result["verdict"].get("root_cause") or ""
    if text.startswith("No confirmed cause"):
        return None
    for candidate in result["candidates"]:
        if candidate["cause"] and text.startswith(candidate["cause"][:60]):
            return candidate["id"]
    return None


def measure(scenario: Scenario, events: list[Event], cache: Path) -> dict:
    """One live run; tokens come from the transports, the guards' decisions from the cache order."""
    calls: list[dict] = []
    started = time.perf_counter()
    try:
        result = run_scenario(scenario, events=events, cache_dir=cache, llm_transport=usage_transport(calls))
        error = None
    except Exception as e:  # a refusal is a result too: it must be counted, not crash the benchmark
        result, error = None, f"{type(e).__name__}: {e}"
    wall = round(time.perf_counter() - started, 2)
    jev_usage = []
    for path in (cache / "jev").glob("*.json"):
        try:
            jev_usage.append(json.loads(path.read_text()).get("usage") or {})
        except ValueError:
            continue
    row = {
        "app": scenario.id,
        "events": len(events),
        "error": error,
        "wall_s": wall,
        "llm_calls": len(calls),
        "prompt_tokens": sum(int(u.get("prompt_tokens", 0)) for u in calls),
        "completion_tokens": sum(int(u.get("completion_tokens", 0)) for u in calls),
        "reasoning_tokens": sum(
            int((u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)) for u in calls
        ),
        "jev_input": sum(int(u.get("input_tokens", 0)) for u in jev_usage),
        "jev_output": sum(int(u.get("output_tokens", 0)) for u in jev_usage),
        "attempts": attempt_ids(cache),
    }
    if result:
        verdict = result["verdict"]
        row.update(
            {
                "status": verdict["status"],
                "picked": cause_of(result),
                "confidence": verdict["confidence"],
                "citations": len(verdict["citations"]),
                "explains_all": result["noul"]["explains_all"],
                "fits_anything": result["noul"]["fits_anything"],
                "truth_rank": next(
                    (c["rank"] for c in result["candidates"] if c["role"] == "true"), None
                ),
            }
        )
    return row


CSV_FIELDS = [
    "app", "label", "events", "status", "picked", "first_draw", "correct", "confidence",
    "citations", "truth_rank", "explains_all", "fits_anything", "wall_s", "llm_calls",
    "prompt_tokens", "completion_tokens", "reasoning_tokens", "jev_input", "error",
]


def is_correct(row: dict) -> bool:
    """Abnormal: the published class is the label's class. Normal: a clean 'no cause', not an error."""
    expected = LABEL_TO_CAUSE.get(row["label"])
    if expected is None:
        return not row["error"] and not row.get("picked")
    return row.get("picked") == expected


def summarise(rows: list[dict]) -> dict:
    """Accuracy, refusals, false positives and a confusion matrix, computed from the rows only."""
    abnormal = [r for r in rows if r["label"] in LABEL_TO_CAUSE]
    normal = [r for r in rows if r["label"] not in LABEL_TO_CAUSE]
    answered = [r for r in abnormal if not r["error"] and r.get("picked")]
    correct = [r for r in answered if r["picked"] == LABEL_TO_CAUSE[r["label"]]]
    first = [r for r in abnormal if r["attempts"] and r["attempts"][0] == LABEL_TO_CAUSE[r["label"]]]
    matrix: dict[str, Counter] = {}
    for row in abnormal:
        # an error is a refusal to answer; a clean run with no pick is the honest "no cause"
        outcome = row.get("picked") or ("refused" if row["error"] else "rejected")
        matrix.setdefault(row["label"], Counter())[outcome] += 1
    return {
        "windows": len(rows),
        "verdicts": sum(1 for r in rows if not r["error"]),
        "errors": sum(1 for r in rows if r["error"]),
        "rejected": sum(1 for r in rows if not r["error"] and not r.get("picked")),
        "abnormal": len(abnormal),
        "normal": len(normal),
        "answered": len(answered),
        "correct": len(correct),
        "top1_of_answered": round(len(correct) / len(answered), 3) if answered else None,
        "top1_of_abnormal": round(len(correct) / len(abnormal), 3) if abnormal else None,
        "first_draw_correct": len(first),
        "normal_rejected": sum(1 for r in normal if not r["error"] and not r.get("picked")),
        "normal_false_positive": sorted(
            (r["app"], r["picked"]) for r in normal if r.get("picked")
        ),
        "confusion": {label: dict(counter) for label, counter in sorted(matrix.items())},
        "mean_wall_s": round(sum(r["wall_s"] for r in rows) / len(rows), 2) if rows else None,
        "jev_input": sum(r["jev_input"] for r in rows),
        "prompt_tokens": sum(r["prompt_tokens"] for r in rows),
        "completion_tokens": sum(r["completion_tokens"] for r in rows),
        "reasoning_tokens": sum(r["reasoning_tokens"] for r in rows),
        "cost_low_usd": round(
            sum(
                r["jev_input"] * JEV_PER_INPUT
                + r["prompt_tokens"] * 0.03 / 1e6
                + r["completion_tokens"] * 0.15 / 1e6
                for r in rows
            ),
            5,
        ),
        "cost_typical_usd": round(
            sum(
                r["jev_input"] * JEV_PER_INPUT
                + r["prompt_tokens"] * 0.15 / 1e6
                + r["completion_tokens"] * 0.60 / 1e6
                for r in rows
            ),
            5,
        ),
    }


def main() -> int:
    """Dry-run prints the freeze and exits; a live run writes JSON, CSV and the summary."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="print the frozen pool and windows, no model calls")
    parser.add_argument("--limit", type=int, help="run only the first N applications")
    parser.add_argument("--out", default="bench/results/hadoop-55.json")
    parser.add_argument("--csv", default="bench/results/hadoop-55.csv")
    parser.add_argument("--zip", default=str(ZIP))
    args = parser.parse_args()

    archive = Path(args.zip)
    if not archive.exists():
        print(f"missing {archive}; run `python -m order fetch --dataset hadoop` first", file=sys.stderr)
        return 2
    with zipfile.ZipFile(archive) as zf:
        labels = read_labels(zf.read(LABEL_FILE).decode("utf-8", "replace"))
    print(f"{len(labels)} applications: {dict(Counter(labels.values()))}")
    print(f"frozen mapping: {json.dumps(LABEL_TO_CAUSE)}")
    print(f"frozen pool: {[c[0] for c in CAUSES]} on kinds {[c[1] for c in CAUSES]}")
    print(f"frozen obvious: {OBVIOUS!r}")
    if args.dry_run:
        for app, label in labels.items():
            rows = parse_app(archive, app)
            print(f"  {app:36} {label:22} {len(rows):5} events  {rows[0]['timestamp']} -> {rows[-1]['timestamp']}")
        return 0

    load_dotenv()
    apps = list(labels.items())
    if args.limit:
        apps = apps[: args.limit]
    root = Path(tempfile.mkdtemp(prefix="hadoop-bench-"))
    rows: list[dict] = []
    for index, (app, label) in enumerate(apps, 1):
        events = as_events(parse_app(archive, app))
        scenario = build(app, label, events)
        row = measure(scenario, events, root / app)
        row["label"] = label
        row["correct"] = is_correct(row)
        rows.append(row)
        print(
            f"[{index:2}/{len(apps)}] {app:36} {label:22} -> {row.get('picked') or 'refused'} "
            f"{row['wall_s']:5.1f}s calls={row['llm_calls']}",
            flush=True,
        )

    total = summarise(rows)
    print("\n" + json.dumps(total, indent=1, ensure_ascii=False))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps({"summary": total, "runs": rows}, indent=1, ensure_ascii=False))
    with Path(args.csv).open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({**row, "first_draw": (row["attempts"] or [None])[0]})
    print(f"wrote {args.out} and {args.csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
