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
import rocks            # noqa: E402

rocks.FILE = "/nonexistent/rocks.db"         # only those that a test puts there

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

    def __init__(self, land, chart=None, bridges=(), depths=None, fine=True):
        """depths(x, y): the numbers in marine.DEPTHS, 0 = not known. fine: from a harbour chart."""
        self.land, self.chart, self.depths = land, chart, depths
        marine._depth_grid = lambda r, s, w, n, e, W, H: (r.cells(r.depths, s, w, n, e, W, H).astype(np.uint8) if r.depths
                                                          else np.zeros((H, W), np.uint8), np.full((H, W), fine))
        marine._along = lambda r, src, c, z, lat, lon: self.line(r.chart if src == "chs" else r.depths, lat, lon, fine)
        marine._land_grid = lambda r, s, w, n, e, W, H, thicken=True: r.cells(r.land, s, w, n, e, W, H).astype(bool)
        marine._chart_grid = lambda r, s, w, n, e, W, H: (r.cells(r.chart, s, w, n, e, W, H).astype(np.uint8) if r.chart
                                                          else np.zeros((H, W), np.uint8), np.full((H, W), fine))
        marine._all_bridges = np.array([(*ll(*a), *ll(*b)) for a, b in bridges], np.float32).reshape(-1, 4)

    @staticmethod
    def line(what, lat, lon, fine):
        x, y = xy(lat, lon)
        return (np.broadcast_to(what(x, y), x.shape).astype(np.uint8) if what else np.zeros(len(x), np.uint8)), np.full(len(x), fine)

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


def test_a_slanting_way_is_one_leg():
    """Straight through a gap one cell wide, in all four diagonal directions, from even and odd cells: not a leg for every cell."""
    for dy, dx in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
        for y0, x0 in ((40, 40), (41, 40), (40, 41), (41, 41)):
            path = [(y0 + dy * k, x0 + dx * k) for k in range(30)]
            risk = np.full((100, 100), marine.NEAR_SHORE, np.uint8)
            risk[tuple(np.array(path).T)] = 0
            assert marine._simplify(marine._Straight(np.ones((100, 100), bool), risk, path, 20, 20)) == [0, 29], (dy, dx, y0, x0)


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


