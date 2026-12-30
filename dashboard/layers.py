"""Offline map data layers (no GTK): query by map view, search by name / frequency.

Data files: ~/Maps/layers/<key>.sqlite, one for each layer that was built. Every layer has the same table:

  features(id, kind, name, props JSON, minlat, minlon, maxlat, maxlon, minzoom, geom, geom_lo, search)
  + features_rtree (R*Tree on the bbox) + meta(key, value)

API
  LAYERS                      list of dicts: key, title, file, geom ('polygon'|'point'),
                              minzoom (suggested), color (r, g, b, a 0..1), searchable
  available()                 LAYERS whose file exists
  query(key, s, w, n, e, zoom, limit=3000, kinds=None)
        -> list of Feature dicts: {id, key, kind, name, props (dict), bbox (s, w, n, e),
                                   geom: (lat, lon) for points | [[(lat, lon), ...], ...] rings/lines}
           Polygons: draw all rings of a feature as one path with the even-odd fill rule.
           Features smaller than ~4 px at this zoom and points whose minzoom > zoom are left out;
           geometry is ~1 km generalised below zoom 8, ~150 m for zoom 8-11, ~20 m from zoom 12.
  search(text, limit=50, keys=None, near=None)  -> Features (names/airports/harbours/radio), best first;
           near=(lat, lon) sorts equally good matches by distance and adds 'dist_km'.
  search_freq(mhz, tol=0.0015, limit=100, near=None, kinds=None) -> radio Features holding that frequency
           (props.freqs list all frequencies; 'match' lists the matching ones).
  get(key, id)                -> one Feature
  info(key)                   -> meta dict (source, version, licence, kinds, ...)
"""
import glob
import json
import math
import os
import sqlite3
import struct
import threading
import unicodedata
from array import array

from geo import km_apart

DIR = os.path.expanduser("~/Maps/layers")
GIVEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "given")          # small ones that come with the program, for all who don't have their own

LAYERS = [
    {"key": "protected", "title": "Parks & protected areas", "geom": "polygon", "minzoom": 6,
     "color": (0.20, 0.60, 0.25, 0.25), "searchable": False},
    {"key": "crown", "title": "Crown / public land", "geom": "polygon", "minzoom": 8,
     "color": (0.80, 0.60, 0.20, 0.22), "searchable": False},
    {"key": "hunting", "title": "Hunting & wildlife zones", "geom": "polygon", "minzoom": 6,
     "color": (0.90, 0.40, 0.05, 0.12), "searchable": False},
    {"key": "fishing", "title": "Fishing areas (NAFO / DFO)", "geom": "polygon", "minzoom": 4,
     "color": (0.15, 0.35, 0.80, 0.08), "searchable": False},
    {"key": "bathymetry", "title": "Depth soundings", "geom": "point", "minzoom": 6,
     "color": (0.25, 0.35, 0.55, 1.0), "searchable": False},
    {"key": "names", "title": "Place & feature names", "geom": "point", "minzoom": 5,
     "color": (0.15, 0.15, 0.15, 1.0), "searchable": True},
    {"key": "airports", "title": "Airports & navaids", "geom": "point", "minzoom": 5,
     "color": (0.60, 0.10, 0.55, 1.0), "searchable": True},
    {"key": "harbours", "title": "Harbours, wharves & boat launches", "geom": "point", "minzoom": 9,
     "color": (0.05, 0.25, 0.55, 1.0), "searchable": True},
    {"key": "lanes", "title": "Shipping lanes", "geom": "polygon", "minzoom": 5,
     "color": (0.65, 0.10, 0.55, 0.16), "searchable": False},
    {"key": "trails", "title": "ATV and snowmobile trails", "geom": "polygon", "minzoom": 7,
     "color": (0.71, 0.09, 0.62, 1.0), "searchable": False},
    {"key": "radio", "title": "Radio stations (ISED licences)", "geom": "point", "minzoom": 7,
     "color": (0.80, 0.10, 0.10, 1.0), "searchable": True},
]
for _l in LAYERS:
    _l["file"] = os.path.join(DIR, _l["key"] + ".sqlite")
_BY_KEY = {l["key"]: l for l in LAYERS}
_local = threading.local()
_LO_ZOOM = {}
_ZCOL = {}


