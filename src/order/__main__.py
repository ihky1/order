"""`python -m order` — fetch data and run one scenario end to end (issues #2, #21).

    python -m order fetch --day tuesday
    python -m order run --scenario tuesday-ssh --noise on
    python -m order run --scenario tuesday-ssh --noise on --offline

`run` prints exactly one JSON object on stdout. Logs and errors go to stderr, so
the UI can pipe stdout straight into its contract check.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import fetch
from .env import load_dotenv
from .events import MissingEvidence
from .jev import JevError
from .runner import DEFAULT_CACHE_DIR, RunError, list_scenarios, run_scenario
from .scenario import ScenarioError
from .verify import VerificationError

USAGE = "usage: python -m order <fetch|run|scenarios> [options]"


def _on_off(value: str) -> bool:
    """argparse type for the on/off flags, so `--noise nope` fails at parse time."""
    normalised = value.strip().lower()
    if normalised in ("on", "true", "1", "yes", "y"):
        return True
    if normalised in ("off", "false", "0", "no", "n"):
        return False
    raise argparse.ArgumentTypeError(f"expected on/off, got {value!r}")


def _run(args: argparse.Namespace) -> int:
    """`order run`: one JSON object on stdout, human notes on stderr, optional `--out` copy."""
    options = {
        "source": args.source,
        "noise": args.noise,
        "distractor": args.distractor,
        "breakCitation": args.break_citation,
    }
    if args.stability:
        from .stability import stability

        result = stability(
            args.scenario,
            options=options,
            offline=args.offline,
            events_path=args.events,
            cache_dir=args.cache_dir,
        )
    else:
        result = run_scenario(
            args.scenario,
            options=options,
            offline=args.offline,
            events_path=args.events,
            cache_dir=args.cache_dir,
            redact=args.redact,
            print_payload=args.print_payload,
        )
    payload = json.dumps(result, ensure_ascii=False, indent=2 if args.pretty else None)
    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(payload + "\n", encoding="utf-8")
        print(f"wrote {target}", file=sys.stderr)
    print(payload)
    return 0


def _scenarios(args: argparse.Namespace) -> int:
    """`order scenarios`: the picker's list, as plain text or `--json`."""
    cards = list_scenarios()
    if args.json:
        print(json.dumps({"scenarios": cards}, ensure_ascii=False, indent=2))
        return 0
    for card in cards:
        print(f"{card['id']:<24} {card['label']}  [{card['domain_label']}]")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Command dispatch; `.env` is loaded only for the commands that call an API."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print(USAGE, file=sys.stderr)
        return 2
    command, rest = argv[0], argv[1:]

    if command in ("-h", "--help", "help"):
        print(USAGE)
        return 0
    if command == "fetch":
        return fetch.main(rest)
    if command not in ("run", "scenarios"):
        print(f"unknown command {command!r}\n{USAGE}", file=sys.stderr)
        return 2

    load_dotenv()
    if command == "scenarios":
        parser = argparse.ArgumentParser(prog="order scenarios", description="List runnable scenarios.")
        parser.add_argument("--json", action="store_true", help="machine-readable list for the UI")
        return _scenarios(parser.parse_args(rest))

    parser = argparse.ArgumentParser(
        prog="order run",
        description="Run one scenario and print the UI-contract JSON object.",
    )
    parser.add_argument("--scenario", required=True, help="scenario id (scenarios/<id>.json) or a path")
    parser.add_argument("--noise", type=_on_off, default=True, help="inject duplicates/skew/unrelated incident (on|off)")
    parser.add_argument("--distractor", type=_on_off, default=True, help="include the obvious explanation (on|off)")
    parser.add_argument("--source", default="all", help="show only one source id in the window (default: all)")
    parser.add_argument("--offline", action="store_true", help="replay only from data/cache; never touch the network")
    parser.add_argument("--events", help="override the event file (.jsonl/.csv) instead of the scenario source")
    parser.add_argument("--cache-dir", default=str(DEFAULT_CACHE_DIR), help=f"cache root (default: {DEFAULT_CACHE_DIR})")
    parser.add_argument("--break-citation", action="store_true", help="append a deliberately broken citation")
    parser.add_argument("--stability", action="store_true",
                        help="re-run under four perturbations and add a `stability` block (#56)")
    parser.add_argument("--redact", action="store_true",
                        help="replace emails, IPs, tokens and long ids before anything is cached or sent (#58)")
    parser.add_argument("--print-payload", action="store_true",
                        help="print every outgoing model payload to stderr, exactly as it would be sent")
    parser.add_argument("--out", help="also write the JSON object to this path")
    parser.add_argument("--pretty", action="store_true", help="indent the JSON object")
    args = parser.parse_args(rest)

    try:
        return _run(args)
    except (RunError, JevError, VerificationError, ScenarioError, MissingEvidence, OSError, ValueError) as e:
        print(f"run failed: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
