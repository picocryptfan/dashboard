"""Road matching, bridging gaps, standing still, compass learning, and the check between two receivers, all with made-up drives.
Run: python3 tests/test_motion.py"""
import math
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import engine  # noqa: E402
import motion  # noqa: E402
import roadsnap  # noqa: E402
from geo import destination, dist_bearing  # noqa: E402

LAT, LON = 43.7, -79.55


def m(a, b):
    return dist_bearing(*a[:2], *b[:2])[0] * 1000


def drive(rates, speed=22.0, hz=5, course=40.0):
    """True positions along a drive: [(t, lat, lon, course, degrees turned)]. rates: [(seconds, degrees a second)]"""
    out, p, t, turned = [], (LAT, LON), 0.0, 0.0
    for secs, rate in rates:
        for _ in range(int(secs * hz)):
            out.append((t, *p, course, turned))
            course = (course + rate / hz) % 360
            turned += rate / hz
            p = destination(*p, course, speed / hz / 1000)[:2]
            t += 1 / hz
    return out


def test_bridge():
    random.seed(1)
    lesson = [(20, 0), (9, 10), (15, 0), (9, -10), (10, 0), (12, 5), (20, 0)]
    for sign, drift in ((1, 0.2), (-1, -0.3)):
        b = motion.Bridge()
        way = drive(lesson + [(5, 0), (15, 3), (25, 0)])
        gap = sum(s for s, _ in lesson) + 5
        errs, plain, straight = [], [], motion.Bridge()
        for t, lat, lon, c, turned in way:
            yaw = sign * turned + drift * t + random.gauss(0, 0.2)          # wrong way round, drifting, noisy
            if t < gap:
                assert b.estimate(t, yaw) is None
                b.fix(t, lat + random.gauss(0, 2) / 111_320, lon, 22 + random.gauss(0, 0.2), (c + random.gauss(0, 0.6)) % 360, 5, yaw)
                straight.fix(t, lat, lon, 22, c, 5, 0)
                continue
            for br, y, e in ((b, yaw, errs), (straight, 0, plain)):
                est = br.estimate(t, y)
                if est:
                    e.append((m(est, (lat, lon)), est[3]))
        k = b.gain_drift
        assert k and abs(k[0] - sign) < 0.1, k
        assert errs[-1][0] < 60 and all(e < max(u, 25) for e, u in errs), (errs[-1], max(errs))
        assert plain[-1][0] > 4 * errs[-1][0], ("without the gyroscope", plain[-1], errs[-1])
    assert b.estimate(gap + 70, 0) is None, "after a minute it would be a guess"
    b = motion.Bridge()
    b.fix(0, LAT, LON, 1.0, 10, 5, 0)
    assert b.estimate(5, 0) is None, "not when walking"


def test_still():
    random.seed(2)
    s = motion.Still()
    raw, shown = [], []
    for i in range(300):
        p = LAT + random.gauss(0, 4) / 111_320, LON + random.gauss(0, 4) / 76_900
        q = s.place(*p, 6, 0.1, i / 2)
        if i > 60:
            raw.append(m(p, (LAT, LON)))
            shown.append(m(q, (LAT, LON)))
    assert max(shown) < 2 < max(raw), (max(shown), max(raw))
    assert s.place(LAT, LON, 6, 0.1, 0) is None and s.place(LAT, LON, 6, 3, 99) is None
    for i in range(40):                             # the sensors sleep, but the GPS says we are 60 m away
        q = s.place(LAT + 60 / 111_320, LON, 6, 0.1, 99)
    assert m(q, (LAT + 60 / 111_320, LON)) < 5


