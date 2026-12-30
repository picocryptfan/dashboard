"""What a boat goes under: bridges, power lines and pipes over the water, with the height that the official charts give for them.

Heights on charts count from high water, so at any other time there is more room. American waters: NOAA has these things as lists, one
question does for some 50 km. Canadian waters: the chart server is asked for a small box at each bridge that the street map knows
(marine.BRIDGES); of power lines away from bridges nothing is known there. What came is kept in ~/.cache/gridsquare/overhead.db.
Not for navigation: a height that isn't on the chart is said to be unknown, never guessed."""
import contextlib
import gzip
import hashlib
import http.client
import json
import math
import os
import re
import sqlite3
import time
import urllib.parse
import urllib.request

import numpy as np
from scipy.sparse import coo_array
from scipy.sparse.csgraph import connected_components

import bigtiles
import govpace
import rocks
from geo import tile_x, tile_y
from store import UA

NOAA = "https://encdirect.noaa.gov/arcgis/rest/services/encdirect/"
BANDS = ("enc_berthing", "enc_harbour", "enc_approach")         # the better chart first
FILE = os.path.expanduser("~/.cache/gridsquare/overhead.db")
Z, SPOT_Z = rocks.Z, 15     # the tiles by which they are kept: American ones; and the small box at a Canadian bridge
MOST = rocks.MOST
OLD = 365 * 86400
LAYERS = re.compile(r"\.(Bridge|Cable_Overhead|Pipeline_Overhead|Conveyor)_(line|area)$", re.I)
KINDS = {"BRIDGE": "Bridge", "CBLOHD": "Power line", "PIPOHD": "Pipe", "CONVYR": "Conveyor"}
OF_LAYER = {"bridge": "BRIDGE", "cable_overhead": "CBLOHD", "pipeline_overhead": "PIPOHD", "conveyor": "CONVYR"}
OPENS = re.compile(r"\b(opening|swing|lifting|bascule|pontoon|draw)\b", re.I)
SPARE_M = {"Power line": 5.0}       # electricity jumps: less room than this under a power line is worth a warning
SPARE = 0.5                         # under anything else
BESIDE_M = 60               # the spans of one bridge lie closer together than this
SAME_KM = 0.12              # crossed so close together it is one thing: the two edges of a bridge, or its place on two charts


# ------------------------------------------------------------------ asking
def _json(url, q, timeout):
    try:
        with urllib.request.urlopen(urllib.request.Request(url + "?" + urllib.parse.urlencode(q), headers={"User-Agent": UA, "Accept-Encoding": "gzip"}), timeout=timeout) as r:
            data = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                data = gzip.decompress(data)
        got = json.loads(data)
        if not isinstance(got, dict) or "error" in got:
            raise ValueError("refused")
        return got
    except (http.client.HTTPException, ValueError, EOFError) as err:
        raise OSError(f"no proper answer about bridges: {err!r}"[:200]) from err


def _number(text):
    v = rocks._number(text)
    return v if v is not None and 0 < v < 500 else None


def _words(text):
    return "" if text in (None, "", "Null", "Unknown") else str(text)[:60]


def read(kind, a, g, band, ident):
    """One of the chart's things as a dict, or None: id, kind, name, opens, clear (m above high water, of a bridge that opens: closed; None = not on the chart),
    clear_open, pts, area, band."""
    lines = g.get("rings") or g.get("paths") or []
    if kind not in KINDS or not lines:
        return None
    what = _words(a.get("CATCBL"))
    clear = _number(a.get("VERCLR")) or _number(a.get("VERCCL"))
    safe = _number(a.get("VERCSA"))             # of a power line: what may stand under it, not where it hangs
    return {"id": ident, "kind": "Cable" if kind == "CBLOHD" and what and "power" not in what else KINDS[kind], "name": _words(a.get("OBJNAM")),
            "opens": kind == "BRIDGE" and bool(OPENS.search(_words(a.get("CATBRG"))) or _number(a.get("VERCCL"))), "clear": min((x for x in (clear, safe) if x), default=None),
            "clear_open": _number(a.get("VERCOP")), "band": band, "area": "rings" in g, "pts": [[(round(p[1], 6), round(p[0], 6)) for p in line] for line in lines if len(line) > 1]}


