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

from geo import dist_bearing

MAX_CELLS = 1300         # grid side limit (cells)
MIN_CELL_M = 20          # finest grid resolution
SHORE_BUFFER_M = 60      # keep this far off the shoreline when possible
KEEP_OFF_M = 100         # and this far off reported dangers
SNAP_MOST_M = 3000       # a start or end farther from the water than this has no water route
BRIDGE_M = 60            # this far on both sides of a bridge the chart's colours are the bridge's, not the water's
BRIDGES = os.path.expanduser("~/Maps/layers/bridges.npy")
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
# "shallow" goes from about 5 to 30 m, "very shallow" from 0 to about 5 m.
CHART_COLOURS = [((221, 241, 238), 1),   # deep
                 ((218, 222, 236), 2),   # medium
                 ((158, 206, 252), 3),   # shallow
                 ((130, 189, 255), 4),   # very shallow
                 ((120, 183, 150), 5),   # dries at low tide
                 ((206, 197, 138), 6)]   # land
# What a route keeps out of when there is another way, the worst last, and how many times its length such water counts
NEAR_SHORE, VERY_SHALLOW, DANGER = 1, 2, 3
COST = np.array([1.0, 6.0, 12.0, 80.0])


def _danger_grid(dangers, s, w, n, e, W, H, cell):
    """True within KEEP_OFF_M of a danger (dicts of hazards.py: pts, radius_m, area)."""
    surf = cairo.ImageSurface(cairo.FORMAT_A8, W, H)
    cr = cairo.Context(surf)
    cr.set_antialias(cairo.ANTIALIAS_NONE)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    for h in dangers:
        r = (KEEP_OFF_M + h.get("radius_m", 0)) / cell + 0.7            # a line may cut the corner of a cell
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
    """Depth class per cell from cached chart tiles (0 = unknown). Uses only tiles already saved."""
    from PIL import Image
    fetcher = getattr(renderer, "fetcher", None)
    cls = np.zeros((H, W), np.uint8)
    if not fetcher:
        return cls
    lat = n - (np.arange(H) + 0.5) / H * (n - s)
    lon = w + (np.arange(W) + 0.5) / W * (e - w)
    coslat = math.cos(math.radians((s + n) / 2))
    cell_m = (e - w) * 111320 * coslat / W
    zwant = int(max(9, min(15, round(math.log2(156543 * coslat / max(cell_m, 1))))))
    pal = np.array([c for c, _ in CHART_COLOURS], np.int32)
    pcls = np.array([k for _, k in CHART_COLOURS], np.uint8)
    tiles = {}

    def tile(z, x, y):
        k = (z, x, y)
        if k not in tiles:
            try:
                tiles[k] = np.asarray(Image.open(fetcher.path("chs", z, x, y)).convert("RGB"), np.int32)
            except Exception:
                tiles[k] = None
        return tiles[k]
    my = (1 - np.arcsinh(np.tan(np.radians(lat))) / math.pi) / 2
    mx = (lon + 180) / 360
    for z in range(zwant, 8, -1):
        todo = cls == 0
        if not todo.any():
            break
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
                rgb = t[np.ix_(py[rows] % 256, px[cols] % 256)]
                d = ((rgb[:, :, None, :] - pal[None, None, :, :]) ** 2).sum(-1)
                got = np.where(d.min(-1) < 300, pcls[d.argmin(-1)], 255).astype(np.uint8)
                blk = cls[np.ix_(rows, cols)]
                blk[sub] = got[sub]           # 255 = symbol/text over the chart: fill from neighbours below
                cls[np.ix_(rows, cols)] = blk
    unk = cls == 255
    if unk.any() and ((cls > 0) & ~unk).any():
        _, (iy, ix) = ndimage.distance_transform_edt(unk | (cls == 0), return_indices=True)
        cls[unk] = cls[iy[unk], ix[unk]]
    cls[cls == 255] = 0
    return cls


def _graph(water, cell_w, cell_h, cost=None):
    """8-connected graph over water cells; diagonals only if both sides are water.
    cost: optional per-cell multiplier (shallow water costs more)."""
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
            wts += [f, f]
        else:
            wts += [np.full(i.size, wt), np.full(i.size, wt)]
    r = np.concatenate(rows)
    c = np.concatenate(cols)
    d = np.concatenate(wts)
    return coo_matrix((d, (r, c)), shape=(H * W, H * W)).tocsr()


