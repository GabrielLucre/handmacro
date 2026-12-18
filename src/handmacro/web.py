"""Local control panel: static page + JSON API + live telemetry (SSE) + camera stream (MJPEG).

Only listens on 127.0.0.1 and every API call needs a random per-run token (the panel can set
shell-command bindings, so a web page in the browser must not be able to reach it).
"""

import json
import logging
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import cv2

from . import cheatsheet, config, hands, userconfig

log = logging.getLogger(__name__)

STATIC = Path(__file__).with_name("web")
URL_FILE = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "handmacro-panel.url"
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"}

MOVES = [("swipe_left", "← esquerda"), ("swipe_right", "→ direita"), ("swipe_up", "↑ cima"),
         ("swipe_down", "↓ baixo"), ("hold", "segurar parado")]
SPECIAL_EVENTS = ["gun_fire", "grab_swipe_left", "grab_swipe_right"]
PRESETS = [  # (label, action) offered in the action picker
    ("próximo workspace", "hypr: workspace r+1"), ("workspace anterior", "hypr: workspace r-1"),
    ("mover janela para o próximo workspace", "hypr: movetoworkspace r+1"),
    ("mover janela para o workspace anterior", "hypr: movetoworkspace r-1"),
    ("tela cheia", "hypr: fullscreen 0"), ("largura total", "hypr: fullscreen 1"),
    ("alternar janela flutuante", "hypr: togglefloating"), ("fechar janela", "hypr: killactive"),
    ("trocar o foco de janela", "hypr: cyclenext"),
    ("clique", "click"), ("clique direito", "right_click"), ("clique duplo", "double_click"),
    ("clique do meio", "middle_click"), ("rolar para cima", "scroll_up"), ("rolar para baixo", "scroll_down"),
    ("aumentar volume", "sh: omarchy-swayosd-client --output-volume raise"),
    ("diminuir volume", "sh: omarchy-swayosd-client --output-volume lower"),
    ("mudo", "sh: omarchy-swayosd-client --output-volume mute-toggle"),
    ("play/pause", "sh: omarchy-swayosd-client --playerctl play-pause"),
    ("próxima música", "sh: omarchy-swayosd-client --playerctl next"),
    ("música anterior", "sh: omarchy-swayosd-client --playerctl previous"),
    ("abrir launcher", "sh: omarchy-launch-walker"),
    ("abrir Claude Code", "sh: uwsm-app -- xdg-terminal-exec --dir=$HOME -e claude"),
    ("pausar/retomar clique por permanência", "toggle_dwell"), ("centralizar cursor", "center_cursor"),
    ("ligar/desligar mouse pelo dedo", "toggle_finger"), ("ligar/desligar nariz", "toggle_pointer"),
]


class Telemetry:
    """Latest per-frame state from the daemon, plus a ring of recent gesture events."""

    def __init__(self):
        self.lock = threading.Lock()
        self.state: dict = {}
        self.events: list[dict] = []
        self.event_id = 0
        self.frame = None
        self.viewers = 0

    def publish(self, state: dict, frame) -> None:
        with self.lock:
            self.state = state
            self.frame = frame

    def event(self, **ev) -> None:
        with self.lock:
            self.event_id += 1
            self.events.append({"id": self.event_id, "t": time.time(), **ev})
            del self.events[:-50]

    def snapshot(self, since: int):
        with self.lock:
            return self.state, [e for e in self.events if e["id"] > since], self.event_id


