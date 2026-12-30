"""Single rocks and wrecks of the charts: reading what the server says, keeping it, and boat routes that stay off them. Everything made up."""
import json
import math
import os
import socket
import sqlite3
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np      # noqa: E402

import govpace          # noqa: E402
import marine           # noqa: E402
import rocks            # noqa: E402
import units            # noqa: E402
from run_tests import run_all           # noqa: E402
from test_marine_route import KX, LAT, LON, Sea, along, go, ll         # noqa: E402

DIR = tempfile.mkdtemp()
govpace.FILE = f"{DIR}/pace.json"
asked, answer = [], []


class Server(BaseHTTPRequestHandler):
    def do_GET(self):
        q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        asked.append((json.loads(q["geometry"]), q["imageDisplay"], q["layers"], self.headers["User-Agent"]))
        what = answer["american" in self.path]
        data = what if isinstance(what, bytes) else json.dumps({"results": what}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
threading.Thread(target=server.serve_forever, daemon=True).start()
rocks.URL, rocks.NOAA = (f"http://127.0.0.1:{server.server_port}/{k}" for k in ("identify", "american"))
real_whose, rocks.whose = rocks.whose, lambda *_a, **_k: ["CA"]            # the made-up sea lies on the border: only Canadian, unless a test wants both


def fresh(what=()):
    """A new empty store, and what the server says from now on."""
    rocks.FILE = tempfile.mktemp(suffix=".db", dir=DIR)
    asked.clear()
    answer[:] = [what if isinstance(what, bytes) else list(what)]
    with open(govpace.FILE, "w") as f:
        json.dump({"gap": 0, "next": 0, "closed": 0, "changed": 0}, f)


count = iter(range(1, 10 ** 6))


def thing(x, y, kind="UWTROC", scale=10_000, **a):
    la, lo = ll(x, y)
    return {"attributes": {"objectType": kind, "rcid": str(next(count)), "cellName": f"CA{scale}.000", "compilationScale": str(scale), **a}, "geometry": {"x": lo, "y": la}}


def chart(x0, y0, x1, y1, scale):
    """The area a chart covers."""
    ring = [ll(*p)[::-1] for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0))]
    return {"attributes": {"objectType": "M_COVR", "CATCOV": "coverage available", "compilationScale": str(scale)}, "geometry": {"rings": [ring]}}


ALL = chart(-60_000, -60_000, 60_000, 60_000, 20_000)
BOX = (LAT - 0.1, LON - 0.1, LAT + 0.1, LON + 0.1)


def test_what_a_thing_means():
    def r(kind="UWTROC", **a):
        return rocks.read(thing(0, 0, kind, **a))
    assert r(VALSOU="1.7", WATLEV="always under water/submerged")["depth"] == 1.7 and r(VALSOU="-.1", WATLEV="covers and uncovers")["depth"] == -0.1
    assert r(VALSOU="", WATLEV="covers and uncovers")["depth"] == 0 == r(WATLEV="awash")["depth"] and r(WATLEV="always dry", HEIGHT="2")["depth"] == -2
    assert r(WATLEV="always under water/submerged")["depth"] is None and r()["depth"] is None                  # not known: a danger
    assert r("WRECKS", CATWRK="non-dangerous wreck") is None and r("WRECKS", CATWRK="dangerous wreck")["depth"] is None
    assert r("WRECKS", CATWRK="non-dangerous wreck", VALSOU="4")["depth"] == 4 and r("OBSTRN", VALSOU="45") is None
    assert r("SBDARE") is None and rocks.read({"attributes": {"objectType": "UWTROC"}, "geometry": {}}) is None and rocks.read({}) is None
    ring = {"attributes": {"objectType": "OBSTRN", "CATOBS": "foul ground"}, "geometry": {"rings": [[[LON, LAT], [LON + .001, LAT], [LON, LAT + .001], [LON, LAT]]]}}
    assert rocks.read(ring)["area"] and len(rocks.read(ring)["pts"]) == 4
    for name, a, want in (("UWTROC", {}, "Rock"), ("UWTROC", {"OBJNAM": "Test Rock"}, "Test Rock"), ("WRECKS", {"OBJNAM": "JANE ROE"}, "Wreck Jane Roe"),
                          ("OBSTRN", {"CATOBS": "crib"}, "Obstruction (crib)"), ("OBSTRN", {"CATOBS": "Unknown"}, "Obstruction")):
        x = r(name, VALSOU="1", **a)
        assert rocks.title({**x, "rock": x["kind"]}) == want, want