def file_of(key):
    own, given = _BY_KEY[key]["file"], os.path.join(GIVEN, key + ".sqlite")
    return own if os.path.exists(own) or not os.path.exists(given) else given


def _db(key):
    cache = getattr(_local, "dbs", None)
    if cache is None:
        cache = _local.dbs = {}
    path = file_of(key)
    try:
        st = os.stat(path)
    except OSError:
        return None
    ent = cache.get(key)
    if ent and ent[1] == (st.st_ino, st.st_mtime):
        return ent[0]
    if ent:
        ent[0].close()
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    db.execute("PRAGMA cache_size=-20000")
    meta = dict(db.execute("SELECT key, value FROM meta").fetchall())
    _LO_ZOOM[key] = (int(meta.get("lo_zoom", 10)), int(meta.get("mid_zoom", 0)))
    _ZCOL[key] = "r.minz" if any(c[1] == "minz" for c in db.execute("PRAGMA table_info(features_rtree)")) \
        else "f.minzoom"
    cache[key] = (db, (st.st_ino, st.st_mtime))
    return db


def available():
    return [l for l in LAYERS if os.path.exists(file_of(l["key"]))]


# the layers the Downloads page can bring: name on the map: (its file, what to get there)
_LAND, _SITES = "any province of Canada, Crown land and trails", "any province of Canada, Airports, harbours, parks"
FETCHED = {"atv": ("trails", _LAND), "snow": ("trails", _LAND), "crown": ("crown", _LAND), "airports": ("airports", _SITES), "harbours": ("harbours", _SITES), "protected": ("protected", _SITES),
           "radio": ("radio", "any province of Canada, Licensed radio stations"), "bathymetry": ("bathymetry", "a region on the coast, Sea depths")}
DEPTHS = os.path.expanduser("~/Maps/depths")


def missing(name):
    """Whether a layer of the map lives in a file, and that isn't here."""
    known = _BY_KEY.get(FETCHED.get(name, (name,))[0])
    return bool(known) and not os.path.exists(file_of(known["key"])) and not (name == "bathymetry" and glob.glob(DEPTHS + "/*.db"))


def offered(name):
    """A layer that isn't here and can't be downloaded either isn't offered."""
    return name in FETCHED or not missing(name)


def get_it(name):
    """What to say when such a layer is switched on. "" when it is here."""
    return "" if not missing(name) else f"This isn't on the device yet. It is under System, Downloads, {FETCHED[name][1]}." if name in FETCHED else "There is no data for this on the device."


def info(key):
    db = _db(key)
    return dict(db.execute("SELECT key, value FROM meta").fetchall()) if db else {}


def decode(blob):
    """rings-f32 blob -> [[(lat, lon), ...], ...]"""
    if not blob:
        return []
    out, i, n = [], 0, len(blob)
    while i < n:
        cnt = struct.unpack_from("<I", blob, i)[0]
        i += 4
        a = array("f")
        a.frombytes(blob[i:i + 8 * cnt])
        i += 8 * cnt
        out.append(list(zip(a[0::2], a[1::2])))
    return out


def _fold(s):
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower().strip()


def _feature(key, row, geom_blob=None, point=False):
    fid, kind, name, props, s, w, n, e = row[:8]
    f = {"id": fid, "key": key, "kind": kind, "name": name,
         "props": json.loads(props) if props else {}, "bbox": (s, w, n, e)}
    if point or geom_blob is None:
        f["geom"] = (s, w)
    else:
        f["geom"] = decode(geom_blob)
    return f


def query(key, s, w, n, e, zoom, limit=3000, kinds=None):
    db = _db(key)
    if db is None:
        return []
    point = _BY_KEY[key]["geom"] == "point"
    lo_z, mid_z = _LO_ZOOM.get(key, (10, 0))
    if point:
        col = "NULL"
    elif zoom < lo_z:
        col = "COALESCE(f.geom_lo, f.geom_mid, f.geom)" if mid_z else "COALESCE(f.geom_lo, f.geom)"
    elif zoom < mid_z:
        col = "COALESCE(f.geom_mid, f.geom)"
    else:
        col = "f.geom"
    sql = (f"SELECT f.id, f.kind, f.name, f.props, f.minlat, f.minlon, f.maxlat, f.maxlon, {col} "
           "FROM features_rtree r JOIN features f ON f.id = r.id "
           "WHERE r.minlat <= ? AND r.maxlat >= ? AND r.minlon <= ? AND r.maxlon >= ? AND " + _ZCOL[key] + " <= ?")
    args = [n, s, e, w, int(math.floor(zoom))]
    if kinds:
        sql += f" AND f.kind IN ({','.join('?' * len(kinds))})"
        args += list(kinds)
    sql += " ORDER BY f.minzoom LIMIT ?"
    args.append(limit)
    return [_feature(key, r, r[8], point) for r in db.execute(sql, args)]


