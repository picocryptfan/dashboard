"""Dangers on the way: marked by the user or reported by the authorities, with a warning when we get close to one.

Works without internet: own marks and the last reports are files on the tablet. No GTK in here, and positions and times
come from outside, so it can be tested.

A hazard is a dict: id, kind (KINDS), pts [[lat, lon], ...] (more than one: a stretch of road), radius_m, name, note,
ts (when marked or reported). Own marks also have: warn_km (own choice), depth_m, until (when it should be checked).
Reports (reports.py) also have: source, area (True: pts go around it), no (the same for all places of one message), end,
blocks (closed to all), trucks (closed to heavy trucks), quiet (shown, but no warning).
"""
import math
import os
import time

import numpy as np

import store
from areas import _flat, _to_segment
from geo import dist_bearing, km_apart

FILE = os.path.expanduser("~/.local/share/gridsquare/hazards.json")
DAY = 86400
# key: (name, icon, where it matters, warn from km, days until it should be checked, whether it closes the road)
KINDS = {
    "closed": ("Road closed", "block", "road", 2, 7, True),
    "flood": ("Flooded road", "flood", "road", 2, 3, True),
    "washout": ("Washout or bridge out", "landslide", "road", 2, 30, True),
    "roadwork": ("Road work", "construction", "road", 1, 14, False),
    "obstacle": ("Tree or obstacle on the road", "park", "road", 1, 2, False),
    "ice": ("Ice or bad road", "ac_unit", "road", 1.5, 2, False),
    "animals": ("Animals on the road", "pets", "road", 1.5, 60, False),
    "fire": ("Wildfire", "local_fire_department", "all", 15, 3, False),
    "shallow": ("Shallow entrance", "waves", "water", 2, 0, False),
    "rock": ("Rock or wreck", "warning", "water", 1, 0, False),
    "debris": ("Log or debris in the water", "water", "water", 2, 3, False),
    "gear": ("Fishing gear or nets", "phishing", "water", 1, 14, False),
    "buoy": ("Buoy missing or moved", "anchor", "water", 2, 60, False),
    "danger": ("Other danger", "warning", "all", 1, 14, False),
    # only in the Coast Guard's reports
    "aid": ("Buoy or light", "anchor", "water", 1, 0, False),
    "notice": ("Notice to ships", "directions_boat", "water", 1, 0, False),
}
OWN = [k for k in KINDS if k not in ("aid", "notice")]          # what can be marked
OLD = {"coastguard": 30 * DAY}      # reports fetched longer ago than this don't sound a warning any more, but stay on the map
MARGIN_M = 0.5              # water wanted under the keel
SPARE_M = 1.0               # a route keeps off places with less than this under the keel at the lowest tide
AVOID = ("shallow", "rock", "debris", "gear", "danger")         # what a boat's route goes around


def title(h):
    return h.get("name") or KINDS[h["kind"]][0]


def distance_m(h, lat, lon):
    """Metres from a place to the hazard's edge; 0 inside."""
    pts = _flat(h["pts"], lat, lon)
    if h.get("area"):
        ring = pts[1:] + pts[:1]
        if sum((a[1] > 0) != (b[1] > 0) and a[0] - a[1] * (b[0] - a[0]) / (b[1] - a[1]) > 0 for a, b in zip(pts, ring)) % 2:
            return 0.0
        pts = pts + pts[:1]
    d = math.hypot(*pts[0]) if len(pts) == 1 else min(_to_segment(a, b) for a, b in zip(pts, pts[1:]))
    return max(0.0, d - h.get("radius_m", 0))


