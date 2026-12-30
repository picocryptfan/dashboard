"""Checks bridges and power lines over the water: reading them from both chart servers (made up, on this computer), what a route goes under, and routes that keep off
what is too low. Run: python3 tests/test_overhead.py"""
import json
import os
import random
import sys
import tempfile
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("TD_TOUR", tempfile.mkdtemp())
import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
import govpace  # noqa: E402
import marine  # noqa: E402
import overhead  # noqa: E402
import rocks  # noqa: E402
import units  # noqa: E402
from test_marine_route import Sea, go, ll  # noqa: E402
from run_tests import run_all  # noqa: E402

ASKED = []
govpace.turn, govpace.there = lambda *_a: ASKED.append("turn"), lambda *_a, **_k: True


def ring(x0, y0, x1, y1):
    return [ll(x0, y0), ll(x1, y0), ll(x1, y1), ll(x0, y1), ll(x0, y0)]


def thing(x0, y0, x1, y1, clear, name="", kind="Bridge", band=1, opens=False, clear_open=None):
    return {"id": f"US {x0} {y0} {x1} {y1} {band} {kind}", "kind": kind, "name": name, "opens": opens, "clear": clear, "clear_open": clear_open, "band": band, "area": True, "pts": [ring(x0, y0, x1, y1)]}


def world(*things):
    """Only these are known, in a file of their own."""
    overhead.FILE = tempfile.mkdtemp() + "/overhead.db"
    old, overhead.ask_us = overhead.ask_us, lambda *_a: list(things)
    try:
        overhead.fetch([(603, 748)], "US")
    finally:
        overhead.ask_us = old


class Server(BaseHTTPRequestHandler):
    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        ASKED.append((u.path, q))
        if u.path.endswith("/refuses/identify"):
            out = {"error": {"code": 500}}
        elif "MaritimeChartService" in u.path:
            out = {"results": [{"attributes": {"objectType": "BRIDGE", "CATBRG": "fixed bridge", "VERCLR": "12.5", "OBJNAM": "MADE UP BRIDGE", "cellName": "CA1", "rcid": "7", "compilationScale": "15000"},
                                "geometry": {"paths": [[[-79.4, 43.6], [-79.39, 43.6]]]}},
                               {"attributes": {"objectType": "SLCONS", "cellName": "CA1", "rcid": "8"}, "geometry": {"paths": [[[-79.4, 43.6], [-79.39, 43.6]]]}}]}
        elif u.path.endswith("identify"):
            names = {"enc_harbour": ("Harbor.Bridge_area", {"CATBRG": "lifting bridge", "VERCLR": "Null", "VERCCL": "2.1", "VERCOP": "41.1", "OBJNAM": "Null", "DSNM": "US5"}),
                     "enc_approach": ("Approach.Cable_Overhead_line", {"CATCBL": "power line", "VERCLR": "50.2", "VERCSA": "45", "DSNM": "US4"})}
            hit = next((v for k, v in names.items() if k in u.path), None)
            shape = {"rings": [[[-79.4, 43.6], [-79.39, 43.6], [-79.39, 43.601], [-79.4, 43.6]]]} if hit and "area" in hit[0] else {"paths": [[[-79.4, 43.61], [-79.39, 43.61]]]}
            out = {"results": [{"layerId": 1, "layerName": hit[0], "attributes": hit[1], "geometry": shape}] if hit else []}
        else:
            out = {"layers": [{"id": 5, "name": "Harbor.Bridge_area"}, {"id": 6, "name": "Harbor.Pylon_Bridge_Support_area"}, {"id": 7, "name": "Harbor.Cable_Submarine_line"},
                              {"id": 9, "name": "Harbor.Cable_Overhead_line"}]}
        body = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_a):
        pass


server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
threading.Thread(target=server.serve_forever, daemon=True).start()
HERE = f"http://127.0.0.1:{server.server_port}/"
overhead.NOAA, rocks.URL = HERE + "encdirect/", HERE + "MaritimeChartService/identify"


