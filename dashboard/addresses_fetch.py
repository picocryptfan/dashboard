"""Fetches the street addresses of Canada in a region from Overture Maps (open data; in Canada mostly the National Address
Register of Statistics Canada). addresses_build.py makes the file for the search from them. A second start goes on where the
first one stopped. Usage: python3 addresses_fetch.py [west,south,east,north]"""
import glob
import gzip
import json
import os
import re
import sys
import time
import urllib.request
import zlib

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.fs as fs
import pyarrow.parquet as pq

import regional
import store

REGION = regional.get("PLACES", None)       # as in places_fetch.py
FOLDER = os.path.expanduser("~/Maps/addresses")
BUCKET = "overturemaps-us-west-2/release/"
WANT = ["street", "number", "postal_city", "address_levels", "country", "bbox"]


OPEN = "https://batch.openaddresses.io/api/data?layer=addresses&source=us/{}/"
FILE = "https://v2.openaddresses.io/batch-prod/job/{}/source.geojson.gz"


def registers(state):
    """The registers OpenAddresses has of a US state: the state's own if it is fresh and complete, otherwise all there are."""
    with urllib.request.urlopen(urllib.request.Request(OPEN.format(state.lower()), headers={"User-Agent": store.UA}), timeout=60) as r:
        all_ = [s for s in json.load(r) if s["source"].startswith(f"us/{state.lower()}/") and s["output"].get("output") and s.get("count")]
    whole = [s for s in all_ if s["name"] == "state" and s["source"].endswith("/statewide") and time.time() - time.mktime(time.strptime(s["updated"][:10], "%Y-%m-%d")) < 2 * 365 * 86400]
    if whole and whole[0]["count"] > 0.9 * sum(s["count"] for s in all_ if s is not whole[0]):
        return whole[:1]
    return sorted(all_, key=lambda s: (("state", "county", "city").index(s["name"]) if s["name"] in ("state", "county", "city") else 3, -s["count"]))


def marks(street, number, lat, lon):
    """One figure for each house, the same for the same house in two registers: from its street's short form, its number and about where it is."""
    import houses
    short = {s: zlib.crc32(houses.key(s or "").encode()) for s in set(street)}
    n = [int(m[0]) & 0xFFFFF if (m := re.match(r"\s*\d{1,9}", x or "")) else 0 for x in number]
    a = np.fromiter((short[s] for s in street), np.uint64, len(street)) * np.uint64(0x9E3779B97F4A7C15)
    b = (np.array(n, np.uint64) << np.uint64(32)) + (np.floor((np.asarray(lat) + 90) / 0.02).astype(np.uint64) << np.uint64(16)) + np.floor((np.asarray(lon) + 180) / 0.02).astype(np.uint64)
    return a ^ (b * np.uint64(0xC2B2AE3D27D4EB4F))


def fill(region, folder, state, say=None):
    """What Overture doesn't have of a US state, from the registers of its counties and cities (OpenAddresses) -> how many addresses more."""
    w, s, e, n = region
    known = [marks(t["street"].to_pylist(), t["number"].to_pylist(), t["lat"].to_numpy(), t["lon"].to_numpy())
             for t in (pq.read_table(p, columns=["street", "number", "lat", "lon"]) for p in sorted(glob.glob(f"{folder}/*.parquet")) if "/z-open" not in p)]
    known, total, all_ = np.unique(np.concatenate(known)) if known else np.array([], np.uint64), 0, registers(state)
    for no, r in enumerate(all_):
        if say:
            say(f"{no}/{len(all_)} registers of counties and cities, {total:,} addresses more")
        rows = {"street": [], "number": [], "city": [], "lat": [], "lon": []}
        with urllib.request.urlopen(urllib.request.Request(FILE.format(int(r["job"])), headers={"User-Agent": store.UA}), timeout=90) as a, gzip.open(a) as f:
            for line in f:
                try:
                    x = json.loads(line)
                    p, (lon, lat) = x["properties"], x["geometry"]["coordinates"][:2]
                except (ValueError, KeyError, TypeError):
                    continue
                if p.get("number") and p.get("street") and w <= lon <= e and s <= lat <= n:
                    for k, v in (("street", p["street"]), ("number", p["number"]), ("city", (p.get("city") or "").split(" / ")[0]), ("lat", lat), ("lon", lon)):
                        rows[k].append(v)
        if not rows["street"]:
            continue
        m = marks(rows["street"], rows["number"], rows["lat"], rows["lon"])
        _, first = np.unique(m, return_index=True)
        new = np.sort(first[~np.isin(m[first], known)])
        known = np.union1d(known, m[new])
        if len(new):
            t = pa.table({**rows, "levels": pa.array([[{"value": state}]] * len(m), pa.list_(pa.struct([("value", pa.string())])))}).take(pa.array(new))
            part = f"{folder}/z-open-{no:03d}.parquet"
            pq.write_table(t, part + ".new", compression="zstd")
            os.replace(part + ".new", part)
            total += len(new)
    return total


