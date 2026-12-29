"""Files from an address of one's own become what the dashboard can use, the address files of several regions are searched together,
and bad files are refused in words. Everything in a folder of its own; nothing from the internet."""
import gzip
import hashlib
import http.server
import io
import json
import lzma
import os
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.parse
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
home = tempfile.TemporaryDirectory()
os.environ["HOME"] = home.name
import houses  # noqa: E402
import nav  # noqa: E402
import packs  # noqa: E402
import regions  # noqa: E402
import soundings  # noqa: E402

W = home.name + "/www"
os.makedirs(W)
bad = 0


def ok(what, right):
    global bad
    bad += not right
    if not right:
        print("WRONG:", what)


def put(name, data):
    with open(f"{W}/{name}", "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode())


from PIL import Image  # noqa: E402
b = io.BytesIO()
Image.effect_noise((256, 256), 60).save(b, "PNG")
PNG = b.getvalue()
d = sqlite3.connect(W + "/map.mbtiles")
d.executescript("create table metadata(name text, value text); create table tiles(zoom_level int, tile_column int, tile_row int, tile_data blob);")
d.execute("insert into tiles values(9, 1, 2, ?)", (PNG,))
d.execute("insert into metadata values('name', 'Island map')")
d.commit()
d.close()
d = sqlite3.connect(W + "/vector.mbtiles")
d.executescript("create table metadata(name text, value text); create table tiles(zoom_level int, tile_column int, tile_row int, tile_data blob);")
d.execute("insert into tiles values(9, 1, 2, ?)", (b"\x1f\x8bxxxx",))
d.commit()
d.close()
put("a.gpx", '<?xml version="1.0"?><gpx version="1.1" creator="x" xmlns="http://www.topografix.com/GPX/1/1"><wpt lat="46" lon="-63"><name>A</name></wpt></gpx>')
put("b.kml", '<?xml version="1.0"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document><Placemark><name>P</name><Point><coordinates>-79.4,43.7,0</coordinates></Point></Placemark>'
    '<Placemark><name>L</name><LineString><coordinates>-79,43 -79.1,43.1</coordinates></LineString></Placemark></Document></kml>')
put("c.geojson", json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"name": "X"}, "geometry": {"type": "Polygon", "coordinates": [[[1, 2], [2, 2], [1, 2]]]}}]}))
put("me.geojson.gz", gzip.compress("\n".join(json.dumps({"type": "Feature", "properties": {"number": str(n), "street": "N MAIN ST", "city": "HOULTON", "region": "ME"}, "geometry": {"type": "Point", "coordinates": [-67.8, 46.1 + n / 1e5]}}) for n in range(1, 60)).encode()))
put("france.csv", "id;numero;rep;nom_voie;code_postal;nom_commune;x;y;lon;lat\n1;14;;Rue de la Paix;75002;Paris;651;686;2.3311;48.8690\n2;16;;Rue de la Paix;75002;Paris;651;686;2.3312;48.8692\n")
put("points.csv", "name,latitude,longitude\nWharf,45.4,-75.7\n")
put("noplace.csv", "a,b,c\n1,2,3\n")
put("page.html", "<!DOCTYPE html><html><body>hello</body></html>")
put("rubbish.bin", b"\x03lat,\x00\xff;lon\n" + os.urandom(3000))              # looks a little like a table, as chance once made it
put("bomb.gpx", '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><gpx>&a;</gpx>')
with zipfile.ZipFile(W + "/two.zip", "w") as z:
    z.write(W + "/a.gpx", "../../../evil.gpx")
    z.write(W + "/france.csv", "in/paris.csv")
    z.writestr("readme.txt", "nothing")


class Quiet(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a):
        super().__init__(*a, directory=W)

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith("/t/"):
            z, x, y = map(int, self.path[3:].split(".")[0].split("/"))
            good = z == 5                       # nothing below: after two empty levels no more is asked for
            self.send_response(200 if good else 404)
            self.end_headers()
            self.wfile.write(PNG if good else b"")
        elif self.path.startswith("/key"):          # map offices that want a key, one with tiles and one that draws any piece
            asked.append(self.path)
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            good = (q.get("api-key") or q.get("token")) == ["my+key 1"]
            self.send_response(200 if good else 403)
            self.end_headers()
            if good and "BBOX" in q:
                b = io.BytesIO()
                Image.effect_noise((int(q["WIDTH"][0]), int(q["HEIGHT"][0])), 60).save(b, "PNG")
                self.wfile.write(b.getvalue())
            elif good:
                self.wfile.write(PNG)
        else:
            super().do_GET()


asked = []
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Quiet)
threading.Thread(target=srv.serve_forever, daemon=True).start()
U = f"http://127.0.0.1:{srv.server_port}/"
for u in ("ftp://x.org/a", "file:///etc/passwd", U, "https://192.168.1.1/x", "nonsense"):
    try:
        packs.check_url(u)
        ok("refuses " + u, False)
    except ValueError:
        pass
