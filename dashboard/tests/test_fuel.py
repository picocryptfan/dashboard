"""The gas key: which station, and the way on afterwards."""
import os
import sys
from types import SimpleNamespace as N

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import page_fuel  # noqa: E402
import places  # noqa: E402
import voicenav  # noqa: E402
from geo import dist_bearing  # noqa: E402

ME = (43.3, -82.05)


def station(name, dlat, dlon=0.0):
    return {"name": name, "lat": ME[0] + dlat, "lon": ME[1] + dlon}


def test_the_first_by_road_not_through_the_air():
    near = [station("Behind", -0.02), station("Behind too", -0.0201), station("Across the river", 0.03), station("Ahead", 0.06), station("Far", 0.5)]
    asked = []

    def route(at):
        asked.append(round(at[0] - ME[0], 4))
        km = {-0.02: 25.0, 0.03: 40.0, 0.06: 7.0}[asked[-1]]
        return {"km": km, "s": km * 40}
    p, r = page_fuel.nearest(ME, near, route)
    assert p["name"] == "Ahead" and r["km"] == 7 and asked == [-0.02, 0.03, 0.06]
    assert page_fuel.nearest(ME, near[:1], lambda at: None) is None and page_fuel.nearest(ME, [], route) is None


class App(page_fuel.FuelPage):
    """Just enough of the dashboard."""
    def unsure_at(self, *_a):
        return None

    def __init__(self):
        self.said, self.asked, self.started = [], [], 0
        self.speaker = N(say=lambda t, urgent=False: self.said.append(t))
        self.gtext_lbl, self.info_rev, self.map = N(set_text=lambda t: None), N(set_reveal_child=lambda x: None), N(queue_draw=lambda: None)
        self.me, self.speed, self.sim, self.guiding, self.guide = ME, 25, None, True, N(arrived=False)
        self.route = {"km": 900, "s": 36000, "dest": (45.42, -75.70), "shape": [ME, (45.42, -75.70)]}
        self.goal = ((45.42, -75.70), "place", {"title": "Ottawa"})
        self.trip, self.left_km = voicenav.Trip("road", 1088), 900
        self.trip.driven = 7200
        self.state, self.course = {}, 0

    def set_state(self, k, v):
        self.state[k] = v

    def route_opts(self):
        return {}

    def moving(self):
        return True

    def route_kind(self, r):
        return "road"

    def toast(self, t):
        pass

    def update_info(self):
        pass

    def load_profile(self, *a):
        pass

    def start_guide(self):
        self.started += 1
        self.guiding, self.guide, self.trip = True, N(arrived=False), voicenav.Trip("road", self.route["km"])

    def stop_guide(self):
        self.guiding = False

    def find_route(self, kind, a, b, done):
        self.asked.append((a, b))
        self.done = done


def test_ahead_on_the_way():
    shape = [(43.3 + i * 0.05, -82.05) for i in range(-3, 20)]           # north; we are at 43.3
    p = [dict(station(n, a, o), id=i, weight=w, phone=None) for i, (n, a, o, w) in enumerate((
        ("Behind", -0.05, 0, 70), ("Next", 0.1, 0.01, 70), ("Next again", 0.1003, 0.01, 80), ("Far off", 0.2, 0.2, 70), ("Later", 0.4, 0, 70), ("Too far", 0.95, 0, 70)))]
    got = page_fuel.along(ME, shape, lambda line: p, far=60)
    assert [x[1]["name"] for x in got] == ["Next again", "Later"] and abs(got[0][0] - 11.1) < 0.5, got
    assert abs(shape[got[1][2]][0] - 43.7) < 0.06


