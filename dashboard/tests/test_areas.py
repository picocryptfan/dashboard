"""Area alerts, the path behind us, position sharing and the rule for two receivers. Changes no real data.
Run: python3 tests/test_areas.py"""
import math
import os
import random
import socket
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import anchor_watch  # noqa: E402
import areas  # noqa: E402
import engine  # noqa: E402
import geo  # noqa: E402
import gpsshare  # noqa: E402
import nav  # noqa: E402
import pathlog  # noqa: E402

LAT, LON = 43.9, -79.75
DIR = tempfile.mkdtemp()
N, E = 1 / 111_320, 1 / (111_320 * math.cos(math.radians(LAT)))      # degrees per metre


def at(north, east):
    return LAT + north * N, LON + east * E


def new():
    return areas.Areas(os.path.join(DIR, f"{random.random()}.json"))


def walk(w, way, speed=1.4, hz=1, noise=0.0, t=0.0):
    """Along points given in metres north and east; returns [(name, what)]."""
    out = []
    for (n0, e0), (n1, e1) in zip(way, way[1:]):
        steps = max(1, int(math.hypot(n1 - n0, e1 - e0) / speed * hz))
        for i in range(steps + 1):
            f = i / steps
            t += 1 / hz
            p = at(n0 + (n1 - n0) * f + random.gauss(0, noise), e0 + (e1 - e0) * f + random.gauss(0, noise))
            out += [(a["name"], what) for a, what in w.update(t, *p, 5)]
    return out


def test_where():
    c = {"kind": "circle", "pts": [at(0, 0)], "radius_m": 100}
    inside, d = areas.where(c, *at(0, 60))
    assert inside and abs(d - 40) < 0.5
    ell = {"kind": "shape", "pts": [at(0, 0), at(300, 0), at(300, 100), at(100, 100), at(100, 300), at(0, 300)]}    # an L
    for p, want in (((50, 50), True), ((250, 50), True), ((50, 250), True), ((200, 200), False), ((-10, 50), False), ((50, 310), False)):
        assert areas.where(ell, *at(*p))[0] == want, p
    assert abs(areas.where(ell, *at(200, 200))[1] - 100) < 0.5
    line = {"kind": "line", "pts": [at(0, 0), at(0, 100)]}
    assert abs(areas.where(line, *at(30, 50))[1] - 30) < 0.5 and abs(areas.where(line, *at(0, 140))[1] - 40) < 0.5


def test_circle():
    random.seed(3)
    for speed, hz in ((1.4, 1), (28, 1), (28, 5)):
        w = new()
        w.add("circle", [at(0, 0)], "in", 100, "enter")
        w.add("circle", [at(0, 0)], "out", 100, "leave")
        w.add("circle", [at(0, 0)], "both", 100, "both")
        got = walk(w, [(-400, 0), (400, 0)], speed, hz, 2)
        assert got == [("in", "enter"), ("both", "enter"), ("out", "leave"), ("both", "leave")], (speed, hz, got)
    w = new()                                       # standing on the edge for ten minutes
    w.add("circle", [at(0, 0)], "x", 100, "both")
    got = []
    walk(w, [(0, 0), (0, 100)])
    for t in range(600):
        got += w.update(1000 + t, *at(random.gauss(0, 3), 100 + random.gauss(0, 3)), 8)
    assert len(got) <= 1, got


def test_odd_shape_and_line():
    random.seed(4)
    w = new()
    w.add("shape", [at(0, 0), at(300, 0), at(300, 100), at(100, 100), at(100, 300), at(0, 300)], "ell", when="both")
    # through the lower arm, into the hollow of the L (outside), then into the upper arm
    assert walk(w, [(-100, 200), (250, 200), (250, 50)], 5, 1, 1) == [("ell", "enter"), ("ell", "leave"), ("ell", "enter")]
    w = new()
    w.add("line", [at(0, 0), at(50, 100), at(0, 200)], "bent")
    assert walk(w, [(-200, 100), (200, 100)], 20, 1, 1) == [("bent", "cross")], "over the corner"
    assert walk(w, [(200, 100), (-200, 40)], 20, 5, 1, 100) == [("bent", "cross")], "and back"
    assert walk(w, [(-200, 100), (-200, 400), (200, 400), (200, 100)], 20, 1, 0, 300) == [], "around its end is not across"
    assert walk(w, [(200, 100), (60, 100), (200, 100)], 5, 1, 1, 600) == [], "close, but not across"
    # a gap without GPS: still noticed
    assert w.update(2000, *at(200, 100), 5) == [] and w.update(2300, *at(-200, 100), 5)[0][1] == "cross"


