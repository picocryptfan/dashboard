"""What the key on the map says about the maps of a region (mapstate.py), and what is asked for when one picks some of them (mapareas.py, cm_here.py)."""
import os
import sqlite3
import sys
import tempfile
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]
HOME = tempfile.mkdtemp()
os.environ["HOME"] = HOME
os.environ["TD_TOUR"] = HOME
from PIL import Image  # noqa: E402

import mapareas  # noqa: E402
import mapstate  # noqa: E402
import packs  # noqa: E402
import page_downloads  # noqa: E402
import regions  # noqa: E402
import run_tests  # noqa: E402
import store  # noqa: E402
from geo import tile_x, tile_y  # noqa: E402

store.READONLY = False                          # everything goes to the folder made above
VIEW = (49.1, -124.4, 49.9, -123.1)             # Vancouver: one square, 49 to 50 and -124.5 to -123
SQUARE = (49.0, -124.5, 50.0, -123.0)


def state(name, view=None):
    return {r["kind"]: r for r in mapstate.rows(name, view)}


def clean():
    for f in (mapareas.FILE, packs.QUEUE):
        if os.path.exists(f):
            os.remove(f)


def quiet(do):
    """The services aren't asked, they are only noted."""
    told, old = [], mapstate.subprocess.run
    mapstate.subprocess.run = lambda a, **_k: told.append(a) or types.SimpleNamespace(stdout="inactive\n" * 3)
    try:
        return do(told)
    finally:
        mapstate.subprocess.run = old


def test_nothing_yet():
    clean()
    rows = quiet(lambda _t: mapstate.rows("British Columbia", VIEW))
    assert {r["state"] for r in rows} == {"missing"} and {r["kind"] for r in rows if r["area"]} == set(mapstate.SERVICE)
    assert mapstate.words(rows, "street") == mapstate.words(rows, "marine") == "No maps saved yet"
    assert next(r["size"] for r in rows if r["kind"] == "topo") == 12 * mapstate.SHEET                      # as if every sheet of the square were there
    assert not any(r["area"] for r in quiet(lambda _t: mapstate.rows("California", VIEW)))


def test_squares():
    assert mapareas.squares(VIEW) == [SQUARE]
    many = mapareas.squares((48.2, -125.0, 49.9, -122.0))
    assert len(many) == 6 and all(mapareas.in_any(la, lo, many) for la in (48.2, 49.9) for lo in (-124.9, -122.1))
    assert len(mapareas.squares((49.2, -123.4, 49.3, -123.1))) == 1 and mapareas.squares((49.4, -123.8, 49.6, -122.6))[0] == SQUARE, "the middle one comes first"


def test_picked_kinds():
    """An area gets the kinds that were picked; more can come later, and none is lost."""
    clean()
    mapareas.add([SQUARE], ["topo"])
    assert mapareas.added("topo") == [SQUARE] and not mapareas.added("charts") and not mapareas.added()
    mapareas.add([SQUARE], ["charts"])
    assert mapareas.added("charts") == mapareas.added("topo") == [SQUARE] and not mapareas.added("elevation") and not mapareas.added()
    mapareas.add([SQUARE], ["elevation"])
    assert mapareas.added() == [SQUARE] and len(mapareas.read_json(mapareas.FILE, {})["areas"]) == 1
    mapareas.write_json(mapareas.FILE, {"areas": [[*SQUARE, 1]]})               # as they were kept until December 2026: all kinds
    assert mapareas.added() == mapareas.added("charts") == [SQUARE]
    mapareas.add([SQUARE], ["topo"])
    assert mapareas.added() == [SQUARE]
    clean()


