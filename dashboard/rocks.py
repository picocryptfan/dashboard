"""Single rocks, wrecks and obstructions of the official Canadian and American charts, each with its place and depth, for boat routes.

The chart server answers a question about an area with the chart's own data (S-57), not only with a picture. One question
does for an area of about 50 km and takes a few hundred KB; what came is kept in ~/.cache/gridsquare/rocks.db, by map
tiles of zoom 11. The charts it takes them from depend on the scale that is asked for: at 1 m a dot it is all of them.
Not for navigation: charts have mistakes, and not every rock is on one."""
import contextlib
import gzip
import http.client
import json
import math
import os
import sqlite3
import time
import urllib.parse
import urllib.request

import cairo
import numpy as np
from scipy.spatial import cKDTree

import bigtiles
import govpace
import hazards
import regions
from geo import tile_x, tile_y
from store import UA

URL = ("https://egisp.dfo-mpo.gc.ca/arcgis/rest/services/chs/ENC_MaritimeChartService/MapServer/"
       "exts/MaritimeChartService/MapServer/identify")
NOAA = ("https://gis.charttools.noaa.gov/arcgis/rest/services/MCS/NOAAChartDisplay/MapServer/"
        "exts/MaritimeChartService/MapServer/identify")
TABLE = {"CA": "tiles", "US": "tiles_us"}           # which tiles were asked for, by whose charts
FILE = os.path.expanduser("~/.cache/gridsquare/rocks.db")
Z = 11                      # the tiles by which they are kept
MOST = 4                    # tiles across in one question
OLD = 365 * 86400
SEEN = 16                   # places across a tile for which is noted how good the charts are there
NONE, ROUGH, FAIR, GOOD = 0, 1, 2, 3
FAIR_SCALE = 100_000        # charts smaller than this leave most single rocks out
GOOD_SCALE = 60_000         # and those smaller than this know shallow water only as one strip, from 0 to some 20 m
DEEP_M = 30.0               # deeper than this they don't matter to anybody here
KEEP_M, CORE_M = 50, 15     # a route stays this far off if it can, and this far off if there is any other way at all
KINDS = {"UWTROC": "Rock", "WRECKS": "Wreck", "OBSTRN": "Obstruction"}
# the American server writes these names out
SHORT = {"Value of sounding": "VALSOU", "Water level effect": "WATLEV", "Category of wreck": "CATWRK", "Category of obstruction": "CATOBS", "Exposition of sounding": "EXPSOU",
         "Object name": "OBJNAM", "Category of coverage": "CATCOV", "Height": "HEIGHT"}
SAME_M = 0.001              # places on a chart are good to about 1 mm of paper


# ------------------------------------------------------------------ whose waters
def whose(s, w, n, e, beyond=0.6):
    """Whose charts may show this box: "CA", "US", both near the border, or nobody's. beyond: degrees out at sea."""
    return [k for k, boxes in (("CA", regions.CANADA), ("US", regions.STATES))
            if any(c and a - beyond <= n and s <= y + beyond and b - beyond <= e and w <= x + beyond for _code, (a, b, y, x), c in boxes.values())]


# ------------------------------------------------------------------ asking
def _lat(y):
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / (1 << Z)))))


def _bounds(x0, y0, x1, y1):
    """(south, west, north, east) of these tiles, both ends included."""
    return _lat(y1 + 1), x0 / (1 << Z) * 360 - 180, _lat(y0), (x1 + 1) / (1 << Z) * 360 - 180


def ask(s, w, n, e, timeout=30, urgent=True, who="CA", layers="3", px=1.0):
    """What some layers of all charts have in this box; 3 is "Seabed, obstructions, pipelines". px: metres a dot. Raises OSError without a proper answer."""
    size = max(1, round((e - w) * 111_320 * math.cos(math.radians((s + n) / 2)) / px)), max(1, round((n - s) * 110_570 / px))
    q = {"f": "json", "geometry": json.dumps({"xmin": w, "ymin": s, "xmax": e, "ymax": n}), "geometryType": "esriGeometryEnvelope", "sr": 4326,
         "layers": f"all:{layers}", "tolerance": 1, "mapExtent": f"{w},{s},{e},{n}", "imageDisplay": f"{size[0]},{size[1]},96", "returnGeometry": "true"}
    if who == "CA":
        govpace.turn(urgent)
    try:
        with urllib.request.urlopen(urllib.request.Request((URL if who == "CA" else NOAA) + "?" + urllib.parse.urlencode(q), headers={"User-Agent": UA, "Accept-Encoding": "gzip"}),
                                    timeout=timeout) as r:
            data = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                data = gzip.decompress(data)
        got = json.loads(data)["results"]
        if not isinstance(got, list):
            raise ValueError("no list")
        for x in got if who == "US" else ():
            x["attributes"] = {SHORT.get(k, k): v for k, v in (x.get("attributes") or {}).items()}
        return got
    except (http.client.HTTPException, ValueError, KeyError, TypeError, EOFError) as err:
        raise OSError(f"no proper answer about rocks: {err!r}"[:200]) from err