def test_several_stops():
    a, keep = App(), (page_fuel.feeds.route, page_fuel.GLib.idle_add)

    def route(pts, opts=None, heading=None, off_highway=False):
        return ({"km": 10, "s": 600, "shape": pts, "dest": pts[-1]} if pts[-1] != (47.5, -82.05) else None), None
    page_fuel.feeds.route, page_fuel.GLib.idle_add = route, lambda f: a.todo.append(f)

    def press(do, *x):
        a.todo = []
        do(*x)
        for _ in range(100):
            if a.todo:
                a.todo[0]()
                return
            page_fuel.time.sleep(0.02)
        raise AssertionError("nothing came")

    def names():
        return [s[2] for s in a.stops_left()]
    try:
        press(a.add_stop, 43.7, -82.05, "B")
        a.add_stop(44.1, -82.05, "D")
        a.add_stop(43.9, -82.05, "C", "gas", "gas")
        a.add_stop(43.9, -82.05, "C again")
        assert names() == ["B", "C", "D"], names()
        press(a.arrivals, 900, 15)
        got = a.arrivals(900, 15)
        assert [(n, s, km) for n, s, km in got] == [("B", 900, 15), ("C", 1500, 25), ("D", 2100, 35), ("Ottawa", 2700, 45)], got
        press(a.add_stop, 43.5, -82.05, "A")                     # nearer than where we are going
        assert names() == ["A", "B", "C", "D"] and a.fuel_leg()["goal"] == "Ottawa", names()
        a.drop_stop(1)
        assert names() == ["A", "C", "D"]
        a.set_goal(45.5, -73.6, "Montreal")                     # the stops stay
        assert names() == ["A", "C", "D"] and a.fuel_leg()["goal"] == "Montreal" and a.fuel_leg()["dest"] == [45.5, -73.6]
        a.set_goal(45.42, -75.70, "Ottawa")
        a.go_last(45.6, -73.7, "Laval")
        assert names() == ["A", "C", "D", "Ottawa"] and a.fuel_leg()["goal"] == "Laval"
        a.drop_stop(3)
        a.set_goal(45.42, -75.70, "Ottawa")
        b = App()
        b.go_last(45.6, -73.7, "Laval")                         # no stops yet: the route we are on leads to the first
        assert [s[2] for s in b.stops_left()] == ["Ottawa"] and b.fuel_leg()["goal"] == "Laval"
        press(a.drop_stop, 0)
        assert names() == ["C", "D"] and a.fuel_leg()["what"] == "gas" and tuple(a.fuel_leg()["dest"]) == (45.42, -75.70)
        a.me, a.speed = (43.9, -82.05), 0
        a.guide.arrived = True
        press(a.fuel_reached)
        assert names() == ["D"]
        a.guide.arrived = False
        a.fuel_on("Leaving out the stop.")                      # the last one: on to the goal
        assert a.asked[-1][1] == (45.42, -75.70)
    finally:
        page_fuel.feeds.route, page_fuel.GLib.idle_add = keep


def test_order_of_the_trip():
    import tripwords
    a, keep = App(), (page_fuel.feeds.route, page_fuel.GLib.idle_add)
    page_fuel.feeds.route = lambda pts, opts=None, heading=None, off_highway=False: ({"km": 10, "s": 600, "shape": pts, "dest": pts[-1]}, None)
    page_fuel.GLib.idle_add = lambda f: a.todo.append(f)

    def do(items, wait):
        a.todo = []
        a.set_trip(items)
        for _ in range(100 if wait else 0):
            if a.todo:
                a.todo[0]()
                break
            page_fuel.time.sleep(0.02)
        assert not a.fuel_busy

    def names():
        return [m["name"] for m in a.trip_list()]

    def place(n, lat):
        return {"lat": lat, "lon": -82.05, "name": n, "what": "stop", "stop": None}
    try:
        assert names() == ["Ottawa"]
        do([*a.trip_list(), place("Montr\u00e9al", 47)], False)           # the way we are on stays
        assert names() == ["Ottawa", "Montr\u00e9al"] and a.fuel_leg()["goal"] == "Montr\u00e9al" and a.said[-1] == "First Ottawa, then Montr\u00e9al.", a.said
        assert tripwords.match("montreal", names()) == 1 and tripwords.match("ottowa", names()) == 0 and tripwords.match("toronto", names()) is None
        do([place("Toronto", 43.9), *a.trip_list()], True)
        assert names() == ["Toronto", "Ottawa", "Montr\u00e9al"] and a.fuel_leg()["trip"]["driven"] == 7200, names()
        items = a.trip_list()
        do([items[k] for k in tripwords.moved(names(), 0, "2")], True)
        assert names() == ["Ottawa", "Toronto", "Montr\u00e9al"]
        items = a.trip_list()
        do([items[k] for k in tripwords.moved(names(), 1, "after montreal")], False)
        assert names() == ["Ottawa", "Montr\u00e9al", "Toronto"] and tripwords.moved(names(), 1, "before winnipeg") is None
        do(a.trip_list()[::-1], True)
        do(a.trip_list()[1:], True)
        assert names() == ["Montr\u00e9al", "Ottawa"]
        do(a.trip_list()[1:], True)                              # only one place is left: no stop any more, and the time driven is kept
        assert names() == ["Ottawa"] and not a.fuel_leg() and a.trip.driven == 7200
        do([*a.trip_list(), place("Laval", 44.6)], False)
        do(a.trip_list()[:1], False)
        assert names() == ["Ottawa"] and not a.fuel_leg()
    finally:
        page_fuel.feeds.route, page_fuel.GLib.idle_add = keep