def _box(s, w, n, e, size):
    return {"f": "json", "geometry": json.dumps({"xmin": w, "ymin": s, "xmax": e, "ymax": n}), "geometryType": "esriGeometryEnvelope", "sr": 4326, "tolerance": 0,
            "mapExtent": f"{w},{s},{e},{n}", "imageDisplay": f"{size[0]},{size[1]},96", "returnGeometry": "true"}


_layers = {}


def layers_of(service, timeout):
    """ "87,88,141": the numbers under which this service has bridges and the like. They change now and then, so they are asked for, once a run."""
    if service not in _layers:
        _layers[service] = ",".join(str(x["id"]) for x in _json(f"{NOAA}{service}/MapServer", {"f": "json"}, timeout).get("layers", ()) if LAYERS.search(x.get("name", "")))
    return _layers[service]


def ask_us(s, w, n, e, timeout=30):
    """All of it in this box, of three sorts of American charts. Raises OSError."""
    until, out = time.monotonic() + timeout, []
    for band, service in enumerate(BANDS):
        ids = layers_of(service, max(2, until - time.monotonic()))
        if not ids:
            continue
        got = _json(f"{NOAA}{service}/MapServer/identify", {**_box(s, w, n, e, (1024, 1024)), "layers": f"all:{ids}"}, max(2, until - time.monotonic())).get("results")
        if not isinstance(got, list):
            raise OSError("no proper answer about bridges: no list")
        for x in got:
            m, a = LAYERS.search(x.get("layerName") or ""), x.get("attributes") or {}
            r = m and read(OF_LAYER[m[1].lower()], a, x.get("geometry") or {}, band, f"US {service} {a.get('DSNM')} {hashlib.sha1(json.dumps([a, x.get('geometry')], sort_keys=True).encode()).hexdigest()[:16]}")
            if r:
                out.append(r)
    return out


WRITTEN = {"Vertical clearance": "VERCLR", "Vertical clearance, closed": "VERCCL", "Vertical clearance, open": "VERCOP", "Vertical clearance, safe": "VERCSA", "Object name": "OBJNAM",
           "Category of bridge": "CATBRG", "Category of cable": "CATCBL"}


def ask_ca(s, w, n, e, timeout=30, urgent=True):
    """The same from the Canadian chart server, for a small box. Raises OSError."""
    size = max(1, round((e - w) * 111_320 * math.cos(math.radians((s + n) / 2)))), max(1, round((n - s) * 110_570))         # 1 m a dot: all charts
    govpace.turn(urgent)
    got = _json(rocks.URL, {**_box(s, w, n, e, size), "layers": "all:1", "tolerance": 1}, timeout).get("results")
    if not isinstance(got, list):
        raise OSError("no proper answer about bridges: no list")
    out = []
    for x in got:
        a = {WRITTEN.get(k, k): v for k, v in (x.get("attributes") or {}).items()}
        scale = rocks._number(a.get("compilationScale")) or 1e6
        r = read(a.get("objectType"), a, x.get("geometry") or {}, 0 if scale <= 8000 else 1 if scale <= 30_000 else 2, f"CA {a.get('cellName')} {a.get('rcid')}")
        if r:
            out.append(r)
    return out


# ------------------------------------------------------------------ keeping
def _open(write=False):
    if write:
        os.makedirs(os.path.dirname(FILE), exist_ok=True)
    db = sqlite3.connect(FILE if write else f"file:{urllib.parse.quote(FILE)}?mode=ro", uri=not write, timeout=20)
    if write:
        db.executescript("CREATE TABLE IF NOT EXISTS asked (who TEXT, x INT, y INT, at REAL, PRIMARY KEY (who, x, y)) WITHOUT ROWID;"
                         "CREATE TABLE IF NOT EXISTS things (id TEXT PRIMARY KEY, s REAL, w REAL, n REAL, e REAL, thing TEXT);CREATE INDEX IF NOT EXISTS south ON things (s);")
    return contextlib.closing(db)


def saved(keys, who, now=None):
    """Those of these tiles that were asked for and aren't too old."""
    if not keys or not os.path.exists(FILE):
        return set()
    xs, ys = [k[0] for k in keys], [k[1] for k in keys]
    try:
        with _open() as db:
            return {(x, y) for x, y in db.execute("SELECT x, y FROM asked WHERE who = ? AND x BETWEEN ? AND ? AND y BETWEEN ? AND ? AND at > ?",
                                                  (who, min(xs), max(xs), min(ys), max(ys), (now or time.time()) - OLD))} & set(keys)
    except sqlite3.Error:
        return set()