def _number(text):
    try:
        v = float(text)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _words(text):
    return "" if text in (None, "", "Unknown") else str(text)[:60]


def read(x):
    """One of the chart's things as a dict: kind, name, what, depth (m at lowest tide, below 0 dries, None = not known), scale, pts,
    area. None for what isn't a danger to any boat."""
    a, g = x.get("attributes") or {}, x.get("geometry") or {}
    kind = KINDS.get(a.get("objectType"))
    pts = [[g["x"], g["y"]]] if "x" in g else max(g.get("rings") or g.get("paths") or [[]], key=len)
    if not kind or not pts:
        return None
    depth, water = _number(a.get("VALSOU")), a.get("WATLEV")
    if depth is None:
        if water == "always dry":
            depth = -max(0.1, _number(a.get("HEIGHT")) or 1)
        elif water in ("covers and uncovers", "awash") or a.get("CATWRK") == "wreck showing any portion of hull or superstructure":
            depth = 0.0
        elif a.get("CATWRK") == "non-dangerous wreck" or str(a.get("EXPSOU")).startswith("within the range"):
            return None                     # deep enough for ships, or no shallower than the water around it
    if depth is not None and depth > DEEP_M:
        return None
    return {"id": f"{a.get('cellName')} {a.get('rcid')}", "kind": kind, "name": _words(a.get("OBJNAM")), "what": _words(a.get("CATOBS")), "depth": depth,
            "scale": int(_number(a.get("compilationScale")) or 0), "pts": [(round(la, 6), round(lo, 6)) for lo, la, *_ in pts], "area": "rings" in g}


def _seen(results, x0, y0, x1, y1):
    """How good the charts are, for SEEN x SEEN places in each of these tiles: an array of NONE, ROUGH, FAIR, GOOD."""
    W, H = (x1 - x0 + 1) * SEEN, (y1 - y0 + 1) * SEEN
    out = np.zeros((H, W), np.uint8)
    for x in results:
        a = x.get("attributes") or {}
        if a.get("objectType") != "M_COVR" or a.get("CATCOV", "").startswith("no"):
            continue
        surf = cairo.ImageSurface(cairo.FORMAT_A8, W, H)
        cr = cairo.Context(surf)
        cr.set_antialias(cairo.ANTIALIAS_NONE)
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        for ring in (x.get("geometry") or {}).get("rings") or ():
            for lo, la, *_ in ring:
                la = min(85.0, max(-85.0, la))
                cr.line_to(((lo + 180) / 360 * (1 << Z) - x0) * SEEN, ((1 - math.asinh(math.tan(math.radians(la))) / math.pi) / 2 * (1 << Z) - y0) * SEEN)
            cr.close_path()
        cr.fill()
        surf.flush()
        there = np.frombuffer(surf.get_data(), np.uint8).reshape(H, surf.get_stride())[:, :W] > 127
        scale = _number(a.get("compilationScale")) or 1e9
        out[there] = np.maximum(out[there], GOOD if scale <= GOOD_SCALE else FAIR if scale <= FAIR_SCALE else ROUGH)
    return out


