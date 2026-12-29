"""Offline terrain from elevation tiles in ~/Maps/terrain/terrarium/{z}/{x}/{y}.png
(AWS Terrain Tiles 'terrarium' encoding: metres = R*256 + G + B/256 - 32768).

Provides: elevation lookup, hillshade / slope-angle / contour tiles for the map,
and elevation profiles for routes and tracks."""
import math
import os
import threading
from collections import OrderedDict

import cairo
import numpy as np
from PIL import Image

import mapstyle
from geo import dist_bearing

DIR = os.path.expanduser("~/Maps/terrain/terrarium")
MAXZ = 12          # finest elevation data we keep
TILE = 256

_lock = threading.Lock()
_cache = OrderedDict()      # (z,x,y) -> float32 array
_rcache = OrderedDict()     # rendered layer tiles


def available():
    return os.path.isdir(f"{DIR}/{MAXZ}") or os.path.isdir(f"{DIR}/10")


def _load(z, x, y):
    key = (z, x, y)
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    p = f"{DIR}/{z}/{x % (1 << z)}/{y}.png"
    arr = None
    if os.path.exists(p):
        try:
            a = np.asarray(Image.open(p).convert("RGB"))
            arr = a[..., 0] * np.float32(256) + a[..., 1] + a[..., 2] * np.float32(1 / 256) - np.float32(32768)
        except Exception:
            arr = None
    if arr is None:             # not remembered: it may be downloaded any minute
        return None
    with _lock:
        _cache[key] = arr
        while len(_cache) > 160:
            _cache.popitem(last=False)
    return arr


def _levels(z):
    """Zoom levels of elevation data good enough to draw tile zoom z from, finest first.
    Shading and contours from much coarser data look like smudges."""
    return range(min(z, MAXZ), max(0, z - max(2, z - MAXZ)) - 1, -1)


def _source(z, x, y):
    """Zoom of the finest data there is for a tile right now, or None."""
    for sz in _levels(z):
        up = z - sz
        if os.path.exists(f"{DIR}/{sz}/{(x >> up) % (1 << sz)}/{y >> up}.png"):
            return sz
    return None


def _best(z, x, y):
    """256x256 elevation array for tile (z,x,y): the tile itself, or part of a lower-zoom one enlarged."""
    for sz in _levels(z):
        up = z - sz
        a = _load(sz, x >> up, y >> up)
        if a is None:
            continue
        if up == 0:
            return a
        f = 1 << up
        size = TILE // f
        ox, oy = (x & (f - 1)) * size, (y & (f - 1)) * size
        crop = a[oy:oy + size + 1, ox:ox + size + 1]
        h, w = crop.shape
        yy = np.linspace(0, size, TILE, endpoint=False)
        xx = np.linspace(0, size, TILE, endpoint=False)
        y0 = np.clip(yy.astype(int), 0, h - 1); y1 = np.clip(y0 + 1, 0, h - 1)
        x0 = np.clip(xx.astype(int), 0, w - 1); x1 = np.clip(x0 + 1, 0, w - 1)
        fy = (yy - y0)[:, None]; fx = (xx - x0)[None, :]
        top = crop[y0][:, x0] * (1 - fx) + crop[y0][:, x1] * fx
        bot = crop[y1][:, x0] * (1 - fx) + crop[y1][:, x1] * fx
        return (top * (1 - fy) + bot * fy).astype(np.float32)
    return None


def _padded(z, x, y):
    """Tile array with a 1-pixel border from neighbours (for gradients without seams)."""
    c = _best(z, x, y)
    if c is None:
        return None
    out = np.empty((TILE + 2, TILE + 2), np.float32)
    out[1:-1, 1:-1] = c
    out[0, 1:-1], out[-1, 1:-1], out[1:-1, 0], out[1:-1, -1] = c[0], c[-1], c[:, 0], c[:, -1]
    for dy, dx, sl_dst, sl_src in ((-1, 0, (0, slice(1, -1)), (-1, slice(None))),
                                   (1, 0, (-1, slice(1, -1)), (0, slice(None))),
                                   (0, -1, (slice(1, -1), 0), (slice(None), -1)),
                                   (0, 1, (slice(1, -1), -1), (slice(None), 0))):
        ny = y + dy
        if 0 <= ny < (1 << z):
            nb = _best(z, x + dx, ny)
            if nb is not None:
                out[sl_dst] = nb[sl_src]
    out[0, 0], out[0, -1], out[-1, 0], out[-1, -1] = out[1, 1], out[1, -2], out[-2, 1], out[-2, -2]
    return out


