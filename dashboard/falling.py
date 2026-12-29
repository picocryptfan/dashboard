"""When the rows of a waterfall came, and how far it has moved: evenly, by the clock, although rows come early, late and in pairs.
(The idea is that of web/fall.js of the OpenPMR app, GPL 3 or later.)"""
import math
import time
from collections import deque


class Clock:
    def __init__(self, dt=0.2):
        self.count, self.gaps, self.dt, self.last, self.due = 0, 0, dt, None, 0.0
        self.times = deque(maxlen=12)           # (number of a row, when it has moved in whole)

    def spare(self):
        """A row starts to move in so long after its moment: by then even a late one is there."""
        return min(self.dt * 0.5, 0.12)

    def came(self, now=None):
        """One more row."""
        now = time.monotonic() if now is None else now
        gap = now - self.last if self.last is not None else math.inf
        self.last = now
        self.count += 1
        if gap > max(1.5, 6 * self.dt):         # the first, or after a stop: the picture stood still and goes on from here
            self.due = now
            self.times.clear()
            self.times.append((self.count - 1, now + self.spare()))
        else:
            self.gaps += 1
            self.dt += (gap - self.dt) * max(0.05, 1 / self.gaps)
            due = self.due + self.dt
            self.due = max(self.due + self.dt / 4, due + (now - due) * 0.15)
        self.times.append((self.count, max(self.due + self.dt + self.spare(), self.times[-1][1] + self.dt / 4)))

    def at(self, now=None):
        """How many rows have moved in, with the part of the one that is on its way."""
        now = time.monotonic() if now is None else now
        before = None
        for n, t in self.times:
            if t > now:
                return float(n) if before is None else before[0] + (n - before[0]) * (now - before[1]) / (t - before[1])
            before = n, t
        return float(self.count)

    def wait(self, high, now=None):
        """Seconds until it has moved to the next whole pixel, for rows so many pixels high; None if it stands still until a row comes."""
        now = time.monotonic() if now is None else now
        goal, before = (math.floor(self.at(now) * high + 1e-6) + 1) / high, None
        for n, t in self.times:
            if n >= goal and before:
                return max(0.0, before[1] + (goal - before[0]) / (n - before[0]) * (t - before[1]) - now)
            before = n, t
        return None
