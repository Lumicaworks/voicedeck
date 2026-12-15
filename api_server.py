import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Optional
from urllib.parse import parse_qs, urlparse


class StreamDeckApiServer:
    """Lightweight localhost HTTP API for Stream Deck 'Website (Background)' / plugin integration."""

    def __init__(
        self,
        port: int,
        on_effect_action: Callable[[str, str], Dict[str, Any]],
        on_sfx_action: Callable[[str, str, Optional[float]], Dict[str, Any]],
        on_status: Callable[[], Dict[str, Any]],
        on_engine_action: Optional[Callable[[str], Dict[str, Any]]] = None,
    ):
        self.port = port
        self.on_effect_action = on_effect_action
        self.on_sfx_action = on_sfx_action
        self.on_status = on_status
        self.on_engine_action = on_engine_action
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def _send_json(self, code: int, payload: Dict[str, Any]) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                outer._handle_request(self.path, self._send_json)

            def do_POST(self):
                outer._handle_request(self.path, self._send_json)

        self._server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def _handle_request(self, raw_path: str, send_json: Callable[[int, Dict[str, Any]], None]) -> None:
        parsed = urlparse(raw_path)
        parts = [p for p in parsed.path.split("/") if p]
        qs = parse_qs(parsed.query)

        if parts == ["api", "status"]:
            send_json(200, outer_safe_call(self.on_status))
            return

        if len(parts) == 3 and parts[0] == "api" and parts[1] == "engine" and parts[2] in ("toggle", "start", "stop"):
            if self.on_engine_action is None:
                send_json(501, {"ok": False, "error": "engine control unavailable"})
                return
            send_json(200, self.on_engine_action(parts[2]))
            return

        if len(parts) == 3 and parts[0] == "api" and parts[1] == "effect" and parts[2] == "clear":
            send_json(200, self.on_effect_action("clear", "off"))
            return

        if len(parts) == 4 and parts[0] == "api" and parts[1] == "effect":
            name, action = parts[2], parts[3]
            if action not in ("toggle", "on", "off"):
                send_json(400, {"ok": False, "error": "invalid action"})
                return
            send_json(200, self.on_effect_action(name, action))
            return

        if len(parts) == 3 and parts[0] == "api" and parts[1] == "sfx" and parts[2] == "stop":
            send_json(200, self.on_sfx_action("all", "stop", None))
            return

        if len(parts) == 4 and parts[0] == "api" and parts[1] == "sfx":
            sfx_id, action = parts[2], parts[3]
            dur = None
            if "duration" in qs:
                try:
                    dur = float(qs["duration"][0])
                except ValueError:
                    dur = None
            send_json(200, self.on_sfx_action(sfx_id, action, dur))
            return

        send_json(404, {"ok": False, "error": "not found"})

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None


def outer_safe_call(fn: Callable[[], Dict[str, Any]]) -> Dict[str, Any]:
    try:
        return fn()
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
