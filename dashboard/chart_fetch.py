#!/usr/bin/env python3
"""Download CHS marine chart tiles for a region into the dashboard's tile cache,
so the Marine base map works offline. Polite (one request at a time, up to 256 tiles in one picture), resumable,
skips tiles that are entirely land, and waits out server outages.

usage: chart_fetch.py [S W N E] [ZMIN ZMAX]   (default: the provinces that were chosen, z6-13)
"""
import os
import sys
import time
from collections import deque

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

import bigtiles  # noqa: E402
import engine  # noqa: E402
import feeds  # noqa: E402
import govpace  # noqa: E402
import mapareas  # noqa: E402
import marine  # noqa: E402
import regions  # noqa: E402
import store  # noqa: E402
from geo import tile_x, tile_y  # noqa: E402

ZMIN, ZMAX = 6, 13
LAND = (206, 197, 138, 255)         # the colour of land on these charts
FOLLOW_FROM = 10                    # the zoom follow_charts() starts looking at
BLOCK = 16                          # tiles in one picture: 16 x 16
PROBE = ("chs", 9, tile_x(-123.1, 9), tile_y(49.3, 9))       # Vancouver: the server certainly has it
STATUS = os.path.expanduser("~/.cache/gridsquare/chart-fetch.status")


def status(msg):
    store.write_status(STATUS, msg)


def main():
    a = sys.argv[1:]
    feeds.Online.ok()
    feeds.Online.known.wait(10)         # the first answer takes a moment
    if a[:1] == ["--count"]:
        print(sum(len(plan_area(*b, ZMIN, zm, hz)) for _, b, zm, hz in mapareas.own("CHARTS") if zm))
        return
    if len(a) < 4:
        new = mapareas.added()
        for i, b in enumerate(new, 1):
            follow_charts(*b, 15, f"New area {i} of {len(new)}")
            fetch_depths(*b, f"New area {i} of {len(new)}")
        ours = mapareas.own("CHARTS")
        for name in mapareas.chosen().get("charts", []):
            if name in regions.CANADA:
                follow_charts(*regions.CANADA[name][1], 15, name)
                fetch_depths(*regions.CANADA[name][1], name)
        for i, (name, b, zm, hz) in enumerate(ours, 1):
            label = f"{name} ({i}/{len(ours)})"
            if zm:
                fetch_area(*b, ZMIN, zm, hz, label)
            else:
                follow_charts(*b, hz, label)
            fetch_depths(*b, label)
        status("Done: all marine chart areas saved for offline use.")
        return
    fetch_area(*map(float, a[:4]), *((int(a[4]), int(a[5])) if len(a) >= 6 else (ZMIN, ZMAX)))


def plan_area(s, w, n, e, zmin, zmax, harbour_z=None):
    r = engine.Renderer()
    # land mask at 4 cells per max-zoom tile (in tile coordinates, so it lines up exactly)
    x0, x1 = tile_x(w, zmax), tile_x(e, zmax)
    y0, y1 = tile_y(n, zmax), tile_y(s, zmax)
    TW, TH = x1 - x0 + 1, y1 - y0 + 1
    sub = 4
    lon_w = x0 / (1 << zmax) * 360 - 180
    lon_e = (x1 + 1) / (1 << zmax) * 360 - 180
    # rasterise row bands in Mercator-correct strips (latitude spacing isn't linear)
    land = np.zeros((TH * sub, TW * sub), dtype=bool)
    band = 64
    for r0 in range(0, TH, band):
        r1 = min(TH, r0 + band)
        bn = engine.inv_merc_y((y0 + r0) / (1 << zmax))
        bs = engine.inv_merc_y((y0 + r1) / (1 << zmax))
        land[r0 * sub:r1 * sub] = marine._land_grid(r, bs, lon_w, bn, lon_e, TW * sub, (r1 - r0) * sub,
                                                          thicken=False)    # or narrow harbours would be skipped
    cells = land.reshape(TH, sub, TW, sub)
    tile_land = cells.all(axis=(1, 3))      # max-zoom tile fully land?
    tile_coast = cells.any(axis=(1, 3)) & ~tile_land   # has both land and water: harbours, coves

    keys = []
    for z in range(zmin, zmax + 1):
        f = 1 << (zmax - z)
        for y in range(tile_y(n, z), tile_y(s, z) + 1):
            for x in range(tile_x(w, z), tile_x(e, z) + 1):
                # children range at zmax, clipped to the mask
                cx0, cy0 = max(0, x * f - x0), max(0, y * f - y0)
                cx1, cy1 = min(TW, (x + 1) * f - x0), min(TH, (y + 1) * f - y0)
                if cx1 > cx0 and cy1 > cy0 and tile_land[cy0:cy1, cx0:cx1].all():
                    continue
                keys.append((z, x, y))
    # harbour detail: deeper zooms only where the coast is
    for z in range(zmax + 1, (harbour_z or zmax) + 1):
        f = 1 << (z - zmax)
        for cy, cx in zip(*np.nonzero(tile_coast)):
            for dy in range(f):
                for dx in range(f):
                    keys.append((z, int(x0 + cx) * f + dx, int(y0 + cy) * f + dy))
    return keys


