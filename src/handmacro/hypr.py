"""Hyprland IPC through the compositor's unix socket (faster than spawning hyprctl)."""

import json
import os
import socket
from pathlib import Path


def _socket_path() -> Path:
    base = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "hypr"
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if sig and (base / sig / ".socket.sock").exists():
        return base / sig / ".socket.sock"
    # Started outside the Hyprland session (e.g. a systemd unit without the env): use the newest instance.
    candidates = sorted(base.glob("*/.socket.sock"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        raise RuntimeError("Hyprland socket not found; is Hyprland running?")
    return candidates[0]


def request(cmd: str) -> str:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.connect(str(_socket_path()))
        s.sendall(cmd.encode())
        chunks = []
        while chunk := s.recv(65536):
            chunks.append(chunk)
    return b"".join(chunks).decode()


def dispatch(args: str) -> str:
    return request(f"dispatch {args}")


def move_cursor(x: int, y: int) -> None:
    dispatch(f"movecursor {x} {y}")


def cursor_pos() -> tuple[int, int]:
    x, y = request("cursorpos").split(",")
    return int(x), int(y)


def desktop_bounds() -> tuple[int, int, int, int]:
    """Union of all monitors in logical (scaled) coordinates: (x0, y0, x1, y1)."""
    xs0, ys0, xs1, ys1 = [], [], [], []
    for m in json.loads(request("j/monitors")):
        w, h = m["width"] / m["scale"], m["height"] / m["scale"]
        if m.get("transform", 0) % 2 == 1:
            w, h = h, w
        xs0.append(m["x"]); ys0.append(m["y"])
        xs1.append(m["x"] + w); ys1.append(m["y"] + h)
    return int(min(xs0)), int(min(ys0)), int(max(xs1)) - 1, int(max(ys1)) - 1