def once(rocks):
    """The same rock is often on two charts, on the rougher one a little beside its place: only the better one stays."""
    out, spots, depths = [], [], []
    for scale in sorted({r["scale"] for r in rocks}):
        tree = cKDTree(spots) if spots else None
        new = []
        for r in (r for r in rocks if r["scale"] == scale):
            la, lo = r["pts"][0]
            spot = la * 111_195, lo * 111_195 * math.cos(math.radians(la))
            near = tree.query_ball_point(spot, max(20, scale * SAME_M)) if tree and len(r["pts"]) == 1 else ()
            if not any(depths[i] == r["depth"] or None not in (depths[i], r["depth"]) and depths[i] <= r["depth"] + 0.3 for i in near):
                new.append((r, spot))
        out += [r for r, _ in new]
        spots += [p for _, p in new]
        depths += [r["depth"] for r, _ in new]
    return out


# ------------------------------------------------------------------ keeping
def _open(write=False):
    if write:
        os.makedirs(os.path.dirname(FILE), exist_ok=True)
    db = sqlite3.connect(FILE if write else f"file:{urllib.parse.quote(FILE)}?mode=ro", uri=not write, timeout=20)
    if write:
        db.executescript("".join(f"CREATE TABLE IF NOT EXISTS {t} (x INT, y INT, at REAL, seen BLOB, PRIMARY KEY (x, y)) WITHOUT ROWID;" for t in TABLE.values())
                         + "CREATE TABLE IF NOT EXISTS rocks (id TEXT PRIMARY KEY, x INT, y INT, s REAL, w REAL, n REAL, e REAL, depth REAL, rock TEXT);"
                         "CREATE INDEX IF NOT EXISTS south ON rocks (s); CREATE INDEX IF NOT EXISTS tile ON rocks (x, y);")
    return contextlib.closing(db)


def saved(keys, now=None, who="CA"):
    """Those of these tiles that are saved and not too old."""
    if not os.path.exists(FILE) or not keys:
        return set()
    xs, ys, now = [k[0] for k in keys], [k[1] for k in keys], now or time.time()
    try:
        with _open() as db:
            return {(x, y) for x, y in db.execute(f"SELECT x, y FROM {TABLE[who]} WHERE x BETWEEN ? AND ? AND y BETWEEN ? AND ? AND at > ?",
                                                  (min(xs), max(xs), min(ys), max(ys), now - OLD))} & set(keys)
    except sqlite3.Error:
        return set()


def fetch(keys, timeout=30, urgent=True, who="CA", marks=False):
    """Everything in the smallest block of tiles that has all of these. marks: the buoys and lights too, in the same question (seamarks.py). Raises OSError."""
    x0, x1, y0, y1 = min(k[0] for k in keys), max(k[0] for k in keys), min(k[1] for k in keys), max(k[1] for k in keys)
    got = ask(*_bounds(x0, y0, x1, y1), timeout, urgent, who, "3,6" if marks else "3")
    if marks:
        import seamarks
        seamarks.keep(got, x0, y0, x1, y1, who)
    rows = []
    for r in once([r for r in map(read, got) if r]):
        la, lo = [p[0] for p in r["pts"]], [p[1] for p in r["pts"]]
        mid = (min(la) + max(la)) / 2, (min(lo) + max(lo)) / 2
        rows.append((r["id"], tile_x(mid[1], Z), tile_y(mid[0], Z), min(la), min(lo), max(la), max(lo), r["depth"], json.dumps(r, separators=(",", ":"))))
    seen, now = _seen(got, x0, y0, x1, y1), time.time()
    try:
        with _open(True) as db, db:
            db.execute(f"DELETE FROM rocks WHERE x BETWEEN ? AND ? AND y BETWEEN ? AND ? AND id {'' if who == 'US' else 'NOT '}LIKE 'US%'", (x0, x1, y0, y1))
            db.executemany("INSERT OR REPLACE INTO rocks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
            db.executemany(f"INSERT OR REPLACE INTO {TABLE[who]} VALUES (?, ?, ?, ?)", [
                (x, y, now, seen[(y - y0) * SEEN:(y - y0 + 1) * SEEN, (x - x0) * SEEN:(x - x0 + 1) * SEEN].tobytes()) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)])
    except sqlite3.Error as err:
        raise OSError(f"rocks not saved: {err}") from err


def tiles(s, w, n, e):
    return [(x, y) for x in range(tile_x(w, Z), tile_x(e, Z) + 1) for y in range(tile_y(n, Z), tile_y(s, Z) + 1)]