class _Straight:
    """Which places of a path can be joined by a straight line: only over water, and never with more of it near the shore,
    in very shallow water or close to a danger than the path itself has there."""

    def __init__(self, water, risk, path, cw, ch):
        self.water, self.risk, self.cw, self.ch = water, risk, cw, ch
        self.path = p = np.asarray(path)
        step = np.hypot(*(np.diff(p, axis=0) * (ch, cw)).T)
        half = (np.concatenate([step, [0]]) + np.concatenate([[0], step])) / 2       # the metres that belong to each cell
        self.bad = [np.concatenate([[0], np.cumsum(half * (risk[p[:, 0], p[:, 1]] >= r))]) for r in (1, 2, 3)]

    def __call__(self, i, j):
        (y0, x0), (y1, x1) = self.path[i], self.path[j]
        n = int(max(abs(y1 - y0), abs(x1 - x0)) * 2) + 1
        ys, xs = np.rint(np.linspace(y0, y1, n)).astype(int), np.rint(np.linspace(x0, x1, n)).astype(int)
        if not self.water[ys, xs].all():
            return False
        risk, long = self.risk[ys, xs], math.hypot((x1 - x0) * self.cw, (y1 - y0) * self.ch)
        return all((risk >= r).mean() * long <= bad[j + 1] - bad[i] + 1e-6 for r, bad in zip((1, 2, 3), self.bad))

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
    Each on its own could land in a basin or pond without a way out. None: no water, or something is between them."""
    parts, n = ndimage.label(water)
    if not n:
        return None
    big = np.argsort(np.bincount(parts.ravel())[1:])[::-1][:12] + 1
    best, near = None, [math.inf, math.inf]
    for k in big:
        ys, xs = np.nonzero(parts == k)
        got = []
        for cy, cx in cells:
            d = np.hypot((ys - cy) * ch, (xs - cx) * cw)
            i = int(d.argmin())
            got.append(((int(ys[i]), int(xs[i])), float(d[i])))
        near = [min(m, g[1]) for m, g in zip(near, got)]
        if best is None or sum(g[1] for g in got) < sum(g[1] for g in best):
            best = got
    if any(g[1] > max(SNAP_MOST_M, 2 * cw) or g[1] > m + 500 for g, m in zip(best, near)):
        return None
    return best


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


def _grid(renderer, s, w, n, e, most, least):
    """(land, depth classes or None without saved charts, metres per cell across and down) of a box."""
    width_m, height_m = (e - w) * 111_320 * math.cos(math.radians((s + n) / 2)), (n - s) * 110_570
    cell = max(least, max(width_m, height_m) / most)
    W, H = max(8, int(width_m / cell)), max(8, int(height_m / cell))
    land = _land_grid(renderer, s, w, n, e, W, H)
    try:
        depth = _chart_grid(renderer, s, w, n, e, W, H)
    except Exception:
        sys.excepthook(*sys.exc_info())     # the route is still useful, and says that depths weren't checked
        depth = np.zeros((H, W), np.uint8)
    _open_bridges(renderer, s, w, n, e, land, depth, max(width_m / W, height_m / H))
    return land, depth if (depth > 0).mean() > 0.2 else None, width_m / W, height_m / H


def route(renderer, a, b, decl=0.0, draft=None, dangers=()):
    """a, b: (lat, lon). draft: of the boat (m). dangers: to keep off, if there is another way (dicts of hazards.py).
    Returns (route dict, error string)."""
    if not renderer.shapes:
        return None, "No offline land data (OSM basemap) found."
    direct_km, _ = dist_bearing(*a, *b)
    if direct_km > 1500:
        return None, "Too far for water routing (over 1,500 km). Pick a closer destination."
    pad_km = max(3.0, direct_km * 0.35)
    dlat, dlon = pad_km / 110.57, pad_km / max(111.32 * math.cos(math.radians((a[0] + b[0]) / 2)), 1e-6)
    s, n = min(a[0], b[0]) - dlat, max(a[0], b[0]) + dlat
    w, e = min(a[1], b[1]) - dlon, max(a[1], b[1]) + dlon
    land, depth, cw, ch = _grid(renderer, s, w, n, e, MAX_CELLS, MIN_CELL_M)
    H, W = land.shape
    cell = max(cw, ch)
    if depth is not None:
        land = land | (depth >= 5)          # charted land and drying flats count as land
    water = ~land
    risk = np.zeros((H, W), np.uint8)
    risk[ndimage.binary_dilation(land, iterations=max(1, round(SHORE_BUFFER_M / cell)))] = NEAR_SHORE
    if depth is not None:
        risk[depth == 4] = VERY_SHALLOW
    if dangers:
        risk[_danger_grid(dangers, s, w, n, e, W, H, cell)] = DANGER
    cost = COST[risk]
    if depth is not None:
        cost[(risk == 0) & (depth == 0)] = 1.5                      # a hole in the charts: the depth isn't known
        cost[(risk == 0) & (depth == 3)] = 2.5 if (draft or 0) > 4 else 1.05

    def to_cell(lat, lon):
        return (min(H - 1, max(0, int((n - lat) / (n - s) * H))), min(W - 1, max(0, int((lon - w) / (e - w) * W))))

    ends = _ends(water, (to_cell(*a), to_cell(*b)), cw, ch)
    if not ends:
        return None, ("No water route found: the destination may be on land or in a separate lake, or a dam, a lock or a "
                      "passage narrower than the map detail is in between.")
    (start, _), (end, _) = ends
    if start == end:
        return None, "Start and destination are in the same spot."
    src, dst = start[0] * W + start[1], end[0] * W + end[1]
    _dist, pred = dijkstra(_graph(water, cw, ch, cost), indices=src, return_predecessors=True)
    path, cur = [], dst
    while cur != src:
        path.append(divmod(int(cur), W))
        cur = pred[cur]
    path = [start, *path[::-1]]
    line = _Straight(water, risk, path, cw, ch)
    turns = _simplify(line)
    pts = [(n - (path[i][0] + 0.5) / H * (n - s), w + (path[i][1] + 0.5) / W * (e - w)) for i in turns]
    pts[0], pts[-1] = tuple(a), tuple(b)
    legs = _legs(pts, decl)
    steps = [{"text": f"Leg {i + 1}: steer {L['brg']:03.0f}° T ({L['mag']:03.0f}° M) for {L['km'] / NM:.1f} nmi",
              "km": L["km"], "s": 0, "pt": L["from"]} for i, L in enumerate(legs)]
    # away from the start and end (berths are often shallow and always close to the shore)
    skip = max(3, int(300 / cell))
    mid = risk[tuple(np.asarray(path[skip:-skip]).T)] if len(path) > 2 * skip else np.zeros(0)
    note = " · passes close to shore" if (mid == NEAR_SHORE).sum() * cell > 200 else ""
    note += (" · no saved charts here, so depths weren't checked" if depth is None else
             " · crosses charted very shallow water" if (mid == VERY_SHALLOW).sum() * cell > 100 else
             " · avoids drying flats and very shallow water on the saved charts")
    far = [f"{name} is {m / 1000:.1f} km from open water" for name, (_c, m) in zip(("start", "destination"), ends)
           if m > max(SNAP_WARN_M, 2 * cell)]
    if far:
        note += " · the " + " and the ".join(far) + ": that part crosses land"
    return {"shape": pts, "steps": steps, "km": sum(L["km"] for L in legs), "s": 0, "marine": True, "legs": legs,
            "over_land": far, "cell_m": cell, "note": note, "bridges": _under(pts)}, ""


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


def planned(pts, decl=0.0, water=False, renderer=None):
    """Route through user-tapped points (straight legs, like a chartplotter).
    With water=True, flags legs that cross land or very shallow water."""
    legs = _legs(pts, decl)
    checked = bool(water and renderer is not None and renderer.shapes)
    bad, shallow, charted = [], [], False
    if checked:
        lat, lon, pad = [p[0] for p in pts], [p[1] for p in pts], 0.01
        s, w, n, e = min(lat) - pad, min(lon) - pad, max(lat) + pad, max(lon) + pad
        land, depth, _cw, _ch = _grid(renderer, s, w, n, e, 1400, 15)
        H, W = land.shape
        charted = depth is not None
        for i, L in enumerate(legs):
            t = np.linspace(0, 1, max(3, int(L["km"] * 1000 / max(_cw, _ch) * 2)))
            t = t[(t * L["km"] >= (0.1 if i == 0 else 0))               # marinas and beaches sit on "land"
                  & ((1 - t) * L["km"] >= (0.1 if i == len(legs) - 1 else 0))]
            y = ((n - L["from"][0] - (L["to"][0] - L["from"][0]) * t) / (n - s) * H).astype(int).clip(0, H - 1)
            x = ((L["from"][1] + (L["to"][1] - L["from"][1]) * t - w) / (e - w) * W).astype(int).clip(0, W - 1)
            over = land[y, x] | (charted and depth[y, x] >= 5)
            if over.sum() >= 2:
                bad.append(i + 1)
            elif charted and (depth[y, x] == 4).sum() >= 2:
                shallow.append(i + 1)
    unit = (lambda km: f"{km / NM:.2f} nmi") if water else (lambda km: f"{km:.2f} km")
    steps = [{"text": f"Leg {i + 1}: steer {L['brg']:03.0f}° T ({L['mag']:03.0f}° M) for {unit(L['km'])}"
                      + (" · crosses land" if i + 1 in bad else " · very shallow" if i + 1 in shallow else ""),
              "km": L["km"], "s": 0, "pt": L["from"]} for i, L in enumerate(legs)]
    total = sum(L["km"] for L in legs)
    return {"shape": [tuple(p) for p in pts], "legs": legs, "steps": steps, "km": total, "s": total / 4.0 * 3600,
            "planned": True, "land_legs": bad, "shallow_legs": shallow, "land_checked": checked, "charted": charted,
            "bridges": _under(pts) if water else [], "marine" if water else "direct": True}
