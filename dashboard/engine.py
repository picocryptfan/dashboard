"""Map engine for the Dashboard: projection, offline map rendering, gpsd, compass."""
import array
import glob
import io
import json
import math
import mmap
import os
import socket
import sqlite3
import struct
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402
import cairo  # noqa: E402
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

import radio  # noqa: E402
import vector  # noqa: E402
import dem  # noqa: E402
import datalayers  # noqa: E402
import maplabels  # noqa: E402
import mapstyle  # noqa: E402
import places  # noqa: E402
from icons import FONT  # noqa: E402

HOME = os.path.expanduser("~")
BASEMAP_DIR = f"{HOME}/Charts/OSM-Basemap-2024.4"
WORLD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "basemap")       # the coarse coast of the whole world comes with the program


def basemap(name):
    """Where the outlines of the land are, without their ending: the fetched ones, else those that come with the program."""
    mine = f"{BASEMAP_DIR}/basemap_{name}"
    return mine if os.path.exists(mine + ".shp") else f"{WORLD}/basemap_{name}"
MBTILES_GLOB = f"{HOME}/Charts/**/*.mbtiles"
CACHE = f"{HOME}/.cache/gridsquare"
TILE = 256

# ------------------------------------------------------------------ projection
def merc_y(lat):
    lat = max(min(lat, 85.05), -85.05)
    return (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2


def inv_merc_y(y):
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y))))


class View:
    def __init__(self, lat, lon, zoom, w, h, margin=0, plain=False):
        """margin: how much of w and h, on every side, is outside the screen. plain: for the coarse picture underneath, without lettering."""
        self.lat, self.lon, self.zoom, self.w, self.h, self.margin, self.plain = lat, lon, zoom, w, h, margin, plain
        self.size = TILE * 2 ** zoom            # px around the whole world
        self.ox, self.oy = (lon + 180) / 360 * self.size - w / 2, merc_y(lat) * self.size - h / 2

    def offscreen(self, px, py, size):
        """Whether a tile at px, py is entirely in the margin."""
        m = self.margin
        return m > 0 and not (px + size > m and py + size > m and px < self.w - m and py < self.h - m)

    def origin(self):
        return self.ox, self.oy

    def to_px(self, lat, lon):
        return (lon + 180) / 360 * self.size - self.ox, merc_y(lat) * self.size - self.oy

    def to_ll(self, x, y):
        return inv_merc_y((y + self.oy) / self.size), (x + self.ox) / self.size * 360 - 180

    def bounds(self):
        n, w = self.to_ll(0, 0)
        s, e = self.to_ll(self.w, self.h)
        return s, w, n, e