def test_compass():
    random.seed(3)
    true = lambda h: 12 + 18 * math.sin(math.radians(h)) - 9 * math.cos(math.radians(h)) + 3 * math.sin(math.radians(2 * h))  # noqa: E731
    d = motion.Deviation()
    assert d.correction(10) is None
    for _ in range(40):                             # only one road, one direction
        d.learn((90 + random.gauss(0, 2)) % 360, (90 + true(90) + random.gauss(0, 2)) % 360)
    assert abs(d.correction(90) - true(90)) < 2
    for h in (0, 45, 130, 180, 225, 270, 315):
        for _ in range(25):
            x = (h + random.gauss(0, 4)) % 360
            d.learn(x, (x + true(x) + random.gauss(0, 2)) % 360)
    worst = max(abs(d.correction(h) - true(h)) for h in range(0, 360, 10))
    assert worst < 4 and d.headings() == 8, worst
    again = motion.Deviation(d.bins)
    assert abs(again.correction(200) - d.correction(200)) < 0.01
    assert motion.Deviation({"broken": 1}).correction(5) is None
    for _ in range(80):                             # now it is mounted the other way up
        d.learn(100, 300)
    assert abs(d.correction(100) + 160) < 3, d.correction(100)
    # near north the numbers jump from 359 to 0
    d = motion.Deviation()
    for _ in range(60):
        d.learn(random.gauss(0, 5) % 360, random.gauss(175, 5) % 360)
    assert abs(abs(d.correction(0)) - 175) < 4


def test_sensor_maths():
    s = motion.Motion()
    for i in range(400):                            # lying tilted by 30 degrees, turning at 10 degrees a second
        g = [9.81 * math.sin(math.radians(30)), 0, 9.81 * math.cos(math.radians(30))]
        w = math.radians(10)
        s.sample(i / 10, 0.1, [a + random.gauss(0, 0.02) for a in g], [w * math.sin(math.radians(30)), 0, w * math.cos(math.radians(30))])
    assert abs(s.yaw - 400) < 5 and not s.quiet_since, s.yaw
    for i in range(400, 450):
        s.sample(i / 10, 0.1, [a + random.gauss(0, 0.02) for a in g], [0, 0, 0])
    assert s.quiet_since
    s.sample(45, 0.1, [g[0] + 3, 1, g[2]], [0, 0, 0])
    assert not s.quiet_since


ROAD = [(LAT, LON + i * 0.0005) for i in range(30)]         # due east, a point every 38 m


def answer(points, off=0.0, **edge):
    return {"matched_points": [{"type": "matched", "edge_index": 0}] * len(points), "shape": "x",
            "edges": [{"names": ["Test Road"], "speed_limit": 80, **edge}]}


def test_road():
    real = roadsnap.feeds.decode_polyline6
    roadsnap.feeds.decode_polyline6 = lambda s: ROAD[:10]
    try:
        r = roadsnap.RoadMatcher(answer)
        for i in range(12):
            r.add(i, LAT + 7 / 111_320, LON + i * 0.0003, 8, 90)
            r.step()
        assert r.road and r.road["name"] == "Test Road" and r.road["limit"] == 80 and not r.road["tunnel"]
        p = r.place(11.5, LAT + 8 / 111_320, LON + 0.0034, 23, 90)
        assert m(p, (LAT, LON + 0.0034)) < 0.5, "on the road"
        p = r.place(12, LAT + 8 / 111_320, LON + 0.0052, 23, 90)
        assert p and m(p, (LAT, LON + 0.0052)) < 0.5, "a little beyond what was matched"
        assert r.place(12, LAT + 60 / 111_320, LON + 0.003, 23, 90) is None, "too far off: the real position"
        assert r.place(12, LAT, LON + 0.003, 23, 180) is None, "driving across it"
        assert r.place(20, LAT, LON + 0.003, 23, 90) is None, "too old"
        for i in range(12, 24):                     # turns off into a field
            r.add(i, LAT + (i - 11) * 25 / 111_320, LON + 0.0036, 8, 0)
            r.step()
        assert r.road is None
    finally:
        roadsnap.feeds.decode_polyline6 = real


def test_receivers_compared():
    g = engine.GPS(None)
    tpv = lambda d, lat: {"class": "TPV", "device": d, "mode": 3, "lat": lat, "lon": LON, "eph": 5}  # noqa: E731
    a = tpv("a", LAT)
    assert g.ours(a, 0) and "other" not in a
    assert not g.ours(tpv("b", LAT + 0.01), 0.5)
    a = tpv("a", LAT)
    assert g.ours(a, 1) and a["other"][0] == LAT + 0.01
    a = tpv("a", LAT)
    assert g.ours(a, 9) and "other" not in a, "the other one is silent now"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("motion tests: all passed")
