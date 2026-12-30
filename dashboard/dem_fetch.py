#!/usr/bin/env python3
"""Download elevation tiles (AWS Terrain Tiles, 'terrarium' PNG encoding; for Canada
built from NRCan CDEM) into ~/Maps/terrain for offline hillshade, contours, slope,
elevation profiles and line-of-sight. Resumable; waits out network outages.

usage: dem_fetch.py [S W N E] [ZMIN ZMAX]   (default: what was chosen and wherever the device went, z5-12)
"""
import os
import sys
import time
import urllib.error
import urllib.request

import mapareas
import store
from geo import tile_x, tile_y

URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
DIR = os.path.expanduser("~/Maps/terrain/terrarium")
STATUS = os.environ.get("DEM_STATUS") or os.path.expanduser("~/.cache/gridsquare/dem-fetch.status")


def status(msg):
    store.write_status(STATUS, msg)


def main():
    a = sys.argv[1:]
    areas = [tuple(map(float, a[:4]))] if len(a) >= 4 else mapareas.added("elevation") + mapareas.own()
    z0, z1 = (int(a[4]), int(a[5])) if len(a) >= 6 else (5, 12)
    keys, seen = [], set()
    for s, w, n, e in areas:
        for z in range(z0, z1 + 1):
            for y in range(tile_y(n, z), tile_y(s, z) + 1):
                for x in range(tile_x(w, z), tile_x(e, z) + 1):
                    if (z, x, y) not in seen:
                        seen.add((z, x, y))
                        keys.append((z, x, y))
    total = len(keys)
    got = sum(os.path.exists(f"{DIR}/{z}/{x}/{y}.png") for z, x, y in keys)
    missing = 0
    t_last = 0
    for z, x, y in keys:
        p = f"{DIR}/{z}/{x}/{y}.png"
        if os.path.exists(p):
            continue
        fails = 0
        while True:
            try:
                req = urllib.request.Request(URL.format(z=z, x=x, y=y), headers={"User-Agent": store.UA})
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = r.read()
                if not data.startswith(b"\x89PNG"):
                    raise ValueError("not png")
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p + ".tmp", "wb") as f:
                    f.write(data)
                os.replace(p + ".tmp", p)
                got += 1
                break
            except Exception as ex:
                fails += 1
                # the server answers but doesn't have this one: go on to the next (tried again on the next run)
                if fails >= 3 and (isinstance(ex, ValueError) or
                                   isinstance(ex, urllib.error.HTTPError) and 400 <= ex.code < 500):
                    missing += 1
                    break
                if fails >= 5:
                    status(f"Network problem ({ex.__class__.__name__}); retrying in 5 min. {got:,}/{total:,}")
                    time.sleep(300)
                    fails = 0
                else:
                    time.sleep(3 * fails)
        if time.time() - t_last > 15:
            status(f"Downloading elevation data: {got:,}/{total:,} (z{z})")
            t_last = time.time()
        time.sleep(0.05)
    status(f"Done: {got:,}/{total:,} elevation tiles saved."
           + (f" The server doesn't have the other {missing:,}." if missing else ""))


if __name__ == "__main__":
    main()