def newest(s3=None):
    """The newest edition of Overture Maps: "2026-12-16.0"."""
    s3 = s3 or fs.S3FileSystem(anonymous=True, region="us-west-2")
    return max(os.path.basename(f.path) for f in s3.get_file_info(fs.FileSelector(BUCKET)) if f.type == fs.FileType.Directory)


def main(region=REGION, folder=FOLDER + "/parts", country="CA", state=None, say=None):
    """-> how many addresses came. state: only this one of the country's (the first level of the address)."""
    os.makedirs(folder, exist_ok=True)
    s3 = fs.S3FileSystem(anonymous=True, region="us-west-2")
    release = newest(s3)
    w, s, e, n = region
    total, files = 0, s3.get_file_info(fs.FileSelector(f"{BUCKET}{release}/theme=addresses/type=address/"))
    for no, f in enumerate(files):
        if say:
            say(f"{no}/{len(files)} files looked through, {total:,} addresses")
        if not f.path.endswith(".parquet"):
            continue
        q = pq.ParquetFile(s3.open_input_file(f.path), pre_buffer=True)
        m = q.metadata
        col = {m.schema.column(i).path: i for i in range(m.num_columns)}

        def inside(g):
            a = {k: m.row_group(g).column(col["bbox." + k]).statistics for k in ("xmin", "xmax", "ymin", "ymax")}
            c = m.row_group(g).column(col["country"]).statistics
            return a["xmin"].min <= e and a["xmax"].max >= w and a["ymin"].min <= n and a["ymax"].max >= s and (not c or c.min <= country <= c.max)
        groups = [g for g in range(m.num_row_groups) if inside(g)]
        for i in range(0, len(groups), 8):
            part = f"{folder}/{release}_{os.path.basename(f.path)[:10]}_{groups[i]:05d}.parquet"
            if os.path.exists(part):
                total += pq.read_metadata(part).num_rows
                continue
            t = q.read_row_groups(groups[i:i + 8], columns=WANT, use_threads=False)
            b = t["bbox"].combine_chunks()
            b = b if isinstance(b, pa.StructArray) else b.chunk(0)
            x, y = b.field("xmin"), b.field("ymin")
            t = pa.table({"street": t["street"], "number": t["number"], "city": t["postal_city"], "levels": t["address_levels"], "lon": x, "lat": y, "country": t["country"]})
            t = t.filter(pc.and_(pc.equal(t["country"], country), pc.and_(pc.and_(pc.greater_equal(t["lon"], w), pc.less_equal(t["lon"], e)),
                                                                     pc.and_(pc.greater_equal(t["lat"], s), pc.less_equal(t["lat"], n))))).drop(["country"])
            if state:
                t = t.filter(pa.array([bool(x) and x[0]["value"] == state for x in t["levels"].to_pylist()], pa.bool_()))
            pq.write_table(t, part + ".new", compression="zstd")
            os.replace(part + ".new", part)
            total += t.num_rows
            print(time.strftime("%H:%M:%S"), os.path.basename(part), t.num_rows, "so far", total, flush=True)
            time.sleep(0.4)                     # leave some of the line to others
    for p in glob.glob(f"{folder}/*"):           # what an older edition left: mixed in, it would bring back houses that are gone
        if not os.path.basename(p).startswith((release, "z-open")):
            os.unlink(p)
    open(f"{folder}/{release}.done", "w").close()
    print("done", total)
    return total


if __name__ == "__main__":
    if len(sys.argv) < 2 and not REGION:
        sys.exit("which region? west,south,east,north")
    main(tuple(map(float, sys.argv[1].split(","))) if len(sys.argv) > 1 else REGION)
