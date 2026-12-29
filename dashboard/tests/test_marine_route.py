"""Boat routes in made-up seas where the right answer is known, and in random ones."""
import math
import os
import sys
import time
from multiprocessing import Pool

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np      # noqa: E402

import hazards          # noqa: E402
import marine           # noqa: E402

LAT, LON = 43.4, -79.25                      # the middle of every sea; places below are in metres east and north of it
KX = 111_320 * math.cos(math.radians(LAT))
NOW = 1_800_000_000


def ll(x, y):
    return LAT + y / 110_570, LON + x / KX


def xy(lat, lon):
    return (lon - LON) * KX, (lat - LAT) * 110_570


class Sea:
    """land(x, y), chart(x, y): what is at a place, for whole arrays of metres. chart None: no saved charts."""
    shapes = True

    def __init__(self, land, chart=None, bridges=()):
        self.land, self.chart = land, chart
        marine._land_grid = lambda r, s, w, n, e, W, H, thicken=True: r.cells(r.land, s, w, n, e, W, H).astype(bool)
        marine._chart_grid = lambda r, s, w, n, e, W, H: (r.cells(r.chart, s, w, n, e, W, H).astype(np.uint8) if r.chart
                                                          else np.zeros((H, W), np.uint8))
        marine._all_bridges = np.array([(*ll(*a), *ll(*b)) for a, b in bridges], np.float32).reshape(-1, 4)

    @staticmethod
    def cells(what, s, w, n, e, W, H):
        x, y = np.meshgrid((w + (np.arange(W) + 0.5) / W * (e - w) - LON) * KX, (n - (np.arange(H) + 0.5) / H * (n - s) - LAT) * 110_570)
        return np.broadcast_to(what(x, y), x.shape)


def along(r, step=5):
    out = []
    for p, q in zip(r["shape"], r["shape"][1:]):
        a, b = np.array(xy(*p)), np.array(xy(*q))
        out.append(a + (b - a) * np.linspace(0, 1, max(2, int(np.hypot(*(b - a)) / step)))[:, None])
    return np.concatenate(out)


def danger(x, y, **more):
    return {"id": "d", "kind": "rock", "pts": [ll(x, y)], "source": "coastguard", **more}


def go(sea, a, b, **more):
    r, err = marine.route(sea, ll(*a), ll(*b), **more)
    assert r, err
    return r


def test_around_a_rock():
    sea = Sea(lambda x, y: x > 1e9, lambda x, y: np.ones_like(x))
    assert len(go(sea, (-4000, 0), (4000, 0))["legs"]) == 1
    r = go(sea, (-4000, 0), (4000, 0), dangers=[danger(0, 10)])
    p = along(r)
    assert np.hypot(p[:, 0], p[:, 1] - 10).min() > 90 and r["km"] < 8.1, r["km"]
    ring = [ll(-500, -900), ll(500, -900), ll(500, 300), ll(-500, 300)]
    r = go(sea, (-4000, 0), (4000, 0), dangers=[{**danger(0, 0), "pts": ring, "area": True}])
    p = along(r)
    assert not ((abs(p[:, 0]) < 560) & (p[:, 1] > -960) & (p[:, 1] < 360)).any()
    r = go(sea, (-4000, 0), (4000, 0), dangers=[{**danger(0, 0), "pts": [ll(0, -300), ll(0, 2000)]}])       # a line, such as a net
    assert along(r)[:, 1][abs(along(r)[:, 0]) < 60].max() < -360


def test_only_way_leads_past_it():
    channel = Sea(lambda x, y: (abs(x) < 1000) & (abs(y) > 80), lambda x, y: np.ones_like(x))
    r = go(channel, (-4000, 0), (4000, 0), dangers=[danger(0, 0)])
    assert r["km"] < 8.3 and not land_on(channel, r)


def test_off_the_shore_except_where_it_is_narrow():
    """A narrow place on the way is no reason to hug the shore everywhere else."""
    def land(x, y):
        return (abs(x - 3000) < 300) & (abs(y) > 50) | (np.hypot(x + 2000, y - 200) < 600)
    sea = Sea(land, lambda x, y: np.ones_like(x))
    r = go(sea, (-5000, 0), (5000, 0))
    p = along(r)
    assert not land_on(sea, r)
    assert np.hypot(p[:, 0] + 2000, p[:, 1] - 200).min() > 640, np.hypot(p[:, 0] + 2000, p[:, 1] - 200).min()


def land_on(sea, r):
    p = along(r)
    return bool(sea.land(p[:, 0], p[:, 1]).any())


def test_shallow_water():
    bar = Sea(lambda x, y: x > 1e9, lambda x, y: np.where((abs(x) < 200) & (y > -1500), 4, 3))
    r = go(bar, (-3000, 0), (3000, 0))
    p = along(r)
    assert p[abs(p[:, 0]) < 180, 1].max() < -1490 and "avoids" in r["note"]
    bar = Sea(lambda x, y: x > 1e9, lambda x, y: np.where(abs(x) < 200, 4, 3))
    r = go(bar, (-3000, 0), (3000, 0))
    assert len(r["legs"]) == 1 and "crosses charted very shallow" in r["note"]
    r = go(Sea(lambda x, y: x > 1e9), (-3000, 0), (3000, 0))
    assert "weren't checked" in r["note"]


