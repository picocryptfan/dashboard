"""Shipping lanes for boat routes: across them at a right angle, not against the ships, and out of the zone between them.

Canada's come with the map data (layers.py, "lanes"). Those of the United States are few: NOAA is asked once for all of them, and they are kept
in ~/.cache/gridsquare/sealanes-us.json.gz. A route pays for every metre that it goes along a lane, more when that is against the ships, and
nothing extra for going across. So the cheapest way over a lane is straight across, and nobody has to build that in by hand."""
import functools
import gzip
import json
import math
import os
import re
import threading
import time

import cairo
import numpy as np

import layers
import overhead
import rocks

FILE = os.path.expanduser("~/.cache/gridsquare/sealanes-us.json.gz")
SERVICES = ("enc_general", "enc_coastal", "enc_approach")       # the better chart last: it is drawn over the others
NAMES = re.compile(r"\.(Traffic_Separation_Scheme_Lane_Part|Recommended_Traffic_Lane_Part|Traffic_Separation_Zone)_area$", re.I)
OLD = 180 * 86400
WITH, AGAINST, ZONE, ANYWHERE = 1.0, 3.0, 3.0, 1.0      # what a metre along a lane costs on top; along the zone; and in a zone without a lane beside it
FREE = 0.28             # as nearly as practicable at a right angle: up to 16 degrees off it costs nothing
SAY_KM = 0.5            # less than this along a lane isn't worth a word
_asking = threading.Lock()


# ------------------------------------------------------------------ asking
def ask(timeout=60):
    """All shipping lanes and separation zones of the United States: [{"kind", "deg", "geom", "bbox"}]. Raises OSError."""
    until, out = time.monotonic() + timeout, []

    def left():
        if until - time.monotonic() < 1:
            raise OSError("shipping lanes: took too long")
        return until - time.monotonic()
    for service in SERVICES:
        base = f"{overhead.NOAA}{service}/MapServer"
        for x in overhead._json(base, {"f": "json"}, left()).get("layers", ()):
            m = NAMES.search(x.get("name") or "")
            if not m:
                continue
            kind, start = "zone" if "zone" in m[1].lower() else "lane", 0
            while True:
                got = overhead._json(f"{base}/{x['id']}/query", {"f": "json", "where": "1=1", "outFields": "*" if kind == "lane" else "", "outSR": 4326, "geometryPrecision": 5,
                                                                 "maxAllowableOffset": 0.0001, "resultOffset": start}, left())
                feats = got.get("features")
                if not isinstance(feats, list):
                    raise OSError("no proper answer about shipping lanes: no list")
                out += [f for f in (read(kind, f.get("attributes") or {}, f.get("geometry") or {}) for f in feats) if f]
                start += len(feats)
                if not feats or not got.get("exceededTransferLimit"):
                    break
    return out


def read(kind, a, g):
    rings = [[(p[1], p[0]) for p in ring] for ring in g.get("rings") or () if len(ring) > 3]
    deg = rocks._number(next((v for k, v in a.items() if k.split(".")[-1] == "ORIENT"), None))
    if not rings or kind == "lane" and (deg is None or not 0 <= deg <= 360):          # without a direction there is nothing to go by
        return None
    lat, lon = zip(*(p for ring in rings for p in ring))
    return {"kind": kind, "deg": deg if kind == "lane" else None, "geom": rings, "bbox": (min(lat), min(lon), max(lat), max(lon))}


def get(s, w, n, e, seconds=30):
    """Fetch the American ones if this box may need them and they aren't there yet. True if they came."""
    try:
        if "US" not in rocks.whose(s, w, n, e) or time.time() - os.path.getmtime(FILE) < OLD:
            return False
    except FileNotFoundError:
        pass
    if not _asking.acquire(blocking=False):
        return False
    try:
        got = ask(seconds)
        if not got:
            return False
        os.makedirs(os.path.dirname(FILE), exist_ok=True)
        with gzip.open(FILE + ".part", "wt") as f:
            json.dump(got, f, separators=(",", ":"))
        os.replace(FILE + ".part", FILE)
        return True
    except OSError:
        return False
    finally:
        _asking.release()


# ------------------------------------------------------------------ using
@functools.lru_cache(1)
def _american(_changed):
    try:
        with gzip.open(FILE, "rt") as f:
            return json.load(f)
    except (OSError, EOFError, ValueError):
        return []


def near(s, w, n, e):
    """The lanes and zones in this box, the best chart last."""
    out = [{"kind": "zone" if f["kind"] == "zone" else "lane", "deg": f["props"].get("deg"), "geom": f["geom"], "bbox": f["bbox"], "band": str(f["props"].get("chart") or "")[2:3]}
           for f in layers.query("lanes", s, w, n, e, 22, kinds=("lane", "direction", "zone"))]
    out = sorted((f for f in out if f["kind"] == "zone" or f["deg"] is not None), key=lambda f: f["band"])
    try:
        ours = _american(os.path.getmtime(FILE))
    except OSError:
        ours = []
    return out + [f for f in ours if f["bbox"][0] <= n and f["bbox"][2] >= s and f["bbox"][1] <= e and f["bbox"][3] >= w]