def test_american_lists():
    overhead._layers.clear()
    got = overhead.ask_us(43.5, -79.5, 43.7, -79.3)
    assert [(r["kind"], r["opens"], r["clear"], r["clear_open"], r["band"], r["area"]) for r in got] == [("Bridge", True, 2.1, 41.1, 1, True), ("Power line", False, 45.0, None, 2, False)], got
    asked = [q["layers"] for p, q in (a for a in ASKED if a != "turn") if p.endswith("identify") and "enc_" in p]
    assert asked == ["all:5,9"] * 3, asked                          # not the pylons and not the cables below the water
    assert got[0]["name"] == "" and got[0]["id"].startswith("US enc_harbour US5 ")


def test_canadian_box():
    ASKED.clear()
    got = overhead.ask_ca(43.59, -79.41, 43.61, -79.38)
    assert ASKED[0] == "turn" and len(got) == 1                     # in its turn, and without the piers
    assert got[0]["clear"] == 12.5 and got[0]["band"] == 1 and got[0]["id"] == "CA CA1 7" and overhead.title(got[0]) == "Made Up Bridge", got


def test_no_answer():
    keep, rocks.URL = rocks.URL, HERE + "refuses/identify"
    try:
        overhead.ask_ca(43.59, -79.41, 43.61, -79.38)
    except OSError:
        pass
    else:
        raise AssertionError("an error isn't an empty chart")
    finally:
        rocks.URL = keep
    overhead.FILE = tempfile.mkdtemp() + "/none.db"
    assert overhead.near(43, -80, 44, -79) == [] and overhead.crossed([ll(0, 0), ll(100, 0)]) == [] and overhead.walls(43, -80, 44, -79, 10) == ([], [])


def test_saved_once():
    overhead.FILE, asks = tempfile.mkdtemp() + "/overhead.db", []
    keep, overhead.ask_us, overhead.ask_ca = (overhead.ask_us, overhead.ask_ca), lambda *a: asks.append("US") or [], lambda *a: asks.append("CA") or []
    whose, rocks.whose = rocks.whose, lambda *_a: ["CA", "US"]
    try:
        assert overhead.get([(604, 748), (605, 748)], [(43.6, -79.4), (43.6001, -79.4001)]) and asks == ["US", "CA"], asks
        assert not overhead.get([(604, 748), (605, 748)], [(43.6, -79.4)]) and len(asks) == 2       # nothing there is an answer, too
        assert overhead.saved([(604, 748)], "US") and not overhead.saved([(604, 748)], "US", time.time() + overhead.OLD + 1) and not overhead.saved([(604, 748)], "CA")
    finally:
        (overhead.ask_us, overhead.ask_ca), rocks.whose = keep, whose


def test_what_fits():
    b = thing(0, 0, 1, 1, 12.0)
    assert overhead.fits(b, 10) is True and overhead.fits(b, 11.8) == "tight" and overhead.fits(b, 12.0) is False and overhead.fits({**b, "clear": None}, 3) == "unknown"
    assert overhead.fits({**b, "some": True}, 10) == "unknown" and overhead.fits({**b, "some": True}, 13) is False
    p = {**b, "kind": "Power line"}
    assert overhead.fits(p, 8) == "tight" and overhead.fits(p, 6) is True
    o = {**b, "opens": True, "clear": 2.0}
    assert overhead.fits(o, 10) == "opens" and overhead.fits({**o, "clear_open": 9.0}, 10) is False and overhead.fits(o, 1) is True


def test_what_a_route_goes_under():
    world(thing(0, -50, 20, 50, 30.0, "MAIN SPAN"), thing(0, 50, 20, 400, None), thing(-5, -400, 25, 400, 41.0, "ROUGH CHART", band=2), thing(1000, -400, 1003, 400, 20.0, kind="Power line"),
          thing(5000, -400, 5010, 400, 9.0))
    got = overhead.crossed([ll(-500, 0), ll(2000, 0)])
    assert [(r["kind"], r["clear"], r["some"]) for r in got] == [("Bridge", 30.0, False), ("Power line", 20.0, False)] and got[0]["name"] == "MAIN SPAN", got
    assert abs(got[0]["km"] - 0.51) < 0.01 and abs(got[1]["km"] - 1.5) < 0.01, got
    side = overhead.crossed([ll(-500, 200), ll(500, 200)])
    assert len(side) == 1 and side[0]["clear"] is None and side[0]["name"], side           # the better chart knows no height for this span: not the 41 m of the rough one
    known = overhead.crossed([ll(-500, 0), ll(2000, 0)], [0.5, 2.2])
    assert [round(r["km"], 1) for r in known] == [0.5, 1.5, 2.2] and known[2]["clear"] is None          # one that only the street map has
    assert not overhead.crossed([ll(-500, 0), ll(-100, 0)]) and not overhead.crossed([ll(0, 0)])