class Panel:
    def __init__(self, daemon, port: int):
        self.daemon = daemon
        self.port = port
        self.token = secrets.token_urlsafe(18)
        self.telemetry = Telemetry()
        self.url = f"http://127.0.0.1:{port}/?t={self.token}"

    def start(self) -> None:
        panel = self

        class Handler(_Handler):
            pass

        Handler.panel = panel
        try:
            server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        except OSError as exc:
            log.error("painel indisponível na porta %d: %s", self.port, exc)
            return
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        URL_FILE.write_text(self.url)
        URL_FILE.chmod(0o600)
        log.info("painel em http://127.0.0.1:%d", self.port)

    def stop(self) -> None:
        URL_FILE.unlink(missing_ok=True)

    # ---- API payloads ------------------------------------------------------------------

    def state(self) -> dict:
        d = self.daemon
        cfg = config.load()
        defaults = userconfig.defaults()
        user = userconfig.overrides()
        default_b = defaults["gestures"]["bindings"]
        user_b = user.get("gestures", {}).get("bindings", {})
        g = cfg["gestures"]
        rows = []
        for event in dict.fromkeys([*default_b, *user_b]):
            action = user_b.get(event, default_b.get(event, ""))
            rows.append({
                "event": event,
                "label": cheatsheet.describe_event(event, g),
                "action": action,
                "action_label": cheatsheet.describe_action(action) if action else "",
                "origin": "default" if event in default_b else "user",
                "changed": event in user_b and event in default_b,
                "enabled": bool(action),
                "hold_time": g["hold_times"].get(event, g["hold_time"]) if event.endswith("_hold") else None,
                "repeat": event in g["repeat"],
            })
        return {
            "modes": sorted(d.modes), "paused": d.paused, "dry_run": d.dry_run, "live": d.live,
            "config": cfg, "defaults": defaults, "user": user, "bindings": rows,
            "settings": list(userconfig.SETTINGS),
            "catalog": {
                "poses": [{"id": p, "label": l} for p, l in hands.POSE_LABELS.items()],
                "moves": [{"id": m, "label": l} for m, l in MOVES],
                "special": [{"id": e, "label": cheatsheet.describe_event(e, g)} for e in SPECIAL_EVENTS],
                "presets": [{"label": l, "action": a} for l, a in PRESETS],
            },
        }

    def post(self, path: str, body: dict) -> dict:
        d = self.daemon
        if path == "/api/mode":
            d.command(f"toggle {body['mode']}")
        elif path == "/api/test":
            d.command("test on" if body["on"] else "test off")
        elif path == "/api/setting":
            if body.get("reset"):
                userconfig.reset_setting(body["path"])
            else:
                userconfig.set_setting(body["path"], body["value"])
            d.command("reload")
        elif path == "/api/binding":
            userconfig.set_binding(body["event"], body.get("action"))
            if "hold_time" in body or "repeat" in body:
                userconfig.set_hold_options(body["event"], body.get("hold_time"), body.get("repeat"))
            d.command("reload")
        else:
            raise KeyError(path)
        return {"ok": True}


class _Handler(BaseHTTPRequestHandler):
    panel: Panel
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # quiet: the daemon log is for gestures
        pass

    def _allowed_host(self) -> bool:
        # Blocks DNS rebinding: only accept our own address as Host.
        return self.headers.get("Host") in (f"127.0.0.1:{self.panel.port}", f"localhost:{self.panel.port}")

    def _authorized(self, query: dict) -> bool:
        token = self.headers.get("X-Token") or query.get("t", [""])[0]
        return secrets.compare_digest(token, self.panel.token)

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, data) -> None:
        self._send(code, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def do_GET(self):
        url = urlparse(self.path)
        query = parse_qs(url.query)
        if not self._allowed_host():
            return self._send(403, b"forbidden", "text/plain")
        if not url.path.startswith("/api/"):
            name = "index.html" if url.path == "/" else url.path.lstrip("/")
            file = (STATIC / name).resolve()
            if file.parent != STATIC.resolve() or not file.is_file():
                return self._send(404, b"not found", "text/plain")
            return self._send(200, file.read_bytes(), TYPES.get(file.suffix, "application/octet-stream"))
        if not self._authorized(query):
            return self._send(401, b"unauthorized", "text/plain")
        if url.path == "/api/state":
            return self._json(200, self.panel.state())
        if url.path == "/api/stream":
            return self._stream()
        if url.path == "/api/video":
            return self._video()
        self._send(404, b"not found", "text/plain")

    def do_POST(self):
        url = urlparse(self.path)
        if not self._allowed_host() or not self._authorized(parse_qs(url.query)):
            return self._send(401, b"unauthorized", "text/plain")
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            self._json(200, self.panel.post(url.path, body))
        except (KeyError, ValueError, TypeError) as exc:
            self._json(400, {"ok": False, "error": str(exc)})

    def _stream(self):
        """Server-Sent Events: telemetry ~15 times per second while the panel is open."""
        tel = self.panel.telemetry
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        with tel.lock:
            tel.viewers += 1
            last_event = tel.event_id
        try:
            while True:
                state, events, last_event_new = tel.snapshot(last_event)
                last_event = last_event_new
                payload = json.dumps({**state, "events": events}, ensure_ascii=False)
                self.wfile.write(f"data: {payload}\n\n".encode())
                self.wfile.flush()
                time.sleep(1 / 15)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            with tel.lock:
                tel.viewers -= 1

    def _video(self):
        """MJPEG stream of the camera (mirrored, 640 wide) for the panel's live view."""
        tel = self.panel.telemetry
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with tel.lock:
            tel.viewers += 1
        last = None
        try:
            while True:
                frame = tel.frame
                if frame is None or frame is last:
                    time.sleep(0.03)
                    continue
                last = frame
                h, w = frame.shape[:2]
                small = cv2.resize(frame, (640, int(640 * h / w)))
                ok, jpg = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 70])
                if not ok:
                    continue
                data = jpg.tobytes()
                self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                 + str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n")
                self.wfile.flush()
                time.sleep(1 / 15)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            with tel.lock:
                tel.viewers -= 1