def test_kept_and_switched():
    w = new()
    a = w.add("circle", [at(0, 0)], "Parked here", 60, "leave", inside=True, parked=True)
    again = areas.Areas(w.path)                     # the dashboard was closed, the truck was moved
    got = again.update(0, *at(500, 0), 5) + again.update(2, *at(500, 0), 5)
    assert [x[1] for x in got] == ["leave"], got
    w.turn(a, False)
    assert w.update(0, *at(500, 0), 5) == [] and "off" in areas.describe(a)
    w.turn(a, True)
    assert w.update(1, *at(500, 0), 5) + w.update(3, *at(500, 0), 5) == [], "no alert for what happened while it was off"
    w.remove(a)
    assert areas.Areas(w.path).items == []


def test_grid_square():
    g = areas.GridWatch(geo.to_grid, 6)
    s, _, n, e = geo.from_grid("FN25dk")
    mid = (s + n) / 2
    assert g.update(mid, e - 0.01) is None
    random.seed(5)
    got = [g.update(mid, e + random.gauss(0, 0.0001)) for _ in range(200)]
    assert not any(got), "no chatter on the edge"
    assert g.update(mid, e + 0.01) == "FN25ek" and g.update(mid, e + 0.011) is None and g.update(mid, e - 0.01) == "FN25dk"


def test_path():
    f = os.path.join(DIR, "p.db")
    p = pathlog.Trace(f)
    now = time.time() - 7 * 3600
    for i in range(50):                             # yesterday's stop, then a long break
        p.add(*at(i * 20 - 5000, 0), 5, 4, now + i * 10)
    now += 5 * 3600
    kept = sum(p.add(*at(i * 5, 0), 5, 4, now + i) for i in range(400))
    assert 130 <= kept <= 200, kept                 # a point every 10 to 15 m
    assert sum(p.add(*at(1995 + random.gauss(0, 2), 0), 5, 8, now + 500 + i) for i in range(500)) <= 2, "standing still"
    p.flush()
    q = pathlog.Trace(f)
    assert len(q.recent) == len(p.recent) and len(q.lines()) == 2, (len(q.recent), len(q.lines()))
    t = q.trip()
    assert abs(t["pts"][0][0] - LAT) < 0.0003, "only since the long stop"
    back = nav.TrailFollow(t, reverse=True)
    st = back.update(at(1000, 30))
    assert abs(st["left_km"] - 1) < 0.05 and abs(st["off_m"] - 30) < 2, st
    q.erase()
    assert pathlog.Trace(f).recent == [] and q.trip() is None


def test_sharing():
    g = socket.create_server(("127.0.0.1", 0))

    def gpsd():
        while True:
            c, _ = g.accept()
            assert b'"nmea":true' in c.recv(200)
            try:
                for _ in range(50):
                    c.sendall(b'{"class":"VERSION"}\r\n$GPRMC,1*00\r\n')
                    time.sleep(0.05)
            except OSError:
                pass
    threading.Thread(target=gpsd, daemon=True).start()
    gpsshare.GPSD = g.getsockname()
    s = socket.create_server(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    sh = gpsshare.Share(port, open_firewall=False)
    sh.start()
    assert not sh.error
    c = socket.create_connection(("127.0.0.1", port), 3)
    r = c.makefile("rb")
    assert [r.readline() for _ in range(3)] == [b"$GPRMC,1*00\r\n"] * 3, "only position sentences"
    assert len(sh.clients) == 1
    sh.stop()
    c.settimeout(3)
    assert c.recv(100000) is not None
    try:
        socket.create_connection(("127.0.0.1", port), 1)
        raise AssertionError("still open after switching off")
    except OSError:
        pass


def test_two_receivers():
    g = engine.GPS(None)
    tpv = lambda d, mode=3: {"class": "TPV", "device": d, "mode": mode, "lat": 1, "lon": 1}  # noqa: E731
    assert g.ours(tpv("a"), 0) and not g.ours(tpv("b"), 1) and g.ours(tpv("a"), 4)
    assert not g.ours(tpv("b"), 8) and g.ours(tpv("b"), 9.5) and not g.ours(tpv("a"), 10), "the other takes over"
    w = anchor_watch.GPS()
    for now, dev, lat in ((0, "a", 1.0), (1, "b", 2.0), (2, "a", 1.0)):
        w.feed({**tpv(dev), "lat": lat, "time": str(now)}, now)
        assert w.fix[1] == 1.0
    w.feed({**tpv("b"), "lat": 2.0, "time": "9"}, 9)
    assert w.fix[1] == 2.0


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("area tests: all passed")
