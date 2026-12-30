"""Offline water routing: the shortest way that stays on water, off the shore, out of very shallow water and away from
reported dangers. Land comes from the OSM polygons in ~/Charts/OSM-Basemap-2024.4 (basemap_full / basemap_high) and the
colours of the saved nautical charts, which tell ranges of depth, not the depth itself.

Not for navigation: keep a proper chart and a lookout."""
import math
import os
import sys
import time

import cairo
import numpy as np
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import dijkstra

import govpace
import overhead
import rocks
import sealanes
import units
from geo import dist_bearing, tile_x, tile_y

MAX_CELLS = 1300         # grid side limit (cells)
MIN_CELL_M = 20          # finest grid resolution
HARBOUR_CELL_M = 6       # and near the start and the end, when a harbour's entrance is too narrow for that
WIDER = 0.35, 1.3, 4.0    # how much farther than the straight way there is looked, in parts of it: around a cape it can take a lot
WIDEST_KM = 350
WAY_OUT_M = 20_000       # as far as such a way out of a harbour, a cove or a river may be
SHORE_BUFFER_M = 60      # keep this far off the shoreline when possible
KEEP_OFF_M = 100         # and this far off reported dangers
SNAP_MOST_M = 3000       # a start or end farther from the water than this has no water route
BRIDGE_M = 60            # this far on both sides of a bridge the chart's colours are the bridge's, not the water's
BRIDGES = os.path.expanduser("~/Maps/layers/bridges.npy")          # of all Canada, from the street map
if not os.path.exists(BRIDGES):
    BRIDGES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "given", "bridges.npy")
_all_bridges = None
SNAP_WARN_M = 300        # warn when the start or end had to be moved this far to reach water
NM = 1.852


def _land_grid(renderer, s, w, n, e, W, H, thicken=True):
    """Rasterise land polygons in the box to a bool array [H, W] (True = land)."""
    surf = cairo.ImageSurface(cairo.FORMAT_A8, W, H)
    cr = cairo.Context(surf)
    cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
    cr.set_antialias(cairo.ANTIALIAS_NONE)
    sx, sy = W / (e - w), H / (n - s)
    name = "full" if "full" in renderer.shapes else renderer.level(14)
    shp = renderer.shape(name)
    for ring in shp.polygons(s, w, n, e):
        first = True
        for i in range(0, len(ring), 2):
            x, y = (ring[i] - w) * sx, (n - ring[i + 1]) * sy
            if first:
                cr.move_to(x, y)
                first = False
            else:
                cr.line_to(x, y)
        cr.close_path()
    cr.set_source_rgba(0, 0, 0, 1)
    cr.fill_preserve()
    if thicken:                 # for routes: islets, spits and breakwaters thinner than a cell are land too
        cr.set_line_width(1.5)
        cr.stroke()
    cr.new_path()
    surf.flush()
    stride = surf.get_stride()
    a = np.frombuffer(surf.get_data(), dtype=np.uint8).reshape(H, stride)[:, :W]
    return a > 127


def on_water(renderer, lat, lon, clear_m=40):
    """True if there is no land within clear_m, by the offline coastline (sea and tidal rivers; lakes count as land)."""
    dy, dx = 0.003, 0.003 / math.cos(math.radians(lat))
    n = 67                      # cells of about 10 m
    land = _land_grid(renderer, lat - dy, lon - dx, lat + dy, lon + dx, n, n, thicken=False)
    c, r = n // 2, max(1, round(clear_m / 10))
    return not land[c - r:c + r + 1, c - r:c + r + 1].any()


# CHS chart (S-52 day palette) area colours -> depth class. Compared with 24,000 known depths (December 2026):
# "shallow" goes from about 5 to 30 m, "very shallow" from 0 to about 5 m. The server's own limits are 2 and 30 m.
CHART_COLOURS = [((221, 241, 238), 1),   # deep
                 ((218, 222, 236), 2),   # medium
                 ((158, 206, 252), 3),   # shallow
                 ((130, 189, 255), 4),   # very shallow
                 ((120, 183, 150), 5),   # dries at low tide
                 ((206, 197, 138), 6)]   # land
# The least depth at lowest tide that each of them promises (m). An area has the colour of its shallowest place
PROMISED = np.array([np.nan, 30, 30, 2, 0, -1, -1], np.float32)
# The same for the pictures that are made for this (feeds.py, "depths"), and the classes from above that go with it. From zoom 13 on
# they show the harbour charts; farther out the coastal ones, where one colour can be a strip of 0 to 20 m: there only the promise counts
DEPTH_COLOURS = [((221, 241, 238), 1), ((190, 222, 235), 2), ((158, 206, 252), 3), ((130, 189, 255), 4), ((120, 183, 150), 5)]
US_COLOURS = [((255, 255, 255), 6), ((221, 234, 247), 7), ((209, 221, 239), 8), ((175, 205, 225), 9), ((214, 219, 201), 10)]          # and the American ones
DEPTHS = np.array([np.nan, 10, 5, 2, 0, -1, 5.4, 3.6, 1.8, 0, -1], np.float32)
AS_CHART = np.array([0, 1, 3, 3, 4, 5, 1, 3, 3, 4, 5], np.uint8)
COARSE_LAND = 7          # a coarse chart has land where the coastline has water: whole coves and sounds, so neither land nor a known depth
FINE_Z = 13
EXACT_Z = {"chs": 15, "depths": FINE_Z, "depths_us": FINE_Z}     # from this zoom on the server draws the harbour charts, if there are any (rocks.how_good)
WHOSE = {"chs": "CA", "depths": "CA", "depths_us": "US"}
ANY_BOAT_M = 1.8         # water that is less than this is avoided for a boat that nobody gave a draft
# What a route keeps out of when there is another way, the worst last, and how many times its length such water counts
UNSURE, NEAR_SHORE, TOO_SHALLOW, VERY_SHALLOW, DANGER = 1, 2, 3, 4, 5        # UNSURE: one colour for 0 to maybe 20 m
COST = np.array([1.0, 3.0, 6.0, 12.0, 12.0, 80.0])
AGROUND = 60.0          # VERY_SHALLOW, for a boat that is known to need more than that


def _danger_grid(dangers, s, w, n, e, W, H, cell, which="core_m"):
    """True within KEEP_OFF_M of a danger (dicts of hazards.py: pts, radius_m, area), or within the distance that one names itself."""
    surf = cairo.ImageSurface(cairo.FORMAT_A8, W, H)
    cr = cairo.Context(surf)
    cr.set_antialias(cairo.ANTIALIAS_NONE)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    for h in dangers:
        r = (h.get(which, KEEP_OFF_M) + h.get("radius_m", 0)) / cell + 0.7          # a line may cut the corner of a cell
        pts = [((lon - w) / (e - w) * W, (n - lat) / (n - s) * H) for lat, lon in h["pts"]]
        cr.new_path()
        if len(pts) == 1:
            cr.arc(*pts[0], r, 0, 2 * math.pi)
            cr.fill()
            continue
        for p in pts:
            cr.line_to(*p)
        if h.get("area"):
            cr.close_path()
            cr.fill_preserve()
        cr.set_line_width(2 * r)
        cr.stroke()
    surf.flush()
    return np.frombuffer(surf.get_data(), np.uint8).reshape(H, surf.get_stride())[:, :W] > 127


def _chart_grid(renderer, s, w, n, e, W, H):
    """Depth class per cell from the saved charts (0 = unknown), and whether it's from a harbour chart."""
    return _classes(renderer, "chs", CHART_COLOURS, _zoom(s, w, n, e, W, 15), s, w, n, e, W, H)