def get(key, fid):
    db = _db(key)
    if db is None:
        return None
    r = db.execute("SELECT id, kind, name, props, minlat, minlon, maxlat, maxlon, geom FROM features WHERE id=?",
                   (fid,)).fetchone()
    return _feature(key, r, r[8], _BY_KEY[key]["geom"] == "point") if r else None


def search(text, limit=50, keys=None, near=None, quick=False):
    """quick: only names that begin with the text (a few ms), for suggestions while typing."""
    t = _fold(text)
    if len(t) < 2:
        return []
    like = "%" + t.replace("%", "").replace("_", "") + "%"
    results = []
    for l in LAYERS:
        if not l["searchable"] or (keys and l["key"] not in keys):
            continue
        db = _db(l["key"])
        if db is None:
            continue
        cols = "SELECT id, kind, name, props, minlat, minlon, maxlat, maxlon, search FROM features "
        # fast prefix lookup on the search index first, then a substring scan if needed
        rows = db.execute(cols + "WHERE search >= ? AND search < ? AND search <> '' ORDER BY minzoom LIMIT ?",
                          (t, t + "\uffff", limit * 20)).fetchall()
        if len(rows) < limit and not quick:
            seen = {r[0] for r in rows}
            rows += [r for r in db.execute(cols + "WHERE search LIKE ? ORDER BY minzoom LIMIT ?",
                                           (like, limit * 20)) if r[0] not in seen]
        for r in rows:
            nm = _fold(r[2])
            score = 0 if nm == t else 1 if nm.startswith(t) else 2 if (" " + t) in (" " + nm) else 3
            f = _feature(l["key"], r, point=True)
            f["score"] = score
            if near:
                f["dist_km"] = round(km_apart(*near, r[4], r[5]), 1)
            results.append(f)
    results.sort(key=lambda f: (f["score"], f.get("dist_km", 0)))
    return results[:limit]


def search_freq(mhz, tol=0.0015, limit=100, near=None, kinds=None):
    db = _db("radio")
    if db is None:
        return []
    sql = "SELECT DISTINCT id FROM freqs WHERE mhz BETWEEN ? AND ?"
    args = [mhz - tol, mhz + tol]
    if kinds:
        sql += f" AND kind IN ({','.join('?' * len(kinds))})"
        args += list(kinds)
    ids = [r[0] for r in db.execute(sql + " LIMIT 5000", args)]
    out = []
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for r in db.execute("SELECT id, kind, name, props, minlat, minlon, maxlat, maxlon FROM features "
                            f"WHERE id IN ({','.join('?' * len(chunk))})", chunk):
            f = _feature("radio", r, point=True)
            f["match"] = [q for q in f["props"].get("freqs", []) if abs(q["mhz"] - mhz) <= tol]
            if near:
                f["dist_km"] = round(km_apart(*near, *f["geom"]), 1)
            out.append(f)
    out.sort(key=lambda f: f.get("dist_km", 0) if near else min(abs(q["mhz"] - mhz) for q in f["match"] or [{"mhz": 0}]))
    return out[:limit]


if __name__ == "__main__":
    import sys
    import time
    for l in available():
        t = time.time()
        r = query(l["key"], 43.4, -79.9, 44.0, -78.9, 11)
        print(f"{l['key']:11s} {len(r):5d} features near Toronto z11 in {1000 * (time.time() - t):.0f} ms")
    if len(sys.argv) > 1:
        for f in search(" ".join(sys.argv[1:]), 10, near=(43.65, -79.38)):
            print(f["key"], f["kind"], f["name"], f["geom"], f.get("dist_km"))