packs.check_url = lambda u: u           # from here on our own little server
packs.say = lambda t: None
packs.room = lambda need: None         # the folder of this test may lie in memory, where there is never much room


def get(name):
    try:
        return packs.get_url(U + name)
    except ValueError as e:
        return "no: " + str(e)


ok("mbtiles", "Island map" in get("map.mbtiles") and os.path.exists(packs.CHARTS + "/own-island-map.mbtiles"))
ok("vector tiles are refused", get("vector.mbtiles").startswith("no: those map tiles"))
ok("gpx", "GPX" in get("a.gpx") and any("a.gpx" in str(p) for p in nav.list_gpx()))
ok("kml", "1 points and 1 lines" in get("b.kml"))
ok("geojson", "1 lines" in get("c.geojson"))
ok("addresses in GeoJSON lines", "59 addresses" in get("me.geojson.gz"))
ok("addresses in CSV", "2 addresses" in get("france.csv"))
ok("points in CSV", "1 points" in get("points.csv"))
for n, w in (("noplace.csv", "no: "), ("page.html", "no: that address gives a web page"), ("rubbish.bin", "no: the dashboard doesn't know"), ("bomb.gpx", "no: that file isn't safe")):
    ok(f"{n}: {get(n)}", get(n).startswith(w))
ok("zip " + get("two.zip"), get("two.zip").startswith("2 files") and not os.path.exists(home.name + "/evil.gpx"))
houses._seen[0] = -9
r = houses.streets(houses.key("North Main Street"))
ok(f"a street of the United States: {r}", len(r) == 1 and houses.find("22", r[0][0])[2] == 22)
ok("a street of France", any(houses.find("14", x[0])[2] == 14 for x in houses.streets(houses.key("rue de la Paix"))))
box = (46, -64, 46.6, -63)
msg = packs.get_tiles(U + "t/{z}/{x}/{y}.png", "Test", box, 5, 8, "topo", "x", packs.CHARTS + "/t.mbtiles", pace=0)
n = sqlite3.connect(packs.CHARTS + "/t.mbtiles").execute("select count(*) from tiles").fetchone()[0]
ok(f"tiles {msg}", 1 == n < packs.tiles(box, 5, 8) and f"{n:,}" in msg)
# maps with a key of one's own
os.makedirs(home.name + "/.config", exist_ok=True)
for name, url in (("Finland", U + "key/{z}/{y}/{x}.png?api-key={key}"), ("Denmark", U + "key?BBOX={bbox}&WIDTH={w}&HEIGHT={h}&token={key}")):
    r, code = regions.region(name), regions.COUNTRIES[name][0]
    ok(f"{name}: its real address has a place for the key", "{key}" in regions.KEYED[code][1] and regions.KEYED[code][1].startswith("https://"))
    regions.KEYED[code] = (regions.KEYED[code][0], url, 6, *regions.KEYED[code][3:])
    topo = lambda: next(o for o in packs.offers(r) if o[0] == "topo")  # noqa: E731,B023
    ok(f"{name} without a key", not topo()[4] and "key" in topo()[2] and "topo" not in [k for k, _ in packs.tally(r)[2]])
    ok(f"{name}: a wrong key", "doesn't accept" in packs.try_key(code, "wrong"))
    ok(f"{name}: the right key, with a plus and a space", packs.try_key(code, "my+key 1") == "")
    json.dump({"map_keys": {code: "old"}}, open(home.name + "/.config/truck-dashboard.json", "w"))
    ok(f"{name} with a key", topo()[4])
    del asked[:]
    t0 = time.time()
    try:
        packs.get(name, "topo")
        ok(f"{name}: an old key gets a map", False)
    except ValueError as e:
        ok(f"{name}: an old key: {e}", "tap Key" in str(e) and "old" not in str(e) and len(asked) <= 24 and time.time() - t0 < 5)
    json.dump({"map_keys": {code: "my+key 1"}}, open(home.name + "/.config/truck-dashboard.json", "w"))
    msg = packs.get(name, "topo")
    ok(f"{name}: {msg}", "saved" in msg and packs.have(r, "topo") and "my+key" not in open(packs.CHARTS + f"/topo-{name.lower()}.mbtiles", "rb").read().decode("latin1"))
    os.unlink(packs.CHARTS + f"/topo-{name.lower()}.mbtiles")
# Crown land and trails: one download for all provinces, and only the very file that was checked is taken
real, files = packs.ask, {}
for name in regions.LAND_FILES:
    p = f"{home.name}/{name}.sqlite"
    d = sqlite3.connect(p)
    d.executescript("CREATE TABLE meta(key TEXT, value TEXT); INSERT INTO meta VALUES ('title', 'made up');")
    d.close()
    files[name] = lzma.compress(open(p, "rb").read())