def test_diesel_and_propane():
    """Only those known to have it, by the list's own marks; and what a row says about one."""
    asked = []
    keep = places.by_kind
    places.by_kind = lambda kinds, here, reach, limit=30, has="": asked.append((tuple(kinds), has)) or []
    try:
        assert list(page_fuel.beside([(45.0, -75.0)], *[page_fuel.STOPS["refill"][1], page_fuel.has("refill")])) == []
    finally:
        places.by_kind = keep
    assert asked == [(("propane", "fuel"), "p")]
    assert (page_fuel.has("diesel"), page_fuel.has("gas"), page_fuel.has("food"), page_fuel.has("exchange")) == ("d", "", "", "xw")
    row = {"has": "dpw", "hours": "24 hours daily"}
    assert places.about(row) == "Diesel, Fills propane, Usually exchanges propane, 24 hours daily"
    assert [page_fuel.about(row, k) for k in ("gas", "diesel", "refill", "exchange")] == ["Diesel, Fills propane", "24 hours daily", "24 hours daily", "Usually exchanges propane"]
    assert page_fuel.about({"has": "n", "hours": ""}) == "No diesel" and page_fuel.about({"name": "from elsewhere"}) == ""
    if places.ok() and places.by_kind(["fuel"], (43.65, -79.38), 40, 5, "d"):
        for stop, mark in (("diesel", "d"), ("refill", "p"), ("exchange", "x")):
            got = places.by_kind(page_fuel.STOPS[stop][1], (43.65, -79.38), 120, 40, mark)
            assert len(got) > 4 and all(mark in p["has"] or mark == "x" and "w" in p["has"] for p in got), (stop, len(got))
        assert any(dist_bearing(43.65, -79.38, p["lat"], p["lon"])[0] < 10 for p in places.by_kind(page_fuel.STOPS["exchange"][1], (43.65, -79.38), 40, 9, "xw"))


def test_american_list():
    """The marks of the American list go to the stations that are there; who fills propane is added, but only where places were downloaded at all."""
    import sqlite3

    import places_build
    db, told = sqlite3.connect(":memory:"), []
    db.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT, kind TEXT, address TEXT, phone TEXT, web TEXT, lat REAL, lon REAL, weight REAL, has TEXT DEFAULT '', hours TEXT DEFAULT '')")
    with places_build.lzma.open(os.path.join(os.path.dirname(places_build.__file__), "given", "fuels-us.json.xz"), "rt", encoding="utf8") as f:
        known = places_build.json.load(f)
    assert 8000 < len(known) < 60000 and all(len(r) in (3, 7) and set(r[2]) <= set("dnp") and 18 < r[0] < 72 for r in known)
    diesel, propane = next(r for r in known if r[2] == "d" and 38 < r[0] < 42), next(r for r in known if "p" in r[2] and 38 < r[0] < 42 and r[3])
    db.execute("INSERT INTO t(name, kind, address, lat, lon) VALUES ('Example Gas', 'fuel', '1 Main St, XX', ?, ?)", (diesel[0] + 0.0002, diesel[1]))
    places_build.marked(db, told.append)
    assert "d" in db.execute("SELECT has FROM t WHERE name = 'Example Gas'").fetchone()[0]
    far = db.execute("SELECT COUNT(*) FROM t WHERE ABS(lat - ?) > 3 AND address LIKE '%, %' AND lat < 40 AND lon > -90 AND kind = 'propane'", (diesel[0],)).fetchone()[0]
    db.execute("DELETE FROM t WHERE kind = 'propane'")
    db.execute("INSERT INTO t(name, kind, address, lat, lon) VALUES ('Another', 'fuel', '2 Main St, XX', ?, ?)", (propane[0] + 0.1, propane[1]))
    places_build.marked(db, told.append)
    assert db.execute("SELECT has FROM t WHERE kind = 'propane' AND name = ?", (propane[3],)).fetchone()[0] == "p" and far == 0, (propane, far)


