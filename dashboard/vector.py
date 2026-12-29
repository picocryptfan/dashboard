"""Offline street and outdoors maps: decode OpenMapTiles vector tiles (OSM Scout Server's
mapboxgl packages) and draw them with cairo. No external libraries. How they look: mapstyle.py; the names: maplabels.py."""
import glob
import gzip
import hashlib
import json
import math
import os
import queue
import shutil
import sqlite3
import struct
import subprocess
import sys
import threading
import time
from collections import OrderedDict

import cairo
import numpy as np

import mapstyle
import store

PKG_DIR = os.path.expanduser("~/Maps.OSM/mapboxgl/packages")
DISK_CACHE = os.environ.get("TD_VTILES") or os.path.expanduser("~/.cache/gridsquare/vtiles")
DISK_MINZ = 7             # drawn tiles from this zoom up are kept on disk for instant revisits
# style version: changes whenever this file changes, so old drawings are never reused.
# Helper processes are told ours, in case the file has changed since the app started.
STYLE_V = os.environ.get("TD_STYLE_V") or "s" + hashlib.sha1(
    b"".join(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), n), "rb").read() for n in ("vector.py", "mapstyle.py"))).hexdigest()[:12]
SECTION_Z = 7
MAXZ = 14
TILE = 256


# ------------------------------------------------------------------ minimal protobuf
def _varint(b, i):
    r = s = 0
    while True:
        c = b[i]
        i += 1
        r |= (c & 0x7F) << s
        if c < 0x80:
            return r, i
        s += 7


def _fields(b):
    """Yield (field_number, wire_type, value) where value is int or memoryview."""
    i, n = 0, len(b)
    while i < n:
        key, i = _varint(b, i)
        f, wt = key >> 3, key & 7
        if wt == 0:
            v, i = _varint(b, i)
        elif wt == 2:
            ln, i = _varint(b, i)
            v = b[i:i + ln]
            i += ln
        elif wt == 1:
            v = b[i:i + 8]
            i += 8
        elif wt == 5:
            v = b[i:i + 4]
            i += 4
        else:
            return
        yield f, wt, v


def _packed(b):
    n = len(b)
    if n > 24:                       # vectorised varint decode
        a = np.frombuffer(b, np.uint8)
        ends = np.flatnonzero(a < 0x80)
        if ends.size == n:           # every value fits in one byte
            return a.tolist()
        starts = np.empty_like(ends)
        starts[0] = 0
        starts[1:] = ends[:-1] + 1
        grp = np.repeat(np.arange(ends.size), ends - starts + 1)
        shift = (np.arange(a.size) - starts[grp]) * 7
        vals = (a.astype(np.uint64) & 0x7F) << shift.astype(np.uint64)
        return np.add.reduceat(vals, starts).astype(np.int64).tolist()
    out, i = [], 0
    while i < n:
        c = b[i]
        if c < 0x80:
            out.append(c)
            i += 1
        else:
            v, i = _varint(b, i)
            out.append(v)
    return out


def _value(b):
    for f, wt, v in _fields(b):
        if f == 1:
            return bytes(v).decode("utf-8", "replace")
        if f == 2:
            return struct.unpack("<f", v)[0]
        if f == 3:
            return struct.unpack("<d", v)[0]
        if f in (4, 5):
            return v
        if f == 6:
            return (v >> 1) ^ -(v & 1)
        if f == 7:
            return bool(v)
    return None