def _bounds(x0, y0, x1, y1, z):
    def lat(y):
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / (1 << z)))))
    return lat(y1 + 1), x0 / (1 << z) * 360 - 180, lat(y0), (x1 + 1) / (1 << z) * 360 - 180


def fetch(keys, who, timeout=30, urgent=True):
    """Everything over the water in the smallest block of tiles that has all of these. Raises OSError."""
    x0, x1, y0, y1 = min(k[0] for k in keys), max(k[0] for k in keys), min(k[1] for k in keys), max(k[1] for k in keys)
    s, w, n, e = _bounds(x0, y0, x1, y1, Z if who == "US" else SPOT_Z)
    got, now = ask_us(s, w, n, e, timeout) if who == "US" else ask_ca(s, w, n, e, timeout, urgent), time.time()
    rows = []
    for r in got:
        la, lo = [p[0] for line in r["pts"] for p in line], [p[1] for line in r["pts"] for p in line]
        if la:
            rows.append((r["id"], min(la), min(lo), max(la), max(lo), json.dumps(r, separators=(",", ":"))))
    try:
        with _open(True) as db, db:
            db.execute("DELETE FROM things WHERE s >= ? AND n <= ? AND w >= ? AND e <= ? AND id LIKE ?", (s, n, w, e, who + " %"))
            db.executemany("INSERT OR REPLACE INTO things VALUES (?, ?, ?, ?, ?, ?)", rows)
            db.executemany("INSERT OR REPLACE INTO asked VALUES (?, ?, ?, ?)", [(who, x, y, now) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)])
    except sqlite3.Error as err:
        raise OSError(f"bridges not saved: {err}") from err


def spots(places):
    """The small boxes of these places (lat, lon)."""
    return list(dict.fromkeys((tile_x(lo, SPOT_Z), tile_y(la, SPOT_Z)) for la, lo in places))


def get(keys, places=(), seconds=15, most=6, urgent=True):
    """Fetch what isn't saved yet: keys: tiles of a route, places: Canadian bridges on it. True if something came."""
    until, got = time.monotonic() + seconds, False
    us = [k for k in keys if "US" in rocks.whose(*_bounds(*k, *k, Z))]
    ca = [k for k in spots(places) if "CA" in rocks.whose(*_bounds(*k, *k, SPOT_Z))]
    for who, want, url, across in (("US", us, NOAA, MOST), ("CA", ca, rocks.URL, 2)):
        have = saved(want, who)
        for part in bigtiles.blocks([(Z if who == "US" else SPOT_Z, *k) for k in want if k not in have], across)[:most]:
            left = until - time.monotonic()
            if left < 2 or not govpace.there(url, ours=who == "CA"):
                break
            try:
                fetch([k[1:] for k in part], who, left, urgent)
            except OSError:
                break
            got = True
    return got


# ------------------------------------------------------------------ using
def near(s, w, n, e):
    """Everything known over the water in this box."""
    if not os.path.exists(FILE):
        return []
    try:
        with _open() as db:
            return [json.loads(t) for t, in db.execute("SELECT thing FROM things WHERE s <= ? AND n >= ? AND w <= ? AND e >= ?", (n, s, e, w))]
    except (sqlite3.Error, ValueError):
        return []


def fits(r, air):
    """Does a boat of this height go under it? True, "tight", "opens" (only when it opens), "unknown", or False."""
    if r["clear"] is None:
        return "unknown"
    if air < r["clear"] - SPARE_M.get(r["kind"], SPARE):
        return "unknown" if r.get("some") else True
    if r["opens"] and (r["clear_open"] is None or air < r["clear_open"] - SPARE):
        return "opens"
    return "tight" if air < r["clear"] else False