def _pixel_m(z, y):
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 0.5) / (1 << z)))))
    return 40075016.7 * math.cos(math.radians(lat)) / (TILE << z)


def _gradients(z, x, y):
    a = _padded(z, x, y)
    if a is None:
        return None
    m = _pixel_m(z, y)
    dzdx = (a[1:-1, 2:] - a[1:-1, :-2]) / (2 * m)
    dzdy = (a[2:, 1:-1] - a[:-2, 1:-1]) / (2 * m)
    return a[1:-1, 1:-1], dzdx, dzdy


def _surface(alpha, grey=None, rgb=None):
    """A tile as a cairo picture from how much it covers (0-1) and its grey (0-1), or its colours (0-255, already
    multiplied by that)."""
    a = (np.clip(alpha, 0, 1) * 255 + 0.5).astype(np.uint32)
    if rgb is None:
        g = (np.clip(alpha, 0, 1) * grey * 255 + 0.5).astype(np.uint32)
        px = a << 24 | g * 0x010101
    else:
        px = a << 24 | rgb[..., 0] << 16 | rgb[..., 1] << 8 | rgb[..., 2]
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, TILE, TILE)
    np.ndarray((TILE, surf.get_stride() // 4), np.uint32, surf.get_data())[:, :TILE] = px
    surf.mark_dirty()
    return surf


def _cached(kind, z, x, y, fn):
    key = (kind, z, x, y, _source(z, x, y))     # drawn again when finer data has been downloaded
    with _lock:
        if key in _rcache:
            _rcache.move_to_end(key)
            return _rcache[key]
    surf = fn()
    with _lock:
        _rcache[key] = surf
        while len(_rcache) > 160:
            _rcache.popitem(last=False)
    return surf


COS45 = math.cos(math.radians(45))                  # how high the light stands
_SUNS = ((315, 0.5), (270, 0.2), (0, 0.2), (225, 0.1))      # where from and how much: mostly from the northwest
SUN_X = -sum(k * math.cos(math.radians(450 - az)) for az, k in _SUNS) * COS45
SUN_Y = sum(k * math.sin(math.radians(450 - az)) for az, k in _SUNS) * COS45


def hillshade(z, x, y):
    """Multidirectional hillshade as a dark/light overlay tile (cairo surface) or None."""
    def make():
        g = _gradients(z, x, y)
        if g is None:
            return None
        elev, dx, dy = g
        exag = 1.0 if z >= 11 else 1.0 + (11 - z) * 0.6      # flatter-looking at low zoom
        gx, gy = dx * exag, dy * exag
        # light on a slope = cos(sun height) cos(slope) + sin(sun height) sin(slope) cos(sun direction - aspect); with
        # the slope as gx and gy that needs no angles at all
        shade = (COS45 + SUN_X * gx + SUN_Y * gy) / np.sqrt(1 + gx * gx + gy * gy)
        away = (COS45 - np.clip(shade, 0, 1)) / COS45               # > 0: shadowed slopes -> dark, < 0: lit -> light
        alpha = np.where(away > 0, away * 0.55, away * (-COS45 / (1 - COS45) * 0.25))
        alpha[elev <= 0.5] = 0                                      # sea: leave the chart alone
        return _surface(alpha, np.where(away > 0, 0.05, 1.0))
    return _cached("hs", z, x, y, make)


SLOPE_BANDS = [  # (min deg, rgba) avalanche-style slope-angle shading
    (20, (1.0, 0.92, 0.25, 0.45)),
    (27, (1.0, 0.70, 0.10, 0.50)),
    (30, (0.98, 0.42, 0.05, 0.55)),
    (35, (0.85, 0.08, 0.08, 0.60)),
    (45, (0.55, 0.10, 0.55, 0.65)),
]


def slope_tile(z, x, y):
    def make():
        if z < 9:
            return None
        g = _gradients(z, x, y)
        if g is None:
            return None
        _, dx, dy = g
        deg = np.degrees(np.arctan(np.hypot(dx, dy)))
        band = np.digitize(deg, [b[0] for b in SLOPE_BANDS])
        look = np.array([(0, 0, 0, 0)] + [b[1] for b in SLOPE_BANDS])
        rgb = (look[:, :3] * look[:, 3:] * 255 + 0.5).astype(np.uint32)
        return _surface(look[band, 3], rgb=rgb[band])
    return _cached("sl", z, x, y, make)


def contour_interval(zoom):
    return 10 if zoom >= 14 else 20 if zoom >= 13 else 50 if zoom >= 11.5 else 100 if zoom >= 10 else 200


heights = {}            # (z, x, y) -> [(x, y, height)]: the numbers of a tile that was drawn; the map writes them, upright


def contour_tile(z, x, y, look=(False, False, 1)):
    """Contour lines tile with index lines bold and labelled, for a look of the map (mapstyle.py)."""
    c, scale = mapstyle.colours(look), look[2]

    def make():
        if z < 9:
            return None
        a = _padded(z, x, y)
        if a is None:
            return None
        interval = contour_interval(z)
        lo, hi = float(np.nanmin(a)), float(np.nanmax(a))
        levels = np.arange(math.ceil(max(lo, 1) / interval) * interval, hi + 1e-6, interval)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, round(TILE * scale), round(TILE * scale))
        surf.set_device_scale(scale, scale)
        if len(levels) == 0:
            return surf
        import contourpy
        gen = contourpy.contour_generator(x=np.arange(-1, TILE + 1, dtype=float),
                                          y=np.arange(-1, TILE + 1, dtype=float), z=a.astype(np.float64))
        cr = cairo.Context(surf)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        labels = []
        for lev in levels:
            segs = gen.lines(float(lev))
            index = int(round(lev)) % (interval * 5) == 0
            cr.set_source_rgba(*c["contour"], 0.85 if index else 0.55)
            cr.set_line_width(1.3 if index else 0.7)
            for seg in segs:
                if len(seg) < 2:
                    continue
                cr.move_to(*seg[0])
                for px, py in seg[1:]:
                    cr.line_to(px, py)
                cr.stroke()
                if index and len(seg) > 40:
                    labels.append((seg[len(seg) // 2], int(round(lev))))
        if len(heights) > 4000:
            heights.clear()
        heights[z, x, y] = [(float(px), float(py), str(lev)) for (px, py), lev in labels[:6]]
        return surf
    return _cached(("ct", z >= 13, look), z, x, y, make)


# ------------------------------------------------------------------ point queries
def elevation(lat, lon):
    """Elevation in metres at a point, from the finest data there is, or None."""
    fx = (lon + 180) / 360
    fy = (1 - math.asinh(math.tan(math.radians(max(-85, min(85, lat))))) / math.pi) / 2
    for z in range(MAXZ, 4, -1):
        px, py = fx * (1 << z), fy * (1 << z)
        x, y = int(px), int(py)
        a = _load(z, x, y)
        if a is None:
            continue
        px, py = (px - x) * TILE - 0.5, (py - y) * TILE - 0.5
        x0, y0 = int(max(0, min(TILE - 2, math.floor(px)))), int(max(0, min(TILE - 2, math.floor(py))))
        tx, ty = min(1, max(0, px - x0)), min(1, max(0, py - y0))
        return float(a[y0, x0] * (1 - tx) * (1 - ty) + a[y0, x0 + 1] * tx * (1 - ty) +
                     a[y0 + 1, x0] * (1 - tx) * ty + a[y0 + 1, x0 + 1] * tx * ty)
    return None


def profile(points, step_m=30, max_samples=600):
    """Elevation profile along a polyline of (lat, lon), sampled evenly.
    Returns dict(d=[km...], e=[m...], climb, descent, min, max) or None."""
    if len(points) < 2:
        return None
    at = [0.0]                                     # km along at each point
    for a, b in zip(points, points[1:]):
        at.append(at[-1] + dist_bearing(*a, *b)[0])
    total = at[-1]
    if total <= 0:
        return None
    ds = np.linspace(0, total, int(min(max_samples, max(2, total * 1000 / step_m))) + 1)
    es = [elevation(la, lo) for la, lo in zip(np.interp(ds, at, [p[0] for p in points]),
                                              np.interp(ds, at, [p[1] for p in points]))]
    good = [(d, e) for d, e in zip(ds, es) if e is not None]
    if len(good) < 2:
        return None
    ds, es = zip(*good)
    es = np.array(es, dtype=float)
    # light smoothing so DEM noise doesn't inflate climb totals
    if len(es) > 5:
        k = np.ones(5) / 5
        sm = np.convolve(np.pad(es, 2, mode="edge"), k, mode="valid")
    else:
        sm = es
    diff = np.diff(sm)
    return {"d": list(map(float, ds)), "e": list(map(float, sm)), "climb": float(diff[diff > 0].sum()),
            "descent": float(-diff[diff < 0].sum()), "min": float(sm.min()), "max": float(sm.max()),
            "km": total}