class Layer:
    __slots__ = ("name", "extent", "keys", "values", "raw_features", "_feats")

    def __init__(self, b):
        self.extent = 4096
        self.keys, self.values, self.raw_features = [], [], []
        self.name = ""
        for f, wt, v in _fields(b):
            if f == 1:
                self.name = bytes(v).decode()
            elif f == 2:
                self.raw_features.append(v)
            elif f == 3:
                self.keys.append(bytes(v).decode())
            elif f == 4:
                self.values.append(_value(v))
            elif f == 5:
                self.extent = v

    def features(self):
        """(geom_type, props, geometry_ints) for every feature, decoded once."""
        f = getattr(self, "_feats", None)
        if f is None:
            f = self._feats = list(self._features())
        return f

    def _features(self):
        keys, vals = self.keys, self.values
        for fb in self.raw_features:
            tags, gtype, geom = (), 0, ()
            for f, wt, v in _fields(fb):
                if f == 2:
                    tags = _packed(v)
                elif f == 3:
                    gtype = v
                elif f == 4:
                    geom = _packed(v)
            props = {keys[tags[i]]: vals[tags[i + 1]] for i in range(0, len(tags) - 1, 2)}
            yield gtype, props, geom


def decode_tile(data):
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    mv = memoryview(data)
    layers = {}
    for f, wt, v in _fields(mv):
        if f == 3:
            # peek name cheaply
            for ff, _wt, vv in _fields(v):
                if ff == 1:
                    layers[bytes(vv).decode()] = v
                    break
    return layers


def geom_paths(geom):
    """Decode MVT geometry ints into list of rings/lines (lists of (x,y))."""
    paths, cur = [], None
    x = y = 0
    i, n = 0, len(geom)
    while i < n:
        cmd = geom[i]
        i += 1
        cid, cnt = cmd & 7, cmd >> 3
        if cid == 7:
            if cur:
                cur.append(cur[0])
            continue
        for _ in range(cnt):
            if i + 1 >= n + 1:
                break
            dx, dy = geom[i], geom[i + 1]
            i += 2
            x += (dx >> 1) ^ -(dx & 1)
            y += (dy >> 1) ^ -(dy & 1)
            if cid == 1:
                cur = [(x, y)]
                paths.append(cur)
            elif cur is not None:
                cur.append((x, y))
    return paths


# ------------------------------------------------------------------ data access
class VectorStore:
    def __init__(self):
        self.lock = threading.Lock()
        self.dbs = OrderedDict()
        self.available = {}
        for p in glob.glob(f"{PKG_DIR}/tiles-section-{SECTION_Z}-*-*.sqlite"):
            b = os.path.basename(p)[:-7].split("-")
            try:
                self.available[(int(b[3]), int(b[4]))] = p
            except (IndexError, ValueError):
                pass

    def ok(self):
        return bool(self.available)

    def raw(self, z, x, y):
        sh = z - SECTION_Z
        key = (x >> sh, y >> sh)
        p = self.available.get(key)
        if not p:
            return None
        with self.lock:
            db = self.dbs.get(p)
            if db is None:
                db = sqlite3.connect(f"file:{p}?mode=ro", uri=True, check_same_thread=False)
                self.dbs[p] = db
                if len(self.dbs) > 24:
                    self.dbs.popitem(last=False)[1].close()
            else:
                self.dbs.move_to_end(p)
            r = db.execute("SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?",
                           (z, x, (1 << z) - 1 - y)).fetchone()
        return r[0] if r else None


PLAIN = (False, False, 1)       # the look (see mapstyle.py) for whoever doesn't ask for one


def _name(p):
    return p.get("name:latin") or p.get("name") or p.get("name_en") or ""


