"""Gets the data for a region of the United States or Europe (regions.py), or a file from an address the user gives, and brings it
into the form the dashboard uses. The Downloads page puts jobs in the queue; pack-jobs run here, one after the other, outside the app.
  python3 packs.py run                    works off the queue
  python3 packs.py get "Maine" topo       one thing for one region: addresses, businesses, topo, charts, elevation
  python3 packs.py url https://...        a file: MBTiles, GPX, GeoJSON, KML, CSV with addresses, a ZIP or GZ with one of these; or {z}/{x}/{y} tiles
  python3 packs.py file PATH              the same for a file that is on this device or on a stick; also charts (KAP), GeoTIFF, books (ZIM) and documents
  python3 packs.py check                  asks every server for a few bytes, whether it still works
"""
import csv
import fcntl
import glob
import gzip
import hashlib
import io
import json
import lzma
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

import battery
import mapareas
import regional
import regions
import store
from geo import tile_x, tile_y

HOME = os.path.expanduser("~")
CACHE = f"{HOME}/.cache/gridsquare"
STATUS, QUEUE, CHECKED = f"{CACHE}/packs.status", f"{CACHE}/packs-queue.json", f"{CACHE}/packs-check.json"
CHARTS, ADDRESSES, GPX, LAYERS = f"{HOME}/Charts/Packs", f"{HOME}/Maps/addresses", f"{HOME}/Tracks", f"{HOME}/Maps/layers"
SIZES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "regions-sizes.json")
KINDS = {"streets": "Street map, search, routes", "addresses": "House numbers", "businesses": "Businesses", "topo": "Topographic map", "charts": "Nautical charts", "depths": "Sea depths", "elevation": "Elevation", "land": "Crown land and trails",
         "sites": "Airports, harbours, parks", "licences": "Licensed radio stations"}
MOST_TILES, MOST_FILE = 60_000, 20_000_000_000
PNG, JPEG = b"\x89PNG", b"\xff\xd8\xff"
NO_KEY = "the server doesn't accept the key any more. Open the region and tap Key"


def say(text):
    store.write_status(STATUS, text)
    print(text, flush=True)


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


# ------------------------------------------------------------------ keys of one's own, for the map offices that want one
def key(country):
    return (store.read_json(f"{HOME}/.config/truck-dashboard.json", {}).get("map_keys") or {}).get(country, "")


def with_key(country, k):
    return regions.KEYED[country][1].replace("{key}", urllib.parse.quote(k, safe=""))


def turned_down(e, url):
    """The server doesn't want this key: asking again changes nothing."""
    return isinstance(e, urllib.error.HTTPError) and e.code in (401, 403) and re.search(r"[?&](?:api-key|token)=", url)


def try_key(country, k):
    """Asks for a piece of the map, as the download will. "" when it comes, else what is wrong."""
    r = next(regions.region(n) for n, c in regions.COUNTRIES.items() if c[0] == country)
    (s, w, n, e), url = r["box"], with_key(country, k)
    x, y = tile_x((w + e) / 2, 10) // 8 * 8, tile_y((s + n) / 2, 10) // 8 * 8
    try:
        if "{bbox}" in url:
            import bigtiles
            bigtiles.get(url, [(10, x + i, y + j) for i in range(8) for j in range(8)], timeout=40, pace=False)
        else:
            with ask(tile_url(url, 10, x, y), 30) as a:
                if not a.read(16).startswith((PNG, JPEG)):
                    return "The server didn't send a map"
    except OSError as err:
        return "The server doesn't accept this key" if turned_down(err, url) else "The server doesn't answer, so the key couldn't be tried"
    return ""


# ------------------------------------------------------------------ what there is
def tiles(box, z0, z1):
    s, w, n, e = box
    return sum((tile_x(e, z) - tile_x(w, z) + 1) * (tile_y(s, z) - tile_y(n, z) + 1) for z in range(z0, z1 + 1))


def deepest(box, most, z0=5, z1=15):
    """The deepest zoom at which a region still has no more tiles than that."""
    return max([z for z in range(z0, z1 + 1) if tiles(box, z0, z) <= most] or [z0])


def span(seconds):
    return f"about {seconds / 3600:.0f} hours" if seconds > 5400 else f"about {max(1, seconds / 60):.0f} minutes"


def offers(r):
    """[(kind, whose, what to say about it, bytes or None, can be fetched here)] for a region."""
    sizes = store.read_json(SIZES, {}).get(r["name"], {})
    out = [("streets", "OpenStreetMap", "In OSM Scout Server, under this name" if sizes.get("streets") else "In OSM Scout Server, in several parts", sizes.get("streets"), False)]
    n = sizes.get("addresses", [0, 0])
    if r["code"] in regions.NO_REGISTER and r["group"] == "Europe":
        out.append(("addresses", "OpenStreetMap", "No open register here. House numbers come with the street map", None, False))
    elif r["country"] == "US" and r["code"] in regions.FILL:
        out.append(("addresses", "Overture Maps, OpenAddresses", "Its counties' and cities' registers too", n[1], True))
    else:
        out.append(("addresses", "Overture Maps", f"{n[0] / 1e6:.1f} million addresses" if n[0] >= 1e5 else "Every civic address" if not n[0] else f"{n[0]:,} addresses" if n[0] >= 1e5 else f"{n[0]:,} addresses", n[1] or None, True))
    out.append(("businesses", "Overture Maps", "Shops, gas, food, services", sizes.get("businesses"), True))
    t = regions.TOPO.get(r["country"]) or regions.KEYED.get(r["country"])
    if r["group"] == "Canada":
        n = regions.SHEETS[r["name"]]
        out.append(("topo", "Natural Resources Canada", f"{n:,} sheets, 1:50,000; {span(n * 4.5)}", n * 5_150_000, True))
    elif t:
        z = deepest(r["box"], MOST_TILES, z1=t[2])
        ready = r["country"] not in regions.KEYED or bool(key(r["country"]))
        out.append(("topo", t[0], f"To zoom {z}" + (", finer by area" if z < 13 else "") if ready else "Free, with a key of your own", tiles(r["box"], 5, z) * 22_000, ready))
    else:
        out.append(("topo", "Drawn on the device", "From the street map and the elevation", None, False))
    if r["coast"]:
        if r["group"] == "United States":
            out.append(("charts", "NOAA", "Pictures, and depths for boat routes", None, True))
        elif r["group"] == "Canada":
            out.append(("charts", "Canadian Hydrographic Service", "Asked for slowly, it takes a day or more", None, True))
        elif r["country"] in regions.CHARTS:
            out.append(("charts", regions.CHARTS[r["country"]][0], "Official charts as pictures; not for navigation", None, True))
        else:
            out.append(("charts", "EMODnet", "Depth chart; official charts are sold here", None, True))
        s, w, n, e = r["box"]
        if r["group"] == "Canada":
            out.append(("depths", "GEBCO", "A figure every 450 m", (n - s) * (e - w) * 60_000, True))
        else:
            out.append(("depths", "NOAA" if r["group"] == "United States" else "EMODnet", "A figure every 90 m" if r["group"] == "United States" else "A figure every 115 m", (int(n + 1) - int(s)) * (int(e + 1) - int(w)) * 700_000, True))
    out.append(("elevation", "Terrain Tiles", "Hills, contours, profiles", tiles(r["box"], 5, 11) * 60_000, True))
    if r["group"] == "Canada":
        for kind, what in (("land", "Quads and snowmobiles, all of Canada"), ("sites", "Marinas and boat launches too, all of Canada"), ("licences", "Towers and their frequencies, all of Canada")):
            out.append((kind, "Open data", what, sum(n for n, _ in regions.OPEN[kind][1].values()), True))
    return out