def test_route_around_a_low_bridge():
    """An island with a channel on both sides: the short one has a low bridge."""
    def land(x, y):
        return (abs(x) < 300) & ((abs(y) < 1500) & (abs(y) > 150) | (y > 2600) | (y < -1500))
    sea = Sea(land)
    world(thing(-10, -60, 10, 60, 8.0, "LOW BRIDGE"), thing(-10, 60, 10, 200, None), thing(-10, -200, 10, -60, None))
    ends = (-3000, 0), (3000, 0)
    r = go(sea, *ends)
    assert r["km"] < 6.1 and [x["clear"] for x in r["over"]] == [8.0] and r["air"] is None
    r = go(sea, *ends, air=5.0)
    assert r["km"] < 6.1 and overhead.fits(r["over"][0], 5.0) is True, r["over"]           # through the main span, not one beside it
    r = go(sea, *ends, air=9.0)
    assert r["km"] > 6.5 and not r["over"], (r["km"], r["over"])
    one_way = Sea(lambda x, y: (abs(x) < 300) & (abs(y) > 150))
    r = go(one_way, *ends, air=9.0)
    assert r["km"] < 6.2 and overhead.fits(r["over"][0], 9.0) is False, r["over"]
    p = marine.planned([ll(-3000, 0), ll(3000, 0)], 0, True, sea, None, 9.0)
    assert overhead.fits(p["over"][0], p["air"]) is False


def test_no_way_between_the_spans():
    """As the Verrazzano-Narrows Bridge is on the chart: five pieces, 40 m from each other and from the shore, all with a height."""
    sea = Sea(lambda x, y: (abs(x) < 300) & (abs(y) > 540))
    spans = [thing(-15, y, 15, y + 180, h, "FIVE SPANS") for y, h in ((-500, 20.0), (-280, 25.0), (-60, 30.0), (160, 25.0), (380, 20.0))]         # they end at y = 560, over land
    ends = (-3000, -600), (3000, -600)
    world(*spans)
    r = go(sea, *ends, air=40.0)
    assert r["over"] and overhead.fits(r["over"][0], 40.0) is False, r["over"]                    # no way: said so, not slipped through a gap
    r = go(sea, *ends, air=27.0)
    assert [x["clear"] for x in r["over"]] == [30.0], r["over"]
    r = go(sea, *ends, air=10.0)
    assert len(r["over"]) == 1 and r["km"] < 6.5
    world(thing(-15, -500, 15, -20, None), thing(-15, -15, 15, 15, 2.0, "SWING", opens=True), thing(-15, 20, 15, 560, None))      # one narrow span that opens
    r = go(sea, *ends, air=10.0)
    assert [overhead.fits(x, 10.0) for x in r["over"]] == ["opens"], r["over"]


def test_many_bridges():
    """Bridges of all sorts, boats of every height: a route never slips past a bridge unseen, and where a span fits it goes under that one."""
    for seed in range(40):
        R = random.Random(seed)
        half = R.choice((300, 600, 1200))
        y, spans = -half - R.choice((-30, 0, 40)), []
        while y < half:
            end = min(y + R.choice((25, 40, 60, 120, 250, 400)), half + 30)
            spans.append((y, end, R.choice((None, None, 5.0, 9.0, 14.0, 22.0, 35.0))))
            y = end + R.choice((0, 0, 8, 25, 45, 58))
        x, wide, air = R.randint(-40, 40), R.choice((8, 20, 30)), R.choice((4.0, 8.0, 12.0, 20.0, 30.0))
        world(*[thing(x, a, x + wide, b, h) for a, b, h in spans])
        r = go(Sea(lambda x, y: (abs(x) < 400) & (abs(y) > half)), (-2500, R.randint(-900, 900)), (2500, R.randint(-900, 900)), air=air)
        how = [overhead.fits(o, air) for o in r["over"]]
        assert how, ("slipped past", seed, air, spans)
        if any(h and air < h - 0.5 and b - a >= 60 for a, b, h in spans):
            assert how == [True], (seed, air, spans, how)