def test_usual_chains():
    """A chain counts only in the country where it does that."""
    import sqlite3

    import places_build
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT, kind TEXT, address TEXT, has TEXT DEFAULT '')")
    rows = [("The Home Depot", "hardware", "1 Main St, Dayton, OH", "w"), ("The Home Depot", "hardware", "1 King St, Ottawa, ON", ""), ("Lowe's Home Improvement", "hardware", "2 Main St, Reno, NV", "w"), ("Lowes Foods", "supermarket", "3 Main St, Cary, NC", ""),
            ("Walmart Supercenter", "department", "4 Main St, Waco, TX", "w"), ("Walmart Garden Center", "department", "4 Main St, Waco, TX", ""), ("Canadian Tire", "department", "5 King St, Ottawa, ON", "w"), ("Canadian Tire", "department", "5 Main St, Waco, TX", ""),
            ("Lowell Street Gas", "fuel", "6 Main St, Boston, MA", "")]
    db.executemany("INSERT INTO t(name, kind, address) VALUES (?, ?, ?)", [r[:3] for r in rows])
    assert places_build.usual(db, "t") == 4 and [h for h, in db.execute("SELECT has FROM t ORDER BY id")] == [r[3] for r in rows]


def test_own_marks():
    """What the person says about a station is stronger than the list, and one that the list knows nothing about is found."""
    assert [places.merged(h, o) for h, o in (("dpw", "D"), ("n", "d"), ("w", "x"), ("xw", "X"), ("", "dpX"), ("dp", ""))] == ["pwn", "d", "x", "", "dp", "dp"]
    keep = list(places.OWN)
    try:
        places.OWN[:] = []
        a = {"lat": 45.0, "lon": -75.0, "name": "Lakeside Gas"}
        places.say(a, "d", True)
        places.say(a, "p", True)
        places.say(a, "d", False)
        assert places.OWN == [[45.0, -75.0, "Lakeside Gas", "pD"]]
        assert places.own_entry({**a, "lat": 45.001}) and not places.own_entry({**a, "lat": 45.001, "name": "Another"}) and not places.own_entry({**a, "lat": 45.01})
        places.OWN[:] = []
        if places.ok():
            here = (43.65, -79.38)
            p = next(p for p in places.by_kind(["fuel"], here, 40, 60) if "d" not in p["has"])
            q = places.by_kind(["fuel"], here, 40, 5, "d")[0]
            places.say(p, "d", True)
            places.say(q, "d", False)
            got = [x["id"] for x in places.by_kind(["fuel"], here, 40, 400, "d")]
            assert p["id"] in got and q["id"] not in got and len(got) == len(set(got))
    finally:
        places.OWN[:] = keep