def test_the_same_rock_on_two_charts():
    def left(*things):
        return [(r["scale"], r["depth"]) for r in rocks.once([rocks.read(t) for t in things])]
    good, beside = thing(0, 0, VALSOU="1"), thing(40, 30, scale=90_000, VALSOU="1.2")
    assert left(beside, good) == [(10_000, 1.0)]
    assert left(good, thing(40, 30, scale=90_000, VALSOU="0.2")) == [(10_000, 1.0), (90_000, 0.2)]              # shallower: both stay
    assert left(good, thing(200, 0, scale=90_000, VALSOU="1")) == [(10_000, 1.0), (90_000, 1.0)]
    assert left(good, thing(15, 0, VALSOU="1")) == [(10_000, 1.0)] * 2                                          # two rocks on one chart are two


def test_asked_kept_and_found():
    fresh([ALL, thing(0, 0, VALSOU="1.5"), thing(500, 0, VALSOU="9"), thing(900, 0)])
    keys = rocks.tiles(*BOX)
    assert rocks.near(*BOX) == [] and not rocks.saved(keys) and not rocks.how_good(LAT, np.array([LON])).any()
    assert rocks.get(keys) and len(asked) == 1 and not rocks.get(keys) and len(asked) == 1 and rocks.saved(keys) == set(keys)
    g, size, layers, agent = asked[0]
    assert g["xmin"] < BOX[1] and g["ymax"] > BOX[2] and layers == "all:3" and "@" not in agent
    w, h, _dpi = map(int, size.split(","))
    assert abs(w - (g["xmax"] - g["xmin"]) * KX) < 0.01 * w and abs(h - (g["ymax"] - g["ymin"]) * 110_570) < 0.01 * h         # 1 m a dot: every chart
    assert len(rocks.near(*BOX)) == 3 and {r["depth"] for r in rocks.near(*BOX, 5)} == {1.5, None} and not rocks.near(0, 0, 1, 1)
    r = rocks.near(*BOX, 5)[0]
    assert (r["kind"], r["source"], r["keep_m"], r["core_m"]) == ("rock", "chart", rocks.KEEP_M, rocks.CORE_M)
    answer[0] = [ALL, thing(0, 0, VALSOU="1.5")]                    # a year later one is gone
    with sqlite3.connect(rocks.FILE) as db:
        db.execute("UPDATE tiles SET at = ?", (time.time() - rocks.OLD - 5,))
    assert rocks.get(keys) and len(asked) == 2 and len(rocks.near(*BOX)) == 1


def test_no_proper_answer():
    """Nothing is kept then, and nothing counts as known."""
    for wrong in (b"", b"<html>busy</html>", b'{"error": {"code": 500}}', b'{"results": null}'):
        fresh(wrong)
        assert not rocks.get(rocks.tiles(*BOX)) and len(asked) == 1 and not rocks.how_good(LAT, np.array([LON])).any() and not rocks.near(*BOX), wrong
    fresh([ALL])
    with open(govpace.FILE, "w") as f:
        json.dump({"gap": 0, "next": 0, "closed": time.time() + 60, "changed": 0}, f)
    assert not rocks.get(rocks.tiles(*BOX)) and not asked          # shut out: not even tried


def test_a_silent_server():
    """Somebody is waiting for a route: a server that can't be reached is noticed once, in no time, and then left alone."""
    fresh([ALL])
    with socket.socket() as s:                  # a port where nobody listens any more
        s.bind(("127.0.0.1", 0))
        nobody = f"http://127.0.0.1:{s.getsockname()[1]}/identify"
    old, rocks.URL, on, looks = rocks.URL, nobody, govpace.online, []
    real = socket.create_connection
    try:
        govpace._reached.clear()
        govpace.online = lambda: True
        socket.create_connection = lambda at, **k: looks.append(at) or real(at, **k)
        t = time.monotonic()
        assert not rocks.get(rocks.tiles(*BOX)) and govpace.closed() and len(looks) == 1
        assert not rocks.get(rocks.tiles(*BOX)) and len(looks) == 1 and time.monotonic() - t < 2, "the pause holds"
        fresh([ALL])
        rocks.URL = old
        assert govpace.there(rocks.URL) and govpace.there(rocks.URL) and len(looks) == 2, "one look is enough for a while"
    finally:
        rocks.URL, govpace.online, socket.create_connection = old, on, real