SCOUT_NAMES = {"Czechia": "czech-republic", "Bosnia and Herzegovina": "bosnia-herzegovina", "United Kingdom": "great-britain", "Ireland": "ireland-and-northern-ireland", "North Macedonia": "macedonia"}


def streets(r):
    """Whether OSM Scout Server has the street map of a region: in one piece, or all of its parts."""
    base = {"Canada": "north-america/canada/", "United States": "north-america/us/"}.get(r["group"], "europe/") + SCOUT_NAMES.get(r["name"], slug(r["name"]))
    asked = store.read_json(f"{HOME}/Maps.OSM/countries_requested.json", {})
    if base in asked:
        parts = [asked[base]]
    else:
        keys = [k for k in store.read_json(f"{HOME}/Maps.OSM/countries_provided.json", {}) if k.startswith(base + "/")]
        top = [k for k in keys if not any(k.startswith(o + "/") for o in keys)]
        if not top or not all(k in asked for k in top):
            return False
        parts = [asked[k] for k in top]
    return all(os.path.exists(f"{HOME}/Maps.OSM/mapboxgl/packages/tiles-section-{s}.sqlite") for p in parts for s in p.get("mapboxgl_country", {}).get("packages", []))


def tally(r):
    """(how many kinds of map of a region are here, how many there are, the missing ones that can be fetched [(kind, bytes or None)])."""
    there = [o for o in offers(r) if o[4] or o[0] == "streets"]
    here = {o[0] for o in there if have(r, o[0])}
    return len(here), len(there), [(o[0], o[3]) for o in there if o[4] and o[0] not in here]


def have(r, kind):
    """Whether this is on the device."""
    if kind == "streets":
        return streets(r)
    if r["group"] == "Canada" and (kind in ("topo", "charts") or mapareas.own() and kind in ("addresses", "businesses", "elevation", "depths")):
        if mapareas.covered(r["box"], mapareas.home(kind) if kind != "topo" or not mapareas.own() else [*mapareas.home(), regional.get("SHEETS", None)]):
            return True
        if kind in ("topo", "charts"):
            return False
    if kind == "addresses":
        return os.path.exists(address_db(r))
    if kind in ("topo", "charts"):
        return os.path.exists(f"{CHARTS}/{kind}-{slug(r['name'])}.mbtiles")
    if kind == "businesses":
        return bool(glob.glob(f"{HOME}/Maps/places/region-*_{'_'.join(f'{v:g}' for v in west_first(r['box']))}.parquet"))
    if kind == "depths":
        return os.path.exists(f"{HOME}/Maps/depths/{slug(r['name'])}.db")
    if kind in regions.OPEN:
        return r["group"] == "Canada" and all(os.path.exists(f"{LAYERS}/{f}.sqlite") for f in regions.OPEN[kind][1])
    if kind == "elevation":
        s, w, n, e = r["box"]
        return os.path.exists(f"{HOME}/Maps/terrain/terrarium/11/{tile_x((w + e) / 2, 11)}/{tile_y((s + n) / 2, 11)}.png")
    return False


def west_first(box):
    s, w, n, e = box
    return w, s, e, n


def address_db(r):
    return f"{ADDRESSES}/addresses-{slug(r['country'])}-{slug(r['name'])}.db"


# ------------------------------------------------------------------ getting it
def room(need):
    free = shutil.disk_usage(HOME).free
    if free < need + 3e9:
        raise OSError(f"not enough free space: this needs about {need / 1e9:.1f} GB")


def ask(url, timeout=40, head=None):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": store.UA, **(head or {})}), timeout=timeout)


def one_tile(url):
    """The picture, or None when there is none there."""
    for wait in (2, 6, 20, None):
        try:
            with ask(url, 30) as a:
                d = a.read(4_000_000)
            return d if d.startswith((PNG, JPEG)) else None
        except urllib.error.HTTPError as e:
            if e.code in (400, 404, 204):
                return None
            if turned_down(e, url):
                raise ValueError(NO_KEY) from None
            if wait is None:
                raise
        except OSError:
            if wait is None:
                raise
        time.sleep(wait)


def tile_url(url, z, x, y):
    """The address of one tile. {-y} counts from the south, {s} is one of several names of a server."""
    for k, v in (("{z}", z), ("{x}", x), ("{y}", y), ("{-y}", (1 << z) - 1 - y), ("{s}", "a"), ("{r}", "")):
        url = url.replace(k, str(v))
    return url


