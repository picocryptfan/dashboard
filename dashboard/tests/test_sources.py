"""Where maps come from: lakes above the sea and dry land below it, a server with a gap, empty pictures, map servers of one's own, the registers
that fill the house numbers of a state, and what is said about what wasn't found. Nothing from the internet, everything in a folder of its own."""
import gzip
import io
import json
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
home = tempfile.TemporaryDirectory()
os.environ["HOME"] = home.name
import numpy as np  # noqa: E402
import pyarrow as pa  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402
from PIL import Image  # noqa: E402

import addresses_build  # noqa: E402
import addresses_fetch  # noqa: E402
import bigtiles  # noqa: E402
import packs  # noqa: E402
import regions  # noqa: E402
import soundings  # noqa: E402

packs.say = lambda *_: None


def png(im):
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


FULL, EMPTY = png(Image.effect_noise((256, 256), 60)), png(Image.new("RGBA", (256, 256)))


def test_great_lakes():
    """Lake Superior's floor is 180 m below the sea at its deepest, its surface 183 m above it."""
    z = np.full((240, 240), -180.0, np.float32)
    assert abs(np.nanmax(-soundings.water(z, 47, -88)) - 363.2) < 0.1
    z[:] = 112                                              # Lake Erie: all of its floor is above the sea
    d = -soundings.water(z, 42, -81)
    assert abs(np.nanmax(d) - 61.5) < 0.1 and np.isnan(d).any()     # and its shores are no water
    z[:] = 200
    assert np.isnan(soundings.water(z, 42, -81)).all()              # nothing above the surface is water
    z[:] = -20
    assert np.isnan(soundings.water(z, 41, -90)).all()              # inland, away from every lake


def test_dry_land_below_the_sea():
    z = np.full((240, 240), -50.0, np.float32)
    assert np.isnan(soundings.water(z, 36, -117)).all()             # Death Valley
    assert np.isfinite(soundings.water(z, 33, -119)).all()          # the sea off California
    d = np.isfinite(soundings.water(z, 52, 4))                      # Holland: the sea stays, the polders behind the dunes go
    assert d[120, 5] and not d[120, 200], d.mean()
    d = np.isfinite(soundings.water(z, 52, 5))
    assert d[48, 96] and not d[200, 20]                             # the IJsselmeer stays
    assert np.isfinite(soundings.water(z, 60, 5)).all()             # and fjords everywhere else


def test_a_gap_in_a_server():
    """Nothing at level 8, as at Kartverket: what is below is asked for all the same. Where two levels are empty, it isn't."""
    box, asked = (59.80, 10.50, 59.86, 10.60), []

    def tile(url):
        z = int(url.split("/")[-3])
        asked.append(z)
        return EMPTY if z == 8 else FULL
    old, packs.one_tile = packs.one_tile, tile
    try:
        packs.get_tiles("https://x.example/{z}/{y}/{x}", "Chart", box, 6, 11, "chart", "x", home.name + "/a.mbtiles", pace=0)
        d = sqlite3.connect(home.name + "/a.mbtiles")
        assert [z for z, in d.execute("select distinct zoom_level from tiles order by 1")] == [6, 7, 9, 10, 11]     # empty pictures aren't kept
        d.close()
        asked.clear()
        packs.one_tile = lambda u: (asked.append(int(u.split("/")[-3])), FULL if asked[-1] < 7 else EMPTY)[1]
        packs.get_tiles("https://x.example/{z}/{y}/{x}", "Chart", box, 6, 12, "chart", "x", home.name + "/b.mbtiles", pace=0)
        assert max(asked) == 8, asked
    finally:
        packs.one_tile = old


def test_addresses_of_tiles():
    assert packs.tile_url("https://{s}.x.example/{z}/{x}/{-y}.png", 3, 2, 1) == "https://a.x.example/3/2/6.png"
    assert "{z}/{x}/{y}" in regions.EMODNET                          # x first there: the other way round every picture is empty


def test_a_map_server():
    seen, old = [], bigtiles.get
    bigtiles.get = lambda url, block, pace=True: (seen.append(url), {k: Image.open(io.BytesIO(FULL)) for k in block})[1]
    os.makedirs(packs.CHARTS, exist_ok=True)
    sleep, packs.time.sleep = packs.time.sleep, lambda *_: None
    try:
        said = packs.get_url("https://maps.example.org/wms?SERVICE=WMS&REQUEST=GetMap&SRS=EPSG:3857&BBOX=1,2,3,4&WIDTH=256&HEIGHT=256&LAYERS=A", (45.4, 16.2, 45.42, 16.23))
        assert "saved" in said and seen[0].count("BBOX={bbox}") == 1 and "WIDTH={w}&HEIGHT={h}" in seen[0], seen[0]
        for url, box in (("https://maps.example.org/wms?REQUEST=GetMap&SRS=EPSG:4326&BBOX={bbox}", (1, 1, 2, 2)), ("https://maps.example.org/wms?REQUEST=GetMap&SRS=EPSG:3857&BBOX={bbox}", None),
                         ("https://maps.example.org/wms?REQUEST=GetMap&SRS=EPSG:3857&BBOX={bbox}&X={evil.y}", (1, 1, 2, 2))):
            try:
                packs.get_url(url, box)
                raise AssertionError(url)
            except ValueError:
                pass
    finally:
        bigtiles.get, packs.time.sleep = old, sleep


