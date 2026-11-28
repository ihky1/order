"""Self-checks for the CLI's console handling (#60). Run: python tests/test_cli.py"""
import io
import json
import sys

from order.__main__ import _safe_console

NARROW_NBSP = "\u202f"


def check_cp1251_console():
    buffer = io.BytesIO()
    locked = io.TextIOWrapper(buffer, encoding="cp1251", errors="strict", newline="")
    try:
        locked.write(NARROW_NBSP)
    except UnicodeEncodeError:
        pass
    else:
        raise AssertionError("the fixture character must be unencodable in cp1251")
    locked.seek(0)
    locked.truncate()

    original = sys.stdout
    sys.stdout = locked
    try:
        _safe_console()
        print(json.dumps({"message": f"gap{NARROW_NBSP}here"}, ensure_ascii=False))
    finally:
        locked.flush()
        sys.stdout = original
    payload = json.loads(buffer.getvalue().decode("cp1251"))
    assert payload["message"].startswith("gap") and payload["message"].endswith("here"), payload


if __name__ == "__main__":
    check_cp1251_console()
    print("cli: ok")