# ------------------------------------------------------------------ shapefiles
class Shapefile:
    """Minimal polygon shapefile reader with a cached bbox index."""

    def __init__(self, path):
        self.f = open(path + ".shp", "rb")
        self.mm = mmap.mmap(self.f.fileno(), 0, access=mmap.ACCESS_READ)
        os.makedirs(CACHE, exist_ok=True)
        idx = os.path.join(CACHE, os.path.basename(path) + ".idx")
        self.idx = array.array("d")
        if os.path.exists(idx) and os.path.getmtime(idx) >= os.path.getmtime(path + ".shp"):
            with open(idx, "rb") as fh:
                self.idx.frombytes(fh.read())
        if not self.idx:
            shx = open(path + ".shx", "rb").read()
            for i in range((len(shx) - 100) // 8):
                off = struct.unpack_from(">i", shx, 100 + i * 8)[0] * 2 + 8
                if struct.unpack_from("<i", self.mm, off)[0] != 5:
                    continue
                xmin, ymin, xmax, ymax = struct.unpack_from("<4d", self.mm, off + 4)
                self.idx.extend((xmin, ymin, xmax, ymax, float(off)))
            tmp = f"{idx}.{os.getpid()}.tmp"        # swapped in whole: half an index would hide coastlines
            with open(tmp, "wb") as fh:
                fh.write(self.idx.tobytes())
            os.replace(tmp, idx)

    def polygons(self, s, w, n, e, least=0):
        """The outlines in this area, without those smaller than `least` degrees both ways."""
        if not hasattr(self, "_np"):
            self._np = np.frombuffer(self.idx, dtype=np.float64).reshape(-1, 5)
        a = self._np
        hit = np.nonzero((a[:, 0] <= e) & (a[:, 2] >= w) & (a[:, 1] <= n) & (a[:, 3] >= s)
                         & ((a[:, 2] - a[:, 0] > least) | (a[:, 3] - a[:, 1] > least)))[0]
        mm = self.mm
        for i in hit:
            off = int(a[i, 4])
            nparts, npts = struct.unpack_from("<ii", mm, off + 36)
            parts = struct.unpack_from(f"<{nparts}i", mm, off + 44)
            pstart = off + 44 + 4 * nparts
            pts = memoryview(mm)[pstart:pstart + 16 * npts].cast("d")
            bounds = list(parts) + [npts]
            for k in range(nparts):
                yield pts[bounds[k] * 2:bounds[k + 1] * 2]


# ------------------------------------------------------------------ mbtiles
class MBTiles:
    def __init__(self, path):
        self.path = path
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
        meta = dict(db.execute("SELECT name, value FROM metadata").fetchall())
        self.chart = meta.get("type") == "chart"          # nautical: for the marine map only
        self.minz = int(meta.get("minzoom", 0))
        self.maxz = int(meta.get("maxzoom", 14))
        b = [float(v) for v in meta.get("bounds", "-180,-85,180,85").split(",")]
        self.bounds = b  # w s e n
        db.close()
        self.local = threading.local()

    def db(self):
        if not hasattr(self.local, "db"):
            self.local.db = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, check_same_thread=False)
        return self.local.db

    def tile(self, z, x, y):
        r = self.db().execute(
            "SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?",
            (z, x, 2 ** z - 1 - y)).fetchone()
        return r[0] if r else None


def placed(labels, px, py, sc):
    """A tile's names where they belong on the whole picture."""
    out = []
    for what, *at in labels:
        if what == "ln":
            at[0] = [(px + lx * sc, py + ly * sc) for lx, ly in at[0]]
        else:
            at[:2] = px + at[0] * sc, py + at[1] * sc
        out.append([what, *at])
    return out


def decoded(data):
    """A PNG or JPEG file as a cairo picture."""
    im = Image.open(io.BytesIO(data))
    if im.mode in ("RGB", "L"):
        form, mode, raw = cairo.FORMAT_RGB24, "RGB", "BGRX"
    else:
        form, mode, raw = cairo.FORMAT_ARGB32, "RGBa", "BGRa"
        im = im.convert("RGBA")
    w, h = im.size
    return cairo.ImageSurface.create_for_data(bytearray(im.convert(mode).tobytes("raw", raw)), form, w, h, 4 * w)


