"""Depths of the sea from open depth models, saved for use without internet. On the map stands the shallowest depth of each square,
as on a chart. They are models made from soundings: never for navigation.
For Canada GEBCO, a point every 450 m: against 7,500 echo soundings of ships half were within 3 m. NOAA's finer models (a point
every 90 m) were up to 20 m wrong there and aren't used.
Usage: python3 soundings.py NAME S W N E gebco|noaa|emodnet      Goes on where it stopped. The files: ~/Maps/depths/NAME.db"""
import glob
import math
import os
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import numpy as np

import store

FOLDER = os.path.expanduser("~/Maps/depths")
N = 1200                                    # points on each side of a block of one degree; GEBCO has 240
SMALL = 60                                  # and in the overview: one for each minute of arc
_NOAA = ("https://gis.ngdc.noaa.gov/arcgis/rest/services/DEM_mosaics/DEM_all/ImageServer/exportImage?bbox={w},{s},{e},{n}&bboxSR=4326&imageSR=4326&size=1200,1200"
         "&format=tiff&pixelType=F32&interpolation=RSP_NearestNeighbor&compression=LZ77&f=image")
_GEBCO = "https://dap.ceda.ac.uk/thredds/dodsC/bodc/gebco/global/gebco_2026/ice_surface_elevation/netcdf/GEBCO_2026.nc.dods?elevation%5B{a}:1:{b}%5D%5B{c}:1:{d}%5D"
SOURCES = {
    "gebco": ("GEBCO 2026 (public domain)", _GEBCO),
    "noaa": ("NOAA NCEI, coastal elevation models", _NOAA),
    "emodnet": ("EMODnet Bathymetry (CC BY 4.0)", "https://ows.emodnet-bathymetry.eu/wcs?SERVICE=WCS&REQUEST=GetCoverage&VERSION=2.0.1&COVERAGEID=emodnet__mean&FORMAT=image/tiff"
                "&SUBSET=Lat({s},{n})&SUBSET=Long({w},{e})")}


# ------------------------------------------------------------------ getting them
def picture(data):
    """A GeoTIFF's figures, north at the top. It comes from outside: GDAL only reads it."""
    from osgeo import gdal
    gdal.UseExceptions()
    with tempfile.NamedTemporaryFile(suffix=".tif") as f:
        f.write(data)
        f.flush()
        d = gdal.OpenEx(f.name, gdal.OF_RASTER, allowed_drivers=["GTiff"])
        return d.GetRasterBand(1).ReadAsArray().astype(np.float32)


# The Great Lakes lie above the sea: a height model gives their floor, and the depth counts from their own surface, the zero of their charts
# (IGLD 1985). A point in each finds its outline in world.npz.
GREAT = ((47.7, -87.5, 183.2), (43.5, -87.0, 176.0), (44.8, -82.3, 176.0), (42.45, -82.7, 174.4), (42.1, -81.3, 173.5), (43.6, -77.8, 74.2))
GREAT_BOX = (41, -93, 49, -75)              # there is no sea in it
# dry land below the sea, which would look like water: valleys inland, and low country behind dikes, where the outline of the land decides
VALLEYS = ((32.0, -116.8, 34.2, -114.5), (35.0, -118.3, 37.5, -115.8))
DIKES = ((50.6, 2.5, 55.6, 10.0), (51.9, -0.8, 53.6, 0.6), (44.0, 11.4, 46.0, 13.0), (28.8, -93.5, 30.8, -88.8))
CELLS, EDGE = 120, 12                       # of a mask, in a degree; and around it


@lru_cache(1)
def _outlines():
    with np.load(os.path.join(os.path.dirname(os.path.abspath(__file__)), "world.npz")) as d:
        read = {k: (d[k], d[k + "_at"]) for k in ("land", "lakes")}            # once: every d[k] unpacks it again
    return {k: [pts[a:b] for a, b in zip(at, at[1:])] for k, (pts, at) in read.items()}


def cover(rings, lat, lon, grow):
    """Where in a square of one degree outlines lie: CELLS x CELLS, north at the top. grow: so many cells wider, or narrower if below 0."""
    from PIL import Image, ImageDraw, ImageFilter
    n = CELLS + 2 * EDGE
    im = Image.new("L", (n, n))
    draw = ImageDraw.Draw(im)
    for r in rings:
        x, y = (r[:, 0] - lon) * CELLS + EDGE, (lat + 1 - r[:, 1]) * CELLS + EDGE
        if x.max() > 0 and x.min() < n and y.max() > 0 and y.min() < n:
            draw.polygon(list(zip(x.tolist(), y.tolist())), fill=1)
    if grow:
        im = im.filter((ImageFilter.MaxFilter if grow > 0 else ImageFilter.MinFilter)(2 * abs(grow) + 1))
    return np.asarray(im)[EDGE:-EDGE, EDGE:-EDGE] > 0


