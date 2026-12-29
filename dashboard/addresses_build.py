"""Makes ~/Maps/addresses/addresses.db for the search from what addresses_fetch.py brought. Usage: python3 addresses_build.py [out.db]"""
import glob
import os
import re
import sqlite3
import sys

import pyarrow.parquet as pq

import houses

PROVINCES = set("AB BC MB NB NL NS NT NU ON PE QC SK YT".split())
PARTS = os.path.expanduser("~/Maps/addresses/parts/*.parquet")


def read(parts):
    """The rows (street, number, town, state or province, lat, lon) of each file from addresses_fetch.py."""
    for p in sorted(glob.glob(parts)):
        t = pq.read_table(p).to_pydict()
        yield [(street, number, *where(city, levels), lat, lon) for street, number, city, levels, lon, lat in zip(t["street"], t["number"], t["city"], t["levels"], t["lon"], t["lat"])]


def where(city, levels):
    """(town, state or province) from an address's levels, which every country fills in its own way."""
    v = [x["value"] or "" for x in levels or ()]
    if len(v) > 1:
        return v[-1], v[0]
    if not v or v[0] in PROVINCES:
        return "", v[0] if v else ""
    return (city or "", v[0]) if re.fullmatch("[A-Z]{2}", v[0]) else (city or v[0], "")


def name(street, prov):
    """As on the sign. Many registers are in capitals ("VIA DEL MARE", "N MAIN ST"): only in Canada's do they mark the kind of street."""
    if prov in PROVINCES:
        return houses.pretty(street, prov)
    w = [houses.title(x) if x.isupper() and len(x) > 1 else x for x in street.split()]
    if len(w) > 1 and w[-1].lower().rstrip(".") in houses.FULL:
        w[-1] = houses.FULL[w[-1].lower().rstrip(".")]
        if len(w) > 2:
            w[0] = houses.SIDE.get(w[0].upper(), w[0])
    return " ".join(w)


def count(path):
    """How many houses a file has."""
    try:
        d = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return d.execute("select count(*) from house").fetchone()[0]
        finally:
            d.close()
    except sqlite3.Error:
        return 0


def build(out, tables):
    """Writes the file from rows as read() gives them -> how many houses. One that has far fewer than the file before doesn't take its place."""
    new = out + ".new"
    if os.path.exists(new):
        os.unlink(new)
    d = sqlite3.connect(new)
    d.executescript("pragma journal_mode=off; pragma synchronous=off; pragma cache_size=-60000;"
                    "create table street(id integer primary key, name text, key text, town text, place text, prov text, lat real, lon real, n int);"
                    "create table house(street int, number int, more text, lat int, lon int, primary key(street, number, more)) without rowid;")
    ids, sums = {}, {}
    for table in tables:
        rows, last, sid = [], None, None
        for street, number, town, prov, lat, lon in table:
            m = re.match(r"\s*(\d{1,9})(?!\d)\s*(.*)", number or "")
            if not m or not street:
                continue
            k = street, town, prov
            if k != last:
                last, sid = k, ids.setdefault(k, len(ids) + 1)
            a = sums.setdefault(sid, [0, 0.0, 0.0])
            a[0] += 1
            a[1] += lat
            a[2] += lon
            rows.append((sid, int(m[1]), m[2].strip().upper(), round(lat * 1e5), round(lon * 1e5)))
        d.executemany("insert or ignore into house values(?,?,?,?,?)", rows)
        print(len(rows), len(ids), flush=True)
    named = ((i, name(s, prov), town, prov, sums[i][1] / sums[i][0], sums[i][2] / sums[i][0], sums[i][0]) for (s, town, prov), i in ids.items())
    d.executemany("insert into street values(?,?,?,?,?,?,?,?,?)", ((i, s, houses.key(s), houses.plain(town), houses.title(town), prov, la, lo, n) for i, s, town, prov, la, lo, n in named))
    d.executescript("create index street_key on street(key); create index street_town on street(town); create index street_at on street(lat, lon); analyze;")
    d.commit()
    n = d.execute("select count(*) from house").fetchone()[0]
    print(n, "houses on", len(ids), "streets")
    d.close()
    if n < 0.8 * (before := count(out)):
        os.unlink(new)
        raise ValueError(f"the new edition has only {n:,} addresses instead of {before:,}; the old one stays")
    os.replace(new, out)
    return n


def main(out=houses.DB, parts=PARTS):
    return build(out, read(parts))


if __name__ == "__main__":
    main(*sys.argv[1:2])