# ------------------------------------------------------------------ renderer
class Renderer:
    def __init__(self):
        self.shapes = {}
        for name in ("crude_10x10", "low", "high", "full"):
            if os.path.exists(basemap(name) + ".shp"):
                self.shapes[name] = None  # lazy
        self.pool = None
        self.look_again()
        self.tile_cache = OrderedDict()
        self.lock = threading.Lock()
        self.vector = vector.VectorRenderer()
        self.raster_cache = OrderedDict()
        self.night_cache = OrderedDict()
        self.fetcher = None
        self.opts = {}
        self.shape_lock = threading.Lock()

    def look_again(self):
        """Reads which map files there are; again after one was added."""
        there = []
        for p in sorted(glob.glob(MBTILES_GLOB, recursive=True)):
            try:
                there.append(MBTiles(p))
            except Exception:
                pass
        self.mbtiles = there

    def shape(self, name):
        with self.shape_lock:
            if self.shapes.get(name) is None:
                self.shapes[name] = Shapefile(basemap(name))
            return self.shapes[name]

    def level(self, zoom):
        if zoom < 3.5 and "crude_10x10" in self.shapes:
            return "crude_10x10"
        if zoom < 8 and "low" in self.shapes:
            return "low"
        return next((k for k in ("high", "low", "crude_10x10") if k in self.shapes), None)

    def get_tile(self, mb, z, x, y):
        key = (mb.path, z, x, y)
        with self.lock:
            if key in self.tile_cache:
                self.tile_cache.move_to_end(key)
                return self.tile_cache[key]
        try:
            data = mb.tile(z, x, y)
            if not data:
                return None         # not remembered: the file may still be downloading
            surf = decoded(data)
        except (sqlite3.Error, OSError, ValueError, SyntaxError, Image.DecompressionBombError):   # damaged
            return None
        with self.lock:
            self.tile_cache[key] = surf
            while len(self.tile_cache) > 400:
                self.tile_cache.popitem(last=False)
        return surf

    def ahead(self, make, tiles):
        """Make the pictures for these tiles (z, x, y) on several processor cores; whoever draws them finds them ready."""
        if self.pool is None:
            self.pool = ThreadPoolExecutor(3, thread_name_prefix="tiles")
        return list(self.pool.map(lambda t: make(*t), tiles))

    def paint_files(self, cr, v, tz, box, dark, cancel, chart):
        """The map files on the disk: the topographic ones, or the nautical. False when it was cancelled."""
        w, s, e, n = box
        for mb in self.mbtiles:
            bw, bs, be, bn = mb.bounds
            if mb.chart != chart or be < w or bw > e or bn < s or bs > n or tz < mb.minz:
                continue
            z = min(max(tz, mb.minz), mb.maxz)
            there = list(self.tiles_in_view(v, z))

            def sheet(x, y, *_, mb=mb, z=z):
                t = None if cancel.is_set() else self.get_tile(mb, z, x, y)
                return self.at_night((mb.path, z, x, y), t) if t and dark else t
            pics = self.ahead(sheet, there)
            if cancel.is_set():
                return False
            for (x, y, px, py, sc), t in zip(there, pics):
                if t is not None:
                    self.paint_tile(cr, t, px, py, sc)
        return True

    def tiles_in_view(self, v, z):
        """Yield (x, y, px, py, scale) for tiles of zoom z covering the view."""
        n = 1 << z
        scale = 2 ** (v.zoom - z)
        ox, oy = v.origin()
        ts = TILE * scale
        x0, x1 = int(math.floor(ox / ts)), int(math.floor((ox + v.w) / ts))
        y0, y1 = max(0, int(math.floor(oy / ts))), min(n - 1, int(math.floor((oy + v.h) / ts)))
        for ty in range(y0, y1 + 1):
            for tx in range(x0, x1 + 1):
                yield tx % n, ty, tx * ts - ox, ty * ts - oy, scale

    def raster(self, src, z, x, y, saved_only=False, later=False):
        """A downloaded map tile. saved_only: from the disk, without asking for it from the internet.
        later: it isn't on screen, so download it after those that are."""
        if not self.fetcher:
            return None
        data = self.fetcher.saved(src, z, x, y) if saved_only else self.fetcher.get(src, z, x, y, later)
        if not data:
            return None
        key = (src, z, x, y, len(data), data[-24:])
        with self.lock:
            if key in self.raster_cache:
                self.raster_cache.move_to_end(key)
                return self.raster_cache[key]
        try:
            surf = cairo.ImageSurface.create_from_png(io.BytesIO(data)) if data.startswith(b"\x89PNG") else decoded(data)
        except Exception:
            surf = None
        with self.lock:
            self.raster_cache[key] = surf
            while len(self.raster_cache) > 300:
                self.raster_cache.popitem(last=False)
        return surf

    def at_night(self, key, surf):
        """A ready-made map tile in night colours."""
        with self.lock:
            s = self.night_cache.get(key)
        if s is None:
            s = mapstyle.night_picture(surf)
            with self.lock:
                self.night_cache[key] = s
                while len(self.night_cache) > 200:
                    self.night_cache.popitem(last=False)
        return s

    def paint_tile(self, cr, surf, px, py, scale):
        cr.save()
        if scale == 1:                      # exactly on the screen's own dots, or it would be blurred
            dots = cr.get_target().get_device_scale()[0]
            px, py = round(px * dots) / dots, round(py * dots) / dots
        cr.translate(px, py)
        cr.scale(scale, scale)
        cr.set_source_surface(surf, 0, 0)
        src = cr.get_source()
        src.set_filter(cairo.FILTER_GOOD if scale != 1 else cairo.FILTER_FAST)
        src.set_extend(cairo.EXTEND_PAD)   # no faint seams between scaled tiles
        cr.set_antialias(cairo.ANTIALIAS_NONE)
        cr.rectangle(0, 0, TILE, TILE)
        cr.fill()
        cr.restore()

    def paint_from(self, cr, src, z, x, y, px, py, sc, later=False, dark=False, maxz=99):
        """Paint a tile of a ready-made map. Where it isn't there (yet), or the map ends at maxz: that part of a coarser one,
        enlarged. False: there is none either."""
        first = max(0, z - maxz)
        for up in range(first, first + 6):
            if up > z:
                break
            at = z - up, x >> up, y >> up
            t = self.raster(src, *at, saved_only=up > first, later=later)
            if not t:
                continue
            if dark:
                t = self.at_night((src, *at), t)
            if not up:
                self.paint_tile(cr, t, px, py, sc)
                return True
            m = (1 << up) - 1
            cr.save()
            cr.rectangle(px, py, TILE * sc, TILE * sc)
            cr.clip()
            self.paint_tile(cr, t, px - (x & m) * TILE * sc, py - (y & m) * TILE * sc, sc * (1 << up))
            cr.restore()
            return True
        return False

    def paint_pictures(self, cr, v, scale, cancel):
        """The satellite map: for each tile the sharpest picture there is, and until that is loaded a coarser one. False: cancelled."""
        import satellite
        z = min(max(0, round(v.zoom + math.log2(scale))), 19)           # in the screen's own dots
        there = list(self.tiles_in_view(v, z))
        maxz = {k: c["maxz"] for k, c in satellite.SOURCES.items()}

        def ready(x, y, px, py, sc):                # reading the pictures is most of the work: on several cores
            if not cancel.is_set():
                for src in satellite.sources(z, x, y):
                    up = max(0, z - maxz[src])
                    self.raster(src, z - up, x >> up, y >> up, later=v.offscreen(px, py, TILE * sc))
        self.ahead(ready, there)
        for x, y, px, py, sc in there:
            if cancel.is_set():
                return False
            later = v.offscreen(px, py, TILE * sc)
            want = satellite.sources(z, x, y)
            if "satworld" not in want and not self.raster(want[0], z, x, y, later=later):      # it isn't here yet, or can't be had offline
                self.paint_from(cr, "satworld", z, x, y, px, py, sc, later=True, maxz=maxz["satworld"])
            for src in want:
                self.paint_from(cr, src, z, x, y, px, py, sc, later, maxz=maxz[src])
        return True

    def fill_land(self, cr, v, lvl, cancel):
        """Fill the land in the colour set on cr. False: cancelled."""
        s, w, n, e = v.bounds()
        size = v.size
        ox, oy = v.origin()
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        for pts in self.shape(lvl).polygons(s - 0.5, w - 0.5, n + 0.5, e + 0.5, 0.7 * 360 / size):
            if cancel.is_set():
                return False
            p = np.asarray(pts).reshape(-1, 2)
            x = (p[:, 0] + 180) / 360 * size - ox
            y = (1 - np.arcsinh(np.tan(np.radians(np.clip(p[:, 1], -85.05, 85.05)))) / np.pi) / 2 * size - oy
            step = np.floor(x) + 1e6 * np.floor(y)          # one point per pixel is enough
            keep = np.append(True, step[1:] != step[:-1])
            for q in zip(x[keep].tolist(), y[keep].tolist()):
                cr.line_to(*q)
            cr.close_path()
            cr.fill()
        return True

    def land(self, surf, v, cancel):
        """The land part of a map picture, the rest transparent: to put over the waves."""
        cut = cairo.ImageSurface(cairo.FORMAT_ARGB32, surf.get_width(), surf.get_height())
        cut.set_device_scale(*surf.get_device_scale())
        cr = cairo.Context(cut)
        lvl = "high" if "high" in self.shapes and v.zoom >= 5 else self.level(v.zoom)
        if lvl:
            self.fill_land(cr, v, lvl, cancel)
        cr.set_operator(cairo.OPERATOR_IN)
        cr.set_source_surface(surf, 0, 0)
        cr.paint()
        return cut

    def render(self, v, cancel):
        from feeds import TILE_SOURCES          # here: feeds is only needed for drawing
        o = self.opts
        scale = o.get("scale") or 1             # the screen's own dots for one unit of size
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, max(1, round(v.w * scale)), max(1, round(v.h * scale)))
        surf.set_device_scale(scale, scale)
        cr = cairo.Context(surf)
        marine = o.get("base") == "marine"
        topo = o.get("base") == "topo"
        dark = bool(o.get("dark"))
        drawn = o.get("base", "street") == "street" or topo and not o.get("sheets")     # our own drawing, not ready-made pictures
        above = o.get("base") == "satellite"        # pictures from above, with our own ways and names on them
        look = (True, mapstyle.OVER, o.get("tiles", scale)) if above else (dark, topo, o.get("tiles", scale))
        style = mapstyle.colours(look)
        # marine: chart colours everywhere, so areas without a saved chart still look like a chart
        cr.set_source_rgb(*((0.09, 0.13, 0.16) if dark else (0.80, 0.89, 0.95)) if marine else style["water"])
        cr.paint()
        s, w, n, e = v.bounds()
        # --- coastline shapefile (world fallback and low zoom)
        lvl = self.level(v.zoom)
        if lvl:
            cr.set_source_rgb(*((0.27, 0.24, 0.13) if dark else (0.86, 0.79, 0.56)) if marine else style["land"])
            if not self.fill_land(cr, v, lvl, cancel):
                return None
        tz = max(0, int(round(v.zoom)))
        labels = []
        base = o.get("base", "street")
        # --- street map: offline vector (or online OSM raster)
        if base == "online" and v.zoom >= 2:
            z = min(tz, 19)
            for x, y, px, py, sc in self.tiles_in_view(v, z):
                if cancel.is_set():
                    return None
                t = self.raster("osm", z, x, y, later=v.offscreen(px, py, TILE * sc))
                if t and dark:
                    t = self.at_night(("osm", z, x, y), t)
                if t is None and self.vector.ok() and z >= 7:
                    t = self.vector.tile(z, x, y, look)[0]
                if t:
                    self.paint_tile(cr, t, px, py, sc)
        elif self.vector.ok() and v.zoom >= 6.5 and drawn:
            z = max(7, tz)
            tl = list(self.tiles_in_view(v, z))
            self.vector.warm([(z, x, y) for x, y, *_ in tl], cancel, look)
            for x, y, px, py, sc in tl:
                if cancel.is_set():
                    return None
                t, lbls = self.vector.tile(z, x, y, look)
                if t:
                    self.paint_tile(cr, t, px, py, sc)
                    labels += placed(lbls, px, py, sc)
        if above:
            if not self.paint_pictures(cr, v, scale, cancel):
                return None
            if dark:
                cr.set_source_rgba(0, 0, 0, 0.42)
                cr.paint()
            if o.get("names") and self.vector.ok() and v.zoom >= 6.5:
                z = max(7, tz)
                tl = list(self.tiles_in_view(v, z))
                self.vector.warm([(z, x, y) for x, y, *_ in tl], cancel, look)
                cr.push_group()
                for x, y, px, py, sc in tl:
                    if cancel.is_set():
                        return None
                    t, lbls = self.vector.tile(z, x, y, look)
                    if t:
                        self.paint_tile(cr, t, px, py, sc)
                        labels += placed(lbls, px, py, sc)
                cr.pop_group_to_source()
                cr.paint_with_alpha(0.62)
        # --- marine charts (CHS ENC via WMS, cached on disk for offline use)
        if base == "marine" and v.zoom >= 5:
            if not self.paint_files(cr, v, tz, (w, s, e, n), dark, cancel, True):
                return None
            z = min(tz, TILE_SOURCES["chs"]["maxz"])
            for x, y, px, py, sc in self.tiles_in_view(v, z):
                if cancel.is_set():
                    return None
                self.paint_from(cr, "chs", z, x, y, px, py, sc, v.offscreen(px, py, TILE * sc), dark)
        # --- topo (NRCan MBTiles)
        if topo and not drawn:
            if not self.paint_files(cr, v, tz, (w, s, e, n), dark, cancel, False):
                return None
        # --- terrain (offline elevation): hillshade, slope angle, contours
        # topo always has relief and contours; other maps only if the layer is switched on
        want = set(o.get("terrain", ())) | ({"hillshade", "contours"} if topo else set())
        lines = lambda z, x, y: dem.contour_tile(z, x, y, look)                         # noqa: E731
        terr = [k for k in ("slope", "hillshade", "contours") if k in want]
        if terr and dem.available() and v.zoom >= 6:
            z = min(tz, 15)
            fns = {"hillshade": dem.hillshade, "slope": dem.slope_tile, "contours": lines}
            there = list(self.tiles_in_view(v, z))
            for k in terr:
                pics = self.ahead(lambda x, y, *_: None if cancel.is_set() else fns[k](z, x, y), there)
                if cancel.is_set():
                    return None
                for (x, y, px, py, sc), t in zip(there, pics):
                    if t:
                        self.paint_tile(cr, t, px, py, sc)
                        if k == "contours":
                            labels += [["ht", px + a * sc, py + b * sc, s] for a, b, s in dem.heights.get((z, x, y), ())]
        data = o.get("data", ())
        if data:
            datalayers.draw_areas(cr, v, data, cancel)
            if "lanes" in data:
                datalayers.draw_lanes(cr, v, cancel)
            labels += datalayers.draw_trails(cr, v, data, style, cancel)
        if o.get("mine"):
            labels += datalayers.draw_mine(cr, v, style)
        # --- online overlays
        for src in ("seamark", "radar", "lightning"):
            if src not in o.get("overlays", ()):
                continue
            z = min(tz, TILE_SOURCES[src]["maxz"])
            if src == "seamark" and z < 9:
                continue
            for x, y, px, py, sc in self.tiles_in_view(v, z):
                if cancel.is_set():
                    return None
                t = self.raster(src, z, x, y, later=v.offscreen(px, py, TILE * sc))
                if t:
                    if src in ("radar", "lightning"):
                        cr.push_group()
                        self.paint_tile(cr, t, px, py, sc)
                        cr.pop_group_to_source()
                        cr.paint_with_alpha(0.7)
                    else:
                        self.paint_tile(cr, t, px, py, sc)
        if o.get("greyline"):
            self.draw_greyline(cr, v)
        if o.get("plain"):
            return None if cancel.is_set() else surf
        if drawn and v.zoom >= 10.5 or above and o.get("names") and v.zoom >= 15:
            for p in places.on_map(s, w, n, e, v.zoom - 1.7 * above):       # fewer on a picture: it is there to be looked at
                labels.append(["poi", *v.to_px(p["lat"], p["lon"]), p["kind"], p["name"], maplabels.rank(p["kind"], p["weight"]),
                               v.zoom >= min(15, places.KINDS[p["kind"]][4] + 0.6)])
        if labels:
            maplabels.draw(cr, labels, look, o.get("turn", 0), o.get("big", 1.0))
        if data:
            datalayers.draw_points(cr, v, data - {"bathymetry"} if marine else data, cancel, dark, turn=o.get("turn", 0))
        return None if cancel.is_set() else surf

    def draw_greyline(self, cr, v):
        """Darken the night side: worked out on a coarse grid, then stretched smoothly over the map."""
        dec, sublon = radio.sun_position()
        step = 8
        W, H = int(v.w) // step + 2, int(v.h) // step + 2
        ox, oy = v.origin()
        lon = np.radians((np.arange(W) * step + ox) / v.size * 360 - 180 - sublon)
        lat = np.arctan(np.sinh(np.pi * (1 - 2 * (np.arange(H) * step + oy) / v.size)))[:, None]
        d = math.radians(dec)
        el = np.degrees(np.arcsin(np.sin(lat) * math.sin(d) + np.cos(lat) * math.cos(d) * np.cos(lon)))
        dark = np.where(el >= 0, 0, 0.12 + 0.26 * np.clip(-el / 12, 0, 1))     # twilight -> night at -12 deg
        mask = cairo.ImageSurface(cairo.FORMAT_A8, W, H)
        np.ndarray((H, mask.get_stride()), np.uint8, mask.get_data())[:, :W] = (dark * 255).astype(np.uint8)
        mask.mark_dirty()
        cr.save()
        cr.scale(step, step)
        cr.set_source_rgb(0.02, 0.03, 0.15)
        shade = cairo.SurfacePattern(mask)
        shade.set_extend(cairo.EXTEND_PAD)
        cr.mask(shade)
        cr.restore()
        # subsolar point
        sx, sy = v.to_px(dec, sublon)
        cr.set_source_rgba(1.0, 0.85, 0.0, 0.9)
        cr.arc(sx, sy, 10, 0, 2 * math.pi)
        cr.fill()