was = dict(regions.LAND_FILES)
regions.LAND_FILES.update({n: (len(b), hashlib.sha256(b).hexdigest()) for n, b in files.items()})
ontario = regions.region("Ontario")
for wrong in (files["trails"][:-1] + b"x", files["trails"][:200], files["trails"] + b"more"):
    packs.ask = lambda url, *_a, w=wrong: io.BytesIO(files["crown"] if "/crown." in url else w)
    try:
        packs.get("Ontario", "land")
        ok("a damaged trail file is refused", False)
    except ValueError as e:
        ok(f"damaged: {e}", "Try again" in str(e) and not packs.have(ontario, "land") and not os.path.exists(f"{packs.LAYERS}/trails.sqlite"))
import layers  # noqa: E402
ok("layers that aren't here", all(map(layers.missing, ("atv", "snow", "airports", "hunting"))) and not layers.missing("aprs") and "Crown land" in layers.get_it("atv") and layers.offered("airports") and "Airports, harbours" in layers.get_it("airports") and "Licensed" in layers.get_it("radio") and not layers.offered("hunting") and layers.offered("bathymetry"))
packs.ask = lambda url, *_a: io.BytesIO(files["crown" if "/crown." in url else "trails"])
ok("land", "all of Canada" in packs.get("Ontario", "land") and packs.have(regions.region("Yukon"), "land") and not packs.have(regions.region("Maine"), "land"))
ok("layers that are here", not any(map(layers.missing, ("atv", "snow", "crown"))) and layers.missing("airports") and not layers.get_it("atv"))
ok("land, whole", sqlite3.connect(f"{packs.LAYERS}/trails.sqlite").execute("PRAGMA integrity_check").fetchone()[0] == "ok" and not [f for f in os.listdir(packs.LAYERS) if f.endswith(".part")])
packs.ask = lambda *_a: ok("what is here isn't fetched again", False)
packs.get("Alberta", "land")
import gi  # noqa: E402
gi.require_version("Gtk", "4.0")
import cm_setup  # noqa: E402
for f in files:
    os.unlink(f"{packs.LAYERS}/{f}.sqlite")
regions.LAND_FILES.update(was)
# the places: the same way, from their own release, and each kind for itself
kept = {k: dict(v[1]) for k, v in regions.OPEN.items()}
for name in ("airports", "harbours", "protected", "radio"):
    files[name] = lzma.compress(open(__file__, "rb").read() + name.encode())
    regions.SITES_FILES[name] = regions.RADIO_FILES[name] = len(files[name]), hashlib.sha256(files[name]).hexdigest()
del regions.SITES_FILES["radio"], regions.RADIO_FILES["airports"], regions.RADIO_FILES["harbours"], regions.RADIO_FILES["protected"]
asked = []
packs.ask = lambda url, *_a: (asked.append(url), io.BytesIO(files[url.rsplit("/", 1)[1].split(".")[0]]))[1]
ok("places", "all of Canada" in packs.get("Ontario", "sites") and packs.have(ontario, "sites") and not packs.have(ontario, "licences") and len(asked) == 3 and all(u.startswith(regions.SITES + "/") for u in asked))
ok("radio stations", "Licensed radio stations" in packs.get("Ontario", "licences") and packs.have(regions.region("Nunavut"), "licences") and not packs.have(regions.region("Maine"), "sites") and len(asked) == 4)
ok("four layers are there", not any(map(layers.missing, ("airports", "harbours", "protected", "radio"))) and open(f"{packs.LAYERS}/radio.sqlite", "rb").read().endswith(b"radio"))
for f in ("airports", "harbours", "protected", "radio"):
    os.unlink(f"{packs.LAYERS}/{f}.sqlite")
for k, v in kept.items():
    regions.OPEN[k][1].clear()
    regions.OPEN[k][1].update(v)
for k, (release, all_) in regions.OPEN.items():
    ok(f"{k}: sizes and fingerprints", release.startswith("https://github.com/picocryptfan/dashboard/releases/download/") and all(n > 100_000 and len(d) == 64 for n, d in all_.values()))
packs.ask = real
row = next(x for x in cm_setup.bundle(["Ontario", "Manitoba", "Maine"]) if x[0] == "land")
ok(f"set-up counts it once: {row}", row[1] == sum(n for n, _ in was.values()) and row[3] and row[4] == ["Ontario", "Manitoba"])
for g in regions.groups().values():
    for name in g:
        r = regions.region(name)
        s, w, n, e = r["box"]
        ok(name, s < n and w < e and len(packs.offers(r)) >= 5 and all(not o[4] or not packs.have(r, o[0]) for o in packs.offers(r)))
import numpy as np  # noqa: E402
z = np.full((240, 240), 5.0, np.float32)
z[100:, :] = -12.34
z[150, 150] = -3
a = soundings.pack(z)
ok("depths", a[0, 0] == 0 and a[200, 0] == 123 and soundings.shallowest(a, 240)[0][0, 0] == 30)
print("packs tests:", "all passed" if not bad else f"{bad} wrong")
raise SystemExit(bool(bad))
