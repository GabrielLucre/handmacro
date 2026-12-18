import os
import tomllib
from pathlib import Path

DEFAULT_PATH = Path(__file__).with_name("default.toml")
USER_PATH = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "handmacro" / "config.toml"


def _merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load() -> dict:
    cfg = tomllib.loads(DEFAULT_PATH.read_text())
    if USER_PATH.exists():
        cfg = _merge(cfg, tomllib.loads(USER_PATH.read_text()))
    # An empty string disables a default binding from the user config.
    for section in (cfg["gestures"]["bindings"], cfg["pointer"]["expressions"]):
        for key in [k for k, v in section.items() if not v]:
            del section[key]
    return cfg