class Traffic:
    """The lanes of a box on the cells of a route search, or on the places of a route."""

    def __init__(self, found, s, w, n, e, W, H):
        """found: from near(), not empty."""
        from scipy import ndimage
        self.what, deg = np.zeros((H, W), np.uint8), np.full((H, W), np.nan, np.float32)            # 1 lane, 2 zone
        for f in found:
            here = _filled(f["geom"], s, w, n, e, W, H)
            self.what[here], deg[here] = 2 if f["kind"] == "zone" else 1, math.nan if f["deg"] is None else f["deg"]
        known = ~np.isnan(deg)
        if known.any():             # a zone lies between two lanes: along it is along them
            near_, (iy, ix) = ndimage.distance_transform_edt(~known, sampling=((n - s) * 111.2 / H, (e - w) * 111.2 * math.cos(math.radians((n + s) / 2)) / W), return_indices=True)
            zone = (self.what == 2) & (near_ < 20)
            deg[zone] = deg[iy[zone], ix[zone]]
        rad = np.radians(deg)
        self.lost = np.where((self.what > 0) & np.isnan(deg), ANYWHERE, 0).astype(np.float32)
        self.east, self.north = np.nan_to_num(np.sin(rad)), np.nan_to_num(np.cos(rad))
        self.fwd = np.where(self.what == 2, ZONE, WITH).astype(np.float32)
        self.back = np.where(self.what == 2, ZONE, AGAINST).astype(np.float32)

    def __bool__(self):
        return bool(self.what.any())

    def extra(self, cells, east, north):
        """What a metre in this direction costs on top, in each of these cells. cells: what an array is indexed with."""
        along = self.east[cells] * east + self.north[cells] * north
        return np.maximum(np.abs(along) - FREE, 0) / (1 - FREE) * np.where(along > 0, self.fwd[cells], self.back[cells]) + self.lost[cells]


def _filled(rings, s, w, n, e, W, H):
    surf = cairo.ImageSurface(cairo.FORMAT_A8, W, H)
    cr = cairo.Context(surf)
    cr.set_antialias(cairo.ANTIALIAS_NONE)
    cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
    for ring in rings:
        cr.new_sub_path()
        for lat, lon in ring:
            cr.line_to((lon - w) / (e - w) * W, (n - lat) / (n - s) * H)
        cr.close_path()
    cr.fill()
    surf.flush()
    return np.frombuffer(surf.get_data(), np.uint8).reshape(H, surf.get_stride())[:, :W] > 127


def _inside(rings, lat, lon):
    odd = np.zeros(len(lat), bool)
    for ring in rings:
        y, x = np.asarray(ring, float).T
        for y1, x1, y2, x2 in zip(y, x, np.roll(y, -1), np.roll(x, -1)):
            if y1 != y2:
                odd ^= ((y1 > lat) != (y2 > lat)) & (lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1)
    return odd


def along(pts, step_m=50):
    """What a route has to do with shipping lanes, in its order: [{"what": "across", "along", "against" or "zone", "km": where it begins, "long": how far (km),
    "off": of a crossing, how many degrees it is off a right angle}]. The lanes and the zone of one crossing are one."""
    if len(pts) < 2:
        return []
    lat, lon = [p[0] for p in pts], [p[1] for p in pts]
    found = near(min(lat), min(lon), max(lat), max(lon))
    if not found:
        return []
    la, lo, way = [], [], []
    for (y1, x1), (y2, x2) in zip(pts, pts[1:]):
        dy, dx = (y2 - y1) * 111_195, (x2 - x1) * 111_195 * math.cos(math.radians((y1 + y2) / 2))
        k = max(1, int(math.hypot(dy, dx) / step_m))
        t = (np.arange(k) + 0.5) / k
        la.append(y1 + (y2 - y1) * t)
        lo.append(x1 + (x2 - x1) * t)
        way.append(np.tile((dx, dy, math.hypot(dx, dy)), (k, 1)) / k)
    la, lo, way = np.concatenate(la), np.concatenate(lo), np.concatenate(way)
    long = way[:, 2] / 1000
    km = np.concatenate([[0], np.cumsum(long)])
    what, deg = np.zeros(len(la), np.uint8), np.full(len(la), np.nan)
    for f in found:
        s, w, n, e = f["bbox"]
        k = np.flatnonzero((la >= s) & (la <= n) & (lo >= w) & (lo <= e))
        k = k[_inside(f["geom"], la[k], lo[k])] if len(k) else k
        what[k], deg[k] = 2 if f["kind"] == "zone" else 1, math.nan if f["deg"] is None else f["deg"]
    rad = np.radians(deg)
    cos = (np.sin(rad) * way[:, 0] + np.cos(rad) * way[:, 1]) / np.maximum(way[:, 2], 1e-9)
    out, i = [], 0
    while i < len(la):
        if not what[i]:
            i += 1
            continue
        j = i
        while j < len(la) and (what[j] or km[j] - km[max(k for k in range(i, j) if what[k]) + 1] < 0.3):        # over a narrow gap between two charts
            j += 1
        part = slice(i, j)
        lane, zone = what[part] == 1, what[part] == 2
        with_ = float((long[part] * np.where(lane, np.maximum(np.nan_to_num(cos[part]), 0), 0)).sum())
        back = float((long[part] * np.where(lane, np.maximum(-np.nan_to_num(cos[part]), 0), 0)).sum())
        far, in_lane, in_zone = float(long[part][what[part] > 0].sum()), float(long[part][lane].sum()), float(long[part][zone].sum())
        turn = math.degrees(math.asin(min(1, max(with_, back) / in_lane))) if in_lane else 0.0
        kind = "against" if back > SAY_KM and back >= with_ and turn > 30 else "along" if with_ > SAY_KM and turn > 30 else "zone" if not in_lane and in_zone > SAY_KM else "across"
        out.append({"what": kind, "km": float(km[i]), "long": {"against": back, "along": with_}.get(kind, far), "off": turn})
        i = j
    return [x for x in out if x["what"] != "across" or x["long"] > 0.2]