def get(keys, seconds=20, most=8, urgent=True):
    """Fetch those of these tiles that aren't saved yet, a block at a time. True if some came."""
    until, got = time.monotonic() + seconds, False
    for who, url in (("CA", URL), ("US", NOAA)):
        have = saved(keys, who=who)
        for part in bigtiles.blocks([(Z, *k) for k in keys if k not in have and who in whose(*_bounds(*k, *k))], MOST)[:most]:
            left = until - time.monotonic()
            if left < 2 or not govpace.there(url, ours=who == "CA"):
                break
            try:
                fetch([k[1:] for k in part], left, urgent, who)
            except OSError:
                break
            got = True
    return got


def beside(pts, km=1.5):
    """The tiles where a route goes, and close beside it."""
    out = {}
    for p, q in zip(pts, pts[1:]):
        n = max(2, int(max(abs(q[0] - p[0]) * 111, abs(q[1] - p[1]) * 80) / 2) + 2)
        for t in np.linspace(0, 1, n).tolist():
            la, lo = p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t
            dy, dx = km / 111, km / (111 * math.cos(math.radians(la)))
            out.update(dict.fromkeys(tiles(la - dy, lo - dx, la + dy, lo + dx)))
    return list(out)


# ------------------------------------------------------------------ using
def near(s, w, n, e, want=None):
    """The dangers in this box for a boat that wants so much water (m); without a figure all. As hazards.py has them: a dict each."""
    if not os.path.exists(FILE):
        return []
    try:
        with _open() as db:
            rows = db.execute("SELECT rock FROM rocks WHERE s <= ? AND n >= ? AND w <= ? AND e >= ? AND (depth IS NULL OR depth < ?)",
                              (n, s, e, w, 1e9 if want is None else want)).fetchall()
    except sqlite3.Error:
        return []
    out = []
    for (text,) in rows:
        r = json.loads(text)
        r.update(rock=r["kind"], kind="rock", source="chart", keep_m=min(100, max(KEEP_M, r["scale"] * SAME_M)), core_m=CORE_M)
        out.append(r)
    return out


def title(r):
    """ "Rock", "Wreck Lyman Davis", "Obstruction (crib)" """
    name = r["name"].title() if r["name"].isupper() else r["name"]
    return f"{r['rock']} {name}" if name and r["rock"].lower() not in name.lower() else name or (f"{r['rock']} ({r['what']})" if r["what"] else r["rock"])


def close(rocks, shape):
    """[(rock, metres from the route, km from its start)] of those that are closer to it than they should be, the closest first."""
    way = np.asarray(shape, float)
    if len(way) < 2 or not rocks:
        return []
    k = np.array([111_195, 111_195 * math.cos(math.radians(way[:, 0].mean()))])
    flat = way * k
    a, v = flat[:-1], np.diff(flat, axis=0)
    long = np.hypot(*v.T)
    km = np.concatenate([[0], np.cumsum(long)]) / 1000
    pts, whose = [], []
    for i, r in enumerate(rocks):
        p = np.asarray(r["pts"], float) * k
        if len(p) > 1:                          # an outline: a place every 10 m
            part = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(p, axis=0).T))])
            at = np.linspace(0, part[-1], int(min(500, part[-1] / 10)) + 2)
            p = np.stack([np.interp(at, part, p[:, 0]), np.interp(at, part, p[:, 1])], 1)
        pts.append(p)
        whose.append(np.full(len(p), i))
    pts, whose = np.concatenate(pts), np.concatenate(whose)
    best, where = np.full(len(pts), np.inf), np.zeros(len(pts))
    for j in range(len(a)):
        t = np.clip(((pts - a[j]) @ v[j]) / max(long[j] ** 2, 1e-9), 0, 1)
        d = np.hypot(*(pts - a[j] - t[:, None] * v[j]).T)
        less = d < best
        best[less], where[less] = d[less], (km[j] + t * long[j] / 1000)[less]
    out = {i: (0.0, 0.0) for i, r in enumerate(rocks) if r["area"] and hazards.distance_m(r, *shape[0]) == 0}         # it starts inside
    for i, d, at in zip(whose.tolist(), best.tolist(), where.tolist()):
        if d < rocks[i]["keep_m"] * 0.9 and d < out.get(i, (np.inf,))[0]:
            out[i] = d, at
    return sorted(((rocks[i], d, at) for i, (d, at) in out.items()), key=lambda x: x[1])