def new_mbtiles(path, name, box, z0, z1, kind, credit):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    d = sqlite3.connect(path)
    d.executescript("create table if not exists metadata(name text primary key, value text); create table if not exists tiles(zoom_level int, tile_column int, tile_row int, tile_data blob, "
                    "primary key(zoom_level, tile_column, tile_row)) without rowid; create table if not exists none(z int, x int, y int, primary key(z, x, y)) without rowid;")
    s, w, n, e = box
    d.executemany("insert or replace into metadata values(?, ?)", [("name", name), ("format", "png"), ("bounds", f"{w},{s},{e},{n}"), ("minzoom", str(z0)), ("maxzoom", str(z1)), ("type", kind), ("attribution", credit)])
    d.commit()
    return d


def get_tiles(url, name, box, z0, z1, kind, credit, path, pace=0.12):
    """A region of a tile server as an MBTiles file. Where two levels in a row are empty, the finer ones under them aren't asked for: some
    servers have a gap at one level."""
    part, total, got, seen, t_last = path + ".part", tiles(box, z0, z1), 0, 0, 0
    d = new_mbtiles(part, name, box, z0, z1, kind, credit)
    s, w, n, e = box
    with ThreadPoolExecutor(3) as pool:
        for z in range(z0, z1 + 1):
            none, over = (set(d.execute("select x, y from none where z = ?", (k,))) for k in (z - 1, z - 2))
            done = {(x, (1 << z) - 1 - y) for x, y in d.execute("select tile_column, tile_row from tiles where zoom_level = ?", (z,))} | set(d.execute("select x, y from none where z = ?", (z,)))
            todo = []
            for x in range(tile_x(w, z), tile_x(e, z) + 1):
                for y in range(tile_y(n, z), tile_y(s, z) + 1):
                    seen += 1
                    if (x // 2, y // 2) in none and (x // 4, y // 4) in over:
                        d.execute("insert or ignore into none values(?, ?, ?)", (z, x, y))
                    elif (x, y) in done:
                        got += 1
                    else:
                        todo.append((x, y))
            for i in range(0, len(todo), 24):
                t0, some = time.monotonic(), todo[i:i + 24]
                for (x, y), data in zip(some, pool.map(lambda k, z=z: one_tile(tile_url(url, z, *k)), some)):
                    if data and len(data) > 180 and not (len(data) < 2000 and blank(Image.open(io.BytesIO(data)))):
                        d.execute("insert or replace into tiles values(?, ?, ?, ?)", (z, x, (1 << z) - 1 - y, data))
                        got += 1
                    else:
                        d.execute("insert or ignore into none values(?, ?, ?)", (z, x, y))
                d.commit()
                if time.time() - t_last > 5:
                    say(f"{name}: {seen - len(todo) + i + len(some):,}/{total:,} map tiles")
                    t_last = time.time()
                time.sleep(max(0, pace * len(some) - (time.monotonic() - t0)))
    if not got:
        d.close()
        os.unlink(part)
        raise ValueError("the server has no pictures for this area")
    d.execute("drop table none")
    d.commit()
    d.close()
    os.replace(part, path)
    return f"{name}: {got:,} map tiles saved"


def get_wms(url, name, box, z0, z1, kind, credit, path):
    """The same from a server that draws any piece: 8 x 8 tiles with each request."""
    import bigtiles
    part, t_last, got = path + ".part", 0, 0
    d = new_mbtiles(part, name, box, z0, z1, kind, credit)
    s, w, n, e = box
    for z in range(z0, z1 + 1):
        none = set(d.execute("select x, y from none where z = ?", (z - 1,)))
        done = {(x, (1 << z) - 1 - y) for x, y in d.execute("select tile_column, tile_row from tiles where zoom_level = ?", (z,))} | set(d.execute("select x, y from none where z = ?", (z,)))
        keys = []
        for x in range(tile_x(w, z), tile_x(e, z) + 1):
            for y in range(tile_y(n, z), tile_y(s, z) + 1):
                if (x // 2, y // 2) in none:
                    d.execute("insert or ignore into none values(?, ?, ?)", (z, x, y))
                elif (x, y) not in done:
                    keys.append((z, x, y))
        got += len(done)
        blocks = bigtiles.blocks(keys, 8)
        for i, block in enumerate(blocks):
            pics = None
            for wait in (5, 30, 120, None):
                try:
                    pics = bigtiles.get(url, block, pace=False)
                    break
                except OSError as e:
                    if turned_down(e, url):
                        raise ValueError(NO_KEY) from None
                    if wait is None:
                        raise
                    time.sleep(wait)
            for (_z, x, y) in block:
                im = pics.get((z, x, y))
                if im and not blank(im):
                    data = io.BytesIO()
                    im.save(data, "PNG")
                    d.execute("insert or replace into tiles values(?, ?, ?, ?)", (z, x, (1 << z) - 1 - y, data.getvalue()))
                    got += 1
                else:
                    d.execute("insert or ignore into none values(?, ?, ?)", (z, x, y))
            d.commit()
            if time.time() - t_last > 5:
                say(f"{name}: level {z} of {z1}, {i + 1:,}/{len(blocks):,} pictures")
                t_last = time.time()
            time.sleep(0.8)
    if not got:
        d.close()
        os.unlink(part)
        raise ValueError("the server has no pictures for this area")
    d.execute("drop table none")
    d.commit()
    d.close()
    os.replace(part, path)
    return f"{name}: {got:,} chart tiles saved"


def blank(im):
    """One colour or fully transparent: nothing is charted there."""
    a = im.convert("RGBA").getextrema()
    return a[3][1] == 0 or all(lo == hi for lo, hi in a)


def get(name, kind, say=say):
    r = regions.region(name)
    if not r or kind not in KINDS or kind == "streets":
        raise ValueError(f"unknown: {name}, {kind}")
    title = f"{name}, {KINDS[kind].lower()}"
    size = next((o[3] for o in offers(r) if o[0] == kind), None)
    room(2.5 * (size or 1e9))
    if kind == "addresses":
        import addresses_build
        import addresses_fetch
        folder = f"{ADDRESSES}/parts-{slug(r['country'])}-{slug(name)}"
        n = addresses_fetch.main(west_first(r["box"]), folder, r["country"], r["code"] if r["group"] in ("United States", "Canada") else None, lambda t: say(f"{title}: {t}"))
        if r["country"] == "US" and r["code"] in regions.FILL:
            n += addresses_fetch.fill(west_first(r["box"]), folder, r["code"], lambda t: say(f"{title}: {t}"))
        if not n:
            raise ValueError("there are no addresses for it in this edition")
        say(f"{title}: building the search")
        addresses_build.main(address_db(r), folder + "/*.parquet")
        shutil.rmtree(folder)
        return f"{title}: {n:,} saved"
    if kind == "businesses":
        import places_build
        import places_fetch
        say(f"{title}: downloading")
        places_fetch.main(west_first(r["box"]), "region")
        places_fetch.towns(west_first(r["box"]))
        say(f"{title}: building the search (about 10 minutes)")
        places_build.main()
        return f"{title}: saved"
    if kind == "depths":
        import soundings
        n = soundings.fetch(slug(name), r["box"], {"United States": "noaa", "Canada": "gebco"}.get(r["group"], "emodnet"), lambda t: say(f"{title}: {t}"))
        return f"{title}: {n:,} squares with water saved"
    if kind == "elevation":
        say(f"{title}: downloading")
        subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "dem_fetch.py"), *map(str, r["box"]), "5", "11"], check=True, env={**os.environ, "DEM_STATUS": STATUS})
        return f"{title}: saved"
    if kind in regions.OPEN:
        get_open(title, kind)
        return f"{KINDS[kind]}: saved for all of Canada"
    if r["group"] == "Canada":                  # their own programs get these, at the pace the government's servers want
        mapareas.choose(name, kind)
        subprocess.run(["systemctl", "--user", "restart", {"topo": "topo-sheets.service", "charts": "chart-fetch.service"}[kind]], check=True, timeout=60)
        return f"{title}: started, see Downloads"
    path = f"{CHARTS}/{kind}-{slug(name)}.mbtiles"
    if kind == "topo":
        if r["country"] in regions.KEYED:
            k = key(r["country"])
            if not k:
                raise ValueError("this map needs a key of your own. Open the region and tap Key")
            whose, _url, z1, licence, _page = regions.KEYED[r["country"]]
            url, deep = with_key(r["country"], k), deepest(r["box"], MOST_TILES, z1=z1)
            return (get_wms if "{bbox}" in url else get_tiles)(url, title, r["box"], 5, deep, "topo", f"{whose}, {licence}", path)
        whose, url, z1, licence = regions.TOPO[r["country"]]
        return get_tiles(url, title, r["box"], 5, deepest(r["box"], MOST_TILES, z1=z1), "topo", f"{whose}, {licence}", path)
    if r["group"] == "United States":
        import chart_fetch                      # first what boat routes need: what is here already isn't asked for twice, so it can be stopped and started again
        chart_fetch.status = lambda t: say(f"{title}: {t}")
        chart_fetch.fetch_depths(*r["box"], "for boat routes", "US")
        return get_wms(regions.NOAA, title, r["box"], 7, min(13, deepest(r["box"], 200_000)), "chart", "NOAA. Not for navigation", path)
    if r["country"] in regions.CHARTS:
        whose, url, z1, licence = regions.CHARTS[r["country"]]
        return get_tiles(url, title, r["box"], 6, deepest(r["box"], 250_000, z1=z1), "chart", f"{whose}, {licence}", path)
    return get_tiles(regions.EMODNET, title, r["box"], 5, min(10, deepest(r["box"], MOST_TILES)), "chart", "EMODnet Bathymetry. Depths, no navigation chart", path)


