#!/usr/bin/env python3
"""Download CHS marine chart tiles for a region into the dashboard's tile cache,
so the Marine base map works offline. Polite (one request at a time, up to 256 tiles in one picture), resumable,
skips tiles that are entirely land, and waits out server outages.

usage: chart_fetch.py [S W N E] [ZMIN ZMAX]   (default: the provinces that were chosen, z6-13)
"""
import os
import subprocess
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
import overhead  # noqa: E402
import rocks  # noqa: E402
import sealanes  # noqa: E402
import seamarks  # noqa: E402
import store  # noqa: E402
from geo import tile_x, tile_y  # noqa: E402

ZMIN, ZMAX = 6, 13
LAND = (206, 197, 138, 255)         # the colour of land on these charts
FOLLOW_FROM = 10                    # the zoom follow_charts() starts looking at
BLOCK = 16                          # tiles in one picture: 16 x 16
PROBE = {"CA": ("chs", 9, tile_x(-123.1, 9), tile_y(49.3, 9)), "US": ("depths_us", 9, tile_x(-74.0, 9), tile_y(40.6, 9))}       # Vancouver and New York: the servers certainly have them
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
        new = mapareas.added("charts")
        for i, b in enumerate(new, 1):
            who = rocks.whose(*b, beyond=0.2)
            if "CA" in who:
                follow_charts(*b, 15, f"New area {i} of {len(new)}")
                fetch_depths(*b, f"New area {i} of {len(new)}")
            if "US" in who:                 # the chart itself comes with a state (packs.py); this is small, and boat routes need it
                fetch_depths(*b, f"New area {i} of {len(new)}", "US")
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


