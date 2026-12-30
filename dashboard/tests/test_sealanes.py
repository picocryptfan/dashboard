"""Shipping lanes for boat routes (sealanes.py): what NOAA's answers become, right angles, never against the ships, and the words. Made-up seas."""
import gzip
import json
import math
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]
os.environ.setdefault("TD_TOUR", tempfile.gettempdir())
import numpy as np  # noqa: E402

import marine  # noqa: E402
import overhead  # noqa: E402
import rocks  # noqa: E402
import run_tests  # noqa: E402
import sealanes  # noqa: E402
from test_marine_route import Sea, ll, xy  # noqa: E402

DIR = tempfile.mkdtemp()
sealanes.FILE = os.path.join(DIR, "sealanes-us.json.gz")
rocks.FILE = overhead.FILE = os.path.join(DIR, "none.db")
marine.BRIDGES = os.path.join(DIR, "none.npy")
SEA = Sea(lambda x, y: np.zeros_like(x, bool))


def box(kind, x0, y0, x1, y1, deg=None):
    ring = [ll(*p) for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0))]
    return {"kind": kind, "deg": deg, "geom": [ring], "bbox": (*ll(min(x0, x1), min(y0, y1)), *ll(max(x0, x1), max(y0, y1)))}


def world(*what):
    """Only these lanes are there."""
    sealanes.layers.query = lambda *_a, **_k: []
    with gzip.open(sealanes.FILE, "wt") as f:
        json.dump(what, f)
    sealanes._american.cache_clear()


def go(a, b):
    r, err = marine.route(SEA, ll(*a), ll(*b))
    assert r, err
    return r, [xy(*p) for p in r["shape"]]


# two lanes from north to south and from south to north, a zone between them: ships keep to the right
SCHEME = (box("lane", -3000, -20000, -1000, 20000, 180), box("zone", -1000, -20000, 1000, 20000), box("lane", 1000, -20000, 3000, 20000, 0))


def test_read():
    ring = [[-74.0, 40.0], [-73.9, 40.0], [-73.9, 40.1], [-74.0, 40.0]]
    f = sealanes.read("lane", {"COASTAL.ORIENT": "135.5", "OBJL": 148}, {"rings": [ring]})
    assert f["deg"] == 135.5 and f["geom"][0][0] == (40.0, -74.0) and f["bbox"] == (40.0, -74.0, 40.1, -73.9)
    assert sealanes.read("lane", {"ORIENT": None}, {"rings": [ring]}) is None and sealanes.read("zone", {}, {"rings": [ring]})["deg"] is None
    assert sealanes.read("lane", {"ORIENT": 10}, {}) is None and sealanes.read("zone", {}, {"rings": [ring[:2]]}) is None


def test_asked_once():
    ring = [[-74.0, 40.0], [-73.9, 40.0], [-73.9, 40.1], [-74.0, 40.0]]
    asked, old = [], (overhead._json, rocks.whose)

    def answer(url, q, _timeout):
        asked.append(url)
        if url.endswith("MapServer"):
            return {"layers": [{"id": 7, "name": "Coastal.Traffic_Separation_Scheme_Lane_Part_area"}, {"id": 8, "name": "Coastal.Traffic_Separation_Zone_area"}, {"id": 9, "name": "Coastal.Fairway_area"},
                               {"id": 10, "name": "Coastal.Traffice_Separation_Schema_Boundary_line"}]}
        first = q["resultOffset"] == 0
        return {"features": [{"attributes": {"ORIENT": 90}, "geometry": {"rings": [ring]}}], "exceededTransferLimit": first and url.endswith("7/query")}
    if os.path.exists(sealanes.FILE):
        os.remove(sealanes.FILE)
    try:
        overhead._json = answer
        rocks.whose = lambda *_a, **_k: ["CA"]
        assert not sealanes.get(43, -80, 44, -79) and not asked
        rocks.whose = lambda *_a, **_k: ["US"]
        assert sealanes.get(40, -74, 41, -73) and len(asked) == 3 * 4 and not any(u.endswith(("/9/query", "/10/query")) for u in asked), asked
        assert not sealanes.get(40, -74, 41, -73) and len(asked) == 12                 # they are here now
        found = sealanes.near(39.9, -74.1, 40.2, -73.8)
        assert len(found) == 9 and {f["kind"] for f in found} == {"lane", "zone"} and sealanes.near(10, 10, 11, 11) == []
        os.utime(sealanes.FILE, (1, 1))
        overhead._json = lambda *_a: (_ for _ in ()).throw(OSError("away"))
        assert not sealanes.get(40, -74, 41, -73) and len(sealanes.near(39.9, -74.1, 40.2, -73.8)) == 9          # old ones are better than none
    finally:
        overhead._json, rocks.whose = old