def test_an_empty_picture_is_no_answer():
    class Answer(io.BytesIO):
        pass
    old = packs.ask, packs.everything, packs.CHECKED
    packs.ask = lambda url, *_: Answer(EMPTY if "empty" in url else FULL)
    packs.everything = lambda: [("EMODnet", "https://empty"), ("NOAA", "https://full"), ("GeoNames", "https://empty")]
    packs.CHECKED = home.name + "/checked.json"
    try:
        r = packs.check()
    finally:
        packs.ask, packs.everything, packs.CHECKED = old
    assert not r["EMODnet"]["ok"] and r["NOAA"]["ok"] and r["GeoNames"]["ok"]


def test_registers_fill_a_state():
    """What is already there isn't taken twice, however the register writes the street; nothing outside the box; damaged lines are left out."""
    folder = home.name + "/parts"
    os.makedirs(folder)
    level = pa.list_(pa.struct([("value", pa.string())]))
    pq.write_table(pa.table({"street": ["Kalakaua Avenue"], "number": ["12"], "city": ["Honolulu"], "levels": pa.array([[{"value": "HI"}]], level), "lon": [-157.8261], "lat": [21.2771]}), folder + "/2026_a.parquet")

    def line(number, street, lat=21.2771, lon=-157.8261, city="Honolulu / Waikiki"):
        return json.dumps({"type": "Feature", "properties": {"number": number, "street": street, "city": city}, "geometry": {"type": "Point", "coordinates": [lon, lat]}})
    files = {1: [line("12", "KALAKAUA AVE"), line("14", "KALAKAUA AVE"), line("12", "KUHIO AVE"), line("3", "FAR ST", 40, -100), "{broken", line("", "NO NUMBER RD")], 2: [line("14", "Kalakaua Ave"), line("16", "Kalakaua Ave")]}
    lists = [{"source": "us/hi/honolulu", "name": "city", "count": 5, "job": 1, "updated": "2026-12-01", "output": {"output": True}}, {"source": "us/hi/maui", "name": "county", "count": 2, "job": 2, "updated": "2026-12-01", "output": {"output": True}},
             {"source": "us/hi/statewide", "name": "state", "count": 3, "job": 3, "updated": "2026-12-01", "output": {"output": False}}]

    def answer(req, timeout=0):
        u = req.full_url
        return io.BytesIO(json.dumps(lists).encode() if "/api/data" in u else gzip.compress("\n".join(files[int(u.split("/")[-2])]).encode()))
    old, addresses_fetch.urllib.request.urlopen = addresses_fetch.urllib.request.urlopen, answer
    try:
        assert [s["job"] for s in addresses_fetch.registers("HI")] == [2, 1]        # counties first, nothing without a file
        assert addresses_fetch.fill((-160.4, 18.8, -154.7, 22.3), folder, "HI") == 3
        lists[2].update(output={"output": True}, count=50)
        assert [s["job"] for s in addresses_fetch.registers("HI")] == [3]           # a fresh, complete one of the state is enough
    finally:
        addresses_fetch.urllib.request.urlopen = old
    n = addresses_build.build(home.name + "/hi.db", addresses_build.read(folder + "/*.parquet"))
    d = sqlite3.connect(home.name + "/hi.db")
    assert n == 4 and d.execute("select distinct town from street").fetchall() == [("honolulu",)] and {p for p, in d.execute("select prov from street")} == {"HI"}, (n, d.execute("select * from street").fetchall())


def test_what_wasnt_found():
    assert regions.gaps(regions.region("Maine")) == [] and regions.gaps(regions.region("Norway")) == []
    assert len(regions.gaps(regions.region("Greece"))) == 3 and len(regions.gaps(regions.region("Austria"))) == 0
    codes = {c for c, *_ in regions.COUNTRIES.values()}
    assert set(regions.LOOK) <= codes and set(regions.CHARTS) <= codes and regions.FILL <= {c for c, *_ in regions.STATES.values()}
    for name in regions.COUNTRIES:
        r = regions.region(name)
        mine = regions.LOOK.get(r["country"], [])
        assert [m[2] for m in regions.more(r)[:len(mine)]] == [x[1] for x in mine]
        assert all(len(m) == 5 and m[3].startswith("https://") for m in regions.more(r))
        assert {k for k, *_ in packs.offers(r)} >= {"streets", "addresses", "businesses", "topo", "elevation"}
    assert [regions.way(u) for u in ("https://a.example/", "https://a.example/x.zip", "https://a.example/d?f=TIFF&redirect", "https://a.example/{z}/{x}/{y}")] == ["page", "file", "file", "server"]
    for state in regions.STATES:
        assert all(o[4] or o[0] == "streets" for o in packs.offers(regions.region(state))), state       # the United States: everything can be fetched


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            f()
            print("ok ", name)
    print("sources tests: all passed")