# ------------------------------------------------------------------ gpsd
class GPS(threading.Thread):
    def __init__(self, cb):
        super().__init__(daemon=True)
        self.cb = cb
        self.device, self.fix_at = None, 0.0
        self.others = {}            # what a second receiver said last

    def ours(self, m, now):
        """With two receivers plugged in, use one of them, so the position doesn't jump between them.
        The other takes over when the first has had no position for 5 seconds."""
        dev = m.get("device")
        if dev and dev != self.device and (self.device is None or now - self.fix_at > 5):
            if m["class"] == "TPV" and m.get("mode", 0) >= 2 or self.device is None:
                self.device = dev
        fixed = m["class"] == "TPV" and m.get("mode", 0) >= 2 and "lat" in m and "lon" in m
        if dev != self.device:
            if fixed:
                self.others[dev] = now, m["lat"], m["lon"], m.get("eph") or 15
            return False
        if fixed:
            self.fix_at = now
            for t, *pos in self.others.values():
                if now - t < 2:
                    m["other"] = pos
        return True

    def run(self):
        while True:
            try:
                with socket.create_connection(("127.0.0.1", 2947), timeout=10) as sk:
                    sk.sendall(b'?WATCH={"enable":true,"json":true};\n')
                    for line in sk.makefile("r"):
                        try:
                            m = json.loads(line)
                        except ValueError:
                            continue
                        if m.get("class") in ("TPV", "SKY") and self.ours(m, time.monotonic()):
                            GLib.idle_add(self.cb, m)
            except OSError:
                GLib.idle_add(self.cb, {"class": "ERR"})
            threading.Event().wait(5)


