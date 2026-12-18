"""Readable list of every gesture and what it does, generated from the config (SUPER ALT K)."""

import subprocess

from .hands import ARROWS, POSE_LABELS

# Known actions -> readable names; anything else falls back to the raw command.
ACTION_NAMES = {
    "hypr: workspace r+1": "próximo workspace",
    "hypr: workspace r-1": "workspace anterior",
    "hypr: workspace e+1": "próximo workspace aberto",
    "hypr: workspace e-1": "workspace aberto anterior",
    "hypr: movetoworkspace r+1": "mover janela para o próximo workspace",
    "hypr: movetoworkspace r-1": "mover janela para o workspace anterior",
    "hypr: fullscreen 0": "tela cheia",
    "hypr: fullscreen 1": "largura total",
    "hypr: togglefloating": "alternar janela flutuante",
    "hypr: killactive": "fechar janela",
    "hypr: cyclenext": "trocar o foco de janela",
    "click": "clique",
    "right_click": "clique direito",
    "middle_click": "clique do meio",
    "double_click": "clique duplo",
    "scroll_up": "rolar para cima",
    "scroll_down": "rolar para baixo",
    "toggle_dwell": "pausar/retomar clique por permanência",
    "center_cursor": "centralizar cursor",
    "toggle_gestures": "ligar/desligar gestos",
    "toggle_pointer": "ligar/desligar nariz",
    "toggle_finger": "ligar/desligar mouse pelo dedo",
}
COMMAND_HINTS = (  # substring of a shell command -> readable name
    ("--output-volume raise", "aumentar volume"),
    ("--output-volume lower", "diminuir volume"),
    ("--output-volume mute-toggle", "mudo"),
    ("--playerctl play-pause", "play/pause"),
    ("--playerctl next", "próxima música"),
    ("--playerctl previous", "música anterior"),
    ("omarchy-launch-walker", "abrir launcher"),
    ("-e claude", "abrir Claude Code"),
)
EXPRESSION_LABELS = {"jaw_open": "abrir a boca", "smile": "sorrir", "brows_up": "levantar sobrancelhas",
                     "pucker": "biquinho"}
SHORTCUTS = (
    ("SUPER ALT H", "ligar/desligar gestos"),
    ("SUPER ALT M", "ligar/desligar mouse pelo dedo"),
    ("SUPER ALT N", "ligar/desligar nariz"),
    ("SUPER ALT P", "mostrar/esconder preview"),
    ("SUPER ALT C", "centralizar cursor"),
    ("SUPER ALT D", "pausar clique por permanência"),
    ("SUPER ALT K", "esta lista de gestos"),
    ("SUPER ALT O", "painel: calibrar, ajustar e editar gestos"),
)


def _seconds(value: float) -> str:
    return f"{value:g}".replace(".", ",") + " s"


def describe_action(action: str) -> str:
    key = "hypr: " + action[5:].strip() if action.startswith("hypr:") else action.strip()
    if key in ACTION_NAMES:
        return ACTION_NAMES[key]
    for hint, name in COMMAND_HINTS:
        if hint in action:
            return name
    raw = action.removeprefix("hypr:").removeprefix("sh:").strip()
    return raw if len(raw) <= 50 else raw[:49] + "…"


def describe_event(event: str, g: dict) -> str:
    if event == "gun_fire":
        return "tiro (arma e baixar o polegar)"
    if event.startswith("grab_swipe_"):
        return f"coxinha + swipe {ARROWS[event.rsplit('_', 1)[1]]} com a outra mão"
    if event.endswith("_hold"):
        pose = event.removesuffix("_hold")
        seconds = g["hold_times"].get(event, g["hold_time"])
        repeat = ", repete" if event in g["repeat"] else ""
        return f"{POSE_LABELS.get(pose, pose)} (segurar {_seconds(seconds)}{repeat})"
    pose, _, direction = event.rpartition("_swipe_")
    return f"{POSE_LABELS.get(pose, pose)} {ARROWS.get(direction, direction)}"


def _order(event: str) -> tuple:
    # swipes first, then combos/shots, then holds; config order within each group
    return (0 if "_swipe_" in event and not event.startswith("grab") else 1 if not event.endswith("_hold") else 2,)


def entries(cfg: dict) -> list[tuple[str, str, str]]:
    """(section, gesture, action) rows."""
    g = cfg["gestures"]
    names = g.get("descriptions", {})
    rows = [("gestos", describe_event(e, g), names.get(e) or describe_action(a))
            for e, a in sorted(g["bindings"].items(), key=lambda kv: _order(kv[0]))]
    if g["two_palms"]:
        rows.append(("gestos", f"duas mãos abertas (segurar {_seconds(g['two_palms_hold'])})", "pausar/retomar gestos"))
    f = cfg["finger"]
    rows.append(("dedo", "apontar com o indicador", "mover o cursor"))
    rows.append(("dedo", "fechar a mão / outra pose", "soltar (cursor para)"))
    if f["thumb_click"]:
        rows.append(("dedo", "mexer o polegar apontando", "clique"))
    rows.append(("dedo", "dois dedos ↑ ↓", "rolar a página"))
    d = cfg["pointer"]["dwell"]
    rows.append(("nariz", "virar a cabeça", "mover o cursor"))
    rows.append(("nariz", f"ficar parado ({_seconds(d['time'])})", "clique"))
    for expr, action in cfg["pointer"]["expressions"].items():
        rows.append(("nariz", EXPRESSION_LABELS.get(expr, expr), describe_action(action)))
    rows += [("atalho", keys, action) for keys, action in SHORTCUTS]
    return rows


def lines(cfg: dict) -> list[str]:
    rows = entries(cfg)
    width = max(len(gesture) for _, gesture, _ in rows)
    return [f"{section:<6} {gesture:<{width}}  → {action}" for section, gesture, action in rows]


def show(cfg: dict, print_only: bool) -> int:
    text = "\n".join(lines(cfg))
    if print_only:
        print(text)
        return 0
    height = 600
    try:
        import json
        from . import hypr

        focused = next(m for m in json.loads(hypr.request("j/monitors")) if m["focused"])
        height = int(focused["height"] / focused["scale"] * 0.5)
    except Exception:
        pass
    subprocess.run(["walker", "--dmenu", "-p", "Gestos HandMacro", "--width", "1100", "--height", str(height)],
                   input=text, text=True, stdout=subprocess.DEVNULL)
    return 0
