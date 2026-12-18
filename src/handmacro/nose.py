"""Head pointer input: head rotation angles, dwell click and facial expressions."""

import math

import numpy as np

NOSE_TIP = 1

EXPRESSIONS = {
    "jaw_open": ("jawOpen",),
    "smile": ("mouthSmileLeft", "mouthSmileRight"),
    "brows_up": ("browInnerUp",),
    "pucker": ("mouthPucker",),
}


def head_angles(matrix) -> tuple[float, float]:
    """(yaw, pitch) in degrees from MediaPipe's facial transformation matrix.

    Uses the 3D head pose fitted to all face landmarks: about as steady as the nose tip
    horizontally and ~2x steadier vertically, and independent of where the head is in the
    frame, so shifting in the chair doesn't move the cursor. Yaw grows turning right
    (mirrored image), pitch grows looking up.
    """
    r = np.asarray(matrix)[:3, :3]
    yaw = math.degrees(math.atan2(-r[2, 0], math.hypot(r[0, 0], r[1, 0])))
    pitch = math.degrees(math.atan2(r[2, 1], r[2, 2]))
    return yaw, pitch


class Dwell:
    """Clicks when the cursor stays within `radius` for `time` seconds."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.enabled = cfg["enabled"]
        self.anchor = None
        self.since = 0.0
        self.armed = True
        self.last_click = None

    def update(self, t: float, pos: tuple[int, int]) -> tuple[bool, float]:
        """Returns (click_now, progress 0..1)."""
        if not self.enabled:
            self.anchor = None
            return False, 0.0
        if not self.armed:
            if math.dist(pos, self.last_click) > self.cfg["rearm_distance"]:
                self.armed = True
                self.anchor = None
            else:
                return False, 0.0
        if self.anchor is None or math.dist(pos, self.anchor) > self.cfg["radius"]:
            self.anchor, self.since = pos, t
            return False, 0.0
        progress = (t - self.since) / self.cfg["time"]
        if progress >= 1.0:
            self.armed = False
            self.last_click = self.anchor
            self.anchor = None
            return True, 1.0
        return False, progress

    def toggle(self) -> bool:
        self.enabled = not self.enabled
        self.anchor = None
        self.armed = True
        return self.enabled


class Expressions:
    """Fires an event once when a blendshape stays above threshold for `hold` seconds."""

    def __init__(self, cfg: dict, bindings: dict):
        self.threshold = cfg["threshold"]
        self.hold = cfg["hold"]
        self.bindings = bindings
        self.since: dict[str, float] = {}
        self.fired: set[str] = set()

    def update(self, t: float, blendshapes) -> list[str]:
        scores = {c.category_name: c.score for c in blendshapes}
        events = []
        for name in self.bindings:
            score = sum(scores.get(k, 0.0) for k in EXPRESSIONS[name]) / len(EXPRESSIONS[name])
            if score >= self.threshold:
                self.since.setdefault(name, t)
                if name not in self.fired and t - self.since[name] >= self.hold:
                    self.fired.add(name)
                    events.append(name)
            elif score < self.threshold * 0.6:  # hysteresis before it can fire again
                self.since.pop(name, None)
                self.fired.discard(name)
        return events
