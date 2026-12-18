"""Edits ~/.config/handmacro/config.toml in place (keeping comments) for the control panel."""

import re
import tomllib

import tomlkit

from .config import DEFAULT_PATH, USER_PATH

# Settings the panel may change: path -> type. Bindings and per-gesture tables are handled apart.
SETTINGS = {
    "gestures.swipe_distance": float, "gestures.swipe_window": float, "gestures.cooldown": float,
    "gestures.return_block": float, "gestures.hold_time": float, "gestures.min_confidence": float,
    "gestures.repeat_interval": float, "gestures.two_palms": bool, "gestures.two_palms_hold": float,
    "gestures.notify": bool, "gestures.standby_on_start": bool,
    "pointer.gain_x": float, "pointer.gain_y": float, "pointer.invert_x": bool, "pointer.invert_y": bool,
    "pointer.min_cutoff": float, "pointer.beta": float, "pointer.deadzone_px": float,
    "pointer.dwell.enabled": bool, "pointer.dwell.time": float, "pointer.dwell.radius": float,
    "pointer.dwell.rearm_distance": float, "pointer.expression.threshold": float, "pointer.expression.hold": float,
    "finger.gain": float, "finger.min_cutoff": float, "finger.beta": float, "finger.deadzone_px": float,
    "finger.thumb_click": bool, "finger.scroll_speed": float, "finger.natural_scroll": bool,
    "live.enabled": bool,
}
EVENT_RE = re.compile(r"^[a-z_]+$")


def defaults() -> dict:
    return tomllib.loads(DEFAULT_PATH.read_text())


def overrides() -> dict:
    return tomllib.loads(USER_PATH.read_text()) if USER_PATH.exists() else {}


def _doc():
    if USER_PATH.exists():
        return tomlkit.parse(USER_PATH.read_text())
    doc = tomlkit.document()
    doc.add(tomlkit.comment("Suas personalizações do HandMacro (mescladas por cima de src/handmacro/default.toml)."))
    doc.add(tomlkit.comment("Editado também pelo painel (SUPER ALT O)."))
    return doc


def _save(doc) -> None:
    USER_PATH.parent.mkdir(parents=True, exist_ok=True)
    USER_PATH.write_text(tomlkit.dumps(doc))


def _table(doc, keys: list[str]):
    node = doc
    for key in keys:
        if key not in node:
            node[key] = tomlkit.table()
        node = node[key]
    return node


def set_setting(path: str, value) -> None:
    if path not in SETTINGS:
        raise ValueError(f"configuração desconhecida: {path}")
    kind = SETTINGS[path]
    value = kind(value)
    if kind is float and float(value).is_integer() and isinstance(_default_at(path), int):
        value = int(value)
    *parents, key = path.split(".")
    doc = _doc()
    _table(doc, parents)[key] = value
    _save(doc)


def reset_setting(path: str) -> None:
    if path not in SETTINGS:
        raise ValueError(f"configuração desconhecida: {path}")
    *parents, key = path.split(".")
    doc = _doc()
    node = doc
    for p in parents:
        if p not in node:
            return
        node = node[p]
    node.pop(key, None)
    _save(doc)


def _default_at(path: str):
    node = defaults()
    for p in path.split("."):
        node = node.get(p, {}) if isinstance(node, dict) else {}
    return node


def set_binding(event: str, action: str | None) -> None:
    """action: a string sets it ("" disables a default), None removes the override (back to default/absent)."""
    if not EVENT_RE.match(event):
        raise ValueError(f"gesto inválido: {event}")
    doc = _doc()
    table = _table(doc, ["gestures", "bindings"])
    if action is None:
        table.pop(event, None)
    else:
        table[event] = action.strip()
    _save(doc)


def set_hold_options(event: str, seconds: float | None, repeat: bool | None) -> None:
    if not EVENT_RE.match(event) or not event.endswith("_hold"):
        raise ValueError(f"gesto de segurar inválido: {event}")
    doc = _doc()
    g = _table(doc, ["gestures"])
    if seconds is not None:
        if "hold_times" not in g:
            g["hold_times"] = tomlkit.inline_table()
        if seconds <= 0:
            g["hold_times"].pop(event, None)
        else:
            g["hold_times"][event] = round(float(seconds), 2)
    if repeat is not None:
        current = list(g.get("repeat", []))
        current = [e for e in current if e != event] + ([event] if repeat else [])
        g["repeat"] = current
    _save(doc)