def _cut(pts, lines):
    """How far along the route (km) it crosses these lines."""
    out, km = [], 0.0
    p = np.concatenate([np.asarray(x[:-1], float) for x in lines])
    v = np.concatenate([np.diff(np.asarray(x, float), axis=0) for x in lines])
    for (y1, x1), (y2, x2) in zip(pts, pts[1:]):
        k = math.cos(math.radians((y1 + y2) / 2))
        dy, dx = y2 - y1, x2 - x1
        det = dy * v[:, 1] - dx * v[:, 0]
        det[det == 0] = np.inf
        t = ((p[:, 0] - y1) * v[:, 1] - (p[:, 1] - x1) * v[:, 0]) / det
        u = ((p[:, 0] - y1) * dx - (p[:, 1] - x1) * dy) / det
        long = math.hypot(dy, dx * k) * 111.195
        out += (km + long * t[np.isfinite(det) & (t >= 0) & (t <= 1) & (u >= -1e-9) & (u <= 1 + 1e-9)]).tolist()
        km += long
    return sorted(out)


def _bridges(s, w, n, e):
    """What is known in this box, with the pieces of one bridge joined: ([thing with join: its share of the gaps to its neighbours], which bridge each is part of)."""
    all_ = near(s, w, n, e)
    if not all_:
        return [], np.zeros(0, int)
    k = np.array([111_195, 111_195 * math.cos(math.radians((s + n) / 2))])
    pts = [np.concatenate([np.asarray(line, float) for line in r["pts"]]) for r in all_]
    low, high = np.array([p.min(0) for p in pts]) * k - BESIDE_M / 2, np.array([p.max(0) for p in pts]) * k + BESIDE_M / 2
    sort = np.array([f"{r['kind']} {r['band']}" for r in all_])
    pairs = [[], []]
    for r in all_:
        r["join"] = []
    for i, r in enumerate(all_):
        for j in (np.flatnonzero((low[i + 1:] <= high[i]).all(1) & (high[i + 1:] >= low[i]).all(1) & (sort[i + 1:] == sort[i])) + i + 1).tolist():
            far = np.hypot(*((pts[i][:, None] - pts[j][None]) * k).transpose(2, 0, 1))
            p, q = np.unravel_index(far.argmin(), far.shape)
            pairs[0].append(i)
            pairs[1].append(j)
            if 0 < far[p, q] <= 1.5 * BESIDE_M:             # a pillar stands in the gap: each has its half of it
                mid = (pts[i][p] + pts[j][q]) / 2
                r["join"].append([tuple(pts[i][p]), tuple(mid)])
                all_[j]["join"].append([tuple(pts[j][q]), tuple(mid)])
    return all_, connected_components(coo_array((np.ones(len(pairs[0])), pairs), (len(all_),) * 2), directed=False)[1]


def crossed(pts, known=(), air=None, slack_m=0):
    """What a route goes under, in its order: dicts as from read() with km, and some: True when a part of it has no height on the chart. known: where else
    (km from its start) a bridge is known to be, from the street map: without a height, if the chart has none there. slack_m: how exact the route is: when a
    span where a boat of this height fits is as close as that, it is the one that is meant."""
    if len(pts) < 2:
        return []
    lat, lon, pad = [p[0] for p in pts], [p[1] for p in pts], 0.002
    around, _whole = _bridges(min(lat) - pad, min(lon) - pad, max(lat) + pad, max(lon) + pad)
    cuts = sorted(((km, i) for i, r in enumerate(around) for km in _cut(pts, r["pts"] + r["join"])), key=lambda x: x[0])
    groups = []
    for km, i in cuts:
        for g in reversed(groups):
            if around[i]["kind"] == g["kind"] and km - g["to"] < SAME_KM:
                g["to"] = km
                g["who"].add(i)
                break
        else:
            groups.append({"kind": around[i]["kind"], "km": km, "to": km, "who": {i}})
    out = []
    for g in groups:
        all_ = [around[i] for i in g["who"]]
        band, km = min(r["band"] for r in all_), (g["km"] + g["to"]) / 2
        best = [r for r in all_ if r["band"] == band]          # a rough chart knows one height for the whole bridge, a good one for each span
        if air and slack_m:
            here = _at(pts, km)
            fine = [r for r in around if r["kind"] == g["kind"] and r["band"] == band and fits(r, air) in (True, "opens") and _far(here, r) < slack_m]
            best = [max(fine, key=lambda r: r["clear"])] if fine else best
        low = min(best, key=lambda r: (r["clear"] is None, r["clear"] or 0))
        out.append({**{k: low[k] for k in ("kind", "clear", "clear_open", "opens")}, "name": next((r["name"] for r in best + all_ if r["name"]), ""),
                    "some": low["clear"] is not None and any(r["clear"] is None for r in best), "km": km})
    for km in known:
        if not any(r["kind"] == "Bridge" and abs(r["km"] - km) < 2 * SAME_KM for r in out):
            out.append({"kind": "Bridge", "name": "", "clear": None, "clear_open": None, "opens": False, "some": False, "km": km})
    return sorted(out, key=lambda r: r["km"])


