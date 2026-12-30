"""Satellite and aerial pictures as a base map: where they come from, which is the sharpest for a place, and the areas kept for offline use.

  satworld  the whole world, 10 m a dot: Sentinel-2 cloudless 2025 by EOX. Free for personal use with the credit shown (CC BY-NC-SA 4.0).
  and what regional.py knows: aerial pictures of single provinces, 15 to 30 cm a dot, where their licence allows keeping them.

Those are used from zoom 14 on, where the map tiles lie in these provinces (sat_areas.npz, made by tools/make_sat_mask.py).
What was looked at stays in the cache (up to CACHE_LIMIT); areas that were saved lie apart in KEEP, so that neither touches the other.
"""
import io
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

import bigtiles
import regional
from geo import dist_bearing, tile_x, tile_y
from store import READONLY, read_json, write_json

KEEP = os.environ.get("TD_SATELLITE") or os.path.expanduser("~/Maps/satellite")
AREAS = f"{KEEP}/areas.json"
CACHED = os.path.expanduser("~/.cache/gridsquare/tiles")
CACHE_LIMIT = 1.5e9
SHARP = 14                                  # from this zoom on the provinces' pictures show more than the world's
MOST = 60000                                # map tiles in one area
YEARS = 3 * 365 * 86400
AROUND = (8, 6.0), (10, 1.5)                # up to this zoom, so many degrees around an area come too: for zooming out
AT_ONCE = 3                                 # requests at a time while an area is being saved

_WMS = "service=WMS&request=GetMap&version=1.1.1&styles=&srs=EPSG:3857&format=image/jpeg&width={w}&height={h}&bbox={bbox}"
SHARPER = regional.get("SHARP", {})         # aerial pictures of single provinces, the lowest first
SOURCES = {
    "satworld": {"picture": "https://tiles.maps.eox.at/wms?layers=s2cloudless-2025_3857&" + _WMS, "maxz": 14, "size": 10e3},
    **{k: {a: v for a, v in s.items() if a not in ("end", "credit")} for k, s in SHARPER.items()},
}
for _s in SOURCES.values():
    _s.update(max_age=YEARS, keep=KEEP, ext="jpg", block=4)
CREDIT = {"satworld": "EOxCloudless https://cloudless.eox.at by EOX IT Services GmbH (Contains modified Copernicus Sentinel data 2025)", **{k: s["credit"] for k, s in SHARPER.items()}}
DETAIL = [(14, "Overview"), (16, "Good"), (17, "Sharp"), (18, "Sharpest")]


# ---------------------------------------------------------------- which picture
class _Mask:
    """The tiles of zoom 14 that touch a province, and those that lie in it with all their area."""

    def __init__(self, d, key):
        (self.x, self.y), shape = d[f"{key}_at"].tolist(), tuple(d[f"{key}_size"].tolist())
        n = shape[0] * shape[1]
        self.some, self.whole = (np.unpackbits(d[k])[:n].reshape(shape).astype(bool) for k in (key, f"{key}_whole"))

    def at(self, which, z, x, y):
        k = z - SHARP
        i, j = (y >> k) - self.y, (x >> k) - self.x
        return 0 <= i < which.shape[0] and 0 <= j < which.shape[1] and bool(which[i, j])

    def among(self, z, xs, ys):
        """For whole rows and columns of tiles at once."""
        k = z - SHARP
        i, j = (ys >> k) - self.y, (xs >> k) - self.x
        h, w = self.some.shape
        fits = ((i >= 0) & (i < h))[:, None] & ((j >= 0) & (j < w))
        return self.some[np.clip(i, 0, h - 1)][:, np.clip(j, 0, w - 1)] & fits


_masks, _loading = {}, threading.Lock()


def masks():
    with _loading:
        if SHARPER and not _masks:
            d = np.load(os.path.join(os.path.dirname(os.path.abspath(__file__)), "sat_areas.npz"))
            _masks.update({k: _Mask(d, k) for k in SHARPER})
        return _masks


def sources(z, x, y):
    """The pictures a map tile is made of, the lowest first."""
    if z < SHARP:
        return ("satworld",)
    m = masks()
    for k in reversed(m):
        if m[k].at(m[k].whole, z, x, y):
            return (k,)
    return "satworld", *(k for k in m if m[k].at(m[k].some, z, x, y))