def test_american_charts():
    """The other server writes the names of its facts out; each knows its own waters, and one's answer doesn't push out the other's."""
    names = {v: k for k, v in rocks.SHORT.items()}
    def american(x):
        return {**x, "attributes": {names.get(k, k): v for k, v in {**x["attributes"], "cellName": "US5TST01.000"}.items()}}
    fresh([ALL, thing(0, 300, VALSOU="1.5")])
    rocks.whose = lambda *_a, **_k: ["CA", "US"]
    try:
        answer.append([american(chart(-40_000, -40_000, 40_000, 40_000, 10_000)), american(thing(900, 300, "WRECKS", VALSOU="", WATLEV="covers and uncovers", OBJNAM="JANE ROE")),
                       american(thing(1500, 300, "WRECKS", CATWRK="non-dangerous wreck"))])
        assert rocks.get(rocks.tiles(*BOX)) and len(asked) == 2 and not rocks.get(rocks.tiles(*BOX)) and len(asked) == 2, asked
        got = sorted((r["name"], r["depth"]) for r in rocks.near(*BOX))
        assert got == [("", 1.5), ("JANE ROE", 0.0)], got
        assert rocks.how_good(LAT, np.array([LON]), "US")[0] == rocks.GOOD and rocks.saved(rocks.tiles(*BOX), who="US") == set(rocks.tiles(*BOX))
    finally:
        rocks.whose = lambda *_a, **_k: ["CA"]
    assert real_whose(43.6, -79.5, 43.7, -79.3) == ["CA", "US"] and real_whose(49.3, -123.3, 49.35, -123.1) == ["CA", "US"]
    assert real_whose(45.3, -80.6, 45.4, -80.5)[0] == "CA" and real_whose(40.6, -74.1, 40.7, -74.0) == ["US"] and real_whose(52, 4, 52.1, 4.1) == []


def test_how_good_the_charts_are():
    fresh([chart(-40_000, -40_000, 40_000, 40_000, 200_000), chart(-8000, -8000, 0, 8000, 90_000), chart(-3000, -8000, 0, 8000, 10_000)])
    rocks.get(rocks.tiles(LAT - 0.1, LON - 0.2, LAT + 0.1, LON + 0.2))
    x = np.array([-60_000, -12_000, -6000, -1500, 6000])
    assert rocks.how_good(LAT, LON + x / KX).tolist() == [rocks.NONE, rocks.ROUGH, rocks.FAIR, rocks.GOOD, rocks.ROUGH]


def test_long_ways_in_blocks():
    fresh([ALL])
    way = [ll(0, 0), ll(150_000, 40_000)]
    assert rocks.get(rocks.beside(way)) and 2 < len(asked) <= 8
    assert all(k in rocks.saved(rocks.beside(way)) for k in rocks.tiles(*[*ll(75_000, 20_000)] * 2))
    asked.clear()
    assert not marine.get_rocks(*way) and not asked                 # the whole box around it is too large for one question


def test_a_route_stays_off_them():
    sea = Sea(lambda x, y: x > 1e9, lambda x, y: np.ones(np.shape(x)))
    a, b = (-4000, 0), (4000, 0)

    def least(r, x, y):
        p = along(r)
        return np.hypot(p[:, 0] - x, p[:, 1] - y).min()
    fresh([ALL, thing(0, 10, VALSOU="1")])
    r = go(sea, a, b)
    assert "aren't known" in r["note"] and least(r, 0, 10) < 30 and r["rocks"] == []       # nothing saved yet: says so
    assert marine.get_rocks(ll(*a), ll(*b))
    for need, off in ((3, True), (0.9, False), (None, True)):       # a boat that needs less than 1 m passes over it
        r = go(sea, a, b, need=need)
        assert (least(r, 0, 10) > 45) == off and r["rocks"] == [] and "known" not in r["note"], (need, least(r, 0, 10), r["note"])
    # a bar of rocks right across a channel 400 m wide, with a gap of 60 m: through the gap, and it says so
    channel = Sea(lambda x, y: abs(y) > 200, lambda x, y: np.ones(np.shape(x)))
    fresh([ALL, *[thing(0, y, VALSOU="-0.5") for y in range(-200, 201, 20) if not 0 < y < 61]])
    marine.get_rocks(ll(*a), ll(*b))
    r = go(channel, a, b, need=2)
    found = r["rocks"]
    assert least(r, 0, 30) < 15 and found and all(m > 12 for _r, m, _km in found) and abs(found[0][2] - 4) < 0.1, (least(r, 0, 30), [(m, km) for _r, m, km in found])
    assert any("close to a rock or wreck" in s["text"] for s in r["steps"])
    # and none at all: over the bar, with the warning
    fresh([ALL, *[thing(0, y, VALSOU="-0.5") for y in range(-200, 201, 20)]])
    marine.get_rocks(ll(*a), ll(*b))
    assert go(channel, a, b, need=2)["rocks"][0][1] < 11


def test_a_route_of_ones_own():
    sea = Sea(lambda x, y: x > 1e9, lambda x, y: np.ones(np.shape(x)))
    fresh([ALL, thing(2000, 20, VALSOU="1")])
    rocks.get(rocks.tiles(*BOX))
    way = [ll(-3000, 500), ll(0, 0), ll(4000, 0)]
    r = marine.planned(way, 0, True, sea, 3)
    assert [round(m) for _r, m, _km in r["rocks"]] == [20] and ["close to a rock" in s["text"] for s in r["steps"]] == [False, True]
    assert not marine.planned(way, 0, True, sea, 0.9)["rocks"] and not marine.planned(way, 0, False, sea, 3)["rocks"]