def middle(h):
    return tuple(h["pts"][len(h["pts"]) // 2])


def box(h):
    """(south, west, north, east) of all of it."""
    la, lo, r = [p[0] for p in h["pts"]], [p[1] for p in h["pts"]], h.get("radius_m", 0) / 111_000
    return min(la) - r, min(lo) - 2 * r, max(la) + r, max(lo) + 2 * r


def warn_m(h):
    return (h.get("warn_km") or KINDS[h["kind"]][3]) * 1000


def along(h, parts=(0.5, 0.15, 0.85, 0.3, 0.7)):
    """Places on a closed stretch, for the router to keep off: one alone can be driven around on the same road."""
    n = len(h["pts"]) - 1
    return list(dict.fromkeys(tuple(h["pts"][round(n * x)]) for x in parts))


def closes(h, heavy=False):
    """Whether nobody gets through; heavy: for a heavy truck."""
    return h.get("blocks", KINDS[h["kind"]][5]) or heavy and h.get("trucks", False)


def deep_enough(h, draft):
    """A shallow place with a known depth that this boat passes over with room to spare, also at the lowest tide."""
    return bool(draft) and h["kind"] == "shallow" and h.get("depth_m") is not None and h["depth_m"] >= draft + SPARE_M


def in_the_way(h, now, draft=None):
    """Whether a boat's route should keep off it. Shallow places with a known depth count for the boat's draft."""
    if h["kind"] not in AVOID or h.get("end") is not None and now > h["end"] or to_check(h, now) or not matters(h, "boat"):
        return False
    if h["kind"] == "shallow" and h.get("depth_m") is not None and draft:
        return not deep_enough(h, draft)
    return not h.get("quiet")


def to_check(h, now):
    """An own mark that may be out of date: it stays on the map, but is silent until someone says it's still there."""
    return bool(h.get("until")) and now > h["until"]


def matters(h, mode):
    """Whether it concerns someone who goes by car, boat or on foot."""
    where = "water" if h.get("source") == "coastguard" else KINDS[h["kind"]][2]
    return where == "all" or (where == "water") == (mode == "boat")


class Hazards:
    def __init__(self, path=FILE):
        self.path = path
        self.mine = store.read_json(path, [], precious=True)
        self.reports = {}           # source -> {"at": when fetched, "items": [...]}
        self.draft = None           # of the boat (m): shallow places that are deep enough for it stay silent
        self.told = {}              # id -> True: warned, and not far away since

    # ---------------- own marks
    def save(self):
        store.write_json(self.path, self.mine, precious=True, indent=1)

    def add(self, kind, lat, lon, now=None, **more):
        now = now or time.time()
        days = KINDS[kind][4]
        h = {"id": f"m{1 + max([int(m['id'][1:]) for m in self.mine], default=0)}", "kind": kind,
             "pts": [[round(lat, 6), round(lon, 6)]], "radius_m": 0, "ts": now, **more}
        if days:
            h["until"] = now + days * DAY
        self.mine.append(h)
        self.told[h["id"]] = True       # no warning about what was marked right here, right now
        self.save()
        return h

    def change(self, h, **what):
        h.update(what)
        self.save()

    def still_there(self, h, now=None):
        days = KINDS[h["kind"]][4]
        self.change(h, until=(now or time.time()) + days * DAY if days else None)

    def remove(self, h):
        self.mine = [m for m in self.mine if m["id"] != h["id"]]
        self.told.pop(h["id"], None)
        self.save()

    # ---------------- reports
    def set_reports(self, source, got, now=None):
        """got: {"at": when fetched, "items": [...]}, as reports.py saves it."""
        now = now or time.time()
        items = [{**h, "box": box(h)} for h in got.get("items", ()) if h.get("end") is None or h["end"] > now]
        self.reports = {**self.reports, source: {**got, "items": items}}

    def fetched(self, h):
        """When the source of this report was last asked."""
        return self.reports.get(h.get("source"), {}).get("at", 0)

    def all(self):
        return self.mine + [h for s in self.reports.values() for h in s["items"]]

    def live(self, h, now):
        """Whether it may sound a warning and close a road."""
        if h.get("source"):
            return now - self.fetched(h) < OLD.get(h["source"], 3 * DAY) and (h.get("end") is None or now < h["end"])
        return not to_check(h, now)

    # ---------------- warnings
    def update(self, now, lat, lon, kmh=None, course=None, mode="car"):
        """[(hazard, metres)] to warn about at this new position: each once, until we have been well away from it."""
        found, near = [], set()
        for h in self.all():
            if h.get("quiet"):
                continue
            la, lo = h["pts"][0]
            if abs(la - lat) > 1.5 or abs(lo - lon) > 3:            # over 150 km away
                continue
            limit, key = warn_m(h), h.get("no") or h["id"]          # one message: one warning
            d = distance_m(h, lat, lon)
            if d < limit * 1.5 + 300:
                near.add(key)
            if d > limit or key in self.told or not self.live(h, now) or not matters(h, mode) or deep_enough(h, self.draft):
                continue
            if d > 150 and kmh is not None and kmh > 5 and course is not None:
                p = min(h["pts"], key=lambda p: km_apart(lat, lon, *p))
                off = abs((dist_bearing(lat, lon, *p)[1] - course + 180) % 360 - 180)
                if off > 70:            # going past or away from it
                    continue
            found.append((d, key, h))
        self.told = {k: True for k in self.told if k in near}
        out = []
        for d, key, h in sorted(found, key=lambda x: x[:2]):
            if key not in self.told:
                self.told[key] = True
                out.append((h, d))
        return out

    def in_the_way(self, box, now, draft=None):
        """The dangers in (south, west, north, east) that a boat's route should keep off."""
        s, w, n, e = box
        out = []
        for h in self.all():
            a, b, c, d = h.get("box") or globals()["box"](h)
            if c > s and a < n and d > w and b < e and in_the_way(h, now, draft):
                out.append(h)
        return out

    def on_route(self, shape, now, mode="car", within_m=60, only=None):
        """[(hazard, km from the start)] that lie on a route, in the order they come. only: look at these, whatever they are."""
        way = np.asarray(shape, float)
        k = math.cos(math.radians(way[:, 0].mean()))
        flat = way * (111_195, 111_195 * k)                     # metres
        a, b = flat[:-1], flat[1:]
        km = np.concatenate([[0], np.cumsum(np.hypot(*(b - a).T))]) / 1000
        low, high = np.minimum(a, b), np.maximum(a, b)
        s, w, n, e = *flat.min(0), *flat.max(0)
        out = []
        for h in self.all() if only is None else only:
            reach = max(within_m, h.get("radius_m", 0))
            p = np.asarray(h["pts"], float) * (111_195, 111_195 * k)
            (y0, x0), (y1, x1) = p.min(0) - reach, p.max(0) + reach
            if y1 < s or y0 > n or x1 < w or x0 > e or only is None and (
                    h.get("quiet") and h.get("source") == "coastguard" or not matters(h, mode) or not self.live(h, now)):
                continue
            near = np.flatnonzero((high[:, 0] >= y0) & (low[:, 0] <= y1) & (high[:, 1] >= x0) & (low[:, 1] <= x1))
            if not len(near):
                continue
            if h.get("area"):
                if distance_m(h, *shape[0]) == 0:           # it starts inside
                    out.append((h, 0.0))
                    continue
                p = np.concatenate([p, p[:1]])
            step, long = 0, 0
            if len(p) > 1:                          # a stretch of road: a place every 50 m or so
                part = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(p, axis=0).T))])
                long = part[-1]
                at = np.linspace(0, long, int(min(400, max(3, long / 50))))
                step = at[1]
                p = np.stack([np.interp(at, part, p[:, 0]), np.interp(at, part, p[:, 1])], 1)
            u, v = a[near][None], (b - a)[near][None]
            t = np.clip(((p[:, None] - u) * v).sum(2) / np.maximum((v ** 2).sum(2), 1e-9), 0, 1)
            hit = np.hypot(*np.moveaxis(p[:, None] - u - t[..., None] * v, 2, 0)) < reach
            touched = hit.any(1)
            # a road that is only crossed touches the route for a moment; one it follows, for longer
            if touched.any() and (len(p) == 1 or mode == "boat" or touched.sum() * step >= min(4 * within_m + 60, long * 0.6)):
                out.append((h, float(km[near[hit.any(0).argmax()]])))
        return sorted(out, key=lambda x: x[1])

    def closed_places(self, a, b, now, heavy=False, most=40):
        """Places the router must keep off, around the way from a to b."""
        km = km_apart(*a, *b)
        out = []
        for h in self.all():
            if self.live(h, now) and closes(h, heavy):
                p = middle(h)
                d = km_apart(*a, *p) + km_apart(*b, *p) - km
                if d < max(30, km * 0.5) and km_apart(*a, *p) > 0.1 and km_apart(*b, *p) > 0.1:
                    out.append((d, h))
        return [h for _d, h in sorted(out, key=lambda x: x[0])[:most]]


# ------------------------------------------------------------------ water over a shallow place
def tide_at(events, t):
    """Height (m) at time t between the highs and lows [(seconds, m)]: a half cosine from one to the next, or None."""
    for (t0, h0), (t1, h1) in zip(events, events[1:]):
        if t0 <= t <= t1:
            return (h0 + h1) / 2 + (h0 - h1) / 2 * math.cos(math.pi * (t - t0) / (t1 - t0))
    return None


def enough_water(events, depth_m, need_m, now, hours=24):
    """[(from, to)] in the next hours when depth plus tide is at least need_m."""
    out, start = [], None
    for t in range(int(now), int(now + hours * 3600) + 1, 300):
        tide = tide_at(events, t)
        ok = tide is not None and depth_m + tide >= need_m
        if ok and start is None:
            start = t
        elif not ok and start is not None:
            out.append((start, t))
            start = None
    if start is not None:
        out.append((start, t))
    return out