def test_ahead():
    world(thing(0, -400, 20, 400, 8.0, "LOW BRIDGE"))
    a = overhead.Ahead()
    at = ll(-400, 0)
    assert a.look(100, *at, 12, 90, None) == [] and a.look(100, *at, 1, 90, 9.0) == [] and a.look(100, *at, 12, None, 9.0) == []
    assert a.look(104, *at, 12, 270, 9.0) == [] and a.look(108, *ll(-1500, 0), 12, 90, 9.0) == []          # behind, and too far away
    got = a.look(112, *at, 12, 90, 9.0)
    assert len(got) == 1 and 380 < got[0][1] < 430, got
    assert a.look(116, *ll(-380, 0), 12, 90, 9.0) == [] and a.look(900, *at, 12, 90, 9.0)                  # once, and again on the next trip
    assert overhead.Ahead().look(100, *at, 12, 90, 6.0) == []                                             # it fits
    world(thing(0, -400, 20, -20, 8.0, "TWO SPANS"), thing(0, -10, 20, 60, 20.0, "TWO SPANS"))
    assert overhead.Ahead().look(100, *ll(-400, -40), 12, 90, 9.0) == []                                  # on the way to the high one, a little off
    assert overhead.Ahead().look(100, *ll(-400, -150), 12, 90, 9.0) and overhead.Ahead().look(100, *ll(-100, -60), 12, 90, 9.0)


def test_words():
    import page_hazards
    say, unit = page_hazards.HazardPage.over_words, units.HEIGHT
    units.HEIGHT = "m"
    try:
        def r(air, *over):
            return {"air": air, "over": [{"kind": "Bridge", "name": "", "clear": None, "clear_open": None, "opens": False, "some": False, "km": 1.852 * (i + 1), **x} for i, x in enumerate(over)]}
        assert say({}) == [] and say(r(10)) == []
        low = say(r(10, {"clear": 8.0, "name": "LOW BRIDGE"}, {"clear": 40.0}))
        assert low[1:] == ["Heights count from high water"] and "Too low for your 10 m" in low[0] and "Low Bridge at 1.0 nmi, 8 m. No way" in low[0], low
        fine = say(r(10, {"clear": 38.7}, {"clear": 20.0, "kind": "Power line"}))
        assert fine == ["Goes under a bridge and a power line, the lowest: Power line at 2.0 nmi, 20 m", "Heights count from high water"], fine
        assert "Has to open" in say(r(10, {"clear": 2.0, "opens": True}))[0] and "Height not on the chart" in say(r(10, {}))[0]
        assert say(r(None, {"clear": 38.7}))[-1].startswith("Your boat's height isn't set") and "span" not in say(r(None, {}))[0]
        assert "Very little room" in say(r(16, {"clear": 20.0, "kind": "Power line"}))[0]
    finally:
        units.HEIGHT = unit


def test_warned_ahead():
    import page_hazards
    said = []
    app = types.SimpleNamespace(settings={"air_m": 9.0}, area_event=None, testing=True, toast=said.append, area_msg=types.SimpleNamespace(set_text=said.append),
                                area_banner=types.SimpleNamespace(set_visible=lambda v: None))
    page_hazards.HazardPage.warn_low(app, thing(0, 0, 1, 1, 8.0, "LOW BRIDGE"), 420)
    assert said and said[0].startswith("Low Bridge ahead · 420 m away · may be too low"), said


if __name__ == "__main__":
    run_all(globals(), "overhead")
