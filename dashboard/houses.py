"""Every civic address of our part of Canada with its place, offline: the National Address Register of Statistics Canada, through
Overture Maps (addresses_fetch.py, addresses_build.py)."""
import glob
import math
import os
import re
import sqlite3
import threading
import time

from places import fold

DB = os.path.expanduser("~/Maps/addresses/addresses.db")
_local, _seen = threading.local(), [-9.0, []]
FIRST = {"rue", "avenue", "av", "ave", "boul", "boulevard", "ch", "chemin", "place", "rang", "route", "rte", "montee", "cote", "allee", "impasse", "autoroute", "ruelle", "croissant", "terrasse", "passage",
         "quai", "sentier", "cercle", "carre", "cours", "promenade", "prom", "voie", "desserte", "domaine", "faubourg", "parc", "pointe", "esplanade", "ile", "quartier", "villas"}
FULL = {"av": "Avenue", "boul": "Boulevard", "ch": "Chemin", "rte": "Route", "prom": "Promenade", "st": "Street", "rd": "Road", "dr": "Drive", "ave": "Avenue", "crt": "Court", "cres": "Crescent", "blvd": "Boulevard",
        "hwy": "Highway", "ln": "Lane", "pl": "Place", "terr": "Terrace", "trl": "Trail", "sq": "Square", "pky": "Parkway", "cir": "Circle", "hts": "Heights", "montee": "Montée", "cote": "Côte", "allee": "Allée", "carre": "Carré",
        "ile": "Île"}
SIDE = {"N": "North", "S": "South", "E": "East", "W": "West", "O": "Ouest", "NE": "Northeast", "NW": "Northwest", "SE": "Southeast", "SW": "Southwest", "NO": "Nord-Ouest", "SO": "Sud-Ouest"}
SHORT = {"st": "saint", "ste": "sainte"}


def files():
    """Our own register, and those of regions that were added (packs.py)."""
    now = time.monotonic()
    if now - _seen[0] > 5:
        _seen[:] = now, sorted(glob.glob(os.path.join(os.path.dirname(DB), "addresses*.db")), key=lambda p: (p != DB, p))
    return _seen[1]


def db(path):
    try:
        made = os.stat(path).st_mtime_ns
    except OSError:
        return None
    had = _local.__dict__.setdefault("open", {})
    if path not in had or had[path][0] != made:
        had[path] = made, sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
    return had[path][1]


def every(sql, args):
    """The rows from all the files; a street's number becomes (file, number)."""
    out = []
    for p in files():
        d = db(p)
        out += [((p, r[0]), *r[1:]) for r in d.execute(sql, args)] if d else []
    return out


def ok():
    return bool(files())


def title(t):
    """"PORT COLBORNE" -> "Port Colborne"."""
    return re.sub(r"[^\W\d_]+(?:'s\b)?", lambda m: m[0].capitalize(), t or "")


def plain(t):
    t = re.sub(r"\W+", " ", fold(t or "")).strip()
    return " ".join(SHORT.get(w, w) for w in t.split())


def pretty(s, prov=""):
    """As on the sign: "Principale RUE" -> "Rue Principale", "South ST" -> "South Street", "Laurier BOUL O" -> "Boulevard Laurier Ouest"."""
    w = s.split()
    side = ""
    if len(w) > 1 and w[-1] in SIDE:
        side = w.pop()
    if len(w) > 1 and w[-1].isupper() and len(w[-1]) > 1:
        kind = fold(w[-1])
        full = FULL.get(kind, w[-1].capitalize())
        french = kind in FIRST and not re.match(r"\d+(?:e|re|er)\b", s, re.I) and not (prov != "QC" and kind in ("ave", "place", "route", "passage") and not re.search(r"[éèêàôîç]|\b(?:du|de|des|la|le|les|saint|sainte)\b|-", s, re.I))
        w = [full, *w[:-1]] if french else [*w[:-1], full]
        if side and french:
            side = {"N": "Nord", "S": "Sud", "E": "Est", "W": "Ouest"}.get(side, SIDE[side])
    elif len(w) > 1 and fold(w[0]) in FULL and w[0].isupper():
        w[0] = FULL[fold(w[0])]
    if len(w) > 1:                          # "Rue Du Sault" -> "Rue du Sault"
        w = [w[0], *[x.lower() if x in ("Du", "De", "Des", "La", "Le", "Les", "Of", "The", "Aux", "Au") else x for x in w[1:]]]
    return " ".join([*w, SIDE.get(side, side)] if side else w)


def shown(name):
    """The register writes "boul. Saint-Laurent" and "rue Principale": as on the sign and as it is said, "Boulevard Saint-Laurent"."""
    w = name.split(" ")
    k = fold(w[0]).rstrip(".")
    if len(w) > 1 and (w[0].endswith(".") or w[0].islower()) and k in FIRST:
        w[0] = FULL.get(k, w[0].rstrip(".").capitalize())
    return " ".join(w)


def key(s):
    """The words of a street that tell it from others, in the order of the alphabet: for the index."""
    from search import _core
    return " ".join(sorted(_core(pretty(s))))


def km(a, b):
    return math.hypot(a[0] - b[0], (a[1] - b[1]) * math.cos(math.radians(a[0]))) * 111.2


def streets(want, at=None, reach=30):
    """[(id, name, place, prov, lat, lon)] of the streets with this key: around a point, or everywhere."""
    r = every("select id, name, place, prov, lat, lon, town from street where key = ?", (want,))
    if at:
        r = [x for x in r if km(at, x[4:6]) < reach]
    return r


def beginning(want, at, reach=60, limit=12):
    """Streets near by whose key begins like this, while one is typing."""
    r = every("select id, name, place, prov, lat, lon, town from street where key >= ? and key < ? and lat between ? and ? and lon between ? and ?",
                  (want, want + "\uffff", at[0] - reach / 111.2, at[0] + reach / 111.2, at[1] - reach / 75, at[1] + reach / 75))
    return sorted(r, key=lambda x: km(at, x[4:6]))[:limit]


def around(at, reach=15, town=None):
    """The keys of the streets of a town, to find one that sounds alike."""
    r = every("select id, key, name, place, prov, lat, lon, town from street where lat between ? and ? and lon between ? and ?",
                  (at[0] - reach / 111.2, at[0] + reach / 111.2, at[1] - reach / 75, at[1] + reach / 75))
    r = [(x[1], x[0], *x[2:]) for x in r]
    return [x for x in r if town and x[7] == plain(town)] or r


def find(number, street):
    """The house, or the nearest number on that street -> (lat, lon, number), or None. street: its (file, id)."""
    m = re.match(r"(\d+)\s*(\w*)", number)
    no, more, d, street = int(m[1]), m[2].upper(), db(street[0]), street[1]
    if not d:
        return None
    r = d.execute("select lat, lon, number from house where street = ? and number = ? order by more != ?, more limit 1", (street, no, more)).fetchone()
    if not r:
        r = min(d.execute("select * from (select lat, lon, number from house where street = ? and number < ? order by number desc limit 3)", (street, no)).fetchall()
                + d.execute("select * from (select lat, lon, number from house where street = ? and number > ? order by number limit 3)", (street, no)).fetchall(),
                key=lambda x: abs(x[2] - no) + (x[2] - no) % 2 * 0.5, default=None)
    return (r[0] / 1e5, r[1] / 1e5, r[2]) if r else None