def _depth_grid(renderer, s, w, n, e, W, H):
    """The same from the pictures made for it: (the number in DEPTHS and AS_CHART, 0 = unknown; whether it's from a harbour chart)."""
    z = _zoom(s, w, n, e, W, FINE_Z)
    z = FINE_Z if z >= FINE_Z - 3 else z
    return _better(*(_classes(renderer, src, colours, z, s, w, n, e, W, H) for src, colours in _pictures(s, w, n, e)), nothing=lambda: (np.zeros((H, W), np.uint8), np.zeros((H, W), bool)))


def _pictures(s, w, n, e):
    """Which pictures of depths there may be for this box: (source, colours)."""
    return [{"CA": ("depths", DEPTH_COLOURS), "US": ("depths_us", US_COLOURS)}[k] for k in rocks.whose(s, w, n, e)]


def _better(*got, nothing):
    """Of the Canadian and the American chart the one that knows more at each place: a harbour chart before a rough one, any before none."""
    if not got:
        return nothing()
    own, fine = got[0]
    for own2, fine2 in got[1:]:
        take = (own2 > 0) & ((own == 0) | fine2 & ~fine)
        own, fine = np.where(take, own2, own), np.where(take, fine2, fine)
    return own, fine


def _zoom(s, w, n, e, W, most):
    """The zoom of the map tiles whose dots are no larger than the cells."""
    coslat = math.cos(math.radians((s + n) / 2))
    cell_m = (e - w) * 111320 * coslat / W
    return int(max(9, min(most, math.ceil(math.log2(156543 * coslat / max(cell_m, 1))))))


def _fetch(fetcher, src, keys, cut, until):
    """Fetch these tiles of depths that aren't saved yet: one picture for each of the parts that cut() makes of them. True if some came."""
    keys, got, ours = [k for k in keys if not os.path.exists(fetcher.path(src, *k))], False, WHOSE[src] == "CA"
    for part in cut(keys) if keys else ():
        left = until - time.monotonic()
        if left < 2 or not govpace.there(rocks.URL if ours else rocks.NOAA, ours=ours) or not fetcher.fetch([(src, *k) for k in part], timeout=left):
            break
        got = True
    return got


PICTURE = 16             # tiles across one picture
CLOSE = 8                # and of those in detail, which are more work for the server


