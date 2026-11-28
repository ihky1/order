"""Static server for the Order demo UI.

Stdlib only, no build step: `python ui/serve.py --port 8765`.

Serves this directory with `Cache-Control: no-store` so that editing fixtures or
modules is visible on reload, and with explicit MIME types so ES modules load
with the correct `text/javascript` content type.
"""

from __future__ import annotations

import argparse
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

UI_ROOT = Path(__file__).resolve().parent

MIME_OVERRIDES = {
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".json": "application/json",
    ".css": "text/css",
    ".svg": "image/svg+xml",
}


class DemoRequestHandler(SimpleHTTPRequestHandler):
    """SimpleHTTPRequestHandler with no-store caching and strict MIME types."""

    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        **MIME_OVERRIDES,
    }

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        print(f"[ui] {self.address_string()} {format % args}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Serve the Order demo UI.")
    parser.add_argument("--host", default="127.0.0.1", help="bind address (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="port (default 8765)")
    parser.add_argument("--open", action="store_true", help="open the demo in the default browser")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    handler = partial(DemoRequestHandler, directory=str(UI_ROOT))
    server = ThreadingHTTPServer((args.host, args.port), handler)
    url = f"http://{args.host}:{args.port}/"
    print(f"[ui] serving {UI_ROOT}")
    print(f"[ui] open {url}  (Ctrl+C to stop)")
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[ui] stopped")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
