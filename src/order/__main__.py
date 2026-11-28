"""`python -m order fetch --day tuesday` — minimal entry point (issue #2).

The `run` command lands with issue #21; `fetch` is all that exists for now.
"""

from __future__ import annotations

import sys

from . import fetch


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] != "fetch":
        print("usage: python -m order fetch --day <monday|tuesday|...> [--force]", file=sys.stderr)
        return 2
    return fetch.main(argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