def _parts(keys, n):
    """Tiles (z, x, y) in groups of n x n, counted from their own corner: as few pictures as it takes."""
    x0, y0, out = min(k[1] for k in keys), min(k[2] for k in keys), {}
    for k in keys:
        out.setdefault(((k[1] - x0) // n, (k[2] - y0) // n), []).append(k)
    return list(out.values())


def get_depths(fetcher, a, b, seconds=20):
    """The depths for the whole area of a route from a to b: in detail if it's small enough, or else as they are farther out."""
    (s, w, n, e), until = _box(a, b), time.monotonic() + seconds
    for z in range(FINE_Z, 8, -1):
        x, y = range(tile_x(w, z), tile_x(e, z) + 1), range(tile_y(n, z), tile_y(s, z) + 1)
        if max(len(x), len(y)) <= PICTURE:
            return any([_fetch(fetcher, src, [(z, i, j) for i in x for j in y], lambda keys: _parts(keys, CLOSE if z == FINE_Z else PICTURE), until) for src, _c in _pictures(s, w, n, e)])
    return False


def get_depths_along(fetcher, pts, seconds=25):
    """The detailed depths where a route goes, and beside it."""
    lat, lon = _samples(pts, 500)[:2]
    until = time.monotonic() + seconds
    tiles = {(tile_x(o, FINE_Z) + i, tile_y(a, FINE_Z) + j) for a, o in zip(lat.tolist(), lon.tolist()) for i in (-1, 0, 1) for j in (-1, 0, 1)}
    return any([_fetch(fetcher, src, [(FINE_Z, *k) for k in sorted(tiles)], lambda keys: _parts(keys, CLOSE)[:12], until)
                for src, _c in _pictures(lat.min(), lon.min(), lat.max(), lon.max())])


def get_rocks(a, b, seconds=20):
    """The single rocks and wrecks in the area of a route from a to b, if one question is enough for it. True if something new came."""
    keys = rocks.tiles(*_box(a, b))
    return len({k[0] for k in keys}) <= rocks.MOST and len({k[1] for k in keys}) <= rocks.MOST and rocks.get(keys, seconds)


def get_overhead(pts, seconds=10):
    """The heights of bridges and power lines where a route goes. True if something new came."""
    under = _under(pts)
    lat, lon, km = _samples(pts, 50) if under else ((), (), ())
    return overhead.get(rocks.beside(pts), [(float(np.interp(k, km, lat)), float(np.interp(k, km, lon))) for k in under], seconds)


def get_rocks_along(pts, seconds=20):
    """The same where a route goes, and beside it."""
    return rocks.get(rocks.beside(pts), seconds)


def _samples(pts, step_m):
    """Places along a line, about so many metres apart: (lat, lon, km from its start)."""
    lat, lon, km, far = [], [], [], 0.0
    for p, q in zip(pts, pts[1:]):
        d = dist_bearing(*p, *q)[0]
        t = np.linspace(0, 1, max(2, int(d * 1000 / step_m) + 1))
        lat.append(p[0] + (q[0] - p[0]) * t)
        lon.append(p[1] + (q[1] - p[1]) * t)
        km.append(far + d * t)
        far += d
    return np.concatenate(lat), np.concatenate(lon), np.concatenate(km)


def _along(renderer, src, colours, most, lat, lon):
    """The class of the colour at these places of a line, from the closest zoom that is saved: (class, whether from a harbour chart)."""
    cls, fine = np.zeros(len(lat), np.uint8), np.zeros(len(lat), bool)
    if not getattr(renderer, "fetcher", None):
        return cls, fine
    mx, my = (lon + 180) / 360, (1 - np.arcsinh(np.tan(np.radians(lat))) / math.pi) / 2
    read = _reader(renderer.fetcher, src, colours)
    for z in range(most, 8, -1):
        todo = np.nonzero(cls == 0)[0]
        if not len(todo):
            break
        px, py = (mx[todo] * 256 * (1 << z)).astype(np.int64), (my[todo] * 256 * (1 << z)).astype(np.int64)
        tile = (py // 256 << 32) + px // 256
        for k in np.unique(tile):
            here = tile == k
            t = read(z, int(k) & 0xffffffff, int(k) >> 32)
            if t is not None:
                cls[todo[here]] = t(py[here] % 256, px[here] % 256)
        fine[todo] = z >= EXACT_Z[src]
    fine &= rocks.how_good(lat, lon, WHOSE[src]) >= rocks.GOOD
    line = cls == 255                   # a contour or a letter over the colour: what is beside it on the way
    if line.any() and not line.all():
        near, here = np.nonzero(~line)[0], np.nonzero(line)[0]
        after = np.searchsorted(near, here)
        a, b = near[np.maximum(after - 1, 0)], near[np.minimum(after, len(near) - 1)]
        cls[here] = cls[np.where(abs(here - a) <= abs(b - here), a, b)]
    cls[cls == 255] = 0
    return cls, fine


def water_along(renderer, pts, step_m=15):
    """What the saved charts tell about the water along a line, for every so many metres: (lat, lon, km from its start,
    the least depth at lowest tide (nan = unknown), whether that is only a promise and it may well be deeper)."""
    lat, lon, km = _samples(pts, max(step_m, sum(dist_bearing(*p, *q)[0] for p, q in zip(pts, pts[1:])) / 40))
    return lat, lon, km, *_water(renderer, lat, lon)[1:]


def _water(renderer, lat, lon):
    """(class, least depth, whether that is only a promise) at places."""
    chart, exact = _along(renderer, "chs", CHART_COLOURS, 15, lat, lon)     # its land may be a bridge, or a pier next to deep water
    return _together(np.where(chart >= 5, 0, chart), exact,
                     *_better(*(_along(renderer, src, colours, FINE_Z, lat, lon) for src, colours in _pictures(lat.min(), lon.min(), lat.max(), lon.max())),
                              nothing=lambda: (np.zeros(len(lat), np.uint8), np.zeros(len(lat), bool))))


def _together(chart, exact, own, fine):
    """What the map's picture and the picture of depths tell together: (class, least depth at lowest tide, whether that is only a promise).
    exact, fine: whether each of them is from a harbour chart here."""
    known = (own > 0) & ~((chart == 6) & exact)         # a coarse map fills whole harbours with land; the picture of depths leaves land empty
    least = np.where(known & ~((own == 1) & (chart == 1)), DEPTHS[own], PROMISED[chart])
    strip = (chart == 4) & ~exact           # "from 0 m on", and maybe down to 20
    rough = np.where(known, ~fine & ~(DEPTHS[own] < 0), (chart == 3) | strip)
    return np.where(known, np.where(fine | (DEPTHS[own] != 0), AS_CHART[own], 3), np.where(strip, 3, chart)), least, rough


def _reader(fetcher, src, colours):
    """tile(z, x, y): None if it isn't saved, or a function that gives the classes at rows and columns of it (255 = a symbol or a line)."""
    from PIL import Image
    pal = np.array([c for c, _ in colours], np.int32)
    pcls = np.array([k for _, k in colours], np.uint8)
    alike = 30 if colours is US_COLOURS else 300            # the grey of a printed figure is close to their colour of what dries
    tiles = {}

    def tile(z, x, y):
        k = (z, x, y)
        if k not in tiles:
            try:
                im = np.asarray(Image.open(fetcher.path(src, z, x, y)).convert("RGBA"), np.int32)
                tiles[k] = np.where(im[:, :, 3:] > 127, im[:, :, :3], -1)           # see-through: nothing drawn there
            except Exception:
                tiles[k] = None
        t = tiles[k]
        if t is None:
            return None

        def classes(rows, cols):
            rgb = t[rows, cols]
            d = ((rgb[..., None, :] - pal) ** 2).sum(-1)
            return np.where(rgb[..., 0] < 0, 0, np.where(d.min(-1) < alike, pcls[d.argmin(-1)], 255)).astype(np.uint8)
        return classes
    return tile


def _classes(renderer, src, colours, zwant, s, w, n, e, W, H):
    """The class of the colour in each cell, from tiles that are saved (0 = none there), and whether it's from a harbour chart."""
    cls, fine = np.zeros((H, W), np.uint8), np.zeros((H, W), bool)
    if not getattr(renderer, "fetcher", None):
        return cls, fine
    lat = n - (np.arange(H) + 0.5) / H * (n - s)
    lon = w + (np.arange(W) + 0.5) / W * (e - w)
    tile = _reader(renderer.fetcher, src, colours)
    my = (1 - np.arcsinh(np.tan(np.radians(lat))) / math.pi) / 2
    mx = (lon + 180) / 360
    for z in range(zwant, 8, -1):
        todo = cls == 0
        if not todo.any():
            break
        fine[todo] = z >= EXACT_Z[src]
        N = 256 * (1 << z)
        py = (my * N).astype(np.int64)
        px = (mx * N).astype(np.int64)
        ty, tx = py // 256, px // 256
        for yy in np.unique(ty):
            rows = np.nonzero(ty == yy)[0]
            for xx in np.unique(tx):
                cols = np.nonzero(tx == xx)[0]
                sub = todo[np.ix_(rows, cols)]
                if not sub.any():
                    continue
                t = tile(z, int(xx) % (1 << z), int(yy))
                if t is None:
                    continue
                got = t(*np.ix_(py[rows] % 256, px[cols] % 256))
                blk = cls[np.ix_(rows, cols)]
                blk[sub] = got[sub]           # 255 = symbol/text over the chart: fill from neighbours below
                cls[np.ix_(rows, cols)] = blk
    fine &= rocks.how_good(lat[:, None], lon[None, :], WHOSE[src]) >= rocks.GOOD
    unk = cls == 255
    if unk.any() and ((cls > 0) & ~unk).any():
        _, (iy, ix) = ndimage.distance_transform_edt(unk | (cls == 0), return_indices=True)
        cls[unk] = cls[iy[unk], ix[unk]]
    cls[cls == 255] = 0
    return cls, fine


def _graph(water, cell_w, cell_h, cost=None, traffic=None):
    """8-connected graph over water cells; diagonals only if both sides are water.
    cost: optional per-cell multiplier (shallow water costs more). traffic: shipping lanes, where the direction counts too (sealanes.py)."""
    H, W = water.shape
    idx = np.arange(H * W).reshape(H, W)
    rows, cols, wts = [], [], []
    diag = math.hypot(cell_w, cell_h)
    for dy, dx, wt in ((0, 1, cell_w), (1, 0, cell_h), (1, 1, diag), (1, -1, diag)):
        ys0, ys1 = (0, H - dy) if dy >= 0 else (-dy, H)
        xs0, xs1 = (0, W - dx) if dx >= 0 else (-dx, W)
        src = water[ys0:ys1, xs0:xs1]
        dst = water[ys0 + dy:ys1 + dy, xs0 + dx:xs1 + dx]
        ok = src & dst
        if dy and dx:  # no corner cutting
            ok &= water[ys0 + dy:ys1 + dy, xs0:xs1] & water[ys0:ys1, xs0 + dx:xs1 + dx]
        i = idx[ys0:ys1, xs0:xs1][ok]
        j = idx[ys0 + dy:ys1 + dy, xs0 + dx:xs1 + dx][ok]
        rows += [i, j]
        cols += [j, i]
        if cost is not None:
            f = (cost.ravel()[i] + cost.ravel()[j]) * 0.5 * wt
            for a, b, to in ((i, j, 1), (j, i, -1)):
                if traffic:
                    more = traffic.extra(..., to * dx * cell_w / wt, -to * dy * cell_h / wt).ravel()
                    wts.append(f + (more[a] + more[b]) * 0.5 * wt)
                else:
                    wts.append(f)
        else:
            wts += [np.full(i.size, wt), np.full(i.size, wt)]
    r = np.concatenate(rows)
    c = np.concatenate(cols)
    d = np.concatenate(wts)
    return coo_matrix((d, (r, c)), shape=(H * W, H * W)).tocsr()


class _Straight:
    """Which places of a path can be joined by a straight line: only over water, and never with more of it near the shore,
    in water that is or may be very shallow, or close to a danger than the path itself has there."""
    RANKS = UNSURE, NEAR_SHORE, TOO_SHALLOW, VERY_SHALLOW, DANGER

    def __init__(self, water, risk, path, cw, ch, traffic=None):
        self.water, self.risk, self.cw, self.ch, self.traffic = water, risk, cw, ch, traffic
        self.path = p = np.asarray(path)
        step = np.hypot(*(np.diff(p, axis=0) * (ch, cw)).T)
        half = (np.concatenate([step, [0]]) + np.concatenate([[0], step])) / 2       # the metres that belong to each cell
        self.bad = [np.concatenate([[0], np.cumsum(half * (risk[p[:, 0], p[:, 1]] >= r))]) for r in self.RANKS]
        if traffic:             # what each step of the path pays for the shipping lanes
            north, east = (np.diff(p, axis=0) * (-ch, cw) / np.maximum(step, 1e-9)[:, None]).T
            pays = (traffic.extra((p[:-1, 0], p[:-1, 1]), east, north) + traffic.extra((p[1:, 0], p[1:, 1]), east, north)) * 0.5 * step
            self.paid = np.concatenate([[0], np.cumsum(pays)])

    def __call__(self, i, j):
        (y0, x0), (y1, x1) = self.path[i], self.path[j]
        n = int(max(abs(y1 - y0), abs(x1 - x0)) * 2) + 2        # an even number: never right on the corner of four cells, where rounding picks one beside the path
        ys, xs = np.rint(np.linspace(y0, y1, n)).astype(int), np.rint(np.linspace(x0, x1, n)).astype(int)
        if not self.water[ys, xs].all():
            return False
        risk, long = self.risk[ys, xs], math.hypot((x1 - x0) * self.cw, (y1 - y0) * self.ch)
        if self.traffic and long:
            pays = self.traffic.extra((ys, xs), (x1 - x0) * self.cw / long, (y0 - y1) * self.ch / long).mean() * long
            if pays > (self.paid[j] - self.paid[i]) * 1.1 + 2 * max(self.cw, self.ch):
                return False
        return all((risk >= r).mean() * long <= bad[j + 1] - bad[i] + 1e-6 for r, bad in zip(self.RANKS, self.bad))

    def length(self, i, j):
        return math.hypot(*((self.path[j] - self.path[i]) * (self.ch, self.cw)))


def _simplify(line):
    """The places of the path (their numbers) where the route turns."""
    out, i, last = [0], 0, len(line.path) - 1
    while i < last:
        j, step = i + 1, 1
        while j + step <= last and line(i, j + step):       # extend as far as we can still see
            j += step
            step = min(step * 2, 64)
        while step > 1:                                     # back off to the exact farthest visible point
            step //= 2
            if j + step <= last and line(i, j + step):
                j += step
        out.append(j)
        i = j

    def turn(a, b, c):
        (y0, x0), (y1, x1), (y2, x2) = line.path[a], line.path[b], line.path[c]
        b1 = math.degrees(math.atan2((x1 - x0) * line.cw, (y0 - y1) * line.ch))
        b2 = math.degrees(math.atan2((x2 - x1) * line.cw, (y1 - y2) * line.ch))
        return abs((b2 - b1 + 180) % 360 - 180)
    k = 1
    while k < len(out) - 1:         # corners that barely change course, or lie close together: a shorter list of legs
        a, b, c = out[k - 1:k + 2]
        short = min(line.length(a, b), line.length(b, c))
        if (short < 60 or (t := turn(a, b, c)) < 12 or short < 150 and t < 35) and line(a, c):
            del out[k]
            k = max(1, k - 1)
        else:
            k += 1
    return out


def _ends(water, cells, cw, ch):
    """The nearest water cells to the start and the end that are joined by water, and how far they were moved (m).
    Each on its own could land in a basin or pond without a way out: [((cell, m), (cell, m), whether that is near enough, the
    cells of that water)] for each water, the nearest first."""
    parts, n = ndimage.label(water)
    if not n:
        return []
    big = np.argsort(np.bincount(parts.ravel())[1:])[::-1][:12] + 1
    out, near = [], [math.inf, math.inf]
    for k in big:
        body = parts == k
        ys, xs = np.nonzero(body)
        got = []
        for cy, cx in cells:
            d = np.hypot((ys - cy) * ch, (xs - cx) * cw)
            i = int(d.argmin())
            got.append(((int(ys[i]), int(xs[i])), float(d[i])))
        near = [min(m, g[1]) for m, g in zip(near, got)]
        out.append((got, body))
    out.sort(key=lambda x: x[0][0][1] + x[0][1][1])
    return [(*got, all(g[1] <= max(SNAP_MOST_M, 2 * cw) and g[1] <= m + 500 for g, m in zip(got, near)), body) for got, body in out]


def _goes_on(water, cells, cw, ch):
    """Whether the water that is nearest to each of these cells goes on beyond the grid."""
    parts, _n = ndimage.label(water)
    edge = np.unique(np.concatenate([parts[0], parts[-1], parts[:, 0], parts[:, -1]]))
    on = np.isin(parts, edge[edge > 0])
    if not on.any():
        return False
    return all(_nearest(on, c, cw, ch)[1] <= _nearest(water, c, cw, ch)[1] + SNAP_MOST_M for c in cells)        # a cove that is too small for the cells counts too


def _nearest(which, cell, cw, ch):
    """(the nearest of these cells to one, how far it is in metres)."""
    ys, xs = np.nonzero(which)
    if not len(ys):
        return cell, math.inf
    d = np.hypot((ys - cell[0]) * ch, (xs - cell[1]) * cw)
    i = int(d.argmin())
    return (int(ys[i]), int(xs[i])), float(d[i])


def _bridges(s, w, n, e):
    """[(lat1, lon1, lat2, lon2)] of the pieces of bridges over water in a box (of the bridges layer)."""
    global _all_bridges
    if _all_bridges is None:
        try:
            _all_bridges = np.load(BRIDGES)
        except (OSError, ValueError):
            _all_bridges = np.zeros((0, 4), np.float32)
    b = _all_bridges
    return b[(b[:, 0] > s) & (b[:, 0] < n) & (b[:, 1] > w) & (b[:, 1] < e)].astype(float)


def bridges_in(s, w, n, e):
    """[(lat, lon)] of the bridges over water in a box: the middle of each piece."""
    b = _bridges(s, w, n, e)
    return [tuple(p) for p in ((b[:, :2] + b[:, 2:]) / 2).tolist()]


def bridges_near(lat, lon, km=5, most=8):
    """[(lat, lon)] of the bridges over water around a place, the nearest first."""
    dy, dx = km / 111.2, km / (111.2 * max(0.05, math.cos(math.radians(lat))))
    b = _bridges(lat - dy, lon - dx, lat + dy, lon + dx)
    mid = (b[:, :2] + b[:, 2:]) / 2
    return [tuple(p) for p in mid[np.argsort(np.hypot((mid[:, 0] - lat) / dy, (mid[:, 1] - lon) / dx))][:most].tolist()]


def _open_bridges(renderer, s, w, n, e, land, depth, cell):
    """The chart draws a bridge like land. Open the parts over water, with the depth of the water beside them."""
    b = _bridges(s, w, n, e)
    if not len(b):
        return
    H, W = land.shape

    def drawn(width):
        surf = cairo.ImageSurface(cairo.FORMAT_A8, W, H)
        cr = cairo.Context(surf)
        cr.set_antialias(cairo.ANTIALIAS_NONE)
        cr.set_line_width(width)
        for la1, lo1, la2, lo2 in b.tolist():
            cr.move_to((lo1 - w) / (e - w) * W, (n - la1) / (n - s) * H)
            cr.line_to((lo2 - w) / (e - w) * W, (n - la2) / (n - s) * H)
        cr.stroke()
        surf.flush()
        return np.frombuffer(surf.get_data(), np.uint8).reshape(H, surf.get_stride())[:, :W] > 127
    beside = drawn(max(2 * BRIDGE_M / cell, 1.5))
    span = beside & ~_land_grid(renderer, s, w, n, e, W, H, thicken=False) | drawn(1.5)
    land[span] = False
    wet = (depth > 0) & (depth < 5) & ~beside
    if wet.any():
        iy, ix = ndimage.distance_transform_edt(~wet, return_distances=False, return_indices=True)
        depth[span] = depth[iy[span], ix[span]]


def _under(pts):
    """Where a route goes under bridges: [km from its start]."""
    p = np.asarray(pts, float)
    b = _bridges(p[:, 0].min() - 0.01, p[:, 1].min() - 0.01, p[:, 0].max() + 0.01, p[:, 1].max() + 0.01)
    out, km = [], 0.0
    for (y1, x1), (y2, x2) in zip(pts, pts[1:]):
        long, _ = dist_bearing(y1, x1, y2, x2)
        if len(b):
            dy, dx, ey, ex = y2 - y1, x2 - x1, b[:, 2] - b[:, 0], b[:, 3] - b[:, 1]
            det = dy * ex - dx * ey
            det[det == 0] = np.inf
            t = ((b[:, 0] - y1) * ex - (b[:, 1] - x1) * ey) / det
            u = ((b[:, 0] - y1) * dx - (b[:, 1] - x1) * dy) / det
            out += (km + long * t[(t >= 0) & (t <= 1) & (u >= -0.05) & (u <= 1.05) & np.isfinite(det)]).tolist()
        km += long
    out.sort()
    return [k for i, k in enumerate(out) if i == 0 or k - out[i - 1] > 0.1]       # two roads beside each other: one bridge


def _box(a, b, wider=WIDER[0]):
    """The area that is looked at for a route from a to b: (south, west, north, east)."""
    far = dist_bearing(*a, *b)[0]
    pad_km = max(3.0, far * WIDER[0], min(far * wider, WIDEST_KM))
    dlat, dlon = pad_km / 110.57, pad_km / max(111.32 * math.cos(math.radians((a[0] + b[0]) / 2)), 1e-6)
    return min(a[0], b[0]) - dlat, min(a[1], b[1]) - dlon, max(a[0], b[0]) + dlat, max(a[1], b[1]) + dlon


def _cell(s, w, n, e, most, smallest):
    """(size of a cell, width, height) of a box, in metres."""
    width_m, height_m = (e - w) * 111_320 * math.cos(math.radians((s + n) / 2)), (n - s) * 110_570
    return max(smallest, max(width_m, height_m) / most), width_m, height_m


def _dry(depth):
    return (depth == 5) | (depth == 6)


def _grid(renderer, s, w, n, e, most, smallest):
    """(land, depth classes, the least depth at lowest tide, whether that is only a promise: those three None without saved
    charts, metres per cell across and down) of a box."""
    cell, width_m, height_m = _cell(s, w, n, e, most, smallest)
    W, H = max(8, int(width_m / cell)), max(8, int(height_m / cell))
    land = _land_grid(renderer, s, w, n, e, W, H)
    try:
        depth, exact = _chart_grid(renderer, s, w, n, e, W, H)
    except Exception:
        sys.excepthook(*sys.exc_info())     # the route is still useful, and says that depths weren't checked
        depth, exact = np.zeros((H, W), np.uint8), np.zeros((H, W), bool)
    _open_bridges(renderer, s, w, n, e, land, depth, max(width_m / W, height_m / H))
    try:
        own, fine = _depth_grid(renderer, s, w, n, e, W, H)
    except Exception:
        sys.excepthook(*sys.exc_info())     # then the colours of the map have to do
        own, fine = np.zeros((H, W), np.uint8), np.zeros((H, W), bool)
    depth, least, rough = _together(depth, exact, own, fine)
    depth[(depth == 6) & ~exact & ~land] = COARSE_LAND
    if (depth > 0).mean() <= 0.2:
        return land, None, None, None, width_m / W, height_m / H
    return land, depth, least, rough, width_m / W, height_m / H


def route(renderer, a, b, decl=0.0, need=None, dangers=(), air=None, again=None):
    """See _route(). air: the height of the boat above the water (m): bridges and power lines that are too low for it are no way, unless there is no other.
    again: the route that was found before, with less knowledge: it isn't looked for again where there was none."""
    looks = [x for x in WIDER if x >= (again or {}).get("wider", 0)]
    for boat, low_ok in ((air, False), (air, True), (None, False)) if air else ((None, False),):
        close = {}
        for wider in looks:
            r, err = _route(renderer, a, b, decl, need, dangers, boat, low_ok, wider=wider, close=close)
            if r or not isinstance(err, Closed) or not err.open:
                break
        if r:
            break
    if r:
        r.update(air=air, wider=wider, over=overhead.crossed(r["shape"], r["bridges"], air, 2.2 * r["cell_m"]))
    return r, err


def _too_low(water, land, box, cw, ch, air, low_ok):
    """Close the water of a grid under bridges and power lines that are too low for a boat that is air metres high. low_ok: there is no other way."""
    (s, w, n, e), (H, W), cell = box, land.shape, max(cw, ch)
    shut, fine = overhead.walls(s, w, n, e, air)
    if not shut:
        return

    def drawn(what, core=0.0):
        return _danger_grid([{**x, "core_m": core} for x in what], s, w, n, e, W, H, cell)
    # between a bridge and its shore there is no way
    far, (iy, ix) = ndimage.distance_transform_edt(~land, sampling=(ch, cw), return_indices=True)
    ends = []
    for la, lo in {tuple(p) for x in (*shut, *fine) if not x["gap"] for p in x["pts"]}:
        y, x = int((n - la) / (n - s) * H), int((lo - w) / (e - w) * W)
        if 0 <= y < H and 0 <= x < W and 0 < far[y, x] <= overhead.BESIDE_M + cell:
            ends.append({"pts": [(la, lo), (n - (iy[y, x] + 0.5) / H * (n - s), w + (ix[y, x] + 0.5) / W * (e - w))]})
    if low_ok:          # there is no other way: then under the bridge, and not past its pillars
        water &= ~(drawn([*ends, *(x for x in (*shut, *fine) if x["gap"])]) & ~drawn([x for x in (*shut, *fine) if not x["gap"]]))
    else:               # in a wide span not along its edge, and in front of a narrow one the water stays open
        narrow = [x for x in fine if x["long_m"] < 5 * cell and not x["gap"]]
        water &= ~((drawn(shut, cell) | drawn(ends) & ~drawn(fine)) & ~drawn(narrow, cell))


class Closed(str):
    """No way was found. open: both ends lie on water that goes on beyond the area that was looked at."""
    open = False


def _route(renderer, a, b, decl=0.0, need=None, dangers=(), air=None, low_ok=False, smallest=MIN_CELL_M, wider=WIDER[0], known=None, close=None):
    """a, b: (lat, lon). need: the water the boat wants, its draft and what should be under the keel (m). dangers: to keep off,
    if there is another way (dicts of hazards.py); the saved rocks and wrecks of the charts come on top. Returns (route dict, error string)."""
    if not renderer.shapes:
        return None, "No offline land data (OSM basemap) found."
    close = {} if close is None else close          # what was found out about the start and the end: {place: ...}
    direct_km, _ = dist_bearing(*a, *b)
    if direct_km > 1500:
        return None, "Too far for water routing (over 1,500 km). Pick a closer destination."
    s, w, n, e = known[0] if known else _box(a, b, wider)         # known: the area and its grid, if somebody has just made it
    land, depth, least, rough, cw, ch = known[1] if known else _grid(renderer, s, w, n, e, MAX_CELLS, smallest)
    H, W = land.shape
    cell = max(cw, ch)
    coast = land
    if depth is not None:
        land = land | _dry(depth)           # charted land and drying flats count as land
    water, want = ~land, need or ANY_BOAT_M
    if air:
        _too_low(water, land, (s, w, n, e), cw, ch, air, low_ok)
    shore = ndimage.binary_dilation(land, iterations=max(1, round(SHORE_BUFFER_M / cell)))
    stones = rocks.near(s, w, n, e, want)
    danger = _danger_grid([*dangers, *stones], s, w, n, e, W, H, cell)
    ring = _danger_grid(stones, s, w, n, e, W, H, cell, "keep_m")
    ships = sealanes.near(s, w, n, e)
    ships = sealanes.Traffic(ships, s, w, n, e, W, H) if ships else None

    def judged():
        """(what each cell has against it, how many times its length it counts)"""
        risk = np.zeros((H, W), np.uint8)
        risk[shore | ring] = NEAR_SHORE
        if depth is not None:
            unsure = rough & (least < want)             # "2 to 30 m" says nothing about this boat
            risk[(least < want) & ~unsure] = TOO_SHALLOW
            risk[(least < want) & (least < ANY_BOAT_M) & ~unsure] = VERY_SHALLOW
            risk[(risk == 0) & unsure & (least < ANY_BOAT_M)] = UNSURE
            risk[(depth == COARSE_LAND) & (risk < TOO_SHALLOW)] = TOO_SHALLOW
        risk[danger] = DANGER
        cost = COST[risk]
        if want > ANY_BOAT_M:
            cost[risk == VERY_SHALLOW] = AGROUND
        if depth is not None:
            cost[(risk == 0) & (depth == 0)] = 1.5                      # a hole in the charts: the depth isn't known
            cost[(risk == 0) & (depth == 3)] = 1.05
            cost[(risk == 0) & unsure] = 1.5
        return risk, cost

    def to_cell(lat, lon):
        return (min(H - 1, max(0, int((n - lat) / (n - s) * H))), min(W - 1, max(0, int((lon - w) / (e - w) * W))))

    def place(cell_):
        return n - (cell_[0] + 0.5) / H * (n - s), w + (cell_[1] + 0.5) / W * (e - w)

    def way_out(p, m, body):
        """(the way from a berth to the water that the route can use, through what is too narrow for its cells; the cell it leads to), or None."""
        return next((x for x in (way_out_within(p, m / 1000 + more, more, body) for more in (1, 3)) if x), None)        # most are short

    def way_out_within(p, pad, more, body):
        key = p, more
        if not (key in close and pad <= close[key][0] <= pad + 0.7 * more):
            dlat, dlon = pad / 110.57, pad / (111.32 * math.cos(math.radians(p[0])))
            near = p[0] - dlat, p[1] - dlon, p[0] + dlat, p[1] + dlon
            land2, depth2, *_, cw2, ch2 = grid = _grid(renderer, *near, MAX_CELLS, HARBOUR_CELL_M)
            dry = land2 if depth2 is None else land2 | _dry(depth2)
            wet = ~dry
            if air:
                _too_low(wet, dry, near, cw2, ch2, air, low_ok)
            at, off = _nearest(wet, (len(wet) // 2, wet.shape[1] // 2), cw2, ch2)
            parts = ndimage.label(wet)[0] if off <= SNAP_WARN_M else None
            close[key] = pad, near, grid, parts, at
        _pad, near, grid, parts, at = close[key]
        if parts is None:
            return None
        (s2, w2, n2, e2), (H2, W2), (cw2, ch2) = near, parts.shape, grid[-2:]
        ys, xs = np.nonzero(body)               # the middles of the route's cells: which of them can be reached from here?
        lat, lon = place((ys, xs))
        y2, x2 = np.floor((n2 - lat) / (n2 - s2) * H2).astype(int), np.floor((lon - w2) / (e2 - w2) * W2).astype(int)
        inside = (y2 >= 0) & (y2 < H2) & (x2 >= 0) & (x2 < W2)
        ys, xs, y2, x2 = ys[inside], xs[inside], y2[inside], x2[inside]
        joined = parts[y2, x2] == parts[at]
        if not joined.any():
            return None
        i = np.where(joined, np.hypot((y2 - H2 // 2) * ch2, (x2 - W2 // 2) * cw2), np.inf).argmin()
        c = int(ys[i]), int(xs[i])
        r = _route(renderer, p, place(c), decl, need, dangers, air, low_ok, HARBOUR_CELL_M, known=(near, [x.copy() if isinstance(x, np.ndarray) else x for x in grid]))[0]
        return (r["shape"], c) if r and not r["over_land"] and r["moved_m"][1] <= 3 * r["cell_m"] else None     # really there, not just across a wall from it

    places = to_cell(*a), to_cell(*b)
    found, ends, out = _ends(water, places, cw, ch), None, [None, None]
    if found and found[0][2]:
        ends = found[0][:2]
    if smallest == MIN_CELL_M:
        for *got, _near, body in found[:3]:
            if any(m > WAY_OUT_M for _c, m in got):
                continue
            ways = [None, None]
            for i, (p, ((y, x), m)) in enumerate(zip((a, b), got)):
                beside = cell > 2 * MIN_CELL_M and land[max(0, y - 3):y + 4, max(0, x - 3):x + 4].any()        # a large cell can hide a spit
                if m > 2 * cell or beside:
                    ways[i] = way_out(p, m, body)
                    if not ways[i] and not ends:
                        break                       # no need to look at the other end
            if ends or all(x or m <= 2 * cell for x, (_c, m) in zip(ways, got)):            # (near enough without: with what was found)
                ends, out = [(x[1], m) if x else (c, m) for x, (c, m) in zip(ways, got)], [x and x[0] for x in ways]
                break
    if smallest == MIN_CELL_M and (not ends or ends[0][0] == ends[1][0]) and _cell(s, w, n, e, MAX_CELLS, HARBOUR_CELL_M)[0] < 0.7 * cell:
        r, _ = _route(renderer, a, b, decl, need, dangers, air, low_ok, HARBOUR_CELL_M)         # a short trip, in a harbour or through a narrow place
        if r and max(r["moved_m"]) <= SHORE_BUFFER_M:
            return r, ""
    if not ends:
        err = Closed("No water route found: the destination may be on land or in a separate lake, or a dam, a lock or a "
                     "passage narrower than the map detail is in between.")
        if depth is not None and any(x[2] for x in _ends(~coast, places, cw, ch)):
            err = Closed("No water route found: the coastline has a way, but on the saved charts it dries at low tide, is land, "
                         "or is narrower than the map detail.")
        err.open = _goes_on(water, places, cw, ch)
        return None, err
    (start, _), (end, _) = ends
    if start == end:
        return None, "Start and destination are in the same spot."
    src, dst = start[0] * W + start[1], end[0] * W + end[1]
    shoal, wide, holes, low = None, 0.0, 0.0, []
    for again in range(3, -1, -1):
        risk, cost = judged()
        _dist, pred = dijkstra(_graph(water, cw, ch, cost, ships), indices=src, return_predecessors=True)
        path, cur = [], dst
        while cur != src:
            path.append(divmod(int(cur), W))
            cur = pred[cur]
        path = [start, *path[::-1]]
        turns = _simplify(_Straight(water, risk, path, cw, ch, ships))
        pts = [place(path[i]) for i in turns]
        pts = [*(out[0] or [tuple(a)]), *pts[1:-1], *(out[1] or [tuple(b)])[::-1]]
        if depth is None:
            break
        shoal, wide, holes, low = shallowest(renderer, pts, want)       # closer than the cells: every few metres of the finished route
        known = [sum(dist_bearing(*p, *q)[0] for p, q in zip(x, x[1:])) if x else 0 for x in out]            # the ways out have been looked at that closely
        total = sum(dist_bearing(*p, *q)[0] for p, q in zip(pts, pts[1:]))
        anew = [x for x in low if known[0] <= x[2] <= total - known[1]]
        if not shoal or not again or not anew or not _look_closer(renderer, (s, w, n, e), anew, want, least, rough):
            break
    legs = _legs(pts, decl)
    ends_km = np.cumsum([0] + [L["km"] for L in legs])
    thin = _legs_at(ends_km, [km for _la, _lo, km in low]) if shoal else ()
    tight = rocks.close(stones, pts)
    beside = _legs_at(ends_km, [km for _r, _m, km in tight])
    steps = [{"text": f"Leg {i + 1}: steer {L['brg']:03.0f}° T ({L['mag']:03.0f}° M) for {L['km'] / NM:.1f} nmi" + (" · may be too shallow" if i in thin else "")
              + (" · close to a rock or wreck" if i in beside else ""),
              "km": L["km"], "s": 0, "pt": L["from"]} for i, L in enumerate(legs)]
    # away from the start and end (berths are often shallow and always close to the shore)
    skip = max(3, int(300 / cell))
    mid = tuple(np.asarray(path[skip:-skip]).T) if len(path) > 2 * skip else None
    note = " · passes close to shore" if mid and ((risk[mid] == NEAR_SHORE) & shore[mid]).sum() * cell > 200 else ""
    if depth is not None:
        if shoal:
            note += "" if need else " · crosses charted very shallow water"         # the card has a warning of its own for it
        elif not need:
            note += " · avoids drying flats and very shallow water on the saved charts"
        else:
            note += f" · {units.depth(need)} of water or more on the chart, away from the harbours"
    note += _not_known(depth is not None, need, wide, holes)
    lat, lon, km = _samples(pts, 400)
    long = ends_km[-1]
    blind = float((np.gradient(km) * (rocks.how_good(lat, lon) < rocks.FAIR)).sum())
    if blind > 0.95 * long:
        note += " · single rocks and wrecks aren't known here"
    elif blind >= 0.2:
        note += f" · for {blind / NM:.1f} nmi single rocks and wrecks aren't known"
    moved = [None if way else (m, p, c) for way, (c, m), p in zip(out, ends, places)]
    moved = [x if x and x[0] > max(SNAP_WARN_M, 2 * cell) else None for x in moved]
    far = [f"{name} is {x[0] / 1000:.1f} km from open water" for name, x in zip(("start", "destination"), moved) if x]
    if far:
        across = any(coast[tuple(np.rint(np.linspace(x[1], x[2], 2 * max(H, W))).astype(int).T)].any() for x in moved if x)
        note += " · the " + " and the ".join(far) + (": that part crosses land" if across else ": the chart has land or drying flats there, that part isn't checked")
    return {"shape": pts, "steps": steps, "km": sum(L["km"] for L in legs), "s": 0, "marine": True, "legs": legs,
            "over_land": far, "way_out": [bool(x) for x in out], "moved_m": [m for _c, m in ends], "cell_m": cell, "note": note, "bridges": _under(pts), "need": need, "shoal": shoal,
            "rocks": tight, "lanes": sealanes.along(pts)}, ""


def _not_known(charted, need, wide, holes):
    """What a route says about water whose depth the saved charts don't tell. wide, holes: km, see shallowest()."""
    if not charted:
        return " · no saved charts here, so depths weren't checked"
    return ((f" · for {wide / NM:.1f} nmi the saved charts are too rough to tell the depth" if need and wide >= 0.1 else "")
            + (f" · for {holes / NM:.1f} nmi no depth is known" if holes >= 0.1 else ""))


def _legs_at(ends_km, km):
    """The numbers of the legs that these places along a route are on. ends_km: 0 and where each leg ends."""
    return {min(len(ends_km) - 2, int(np.searchsorted(ends_km, x, "right")) - 1) for x in km}


HARBOUR_KM = 0.3         # this close to the start and the end it is always shallow somewhere


def shallowest(renderer, pts, want):
    """(the shallowest place of a route that is less than want: at, least depth at lowest tide, km of such water; None if there is none,
    km where the charts are too rough to tell, km without any depth, all places that are too shallow). Away from both ends."""
    lat, lon, km, least, rough = water_along(renderer, pts)
    away = (km > HARBOUR_KM) & (km < km[-1] - HARBOUR_KM)
    if not away.any():
        return None, 0.0, 0.0, []
    part = np.gradient(km) * away if len(km) > 1 else np.zeros(len(km))
    low = away & (least < want) & ~rough
    shoal = None
    if (part * low).sum() > 0.05:
        k = int(np.where(low, least, np.inf).argmin())
        shoal = {"at": (float(lat[k]), float(lon[k])), "least": max(0.0, float(least[k])), "km": float((part * low).sum())}
    return shoal, float((part * (rough & (least < want))).sum()), float((part * np.isnan(least)).sum()), list(zip(lat[low].tolist(), lon[low].tolist(), km[low].tolist()))


def _look_closer(renderer, box, low, want, least, rough):
    """Shallows smaller than a cell: write the shallowest of 5 x 5 places into the cells around those where the finished route
    met one that the cells didn't show. True if that made a difference."""
    (s, w, n, e), (H, W) = box, least.shape
    y, x = np.array([((n - la) / (n - s) * H, (lo - w) / (e - w) * W) for la, lo, _km in low]).astype(int).T
    missed = ~(least[y, x] < want) | rough[y, x]
    around = np.zeros((H, W), bool)
    around[y[missed], x[missed]] = True
    if not missed.any() or around.sum() > 1000:
        return False
    y, x = np.nonzero(ndimage.binary_dilation(around, np.ones((3, 3), bool), iterations=8))
    part = (np.arange(5) + 0.5) / 5
    lat = n - (y[:, None, None] + part[None, :, None]) / H * (n - s) + np.zeros((1, 1, 5))
    lon = w + (x[:, None, None] + part[None, None, :]) / W * (e - w) + np.zeros((1, 5, 1))
    _depth, there, unsure = _water(renderer, lat.ravel(), lon.ravel())
    there = np.where(unsure | np.isnan(there), np.inf, np.maximum(there, 0)).reshape(len(y), -1).min(1)
    worse = there < np.where(rough[y, x] | np.isnan(least[y, x]), np.inf, least[y, x])
    least[y[worse], x[worse]], rough[y[worse], x[worse]] = there[worse], False
    return bool((there[worse] < want).any())


def _legs(pts, decl):
    out = []
    for p, q in zip(pts, pts[1:]):
        d, brg = dist_bearing(*p, *q)
        out.append({"from": tuple(p), "to": tuple(q), "km": d, "brg": brg, "mag": (brg - decl) % 360})
    return out


TURN_KM = 0.05           # this close to a turn point counts as reaching it


def progress(r, me):
    """Where we are on a marine route. The leg only ever moves forward: when its end is reached, or passed.
    Returns (leg index, bearing to that leg's end, km to it, km remaining in total)."""
    legs = r["legs"]
    kx = 111.32 * math.cos(math.radians(me[0]))

    def along(leg):
        """(how far along the leg we are, 1 = its end; km off to the side)"""
        ax, ay = (leg["from"][1] - me[1]) * kx, (leg["from"][0] - me[0]) * 110.57
        dx, dy = (leg["to"][1] - leg["from"][1]) * kx, (leg["to"][0] - leg["from"][0]) * 110.57
        L2 = dx * dx + dy * dy
        t = 1.0 if L2 == 0 else -(ax * dx + ay * dy) / L2
        c = max(0.0, min(1.0, t))
        return t, math.hypot(ax + c * dx, ay + c * dy)

    i = r.get("at_leg")
    if i is None:                       # joining the route: the nearest leg, the earliest if several are close
        off = [along(leg)[1] for leg in legs]
        i = next(k for k, d in enumerate(off) if d <= min(off) + TURN_KM)
    while i + 1 < len(legs):
        t, off = along(legs[i])
        close = dist_bearing(*me, *legs[i]["to"])[0] < TURN_KM
        # past the end of this leg, and at least as close to the next one
        if close or (t >= 1 and along(legs[i + 1])[1] <= off + 1e-6):
            i += 1
        else:
            break
    r["at_leg"] = i
    d_to, brg = dist_bearing(*me, *legs[i]["to"])
    return i, brg, d_to, d_to + sum(leg["km"] for leg in legs[i + 1:])


def xte(me, leg):
    """Cross-track error in km: + means we're right of the leg (steer left)."""
    lat0 = me[0]
    kx = 111.32 * math.cos(math.radians(lat0))
    ax, ay = (leg["from"][1] - me[1]) * kx, (leg["from"][0] - me[0]) * 110.57
    bx, by = (leg["to"][1] - me[1]) * kx, (leg["to"][0] - me[0]) * 110.57
    dx, dy = bx - ax, by - ay
    L = math.hypot(dx, dy)
    if L == 0:
        return 0.0
    # cross product of leg direction with vector from A to me (me is origin)
    return (dx * (0 - ay) - dy * (0 - ax)) / L * -1


AIS_OLD_S = 600          # don't predict from a report older than this


def cpa(me, sog_kn, cog, ship, now=None):
    """Closest point of approach to an AIS target, allowing for how long ago it reported.
    Returns (cpa_nmi, tcpa_min) or None. tcpa < 0 means it's already passed."""
    if "lat" not in ship:
        return None
    now = time.time() if now is None else now
    age = max(0.0, now - ship.get("ts", now))
    if age > AIS_OLD_S:
        return None
    kx = 111.32 * math.cos(math.radians(me[0]))
    px, py = (ship["lon"] - me[1]) * kx / NM, (ship["lat"] - me[0]) * 110.57 / NM   # nmi

    def vel(sog, c):
        c = math.radians(c or 0)
        return (sog or 0) * math.sin(c), (sog or 0) * math.cos(c)   # nmi/h
    ox, oy = vel(sog_kn, cog)
    tx, ty = vel(ship.get("sog"), ship.get("cog"))
    px, py = px + tx * age / 3600, py + ty * age / 3600      # where it should be by now
    vx, vy = tx - ox, ty - oy
    v2 = vx * vx + vy * vy
    if v2 < 1e-6:
        return math.hypot(px, py), float("inf")
    t = -(px * vx + py * vy) / v2          # hours
    cx, cy = px + vx * t, py + vy * t
    return math.hypot(cx, cy), t * 60


def direct(a, b, decl=0.0):
    """Straight-line 'route' (compass bearing and distance), for off-trail travel."""
    d, brg = dist_bearing(*a, *b)
    leg = {"from": tuple(a), "to": tuple(b), "km": d, "brg": brg, "mag": (brg - decl) % 360}
    return {"shape": [tuple(a), tuple(b)], "legs": [leg], "km": d, "s": d / 4.0 * 3600, "direct": True,
            "steps": [{"text": f"Head {brg:03.0f}° T ({leg['mag']:03.0f}° M) for {d:.2f} km",
                       "km": d, "s": d / 4.0 * 3600, "pt": tuple(a)}]}, ""


def planned(pts, decl=0.0, water=False, renderer=None, need=None, air=None):
    """Route through user-tapped points (straight legs, like a chartplotter).
    With water=True, flags legs that cross land or water that may be too shallow. need: see route()."""
    legs = _legs(pts, decl)
    checked = bool(water and renderer is not None and renderer.shapes)
    bad, shallow, charted, want, note = [], [], False, need or ANY_BOAT_M, ""
    if checked:
        lat, lon, pad = [p[0] for p in pts], [p[1] for p in pts], 0.01
        s, w, n, e = min(lat) - pad, min(lon) - pad, max(lat) + pad, max(lon) + pad
        land, depth, _least, _rough, _cw, _ch = _grid(renderer, s, w, n, e, 1400, 15)
        km0, (*_, km, least, rough) = 0.0, water_along(renderer, pts)
        H, W = land.shape
        charted = depth is not None
        for i, L in enumerate(legs):
            t = np.linspace(0, 1, max(3, int(L["km"] * 1000 / max(_cw, _ch) * 2)))
            t = t[(t * L["km"] >= (0.1 if i == 0 else 0))               # marinas and beaches sit on "land"
                  & ((1 - t) * L["km"] >= (0.1 if i == len(legs) - 1 else 0))]
            y = ((n - L["from"][0] - (L["to"][0] - L["from"][0]) * t) / (n - s) * H).astype(int).clip(0, H - 1)
            x = ((L["from"][1] + (L["to"][1] - L["from"][1]) * t - w) / (e - w) * W).astype(int).clip(0, W - 1)
            over = land[y, x] | (charted and _dry(depth)[y, x])
            if over.sum() >= 2:
                bad.append(i + 1)
            elif charted and ((least < want) & ~rough & (km >= max(km0, 0.1)) & (km <= min(km0 + L["km"], km[-1] - 0.1))).sum() >= 4:
                shallow.append(i + 1)
            km0 += L["km"]
        note = _not_known(charted, need, *shallowest(renderer, pts, want)[1:3])
    tight = rocks.close(rocks.near(min(p[0] for p in pts) - 0.01, min(p[1] for p in pts) - 0.01, max(p[0] for p in pts) + 0.01, max(p[1] for p in pts) + 0.01, want),
                        pts) if water else []
    beside = _legs_at(np.cumsum([0] + [L["km"] for L in legs]), [km for _r, _m, km in tight])
    unit = (lambda km: f"{km / NM:.2f} nmi") if water else (lambda km: f"{km:.2f} km")
    steps = [{"text": f"Leg {i + 1}: steer {L['brg']:03.0f}° T ({L['mag']:03.0f}° M) for {unit(L['km'])}"
                      + (" · crosses land" if i + 1 in bad else " · may be too shallow" if i + 1 in shallow else "")
                      + (" · close to a rock or wreck" if i in beside else ""),
              "km": L["km"], "s": 0, "pt": L["from"]} for i, L in enumerate(legs)]
    total, under = sum(L["km"] for L in legs), _under(pts) if water else []
    return {"shape": [tuple(p) for p in pts], "legs": legs, "steps": steps, "km": total, "s": total / 4.0 * 3600,
            "planned": True, "land_legs": bad, "shallow_legs": shallow, "note": note, "land_checked": checked, "charted": charted, "need": need, "rocks": tight,
            "bridges": under, "over": overhead.crossed(pts, under) if water else [], "air": air, "marine" if water else "direct": True}