def test_sheets():
    """Sheets by the square: what isn't a sheet (the sea) doesn't count as missing once the list is known."""
    clean()
    os.makedirs(page_downloads.TOPO, exist_ok=True)
    path = f"{page_downloads.TOPO}/sheets-50k.mbtiles"
    db = sqlite3.connect(path)
    db.executescript("CREATE TABLE sheets (name TEXT, done INTEGER); CREATE TABLE plan (name TEXT, w REAL, s REAL, e REAL, n REAL);")
    for i in range(8):
        db.execute("INSERT INTO plan VALUES (?,?,?,?,?)", (f"s{i}", -124.5 + 0.5 * (i % 3), 49 + 0.25 * (i // 3), -124.0 + 0.5 * (i % 3), 49.25 + 0.25 * (i // 3)))
        if i < 6:
            db.execute("INSERT INTO sheets VALUES (?, 2)", (f"s{i}",))
    db.commit()
    try:
        assert abs(quiet(lambda _t: state("British Columbia", VIEW))["topo"]["share"] - 6 / 12) < 1e-9
        mapareas.add([SQUARE], ["topo"])
        topo = quiet(lambda _t: state("British Columbia", VIEW))["topo"]
        assert topo["state"] == "part" and abs(topo["share"] - 6 / 8) < 1e-9 and topo["size"] == 2 * mapstate.SHEET
        db.executemany("INSERT INTO sheets VALUES (?, 1)", [("s6",), ("s7",)])
        db.commit()
        assert quiet(lambda _t: state("British Columbia", VIEW))["topo"]["state"] == "saved"
        whole = quiet(lambda _t: state("British Columbia"))["topo"]
        assert whole["state"] == "missing" and whole["size"] > 8e9, whole                                       # 8 of 1652
    finally:
        db.close()
        os.remove(path)
        clean()


def test_charts():
    """Where a chart picture is empty there is no chart, and nothing is missing closer in."""
    z, box = mapstate.chart_fetch.FOLLOW_FROM, (49.2, -123.4, 49.3, -123.1)
    path, was = mapstate.feeds.TileFetcher(lambda _k: None).path, mapstate.chart_fetch.something
    tiles = [(x, y) for x in range(tile_x(box[1], z), tile_x(box[3], z) + 1) for y in range(tile_y(box[2], z), tile_y(box[0], z) + 1)]
    assert mapstate.charts([box]) == (0, 4 * len(tiles)) and mapstate.charts([box], z) == (0, len(tiles))
    try:
        for x, y in tiles:
            p = path("chs", z, x, y)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            Image.new("RGBA", (8, 8)).save(p)
        assert mapstate.charts([box]) is None and mapstate.charts([box], z) == (len(tiles), 0)
        mapstate.chart_fetch.something = lambda p, _s: p == path("chs", z, *tiles[0])
        assert mapstate.charts([box]) == (0, 4)
    finally:
        mapstate.chart_fetch.something = was


def test_words():
    row = lambda k, s, share=0.0: {"kind": k, "state": s, "share": share}        # noqa: E731
    all_ = [row("streets", "saved", 1), row("businesses", "saved", 1), row("addresses", "missing"), row("charts", "coming", 0.42), row("depths", "waiting"), row("topo", "part", 0.37), row("elevation", "part", 0.95), row("land", "saved", 1)]
    assert mapstate.words(all_, "street") == "House numbers missing · Streets, businesses saved"
    assert mapstate.words(all_, "marine") == "Charts 42 %, depths coming"
    assert mapstate.words(all_, "topo") == "Topo 37 %, elevation 95 % · Trails saved"
    assert mapstate.words(all_, "satellite") == "Topo 37 % · Streets saved"
    assert mapstate.words([row("streets", "saved", 1)], "street") == "Maps saved" and mapstate.words([row("charts", "none")], "marine") == "No charts here"


def test_progress():
    assert mapstate.progress("Topo sheets: 1,250/5,000 saved") == 0.25 and mapstate.progress("Waiting") is None and mapstate.progress(None) is None and mapstate.progress("3/0") is None


def test_get():
    """Only what the map shows goes to the programs that work by area; the rest is asked for whole."""
    clean()
    jobs, was = [], packs.add
    packs.add = lambda *j: jobs.extend(j)
    try:
        def go(told):
            assert mapstate.get("British Columbia", ["addresses", "topo", "charts"], VIEW) == "Added to the downloads"
            assert [a for a in told if "restart" in a] == [["systemctl", "--user", "restart", "--no-block", "topo-sheets.service", "chart-fetch.service"]], told
        quiet(go)
        assert jobs == [["get", "British Columbia", "addresses"]] and mapareas.added("topo") == [SQUARE] == mapareas.added("charts") and not mapareas.added("elevation")
        jobs.clear()
        quiet(lambda _t: mapstate.get("British Columbia", ["topo"]))
        quiet(lambda _t: mapstate.get("California", ["topo"], VIEW))
        assert jobs == [["get", "British Columbia", "topo"], ["get", "California", "topo"]]
        room, mapstate.shutil.disk_usage = mapstate.shutil.disk_usage, lambda _p: types.SimpleNamespace(free=1e9)
        try:
            assert "no room" in quiet(lambda _t: mapstate.get("British Columbia", ["elevation"], VIEW)) and not mapareas.added("elevation")
        finally:
            mapstate.shutil.disk_usage = room
    finally:
        packs.add = was
        clean()


def test_queue():
    clean()
    store.write_json(packs.QUEUE, [["get", "California", "topo"], ["get", "California", "depths"]])
    store.write_status(packs.STATUS, "California, topographic map: 300/1,200")
    try:
        now = quiet(lambda _t: state("California"))
        assert (now["topo"]["state"], now["topo"]["share"], now["depths"]["state"], now["charts"]["state"]) == ("coming", 0.25, "waiting", "missing")
    finally:
        clean()


def test_every_region():
    """No region of the list breaks it."""
    for g in regions.groups().values():
        for name in list(g)[::9]:
            rows = quiet(lambda _t, name=name: mapstate.rows(name))
            assert rows and all(set(r) == {"kind", "share", "state", "size", "can", "about", "area"} for r in rows) and mapstate.words(rows, "street"), name


if __name__ == "__main__":
    run_tests.run_all(globals(), "maps of a region")