# ------------------------------------------------------------------ compass (Intel sensor hub magnetometer)
def find_compass():
    for d in sorted(glob.glob("/sys/bus/iio/devices/iio:device*")):
        try:
            if open(f"{d}/name").read().strip() == "magn_3d" and \
                    os.path.exists(f"{d}/in_rot_from_north_magnetic_tilt_comp_raw"):
                scale = float(open(f"{d}/in_rot_scale").read())
                return f"{d}/in_rot_from_north_magnetic_tilt_comp_raw", scale
        except (OSError, ValueError):
            pass
    return None, None


class Compass(Gtk.DrawingArea):
    """Dial: red needle = true north, orange arrow = bearing to selected target."""

    def __init__(self, app):
        super().__init__(content_width=120, content_height=120)
        self.app = app
        self.path, self.scale = find_compass()
        self.mag = None
        self.smooth = None
        self.set_draw_func(self.draw)
        click = Gtk.GestureClick()
        click.connect("released", lambda *a: self.app.show_compass_menu(self))
        self.add_controller(click)
        GLib.timeout_add(400, self.poll)

    def _reader(self):
        """Background thread: the sensor read blocks ~25 ms, so keep it off the UI thread."""
        while True:
            if not self.path:
                self.path, self.scale = find_compass()
                if not self.path:
                    time.sleep(30)
                    continue
            try:
                self.raw = int(open(self.path).read()) * self.scale % 360
            except (OSError, ValueError):
                self.raw = None
            time.sleep(0.4)

    def poll(self):
        if not getattr(self, "_thr", None):
            self.raw = None
            self._thr = threading.Thread(target=self._reader, daemon=True)
            self._thr.start()
        h = self.raw
        if h is None:
            self.mag = None
        elif self.smooth is None:
            self.smooth = self.mag = h
        else:  # circular low-pass filter
            d = (h - self.smooth + 540) % 360 - 180
            self.smooth = (self.smooth + 0.35 * d) % 360
            self.mag = self.smooth
        self.queue_draw()
        self.app.update_heading()
        return True

    def heading(self):
        """True heading of the tablet's reference edge, or None."""
        if self.mag is None:
            return None
        h = (self.mag + self.app.declination()) % 360
        return (h + self.app.compass_error(h)) % 360

    def draw(self, area, cr, w, h):
        r = min(w, h) / 2 - 3
        cx, cy = w / 2, h / 2
        cr.set_source_rgb(0.09, 0.10, 0.12)
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.fill()
        cr.set_source_rgba(1, 1, 1, 0.18)
        cr.set_line_width(1.5)
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.stroke()
        hd = self.heading()
        rot = -math.radians(hd) if hd is not None else 0.0
        cr.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        fs = max(8, r * 0.28)
        cr.set_font_size(fs)
        for lbl, ang in (("N", 0), ("E", 90), ("S", 180), ("W", 270)):
            a = rot + math.radians(ang)
            x, y = cx + (r - fs * 0.95) * math.sin(a), cy - (r - fs * 0.95) * math.cos(a)
            ext = cr.text_extents(lbl)
            cr.set_source_rgb(1, 0.35, 0.35) if lbl == "N" else cr.set_source_rgba(1, 1, 1, 0.6)
            cr.move_to(x - ext.width / 2, y + ext.height / 2)
            cr.show_text(lbl)
        # target bearing arrow
        tb = self.app.target_bearing()
        if tb is not None and hd is not None:
            a = rot + math.radians(tb)
            cr.set_source_rgb(1.0, 0.62, 0.1)
            cr.set_line_width(max(2.5, r * 0.09))
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.move_to(cx + (r * 0.45) * math.sin(a), cy - (r * 0.45) * math.cos(a))
            cr.line_to(cx + (r - 3) * math.sin(a), cy - (r - 3) * math.cos(a))
            cr.stroke()
        # tablet "forward" marker at top
        cr.set_source_rgb(0.3, 0.75, 1.0)
        t = r * 0.16
        cr.move_to(cx, cy - r - 1); cr.line_to(cx - t, cy - r + t * 1.6); cr.line_to(cx + t, cy - r + t * 1.6)
        cr.close_path(); cr.fill()
        cr.set_source_rgb(1, 1, 1)
        cr.set_font_size(max(10, r * 0.36))
        txt = f"{hd:.0f}°" if hd is not None else "--"
        ext = cr.text_extents(txt)
        cr.move_to(cx - ext.width / 2, cy + ext.height / 2)
        cr.show_text(txt)