def blank(src, picture):
    """Where a province's picture ends (255), as a grey picture: white, or patches: a few large squares of
    one colour, dark blue or green."""
    from PIL import Image, ImageFilter
    w, h = picture.size
    cells = np.asarray(picture).reshape(h // 4, 4, w // 4, 4, 3)                # 4 x 4 dots at a time: much quicker, and enough
    least, most = cells.min(axis=(1, 3)), cells.max(axis=(1, 3))
    if SHARPER[src]["end"] == "white":
        out, small, more = least.min(axis=2) > 250, 3, 5                        # small: not a white roof
    else:
        r, g, b = np.moveaxis(cells.mean(axis=(1, 3)), 2, 0)
        green, blue = (g - b >= 28) & (g >= r), (b - g >= 22) & (b - r >= 22) & (b < 80)       # water in the real photos is greyer
        out, small, more = ((most.astype(np.int16) - least).max(axis=2) <= 3) & (green | blue), 7, 11
    if not out.any():
        return Image.new("L", (w, h))
    grid = Image.fromarray((out * 255).astype(np.uint8)).filter(ImageFilter.MinFilter(small)).filter(ImageFilter.MaxFilter(more))
    return grid.resize((w, h), Image.Resampling.BILINEAR)


def finished(key, picture):
    """What is kept of a tile: a JPEG, or at the edge of a province one that is clear where its pictures end."""
    src, z, x, y = key
    picture = picture.convert("RGB")
    if src != "satworld" and not masks()[src].at(masks()[src].whole, z, x, y):
        end = blank(src, picture)
        if end.getbbox():
            out = io.BytesIO()
            picture.putalpha(end.point(lambda v: 255 - v))
            picture.save(out, "PNG")
            return out.getvalue()
    return bigtiles.jpeg(picture, 82)


def credit(z, bounds):
    """Whose pictures are on the screen: their owners ask for it to be said on the map."""
    s, w, n, e = bounds
    seen = set()
    k = min(z, SHARP)
    x0, x1, y0, y1 = tile_x(w, k), tile_x(e, k), tile_y(n, k), tile_y(s, k)
    if z < SHARP or (x1 - x0 + 1) * (y1 - y0 + 1) > 400:
        seen.add("satworld")
    else:
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                seen.update(sources(SHARP, x, y))
    return "  ·  ".join(CREDIT[k] for k in SOURCES if k in seen)


# ---------------------------------------------------------------- areas to keep
def metres(z, lat):
    """How much of the ground one dot of the picture shows."""
    return 156543.03 * math.cos(math.radians(lat)) / 2 ** z


def _ranges(box, z):
    s, w, n, e = box
    return np.arange(tile_x(w, z), tile_x(e, z) + 1), np.arange(tile_y(n, z), tile_y(s, z) + 1)


def _parts(box, detail):
    """(source, zoom, columns, rows, which of them or None for all)"""
    for z in range(4, min(detail, SOURCES["satworld"]["maxz"]) + 1):
        more = next((d for most, d in AROUND if z <= most), 0)
        s, w, n, e = box
        yield "satworld", z, *_ranges((max(-84, s - more), max(-179.9, w - 1.5 * more), min(84, n + more), min(179.9, e + 1.5 * more)), z), None
    for z in range(SHARP, detail + 1):
        xs, ys = _ranges(box, z)
        for src, m in masks().items():
            which = m.among(z, xs, ys) if len(xs) * len(ys) < 4e6 else np.ones((1, 1), bool)
            if which.any():
                yield src, z, xs, ys, which


def tiles(box, detail):
    """All map tiles (source, z, x, y) of an area, the coarse ones first."""
    out = []
    for src, z, xs, ys, which in _parts(box, detail):
        if which is None:
            out += [(src, z, x, y) for y in ys.tolist() for x in xs.tolist()]
        else:
            i, j = np.nonzero(which)
            out += [(src, z, x, y) for x, y in zip(xs[j].tolist(), ys[i].tolist())]
    return out


def amount(box, detail):
    """(number of map tiles, bytes about, whether there are sharp pictures for it)"""
    n = size = 0
    sharp = False
    for src, z, xs, ys, which in _parts(box, detail):
        some = len(xs) * len(ys) if which is None or which.shape == (1, 1) else int(which.sum())
        n, size, sharp = n + some, size + some * SOURCES[src]["size"], sharp or src != "satworld"
    return n, size, sharp


def is_sharp(box):
    return any(m.among(SHARP, *_ranges(box, SHARP)).any() for m in masks().values())


def extent(box):
    """Its width and height in km."""
    s, w, n, e = box
    lat = (s + n) / 2
    return dist_bearing(lat, w, lat, e)[0], dist_bearing(s, w, n, w)[0]


def path(src, z, x, y):
    return f"{KEEP}/{src}/{z}/{x}/{y}.jpg"


class Areas:
    """The saved areas, and the one download that fills them, one after the other."""

    def __init__(self, changed=lambda: None, online=lambda: True):
        self.changed, self.online = changed, online     # changed: called from the download's thread
        self.lock = threading.RLock()
        self.list = read_json(AREAS, [])
        self.thread = None
        self.now = None                     # the area that is being filled
        self.trouble = ""

    def write(self):
        with self.lock:
            write_json(AREAS, self.list)

    def add(self, name, box, detail):
        n, _, _ = amount(box, detail)
        a = {"id": max([int(time.time()), *(b["id"] + 1 for b in self.list)]), "name": name, "box": [round(v, 6) for v in box], "z": detail, "n": n, "have": 0, "bytes": 0, "on": True}
        with self.lock:
            self.list.insert(0, a)
            self.write()
        self.go()
        return a

    def pause(self, a, on):
        """on: carry on with it."""
        with self.lock:
            a["on"] = on
            self.write()
        if on:
            self.go()
        self.changed()

    def go(self):
        """Carry on with the areas that aren't finished."""
        with self.lock:
            if self.thread or not any(self.waiting(a) for a in self.list):
                return
            self.trouble = ""
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()

    @staticmethod
    def waiting(a):
        return a["on"] and a["have"] < a["n"]

    def remove(self, a, wait=False):
        """Delete an area, but not what another one needs too."""
        with self.lock:
            if a not in self.list:
                return
            self.list.remove(a)
            a["on"] = False
            self.write()

        def work():
            while self.now is a:            # its last pictures are still on their way
                time.sleep(0.1)
            others = set()
            for b in list(self.list):
                if b["box"][0] <= a["box"][2] and a["box"][0] <= b["box"][2] and b["box"][1] <= a["box"][3] and a["box"][1] <= b["box"][3]:
                    others.update(tiles(b["box"], b["z"]))
            folders = set()
            for k in tiles(a["box"], a["z"]):
                if k not in others:
                    try:
                        os.unlink(path(*k))
                    except OSError:
                        pass
                    folders.add(os.path.dirname(path(*k)))
            for f in folders:
                try:
                    os.rmdir(f)
                except OSError:
                    pass
            self.changed()
        t = threading.Thread(target=work, daemon=True)
        t.start()
        if wait:
            t.join()

    # ---------------- the download
    def _run(self):
        try:
            while True:
                with self.lock:
                    a = next((a for a in reversed(self.list) if self.waiting(a)), None)     # the one asked for first
                    self.now = a
                    if not a:
                        self.thread = None              # in the same step: an area that is added right now starts a new one
                        break
                if not self._fill(a):
                    break
        finally:
            with self.lock:
                if self.thread is threading.current_thread():
                    self.thread, self.now = None, None
            self.changed()

    def _fill(self, a):
        """Fetch what an area still needs. True: go on with the next one."""
        by_source = {}
        for k in tiles(a["box"], a["z"]):
            by_source.setdefault(k[0], []).append(k)
        parts = [[(src, *k) for k in part] for src, keys in by_source.items() for part in bigtiles.blocks([k[1:] for k in keys], 8)]
        gone = []                                       # the server's last words, once it was asked often enough
        have = size = 0
        said = written = time.time()
        with ThreadPoolExecutor(AT_ONCE) as pool:
            for part, got in zip(parts, pool.map(lambda p: self._part(a, p, gone), parts)):
                if got is None:                         # stopped
                    continue
                have, size, now = have + len(part), size + got, time.time()
                a["have"], a["bytes"] = have, size
                if now - said > 1:
                    said = now
                    self.changed()
                if now - written > 20:
                    written = now
                    self.write()
        if gone:
            a["on"] = False
            self.trouble = f"The picture server isn't answering ({gone[0][:60]}). Press Continue later."
        elif a["on"]:
            a["n"], a["done"] = have, int(time.time())
        self.write()
        self.changed()
        return not gone

    def _part(self, a, part, gone):
        """One block of tiles: its size on the disk, or None if the download was stopped."""
        size, todo, tries = 0, [], 0
        for k in part:
            try:
                size += os.path.getsize(path(*k))
            except OSError:
                todo.append(k)
        while todo:
            if gone or not a["on"]:
                return None
            if not self.online():
                self.trouble = "Waiting for internet"
                self.changed()
                time.sleep(5)
                continue
            try:
                size += self._get(part[0][0], todo)
                self.trouble = ""
                time.sleep(0.3)                         # never in a hurry
                break
            except OSError as e:
                tries += 1
                if tries > 6:
                    gone.append(str(e))
                    return None
                self.trouble = "The picture server isn't answering, trying again"
                self.changed()
                time.sleep(min(60, 4 * 2 ** tries))
        return size

    @staticmethod
    def _get(src, keys):
        """Fetch the tiles of one block and keep them. Returns their size."""
        size = 0
        for k, picture in bigtiles.get(SOURCES[src]["picture"], [k[1:] for k in keys], timeout=90, pace=False).items():
            data = finished((src, *k), picture)
            p = path(src, *k)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = f"{p}.{os.getpid()}.tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, p)
            size += len(data)
        return size


def prune(limit=CACHE_LIMIT):
    """What was only looked at: drop the oldest pictures above the limit."""
    if READONLY:
        return
    files = []
    for src in SOURCES:
        for folder, _, names in os.walk(f"{CACHED}/{src}"):
            for n in names:
                try:
                    st = os.stat(f"{folder}/{n}")
                    files.append((st.st_mtime, st.st_size, f"{folder}/{n}"))
                except OSError:
                    pass
    total = sum(f[1] for f in files)
    for _, size, p in sorted(files):
        if total <= limit:
            break
        try:
            os.unlink(p)
            total -= size
        except OSError:
            pass
