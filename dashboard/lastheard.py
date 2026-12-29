"""Ships, aircraft and APRS stations after they were last heard. They stay on the map: for a while where they should be by now, going by their
last course and speed, later where they were last heard. Either way the map says so, with the age. Never used for collision warnings:
marine.cpa takes nothing older than ten minutes."""
import math
import os
import queue
import threading
import time
from functools import lru_cache

import store
import units
from geo import destination

FRESH = {"plane": 60, "ship": 600, "aprs": 600}             # s: so long it counts as heard now
GUESS = {"plane": 1800, "ship": 3 * 3600, "aprs": 1800}     # s: so long course and speed say something; a car turns sooner than a ship
MOVES = {"plane": 40, "ship": 0.5, "aprs": 5}               # kn, kn, km/h: slower ones stay where they are
MOST = {"plane": 300, "ship": 500, "aprs": 1500}            # the newest ones; the map must stay quick
FILE = os.path.expanduser("~/.cache/gridsquare/last-heard.json")
KEEP = [("hour", "1 hour"), ("day", "1 day"), ("always", "Always")]
KEEP_S = {"hour": 3600, "day": 86400}


def motion(kind, o):
    """(course, km/h) or None if it stands still or didn't say"""
    c, v = {"plane": ("track", "gs"), "ship": ("cog", "sog"), "aprs": ("course", "speed")}[kind]
    if o.get(c) is None or (o.get(v) or 0) <= MOVES[kind] or o.get("ground"):
        return None
    return o[c], o[v] * (1 if kind == "aprs" else 1.852)


# ------------------------------------------------------------------ an estimated ship ends at the shore
RIVER_KM = 3            # a ship that was heard where the coarse outline has land is in a harbour or on a river, which soon turns
_shore, _ask = {}, queue.SimpleQueue()


@lru_cache(64)
def _land(lat, lon):
    """The dry land in the square of one degree, by the world's outline (about 1 km fine)."""
    import soundings
    o = soundings._outlines()
    return soundings.cover(o["land"], lat, lon, 0) & ~soundings.cover(o["lakes"], lat, lon, 0)


def on_land(lat, lon):
    la, lo = math.floor(lat), math.floor((lon + 180) % 360 - 180)
    m = _land(la, lo)
    n = len(m)
    return bool(m[min(n - 1, int((la + 1 - lat) * n)), min(n - 1, int(((lon + 180) % 360 - 180 - lo) * n))])


def free_way(lat, lon, course, most, land=on_land, step=0.8):
    """So many km a ship can go on this course before it meets land, at most `most`."""
    if land(lat, lon):
        return min(most, RIVER_KM)
    km = 0.0
    while km < most:
        if land(*destination(lat, lon, course, min(most, km + step))):
            return km
        km += step
    return most


def _work():
    while True:
        k = _ask.get()
        try:
            _shore[k] = free_way(*k)
        except Exception:                       # no outline here: as before, without an end
            _shore[k] = k[3]
        if len(_shore) > 3000:
            for old in list(_shore)[:1000]:
                _shore.pop(old, None)


def _limit(o, m):
    """The free way of this ship if it is known, else None; it is worked out beside the drawing, once for each report."""
    k = (round(o["lat"], 4), round(o["lon"], 4), round(m[0]), round(m[1] * GUESS["ship"] / 3600, 1))
    if k not in _shore:
        _shore[k] = None
        if not getattr(_limit, "runs", None):
            _limit.runs = threading.Thread(target=_work, daemon=True)
            _limit.runs.start()
        _ask.put(k)
    return _shore.get(k)


def place(kind, o, now=None):
    """(lat, lon, state, age in s). state: heard, guess (where it should be by now) or old (where it was last heard)"""
    age = max(0.0, (now or time.time()) - o.get("ts", 0)) if o.get("ts") else 0.0
    if age <= FRESH[kind]:
        return o["lat"], o["lon"], "heard", age
    m = motion(kind, o) if age <= GUESS[kind] else None
    if not m:
        return o["lat"], o["lon"], "old", age
    km = m[1] * age / 3600
    if kind == "ship":
        free = _limit(o, m)
        km = km if free is None else min(km, free)
    return *destination(o["lat"], o["lon"], m[0], km), "guess", age


def how_old(age):
    return f"{age:.0f} s" if age < 60 else f"{age / 60:.0f} min" if age < 5400 else f"{age / 3600:.0f} h" if age < 2 * 86400 else f"{age / 86400:.0f} days"


def tag(state, age):
    """What stands behind the name on the map."""
    return "" if state == "heard" else f", estimated, {how_old(age)}" if state == "guess" else f", {how_old(age)} ago"


def words(kind, o, now=None):
    """The line in the card, or None while it is heard."""
    _lat, _lon, state, age = place(kind, o, now)
    if state == "guess":
        c, v = motion(kind, o)
        speed = f"{v / 1.852:.0f} kn" if kind != "aprs" else units.fast(v)
        end = _limit(o, (c, v)) if kind == "ship" else None
        shore = ", up to the shore" if end is not None and end < v * age / 3600 else ""
        return f"<b>Estimated position.</b> Last heard {how_old(age)} ago; this is where {c:.0f}° at {speed} would have taken it{shore}"
    if state == "old":
        return f"<b>Not heard for {how_old(age)}.</b> It was here then"
    return None


def kept(kind, things, keep, now=None, live=lambda o: False):
    """{key: thing} without those that are too old for the setting and beyond the newest MOST. live(o): a running internet feed would
    still have it if it were there, so it is gone."""
    now, most = now or time.time(), KEEP_S.get(keep, float("inf"))
    out = {k: o for k, o in things.items() if now - o.get("ts", 0) <= FRESH[kind] or (now - o.get("ts", 0) <= most and not live(o))}
    if len(out) > MOST[kind]:
        out = dict(sorted(out.items(), key=lambda x: -x[1].get("ts", 0))[:MOST[kind]])
    return out


def save(groups, path=FILE):
    """groups: {kind: {key: thing}}. What was heard outlives a restart."""
    store.write_json(path, {k: [[key, o] for key, o in list(g.items()) if o.get("ts") and "lat" in o] for k, g in groups.items()})


def load(keep, path=FILE, now=None):
    now, d = now or time.time(), store.read_json(path) or {}
    out = {}
    for kind in FRESH:
        try:
            out[kind] = kept(kind, {key: o for key, o in d.get(kind, []) if o["ts"] <= now and abs(o["lat"]) <= 90}, keep, now)
        except (TypeError, KeyError, ValueError):           # damaged: without them, then
            out[kind] = {}
    return out