def how_good(lat, lon, who=None):
    """What is known about the charts at these places (arrays that numpy can broadcast): NONE, ROUGH, FAIR, GOOD. who: only of these."""
    if who is None:
        return np.maximum(how_good(lat, lon, "CA"), how_good(lat, lon, "US"))
    N = SEEN << Z
    x = ((np.asarray(lon, float) + 180) / 360 * N).astype(np.int64)
    y = ((1 - np.arcsinh(np.tan(np.radians(np.asarray(lat, float)))) / math.pi) / 2 * N).astype(np.int64)
    x0, y0, x1, y1 = int(x.min()) // SEEN, int(y.min()) // SEEN, int(x.max()) // SEEN, int(y.max()) // SEEN
    all_ = np.zeros(((y1 - y0 + 1) * SEEN, (x1 - x0 + 1) * SEEN), np.uint8)
    try:
        if os.path.exists(FILE):
            with _open() as db:
                for i, j, seen in db.execute(f"SELECT x, y, seen FROM {TABLE[who]} WHERE x BETWEEN ? AND ? AND y BETWEEN ? AND ?", (x0, x1, y0, y1)):
                    if len(seen) == SEEN * SEEN:
                        all_[(j - y0) * SEEN:(j - y0 + 1) * SEEN, (i - x0) * SEEN:(i - x0 + 1) * SEEN] = np.frombuffer(seen, np.uint8).reshape(SEEN, SEEN)
    except sqlite3.Error:
        pass
    return all_[y - y0 * SEEN, x - x0 * SEEN]


class Lookout:
    """What lies on the boat's track ahead: asked at every position, answers each danger once."""
    SECONDS = 120               # so far ahead
    SHORT_M, FAR_M = 150, 1500  # but at least and at most so far
    WIDE = math.tan(math.radians(5))    # the course wobbles: wider the farther ahead
    QUIET_S = 20                # among many rocks not one message after the other, unless one is close

    def __init__(self):
        self.told, self.around, self.at, self.spoke = {}, [], None, -1e9
        self.places = None

    def look(self, now, lat, lon, want):
        """The dangers around, from the saved charts; again after 500 m, or after 5 minutes."""
        if self.at and now - self.at[2] < 300 and self.at[3] == want and math.hypot(lat - self.at[0], (lon - self.at[1]) * math.cos(math.radians(lat))) * 111_195 < 500:
            return
        self.at = lat, lon, now, want
        dy, dx = 2500 / 111_195, 2500 / (111_195 * max(0.05, math.cos(math.radians(lat))))
        self.around = near(lat - dy, lon - dx, lat + dy, lon + dx, want)
        pts = [(la, lo, i) for i, r in enumerate(self.around) for la, lo in r["pts"][::max(1, len(r["pts"]) // 40)]]
        self.places = np.array(pts, float).reshape(-1, 3)

    def ahead(self, now, lat, lon, kmh, course, want):
        """[(danger, metres)] on the track that nobody was told about yet, the nearest first."""
        self.look(now, lat, lon, want)
        self.told = {k: t for k, t in self.told.items() if now - t < 600}
        if not len(self.places) or kmh is None or kmh < 2 or course is None:
            return []
        reach = min(self.FAR_M, max(self.SHORT_M, kmh / 3.6 * self.SECONDS))
        y, x = (self.places[:, 0] - lat) * 111_195, (self.places[:, 1] - lon) * 111_195 * math.cos(math.radians(lat))
        c, s = math.cos(math.radians(course)), math.sin(math.radians(course))
        along, across = x * s + y * c, np.abs(x * c - y * s)
        out = {}
        for k in np.flatnonzero((along > 0) & (along < reach) & (across < CORE_M + along * self.WIDE)):
            i = int(self.places[k, 2])
            out[i] = min(out.get(i, 1e9), float(math.hypot(along[k], across[k])))
        for i in out:                           # as long as it is ahead it stays told
            if self.around[i]["id"] in self.told:
                self.told[self.around[i]["id"]] = now
        new = sorted((d, i) for i, d in out.items() if self.around[i]["id"] not in self.told)
        if not new or now - self.spoke < self.QUIET_S and new[0][0] > 100:
            return []
        self.spoke = now
        self.told.update({self.around[i]["id"]: now for _d, i in new})
        return [(self.around[i], d) for d, i in new]