def test_closed():
    """The station was closed, and the key sent the user back to it from the highway."""
    a, keep = App(), (page_fuel.feeds.route, page_fuel.places.by_kind, page_fuel.GLib.idle_add, page_fuel.search.town_at)
    shape = [(43.3 + i * 0.05, -82.05) for i in range(-3, 20)]
    a.route["shape"] = shape
    gas = [dict(station(n, d), id=i, weight=70, phone=None) for i, (n, d) in enumerate((("Behind", -0.02), ("A", 0.1), ("B", 0.2), ("C", 0.3)))]

    def route(pts, opts=None, heading=None, off_highway=False):
        km = sum(abs(p[0] - q[0]) * 111.2 for p, q in zip(pts, pts[1:]))
        return {"km": km, "s": km * 40 + 60 * (len(pts) - 2), "shape": shape, "dest": pts[-1]}, None
    page_fuel.feeds.route, page_fuel.places.by_kind = route, lambda kinds, at, reach, n, has="": list(gas)
    page_fuel.GLib.idle_add, page_fuel.search.town_at = lambda f: a.todo.append(f), lambda *at: ("Town, Ontario", 0)

    def press(do, *x):
        a.todo = []
        do(*x)
        for _ in range(100):
            if a.todo:
                break
            page_fuel.time.sleep(0.02)
        a.todo[0]()
    try:
        press(a.on_gas)
        assert a.fuel_leg()["name"] == "A" and a.fuel_leg()["goal"] == "Ottawa"                   # ahead, not the nearer one behind
        press(a.mark_closed, *a.fuel_here())
        assert a.fuel_leg()["name"] == "B" and a.fuel_leg()["goal"] == "Ottawa" and tuple(a.fuel_leg()["dest"]) == (45.42, -75.70)
        press(a.mark_closed, *a.fuel_here(), True)
        assert a.fuel_leg()["name"] == "C" and [c[3] == 0 for c in a.state["fuel_closed"]] == [False, True]
        a.state["fuel_closed"][0][3] = 1                        # hours later
        got = []
        press(a.fuel_choices, 7, got.extend)
        assert [p["name"] for p, _r, _c in got] == ["A", "C"] and all(55 < c < 65 for _p, _r, c in got) and got[0][0]["town"] == "Town"
        a.state["fuel_last"] = [gas[1]["lat"], gas[1]["lon"], "A", page_fuel.time.time() - 60]      # been there, and asked again
        a.guiding = False
        assert a.fuel_here()[2] == "A"
        a.guiding, a.route = True, {"km": 900, "s": 36000, "dest": (45.42, -75.70), "shape": shape}
        press(a.on_gas)
        assert a.fuel_leg()["name"] == "C"
    finally:
        page_fuel.feeds.route, page_fuel.places.by_kind, page_fuel.GLib.idle_add, page_fuel.search.town_at = keep


def test_there_and_on():
    a = App()
    to = {"km": 12, "s": 600, "shape": [ME, (43.35, -82.15)]}
    a.fuel_found(({"name": "Irving", "lat": 43.35, "lon": -82.15}, to))
    assert a.route is to and a.goal[2] == "Irving" and a.fuel_leg()["goal"] == "Ottawa" and "Irving, 12 kilometres" in a.said[0], a.said
    assert not a.fuel_reached()
    a.me, a.speed = (43.3503, -82.15), 0                      # at the pump
    assert a.fuel_reached() and a.asked == [(a.me, (45.42, -75.70))]
    assert a.fuel_reached() and len(a.asked) == 1            # once
    a.done({"km": 890, "s": 35000, "shape": [a.me, (45.42, -75.70)]}, None)
    assert a.route["km"] == 890 and a.goal == ((45.42, -75.70), "point", "Ottawa") and not a.fuel_leg()
    assert a.trip.driven == 7200 and a.trip.gone == 188 and a.trip.km == 890, vars(a.trip)


def test_parked_on_the_far_side_of_the_lot():
    a = App()
    a.fuel_found(({"name": "Irving", "lat": 43.35, "lon": -82.15}, {"km": 12, "s": 600, "shape": [ME, (43.35, -82.15)]}))
    a.me, a.speed = (43.3518, -82.15), 0                     # 200 m away
    assert not a.fuel_reached()
    a.fuel_still -= 30
    assert a.fuel_reached() and a.asked


def test_skipped_and_ended():
    a = App()
    a.fuel_found(({"name": "Irving", "lat": 43.35, "lon": -82.15}, {"km": 12, "s": 600, "shape": [ME, (43.35, -82.15)]}))
    a.on_gas()                                              # again: leave it out
    assert a.asked[0][1] == (45.42, -75.70)
    a.stop_guide()
    a.done({"km": 890, "s": 1, "shape": [ME, ME]}, None)
    assert a.started == 1                                   # ended meanwhile: nothing starts by itself


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok ", name)
    print("gas key tests: all passed")