def test_right_angle():
    """From south-west to north-east over the lanes: straight across, and along them outside."""
    a, b = (-6000, -6000), (6000, 6000)
    world()
    _r, plain = go(a, b)
    assert len(plain) == 2 and sealanes.along(_r["shape"]) == []
    world(*SCHEME)
    r, way = go(a, b)
    (x,) = r["lanes"]
    assert x["what"] == "across" and x["off"] < 18, x
    assert r["km"] < 1.2 * math.hypot(12, 12), r["km"]
    turned, _way = go(b, a)
    assert [y["what"] for y in turned["lanes"]] == ["across"] and turned["lanes"][0]["off"] < 18


def test_not_against():
    world(*SCHEME)
    r, way = go((-2000, -9000), (-2000, 9000))              # it starts and ends in the lane that comes towards it
    assert not any(x["what"] == "against" for x in r["lanes"]), r["lanes"]
    assert min(x for x, _y in way) < -2900 and r["km"] < 20.5, way
    r, way = go((2000, -9000), (2000, 9000))
    assert not any(x["what"] in ("against", "zone") for x in r["lanes"]), r["lanes"]


def test_no_other_way():
    """A strait that is all lane: the route goes there, and says what it does."""
    narrow = Sea(lambda x, _y: abs(x) > 900)
    for deg, what in ((0, "along"), (180, "against")):
        world(box("lane", -1000, -20000, 1000, 20000, deg))
        r, err = marine.route(narrow, ll(0, -6000), ll(0, 6000))
        assert r and [x["what"] for x in r["lanes"]] == [what] and 11 < r["lanes"][0]["long"] < 12.5, (err, r and r["lanes"])


def test_zone_without_lanes():
    world(box("zone", -4000, -500, 4000, 500))
    r, way = go((-5000, 0), (5000, 0))
    assert max(abs(y) for _x, y in way) > 400 and r["lanes"] == [], (way, r["lanes"])


def test_lanes_of_canada():
    """Those of the map data are used too, the better chart over the other."""
    world()
    ring = SCHEME[0]["geom"]
    sealanes.layers.query = lambda *_a, **_k: [{"kind": "lane", "geom": ring, "bbox": SCHEME[0]["bbox"], "props": {"deg": 180.0, "chart": "CA4X"}},
                                               {"kind": "direction", "geom": ring, "bbox": SCHEME[0]["bbox"], "props": {"deg": 170.0, "chart": "CA2X"}},
                                               {"kind": "direction", "geom": ring, "bbox": SCHEME[0]["bbox"], "props": {}}]
    assert [f["deg"] for f in sealanes.near(43, -80, 44, -79)] == [170.0, 180.0]


def test_words():
    import page_hazards
    say = page_hazards.HazardPage.lane_words
    assert say({}) == [] and say({"lanes": []}) == []
    one = {"what": "across", "km": 1.852 * 3, "long": 5.0, "off": 4.0}
    assert say({"lanes": [one]}) == ["Crosses a shipping lane at 3.0 nmi, at a right angle"], say({"lanes": [one]})
    assert say({"lanes": [one, {**one, "km": 1.852 * 9}]}) == ["Crosses shipping lanes at 3.0 and 9.0 nmi, at a right angle"]
    assert "right angle if you can" in say({"lanes": [{**one, "off": 40.0}]})[0]
    got = say({"lanes": [{"what": "against", "km": 1.852, "long": 1.852 * 2, "off": 80.0}, one]})
    assert "Against the ships" in got[0] and "span" in got[0] and "2.0 nmi" in got[0] and len(got) == 2, got
    assert "zone" in say({"lanes": [{"what": "zone", "km": 1.852, "long": 1.852, "off": 0.0}]})[0]


def test_quick():
    world(*SCHEME)
    t = time.process_time()
    go((-20000, -20000), (20000, 20000))
    assert time.process_time() - t < 12


if __name__ == "__main__":
    run_tests.run_all(globals(), "shipping lanes")
