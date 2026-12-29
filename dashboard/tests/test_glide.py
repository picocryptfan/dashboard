"""The map glides between positions: small even steps, on the spot in time, no overshoot at a stop or a bend."""
import math
import os
import sys
from types import SimpleNamespace as N

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import glide  # noqa: E402


def drive(positions, fps=30):
    """positions: one every 0.2 s: (lat, lon, m/s, course). -> the places shown, and the map's turn"""
    m = N(rot=0.01, at=[], names_lean=lambda: None, set_center=lambda la, lo: m.at.append((la, lo, m.rot)))
    g = glide.Glide(m)
    g.at = positions[0][:2]
    for i, p in enumerate(positions):
        g.fix = (i * 0.2, *p)
        g.turn_to = p[3]
        for k in range(int(0.2 * fps)):
            g.step(i * 0.2 + (k + 1) / fps, 1 / fps)
    return m.at


def m(a, b):
    return math.hypot((a[0] - b[0]) * 111320, (a[1] - b[1]) * 111320 * math.cos(math.radians(a[0])))


if __name__ == "__main__":
    k = 111320
    # north at 30 m/s, the GPS 2 m to one side and the other in turn
    real = [(46 + i * 6 / k, -66 + (2 if i % 2 else -2) / (k * math.cos(math.radians(46))), 30, 0) for i in range(100)]
    s = drive(real)
    steps = [m(a, b) for a, b in zip(s[60:], s[61:])]
    assert 0.7 < min(steps) and max(steps) < 1.3, (min(steps), max(steps))                  # even: 1 m each
    assert m(s[-1], (46 + (99 * 6 + 6) / k, -66)) < 2.5                                     # and where we really are
    stop = drive(real[:50] + [(real[50][0], -66, 0, 0)] * 25)
    assert m(stop[-1], (real[50][0], -66)) < 0.3 and max(x[0] for x in stop) < real[50][0] + 8 / k
    bend = drive([(46 + i * 4 / k, -66, 20, 0) for i in range(30)] + [(46 + 120 / k, -66 + i * 4 / (k * .695), 20, 90) for i in range(30)])
    assert abs(bend[-1][2] - 90) < 1 and all(-0.1 <= x[2] <= 90.5 for x in bend)            # the map turns, not too far
    assert m(drive([(46, -66, 30, 0), (46.01, -66, 30, 0)])[-1], (46.01 + 6 / k, -66)) < 3  # far off: there at once
    print("glide tests: all passed")
