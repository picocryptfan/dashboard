"""Regression tests for navigation: each one is a bug that was really there.
Run: python3 tests/test_nav_logic.py"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import geo        # noqa: E402
import marine     # noqa: E402
import nav        # noqa: E402
import voicenav   # noqa: E402
from run_tests import run_all  # noqa: E402

LAT = 43.4
K = 1 / 111195                       # degrees of latitude per metre
KX = K / 0.72657                     # degrees of longitude per metre at 43.4 N


def p(x, y):
    """Point x metres east and y metres north of the start."""
    return (LAT + y * K, -79.25 + x * KX)


class Voice:
    def __init__(self):
        self.said = []

    def say(self, text, urgent=False):
        self.said.append(text)


def line(a, b, step=20):
    n = max(1, int(max(abs(b[0] - a[0]), abs(b[1] - a[1])) / step))
    return [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n + 1)]


def guide(xy, steps=()):
    shape = [p(*q) for q in xy]
    return voicenav.Guide({"shape": shape, "steps": list(steps)}, Voice())


def test_out_and_back_road_never_jumps_ahead():
    xy = line((0, 0), (2000, 0)) + line((2000, 0), (0, 0))[1:]
    g = guide(xy)
    last = -1
    for i, q in enumerate(xy):
        along, off = g.locate(p(q[0], q[1] + (3 if i % 2 else -3)))
        assert off < 6 and abs(along - i * 20) < 45 and along >= last - 16, (i, along, off)
        last = along


def test_long_dead_end_road():
    g = guide([(0, 0), (2000, 0), (0, 0), (0, 500)])           # three points: one long segment each way
    for x in range(0, 2001, 50):
        g.locate(p(x, 0))
    for x in range(1950, -1, -50):
        along, off = g.locate(p(x, 3))
        assert off < 20 and along >= 1980, (x, along, off)
    assert abs(along - 4000) < 20


def test_driving_back_is_off_route():
    g = guide(line((0, 0), (3000, 0)), [{"text": "Go", "i": 0}, {"text": "Turn", "i": 150}])
    for x in range(0, 1500, 25):
        g.update(p(x, 0), 14)
    along, off = 0, 0
    for x in range(1500, 1000, -25):
        along, off = g.locate(p(x, 0))
    assert off > 400 and along >= 1470, (along, off)


def test_reroutes_back_off_and_arrival_near_the_door():
    g = guide(line((0, 0), (1000, 0)), [{"text": "Go", "i": 0}, {"text": "Arrive", "i": 50}])
    real, now = time.time, [1000.0]
    voicenav.time.time = lambda: now[0]
    try:
        asked = []
        for t in range(600):
            now[0] += 1
            if g.update(p(300, 500), 10)["need_reroute"]:
                asked.append(t)
        gaps = [b - a for a, b in zip(asked, asked[1:])]
        assert len(asked) <= 6 and gaps == sorted(gaps), asked
        g = guide(line((0, 0), (1000, 0)), [{"text": "Go", "i": 0}, {"text": "Arrive", "i": 50}])
        for x in range(0, 960, 20):
            g.update(p(x, 0), 10)
        for _ in range(30):                  # parked 50 m off the road at the destination
            now[0] += 1
            assert not g.update(p(990, 50), 0)["need_reroute"]
        assert g.arrived
    finally:
        voicenav.time.time = real


def drive(route, steps, way, speed=28):
    """[(seconds, metres off)] when it wanted a new route, driving along way(second) once a second."""
    g, real, now, asked = guide(route, steps), time.time, [5000.0], []
    voicenav.time.time = lambda: now[0]
    try:
        t = 0
        while (at := way(t)) is not None:
            now[0] += 1
            o = g.update(p(*at), speed)
            if o["need_reroute"]:
                asked.append((t, round(o["off_m"])))
            t += 1
    finally:
        voicenav.time.time = real
    return asked


def test_a_new_highway_beside_the_old_road_is_no_wrong_turn():
    """The router knew only the old road, and sent us from the new highway to a side road."""
    road = line((0, 0), (12000, 0))
    steps = [{"text": "Go", "i": 0}, {"text": "Exit", "i": len(road) - 1}]
    wave = lambda x: 220 * min(1, x / 1500, max(0.0, (10000 - x) / 1500))         # noqa: E731
    assert drive(road, steps, lambda t: (28 * t, wave(28 * t)) if 28 * t < 10000 else None) == []


def test_a_missed_exit_is_still_noticed_at_once():
    road = line((0, 0), (3000, 0)) + line((3000, 0), (3000, 5000))[1:]            # the route turns off, we go straight on
    steps = [{"text": "Go", "i": 0}, {"text": "Exit", "i": 150}, {"text": "Arrive", "i": len(road) - 1}]
    first = drive(road, steps, lambda t: (28 * t, 0) if t < 200 else None)[0]
    assert 3000 / 28 < first[0] < 3000 / 28 + 14, first
    # and a wrong fork far from any turn the route knows: at the latest when it leads away
    road = line((0, 0), (15000, 0))
    steps = [{"text": "Go", "i": 0}, {"text": "Arrive", "i": len(road) - 1}]
    first = drive(road, steps, lambda t: (28 * t if t < 100 else 2800 + 24 * (t - 100), 0 if t < 100 else 14 * (t - 100)) if t < 260 else None)[0]
    assert first[0] < 100 + 62 and first[1] < 900, first
    # turning round
    first = drive(road, steps, lambda t: (28 * t if t < 100 else 2800 - 28 * (t - 100), 0) if t < 200 else None)[0]
    assert first[0] < 100 + 16, first


def trail(xy):
    return nav.TrailFollow({"name": "t", "pts": [(*p(*q), None) for q in xy]})


def test_loop_trail_starts_at_the_start():
    xy = line((0, 0), (1000, 0)) + line((1000, 0), (1000, 800))[1:] + line((1000, 800), (0, 0))[1:]
    t = trail(xy)
    s = t.update(p(2, 2))
    assert not s["done"] and s["left_km"] > 0.98 * t.km, s
    for q in xy[:-1]:
        s = t.update(p(*q))
        assert s["off_m"] < 3
    assert t.update(p(*xy[-1]))["done"]


def test_trail_walking_back_a_little():
    t = trail(line((0, 0), (3000, 0)))
    for x in range(0, 1000, 20):
        t.update(p(x, 0))
    s = t.update(p(700, 5))                   # went back for a dropped hat: still on the trail
    assert s["off_m"] < 10 and abs(s["left_km"] - 2.3) < 0.05, s
    s = t.update(p(700, 300))
    assert abs(s["off_m"] - 300) < 5 and abs((s["brg"] - 180 + 180) % 360 - 180) < 2, s


def route(xy):
    pts = [p(*q) for q in xy]
    legs = []
    for a, b in zip(pts, pts[1:]):
        km, brg = geo.dist_bearing(*a, *b)
        legs.append({"from": a, "to": b, "km": km, "brg": brg})
    return {"legs": legs}


def test_marine_legs_only_go_forward():
    r = route([(0, 0), (5000, 0), (5000, 200), (0, 200)])     # out, and back 200 m to the north
    for x in range(0, 4900, 100):
        i, brg, _, rest = marine.progress(r, p(x, 120))        # drifted closer to the return leg
        assert i == 0 and 85 < brg < 135, (x, i, brg)
    i = marine.progress(r, p(4990, 10))[0]
    assert i == 1
    i, brg, _, _ = marine.progress(r, p(4995, 190))
    assert i == 2 and 265 < brg < 275
    r = route([(0, 0), (2000, 0), (2000, 2000)])               # cut the corner 300 m short
    for q in [(0, 0), (1700, 0), (1800, 200), (2000, 400)]:
        i = marine.progress(r, p(*q))[0]
    assert i == 1
    assert marine.progress(route([(0, 0), (1000, 0), (1000, 5000)]), p(1010, 3000))[0] == 1   # joining part-way


def test_ship_reports_are_moved_up_to_now():
    me = p(0, 0)
    ship = {"lat": p(0, 5556)[0], "lon": -79.25, "sog": 10, "cog": 180, "ts": 1000}   # 3 nmi north, coming at us
    assert abs(marine.cpa(me, 0, 0, ship, 1000)[1] - 18) < 0.2
    assert abs(marine.cpa(me, 0, 0, ship, 1000 + 360)[1] - 12) < 0.2
    assert marine.cpa(me, 0, 0, ship, 1000 + 3600) is None


def test_minutes_never_read_60():
    assert "60.000" not in geo.fmt_dm(44.9999999, -80.2499999)
    assert geo.fmt_dm(44.9999999, -79.75).startswith("45°00.000'N")


def test_mob_uses_the_last_real_position():
    class App:
        me = (10, 10)                       # what the simulator shows
    n = nav.Nav.__new__(nav.Nav)
    n.app, n.waypoints, n.last_fix, n.save_waypoints = App, [], None, lambda: None
    nav.play = lambda *a: None
    assert n.man_overboard() is None
    n.last_fix = (43.9, -79.75, time.time() - 60)
    assert n.man_overboard()["lat"] == 43.9 and 59 < n.mob["fix_age"] < 62


if __name__ == "__main__":
    run_all(globals(), "navigation")
