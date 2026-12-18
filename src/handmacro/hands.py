"""Hand pose classification and swipe/hold detection on top of MediaPipe hand landmarks."""

import math
from collections import deque

# MediaPipe hand landmark indices
WRIST = 0
FINGERS = {  # mcp, pip, dip, tip
    "index": (5, 6, 7, 8),
    "middle": (9, 10, 11, 12),
    "ring": (13, 14, 15, 16),
    "pinky": (17, 18, 19, 20),
}
TIPS = (4, 8, 12, 16, 20)
PALM = (0, 5, 9, 13, 17)

POSES = {
    # (index, middle, ring, pinky) -> pose; the thumb only matters for open_palm, gun and thumbs_*
    (True, True, True, False): "three",
    (True, True, True, True): "four",
    (True, True, False, False): "peace",
    (True, False, False, True): "rock",
    (False, False, False, False): "fist",
}


def _sub(a, b):
    return (a.x - b.x, a.y - b.y, a.z - b.z)


def _cos(u, v):
    nu = math.sqrt(sum(c * c for c in u)) or 1e-9
    nv = math.sqrt(sum(c * c for c in v)) or 1e-9
    return sum(a * b for a, b in zip(u, v)) / (nu * nv)


def _dist(a, b):
    return math.dist((a.x, a.y, a.z), (b.x, b.y, b.z))


def _bend(w, mcp, pip, tip) -> float:
    """Degrees the finger bends: ~0 straight, ~60-110 curved (C), >120 folded into a fist."""
    return math.degrees(math.acos(max(-1.0, min(1.0, _cos(_sub(w[pip], w[mcp]), _sub(w[tip], w[pip]))))))


def _finger_extended(w, mcp, pip, dip, tip) -> bool:
    return _bend(w, mcp, pip, tip) < 53 and _dist(w[tip], w[WRIST]) > _dist(w[pip], w[WRIST])


def thumb_extended(w) -> bool:
    # Folded thumb tucks its tip towards the palm (pinky base / index base).
    return _dist(w[4], w[17]) > _dist(w[2], w[17]) * 1.15 and _dist(w[4], w[5]) > _dist(w[3], w[5])


def _is_pinch(w, palm) -> bool:
    """All five fingertips joined in one point, fingers pointing forward (the "coxinha" / 🤌)."""
    cx = sum(w[i].x for i in TIPS) / 5
    cy = sum(w[i].y for i in TIPS) / 5
    cz = sum(w[i].z for i in TIPS) / 5
    spread = max(math.dist((w[i].x, w[i].y, w[i].z), (cx, cy, cz)) for i in TIPS)
    reach = sum(_dist(w[i], w[WRIST]) for i in TIPS[1:]) / 4
    # in a fist the tips are also close together, but tucked near the palm
    return spread < 0.35 * palm and reach > 1.2 * palm


def _is_c(w, palm) -> bool:
    """Hand shaped like the letter C: four fingers curved together, thumb opposite with a gap."""
    bends = [_bend(w, mcp, pip, tip) for mcp, pip, _, tip in FINGERS.values()]
    if not all(35 <= b <= 120 for b in bends):
        return False
    gap = _dist(w[4], w[8])
    together = _dist(w[8], w[20]) < 0.9 * palm
    return 0.6 * palm <= gap <= 1.4 * palm and together and _dist(w[4], w[17]) > _dist(w[2], w[17])


def classify(world, image) -> str | None:
    """world: 3D world landmarks (metres, rotation-robust); image: normalized image landmarks."""
    palm = _dist(world[WRIST], world[9]) or 1e-3
    if _is_pinch(world, palm):
        return "pinch"
    fingers = tuple(_finger_extended(world, *FINGERS[f]) for f in ("index", "middle", "ring", "pinky"))
    thumb = thumb_extended(world)
    if all(fingers):
        return "open_palm" if thumb else "four"
    if fingers == (True, False, False, False):
        return "gun" if thumb else "point"
    if not any(fingers):
        if _is_c(world, palm):
            return "c_shape"
        if thumb:
            dx = image[4].x - image[2].x
            dy = image[4].y - image[2].y
            if abs(dy) > abs(dx):
                return "thumbs_up" if dy < 0 else "thumbs_down"
        return "fist"
    return POSES.get(fingers)


