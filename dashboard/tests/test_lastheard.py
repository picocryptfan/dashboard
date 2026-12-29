"""Where ships, aircraft and stations are drawn after they were last heard, and how long they stay."""
import os
import sys
import time
import tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import lastheard as lh  # noqa: E402
import marine  # noqa: E402
from geo import dist_bearing  # noqa: E402

T = 1_800_000_000
SHIP = {"id": 1, "name": "A", "lat": 43.4, "lon": -79.25, "sog": 12.0, "cog": 90, "ts": T}
PLANE = {"id": "a", "call": "B", "lat": 43.4, "lon": -79.25, "gs": 300, "track": 0, "ground": False, "ts": T, "src": "RTL-SDR"}
CAR = {"call": "C", "lat": 43.4, "lon": -79.25, "speed": 60.0, "course": 180, "ts": T, "via": "RF", "kind": "station"}


def went(kind, o, s):
    la, lo, state, age = lh.place(kind, o, T + s)
    return state, round(dist_bearing(o["lat"], o["lon"], la, lo)[0], 1)


def test_place():
    assert went("ship", SHIP, 300) == ("heard", 0) and went("ship", SHIP, 3600) == ("guess", 22.2)
    la, lo, _s, _a = lh.place("ship", SHIP, T + 3600)
    assert abs(la - 43.4) < 0.01 and lo > -79.25                 # to the east
    assert went("ship", SHIP, 4 * 3600) == ("old", 0)       # too long for a guess: where it was heard
    assert went("ship", {**SHIP, "sog": 0.1}, 3600) == ("old", 0) and went("ship", {**SHIP, "cog": None}, 3600) == ("old", 0)
    assert went("plane", PLANE, 600) == ("guess", 92.6) and went("plane", {**PLANE, "ground": True}, 600) == ("old", 0)
    assert went("aprs", CAR, 900) == ("guess", 15.0) and went("aprs", {**CAR, "speed": None, "course": None}, 900) == ("old", 0)


def test_words():
    assert lh.words("ship", SHIP, T + 60) is None and lh.tag("heard", 5) == ""
    w = lh.words("ship", SHIP, T + 40 * 60)
    assert "Estimated" in w and "40 min ago" in w and "90°" in w and "12 kn" in w, w
    assert "Not heard for 9 h" in lh.words("ship", SHIP, T + 9 * 3600)
    assert lh.tag("guess", 720) == ", estimated, 12 min" and lh.tag("old", 5 * 3600) == ", 5 h ago" and lh.how_old(3 * 86400) == "3 days"


def test_no_collision_warning_from_a_guess():
    at = lh.place("ship", SHIP, T + 1800)
    assert at[2] == "guess" and marine.cpa(at[:2], 5, 270, SHIP, T + 1800) is None
    assert lh.FRESH["ship"] <= marine.AIS_OLD_S


def test_how_long_they_stay():
    old = {i: {**SHIP, "id": i, "ts": T - i * 3600} for i in range(100)}
    assert len(lh.kept("ship", old, "always", T)) == 100 and len(lh.kept("ship", old, "day", T)) == 25 and len(lh.kept("ship", old, "hour", T)) == 2
    many = {i: {**SHIP, "ts": T - i} for i in range(900)}
    k = lh.kept("ship", many, "always", T)
    assert len(k) == lh.MOST["ship"] and max(k) == lh.MOST["ship"] - 1                                  # the newest
    p = {"a": {**PLANE, "ts": T - 300, "src": "adsb.lol"}, "b": {**PLANE, "ts": T - 300}, "c": {**PLANE, "ts": T - 20, "src": "adsb.lol"}}
    assert set(lh.kept("plane", p, "always", T, live=lambda o: o["src"] == "adsb.lol")) == {"b", "c"}   # landed or gone, says the internet
    assert set(lh.kept("plane", p, "always", T)) == {"a", "b", "c"}                                     # without internet nobody can tell


def test_over_a_restart():
    f = os.path.join(tempfile.mkdtemp(), "x.json")
    lh.save({"ship": {1: SHIP, 2: {"id": 2, "name": "no position"}}, "plane": {"a": PLANE}, "aprs": {"C": CAR}}, f)
    got = lh.load("always", f, T + 60)
    assert got == {"ship": {1: SHIP}, "plane": {"a": PLANE}, "aprs": {"C": CAR}}, got
    assert not lh.load("hour", f, T + 9000)["ship"]
    open(f, "w").write('{"ship": [[1, {"ts": "x"}]], "plane": 5}')
    assert lh.load("always", f, T) == {"ship": {}, "plane": {}, "aprs": {}}
    assert lh.load("always", f + "none", T)["ship"] == {}


def test_ship_ends_at_the_shore():
    """An estimate must not put a ship on land."""
    coast = lambda la, lo: lo > -79.0                    # everything east of here is land
    assert 30 < lh.free_way(43.5, -79.5, 90, 200, coast) < 41 and lh.free_way(43.5, -79.5, 270, 200, coast) == 200
    assert lh.free_way(43.5, -78.5, 90, 200, coast) == lh.RIVER_KM          # heard on a river or in a harbour
    s = {"lat": 43.5, "lon": -79.2, "cog": 0, "sog": 20.0, "ts": T, "id": 1}         # Lake Ontario, straight at the north shore
    lh.place("ship", s, T + 7200)
    end = time.monotonic() + 20
    while None in lh._shore.values() and time.monotonic() < end:
        time.sleep(0.05)
    la, lo, state, _age = lh.place("ship", s, T + 7200)
    assert state == "guess" and 43.6 < la < 43.85 and not lh.on_land(la, lo), la
    assert "up to the shore" in lh.words("ship", s, T + 7200) and "up to the shore" not in lh.words("ship", s, T + 1200)
    t = time.monotonic()
    for _ in range(1000):
        lh.place("ship", s, T + 7200)
    assert time.monotonic() - t < 0.2                    # it is asked for every ship in every picture


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_") and callable(f):
            f()
    print("lastheard tests: all passed")
