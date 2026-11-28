"""Static server for the Order demo UI, plus the core API the UI talks to (#19/#21).

    python ui/serve.py --port 8765 --open
    open http://127.0.0.1:8765/?api=1

Stdlib only, no build step. `/api/scenarios` and `/api/run` call the same runner
the CLI uses, so the screen and `python -m order run` show identical numbers.
`/api/upload` (#50) runs the pipeline on a user's own file and exists only in
`--live` mode. Caching is on by default (offline replay); pass `--live` to call
Jev/System 2.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

UI_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = UI_ROOT.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from order import custom, runner  # noqa: E402  (path is set up above)
from order.env import load_dotenv  # noqa: E402

MIME_OVERRIDES = {
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".json": "application/json",
    ".css": "text/css",
    ".svg": "image/svg+xml",
}

_EVENTS: dict[str, tuple] = {}
_EVENTS_LOCK = threading.Lock()


def scenario_events(name: str, offline: bool) -> tuple:
    """One normalized timeline per scenario, cached for the server's lifetime.

    The cache key is the scenario id only, so the first caller's `offline` decides which
    load path fills it; the loaded events are identical either way.
    """
    scenario = runner.load(name, PROJECT_ROOT)
    with _EVENTS_LOCK:
        if scenario.id not in _EVENTS:
            _EVENTS[scenario.id] = runner.load_events(scenario, root=PROJECT_ROOT, offline=offline)
        return _EVENTS[scenario.id]


class DemoRequestHandler(SimpleHTTPRequestHandler):
    """SimpleHTTPRequestHandler with no-store caching, strict MIME types and the API."""

    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        **MIME_OVERRIDES,
    }
    offline = True

    def end_headers(self) -> None:
        """Applied to every response, errors included: CORS and no-store must survive a 500."""
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "content-type, accept")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        super().end_headers()

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        """Stdlib silences requests by default; the demo needs the request line visible."""
        print(f"[ui] {self.address_string()} {format % args}")

    # ------------------------------------------------------------------ API

    def _json(self, status: int, payload: dict) -> None:
        """One JSON response with an exact Content-Length; `payload` must be JSON-serializable."""
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _run(self) -> None:
        """POST /api/run: validate, run once, return the contract JSON.

        Every failure becomes a 500 carrying the reason text, so `http.js` can show it —
        the board must never fall back to fixtures or render empty.
        """
        try:
            length = int(self.headers.get("Content-Length", "0"))
            state = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, TypeError):
            self._json(400, {"error": "request body must be a JSON object", "code": "bad_json"})
            return
        if not isinstance(state, dict) or not state.get("scenario"):
            self._json(400, {"error": "`scenario` is required", "code": "bad_request"})
            return

        known = {card["id"] for card in runner.list_scenarios(PROJECT_ROOT)}
        if str(state["scenario"]) not in known:
            self._json(400, {"error": f"unknown scenario {state['scenario']!r}", "code": "bad_scenario"})
            return

        options = {
            "source": str(state.get("source", "all")),
            "noise": bool(state.get("noise", True)),
            "distractor": bool(state.get("distractor", True)),
            "breakCitation": bool(state.get("breakCitation", False)),
        }
        try:
            events = scenario_events(str(state["scenario"]), self.offline)
            result = runner.run_scenario(
                str(state["scenario"]),
                options=options,
                offline=self.offline,
                cache_dir=PROJECT_ROOT / "data/cache",
                root=PROJECT_ROOT,
                events=events,
            )
        except Exception as e:  # the board must show the reason, never an empty drawer
            self._json(500, {"error": str(e), "code": "run_failed"})
            return
        self._json(200, result)

    def _incident(self) -> None:
        """POST /api/incident: an alert -> a prefilled board URL; nothing runs here (#69).

        A bad field answers 400 with `field` set, so the sender fixes that one field and
        the form never half-fills; the human still presses Run on the returned URL.
        """
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > 64 * 1024:
                self._json(400, {"error": "alert body is too large", "code": "too_large"})
                return
            payload = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, TypeError):
            self._json(400, {"error": "request body must be a JSON object", "code": "bad_json"})
            return
        try:
            incident = custom.parse_incident(payload)
        except custom.IncidentError as e:
            self._json(400, {"error": str(e), "code": "bad_field", "field": e.field})
            return
        self._json(200, {"incident": incident, "url": custom.incident_url(incident)})

    def _upload(self) -> None:
        """POST /api/upload: a user's event file + one blame line -> the full pipeline (#50).

        User data has no recorded caches, so this endpoint exists only in `--live` mode;
        offline it refuses with the reason instead of failing mid-run. Uploads stay
        ephemeral: parsed from memory into a temp file, nothing is written under `data/`.
        An alert's `service`/`window_start`/`window_end` are optional; the window trims
        the file and a bad value is a named 400, not a 500 from inside the pipeline.
        """
        if self.offline:
            self._json(400, {
                "error": "upload needs live model access (user data has no recorded caches); restart the server with --live",
                "code": "offline_upload",
            })
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > custom.MAX_UPLOAD_BYTES * 2:
                self._json(400, {"error": "upload body is too large", "code": "too_large"})
                return
            payload = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, TypeError):
            self._json(400, {"error": "request body must be a JSON object", "code": "bad_json"})
            return
        name = str(payload.get("name") or "")
        text = payload.get("events")
        blame = payload.get("blame")
        if not name or not isinstance(text, str) or not isinstance(blame, str):
            self._json(400, {"error": "`name`, `events` (file text) and `blame` are required", "code": "bad_request"})
            return
        service = payload.get("service")
        window_start = payload.get("window_start") or None
        window_end = payload.get("window_end") or None
        if service is not None and not isinstance(service, str):
            self._json(400, {"error": "`service` must be a string", "code": "bad_field", "field": "service"})
            return
        try:
            result = custom.run_upload(
                name,
                text,
                blame,
                cache_dir=PROJECT_ROOT / "data/cache",
                service=service,
                window_start=window_start,
                window_end=window_end,
            )
        except custom.IncidentError as e:
            self._json(400, {"error": str(e), "code": "bad_field", "field": e.field})
            return
        except Exception as e:  # the board must show the reason, never an empty board
            self._json(500, {"error": str(e), "code": "upload_failed"})
            return
        self._json(200, result)

    def _api(self) -> None:
        """Route /api/* paths; anything unknown answers JSON 404, never the static handler."""
        path = urlparse(self.path).path
        if path == "/api/scenarios":
            self._json(200, {"scenarios": runner.list_scenarios(PROJECT_ROOT)})
            return
        if path == "/api/run":
            if self.command != "POST":
                self._json(405, {"error": "use POST", "code": "method"})
            else:
                self._run()
            return
        if path == "/api/upload":
            if self.command != "POST":
                self._json(405, {"error": "use POST", "code": "method"})
            else:
                self._upload()
            return
        if path == "/api/incident":
            if self.command != "POST":
                self._json(405, {"error": "use POST", "code": "method"})
            else:
                self._incident()
            return
        self._json(404, {"error": f"unknown API path {path}", "code": "not_found"})

    def do_GET(self) -> None:  # noqa: N802
        """API paths here, everything else static from `ui/`."""
        if urlparse(self.path).path.startswith("/api/"):
            self._api()
            return
        super().do_GET()

    def do_POST(self) -> None:  # noqa: N802
        """Only the API accepts POST; a POST to a static file is a 404, not a download."""
        if urlparse(self.path).path.startswith("/api/"):
            self._api()
            return
        self._json(404, {"error": "unknown path", "code": "not_found"})

    def do_OPTIONS(self) -> None:  # noqa: N802
        """CORS preflight: 204 with headers only, no body — browsers reject a body here."""
        self.send_response(204)
        self.end_headers()


def parse_args() -> argparse.Namespace:
    """CLI flags; defaults target the demo (localhost, 8765, offline replay)."""
    parser = argparse.ArgumentParser(description="Serve the Order demo UI and API.")
    parser.add_argument("--host", default="127.0.0.1", help="bind address (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="port (default 8765)")
    parser.add_argument("--open", action="store_true", help="open the demo in the default browser")
    parser.add_argument("--live", action="store_true", help="call Jev/System 2 instead of replaying caches")
    return parser.parse_args()


def main() -> None:
    """Serve until Ctrl+C; `.env` is loaded before the first run can need a key."""
    args = parse_args()
    load_dotenv(PROJECT_ROOT / ".env")
    DemoRequestHandler.offline = not args.live
    handler = partial(DemoRequestHandler, directory=str(UI_ROOT))
    server = ThreadingHTTPServer((args.host, args.port), handler)
    url = f"http://{args.host}:{args.port}/?api=1"
    mode = "live" if args.live else "offline replay"
    print(f"[ui] serving {UI_ROOT} ({mode})")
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