def palm_center(image, aspect: float) -> tuple[float, float]:
    return (sum(image[i].x for i in PALM) / len(PALM), sum(image[i].y for i in PALM) / len(PALM) * aspect)


def palm_length(image, aspect: float) -> float:
    """Wrist to middle-finger base in the image: the unit for distances, so they don't depend on
    how far the hand is from the camera."""
    return math.dist((image[0].x, image[0].y * aspect), (image[9].x, image[9].y * aspect)) or 1e-3


OPPOSITE = {"left": "right", "right": "left", "up": "down", "down": "up"}


class GestureTracker:
    """Turns one hand's stream of (time, pose, palm position) into events like 'three_swipe_left'.

    A swipe is armed by a pose (held 2 frames) and then follows the palm even if the pose blurs
    mid-motion. Distance is measured from the farthest point in the window, so swipe, bring the
    hand back, swipe again works.
    """

    def __init__(self, cfg: dict, bindings: dict):
        self.cfg = cfg
        self.bindings = bindings
        self.samples: deque = deque()  # (t, x, y) of the palm while a swipe pose is armed
        self.palms: deque = deque(maxlen=8)
        self.recent: deque = deque()  # (t, x, y) of the palm for the last second, any pose (hold stillness)
        self.pose: str | None = None
        self.pose_since = 0.0
        self.last_seen = 0.0
        self.candidate: str | None = None
        self.armed: str | None = None
        self.armed_until = 0.0
        self.hold_fired = False
        self.last_hold = 0.0
        self.cooldown_until = 0.0
        self.last_swipe: tuple[float, str] | None = None
        self.trail: list[tuple[float, float]] = []  # palm path of the last fired swipe
        self.along = 0.0  # current swipe travel in palms (for the panel's calibration)

    def _has_swipe(self, pose, any_swipe) -> bool:
        return any_swipe or any(f"{pose}_swipe_{d}" in self.bindings for d in OPPOSITE)

    def update(self, t: float, pose: str | None, pos=None, palm: float = 0.0, any_swipe: bool = False) -> str | None:
        """any_swipe: report swipes of any pose (used for two-hand combos)."""
        if pose is None:
            if t - self.last_seen > 0.3:
                self.pose = self.armed = self.candidate = None
                self.samples.clear()
            return None
        self.last_seen = t
        self.palms.append(palm)

        event = None
        if pose != self.pose:
            if pose == self.candidate or self.pose is None:  # new pose confirmed by a second frame
                event = self._switch(t, pose)
            self.candidate = pose
        else:
            self.candidate = None

        if self.pose and self._has_swipe(self.pose, any_swipe):
            # Keep the pose that started the motion: mid-swipe, open_palm and four only differ by a
            # blurry thumb, and switching would fire the other pose's action.
            if self.armed in (None, self.pose) or t - self.pose_since >= 0.25:
                self.armed = self.pose
            self.armed_until = t + self.cfg["swipe_window"]
        if self.armed and t > self.armed_until:
            self.armed = None
            self.samples.clear()

        self.recent.append((t, pos[0], pos[1]))
        while t - self.recent[0][0] > 1.0:
            self.recent.popleft()
        if self.armed:
            self.samples.append((t, pos[0], pos[1]))
            while self.samples and t - self.samples[0][0] > self.cfg["swipe_window"]:
                self.samples.popleft()

        if not self.armed or t < self.cooldown_until:
            self.along = 0.0
        if t < self.cooldown_until:
            return None
        event = event or (self._swipe(t, pos, any_swipe) if self.armed else None) or self._hold(t)
        if event:
            self.cooldown_until = t + self.cfg["cooldown"]
        return event

    def _switch(self, t, pose) -> str | None:
        previous, held = self.pose, t - self.pose_since
        self.pose, self.pose_since, self.hold_fired = pose, t, False
        # "Shooting": thumb drops from the gun pose (index stays pointed).
        if previous == "gun" and pose == "point" and held >= 0.15 and "gun_fire" in self.bindings:
            self.trail = []
            self.hold_fired = True  # the hand stays pointing after the shot: that's not a point_hold
            return "gun_fire"
        return None

    def _swipe(self, t, pos, any_swipe) -> str | None:
        if len(self.samples) < 3:
            return None
        unit = sorted(self.palms)[len(self.palms) // 2]  # median palm length
        x, y = pos
        xs = [s[1] for s in self.samples]
        ys = [s[2] for s in self.samples]
        moves = {
            "left": (max(xs) - x, abs(y - ys[xs.index(max(xs))])),
            "right": (x - min(xs), abs(y - ys[xs.index(min(xs))])),
            "up": (max(ys) - y, abs(x - xs[ys.index(max(ys))])),
            "down": (y - min(ys), abs(x - xs[ys.index(min(ys))])),
        }
        direction, (along, across) = max(moves.items(), key=lambda kv: kv[1][0])
        self.along = along / unit
        if along < self.cfg["swipe_distance"] * unit or along < 1.5 * across:
            return None
        # Bringing the hand back after a swipe looks like a swipe the other way.
        if self.last_swipe and self.last_swipe[1] == OPPOSITE[direction] and t - self.last_swipe[0] < self.cfg["return_block"]:
            return None
        event = f"{self.armed}_swipe_{direction}"
        if event not in self.bindings and not any_swipe:
            return None
        self.last_swipe = (t, direction)
        self.hold_fired = True  # a swipe shouldn't also count as a hold
        self.trail = [(sx, sy) for _, sx, sy in self.samples]
        self.samples.clear()
        self.samples.append((t, x, y))
        return event

    def _hold(self, t) -> str | None:
        event = f"{self.pose}_hold"
        if event not in self.bindings:
            return None
        if t - self.pose_since < self.cfg["hold_times"].get(event, self.cfg["hold_time"]):
            return None
        if self.hold_fired:
            # repeating holds (e.g. volume) fire again every repeat_interval while still held
            if event not in self.cfg["repeat"] or t - self.last_hold < self.cfg["repeat_interval"]:
                return None
        else:
            unit = sorted(self.palms)[len(self.palms) // 2]
            still = [s for s in self.recent if t - s[0] <= 0.5]
            xs = [s[1] for s in still]
            ys = [s[2] for s in still]
            if max(xs) - min(xs) > 0.3 * unit or max(ys) - min(ys) > 0.3 * unit:
                return None
        self.hold_fired = True
        self.last_hold = t
        self.trail = []
        return event


POSE_LABELS = {
    "open_palm": "mão aberta", "fist": "punho", "point": "indicador", "gun": "arma", "peace": "dois dedos",
    "three": "três dedos", "four": "quatro dedos", "rock": "rock", "thumbs_up": "joinha",
    "thumbs_down": "joinha p/ baixo", "pinch": "coxinha", "c_shape": "letra C",
}
SPECIAL_LABELS = {"gun_fire": "tiro", "two_palms": "duas mãos (pare)"}
ARROWS = {"left": "←", "right": "→", "up": "↑", "down": "↓"}


def event_label(event: str) -> str:
    """'three_swipe_left' -> 'três dedos ←', 'fist_hold' -> 'punho (segurar)'."""
    if event in SPECIAL_LABELS:
        return SPECIAL_LABELS[event]
    if event.startswith("grab_swipe_"):
        return f"coxinha + swipe {ARROWS[event.rsplit('_', 1)[1]]}"
    if event.endswith("_hold"):
        pose = event.removesuffix("_hold")
        return f"{POSE_LABELS.get(pose, pose)} (segurar)"
    pose, _, direction = event.rpartition("_swipe_")
    return f"{POSE_LABELS.get(pose, pose)} {ARROWS.get(direction, direction)}"
