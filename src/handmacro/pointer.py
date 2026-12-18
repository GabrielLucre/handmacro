"""Shared cursor mapping for the nose and finger pointers."""

import math


class OneEuro:
    """One Euro filter (Casiez et al.): smooth when still, responsive when moving fast."""

    def __init__(self, min_cutoff: float, beta: float, d_cutoff: float = 1.0):
        self.min_cutoff, self.beta, self.d_cutoff = min_cutoff, beta, d_cutoff
        self.x = self.dx = self.t = None

    @staticmethod
    def _alpha(cutoff, dt):
        tau = 1.0 / (2 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def __call__(self, t: float, x: float) -> float:
        if self.t is None or t <= self.t:
            self.x, self.dx, self.t = x, 0.0, t
            return x
        dt = t - self.t
        dx = (x - self.x) / dt
        a_d = self._alpha(self.d_cutoff, dt)
        self.dx = a_d * dx + (1 - a_d) * self.dx
        a = self._alpha(self.min_cutoff + self.beta * abs(self.dx), dt)
        self.x = a * x + (1 - a) * self.x
        self.t = t
        return self.x


class AnchoredPointer:
    """Linear signal -> cursor mapping, anchored at the cursor position when tracking starts.

    Within a stroke the same signal always lands on the same screen point (no acceleration),
    which is what makes it feel like the cursor is "exactly where it should be". Past a screen
    edge the anchor slides, so turning back responds immediately (like lifting a mouse).
    """

    def __init__(self, gain_x: float, gain_y: float, min_cutoff: float, beta: float,
                 deadzone_px: float, bounds: tuple[int, int, int, int]):
        self.gain_x, self.gain_y = gain_x, gain_y
        self.min_cutoff, self.beta = min_cutoff, beta
        self.deadzone_px = deadzone_px
        self.bounds = bounds
        self.reset()

    def reset(self) -> None:
        """Start a new stroke: the next signal is anchored to wherever the cursor is then."""
        self.fx = OneEuro(self.min_cutoff, self.beta)
        self.fy = OneEuro(self.min_cutoff, self.beta)
        self.origin = None
        self.sent: tuple[int, int] | None = None

    def update(self, t: float, sx: float, sy: float, cursor: tuple[int, int]) -> tuple[int, int] | None:
        sx, sy = self.fx(t, sx), self.fy(t, sy)
        # Re-anchor when the cursor was moved by something else (real mouse/touchpad).
        if self.origin is None or (self.sent and math.dist(cursor, self.sent) > 40):
            self.origin = [sx, sy, *cursor]
            self.sent = cursor
            return None

        ox, oy, cx, cy = self.origin
        x = cx + (sx - ox) * self.gain_x
        y = cy + (sy - oy) * self.gain_y
        x0, y0, x1, y1 = self.bounds
        if x < x0 or x > x1:
            edge = x0 if x < x0 else x1
            self.origin[0] += (x - edge) / self.gain_x
            x = edge
        if y < y0 or y > y1:
            edge = y0 if y < y0 else y1
            self.origin[1] += (y - edge) / self.gain_y
            y = edge

        target = (round(x), round(y))
        if self.sent and math.dist(target, self.sent) < self.deadzone_px:
            return None
        self.sent = target
        return target