def fetch_area(s, w, n, e, zmin, zmax, harbour_z=None, label=""):
    fetch_tiles(plan_area(s, w, n, e, zmin, zmax, harbour_z), label)


def something(path, shore):
    """Is there more on this chart tile than nothing at all, or plain land? shore: only if there is land on it, too."""
    try:
        with Image.open(path) as im:
            colours = im.convert("RGBA").getcolors(65536)
            return len(colours) > 1 and (not shore or any(n > 20 and c == LAND for n, c in colours))
    except (OSError, ValueError, SyntaxError):
        return False


def follow_charts(s, w, n, e, zmax, label, z=FOLLOW_FROM):
    """Everything there is in an area where we don't know which waters have charts: closer in only where the zoom
    before showed something there or right next to it, and the closest zooms only along the shore. (Far out, the server shows a chart as an empty red frame.)"""
    level = [(z, x, y) for y in range(tile_y(n, z), tile_y(s, z) + 1) for x in range(tile_x(w, z), tile_x(e, z) + 1)]
    path = feeds.TileFetcher(lambda k: None).path
    while level and z <= zmax:
        beside = (-1, 0, 1) if z < ZMAX else (0,)
        fetch_tiles(level, label)
        if z == zmax:                       # looking through the last level would take ten minutes, for nothing
            return
        there = {(x, y) for _, x, y in level if something(path("chs", z, x, y), z >= ZMAX)}
        level = [(z + 1, 2 * x + i, 2 * y + j) for _, x, y in level
                 if any((x + a, y + b) in there for a in beside for b in beside) for i in (0, 1) for j in (0, 1)]
        z += 1


def fetch_depths(s, w, n, e, label):
    """The depths for boat routes (marine.py), wherever there is a chart; closest in only where it is shallow somewhere."""
    path = feeds.TileFetcher(lambda k: None).path
    for z in range(9, 13):
        level = [(z, x, y) for y in range(tile_y(n, z), tile_y(s, z) + 1) for x in range(tile_x(w, z), tile_x(e, z) + 1)]
        level = [k for k in level if os.path.exists(path("chs", *k))]
        fetch_tiles(level, f"{label}, depths", "chsdepth")
    fetch_tiles([(z + 1, 2 * x + i, 2 * y + j) for z, x, y in level if shallow(path("chsdepth", z, x, y)) for i in (0, 1) for j in (0, 1)],
                f"{label}, depths", "chsdepth")


def shallow(path):
    """Has this picture of depths any colour of less than 10 m?"""
    try:
        with Image.open(path) as im:
            colours = im.convert("RGBA").getcolors(65536)
            return any(n > 20 and c[3] > 127 and c[:3] in LESS for n, c in colours)
    except (OSError, ValueError, SyntaxError):
        return False


LESS = {c for c, k in marine.DEPTH_COLOURS if k in (2, 3, 4)}


def fetch_tiles(keys, label="", src="chs"):
    if not keys:
        return
    zmin, zmax = min(k[0] for k in keys), max(k[0] for k in keys)
    fetcher = feeds.TileFetcher(lambda k: None)
    missing = [k for k in keys if not os.path.exists(fetcher.path(src, *k))]
    total, got, skipped = len(keys), len(keys) - len(missing), 0
    status(f"{label}: {total:,} chart tiles z{zmin}-{zmax}; {got:,} already saved")
    todo = deque(bigtiles.blocks(missing, BLOCK))
    fails, told = 0, 0
    while todo:
        if not feeds.Online.ok():
            status(f"Waiting for internet… {got:,}/{total:,} saved")
            time.sleep(60)
            continue
        part = todo[0]
        if fetcher.fetch([(src, *k) for k in part], notify=False):
            todo.popleft()
            got += len(part)
            fails = 0
            if time.time() - told > 20:
                status(f"{label}: downloading charts {got:,}/{total:,} (z{part[0][0]})")
                told = time.time()
            continue
        fails += 1
        if not bigtiles.answers(feeds.CHS_WMS):         # shut out, or the server is down: turn() waits for it
            again = time.strftime("%H:%M", time.localtime(govpace.shut_out()))
            status(f"{label}: chart server not responding; trying again at {again}. {got:,}/{total:,} saved")
            fails = 0
        elif fails < 3:
            time.sleep(5 * fails)
        elif fetcher.fetch([PROBE], notify=False):      # it works, so there is something with this picture
            todo.popleft()
            half = len(part) // 2
            if half:
                todo.extendleft([part[half:], part[:half]])             # smaller pictures instead
            else:
                skipped += 1                                            # tried again on the next run
            fails = 0
        else:
            status(f"{label}: chart server has a problem; retrying in 10 min. {got:,}/{total:,} saved")
            time.sleep(600)
            fails = 0
    status(f"{label}: done, {total - skipped:,}/{total:,} saved")


if __name__ == "__main__":
    main()