def test_what_the_boat_needs():
    """Bars across the way, with a gap 1.5 km to the south: 1 = 10 m or more, 2 = 5 m, 3 = 2 m, 4 = less."""
    def sea(bar, gap=1, map_says=3, fine=True):
        return Sea(lambda x, y: x > 1e9, lambda x, y: np.full(np.shape(x), map_says), depths=lambda x, y: np.where((abs(x) < 200) & (y > -1500), bar, gap), fine=fine)

    def south(r):
        p = along(r)
        return p[abs(p[:, 0]) < 180, 1].max() < -1490
    for bar, need, around in ((2, 4.5, False), (3, 4.5, True), (3, 1.9, False), (4, 1.9, True), (2, 6, True), (4, None, True), (3, None, False)):
        r = go(sea(bar), (-3000, 0), (3000, 0), need=need)
        assert south(r) == around and not r["shoal"], (bar, need, r["note"])
        assert "or more on the chart" in r["note"] if need else "avoids drying flats" in r["note"], r["note"]
    r = go(sea(3, 3), (-3000, 0), (3000, 0), need=4.5)              # no way around: said, with the place and how deep it is for sure
    assert r["shoal"]["least"] == 2 and r["shoal"]["km"] > 4 and "or more on the chart" not in r["note"], r
    assert all("may be too shallow" in x["text"] for x in r["steps"])
    r = go(sea(4, 3), (-3000, 0), (3000, 0), need=4.5)              # and the lesser evil of the two
    assert south(r) and r["shoal"]["least"] == 2
    r = go(sea(0, 0), (-3000, 0), (3000, 0), need=4.5)              # only the map's own colours: "2 to 30 m" is no answer, and said to be none
    assert r["shoal"] is None and "too rough to tell" in r["note"] and len(r["legs"]) == 1, r["note"]
    r = go(sea(4, 1, fine=False), (-3000, 0), (3000, 0), need=4.5)  # a coastal chart's "0 to 20 m" isn't one either, and no reason for a long way round
    assert r["shoal"] is None and not south(r) and "too rough to tell" in r["note"], r["note"]
    r = go(sea(2, 1, fine=False), (-3000, 0), (3000, 0), need=4.5)  # but what it promises holds
    assert r["shoal"] is None and "or more on the chart" in r["note"], r["note"]
    for fine in (True, False):                                      # the map's own "from 0 m on": shallow on a harbour chart; on a coastal one it may go down to 20 m
        r = go(sea(0, 0, 4, fine), (-3000, 0), (3000, 0), need=4.5)
        assert bool(r["shoal"]) == fine and ("too rough to tell" in r["note"]) != fine, (fine, r["note"])
    r = go(sea(0, 0), (-3000, 0), (3000, 0), need=1.9)
    assert r["shoal"] is None and "or more on the chart" in r["note"], r["note"]
    r = go(sea(1, 1, 1), (-3000, 0), (3000, 0), need=12)            # deep on the map means 30 m
    assert r["shoal"] is None and "or more on the chart" in r["note"], r["note"]
    r = go(sea(1, 1), (-3000, 0), (3000, 0), need=12)
    assert r["shoal"]["least"] == 10
    for need, legs in ((4.5, [1]), (1.9, []), (None, [])):
        assert marine.planned([ll(-3000, 0), ll(3000, 0), ll(3000, 3000)], 0, True, sea(3), need)["shallow_legs"] == legs
    assert marine.planned([ll(-3000, 0), ll(3000, 0)], 0, True, sea(0, 0), 4.5)["shallow_legs"] == []
    small = Sea(lambda x, y: x > 1e9, lambda x, y: np.full(np.shape(x), 3), depths=lambda x, y: np.where((abs(x - 40_000) < 90) & (abs(y) < 90), 3, 1))
    r = marine.planned([ll(-60_000, 0), ll(60_000, 0)], 0, True, small, 4.5)       # a small one, on a leg so long that its cells are coarser
    assert r["shallow_legs"] == [1]
    r = go(small, (-60_000, 0), (60_000, 0), need=4.5)              # and a route finds its way around it all the same
    assert not any("shallow" in x["text"] for x in r["steps"])
    p = along(r)
    assert r["shoal"] is None and not ((abs(p[:, 0] - 40_000) < 90) & (abs(p[:, 1]) < 90)).any() and r["cell_m"] > 100, (r["note"], r["shape"])
    assert r["km"] < 120.5


def test_a_harbour_that_a_coarse_map_fills_with_land():
    """Toronto's: land on the coastal chart, water in the picture of depths. On a harbour chart land is land."""
    def sea(exact):
        s = Sea(lambda x, y: x > 1e9, lambda x, y: np.where(x < -1500, 6, 3), depths=lambda x, y: np.where((x < -1500) & (y > 1000), 0, 1))
        chart = marine._chart_grid
        marine._chart_grid = lambda *a: (chart(*a)[0], np.full(a[-1:-3:-1], exact))
        return s
    r = go(sea(False), (-3000, 0), (3000, 0), need=4.5)
    assert "crosses land" not in r["note"] and len(r["legs"]) == 1, (r["note"], r["shape"])
    p = along(go(sea(False), (-3000, 0), (-1000, 3000), need=4.5))  # and what the picture leaves empty stays land
    assert not ((p[:, 0] < -1600) & (p[:, 1] > 1100)).any()
    r = go(sea(True), (-3000, 0), (3000, 0), need=4.5)
    assert "start is 1.5 km from open water: the chart has land" in r["note"], r["note"]


