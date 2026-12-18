"""Click-through on-screen overlay: dwell progress ring at the cursor and short text flashes.

Runs as a separate process under the system Python (which has PyGObject + gtk4-layer-shell),
reading JSON lines from stdin:
    {"cursor": [x, y] | null, "progress": 0..1, "dwell": true|false}
    {"flash": "text"}
    {"gesture": {"label", "action", "hand": [[x, y] * 21], "trail": [[x, y], ...], "swipe": bool}}
    {"live": {"aspect", "modes", "paused", "hands": [...], "poses": [...], "finger"?, "finger_hand"?, "nose"?} | null}
Must be started with LD_PRELOAD=/usr/lib/libgtk4-layer-shell.so.
"""

import json
import math
import sys
import threading
import time

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402
from gi.repository import Gtk4LayerShell as LayerShell  # noqa: E402

FLASH_SECONDS = 1.2

# Gesture card timeline (seconds)
CARD_FADE_IN = 0.12
CARD_TRAVEL = 0.45
CARD_FADE_OUT_AT = 1.3
CARD_END = 1.65
CARD_W, CARD_H = 250, 250
HAND_CONNECTIONS = (
    (0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8), (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16), (13, 17), (0, 17), (17, 18), (18, 19), (19, 20),
)
PALM = (0, 5, 9, 13, 17)
FINGERTIPS = (4, 8, 12, 16, 20)

LIVE_W = 232          # live preview window, bottom-right corner
LIVE_PAD = 8
LIVE_LABEL_H = 30
MODE_SHORT = {"gestures": "gestos", "pointer": "nariz", "finger": "dedo"}

state = {"cursor": None, "progress": 0.0, "dwell": True, "flash": None, "flash_until": 0.0,
         "gesture": None, "gesture_t0": 0.0, "live": None}
areas: list[Gtk.DrawingArea] = []
live_win: Gtk.Window | None = None
live_area: Gtk.DrawingArea | None = None
animating = False


def draw(area, cr, width, height, geometry):
    cr.set_operator(cairo.OPERATOR_SOURCE)
    cr.set_source_rgba(0, 0, 0, 0)
    cr.paint()
    cr.set_operator(cairo.OPERATOR_OVER)

    if state["cursor"]:
        x = state["cursor"][0] - geometry.x
        y = state["cursor"][1] - geometry.y
        if 0 <= x < width and 0 <= y < height:
            if state["dwell"] and state["progress"] > 0.15:
                start = -math.pi / 2
                end = start + 2 * math.pi * min(state["progress"], 1.0)
                cr.set_line_cap(cairo.LINE_CAP_ROUND)
                cr.set_line_width(7)
                cr.set_source_rgba(0, 0, 0, 0.35)
                cr.arc(x, y, 20, 0, 2 * math.pi)
                cr.stroke()
                cr.set_line_width(4)
                cr.set_source_rgba(1, 1, 1, 0.95)
                cr.arc(x, y, 20, start, end)
                cr.stroke()
            elif not state["dwell"]:
                # small pause glyph: pointer moves but dwell clicking is off
                for dx in (14, 21):
                    cr.rectangle(x + dx, y + 14, 4, 12)
                cr.set_source_rgba(0, 0, 0, 0.45)
                cr.fill_preserve()
                cr.set_source_rgba(1, 1, 1, 0.9)
                cr.set_line_width(1)
                cr.stroke()

    if state["gesture"] and geometry.x == 0 and geometry.y == 0:
        draw_gesture(cr, width)

    if state["flash"] and time.monotonic() < state["flash_until"] and geometry.x == 0 and geometry.y == 0:
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(17)
        ext = cr.text_extents(state["flash"])
        pad_x, pad_y = 18, 11
        w, h = ext.width + 2 * pad_x, 17 + 2 * pad_y
        bx, by = (width - w) / 2, 28
        r = h / 2
        cr.new_sub_path()
        cr.arc(bx + w - r, by + r, r, -math.pi / 2, math.pi / 2)
        cr.arc(bx + r, by + r, r, math.pi / 2, 3 * math.pi / 2)
        cr.close_path()
        cr.set_source_rgba(0.08, 0.08, 0.09, 0.82)
        cr.fill()
        cr.set_source_rgba(1, 1, 1, 0.95)
        cr.move_to(bx + pad_x - ext.x_bearing, by + pad_y + 17 * 0.8)
        cr.show_text(state["flash"])


