"""The measuring tool: lengths, directions and areas are right, and a point is only ever set with its key."""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import gi

gi.require_version("Gtk", "4.0")
import page_measure as pm
from geo import destination, dist_bearing

HOME = (43.638, -79.381)


def test_legs_and_area():
    a, b = HOME, destination(*HOME, 90, 10)
    c, d = destination(*b, 180, 10), destination(*HOME, 180, 10)
    run = pm.legs([a, b, c, d])
    assert len(run) == 3 and all(abs(km - 10) < 0.02 for km, _ in run), run
    assert abs(run[0][1] - 90) < 0.1 and abs(run[1][1] - 180) < 0.1
    assert len(pm.legs([a, b, c, d], True)) == 4 and len(pm.legs([a, b], True)) == 1
    assert abs(pm.area_km2([a, b, c, d]) - 100) < 0.3
    assert abs(pm.area_km2([d, c, b, a]) - 100) < 0.3                   # the other way round
    across = [(10, 179.9), (10, -179.9), (9.8, -179.9), (9.8, 179.9)]    # over the date line
    assert 470 < pm.area_km2(across) < 500, pm.area_km2(across)
    assert pm.legs([]) == [] and pm.legs([HOME]) == [] and pm.area_km2([HOME]) == 0


def test_shortest_way():
    tokyo = (35.69, 139.75)
    way = [HOME, *pm.between(HOME, tokyo, 20), tokyo]
    assert len(way) == 21 and max(p[0] for p in way) > 65               # far north, not along the parallel
    whole = dist_bearing(*HOME, *tokyo)[0]
    assert abs(sum(km for km, _ in pm.legs(way)) - whole) < 0.5
    assert pm.between(HOME, HOME, 5) == []


def test_words():
    assert pm.far(0.0523) == "52 m" and pm.far(12.345) == "12.35 km" and pm.far(1234) == "1,234 km"
    assert pm.far(1.852, True) == "1.00 nm" and pm.also(1.852) == "1.00 nm, 1.15 miles"
    assert pm.size(0.005) == "5,000 m²" and pm.size(1).startswith("100.0 ha") and pm.size(34.2) == "34.2 km²"


class View:
    """A flat map: 1000 dots a degree."""
    def to_px(self, lat, lon):
        return lon * 1000, -lat * 1000


class Tool(pm.MeasurePage):
    """The tool without a window. at: the place under the cross."""
    def __init__(self):
        self.ms_pts, self.ms_held, self.ms_closed, self.ms_steps, self.ms_heights = [], None, False, [], None
        self.at, self.me, self.said, self.map = HOME, None, [], self
        self.toast = self.said.append

    def view(self):
        return View()

    def ms_at(self):
        return self.at

    def ms_bring(self, lat, lon):
        self.at = lat, lon

    def ms_done(self):
        pass


def test_points_only_with_the_key():
    t = Tool()
    for k in range(5):
        t.ms_tap(46 + k, -63)
    assert t.ms_pts == []                       # touching the map moves it, nothing more
    t.on_ms_add()
    t.on_ms_add()
    assert len(t.ms_pts) == 1 and t.said        # the same place twice is a slip of the finger
    t.at = (43.9, -79.75)
    t.on_ms_add()
    t.at = (43.6, -79.45)
    t.on_ms_add()
    t.on_ms_shape()
    assert t.ms_closed and len(t.ms_pts) == 3
    t.ms_tap(43.905, -79.755)                   # close to a point: taken up, and it is under the cross
    assert t.ms_held == 1 and t.at == (43.9, -79.75) and len(t.ms_pts) == 3
    t.ms_tap(43.6, -79.45)                       # while one is held, touching another point only moves the map there
    assert t.ms_held == 1
    t.at = (44.0, -79.85)
    t.on_ms_undo()                              # never mind: it stays where it was
    assert t.ms_held is None and t.ms_pts[1] == (43.9, -79.75) and t.ms_closed
    t.ms_tap(43.9, -79.75)
    t.at = (44.0, -79.85)
    t.on_ms_add()
    assert t.ms_pts[1] == (44.0, -79.85) and t.ms_held is None and len(t.ms_pts) == 3
    t.on_ms_clear()
    assert not t.ms_pts and not t.ms_closed
    t.on_ms_undo()                              # even clearing can be taken back
    assert len(t.ms_pts) == 3 and t.ms_closed
    t.on_ms_undo()
    assert t.ms_pts[1] == (43.9, -79.75)
    t.on_ms_undo()
    assert not t.ms_closed and len(t.ms_pts) == 3
    for _ in range(9):
        t.on_ms_undo()
    assert t.ms_pts == []
    t.on_ms_me()
    assert t.ms_pts == [] and "GPS" in t.said[-1]


if __name__ == "__main__":
    assert math.isclose(pm.NM, 1.852)
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            f()
    print("measure tests: all passed")