def test_foul_ground():
    """An area: a route goes around all of it; one that starts in it says so."""
    sea = Sea(lambda x, y: x > 1e9, lambda x, y: np.ones(np.shape(x)))
    ring = [ll(*p)[::-1] for p in ((-300, -300), (300, -300), (300, 300), (-300, 300), (-300, -300))]
    fresh([ALL, {"attributes": {"objectType": "OBSTRN", "CATOBS": "foul area", "rcid": "1", "compilationScale": "20000"}, "geometry": {"rings": [ring]}}])
    marine.get_rocks(ll(-4000, 0), ll(4000, 0))
    p = along(go(sea, (-4000, 0), (4000, 0), need=3))
    assert np.hypot(np.maximum(abs(p[:, 0]) - 300, 0), np.maximum(abs(p[:, 1]) - 300, 0)).min() > 40
    r = go(sea, (0, 0), (100, 50), need=3)
    assert r["rocks"] and r["rocks"][0][1] == 0, r["rocks"]


def test_lookout():
    """Going north at 7 knots: what lies ahead is told once, what lies beside, behind or deep enough is not."""
    fresh([ALL, thing(5, 300, VALSOU="1"), thing(150, 300, VALSOU="1"), thing(0, -200, VALSOU="1"), thing(0, 350, VALSOU="6"), thing(-10, 2000)])
    rocks.get(rocks.tiles(*BOX))
    eye = rocks.Lookout()
    assert not eye.ahead(0, *ll(0, 0), 13, None, 3) and not eye.ahead(0, *ll(0, 0), 1, 0, 3) and not eye.ahead(0, *ll(0, 0), None, 0, 3)          # no course, or lying still
    told = []
    for t in range(1, 700):                                         # 3.6 m/s
        for r, d in eye.ahead(t, *ll(3 * math.sin(t), 3.6 * t), 13, 3 * math.sin(t / 7), 3):
            told.append((t, r["depth"], round(d)))
    assert [x[1] for x in told] == [1.0, None], told
    assert told[0][2] > 250 and 380 < told[1][2] < 450, told        # two minutes ahead
    assert len(eye.ahead(5000, *ll(0, 0), 13, 0, 3)) == 1, "a new trip"
    assert len(eye.ahead(5000 + 700, *ll(0, 0), 13, 0, 7)) == 2, "a boat that needs more"


def test_among_many():
    """A coast full of rocks: not a word at every one of them, but the one right ahead always counts."""
    rng = np.random.default_rng(5)
    fresh([ALL, *[thing(x, y, VALSOU="0.5") for x, y in rng.uniform((-400, 0), (400, 4000), (300, 2))]])
    rocks.get(rocks.tiles(*BOX))
    eye, told = rocks.Lookout(), []
    for t in range(1000):
        got = eye.ahead(t, *ll(0, 3.6 * t), 13, 0, 3)
        if got:
            told.append((t, got[0][1]))
    assert 5 < len(told) < 60 and all(b[0] - a[0] >= rocks.Lookout.QUIET_S or b[1] <= 100 for a, b in zip(told, told[1:])), told


def test_words():
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from page_hazards import HazardPage
    for u, off, deep in (("ft", "82 ft", "3.3 ft (1 m) deep"), ("m", "25 m", "1 m deep")):
        units.use({"units": {"height": u}})
        r = {**rocks.read(thing(0, 0, VALSOU="1")), "rock": "Rock"}
        one = HazardPage.rock_words([(r, 25.0, 3.704)])
        assert "Close to a danger on the chart" in one and f"Rock, {off} from the route at 2.0 nmi, {deep}" in one, one
        many = HazardPage.rock_words([({**r, "depth": -0.7}, 25.0, 3.704)] * 3)
        assert "Close to 3 rocks or wrecks" in many and "out of the water" in many, many
        assert "depth not known" in HazardPage.rock_words([({**r, "depth": None}, 25.0, 3.704)]) and "awash" in HazardPage.rock_words([({**r, "depth": 0}, 25.0, 3.704)])
    units.use({})


def test_many_are_quick():
    rng = np.random.default_rng(3)
    fresh([ALL, *[thing(x, y, VALSOU="1") for x, y in rng.uniform(-7500, 7500, (4000, 2))]])
    rocks.get(rocks.tiles(*BOX))
    t = time.time()
    got = rocks.near(*BOX, 3)
    rocks.close(got, [ll(x, 300 * math.sin(x)) for x in range(-9000, 9000, 300)])
    assert len(got) > 3900 and time.time() - t < 1.5, time.time() - t


run_all(globals(), "rocks")