def _rounded_rect(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def _smooth(points, k=2):
    if len(points) < 3:
        return points
    out = []
    for i in range(len(points)):
        win = points[max(0, i - k): i + k + 1]
        out.append((sum(p[0] for p in win) / len(win), sum(p[1] for p in win) / len(win)))
    return out


def _along(points, p):
    """Point at fraction p of the polyline's length, plus the sub-polyline up to it."""
    if len(points) < 2:
        return points[-1], points
    seg = [math.dist(a, b) for a, b in zip(points, points[1:])]
    target = sum(seg) * p
    done = [points[0]]
    for (a, b), d in zip(zip(points, points[1:]), seg):
        if target <= d and d > 0:
            f = target / d
            pt = (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
            return pt, done + [pt]
        target -= d
        done.append(b)
    return points[-1], done


def draw_gesture(cr, width):
    g = state["gesture"]
    t = time.monotonic() - state["gesture_t0"]
    if t >= CARD_END:
        return
    alpha = min(1.0, t / CARD_FADE_IN)
    if t > CARD_FADE_OUT_AT:
        alpha *= max(0.0, 1 - (t - CARD_FADE_OUT_AT) / (CARD_END - CARD_FADE_OUT_AT))
    travel = 1 - (1 - min(1.0, t / CARD_TRAVEL)) ** 3  # ease-out cubic

    bx, by = (width - CARD_W) / 2, 24
    _rounded_rect(cr, bx, by, CARD_W, CARD_H, 20)
    cr.set_source_rgba(0.07, 0.07, 0.08, 0.86 * alpha)
    cr.fill()

    hand = [tuple(p) for p in g["hand"]]
    trail = _smooth([tuple(p) for p in g["trail"]]) if g["swipe"] and len(g["trail"]) >= 2 else []
    palm_end = (sum(hand[i][0] for i in PALM) / 5, sum(hand[i][1] for i in PALM) / 5)

    # Fit the hand at every point of its path inside the drawing area.
    pts = list(hand)
    if trail:
        ox, oy = trail[0][0] - trail[-1][0], trail[0][1] - trail[-1][1]
        pts += [(x + ox, y + oy) for x, y in hand]
    x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
    y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)
    area_x, area_y, area_w, area_h = bx + 20, by + 18, CARD_W - 40, CARD_H - 92
    palm_len = max(math.dist(hand[0], hand[9]), 1e-3)
    # fit everything, but keep a consistent hand size (palm ~55px) so a fist isn't blown up
    scale = min(area_w / max(x1 - x0, 1e-3), area_h / max(y1 - y0, 1e-3), 55 / palm_len)
    cx = area_x + (area_w - (x1 - x0) * scale) / 2
    cy = area_y + (area_h - (y1 - y0) * scale) / 2
    to_px = lambda x, y: (cx + (x - x0) * scale, cy + (y - y0) * scale)

    cr.save()
    _rounded_rect(cr, bx, by, CARD_W, CARD_H, 20)
    cr.clip()
    shift = (0.0, 0.0)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    if trail:
        cur, path = _along(trail, travel)
        shift = (cur[0] - trail[-1][0], cur[1] - trail[-1][1])
        cr.set_line_width(5)
        cr.set_source_rgba(1, 1, 1, 0.28 * alpha)
        cr.move_to(*to_px(*path[0]))
        for p in path[1:]:
            cr.line_to(*to_px(*p))
        cr.stroke()
        if travel > 0.85:
            # arrowhead in the swipe direction
            (ax, ay), (bx2, by2) = to_px(*trail[0]), to_px(*trail[-1])
            ang = math.atan2(by2 - ay, bx2 - ax)
            tip = to_px(*cur)
            cr.set_source_rgba(1, 1, 1, 0.55 * alpha * (travel - 0.85) / 0.15)
            cr.move_to(tip[0] + 8 * math.cos(ang), tip[1] + 8 * math.sin(ang))
            for da in (2.5, -2.5):
                cr.line_to(tip[0] + 8 * math.cos(ang) + 16 * math.cos(ang + da),
                           tip[1] + 8 * math.sin(ang) + 16 * math.sin(ang + da))
            cr.close_path()
            cr.fill()

    pts = [to_px(x + shift[0], y + shift[1]) for x, y in hand]
    if not g["swipe"]:
        # hold: a pulse expanding from the palm
        pc = to_px(*palm_end)
        pulse = min(1.0, t / 0.7)
        size = max(math.dist(pts[0], pts[9]), 20)
        cr.set_line_width(3)
        cr.set_source_rgba(1, 1, 1, 0.5 * alpha * (1 - pulse))
        cr.arc(pc[0], pc[1], size * (0.6 + 0.9 * pulse), 0, 2 * math.pi)
        cr.stroke()

    cr.set_line_width(3)
    cr.set_source_rgba(1, 1, 1, 0.85 * alpha)
    for a, b in HAND_CONNECTIONS:
        cr.move_to(*pts[a])
        cr.line_to(*pts[b])
    cr.stroke()
    for i, (x, y) in enumerate(pts):
        r = 4.5 if i in FINGERTIPS or i == 0 else 3
        cr.arc(x, y, r, 0, 2 * math.pi)
        cr.set_source_rgba(1, 1, 1, alpha)
        cr.fill()
    cr.restore()

    cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    cr.set_font_size(17)
    ext = cr.text_extents(g["label"])
    cr.set_source_rgba(1, 1, 1, 0.97 * alpha)
    cr.move_to(bx + (CARD_W - ext.width) / 2 - ext.x_bearing, by + CARD_H - 44)
    cr.show_text(g["label"])

    action = g["action"] if len(g["action"]) <= 30 else g["action"][:29] + "…"
    cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
    cr.set_font_size(13)
    ext = cr.text_extents(action)
    cr.set_source_rgba(1, 1, 1, 0.6 * alpha)
    cr.move_to(bx + (CARD_W - ext.width) / 2 - ext.x_bearing, by + CARD_H - 20)
    cr.show_text(action)


def draw_live(area, cr, width, height, _data):
    cr.set_operator(cairo.OPERATOR_SOURCE)
    cr.set_source_rgba(0, 0, 0, 0)
    cr.paint()
    cr.set_operator(cairo.OPERATOR_OVER)
    live = state["live"]
    if not live:
        return
    _rounded_rect(cr, 0, 0, width, height, 14)
    cr.set_source_rgba(0.07, 0.07, 0.08, 0.82)
    cr.fill()

    fw = width - 2 * LIVE_PAD
    fh = height - 2 * LIVE_PAD - LIVE_LABEL_H
    _rounded_rect(cr, LIVE_PAD, LIVE_PAD, fw, fh, 8)
    cr.set_source_rgba(1, 1, 1, 0.05)
    cr.fill()
    to_px = lambda p: (LIVE_PAD + p[0] * fw, LIVE_PAD + p[1] * fh)

    cr.save()
    _rounded_rect(cr, LIVE_PAD, LIVE_PAD, fw, fh, 8)
    cr.clip()
    if live.get("nose"):
        x, y = to_px(live["nose"])
        cr.arc(x, y, 3.5, 0, 2 * math.pi)
        cr.set_source_rgba(1, 1, 1, 0.9)
        cr.fill()
    hand_list = live.get("hands", [])
    for idx, hand in enumerate(hand_list):
        pts = [to_px(p) for p in hand]
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_width(2)
        cr.set_source_rgba(1, 1, 1, 0.8)
        for a, b in HAND_CONNECTIONS:
            cr.move_to(*pts[a])
            cr.line_to(*pts[b])
        cr.stroke()
        for x, y in pts:
            cr.arc(x, y, 2.2, 0, 2 * math.pi)
            cr.fill()
        if idx != live.get("finger_hand"):
            continue
        # fingertips that are driving the cursor / scroll
        for i in {"point": (8,), "scroll": (8, 12)}.get(live.get("finger"), ()):
            x, y = pts[i]
            cr.arc(x, y, 5, 0, 2 * math.pi)
            cr.set_source_rgba(1, 1, 1, 1)
            cr.fill()
            cr.arc(x, y, 9, 0, 2 * math.pi)
            cr.set_line_width(1.5)
            cr.set_source_rgba(1, 1, 1, 0.5)
            cr.stroke()
    cr.restore()

    base = height - LIVE_PAD - 10
    cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    cr.set_font_size(13)
    label = " + ".join(live.get("poses", [])) if hand_list else "sem mão"
    if live.get("finger") == "point":
        label += " · movendo"
    elif live.get("finger") == "scroll":
        label += " · rolando"
    cr.set_source_rgba(1, 1, 1, 0.95 if hand_list else 0.45)
    cr.move_to(LIVE_PAD + 4, base)
    cr.show_text(label)

    modes = " · ".join(MODE_SHORT[m] for m in live.get("modes", []) if m in MODE_SHORT)
    if live.get("paused"):
        modes = "pausado"
    cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
    cr.set_font_size(12)
    ext = cr.text_extents(modes)
    cr.set_source_rgba(1, 1, 1, 0.55)
    cr.move_to(width - LIVE_PAD - 4 - ext.x_advance, base)
    cr.show_text(modes)


def apply_live(live):
    state["live"] = live
    if not live_win:
        return
    if live:
        live_area.set_content_height(round((LIVE_W - 2 * LIVE_PAD) * live["aspect"]) + 2 * LIVE_PAD + LIVE_LABEL_H)
        if not live_win.get_visible():
            live_win.set_visible(True)
        live_area.queue_draw()
    elif live_win.get_visible():
        live_win.set_visible(False)


def tick():
    global animating
    redraw()
    if state["gesture"] and time.monotonic() - state["gesture_t0"] < CARD_END:
        return True
    state["gesture"] = None
    animating = False
    redraw()
    return False


def redraw():
    for area in areas:
        area.queue_draw()
    return False


def apply(msg: dict):
    global animating
    if "live" in msg:
        apply_live(msg["live"])
        if len(msg) == 1:
            return False
    if "gesture" in msg:
        state["gesture"] = msg["gesture"]
        state["gesture_t0"] = time.monotonic()
        if not animating:
            animating = True
            GLib.timeout_add(16, tick)
    if "flash" in msg:
        state["flash"] = msg["flash"]
        state["flash_until"] = time.monotonic() + FLASH_SECONDS
        GLib.timeout_add(int(FLASH_SECONDS * 1000) + 50, redraw)
    for key in ("cursor", "progress", "dwell"):
        if key in msg:
            state[key] = msg[key]
    redraw()
    return False


def read_stdin(app):
    for line in sys.stdin:
        try:
            GLib.idle_add(apply, json.loads(line))
        except json.JSONDecodeError:
            pass
    GLib.idle_add(app.quit)


def make_window(app, monitor):
    win = Gtk.Window(application=app)
    LayerShell.init_for_window(win)
    LayerShell.set_namespace(win, "handmacro")
    LayerShell.set_layer(win, LayerShell.Layer.OVERLAY)
    LayerShell.set_monitor(win, monitor)
    LayerShell.set_exclusive_zone(win, -1)
    LayerShell.set_keyboard_mode(win, LayerShell.KeyboardMode.NONE)
    for edge in (LayerShell.Edge.TOP, LayerShell.Edge.BOTTOM, LayerShell.Edge.LEFT, LayerShell.Edge.RIGHT):
        LayerShell.set_anchor(win, edge, True)

    area = Gtk.DrawingArea()
    area.set_draw_func(draw, monitor.get_geometry())
    areas.append(area)
    win.set_child(area)
    win.add_css_class("handmacro-overlay")
    # Empty input region: every click goes through to the windows below.
    win.connect("map", lambda w: w.get_surface().set_input_region(cairo.Region()))
    win.present()


def make_live_window(app, monitor):
    global live_win, live_area
    win = Gtk.Window(application=app)
    LayerShell.init_for_window(win)
    LayerShell.set_namespace(win, "handmacro-live")
    LayerShell.set_layer(win, LayerShell.Layer.OVERLAY)
    LayerShell.set_monitor(win, monitor)
    LayerShell.set_keyboard_mode(win, LayerShell.KeyboardMode.NONE)
    LayerShell.set_anchor(win, LayerShell.Edge.BOTTOM, True)
    LayerShell.set_anchor(win, LayerShell.Edge.RIGHT, True)
    LayerShell.set_margin(win, LayerShell.Edge.BOTTOM, 16)
    LayerShell.set_margin(win, LayerShell.Edge.RIGHT, 16)
    area = Gtk.DrawingArea()
    area.set_content_width(LIVE_W)
    area.set_content_height(round((LIVE_W - 2 * LIVE_PAD) * 9 / 16) + 2 * LIVE_PAD + LIVE_LABEL_H)
    area.set_draw_func(draw_live, None)
    win.set_child(area)
    win.add_css_class("handmacro-overlay")
    win.connect("map", lambda w: w.get_surface().set_input_region(cairo.Region()))
    live_win, live_area = win, area


def main():
    app = Gtk.Application(application_id=None)

    def on_activate(app):
        css = Gtk.CssProvider()
        css.load_from_string("window.handmacro-overlay { background: transparent; }")
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        monitors = Gdk.Display.get_default().get_monitors()
        for i in range(monitors.get_n_items()):
            make_window(app, monitors.get_item(i))
        make_live_window(app, monitors.get_item(0))
        app.hold()
        threading.Thread(target=read_stdin, args=(app,), daemon=True).start()

    app.connect("activate", on_activate)
    app.run([])


if __name__ == "__main__":
    main()
