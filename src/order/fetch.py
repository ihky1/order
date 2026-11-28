"""Fetch CIC-IDS-2017 day CSVs from the verified mirror (issue #2).

    python -m order fetch --day tuesday

Downloads `GeneratedLabelledFlows.zip` once, then extracts a single day on demand into
`data/raw/` (git-ignored). Re-downloads are skipped when the file is already present.
The dead UNB links and the timestamp-less `bvk` mirror are documented in `plan.md` §2.1.
"""

from __future__ import annotations

import sys
import urllib.request
import zipfile
from pathlib import Path

MIRROR_URL = "https://huggingface.co/datasets/Mireu-Lab/CIC-IDS/resolve/main/ZIP/GeneratedLabelledFlows.zip"
RAW_DIR = Path("data/raw")
ZIP_PATH = RAW_DIR / "GeneratedLabelledFlows.zip"

# day slug -> CSV member inside the zip
DAYS: dict[str, str] = {
    "monday": "Monday-WorkingHours.pcap_ISCX.csv",
    "tuesday": "Tuesday-WorkingHours.pcap_ISCX.csv",
    "wednesday": "Wednesday-workingHours.pcap_ISCX.csv",
    "thursday-morning": "Thursday-WorkingHours-Morning-WebAttacks.pcap_ISCX.csv",
    "thursday-afternoon": "Thursday-WorkingHours-Afternoon-Infilteration.pcap_ISCX.csv",
    "friday-morning": "Friday-WorkingHours-Morning.pcap_ISCX.csv",
    "friday-ddos": "Friday-WorkingHours-Afternoon-DDos.pcap_ISCX.csv",
    "friday-portscan": "Friday-WorkingHours-Afternoon-PortScan.pcap_ISCX.csv",
}

CHUNK = 1 << 20  # 1 MiB
PROGRESS_EVERY = 32 << 20  # print every 32 MiB


class FetchError(RuntimeError):
    pass


def _progress(done: int, total: int | None) -> None:
    """Single-line MiB progress, printed every 32 MiB so a 271 MB download stays readable."""
    if total:
        print(f"\r  {done / (1 << 20):6.1f} / {total / (1 << 20):.1f} MiB", end="", flush=True)
    else:
        print(f"\r  {done / (1 << 20):6.1f} MiB", end="", flush=True)


def download_zip(force: bool = False, url: str = MIRROR_URL, raw_dir: str | Path = RAW_DIR) -> Path:
    """Download the mirror zip once. Skips when the file already exists."""
    raw_dir = Path(raw_dir)
    zip_path = raw_dir / ZIP_PATH.name
    raw_dir.mkdir(parents=True, exist_ok=True)
    if zip_path.exists() and zip_path.stat().st_size > 0 and not force:
        print(f"zip already present: {zip_path} ({zip_path.stat().st_size} bytes)")
        return zip_path

    print(f"downloading {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "order-fetch/0.1"})
    with urllib.request.urlopen(request, timeout=120) as response:
        total = response.headers.get("Content-Length")
        total = int(total) if total else None
        tmp = zip_path.with_suffix(".part")
        done = 0
        last_report = 0
        with tmp.open("wb") as out:
            while True:
                chunk = response.read(CHUNK)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if done - last_report >= PROGRESS_EVERY:
                    _progress(done, total)
                    last_report = done
        _progress(done, total)
        print()
    if total is not None and done != total:
        tmp.unlink(missing_ok=True)
        raise FetchError(f"truncated download: got {done} of {total} bytes")
    tmp.replace(zip_path)
    print(f"saved {zip_path}")
    return zip_path


def extract_day(day: str, force: bool = False, raw_dir: str | Path = RAW_DIR) -> Path:
    """Extract one day's CSV from the zip into data/raw/. Skips if already extracted."""
    if day not in DAYS:
        raise FetchError(f"unknown day {day!r}; known days: {', '.join(sorted(DAYS))}")
    raw_dir = Path(raw_dir)
    zip_path = raw_dir / ZIP_PATH.name
    member_name = DAYS[day]
    target = raw_dir / member_name
    if target.exists() and target.stat().st_size > 0 and not force:
        print(f"already extracted: {target}")
        return target

    if not zip_path.exists():
        raise FetchError(f"{zip_path} not found; run with download first")
    with zipfile.ZipFile(zip_path) as archive:
        member = next(
            (m for m in archive.namelist() if Path(m).name.lower() == member_name.lower()),
            None,
        )
        if member is None:
            raise FetchError(
                f"{member_name!r} not in zip; members: {sorted(Path(m).name for m in archive.namelist())}"
            )
        target.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(member) as src, target.open("wb") as out:
            copied = 0
            while True:
                chunk = src.read(CHUNK)
                if not chunk:
                    break
                out.write(chunk)
                copied += len(chunk)
    print(f"extracted {member} -> {target} ({copied} bytes)")
    return target


def fetch(day: str, force: bool = False, raw_dir: str | Path = RAW_DIR) -> Path:
    """Download-once then extract-one-day: the only call the CLI needs."""
    download_zip(force=force, raw_dir=raw_dir)
    return extract_day(day, force=force, raw_dir=raw_dir)


def main(argv: list[str] | None = None) -> int:
    """CLI entry for `order fetch`; returns non-zero instead of raising on a network failure."""
    import argparse

    parser = argparse.ArgumentParser(prog="order fetch", description=__doc__)
    parser.add_argument("--day", required=True, choices=sorted(DAYS))
    parser.add_argument("--force", action="store_true", help="re-download / re-extract")
    args = parser.parse_args(argv)
    try:
        fetch(args.day, force=args.force)
    except (FetchError, urllib.error.URLError) as e:
        print(f"fetch failed: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
