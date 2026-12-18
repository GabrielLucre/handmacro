"""Finger mouse: point with the index finger to move, flick the thumb to click, two fingers to scroll.

Works like a touchpad: pointing is "finger down" (the cursor follows the fingertip), any other
pose is "finger lifted" (the cursor stays). Movement is measured in palm lengths, so the same
hand motion covers the same screen distance whether you're close to the camera or reclined.
"""

import math
from collections import deque

from . import hands
from .pointer import AnchoredPointer

INDEX_TIP, MIDDLE_TIP = 8, 12


def _palm_len(lm, aspect: float) -> float:
    return math.dist((lm[0].x, lm[0].y * aspect), (lm[9].x, lm[9].y * aspect)) or 1e-3


class FingerMouse:
    def __init__(self, cfg: dict, bounds: tuple[int, int, int, int]):
        self.cfg = cfg
        self.pointer = AnchoredPointer(cfg["gain"], cfg["gain"], cfg["min_cutoff"], cfg["beta"],
                                       cfg["deadzone_px"], bounds)
        self.mode = None          # "point", "scroll" or None (lifted)
        self.missing = 0          # consecutive frames without the active pose
        self.palm = 1.0           # palm length frozen at stroke start
        self.history: deque = deque()  # (t, cursor) to click where the cursor was before the thumb moved
        self.thumb_rest = None    # thumb state held while pointing
        self.thumb_state = None
        self.thumb_since = 0.0
        self.thumb_fired = False
        self.scroll_last = None
        self.scroll_acc = 0.0

    def update(self, t: float, pose: str | None, image, world, aspect: float, cursor: tuple[int, int]):
        """Returns (move_to, click_at, scroll_hires_units)."""
        want = {"point": "point", "gun": "point", "peace": "scroll"}.get(pose) if image else None
        if want != self.mode:
            # Tolerate a couple of misclassified frames before lifting the finger.
            self.missing += 1
            if self.mode is not None and self.missing < 3:
                return None, None, 0
            self._start(want, image, aspect)
        self.missing = 0
        if self.mode == "point":
            return self._point(t, image, world, aspect, cursor)
        if self.mode == "scroll":
            return None, None, self._scroll(image, aspect)
        return None, None, 0

    def _start(self, mode, image, aspect):
        self.mode = mode
        self.missing = 0
        self.pointer.reset()
        self.history.clear()
        self.thumb_rest = self.thumb_state = None
        self.thumb_fired = False
        self.scroll_last = None
        self.scroll_acc = 0.0
        if image:
            self.palm = _palm_len(image, aspect)

    def _point(self, t, image, world, aspect, cursor):
        tip = image[INDEX_TIP]
        move = self.pointer.update(t, tip.x / self.palm, tip.y * aspect / self.palm, cursor)
        pos = move or cursor
        self.history.append((t, pos))
        while self.history and t - self.history[0][0] > 0.4:
            self.history.popleft()
        click = self._thumb(t, hands.thumb_extended(world)) if self.cfg["thumb_click"] else None
        return move, click, 0

    def _thumb(self, t, extended: bool):
        """Click when the thumb leaves the position it had while pointing (like pulling a trigger)."""
        if extended != self.thumb_state:
            self.thumb_state, self.thumb_since = extended, t
        held = t - self.thumb_since
        if self.thumb_rest is None:
            if held >= 0.3:
                self.thumb_rest = extended
            return None
        if extended == self.thumb_rest:
            self.thumb_fired = False
            return None
        if held >= 0.6:
            # kept the new position: that becomes the resting one
            self.thumb_rest = extended
            self.thumb_fired = False
            return None
        if not self.thumb_fired and held >= 0.1:
            self.thumb_fired = True
            # Moving the thumb shifts the fingertip a bit; click where the cursor was just before.
            before = [p for ts, p in self.history if ts <= self.thumb_since - 0.1]
            return before[-1] if before else self.history[0][1]
        return None

    def _scroll(self, image, aspect) -> int:
        y = (image[INDEX_TIP].y + image[MIDDLE_TIP].y) / 2 * aspect / self.palm
        if self.scroll_last is None:
            self.scroll_last = y
            return 0
        dy, self.scroll_last = y - self.scroll_last, y
        # hand up (dy < 0) scrolls up; 120 hi-res units = one wheel notch
        self.scroll_acc += -dy * self.cfg["scroll_speed"] * 120 * (-1 if self.cfg["natural_scroll"] else 1)
        units = int(self.scroll_acc)
        self.scroll_acc -= units
        return units