def get_open(title, kind):
    """Crown land and motor trails, or the places: only the very files that were checked are taken, and one that is here already stays."""
    os.makedirs(LAYERS, exist_ok=True)
    release, files = regions.OPEN[kind]
    for name, (size, digest) in files.items():
        path = f"{LAYERS}/{name}.sqlite"
        if os.path.exists(path):
            continue
        say(f"{title}: downloading")
        with ask(f"{release}/{name}.sqlite.xz", 60) as a:
            packed = a.read(size + 1)
        if len(packed) != size or hashlib.sha256(packed).hexdigest() != digest:
            raise ValueError("the file didn't arrive as it should. Try again")
        with lzma.open(io.BytesIO(packed)) as a, open(path + ".part", "wb") as f:
            shutil.copyfileobj(a, f, 1 << 20)
        os.replace(path + ".part", path)


# ------------------------------------------------------------------ an address the user gives
def check_url(url):
    u = urllib.parse.urlsplit(url.strip())
    if u.scheme not in ("http", "https") or not u.hostname or re.fullmatch(r"localhost|127\..*|0\..*|10\..*|192\.168\..*|169\.254\..*|\[?::1\]?", u.hostname):
        raise ValueError("that is not an internet address: it must begin with https://")
    return url.strip()


def get_url(url, box=None, name=None):
    """What an address gives, by what it really is and not by its name."""
    url = check_url(url)
    name = name or re.sub(r"\.(?:zip|gz|mbtiles|gpx|geojson|json|kml|csv|txt)$", "", os.path.basename(urllib.parse.urlsplit(url).path), flags=re.I) or urllib.parse.urlsplit(url).hostname
    whose = urllib.parse.urlsplit(url).hostname
    own = lambda: f"{CHARTS}/own-{slug(whose)}-{abs(int(box[0] * 10))}-{abs(int(box[1] * 10))}.mbtiles"       # noqa: E731
    if re.search(r"(?i)[?&]request=getmap\b", url):
        if not box:
            raise ValueError("choose the region first: a map server needs to know for where")
        for k in ("bbox", "width", "height"):
            url = re.sub(rf"(?i)([?&]{k}=)[^&]*", rf"\g<1>{{{k[0] if k != 'bbox' else k}}}", url)
        if "{bbox}" not in url or re.search(r"\{(?!(?:bbox|w|h)\})", url) or not re.search(r"(?i)[?&][cs]rs=epsg(?::|%3a)(?:3857|900913)", url):
            raise ValueError("a map server's address needs BBOX, and SRS=EPSG:3857")
        return get_wms(url, f"Map from {whose}", box, 8, max(8, min(14, deepest(box, 100_000, 8))), "topo", whose, own())
    if re.search(r"\{z\}", url) and re.search(r"\{x\}", url) and re.search(r"\{-?y\}", url):
        if not box:
            raise ValueError("choose the region first: map tiles need to know for where")
        z1 = deepest(box, MOST_TILES)
        return get_tiles(url, f"Map from {whose}", box, 5, z1, "topo", whose, own())
    work = f"{CACHE}/packs-incoming"
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    try:
        raw, seen, t_last = f"{work}/file", 0, 0
        with ask(url, 60) as a, open(raw, "wb") as f:
            size = int(a.headers.get("Content-Length") or 0)
            if size > MOST_FILE:
                raise ValueError("that file is larger than 20 GB")
            room(2 * size)
            while b := a.read(1 << 20):
                f.write(b)
                seen += len(b)
                if seen > MOST_FILE:
                    raise ValueError("that file is larger than 20 GB")
                if time.time() - t_last > 3:
                    say(f"{name}: {seen // 1_000_000:,}/{max(size, seen) // 1_000_000:,} MB")
                    t_last = time.time()
        return take_in(raw, name, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def get_file(path):
    """Takes in a file the user has: from a stick, or bought. The file itself stays as it is."""
    path = os.path.abspath(os.path.expanduser(path))
    if os.path.isdir(path):
        files = [f"{d}/{f}" for d, _s, fs in os.walk(path) for f in fs if not f.startswith(".") and os.path.splitext(f)[1].lower() in ENDINGS]
        if not files:
            raise ValueError("there is nothing in that folder the dashboard can use")
        done, why = 0, None
        for i, f in enumerate(sorted(files)):
            say(f"File {i + 1}/{len(files)}: {os.path.basename(f)}")
            try:
                get_file(f)
                done += 1
            except (ValueError, OSError) as e:
                why = f"{os.path.basename(f)}: {e}"
        if not done:
            raise ValueError(why)
        return f"{done} of {len(files)} files taken in" + (f". Not {why}" if why else "")
    size, name = os.path.getsize(path), os.path.splitext(os.path.basename(path))[0]
    room(2 * size)
    say(f"{name}: taking it in")
    work = f"{CACHE}/packs-incoming"
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    try:
        with open(path, "rb") as f:
            head = f.read(16)
        if head[:4] in (b"PK\x03\x04", b"\x1f\x8b\x08\x00", b"\x1f\x8b\x08\x08") or not head.startswith(b"SQLite"):
            return take_in(path, name, work, ending=os.path.splitext(path)[1].lower())      # only read
        shutil.copyfile(path, f"{work}/file")                                               # that one is moved to its place
        return take_in(f"{work}/file", name, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)


ENDINGS = (".mbtiles", ".gpx", ".kml", ".kmz", ".geojson", ".json", ".csv", ".zip", ".gz", ".kap", ".tif", ".tiff", ".jp2", ".zim", ".pdf", ".txt", ".md", ".html", ".htm", ".epub", ".docx", ".odt")
LOCKED = {".oesu": "o-charts", ".oesenc": "o-charts", ".oernc": "o-charts", ".osenc": "o-charts", ".cm93": "C-MAP", ".nv2": "Navionics", ".gmap": "Garmin", ".img": "Garmin", ".at5": "Lowrance and C-MAP", ".aus": "Lowrance and C-MAP",
          ".hdr": "Furuno and MaxSea", ".tzmap": "TimeZero"}


def take_raster(raw, name, chart):
    """A scanned chart or a map with its position in the file (KAP, GeoTIFF, JPEG 2000): cut into tiles."""
    from osgeo import gdal
    gdal.UseExceptions()
    try:
        d = gdal.OpenEx(raw, gdal.OF_RASTER, allowed_drivers=["BSB"] if chart else ["GTiff", "JP2OpenJPEG"])
        if not (d.GetProjection() or d.GetGCPProjection()):
            raise ValueError("that picture doesn't say where on the earth it belongs")
        say(f"{name}: cutting it into tiles")
        os.makedirs(CHARTS, exist_ok=True)
        out = f"{CHARTS}/own-{slug(name)}.mbtiles"
        rgb = d
        if d.RasterCount == 1 and d.GetRasterBand(1).GetColorTable():
            rgb = gdal.Translate("", d, format="MEM", rgbExpand="rgba")
        elif d.GetRasterBand(1).DataType != gdal.GDT_Byte:
            rgb = gdal.Translate("", d, format="MEM", outputType=gdal.GDT_Byte, scaleParams=[[]])
        warped = gdal.Warp("", rgb, format="MEM", dstSRS="EPSG:3857", dstAlpha=True, resampleAlg="bilinear", multithread=False)
        m = gdal.Translate(out + ".part", warped, format="MBTiles", creationOptions=["TILE_FORMAT=PNG", "ZOOM_LEVEL_STRATEGY=UPPER"])
        m = None
        m = gdal.OpenEx(out + ".part", gdal.OF_RASTER | gdal.OF_UPDATE, allowed_drivers=["MBTiles"])
        m.BuildOverviews("AVERAGE", [2, 4, 8, 16, 32])
        m = None
    except RuntimeError as e:
        raise ValueError("that map can't be read: it is damaged, or locked to the program it was bought for") from e
    q = sqlite3.connect(out + ".part")
    q.execute("delete from metadata where name in ('type', 'name')")
    q.executemany("insert into metadata(name, value) values(?, ?)", [("type", "chart" if chart else "topo"), ("name", name)])
    lo, hi = q.execute("select min(zoom_level), max(zoom_level) from tiles").fetchone()
    q.execute("delete from metadata where name in ('minzoom', 'maxzoom')")
    q.executemany("insert into metadata(name, value) values(?, ?)", [("minzoom", str(lo)), ("maxzoom", str(hi))])
    q.commit()
    q.close()
    os.replace(out + ".part", out)
    return f"{name}: a {'chart. It is on the marine map' if chart else 'map. It is on the topographic map'}"


def take_in(raw, name, work, deep=0, ending=""):
    """Finds out what a file is, and puts it where the dashboard finds it. ending: of the user's own file, for documents."""
    with open(raw, "rb") as f:
        head = f.read(4096)
    if ending in LOCKED:
        raise ValueError(f"maps of {LOCKED[ending]} are locked to their own program, they can't be opened here")
    if re.fullmatch(r"\.0\d\d", ending) or b"DSID" in head[:3000] and head[5:8] == b"3LE":
        raise ValueError("electronic charts in S-57 or S-63 can't be shown yet. Charts as pictures can: KAP, GeoTIFF or MBTiles")
    if head[:4] == b"ZIM\x04":
        import books
        os.makedirs(books.FOLDER, exist_ok=True)
        to = f"{books.FOLDER}/{re.sub(r'[^A-Za-z0-9_.+-]', '_', name)}.zim"
        if not os.path.exists(to):
            shutil.copyfile(raw, to + ".part")
            os.replace(to + ".part", to)
        if not books.shelve(to):
            os.unlink(to)
            raise ValueError("that book is damaged")
        return f"{name}: a book, in the library"
    if re.search(rb"(?m)^(?:BSB|NOS)/", head) and b"KNP/" in head:
        return take_raster(raw, name, True)
    if head[:4] in (b"II*\0", b"MM\0*", b"II+\0", b"MM\0+") or head[4:8] == b"jP  ":
        return take_raster(raw, name, False)
    import owndocs
    kind = ".pdf" if head[:5] == b"%PDF-" else ending
    if kind in owndocs.KINDS:
        return f"{name}: a document, {owndocs.add(raw, name + kind):,} pages, now in the library"
    if head[:2] == b"\x1f\x8b" and deep < 3:
        out = f"{work}/un-{deep}"
        with gzip.open(raw) as a, open(out, "wb") as b:
            copy(a, b)
        return take_in(out, name, work, deep + 1)
    if head[:4] == b"PK\x03\x04" and deep < 3:
        said, last = [], None
        with zipfile.ZipFile(raw) as z:
            good = [i for i in z.infolist() if not i.is_dir() and re.search(r"\.(?:mbtiles|gpx|geojson|json|kml|csv|txt|kap|tiff?|pdf|epub)$", i.filename, re.I) and i.file_size]
            for k, i in enumerate(sorted(good, key=lambda i: -i.file_size)[:20]):
                out = f"{work}/member-{deep}-{k}"             # never the name from the file: that could point anywhere
                with z.open(i) as a, open(out, "wb") as b:
                    copy(a, b)
                try:
                    said.append(take_in(out, slug(os.path.splitext(os.path.basename(i.filename))[0]) or name, work, deep + 1))
                except ValueError as e:
                    last = e
                os.unlink(out)
        if not said:
            raise last or ValueError("there is nothing in that ZIP file the dashboard can use")
        return said[0] if len(said) == 1 else f"{len(said)} files taken in. " + said[0]
    if head.startswith(b"SQLite format 3\0"):
        return take_mbtiles(raw, name)
    text = head.decode("utf-8", "replace").lstrip("\ufeff \r\n\t")
    if re.match(r"<!doctype html|<html", text, re.I):
        raise ValueError("that address gives a web page, not a file")
    if text.startswith("<"):
        return take_xml(raw, name)
    if text.startswith("{"):
        return take_geojson(raw, name)
    line = text.splitlines()[0].lower() if text else ""
    if any(c in line for c in ",;|\t") and re.search(r"lat|\by\b", line) and b"\0" not in head:        # with zeros in it, it isn't text
        return take_csv(raw, name)
    raise ValueError("the dashboard doesn't know this kind of file. It can take MBTiles, GPX, GeoJSON, KML, CSV with addresses, and ZIP files with these")


def copy(a, b):
    n = 0
    while x := a.read(1 << 20):
        n += len(x)
        if n > MOST_FILE:
            raise ValueError("unpacked, that file is larger than 20 GB")
        b.write(x)


def take_mbtiles(raw, name):
    d = sqlite3.connect(f"file:{raw}?mode=ro", uri=True)
    try:
        t = d.execute("select tile_data, zoom_level from tiles limit 1").fetchone()
        n = d.execute("select min(zoom_level), max(zoom_level) from tiles").fetchone()
        meta = dict(d.execute("select name, value from metadata"))
    except sqlite3.Error as e:
        raise ValueError("that database holds no map tiles") from e
    finally:
        d.close()
    if not t or not bytes(t[0]).startswith((PNG, JPEG)):
        raise ValueError("those map tiles are not pictures (PNG or JPEG), so the dashboard can't show them")
    d = sqlite3.connect(raw)
    for k, v in (("minzoom", n[0]), ("maxzoom", n[1])):
        if k not in meta:
            d.execute("insert into metadata(name, value) values(?, ?)", (k, str(v)))
    d.commit()
    d.close()
    os.makedirs(CHARTS, exist_ok=True)
    shutil.move(raw, f"{CHARTS}/own-{slug(meta.get('name') or name)}.mbtiles")
    return f"{meta.get('name') or name}: a map, zoom {n[0]} to {n[1]}. It is on the topographic map"


def write_gpx(name, points, lines):
    if not points and not lines:
        raise ValueError("there are no points or lines in that file")
    g = ET.Element("gpx", version="1.1", creator="Dashboard", xmlns="http://www.topografix.com/GPX/1/1")
    for lat, lon, n in points[:20000]:
        ET.SubElement(ET.SubElement(g, "wpt", lat=f"{lat:.6f}", lon=f"{lon:.6f}"), "name").text = n or name
    for n, line in lines[:5000]:
        t = ET.SubElement(g, "trk")
        ET.SubElement(t, "name").text = n or name
        s = ET.SubElement(t, "trkseg")
        for lat, lon in line:
            ET.SubElement(s, "trkpt", lat=f"{lat:.6f}", lon=f"{lon:.6f}")
    os.makedirs(GPX, exist_ok=True)
    ET.ElementTree(g).write(f"{GPX}/{slug(name)}.gpx", encoding="utf-8", xml_declaration=True)
    return f"{name}: {len(points):,} points and {len(lines):,} lines. It is with your tracks"


def take_xml(raw, name):
    with open(raw, "rb") as f:
        if b"<!ENTITY" in f.read(20000):
            raise ValueError("that file isn't safe to open")
    try:
        root = ET.parse(raw).getroot()
    except ET.ParseError as e:
        raise ValueError("that address gives a web page or a damaged file") from e
    kind, points, lines = root.tag.rsplit("}", 1)[-1].lower(), [], []
    if kind == "gpx":
        os.makedirs(GPX, exist_ok=True)
        shutil.copy(raw, f"{GPX}/{slug(name)}.gpx")
        return f"{name}: a GPX file. It is with your tracks"
    if kind != "kml":
        raise ValueError("that is not a GPX or KML file")
    for p in root.iter():
        if p.tag.endswith("}Placemark") or p.tag == "Placemark":
            title = next((x.text for x in p if x.tag.rsplit("}", 1)[-1] == "name"), None)
            for c in p.iter():
                if c.tag.rsplit("}", 1)[-1] == "coordinates" and c.text:
                    pts = [(float(a[1]), float(a[0])) for a in (q.split(",") for q in c.text.split()) if len(a) > 1]
                    if len(pts) == 1:
                        points.append((*pts[0], title))
                    elif pts:
                        lines.append((title, pts))
    return write_gpx(name, points, lines)


def take_geojson(raw, name):
    points, lines, houses_ = [], [], []

    def feature(f):
        g, p = f.get("geometry") or {}, f.get("properties") or {}
        c, t = g.get("coordinates"), g.get("type")
        if t == "Point" and p.get("number") and p.get("street"):          # OpenAddresses
            houses_.append((p["street"], str(p["number"]), p.get("city") or "", p.get("region") or "", c[1], c[0]))
        elif t == "Point":
            points.append((c[1], c[0], str(p.get("name") or "")))
        elif t in ("LineString", "MultiPoint"):
            lines.append((str(p.get("name") or ""), [(q[1], q[0]) for q in c]))
        elif t in ("MultiLineString", "Polygon"):
            lines.extend((str(p.get("name") or ""), [(q[1], q[0]) for q in part]) for part in c)
        elif t == "MultiPolygon":
            lines.extend((str(p.get("name") or ""), [(q[1], q[0]) for q in part]) for poly in c for part in poly)
    with open(raw, encoding="utf-8-sig") as f:
        first = f.readline()
        try:
            one = json.loads(first)
        except ValueError:
            one = None
        try:
            if one and one.get("type") == "Feature":            # one on each line
                feature(one)
                for x in f:
                    if x.strip():
                        feature(json.loads(x))
            else:
                if os.path.getsize(raw) > 600_000_000:
                    raise ValueError("that GeoJSON file is too large for this device; one with a feature on each line would work")
                f.seek(0)
                d = json.load(f)
                for x in d.get("features", [d] if d.get("type") == "Feature" else []):
                    feature(x)
        except (KeyError, TypeError, IndexError, json.JSONDecodeError) as e:
            raise ValueError("that is not a GeoJSON file the dashboard can read") from e
    return write_houses(name, houses_) if houses_ else write_gpx(name, points, lines)


COLUMNS = {"lat": ("lat", "latitude", "y", "bg_latitude"), "lon": ("lon", "lng", "long", "longitude", "x", "bg_longitude"), "number": ("number", "numero", "house_number", "housenumber", "hausnummer", "add_number", "addr:housenumber"),
           "street": ("street", "nom_voie", "streetname", "street_name", "strasse", "addr:street", "stnam_full"), "city": ("city", "nom_commune", "town", "municipality", "place", "ort", "addr:city", "post_city"),
           "region": ("region", "state", "province", "district"), "name": ("name", "title", "nom")}


def take_csv(raw, name):
    with open(raw, encoding="utf-8-sig", errors="replace", newline="") as f:
        head = f.readline()
        sep = max(",;|\t", key=head.count)
        cols = [c.strip().strip('"').lower() for c in head.rstrip("\r\n").split(sep)]
        at = {k: next((cols.index(n) for n in names if n in cols), None) for k, names in COLUMNS.items()}
        if at["lat"] is None or at["lon"] is None:
            raise ValueError("that table has no columns for latitude and longitude")
        rows, points, bad = [], [], 0
        for x in csv.reader(f, delimiter=sep):
            try:
                lat, lon = float(x[at["lat"]]), float(x[at["lon"]])
                if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                    raise ValueError
                if at["number"] is not None and at["street"] is not None:
                    rows.append((x[at["street"]], x[at["number"]], x[at["city"]] if at["city"] is not None else "", x[at["region"]] if at["region"] is not None else "", lat, lon))
                else:
                    points.append((lat, lon, x[at["name"]] if at["name"] is not None else ""))
            except (ValueError, IndexError):
                bad += 1
    if bad > 5 * (len(rows) + len(points)):
        raise ValueError("the positions in that table are not degrees of latitude and longitude")
    return write_houses(name, rows) if rows else write_gpx(name, points, [])


def write_houses(name, rows):
    import addresses_build
    os.makedirs(ADDRESSES, exist_ok=True)
    n = addresses_build.build(f"{ADDRESSES}/addresses-own-{slug(name)}.db", [rows])
    return f"{name}: {n:,} addresses, now in the search"


# ------------------------------------------------------------------ the queue
def queue():
    return store.read_json(QUEUE, [])


def add(*jobs):
    """job: ["get", region, kind], ["url", address, region or None], ["file", path] or ["book", address]. Starts the worker."""
    q = queue()
    store.write_json(QUEUE, [*q, *(j for j in jobs if j not in q)])
    subprocess.Popen(["systemd-run", "--user", "--quiet", "--collect", "--unit=pack-jobs", "-p", "CPUWeight=idle", "-p", "IOSchedulingClass=idle", "-p", "Nice=12", "-p", "MemoryHigh=1500M",
                      "/usr/bin/python3", os.path.abspath(__file__), "run"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def running():
    return subprocess.run(["systemctl", "--user", "is-active", "pack-jobs.service"], capture_output=True, text=True).stdout.strip() in ("active", "activating")


def stop():
    """What has come so far stays: the next time it goes on from there."""
    store.write_json(QUEUE, [])
    subprocess.run(["systemctl", "--user", "stop", "pack-jobs.service"], capture_output=True)
    store.write_status(STATUS, "Stopped. What has come so far is kept")


def on_battery():
    return not battery.plugged()


def charger(job):
    """Big ones wait for the charger: they would drain the battery. -> False if the job was taken back meanwhile."""
    r = regions.region(job[1])
    size = r and next((o[3] for o in offers(r) if o[0] == job[2]), None)
    while (size or 0) > 1e9 and on_battery():
        say(f"{job[1]}, {KINDS[job[2]].lower()}: waiting for the charger")
        time.sleep(30)
        if job not in queue():
            return False
    return True


def run():
    os.makedirs(CACHE, exist_ok=True)
    with open(f"{CACHE}/packs.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return
        while q := queue():
            job = q[0]
            try:
                if job[0] == "get":
                    if not charger(job):
                        continue
                    say(get(job[1], job[2]))
                elif job[0] == "file":
                    say(get_file(job[1]))
                elif job[0] == "book":
                    import books
                    say(books.get(job[1], say, room))
                else:
                    r = regions.region(job[2]) if len(job) > 2 and job[2] else None
                    say(get_url(job[1], r and r["box"]))
            except ImportError as e:                    # not every Linux has every part ready to install
                say(f"Not done: this needs {(e.name or str(e)).split('.')[0]}, which isn't installed. Run Dashboard's install.sh again, it offers it")
            except Exception as e:                      # said on the page; the next one gets its turn
                say(f"Not done: {e}")
            store.write_json(QUEUE, [j for j in queue() if j != job])
            time.sleep(2)


# ------------------------------------------------------------------ do the servers still answer?
def everything():
    """[(name, address)] of one small thing from every server."""
    s = {f"{m[2]}": m[3] for m in regions.MORE}
    n = {"US": (10, 310, 380), "AT": (10, 558, 355), "BE": (10, 524, 343), "CH": (10, 533, 358), "CZ": (10, 553, 347), "DE": (10, 537, 335), "ES": (10, 501, 386), "FR": (10, 518, 352), "NL": (10, 526, 337), "NO": (10, 543, 297)}
    s.update({t[0]: t[1].format(z=n[c][0], x=n[c][1], y=n[c][2]) for c, t in regions.TOPO.items()})
    s["Crown land and trails"] = f"{regions.LAND}/trails.sqlite.xz"
    s["Airports, harbours, parks"] = f"{regions.SITES}/harbours.sqlite.xz"
    s["NOAA"] = regions.NOAA.format(bbox="-7830000,5400000,-7810000,5420000", w=256, h=256)
    s["EMODnet"] = regions.EMODNET.format(z=6, x=32, y=21)
    s.update({f"{regions.CHARTS[c][0]}, charts": tile_url(regions.CHARTS[c][1], 10, x, y) for c, x, y in (("NO", 542, 297), ("FI", 583, 296))})
    middle = {code: ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2) for code, b, _coast in regions.COUNTRIES.values()}
    for code, all_ in regions.LOOK.items():
        la, lo = middle[code]
        x, y, side = tile_x(lo, 10), tile_y(la, 10), 40075016.7 / 1024
        a, b = x * side - 20037508.3, 20037508.3 - y * side
        for _what, whose, url, _note in all_:
            url = tile_url(url, 10, x, y).replace("{bbox}", f"{a:.0f},{b - side:.0f},{a + side:.0f},{b:.0f}").replace("{w}", "256").replace("{h}", "256")
            s.setdefault(whose, url)
    return sorted(s.items())


def check():
    def one(x):
        t = time.time()
        try:
            with ask(x[1], 20, {} if x[0] in pictures else {"Range": "bytes=0-1023"}) as a:
                d = a.read(2_000_000 if x[0] in pictures else 1024)
                if x[0] in pictures and (not d.startswith((PNG, JPEG)) or blank(Image.open(io.BytesIO(d)))):    # an empty picture is no answer either
                    raise ValueError("the picture is empty")
                return x[0], {"ok": True, "ms": round(1000 * (time.time() - t)), "at": round(time.time())}
        except Exception as e:
            return x[0], {"ok": False, "why": str(e)[:80], "at": round(time.time())}
    pictures = {"NOAA", "EMODnet", *(t[0] for t in regions.TOPO.values()), *(f"{t[0]}, charts" for t in regions.CHARTS.values())}
    with ThreadPoolExecutor(6) as pool:
        out = dict(pool.map(one, everything()))
    store.write_json(CHECKED, out)
    return out


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["run"]:
        run()
    elif a[:1] == ["get"] and len(a) == 3:
        say(get(*a[1:]))
    elif a[:1] == ["url"] and len(a) > 1:
        say(get_url(a[1], (regions.region(a[2]) or {}).get("box") if len(a) > 2 else None))
    elif a[:1] == ["file"] and len(a) == 2:
        say(get_file(a[1]))
    elif a[:1] == ["check"]:
        for k, v in check().items():
            print("ok     " if v["ok"] else "NO     ", k, v.get("ms", v.get("why")))
    else:
        raise SystemExit(__doc__)
