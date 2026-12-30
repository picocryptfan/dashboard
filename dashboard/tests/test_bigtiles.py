"""Checks cutting tiles out of one big picture, against a small map server on this computer that paints every pixel
with its own place on the map. Run: python3 tests/test_bigtiles.py"""
import io
import json
import os
import sys
import tempfile
import threading
import time
import types
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("TD_TOUR", tempfile.mkdtemp())        # store.READONLY: save no settings
import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
import bigtiles  # noqa: E402
import chart_fetch  # noqa: E402
import feeds  # noqa: E402
import govpace  # noqa: E402
import marine  # noqa: E402
from geo import tile_x, tile_y  # noqa: E402
try:
    import topo_fetch
except ImportError:         # only there for one region
    topo_fetch = None
from run_tests import run_all  # noqa: E402

HALF = 20037508.342789244
asked = []                      # (width, height) of every picture asked for
trouble = [lambda w, h: None]   # may return a wrong answer to send instead


def paint(px, py, few):
    """The colours of the map at these pixels (counted from the top left of the world)."""
    a = np.zeros((len(py), len(px), 4), np.uint8)
    a[..., 0] = (px % 256 // 32 * 32 if few else px % 256)[None, :]
    a[..., 1] = (py % 256 // 32 * 32 if few else py % 256)[:, None]
    a[..., 2] = (px // 256 + 3 * (py // 256)[:, None]) % 256
    a[..., 3] = 255
    a[:16, :, 3] = 0 if few else 128
    return a


class Server(BaseHTTPRequestHandler):
    def do_GET(self):
        q = {k.upper(): v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        w, h = int(q["WIDTH"]), int(q["HEIGHT"])
        asked.append((w, h))
        x0, y0, x1, y1 = map(float, q["BBOX"].split(","))
        step = (x1 - x0) / w
        assert abs((y1 - y0) / h - step) < 1e-6 * step
        few = q["LAYERS"] == "few"
        im = Image.fromarray(paint(round((x0 + HALF) / step) + np.arange(w), round((HALF - y1) / step) + np.arange(h), few))
        out = io.BytesIO()
        im.save(out, "PNG")
        data = trouble[0](w, h)
        data = out.getvalue() if data is None else data(out.getvalue())
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
threading.Thread(target=server.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{server.server_port}/wms"
govpace.FILE, govpace.GAP = tempfile.mkdtemp() + "/pace.json", 0.0
govpace.FASTEST = 0.0
feeds.CACHE = tempfile.mkdtemp()
feeds.CHS_WMS = URL
feeds.TILE_SOURCES["test"] = {"wms": "few", "wms_url": URL, "max_age": 86400, "maxz": 17}
feeds.TILE_SOURCES["chs"] = {"wms": "many", "wms_url": URL, "max_age": 86400, "maxz": 17}
feeds.Online.ok = classmethod(lambda cls: True)


def start(answer=lambda w, h: None):
    asked.clear()
    trouble[0] = answer


def is_tile(png, z, x, y, few):
    """Is this exactly the map at tile z/x/y? (The clear strip at the top of a picture isn't part of the map.)"""
    a = np.asarray(Image.open(io.BytesIO(png)).convert("RGBA"))
    want = paint(x * 256 + np.arange(256), y * 256 + np.arange(256), few)
    return a.shape == want.shape and np.array_equal(a[..., :3][a[..., 3] == 255], want[..., :3][a[..., 3] == 255]) \
        and (a[..., 3] == 255).mean() > 0.9


def test_every_tile_is_in_its_place():
    keys = [(12, 1322 + i, 1450 + j) for i in range(5) for j in range(3)]
    for few in (True, False):
        start()
        url = feeds.WMS.format(server=URL, layers="few" if few else "many")
        tiles = bigtiles.get(url, keys)
        assert asked == [(5 * 256, 3 * 256)] and list(tiles) == keys
        for k, im in tiles.items():
            data = bigtiles.png(im)
            assert is_tile(data, *k, few), k
            again = Image.open(io.BytesIO(data))
            assert again.mode == ("P" if few else "RGBA")
            assert np.array_equal(np.asarray(again.convert("RGBA")), np.asarray(im)), k         # nothing lost
    assert Image.open(io.BytesIO(bigtiles.jpeg(im))).size == (256, 256)


def test_blocks():
    keys = [(9, x, y) for x in range(6, 18) for y in range(8, 10)] + [(10, 16, 16)]
    parts = bigtiles.blocks(keys, 8)
    assert [len(p) for p in parts] == [4, 16, 4, 1] and sorted(k for p in parts for k in p) == sorted(keys)


def test_wrong_answers():
    keys = [(10, 330, 360), (10, 331, 360)]
    small = io.BytesIO()
    Image.new("RGB", (256, 256)).save(small, "PNG")
    for bad in (lambda d: d[:len(d) // 2], lambda d: b"<ServiceException>busy</ServiceException>",
                lambda d: small.getvalue(), lambda d: b""):
        start(lambda w, h, bad=bad: bad)
        try:
            bigtiles.get(feeds.WMS.format(server=URL, layers="many"), keys)
        except OSError:
            continue
        raise AssertionError("a wrong answer was accepted")


def test_the_screen_is_one_request():
    start()
    got = []
    f = feeds.TileFetcher(got.append)
    keys = [("test", 11, 640 + i, 720 + j) for i in range(8) for j in range(6)]
    for k in keys:
        assert f.get(*k) is None
    end = time.time() + 20
    while len(got) < len(keys) and time.time() < end:
        time.sleep(0.02)
    assert sorted(got) == sorted(keys) and not f.pending and not f.wanted, (len(got), f.pending)
    assert asked == [(2048, 1536)], asked
    assert all(is_tile(f.get(*k), *k[1:], True) for k in keys)
    while not f.q.empty() and time.time() < end:
        time.sleep(0.02)
    time.sleep(0.3)
    assert len(asked) == 1 and not f.pending, asked         # what was left in the queue isn't fetched again


def test_save_this_area():
    start()
    f = feeds.TileFetcher(lambda k: None)
    keys, seen = [(13, 100 + i, 200 + j) for i in range(20) for j in range(20)], []
    f.prefetch("chs", keys, lambda done, total, finished=False: seen.append((done, total, finished)))
    end = time.time() + 40
    while not (seen and seen[-1][2]) and time.time() < end:
        time.sleep(0.05)
    assert seen[-1] == (400, 400, True) and len(asked) == 9 and not f.pending, (seen[-1:], len(asked))
    assert all(is_tile(f.saved("chs", *k), *k, False) for k in keys)


def test_chart_download_makes_smaller_pictures_when_one_fails():
    keys = [(12, 1328 + i, 1456 + j) for i in range(8) for j in range(8)] + [(12, 1400, 1448)]
    start(lambda w, h: (lambda d: b"too much") if w * h > 32 * 256 * 256 else None)
    old = chart_fetch.plan_area, chart_fetch.status, chart_fetch.time
    said = []
    chart_fetch.plan_area, chart_fetch.status = lambda *a: keys, said.append
    chart_fetch.time = type("T", (), {"sleep": staticmethod(lambda s: None), "time": staticmethod(time.time)})
    try:
        chart_fetch.fetch_area(0, 0, 0, 0, 12, 12)
    finally:
        chart_fetch.plan_area, chart_fetch.status, chart_fetch.time = old
    f = feeds.TileFetcher(lambda k: None)
    assert "65/65 saved" in said[-1], said
    assert all(is_tile(f.saved("chs", *k), *k, False) for k in keys) and len(asked) < 10, asked


def test_chart_download_waits_when_shut_out():
    keys = [(12, 1500 + i, 1448) for i in range(3)]
    old = chart_fetch.plan_area, chart_fetch.status, feeds.CHS_WMS, feeds.TILE_SOURCES["chs"], govpace.shut_out
    said, shut = [], []

    def shut_out():                             # the gate opens again after the second time
        shut.append(1)
        if len(shut) == 2:
            feeds.CHS_WMS, feeds.TILE_SOURCES["chs"] = URL, old[3]
        return time.time() + 960
    start()
    nobody = "http://127.0.0.1:9/wms"
    feeds.CHS_WMS, feeds.TILE_SOURCES["chs"] = nobody, dict(old[3], wms_url=nobody)
    chart_fetch.plan_area, chart_fetch.status, govpace.shut_out = lambda *a: keys, said.append, shut_out
    try:
        chart_fetch.fetch_area(0, 0, 0, 0, 12, 12, label="Lake")
    finally:
        chart_fetch.plan_area, chart_fetch.status, feeds.CHS_WMS, feeds.TILE_SOURCES["chs"], govpace.shut_out = old
    assert len(shut) == 2 and "not responding; trying again at" in said[1] and "3/3 saved" in said[-1], said
    assert asked == [(768, 256)]


def test_depths_for_a_route():
    """One picture for all of it, asked for with limits of its own; nothing twice, and nothing at all from a server that is closed."""
    a, b, old = (43.62, -79.40), (43.60, -79.20), feeds.TILE_SOURCES["chsdepth"]
    feeds.TILE_SOURCES["chsdepth"] = dict(old, wms_url=URL)
    f = feeds.TileFetcher(lambda k: None)
    try:
        start()
        assert "ShallowContour" in urllib.parse.unquote(old["more"]) and "{" not in old["more"]
        assert marine.get_depths(f, a, b) and len(asked) == 1 and max(asked[0]) <= 4096, asked
        s, w, n, e = marine._box(a, b)
        z = 13
        assert all(f.saved("chsdepth", z, x, y) for x in range(tile_x(w, z), tile_x(e, z) + 1) for y in range(tile_y(n, z), tile_y(s, z) + 1))
        assert not marine.get_depths(f, a, b) and not marine.get_depths_along(f, [a, b]) and len(asked) == 1
        far = [(43.62, -79.40), (43.4, -78.2), (43.6, -77.0)]           # too long for one picture: rough for all of it, in detail along the way
        assert marine.get_depths(f, far[0], far[-1]) and len(asked) == 2
        assert marine.get_depths_along(f, far) and 4 < len(asked) <= 12 and not marine.get_depths_along(f, far), asked
        assert all(f.saved("chsdepth", 13, tile_x(o, 13), tile_y(t, 13)) for t, o in far) and not f.saved("chsdepth", 13, tile_x(-78.2, 13), tile_y(43.6, 13))
        start()
        with open(govpace.FILE, "w") as g:
            json.dump({"gap": 0, "next": 0, "closed": time.time() + 60, "changed": 0}, g)
        assert govpace.closed() and not marine.get_depths(f, (45, -80.9), (45.1, -80.7)) and not asked
        start(lambda w, h: lambda d: b"no")
        os.remove(govpace.FILE)
        assert not govpace.closed() and not marine.get_depths(f, (45, -80.9), (45.1, -80.7)) and len(asked) == 1
    finally:
        feeds.TILE_SOURCES["chsdepth"] = old


def test_depths_in_advance():
    """Every zoom where there is a chart, the closest one only at the shallows."""
    old, painted = (chart_fetch.status, feeds.TILE_SOURCES["chsdepth"]), (12, tile_x(-80.5, 12), tile_y(44.5, 12))
    s, w, n, e = 44.48, -80.55, 44.55, -80.45
    f, got = feeds.TileFetcher(lambda k: None), []
    for z in range(9, 13):
        for k in {(z, tile_x(x, z), tile_y(y, z)) for x in (w, -80.5, e) for y in (s, 44.5, n)}:
            f._keep(("chs", *k), b"x", {})
    real, chart_fetch.status = chart_fetch.fetch_tiles, lambda t: None
    chart_fetch.fetch_tiles = lambda keys, label="", src="chs": got.append((src, keys))
    for k, colour in ((painted, (158, 206, 252, 255)), ((12, painted[1] + 1, painted[2]), (221, 241, 238, 255)), ((12, painted[1] - 1, painted[2]), (0, 0, 0, 0))):
        f._keep(("chsdepth", *k), bigtiles.png(Image.new("RGBA", (256, 256), colour)), {})
    try:
        chart_fetch.fetch_depths(s, w, n, e, "Lake")
    finally:
        chart_fetch.fetch_tiles, chart_fetch.status = real, old[0]
    assert [keys[0][0] for _, keys in got] == [9, 10, 11, 12, 13] and {src for src, _ in got} == {"chsdepth"}
    assert sorted(got[-1][1]) == sorted((13, 2 * painted[1] + i, 2 * painted[2] + j) for i in (0, 1) for j in (0, 1)), got[-1]


def test_topo_tiles():
    if not topo_fetch:
        return
    start()
    topo_fetch.WMS = topo_fetch.WMS.replace("https://maps.geogratis.gc.ca/wms/toporama_en", URL)
    part = [(13, 2640 + i, 2890 + j) for i in range(4) for j in range(4)]
    same, tiles = topo_fetch.fetch(part)
    assert same == part and list(tiles) == part and asked == [(1024, 1024)]
    for (z, x, y), (data, one_colour) in tiles.items():
        a = np.asarray(Image.open(io.BytesIO(data)).convert("RGB"), int)
        want = paint(x * 256 + np.arange(256), y * 256 + np.arange(256), False)[..., :3].astype(int)
        assert abs(a - want)[20:].mean() < 6 and not one_colour
    assert topo_fetch.flat(Image.new("RGB", (256, 256), "#bfe6ff"))
    start(lambda w, h: lambda d: b"no")
    assert topo_fetch.fetch(part) == (part, None)


def test_overview_from_the_sheets():
    import topo_sheets as t
    db = t.open_db(tempfile.mkdtemp() + "/s.mbtiles")
    x, y = t.tile_x(-79.55, 13) // 2 * 2, t.tile_y(43.7, 13) // 2 * 2
    colours = {(0, 0): (200, 30, 30), (1, 0): (30, 200, 30), (0, 1): (30, 30, 200)}         # the fourth isn't there yet
    for (i, j), c in colours.items():
        db.execute("INSERT INTO tiles VALUES (13,?,?,?)", (x + i, 8191 - y - j, t.jpeg(np.full((256, 256, 3), c, np.uint8))))
    west, north = (x + .01) / 8192 * 360 - 180, 43.7
    t.shrink(db, (west, north - 0.02, west + 0.06, north + 0.02))

    def at(z, px, py):
        r = db.execute("SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?",
                       (z, x >> (13 - z), (1 << z) - 1 - (y >> (13 - z)))).fetchone()
        return np.asarray(Image.open(io.BytesIO(r[0])).convert("RGB"), int)[py, px]
    for (i, j), c in colours.items():
        assert abs(at(12, 64 + 128 * i, 64 + 128 * j) - c).max() < 12, (i, j)
    assert at(12, 192, 192).min() > 240
    size = 256 >> 4                             # the z12 tile within the z8 one
    px, py = (x // 2 % 16) * size + size // 4, (y // 2 % 16) * size + size // 4
    assert abs(at(8, px, py) - colours[0, 0]).max() < 45, at(8, px, py)


def test_sheets_go_on_after_a_bad_file():
    import topo_sheets as t
    folder, asked = tempfile.mkdtemp(), []
    db = t.open_db(folder + "/s.mbtiles")
    names = {n: (n, -79.75 + i, 43.4, -79.25 + i, 43.65) for i, n in enumerate(("good_1", "broken", "once_1", "good_2"))}

    def download(url, timeout=60):
        asked.append(url)
        if url == t.INDEX:
            return b""
        return b"<html>busy</html>" if url == "broken" or asked.count("once_1") == 1 and url == "once_1" else b"ok"

    def picture(data):
        if data != b"ok":
            raise zipfile.BadZipFile("File is not a zip file")
        return data
    said = []
    saved = {k: getattr(t, k) for k in ("download", "read_index", "open_db", "picture", "cut", "shrink", "status", "time")}
    for k, v in {"download": download, "read_index": lambda d: names, "open_db": lambda: db, "picture": picture,
                 "cut": lambda *a: None, "shrink": lambda *a: None, "status": said.append,
                 "time": types.SimpleNamespace(sleep=lambda s: None, monotonic=lambda: 0)}.items():
        setattr(t, k, v)
    try:
        t.main()
    finally:
        for k, v in saved.items():
            setattr(t, k, v)
    assert {r[0] for r in db.execute("SELECT name FROM sheets")} == {"good_1", "once_1", "good_2"}
    assert asked.count("broken") == 2 and asked.count("once_1") == 2 and asked.count("good_1") == 1, asked
    assert said[-1] == "Done: 3/4 topo sheets saved, 1 not available", said[-1]


def test_a_file_cut_off_halfway():
    import topo_sheets as t

    class Half(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "1000")
            self.end_headers()
            self.wfile.write(b"x" * (400 if self.path == "/half" else 1000))

        def log_message(self, *a):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Half)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    site = f"http://127.0.0.1:{server.server_port}"
    assert len(t.download(site + "/whole")) == 1000
    try:
        t.download(site + "/half")
    except OSError:
        return
    finally:
        server.shutdown()
    raise AssertionError("half a file looked complete")


if __name__ == "__main__":
    run_all(globals(), "big pictures")