def test_land_that_only_a_coarse_chart_has():
    """The coastline has water there: no land, no known depth either, and gone around if there is another way."""
    def sea(chart, exact, coast=lambda x, y: x > 1e9):
        s = Sea(coast, chart)
        real = marine._chart_grid
        marine._chart_grid = lambda *a: (real(*a)[0], np.full(a[-1:-3:-1], exact))
        marine._along = lambda r, src, c, z, lat, lon: Sea.line(r.chart if src == "chs" else None, lat, lon, exact)
        return s
    bar = lambda x, y: np.where((abs(x) < 400) & (y > -1500), 6, 1)       # noqa: E731
    p = along(go(sea(bar, False), (-3000, 0), (3000, 0), need=4.5))
    assert p[abs(p[:, 0]) < 380, 1].max() < -1490
    r = go(sea(lambda x, y: np.where(abs(x) < 400, 6, 1), False), (-3000, 0), (3000, 0), need=4.5)
    assert "for 0.4 nmi no depth is known" in r["note"] and "land" not in r["note"] and not r["shoal"], r["note"]
    r, err = marine.route(sea(lambda x, y: np.where(abs(x) < 400, 6, 1), True), ll(-3000, 0), ll(3000, 0), need=4.5)
    assert not r and "the coastline has a way, but on the saved charts" in err       # a harbour chart is right about its land
    r, err = marine.route(sea(lambda x, y: np.full(np.shape(x), 1), True, lambda x, y: abs(x) < 400), ll(-3000, 0), ll(3000, 0), need=4.5)
    assert not r and "separate lake" in err, err
    r = go(sea(lambda x, y: np.where(x < -2000, 5, 1), True), (-3000, 0), (3000, 0), need=4.5)
    assert "start is 1.0 km from open water: the chart has land or drying flats there, that part isn't checked" in r["note"], r["note"]
    r = go(sea(lambda x, y: np.where(x < -2000, 5, 1), True, lambda x, y: abs(x + 2300) < 100), (-3000, 0), (3000, 0), need=4.5)
    assert "that part crosses land" in r["note"], r["note"]
    # a route drawn by hand says the same
    way = [ll(-3000, 0), ll(3000, 0)]
    r = marine.planned(way, 0, True, sea(lambda x, y: np.where(abs(x) < 400, 6, 1), False), 4.5)
    assert r["land_legs"] == [] and "for 0.4 nmi no depth is known" in r["note"], r["note"]
    assert marine.planned(way, 0, True, sea(lambda x, y: np.where(abs(x) < 400, 6, 1), True), 4.5)["land_legs"] == [1]
    assert "weren't checked" in marine.planned(way, 0, True, Sea(lambda x, y: x > 1e9), 4.5)["note"]
    assert marine.planned(way, 0, True, sea(lambda x, y: np.full(np.shape(x), 1), True), 4.5)["note"] == ""


def test_around_uncertain_water():
    """One colour for 0 to maybe 20 m, from a rough chart: no alarm, but it is gone around when that costs next to nothing, also after the straightening."""
    def patch(x, y):
        return (abs(x) < 300) & (y > -1500) & (y < 200)
    sea = Sea(lambda x, y: x > 1e9, lambda x, y: np.ones_like(x), depths=lambda x, y: np.where(patch(x, y), 4, 1), fine=False)
    r = go(sea, (-3000, 0), (3000, 0), need=3.0)
    p = along(r)
    assert not patch(p[:, 0], p[:, 1]).any() and r["km"] < 6.1 and not r["shoal"], (r["km"], r["shoal"])
    sea = Sea(lambda x, y: x > 1e9, lambda x, y: np.ones_like(x), depths=lambda x, y: np.where(abs(x) < 300, 4, 1), fine=False)       # no way around
    r = go(sea, (-3000, 0), (3000, 0), need=3.0)
    assert not r["shoal"] and "too rough to tell the depth" in r["note"] and r["km"] < 6.05, r["note"]


def test_under_a_bridge():
    def land(x, y):
        return (abs(y) > 400) & (abs(x) < 6000)

    def chart(x, y):
        return np.where((abs(y) > 400) & (abs(x) < 6000) | (abs(x) < 30), 6, 3)
    closed = Sea(land, chart)
    r, err = marine.route(closed, ll(-3000, 0), ll(3000, 0))
    assert r is None and "the coastline has a way" in err, (r, err)
    sea = Sea(land, chart, [((0, -400), (0, 0)), ((0, 0), (0, 400)), ((25, -400), (25, 400))])
    r = go(sea, (-3000, 0), (3000, 0))
    assert len(r["legs"]) == 1 and len(r["bridges"]) == 1 and abs(r["bridges"][0] - 3) < 0.05, (r["bridges"], len(r["legs"]))
    r = marine.planned([ll(-3000, 0), ll(3000, 0)], 0, True, sea)
    assert not r["land_legs"] and len(r["bridges"]) == 1


