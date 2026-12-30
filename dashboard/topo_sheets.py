#!/usr/bin/env python3
"""Offline topo maps from Natural Resources Canada's ready-made 1:50,000 sheets (Toporama, 2016 edition).

One file per map sheet from their file server, instead of hundreds of thousands of small pictures from the busy
map server (whose newer pictures are drawn on top of these where we have them). Each sheet is cut
into map tiles for zoom 13 and 14 in ~/Charts/Topo-NRCan/sheets-50k.mbtiles, nearest to us first, and those are
made smaller for zoom 8 to 12. It can be stopped at any time and carries on where it was. Open Government Licence - Canada.

usage: python3 -I topo_sheets.py [--count]
"""
import contextlib
import io
import math
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from osgeo import gdal
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))         # it runs with python3 -I, which leaves this out
import mapareas                                                         # noqa: E402
import regional                                                         # noqa: E402
from geo import km_apart, tile_x, tile_y                                # noqa: E402
from store import UA, read_json, write_status                           # noqa: E402

gdal.UseExceptions()
SITE = "https://ftp.maps.canada.ca/pub/nrcan_rncan/raster/toporama/"
INDEX = SITE + "index/toporama_index.kmz"
OUT = os.path.expanduser("~/Charts/Topo-NRCan/sheets-50k.mbtiles")
STATUS = os.path.expanduser("~/.cache/gridsquare/topo-sheets.status")
STATE = os.path.expanduser("~/.config/gridsquare.json")
ZOOMS = (13, 14)
FAR = 8                                     # the furthest zoom made from the tiles (the map server's pictures have 6 and 7)
EDGE = math.pi * 6378137                    # half the width of the world in web mercator metres
MAX_BYTES = 400e6                           # nothing we download or unpack is anywhere near this


def status(msg):
    write_status(STATUS, msg)


