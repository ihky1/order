"""Read KEY=VALUE pairs from `.env` without new dependencies or shell sourcing.

README promises that a fresh clone only needs `.env`; until now nothing loaded it.
`os.environ` always wins, so `export KEY=...` still works for one-off runs.
"""

from __future__ import annotations

import os
from pathlib import Path


def load_dotenv(path: str | Path = ".env") -> dict[str, str]:
    """Load `.env` into `os.environ`; return only the keys that were read from the file."""
    file = Path(path)
    if not file.exists():
        return {}

    loaded: dict[str, str] = {}
    for raw in file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, sep, value = line.partition("=")
        if not sep:
            continue
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if not key or key in os.environ:
            continue
        os.environ[key] = value
        loaded[key] = value
    return loaded