def test_out_of_a_harbour():
    """A basin behind a wall, with an entrance that is too narrow for the cells of a long route, or closed."""
    def land(entrance, thick=160):          # thicker than a cell: the made-up seas don't widen what is thin
        def at(x, y):
            wall = (abs(x + 20_000) < 500) & (abs(y) < 500) & ~((abs(x + 20_000) < 500 - thick) & (abs(y) < 500 - thick))
            return wall & ~((abs(y - 100) < entrance / 2) & (x < -20_000))         # it opens to the far side
        return at
    finer = 0
    for chart in (None, lambda x, y: np.full(np.shape(x), 1)):
        for wide in (60, 35):
            sea = Sea(land(wide), chart)
            for a, b, end in (((-20_000, 0), (40_000, 0), 0), ((40_000, 0), (-20_000, 0), 1), ((-20_000, 0), (-20_200, 1500), 0)):
                r = go(sea, a, b)
                p = along(r)
                assert not r["over_land"] and "crosses land" not in r["note"] and not sea.land(p[:, 0], p[:, 1]).any(), (wide, a, b, r["note"], r["shape"])
                assert ((abs(p[:, 0] + 20_430) < 40) & (abs(p[:, 1] - 100) < wide / 2)).any()
                finer += r["way_out"][end]
                assert not r["way_out"][1 - end]
        for thick in (160, 250):
            r, err = marine.route(Sea(land(0, thick), chart), ll(-20_000, 0), ll(40_000, 0))       # shut: never across the wall without a word
            assert not r and "No water route" in err or "crosses land" in r["note"], (thick, r and r["note"])
    assert finer >= 4, finer                      # a cell of the long route can fall right into the entrance


def test_around_a_cape():
    """The way around lies outside the area that is looked at first; and a lake is told quickly."""
    cape = Sea(lambda x, y: (abs(x) < 4000) & (y < 30_000))
    r = go(cape, (-7000, 0), (7000, 0))
    p = along(r)
    assert p[abs(p[:, 0]) < 3900, 1].min() > 29_900 and 60 < r["km"] < 75, (r["km"], r["shape"])
    looked = []
    real = marine._land_grid
    marine._land_grid = lambda *a, **k: (looked.append(a), real(*a, **k))[1]
    second = go(cape, (-7000, 0), (7000, 0), again=r)               # with more depths: the same way, without looking where there was none
    assert abs(second["km"] - r["km"]) < 0.5 and len(looked) == 1 and r["wider"] > marine.WIDER[0], len(looked)
    looked.clear()
    lake = Sea(lambda x, y: ~((np.hypot(x + 7000, y) < 1500) | (np.hypot(x - 7000, y) < 1500)))
    real = marine._land_grid
    marine._land_grid = lambda *a, **k: (looked.append(a), real(*a, **k))[1]
    r, err = marine.route(lake, ll(-7000, 0), ll(7000, 0))
    assert not r and "separate lake" in err and isinstance(err, str) and len(looked) <= 6, (r, err, len(looked))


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
    assert hazards.in_the_way(h, NOW) and not hazards.in_the_way(h, NOW, 4.3) and hazards.in_the_way(h, NOW, 4.4)
    assert hazards.in_the_way({**h, "depth_m": 7, "quiet": True}, NOW, 7.5) and not hazards.in_the_way({**h, "depth_m": 7, "quiet": True}, NOW)
    assert not hazards.in_the_way({**h, "end": NOW - 5}, NOW) and not hazards.in_the_way({**h, "kind": "aid"}, NOW)
    own = {"id": "m1", "kind": "debris", "pts": [ll(0, 0)], "until": NOW + 5}
    assert hazards.in_the_way(own, NOW, 1) and not hazards.in_the_way(own, NOW + 9, 1)
    assert not hazards.in_the_way({"id": "m2", "kind": "closed", "pts": [ll(0, 0)]}, NOW)


def test_a_deep_enough_place_stays_silent():
    for draft, loud in ((None, 1), (1.2, 0), (3.8, 1)):
        hz = hazards.Hazards("/nonexistent/hazards.json")
        hz.need = draft and draft + hazards.KEEL_M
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