def fetch_depths(s, w, n, e, label, who="CA"):
    """The depths, rocks and wrecks for boat routes (marine.py, rocks.py), wherever there is a chart; closest in only where it is shallow somewhere.
    With them a route needs no internet. who: "CA", or "US" for the American charts."""
    path, src, on_chart = feeds.TileFetcher(lambda k: None).path, {"CA": "depths", "US": "depths_us"}[who], {}
    for z in range(9, 13):
        level = [(z, x, y) for y in range(tile_y(n, z), tile_y(s, z) + 1) for x in range(tile_x(w, z), tile_x(e, z) + 1)]
        # the Canadian chart pictures are here already; of the American ones the level before tells where there are any
        level = [k for k in level if os.path.exists(path("chs", *k))] if who == "CA" else [k for k in level if z == 9 or (z - 1, k[1] // 2, k[2] // 2) in on_chart[z - 1]]
        fetch_tiles(level, f"{label}, depths", src)
        on_chart[z] = set(level) if who == "CA" else {k for k in level if drawn(path(src, *k))}
    fetch_rocks(sorted(on_chart[rocks.Z]), f"{label}, rocks and wrecks", who)
    fetch_overhead(sorted(on_chart[rocks.Z]), on_chart[12], f"{label}, bridges", who)
    if who == "US":
        sealanes.get(s, w, n, e, 60)
    fetch_tiles([(z + 1, 2 * x + i, 2 * y + j) for z, x, y in sorted(on_chart[12]) if shallow(path(src, z, x, y)) for i in (0, 1) for j in (0, 1)],
                f"{label}, depths", src)


def drawn(path):
    """Is there anything on this picture at all?"""
    try:
        with Image.open(path) as im:
            return im.convert("RGBA").getextrema()[3][1] > 127
    except (OSError, ValueError, SyntaxError):
        return False


def shallow(path):
    """Has this picture of depths any colour of less than 10 m (5.4 on the American ones)?"""
    try:
        with Image.open(path) as im:
            colours = im.convert("RGBA").getcolors(65536)
            return any(n > 20 and c[3] > 127 and c[:3] in LESS for n, c in colours)
    except (OSError, ValueError, SyntaxError):
        return False


LESS = {c for c, k in marine.DEPTH_COLOURS + marine.US_COLOURS if marine.DEPTHS[k] < 10 and marine.DEPTHS[k] >= 0 and k != 6}


def fetch_tiles(keys, label="", src="chs"):
    if not keys:
        return
    fetcher = feeds.TileFetcher(lambda k: None)
    missing = [k for k in keys if not os.path.exists(fetcher.path(src, *k))]
    status(f"{label}: {len(keys):,} chart tiles z{min(k[0] for k in keys)}-{max(k[0] for k in keys)}; {len(keys) - len(missing):,} already saved")
    across = marine.CLOSE if src != "chs" and keys[0][0] == marine.FINE_Z else BLOCK
    fetch_blocks(bigtiles.blocks(missing, across), lambda part: fetcher.fetch([(src, *k) for k in part], notify=False), fetcher, label, len(keys), len(keys) - len(missing), marine.WHOSE[src])


def fetch_rocks(keys, label, who="CA"):
    """The single rocks and wrecks for boat routes (rocks.py), and the buoys and lights for the finger that asks what they are (seamarks.py)."""
    def one(part):
        try:
            rocks.fetch([k[1:] for k in part], 90, urgent=False, who=who, marks=True)
            return True
        except OSError:
            return False
    if keys:
        have = rocks.saved([k[1:] for k in keys], who=who) & seamarks.saved([k[1:] for k in keys], who=who)
        fetch_blocks(bigtiles.blocks([k for k in keys if k[1:] not in have], rocks.MOST), one, feeds.TileFetcher(lambda k: None), label, len(keys), len(have), who)


def fetch_overhead(keys, close, label, who="CA"):
    """The heights of bridges and power lines (overhead.py). keys: chart tiles; close: those of zoom 12, for the Canadian bridges, which are asked for one by one."""
    def one(part):
        try:
            overhead.fetch([k[1:] for k in part], who, 90, urgent=False)
            return True
        except OSError:
            return False
    want, z, across = [k[1:] for k in keys], overhead.Z, overhead.MOST
    if who == "CA":
        want, z, across = sorted({k for _z, x, y in close for k in overhead.spots(marine.bridges_in(*overhead._bounds(x, y, x, y, 12)))}), overhead.SPOT_Z, 2
    if want:
        have = overhead.saved(want, who)
        fetch_blocks(bigtiles.blocks([(z, *k) for k in want if k not in have], across), one, feeds.TileFetcher(lambda k: None), label, len(want), len(have), who)


_net = [-1e9, False]


def over_a_phone():
    """Whether the internet comes from a phone's hotspot now, and that wasn't allowed. The network can change while this runs for hours; so it is looked at twice a minute."""
    if time.monotonic() - _net[0] > 30:
        import map_around
        try:
            _net[:] = time.monotonic(), map_around.network() == "paid" and not mapareas.phone_allowed()
        except (OSError, ValueError, subprocess.SubprocessError):
            _net[:] = time.monotonic(), False
    return _net[1]


def fetch_blocks(parts, one, fetcher, label, total, got, who="CA"):
    """one(part) fetches one of these groups of tiles and says whether it came. Goes on until all have been tried."""
    todo, skipped = deque(parts), 0
    fails, told = 0, 0
    while todo:
        if not feeds.Online.ok():
            status(f"Waiting for internet… {got:,}/{total:,} saved")
            time.sleep(60)
            continue
        if who == "CA" and over_a_phone():              # their servers keep count by address: a phone would also be a way round a pause they gave us
            status(f"Waiting for a Wi-Fi that isn't a phone's hotspot. {got:,}/{total:,} saved")
            time.sleep(60)
            continue
        part = todo[0]
        if one(part):
            todo.popleft()
            got += len(part)
            fails = 0
            if time.time() - told > 20:
                status(f"{label}: downloading charts {got:,}/{total:,} (z{part[0][0]})")
                told = time.time()
            if who != "CA":                             # the Canadian servers' pace is kept by govpace.turn()
                time.sleep(0.8)
            continue
        fails += 1
        there = bigtiles.answers(feeds.CHS_WMS if who == "CA" else feeds.NOAA_WMS)
        if not there and who != "CA":
            status(f"{label}: chart server not responding; trying again in 10 min. {got:,}/{total:,} saved")
            time.sleep(600)
            fails = 0
        elif not there:                                 # shut out, or the server is down: turn() waits for it
            again = time.strftime("%H:%M", time.localtime(govpace.shut_out()))
            status(f"{label}: chart server not responding; trying again at {again}. {got:,}/{total:,} saved")
            fails = 0
        elif fails < 3:
            time.sleep(5 * fails)
        elif fetcher.fetch([PROBE[who]], notify=False):      # it works, so there is something with this picture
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