class VectorRenderer:
    def __init__(self):
        self.store = VectorStore()
        self.cache = OrderedDict()
        self.src_cache = OrderedDict()
        self.lock = threading.Lock()
        if not (store.READONLY or "TD_STYLE_V" in os.environ):       # not from test runs or helper processes
            threading.Thread(target=self.prune_disk, daemon=True).start()

    @staticmethod
    def prune_disk(limit=2 * 2**30):
        """Drop drawings from old map styles, and the least recently used ones past the size limit."""
        try:
            for d in os.listdir(DISK_CACHE):
                if d != STYLE_V:
                    shutil.rmtree(os.path.join(DISK_CACHE, d), ignore_errors=True)
            files = []
            for root, _, names in os.walk(os.path.join(DISK_CACHE, STYLE_V)):
                for nm in names:
                    p = os.path.join(root, nm)
                    try:
                        st = os.stat(p)
                    except OSError:
                        continue
                    files.append((st.st_mtime, st.st_size, p))
            total = sum(f[1] for f in files)
            for _, size, p in sorted(files):
                if total <= limit:
                    break
                try:
                    os.remove(p)
                    total -= size
                except OSError:
                    pass
        except OSError:
            pass

    def ok(self):
        return self.store.ok()

    def warm(self, keys, cancel=None, look=PLAIN):
        """Draw missing tiles in parallel worker processes (true parallel: Python threads share one core).
        Workers write to the disk cache; tile() then just loads the PNGs."""
        with self.lock:
            todo = [k for k in keys if (look, *k) not in self.cache]
        todo = [k for k in todo if k[0] >= DISK_MINZ and not os.path.exists(self.disk_path(*k, look))]
        if len(todo) < 3:
            return
        pool = _process_pool()
        jobs = [pool.submit((*k, look)) for k in todo]
        for job in jobs:
            while not job.done.wait(0.1):
                if cancel and cancel.is_set():
                    for j in jobs:
                        j.cancelled = True
                    return

    def decoded(self, z, x, y):
        """Parsed layers {name: Layer} of a source tile; shared by its overzoomed children."""
        key = (z, x, y)
        with self.lock:
            d = self.src_cache.get(key)
            if d is not None:
                self.src_cache.move_to_end(key)
                return d or None
        d = {}
        try:
            raw = self.store.raw(z, x, y)
            if raw is not None:
                d = {k: Layer(v) for k, v in decode_tile(raw).items()}
        except Exception as e:          # a damaged map package must not spoil the rest of the map
            print(f"map tile {z}/{x}/{y}: {e.__class__.__name__}: {e}", file=sys.stderr)
        with self.lock:
            self.src_cache[key] = d
            while len(self.src_cache) > 24:
                self.src_cache.popitem(last=False)
        return d or None

    def disk_path(self, z, x, y, look=PLAIN):
        return os.path.join(DISK_CACHE, STYLE_V, mapstyle.name(look), str(z), str(x), f"{y}.png")

    def from_disk(self, z, x, y, look):
        p = self.disk_path(z, x, y, look)
        try:
            surf = cairo.ImageSurface.create_from_png(p)
            surf.set_device_scale(look[2], look[2])
            with open(p[:-4] + ".lbl") as f:
                return surf, [json.loads(line) for line in f if line.strip()]
        except Exception:
            return None

    def to_disk(self, z, x, y, look, s):
        surf, labels = s
        if not surf:
            return
        p = self.disk_path(z, x, y, look)
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = f"{p[:-4]}.{os.getpid()}-{threading.get_ident()}"
            surf.write_to_png(tmp + ".tmp")
            with open(tmp + ".lbl.tmp", "w") as f:
                for lb in labels:
                    f.write(json.dumps(lb) + "\n")
            os.replace(tmp + ".lbl.tmp", p[:-4] + ".lbl")      # the picture goes last: it marks the tile as done
            os.replace(tmp + ".tmp", p)
        except Exception:
            pass

    def tile(self, z, x, y, look=PLAIN):
        """(cairo surface of 256 x 256 units or False, labels) for output tile z/x/y (z may exceed MAXZ)."""
        key = (look, z, x, y)
        with self.lock:
            s = self.cache.get(key)
            if s is not None:
                self.cache.move_to_end(key)
                return s
        s = self.from_disk(z, x, y, look) if z >= DISK_MINZ else None
        if s is None:
            s = self._render(z, x, y, look)
            if z >= DISK_MINZ:
                self.to_disk(z, x, y, look, s)
        with self.lock:
            self.cache[key] = s
            if len(self.cache) > 110:
                self.cache.popitem(last=False)
        return s

    def _render(self, z, x, y, look=PLAIN):
        dz = min(z, MAXZ)
        k = z - dz
        dx, dy = x >> k, y >> k
        layers = self.decoded(dz, dx, dy)
        if layers is None:
            return False, []
        c, scale = mapstyle.colours(look), look[2]
        over = look[1] == mapstyle.OVER         # on top of a satellite picture: only the ways and names
        outdoors = look[1] and not over
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, round(TILE * scale), round(TILE * scale))
        surf.set_device_scale(scale, scale)
        cr = cairo.Context(surf)
        if over:
            layers = {k: v for k, v in layers.items() if k not in ("landuse", "landcover", "water", "building", "aeroway")}
        else:
            cr.set_source_rgb(*c["land"])
            cr.paint()
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        sub = 1 << k
        ox, oy = (x - (dx << k)), (y - (dy << k))
        labels = []

        def setup(L):
            """Draw in the layer's own units; returns how large one of them is."""
            sc = TILE * sub / L.extent
            cr.identity_matrix()
            cr.translate(-ox * TILE, -oy * TILE)
            cr.scale(sc, sc)
            return sc

        def path(paths, close):
            for pts in paths:
                if not pts:
                    continue
                cr.move_to(*pts[0])
                for p in pts[1:]:
                    cr.line_to(*p)
                if close:
                    cr.close_path()

        def to_px(L, gx, gy):
            sc = TILE * sub / L.extent
            return round(gx * sc - ox * TILE, 1), round(gy * sc - oy * TILE, 1)

        def inside(px, py, m=0):
            return -m <= px < TILE + m and -m <= py < TILE + m

        def points(name, *shapes):
            """(properties, x, y) of a layer's points on this tile."""
            L = layers.get(name)
            for gt, p, g in L.features() if L else ():
                pp = geom_paths(g) if gt == 1 else None
                if pp:
                    px, py = to_px(L, *pp[0][0])
                    if inside(px, py):
                        yield p, px, py

        def along(L, g):
            """The longest line of a feature on this tile, thinned out, or None."""
            best = None
            for pts in geom_paths(g):
                run = []
                for q in (to_px(L, *q) for q in pts):
                    if not inside(*q, 6):
                        if len(run) > 1:
                            best = max(best or [], run, key=len_of)
                        run = []
                    elif not run or abs(q[0] - run[-1][0]) + abs(q[1] - run[-1][1]) > 4:
                        run.append(q)
                if len(run) > 1:
                    best = max(best or [], run, key=len_of)
            return best

        def len_of(pts):
            return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))

        # what grows and what the land is used for
        for lname, table in (("landuse", mapstyle.LANDUSE), ("landcover", mapstyle.LANDCOVER)):
            L = layers.get(lname)
            if not L:
                continue
            setup(L)
            for gt, p, g in L.features():
                col = table.get(p.get("subclass")) or table.get(p.get("class"))
                if gt != 3 or not col:
                    continue
                path(geom_paths(g), True)
                cr.set_source_rgba(*c[col], 0.55 if col == "town" and z < 11 else 1)
                cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
                cr.fill()
        L = layers.get("park")
        if L and not over:
            setup(L)
            cr.push_group()                 # one at a time: drawn together, overlapping areas cancel out
            cr.set_source_rgb(*c["park"])
            for gt, p, g in L.features():
                if gt == 3:
                    path(geom_paths(g), True)
                    cr.fill()
            cr.pop_group_to_source()
            cr.paint_with_alpha(0.45)
        L = layers.get("water")
        if L:
            setup(L)
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            for sometimes in (True, False):          # permanent water on top
                cr.set_source_rgb(*c["tidal" if sometimes else "water"])
                for gt, p, g in L.features():
                    if gt == 3 and bool(p.get("intermittent")) == sometimes:
                        path(geom_paths(g), True)
                        cr.fill()
        L = layers.get("waterway")
        if L:
            sc = setup(L)
            cr.set_source_rgb(*c["river"])
            for gt, p, g in L.features():
                cls = p.get("class")
                w = {"river": 2.2, "canal": 1.8}.get(cls, 1.0 if z >= 12 else 0)
                if gt != 2 or not w or p.get("brunnel") == "tunnel":
                    continue
                if not over:
                    cr.set_line_width(w * (1 if z >= 12 else 0.6) / sc)
                    path(geom_paths(g), False)
                    cr.stroke()
                if _name(p) and z >= (12 if cls == "river" else 15):
                    line = along(L, g)
                    if line:
                        labels.append(["ln", line, _name(p), 11 if cls == "river" else 10, "water_text", 5.2])
                    setup(L)
        L = layers.get("aeroway")
        if L:
            sc = setup(L)
            for gt, p, g in L.features():
                cr.set_source_rgb(*c["airport"])
                path(geom_paths(g), gt == 3)
                if gt == 3:
                    cr.fill()
                elif gt == 2:
                    cr.set_line_width((2 ** (z - 12) * (2.4 if p.get("class") == "runway" else 0.9)) / sc)
                    cr.set_source_rgb(*mapstyle.soften(c["airport"], 0.85))
                    cr.stroke()
        L = layers.get("building") if z >= 14 else None
        if L:
            sc = setup(L)
            cr.set_line_width(0.7 / sc)
            for gt, p, g in L.features():
                if gt == 3:
                    path(geom_paths(g), True)
                    cr.set_source_rgba(*c["building"], 0.6 if z == 14 else 1)
                    cr.fill_preserve()
                    cr.set_source_rgba(*c["building_edge"], 0.4 if z == 14 else 0.9)
                    cr.stroke()
        L = layers.get("boundary")
        if L:
            sc = setup(L)
            for gt, p, g in L.features():
                lvl = p.get("admin_level", 9)
                if gt != 2 or lvl > 4 or p.get("maritime"):
                    continue
                cr.set_source_rgba(*c["border"], 0.8 if lvl <= 2 else 0.5)
                cr.set_line_width((1.8 if lvl <= 2 else 1.2) / sc)
                cr.set_dash([7 / sc, 3 / sc, 1.5 / sc, 3 / sc])
                path(geom_paths(g), False)
                cr.stroke()
            cr.set_dash([])

        # ways: trails, then all outlines of roads, then the roads, the minor ones first
        L = layers.get("transportation")
        if L:
            sc = setup(L)
            roads, trails, rails, ferries = [], [], [], []
            for gt, p, g in L.features():
                cls = p.get("class")
                if gt != 2:
                    if gt == 3 and p.get("subclass") in ("pedestrian", "platform") and z >= 14:
                        path(geom_paths(g), True)
                        cr.set_source_rgb(*c["shops"])
                        cr.fill()
                    continue
                if cls in ("path", "track"):
                    # pavements and stairs only close up: in towns they would cover everything
                    if z >= (15 if p.get("subclass") in ("footway", "steps", "pedestrian", "platform", "corridor") else 12):
                        trails.append((geom_paths(g), p))
                elif cls in ("rail", "transit"):
                    rails.append((geom_paths(g), p))
                elif cls == "ferry":
                    ferries.append(geom_paths(g))
                elif cls.removesuffix("_construction") in mapstyle.WIDTH:
                    w = mapstyle.width(mapstyle.WIDTH[cls.removesuffix("_construction")], z)
                    if p.get("ramp"):
                        w *= 0.7
                    if over:
                        w *= 0.75
                    if w and not (p.get("brunnel") == "tunnel" and z < 13):
                        roads.append((mapstyle.ORDER.index(cls.removesuffix("_construction")) + 10 * (p.get("layer") or 0) * (z >= 13), cls, w, geom_paths(g), p))
            big = 1.25 if outdoors else 1
            tw = mapstyle.width(mapstyle.TRAIL_WIDTH, z) * big
            for pp, p in trails:
                kind = mapstyle.trail(p)
                w = tw * (1.15 if kind == "track" else 1)
                cr.set_line_cap(cairo.LINE_CAP_BUTT)
                cr.set_source_rgba(*c["halo"], 0.35)            # a light edge, so that they show in the woods
                cr.set_line_width((w + 1.8) / sc)
                path(pp, False)
                cr.stroke()
                cr.set_source_rgba(*c[kind], 0.45 if p.get("access") == "no" else 1)
                cr.set_line_width(w / sc)
                cr.set_dash([d * (1 + 0.15 * (z - 14)) / sc for d in ((1.3, 1.3) if p.get("subclass") == "steps" else mapstyle.TRAILS[kind])])
                path(pp, False)
                cr.stroke()
                cr.set_dash([])
            cr.set_source_rgb(*c["ferry"])
            cr.set_line_width(1.3 / sc)
            cr.set_dash([6 / sc, 4 / sc])
            for pp in ferries:
                path(pp, False)
            cr.stroke()
            cr.set_dash([])
            roads.sort(key=lambda r: r[0])
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            if z >= 11:
                for _, cls, w, pp, p in roads:
                    main = cls in ("motorway", "trunk", "primary")
                    bridge = p.get("brunnel") == "bridge" and z >= 13
                    if (z < 13 or over and z < 15) and not main:
                        continue
                    cr.set_source_rgba(*c["border" if bridge else "casing_big" if main else "casing"], 0.8 if p.get("brunnel") != "tunnel" else 0.35)
                    cr.set_line_width((w + (3.2 if bridge else 1.3)) / sc)
                    cr.set_line_cap(cairo.LINE_CAP_BUTT if bridge else cairo.LINE_CAP_ROUND)
                    path(pp, False)
                    cr.stroke()
                cr.set_line_cap(cairo.LINE_CAP_ROUND)
            for _, cls, w, pp, p in roads:
                col = c[cls.removesuffix("_construction")]
                if z < 13 and cls in ("tertiary", "minor", "service") and not look[0]:
                    col = c["casing"]                           # without an outline white ones wouldn't be seen
                faint = over and z < 16 and cls in ("minor", "service")         # or a town would be all streets and no picture
                cr.set_source_rgba(*col, 0.45 if p.get("brunnel") == "tunnel" or faint else 1)
                cr.set_line_width(w / sc)
                if cls.endswith("_construction"):
                    cr.set_dash([4 / sc, 3 / sc])
                path(pp, False)
                cr.stroke()
                cr.set_dash([])
            rw = mapstyle.width(mapstyle.RAIL_WIDTH, z)
            cr.set_line_cap(cairo.LINE_CAP_BUTT)
            for pp, p in rails if rw else ():
                if p.get("brunnel") == "tunnel" or z < 13 and p.get("service"):
                    continue
                cr.set_source_rgb(*c["rail"])
                cr.set_line_width(rw * (0.6 if p.get("service") else 1) / sc)
                path(pp, False)
                cr.stroke()
                if z >= 14 and not p.get("service"):
                    cr.set_source_rgb(*c["rail_gap"])
                    cr.set_line_width(rw * 0.5 / sc)
                    cr.set_dash([6 / sc, 6 / sc])
                    path(pp, False)
                    cr.stroke()
                    cr.set_dash([])

        # names: drawn later over the whole picture (maplabels.py), so that none is cut off at the edge of a tile
        for p, px, py in points("place"):
            size, from_z = mapstyle.PLACE.get(p.get("class"), (0, 99))
            if z >= from_z and _name(p):
                cls = p["class"]
                grown = size + max(0, min(4, z - from_z - 2)) * (0.9 if cls in ("city", "town") else 0.4)
                labels.append(["pt", px, py, _name(p), round(grown, 1), "city_text" if cls in ("city", "town", "village") else "text2",
                               list(mapstyle.PLACE).index(cls) * 0.4 + min(9, p.get("rank") or 9) * 0.02, 1 if cls in ("country", "state", "city", "town") else 0])
        for name, colour, imp, from_z, style in (("water_name", "water_text", 3.6, 8, 2), ("park", "park_text", 5.4, 12, 0)):
            L = layers.get(name)
            for gt, p, g in L.features() if L and z >= from_z else ():
                if not _name(p):
                    continue
                if gt == 1:
                    px, py = to_px(L, *geom_paths(g)[0][0])
                    if inside(px, py):
                        labels.append(["pt", px, py, _name(p), 11.5, colour, imp, style])
                elif gt == 2 and name == "water_name":
                    line = along(L, g)
                    if line:
                        labels.append(["ln", line, _name(p), 11.5, colour, imp])
        if z >= 11:
            for p, px, py in points("mountain_peak"):
                ele = f"{int(p['ele'])} m" if p.get("ele") else ""
                if _name(p) or z >= 13:
                    labels.append(["pk", px, py, f"{_name(p)} {ele}".strip(), 4.4])
        if z >= 17:
            for p, px, py in points("housenumber"):
                labels.append(["no", px, py, str(p.get("housenumber", ""))])
        L = layers.get("transportation_name")
        shields, named = set(), {}
        for gt, p, g in L.features() if L and z >= 8 else ():
            cls = p.get("class")
            line = along(L, g) if gt == 2 else None
            if not line:
                continue
            ref = (p.get("ref") or "").split(";")[0]
            if ref and len(ref) <= 7 and ref not in shields and cls in mapstyle.BIG and z >= {"motorway": 8, "trunk": 8, "primary": 9}.get(cls, 11):
                shields.add(ref)
                labels.append(["sh", *line[len(line) // 2], ref, cls, 1.5 + 0.3 * mapstyle.BIG.index(cls)])
            nm = _name(p)
            if nm and nm != ref and z >= {"motorway": 13, "trunk": 13, "primary": 13, "secondary": 14, "tertiary": 14, "track": 14, "path": 14}.get(cls, 15):
                if cls == "path" and p.get("subclass") in ("footway", "steps", "pedestrian") and z < 16:
                    continue
                if len_of(line) > len_of(named.get(nm, (None, []))[1]):
                    named[nm] = p, line
        for nm, (p, line) in named.items():
            cls = p.get("class")
            trail = cls in ("path", "track")
            labels.append(["ln", line, nm, 10.5 if trail else 12 if cls in mapstyle.BIG else 11, mapstyle.trail(p) if trail else "text",
                           5 if cls in mapstyle.BIG else 6.6 if trail else 7])
        surf.flush()
        return surf, labels


class _Job:
    def __init__(self, key):
        self.key = key
        self.done = threading.Event()       # drawn, or given up on (then the caller draws it itself)
        self.cancelled = False


class _Workers:
    """A few helper processes (vtile_worker.py) that draw tiles into the disk cache in parallel.
    One that dies is replaced; if they keep dying, jobs are handed straight back."""

    def __init__(self, n):
        self.q = queue.Queue()
        self.procs = {}                     # thread -> its helper process
        for _ in range(n):
            threading.Thread(target=self._feed, daemon=True).start()

    @staticmethod
    def _spawn():
        here = os.path.dirname(os.path.abspath(__file__))
        return subprocess.Popen([sys.executable, "-u", os.path.join(here, "vtile_worker.py")],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, bufsize=1, env={**os.environ, "TD_STYLE_V": STYLE_V, "TD_VTILES": DISK_CACHE})

    def _feed(self):
        me = threading.get_ident()
        p, fails, failed_at = None, 0, 0.0
        while True:
            job = self.q.get()
            if not job.cancelled and (fails < 3 or time.monotonic() - failed_at > 30):
                try:
                    if p is None:
                        p = self.procs[me] = self._spawn()
                    z, x, y, look = job.key
                    p.stdin.write(f"{z} {x} {y} {int(look[0])} {int(look[1])} {look[2]}\n")
                    p.stdin.flush()
                    if not p.stdout.readline():
                        raise OSError("map helper process ended")
                    fails = 0
                except (OSError, ValueError):
                    if p:
                        p.kill()
                        p.wait()
                    p, fails, failed_at = None, fails + 1, time.monotonic()
            job.done.set()

    def submit(self, key):
        job = _Job(key)
        self.q.put(job)
        return job


_POOL = None
_POOL_LOCK = threading.Lock()


def _process_pool():
    global _POOL
    with _POOL_LOCK:
        if _POOL is None:
            _POOL = _Workers(max(1, min(3, (os.cpu_count() or 2) - 1)))
        return _POOL