def download(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(int(MAX_BYTES) + 1)
        missing = r.length
    if len(data) > MAX_BYTES:
        raise ValueError("much too big")
    if missing:                                 # read() with a limit doesn't tell
        raise OSError("cut off halfway")
    return data


def read_index(kmz):
    """{sheet name: (address, west, south, east, north)} for the sheets in our area."""
    with zipfile.ZipFile(io.BytesIO(kmz)) as z:
        info = next(i for i in z.infolist() if i.filename.endswith(".kml"))
        if info.file_size > MAX_BYTES:
            raise ValueError("much too big")
        text = z.read(info).decode("utf-8", "replace")
    areas = [*([regional.get("SHEETS", None)] if mapareas.own() else []), *mapareas.home(), *mapareas.added("topo")]
    out = {}
    for m in re.finditer(r'<name>(\w{6})</name>(?:(?!</Placemark>).)*?"(' + re.escape(SITE) + r'[\w/]+_geo\.zip)"'
                         r'(?:(?!</Placemark>).)*?<coordinates>([-\d., ]+)</coordinates>', text, re.S):
        p = [tuple(map(float, c.split(",")[:2])) for c in m.group(3).split()]
        w, e = min(c[0] for c in p), max(c[0] for c in p)
        s, n = min(c[1] for c in p), max(c[1] for c in p)
        if any(w < b[3] and e > b[1] and s < b[2] and n > b[0] for b in areas):
            out[m.group(1)] = (m.group(2), w, s, e, n)
    return out


def open_db(path=OUT):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    db = sqlite3.connect(path, timeout=60)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS metadata (name TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB,
            PRIMARY KEY (zoom_level, tile_column, tile_row));
        CREATE TABLE IF NOT EXISTS edges (z INTEGER, x INTEGER, y INTEGER, png BLOB, PRIMARY KEY (z, x, y));
        CREATE TABLE IF NOT EXISTS sheets (name TEXT PRIMARY KEY, done INTEGER);      -- 1: tiles, 2: smaller ones too
        CREATE TABLE IF NOT EXISTS plan (name TEXT PRIMARY KEY, w REAL, s REAL, e REAL, n REAL);
    """)
    for k, v in {"name": "NRCan topo sheets 1:50,000", "type": "baselayer", "version": "1", "format": "jpg",
                 "description": "NRCan Toporama 2016 (Open Government Licence - Canada)",
                 "attribution": "Natural Resources Canada", "bounds": "{1},{0},{3},{2}".format(*mapareas.CANADA),
                 "minzoom": str(FAR), "maxzoom": str(ZOOMS[-1])}.items():
        db.execute("INSERT OR REPLACE INTO metadata VALUES (?,?)", (k, v))
    db.commit()
    return db


def picture(data):
    """The map picture in a sheet's zip file, opened from memory."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        info = next(i for i in z.infolist() if i.filename.lower().endswith(".tif"))
        if info.file_size > MAX_BYTES:
            raise ValueError("much too big")
        gdal.FileFromMemBuffer("/vsimem/sheet.tif", z.read(info))
    return gdal.OpenEx("/vsimem/sheet.tif", gdal.OF_RASTER, allowed_drivers=["GTiff"])


def jpeg(rgb):
    f = io.BytesIO()
    Image.fromarray(rgb).save(f, "JPEG", quality=75, optimize=True)
    return f.getvalue()


def cut(db, src, box):
    """Cut one sheet into tiles. A tile on the edge gets what its other sheets have already put there."""
    w, s, e, n = box
    for z in ZOOMS:
        x0, x1 = tile_x(w + 1e-9, z), tile_x(e - 1e-9, z)
        y0, y1 = tile_y(n - 1e-9, z), tile_y(s + 1e-9, z)
        size = 2 * EDGE / (1 << z)
        big = gdal.Warp("", src, format="MEM", dstSRS="EPSG:3857", dstAlpha=True,
                        outputBounds=(-EDGE + x0 * size, EDGE - (y1 + 1) * size, -EDGE + (x1 + 1) * size, EDGE - y0 * size),
                        width=(x1 - x0 + 1) * 256, height=(y1 - y0 + 1) * 256,
                        resampleAlg="cubic" if z == ZOOMS[-1] else "lanczos")
        a = np.moveaxis(big.ReadAsArray(), 0, 2)
        if a.shape[2] != 4:
            raise ValueError("not a colour picture")
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                t = a[(y - y0) * 256:(y - y0 + 1) * 256, (x - x0) * 256:(x - x0 + 1) * 256]
                have = t[:, :, 3] >= 128
                if not have.any():
                    continue
                t = np.where(have[:, :, None], t, 0).astype(np.uint8)
                t[:, :, 3] = have * 255
                if not have.all():
                    r = db.execute("SELECT png FROM edges WHERE z=? AND x=? AND y=?", (z, x, y)).fetchone()
                    if r:
                        old = np.asarray(Image.open(io.BytesIO(r[0])).convert("RGBA"))
                        t = np.where(have[:, :, None], t, old)
                    if (t[:, :, 3] > 0).all():
                        db.execute("DELETE FROM edges WHERE z=? AND x=? AND y=?", (z, x, y))
                    else:
                        f = io.BytesIO()
                        Image.fromarray(t).save(f, "PNG")
                        db.execute("INSERT OR REPLACE INTO edges VALUES (?,?,?,?)", (z, x, y, f.getvalue()))
                rgb = np.where(t[:, :, 3:] > 0, t[:, :, :3], 255).astype(np.uint8)
                db.execute("INSERT OR REPLACE INTO tiles VALUES (?,?,?,?)", (z, x, (1 << z) - 1 - y, jpeg(rgb)))


def shrink(db, box):
    """Make the smaller tiles (zoom 12 to FAR) again that this area is part of, each from four one zoom closer."""
    w, s, e, n = box
    for z in range(ZOOMS[0] - 1, FAR - 1, -1):
        for x in range(tile_x(w + 1e-9, z), tile_x(e - 1e-9, z) + 1):
            for y in range(tile_y(n - 1e-9, z), tile_y(s + 1e-9, z) + 1):
                four, found = Image.new("RGB", (512, 512), "white"), False
                for i in (0, 1):
                    for j in (0, 1):
                        r = db.execute("SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?",
                                       (z + 1, 2 * x + i, (1 << (z + 1)) - 1 - 2 * y - j)).fetchone()
                        if r:
                            four.paste(Image.open(io.BytesIO(r[0])), (256 * i, 256 * j))
                            found = True
                if found:
                    db.execute("INSERT OR REPLACE INTO tiles VALUES (?,?,?,?)",
                               (z, x, (1 << z) - 1 - y, jpeg(np.asarray(four.resize((256, 256), Image.LANCZOS)))))


def patiently(what, text):
    """Run what() until it works, waiting longer every time (up to 10 minutes) while there is no answer."""
    wait = 15
    while True:
        try:
            return what()
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                raise
        except (OSError, zipfile.BadZipFile):       # no internet, cut off half way
            pass
        status(f"{text} · file server not answering, retrying in {wait} s")
        time.sleep(wait)
        wait = min(wait * 2, 600)


def main():
    sheets = read_index(patiently(lambda: download(INDEX), "Getting the list of topo sheets"))
    if "--count" in sys.argv:
        print(len(sheets), "sheets")
        return
    db = open_db()
    db.executemany("INSERT OR REPLACE INTO plan VALUES (?,?,?,?,?)", [(k, *v[1:]) for k, v in sheets.items()])
    db.commit()
    for name in [r[0] for r in db.execute("SELECT name FROM sheets WHERE done=1")]:
        if name in sheets:
            status("Topo sheets: making the overview")
            shrink(db, sheets[name][1:])
            db.execute("UPDATE sheets SET done=2 WHERE name=?", (name,))
            db.commit()
    done = {r[0] for r in db.execute("SELECT name FROM sheets")}
    here = (read_json(STATE, {}) or {}).get("last_me") or (43.65, -79.38)
    todo = sorted((k for k in sheets if k not in done),
                  key=lambda k: km_apart(*here, (sheets[k][2] + sheets[k][4]) / 2, (sheets[k][1] + sheets[k][3]) / 2))
    n, failed = len(sheets) - len(todo), set()

    def get(name):
        t = time.monotonic()
        data = patiently(lambda: download(sheets[name][0]), f"Topo sheets: {n:,}/{len(sheets):,} saved")
        time.sleep(max(1.0, 4 - (time.monotonic() - t)))        # one file at a time, with a pause in between
        return data
    with ThreadPoolExecutor(max_workers=1) as pool:             # the next one downloads while we cut this one
        ahead = pool.submit(get, todo[0]) if todo else None
        for i, name in enumerate(todo):
            status(f"Topo sheets: {n:,}/{len(sheets):,} saved")
            src = None
            job, ahead = ahead, None
            try:
                data = job.result()
                ahead = pool.submit(get, todo[i + 1]) if i + 1 < len(todo) else None
                src = picture(data)
                cut(db, src, sheets[name][1:])
                shrink(db, sheets[name][1:])
                db.execute("INSERT OR REPLACE INTO sheets VALUES (?,2)", (name,))
                db.commit()
                n += 1
                failed.discard(name)
            except (RuntimeError, ValueError, StopIteration, urllib.error.HTTPError, zipfile.BadZipFile) as e:
                db.rollback()               # this sheet is damaged or gone: once more at the end, then in the next run
                if name not in failed:
                    todo.append(name)
                failed.add(name)
                print(f"sheet {name}: {type(e).__name__}: {e}", flush=True)
            finally:
                src = None
                with contextlib.suppress(RuntimeError):         # not there if the file was no good
                    gdal.Unlink("/vsimem/sheet.tif")
            if ahead is None and i + 1 < len(todo):
                ahead = pool.submit(get, todo[i + 1])
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    status(f"Done: {n:,}/{len(sheets):,} topo sheets saved" + (f", {len(failed)} not available" if failed else ""))


if __name__ == "__main__":
    main()
