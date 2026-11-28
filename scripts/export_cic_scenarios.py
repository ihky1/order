"""Regenerate the committed CIC-IDS event excerpts that make `--offline` work on a fresh clone (#75).

    uv run python scripts/export_cic_scenarios.py

Needs `data/raw/` (gitignored); `python -m order fetch --day <day>` fills it. Output is
deterministic (the CIC adapter seeds its benign sampling), so a rerun on the same CSV is a
no-op diff.

Each excerpt is the whole normalized day, not just the scenario window: `prepare_events` injects
noise *before* cutting the window, so a window-only file would pick different duplicates and
skews, miss every recorded cache entry and quietly change the demo.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from order import fetch  # noqa: E402
from order.adapters import cicids  # noqa: E402
from order.events import timeline  # noqa: E402
from order.runner import CICIDS_DAY  # noqa: E402

SCENARIOS_DIR = ROOT / "scenarios"


def main() -> int:
    """Write every mapped CIC scenario's excerpt; a missing raw day returns 1 naming the fetch."""
    for scenario_id, day in CICIDS_DAY.items():
        source = ROOT / fetch.RAW_DIR / fetch.DAYS[day]
        if not source.is_file():
            print(f"{scenario_id}: {source} is missing; run `python -m order fetch --day {day}`", file=sys.stderr)
            return 1
        events = timeline(cicids.load(source))
        target = SCENARIOS_DIR / scenario_id / "events.jsonl"
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8") as handle:
            for event in events:
                handle.write(
                    json.dumps(
                        {
                            "timestamp": event.timestamp.isoformat(),
                            "source": event.source,
                            "entity": event.entity,
                            "kind": event.kind,
                            "message": event.message,
                            "record_id": event.record_id,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        print(f"{target.relative_to(ROOT)}: {len(events)} events")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