def _at(pts, km):
    for (y1, x1), (y2, x2) in zip(pts, pts[1:]):
        long = math.hypot(y2 - y1, (x2 - x1) * math.cos(math.radians((y1 + y2) / 2))) * 111.195
        if km <= long:
            break
        km -= long
    t = min(1, km / long) if long else 0
    return y1 + (y2 - y1) * t, x1 + (x2 - x1) * t


def _far(p, r):
    """Metres from a place to a thing: to its lines, or 0 inside its outline."""
    k, best = math.cos(math.radians(p[0])), 1e9
    for line in r["pts"]:
        v = (np.asarray(line, float) - p) * (111_195, 111_195 * k)
        a, d = v[:-1], np.diff(v, axis=0)
        t = np.clip(-(a * d).sum(1) / np.maximum((d * d).sum(1), 1e-9), 0, 1)
        best = min(best, float(np.hypot(*(a + t[:, None] * d).T).min()))
        if r["area"]:
            up = (a[:, 0] > 0) != (v[1:, 0] > 0)
            if (up & (a[:, 1] - a[:, 0] * d[:, 1] / np.where(d[:, 0] == 0, 1, d[:, 0]) > 0)).sum() % 2:
                return 0.0
    return best


def walls(s, w, n, e, air):
    """For the route search of a boat of this height: (what it should not go under, the spans of the same bridges where it fits), dicts with pts as hazards.py has them,
    gap: between two spans, and how long the whole piece is.
    Shut is what the chart says is too low, and of a bridge with a height somewhere the spans without: they are lower, or nobody knows."""
    all_, whole = _bridges(s, w, n, e)
    if not all_:
        return [], []
    how = [fits(r, air) for r in all_]
    judged = {whole[i] for i, r in enumerate(all_) if r["clear"] is not None}
    shut = [f is False or r["clear"] is None and whole[i] in judged for i, (r, f) in enumerate(zip(all_, how))]
    closed = {whole[i] for i, x in enumerate(shut) if x}

    def shapes(r):
        la, lo = zip(*(p for line in r["pts"] for p in line))
        long = max(max(la) - min(la), (max(lo) - min(lo)) * math.cos(math.radians(la[0]))) * 111_195
        return [{"pts": line, "area": r["area"] and not gap, "gap": gap, "long_m": long} for gap in (False, True) for line in r["join" if gap else "pts"]]
    return ([x for r, no in zip(all_, shut) if no for x in shapes(r)], [x for i, r in enumerate(all_) if not shut[i] and whole[i] in closed for x in shapes(r)])


class Ahead:
    """What is too low for the boat on its course, about two minutes ahead: each once, again after 10 minutes."""
    SECONDS, SHORT_KM, FAR_KM = 120, 0.15, 1.5

    def __init__(self):
        self.told, self.at = {}, -1e9

    def look(self, now, lat, lon, kmh, course, air):
        """[(thing, metres)], or nothing."""
        if not air or kmh is None or kmh < 2 or course is None or now - self.at < 3:
            return []
        self.at = now
        km = min(self.FAR_KM, max(self.SHORT_KM, kmh / 3600 * self.SECONDS))
        there = lat + km / 111.195 * math.cos(math.radians(course)), lon + km / (111.195 * math.cos(math.radians(lat))) * math.sin(math.radians(course))
        self.told = {k: t for k, t in self.told.items() if now - t < 600}
        out = []
        for r in crossed([(lat, lon), there]):
            key = r["kind"], r["name"], r["clear"]
            if fits(r, air) not in (True, "unknown"):
                slack = max(15, 100 * r["km"])              # a course is good to some 5 degrees: heading for the high span, not the one beside it
                if any(abs(x["km"] - r["km"]) < SAME_KM and fits(x, air) is True for x in crossed([(lat, lon), there], (), air, slack)):
                    continue
                if key not in self.told:
                    out.append((r, r["km"] * 1000))
                self.told[key] = now
        return out


def title(r):
    name = r["name"].title() if r["name"].isupper() else r["name"]
    return name or r["kind"]