@lru_cache(8)
def _lake(lat, lon):
    """The outline of the lake around a point."""
    hit = [r for r in _outlines()["lakes"] if r[:, 0].min() <= lon <= r[:, 0].max() and r[:, 1].min() <= lat <= r[:, 1].max()]
    return min(hit, key=lambda r: np.ptp(r[:, 0]) * np.ptp(r[:, 1]))


def water(z, lat, lon):
    """Heights of the square of one degree at lat, lon -> heights over the water's own surface, NaN where there is dry land below the sea."""
    r, c = z.shape

    def full(m):
        return m[np.ix_(np.arange(r) * CELLS // r, np.arange(c) * CELLS // c)]
    s, w, n, e = GREAT_BOX
    if s <= lat < n and w <= lon < e:
        out = np.full(z.shape, np.nan, np.float32)
        for la, lo, level in GREAT:
            m = cover([_lake(la, lo)], lat, lon, 4)
            if m.any():
                m = full(m) & (z < level)
                out[m] = z[m] - level
        return out
    lats, lons = lat + 1 - (np.arange(r) + 0.5) / r, lon + (np.arange(c) + 0.5) / c
    for boxes, dikes in ((VALLEYS, False), (DIKES, True)):
        for s, w, n, e in boxes:
            if s < lat + 1 and n > lat and w < lon + 1 and e > lon:
                dry = ((lats > s) & (lats < n))[:, None] & ((lons > w) & (lons < e))[None, :]
                if dikes:
                    dry &= full(cover(_outlines()["land"], lat, lon, -3) & ~cover(_outlines()["lakes"], lat, lon, 1))
                z = np.where(dry, np.nan, z)
    return z


def pack(z):
    """Heights in metres -> decimetres of depth, 0 where there is land or nothing known."""
    z = np.where(np.isfinite(z) & (z < -0.05) & (z > -9000), -z * 10, 0)
    return np.minimum(np.rint(z), 65535).astype(np.uint16)


def fit(a):
    """Any size -> N x N, each point the nearest one."""
    r, c = ((np.arange(N) + 0.5) * a.shape[0] / N).astype(int), ((np.arange(N) + 0.5) * a.shape[1] / N).astype(int)
    return a[np.ix_(r, c)]


def shallowest(a, k):
    """The least depth in each square of k x k points, and which point it is. 0: no water."""
    n = a.shape[0] // k
    b = a.reshape(n, k, n, k).transpose(0, 2, 1, 3).reshape(n, n, k * k)
    b = np.where(b == 0, 65535, b)
    i = b.argmin(axis=2)
    v = np.take_along_axis(b, i[..., None], 2)[..., 0]
    return np.where(v == 65535, 0, v).astype(np.uint16), i


def one(url):
    for wait in (4, 15, 60, None):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": store.UA}), timeout=120) as r:
                d = r.read(60_000_000)
            if d[:4] not in (b"II*\0", b"MM\0*", b"II+\0"):
                raise OSError("the server sent no depths")
            return picture(d)
        except (OSError, RuntimeError):
            if wait is None:
                raise
            time.sleep(wait)


def gebco(lat, lon, rows, cols):
    """{(lat, lon): block} of a piece of GEBCO, asked for in one go."""
    import gzip
    a, c = (lat + 90) * 240, (lon + 180) * 240
    n, m = rows * 240, cols * 240
    for wait in (4, 15, 60, None):
        try:
            with urllib.request.urlopen(urllib.request.Request(_GEBCO.format(a=a, b=a + n - 1, c=c, d=c + m - 1), headers={"User-Agent": store.UA, "Accept-Encoding": "gzip"}), timeout=120) as r:
                d = r.read(80_000_000)
                d = gzip.decompress(d) if r.headers.get("Content-Encoding") == "gzip" else d
            at = d.index(b"Data:\n") + 14
            z = np.frombuffer(d, ">i4", n * m, at).reshape(n, m).astype(np.float32)[::-1]
            return {(lat + rows - 1 - i, lon + j): pack(water(z[i * 240:(i + 1) * 240, j * 240:(j + 1) * 240], lat + rows - 1 - i, lon + j)) for i in range(rows) for j in range(cols)}
        except (OSError, ValueError):
            if wait is None:
                raise
            time.sleep(wait)


def fetch(name, box, source, say=print):
    """Blocks of one degree into NAME.db -> how many have water."""
    s, w, n, e = box
    os.makedirs(FOLDER, exist_ok=True)
    d = sqlite3.connect(f"{FOLDER}/{name}.db")
    d.executescript("create table if not exists block(lat int, lon int, data blob, small blob, primary key(lat, lon)); create table if not exists meta(key text primary key, value text);")
    d.execute("insert or replace into meta values('source', ?)", (SOURCES[source][0],))
    have = set(d.execute("select lat, lon from block"))
    todo = [(la, lo) for la in range(math.floor(s), math.ceil(n)) for lo in range(math.floor(w), math.ceil(e)) if (la, lo) not in have]
    total = len(todo) + len(have)

    def get(k):
        return {k: fit(pack(water(one(SOURCES[source][1].format(s=k[0], w=k[1], n=k[0] + 1, e=k[1] + 1)), *k)))}
    if source == "gebco":                       # 4 x 6 degrees at once
        jobs, each = sorted({((la - math.floor(s)) // 4 * 4 + math.floor(s), (lo - math.floor(w)) // 6 * 6 + math.floor(w)) for la, lo in todo}), 1
        pieces = lambda k: gebco(*k, min(4, math.ceil(n) - k[0]), min(6, math.ceil(e) - k[1]))      # noqa: E731
    else:
        jobs, each, pieces = todo, 4, get
    with ThreadPoolExecutor(2) as pool:
        for i in range(0, len(jobs), each):
            for (la, lo), a in [x for got in pool.map(pieces, jobs[i:i + each]) for x in got.items()]:
                wet = bool(a.any())
                d.execute("insert or replace into block values(?, ?, ?, ?)", (la, lo, zlib.compress(a.tobytes(), 6) if wet else None, zlib.compress(shallowest(a, a.shape[0] // SMALL)[0].tobytes(), 6) if wet else None))
            d.commit()
            say(f"{d.execute('select count(*) from block').fetchone()[0]}/{total} squares of depths")
    wet = d.execute("select count(*) from block where data is not null").fetchone()[0]
    d.close()
    return wet


# ------------------------------------------------------------------ on the map
_local, _seen = threading.local(), [-99.0, []]


def files():
    now = time.monotonic()
    if now - _seen[0] > 20:
        _seen[:] = now, sorted(glob.glob(FOLDER + "/*.db"))
    return _seen[1]


@lru_cache(48)
def block(lat, lon, small):
    """The depths of a square degree in decimetres, or None when none are saved."""
    for p in files():
        had = _local.__dict__.setdefault("open", {})
        if p not in had:
            had[p] = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        r = had[p].execute(f"select {'small' if small else 'data'} from block where lat = ? and lon = ?", (lat, lon)).fetchone()
        if r:
            if not r[0]:
                return np.zeros((SMALL, SMALL), np.uint16)
            a = np.frombuffer(zlib.decompress(r[0]), np.uint16)
            return a.reshape(math.isqrt(a.size), -1)
    return None


@lru_cache(96)
def thinned(lat, lon, least):
    """[(lat, lon, metres)] of the shallowest point in each square at least that many degrees wide."""
    small = least > 1 / SMALL
    a = block(lat, lon, small)
    if a is None or not a.any():
        return np.empty((0, 3))
    n = a.shape[0]
    j = next(k for k in range(1, n + 1) if n % k == 0 and k / n >= least - 1e-9)
    v, i = shallowest(a, j)
    r, c = np.nonzero(v)
    i = i[r, c]
    return np.column_stack([lat + 1 - (r * j + i // j + 0.5) / n, lon + (c * j + i % j + 0.5) / n, v[r, c] / 10])


def has(lat, lon):
    """Is this square degree saved?"""
    return bool(files()) and block(math.floor(lat), math.floor(lon), True) is not None


def points(s, w, n, e, zoom, apart=58):
    """[(lat, lon, metres)] for a map, about that many pixels apart."""
    if not files():
        return []
    least = min(1.0, apart * 360 / 256 / 2 ** zoom)
    out = []
    for la in range(math.floor(s), math.floor(n) + 1):
        for lo in range(math.floor(w), math.floor(e) + 1):
            p = thinned(la, lo, least)
            out += p[(p[:, 0] >= s) & (p[:, 0] <= n) & (p[:, 1] >= w) & (p[:, 1] <= e)].tolist()
    return out


def near(lat, lon):
    """(least, most) depth in metres around a place, or None."""
    a = block(math.floor(lat), math.floor(lon), False) if files() else None
    if a is None:
        return None
    n = a.shape[0]
    r, c = int((math.floor(lat) + 1 - lat) * n), int((lon - math.floor(lon)) * n)
    b = a[max(0, r - 1):r + 2, max(0, c - 2):c + 3]
    b = b[b > 0]
    return (float(b.min()) / 10, float(b.max()) / 10) if b.size else None


if __name__ == "__main__":
    if len(sys.argv) != 7:
        raise SystemExit(__doc__)
    print(fetch(sys.argv[1], tuple(map(float, sys.argv[2:6])), sys.argv[6], lambda t: print(time.strftime("%H:%M:%S"), t, flush=True)), "squares with water")
