"""The brightness that follows the light: the curve, learning, and that it neither flickers nor goes dark by day."""
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from auto_light import EVERY, LEAST, LUX, START, Follower, between, learn  # noqa: E402


class Room:
    def __init__(self, bright=50, points=None):
        self.f, self.t, self.bright, self.changes = Follower(points), 0.0, float(bright), []

    def stay(self, lux, secs):
        for _ in range(int(secs / EVERY)):
            to = self.f.look(lux() if callable(lux) else lux, self.bright, self.t)
            if to is not None:
                self.bright = float(to)
                self.changes.append((self.t, to))
            self.t += EVERY
        return self.bright


def test_curve():
    v = [between(START, 10 ** (k / 20)) for k in range(100)]
    assert v == sorted(v) and between(START, 0) == 10 and between(START, 1e6) == 100


def test_follows():
    r = Room(3)
    assert r.stay(105, 20) >= 55 and len(r.changes) == 1, r.changes                 # what went wrong: 3 % at 105 lux by day
    assert r.stay(10000, 20) > 90 and r.stay(0, 40) <= 15


def test_bridge_and_trembling():
    r = Room(100)
    r.stay(10000, 20)
    n = len(r.changes)
    r.stay(5, 8)                                                                 # under a bridge
    r.stay(10000, 20)
    assert len(r.changes) == n, r.changes
    random.seed(1)
    r = Room(60)
    r.stay(lambda: 100 * random.uniform(0.7, 1.4), 600)
    assert len(r.changes) <= 2, r.changes


def test_learns():
    r = Room(60)
    r.stay(100, 20)
    r.bright = 80.0
    r.stay(100, 20)
    assert r.bright == 80 and r.f.learned and abs(between(r.f.points, 100) - 80) < 6
    r.stay(5000, 40)
    assert abs(r.stay(100, 60) - 80) < 8                                            # remembered
    assert between(r.f.points, 0) == START[0] or between(r.f.points, 0) < 20        # the night stays dark


def test_never_dark_by_day():
    r = Room(60)
    for _ in range(20):                                                          # somebody dims it again and again in a lit room
        r.stay(100, 20)
        r.bright = 3.0
        assert r.stay(100, 60) == 3                                                # theirs, as long as the light is the same
        r.stay(5000, 40)
    assert r.stay(100, 60) >= 30 and r.stay(1000, 60) >= LEAST[LUX.index(1000)]
    p = START
    for lux in (0, 5, 80, 400, 3000, 50000) * 5:
        for want in (0, 100, 35):
            p = learn(p, lux, want)
            assert list(p) == sorted(p) and all(a <= v <= 100 for a, v in zip(LEAST, p)), p


def test_night_key():
    r = Room(60)
    r.stay(100, 20)
    r.f.pause(r.t)
    r.bright = 2.5                                                               # the night key's doing isn't learned
    r.stay(100, 30)
    assert not r.f.learned and r.bright > 50


for name, fn in list(globals().items()):
    if name.startswith("test_"):
        fn()
        print("ok ", name)
print("automatic brightness: all passed", flush=True)