def test_under_a_bridge():
    def land(x, y):
        return (abs(y) > 400) & (abs(x) < 6000)

    def chart(x, y):
        return np.where((abs(y) > 400) & (abs(x) < 6000) | (abs(x) < 30), 6, 3)
    closed = Sea(land, chart)
    r, err = marine.route(closed, ll(-3000, 0), ll(3000, 0))
    assert r is None and "in between" in err
    sea = Sea(land, chart, [((0, -400), (0, 0)), ((0, 0), (0, 400)), ((25, -400), (25, 400))])
    r = go(sea, (-3000, 0), (3000, 0))
    assert len(r["legs"]) == 1 and len(r["bridges"]) == 1 and abs(r["bridges"][0] - 3) < 0.05, (r["bridges"], len(r["legs"]))
    r = marine.planned([ll(-3000, 0), ll(3000, 0)], 0, True, sea)
    assert not r["land_legs"] and len(r["bridges"]) == 1


def test_planned():
    sea = Sea(lambda x, y: np.hypot(x, y - 3000) < 500, lambda x, y: np.where(np.hypot(x, y - 3000) < 500, 6, np.where(np.hypot(x, y) < 300, 4, 1)))
    r = marine.planned([ll(-3000, 0), ll(3000, 0), ll(3000, 3000), ll(-3000, 3000)], 0, True, sea)
    assert r["shallow_legs"] == [1] and r["land_legs"] == [3] and r["charted"] and r["land_checked"], r


def random_sea(i):
    """(seconds, whether there was a route); fails if the route touches land or passes a rock too close without need."""
    rng = np.random.default_rng(i)
    isles = [(rng.uniform(-6000, 6000), rng.uniform(-3000, 3000), rng.uniform(100, 1500)) for _ in range(14)]
    isles = [c for c in isles if min(math.hypot(c[0] - 7000, c[1]), math.hypot(c[0] + 7000, c[1])) > c[2] + 200]
    rocks = [danger(rng.uniform(-6000, 6000), rng.uniform(-3000, 3000)) for _ in range(12)]
    shoals = [(rng.uniform(-6000, 6000), rng.uniform(-3000, 3000), rng.uniform(100, 900)) for _ in range(8)]

    def land(x, y):
        return np.any([np.hypot(x - a, y - b) < c for a, b, c in isles], axis=0)

    def chart(x, y):
        return np.where(land(x, y), 6, np.where(np.any([np.hypot(x - a, y - b) < c for a, b, c in shoals], axis=0), 4, 1))
    sea = Sea(land, chart if i % 4 else None)
    t = time.time()
    r, _err = marine.route(sea, ll(-7000, 0), ll(7000, 0), dangers=rocks)
    t = time.time() - t
    if not r:
        return t, False
    assert not land_on(sea, r), i
    p = along(r)
    for h in rocks:
        x, y = xy(*h["pts"][0])
        d = np.hypot(p[:, 0] - x, p[:, 1] - y).min()
        shore = min([math.hypot(x - a, y - b) - c for a, b, c in isles if math.hypot(x - a, y - b) > c], default=1e9)
        assert d > 85 or shore < 260, (i, d, shore)        # closer only where an island leaves no room
    return t, True


def test_random_seas():
    with Pool(3) as pool:
        got = pool.map(random_sea, range(40), chunksize=1)
    assert sum(not ok for _t, ok in got) < 6
    print(f"  40 random seas, slowest {max(t for t, _ok in got):.2f} s")


def test_which_dangers():
    h = {"id": "a", "kind": "shallow", "pts": [ll(0, 0)], "source": "coastguard", "depth_m": 4.3, "quiet": False}
    assert hazards.in_the_way(h, NOW) and not hazards.in_the_way(h, NOW, 1.2) and hazards.in_the_way(h, NOW, 3.5)
    assert hazards.in_the_way({**h, "depth_m": 7, "quiet": True}, NOW, 6.5) and not hazards.in_the_way({**h, "depth_m": 7, "quiet": True}, NOW)
    assert not hazards.in_the_way({**h, "end": NOW - 5}, NOW) and not hazards.in_the_way({**h, "kind": "aid"}, NOW)
    own = {"id": "m1", "kind": "debris", "pts": [ll(0, 0)], "until": NOW + 5}
    assert hazards.in_the_way(own, NOW, 1) and not hazards.in_the_way(own, NOW + 9, 1)
    assert not hazards.in_the_way({"id": "m2", "kind": "closed", "pts": [ll(0, 0)]}, NOW)


def test_a_deep_enough_place_stays_silent():
    for draft, loud in ((None, 1), (1.2, 0), (3.8, 1)):
        hz = hazards.Hazards("/nonexistent/hazards.json")
        hz.draft = draft
        hz.set_reports("coastguard", {"at": NOW, "items": [{**danger(0, 0), "kind": "shallow", "depth_m": 4.3}]}, NOW)
        assert len(hz.update(NOW, *ll(-300, 0), 15, 90, "boat")) == loud, draft


def test_areas_on_a_boat_route():
    hz = hazards.Hazards("/nonexistent/hazards.json")
    ring = [ll(-500, -500), ll(500, -500), ll(500, 500), ll(-500, 500)]
    hz.set_reports("coastguard", {"at": NOW, "items": [{**danger(0, 0), "pts": ring, "area": True}]}, NOW)
    got = hz.on_route([ll(-3000, 0), ll(3000, 0)], NOW, "boat")
    assert len(got) == 1, got
    assert hz.on_route([ll(0, 0), ll(3000, 0)], NOW, "boat")[0][1] == 0
    assert not hz.on_route([ll(-3000, 900), ll(3000, 900)], NOW, "boat")
    assert len(hz.in_the_way((LAT - 1, LON - 1, LAT + 1, LON + 1), NOW)) == 1 and not hz.in_the_way((0, 0, 1, 1), NOW)


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            f()
    print("boat route tests: all passed")
