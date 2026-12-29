"""Fetches businesses and other places of a region from Overture Maps (open data, https://overturemaps.org) for use without
internet. places_build.py makes the search index from them. Run it again for newer data: a new release comes out every month.
Usage: python3 places_fetch.py [west,south,east,north]"""
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pyarrow.compute as pc
import pyarrow.fs as fs
import pyarrow.parquet as pq

import regional

REGION = regional.get("PLACES", None)       # west, south, east, north: our own part of the world, if there is one; others are added one by one (packs.py)
FOLDER = os.path.expanduser("~/Maps/places")
BUCKET = "overturemaps-us-west-2/release/"
WANT = ["names.primary", "basic_category", "taxonomy", "confidence", "websites", "phones", "addresses", "operating_status", "brand.names.primary",
        "bbox"]


def main(region=REGION, kind="overture"):
    """kind: "overture" for our own part of the world, "region" for one that was added to it (packs.py)."""
    os.makedirs(FOLDER, exist_ok=True)
    s3 = fs.S3FileSystem(anonymous=True, region="us-west-2")
    release = max(os.path.basename(f.path) for f in s3.get_file_info(fs.FileSelector(BUCKET)) if f.type == fs.FileType.Directory)
    box = "_".join(f"{v:g}" for v in region)
    out = f"{FOLDER}/{kind}-{release}_{box}.parquet"
    if os.path.exists(out):
        print("Already the newest:", out)
        return
    files = [f.path for f in s3.get_file_info(fs.FileSelector(f"{BUCKET}{release}/theme=places/type=place/")) if f.path.endswith(".parquet")]
    w, s, e, n = region

    def groups(path):
        """The parts of a file that hold places in the region: each part says how far it reaches."""
        md = pq.ParquetFile(s3.open_input_file(path)).metadata
        col = {md.schema.column(i).path: i for i in range(md.num_columns)}
        for g in range(md.num_row_groups):
            lo = lambda k: md.row_group(g).column(col[f"bbox.{k}"]).statistics.min      # noqa: E731, B023
            hi = lambda k: md.row_group(g).column(col[f"bbox.{k}"]).statistics.max      # noqa: E731, B023
            if lo("xmin") <= e and hi("xmax") >= w and lo("ymin") <= n and hi("ymax") >= s:
                yield path, g

    with ThreadPoolExecutor(4) as pool:
        todo = [x for part in pool.map(lambda p: list(groups(p)), files) for x in part]
    print(f"Release {release}: {len(todo)} parts to fetch", flush=True)

    def fetch(job):
        for wait in (5, 20, 60, None):
            try:
                t = pq.ParquetFile(s3.open_input_file(job[0])).read_row_group(job[1], columns=WANT)
                x, y = pc.struct_field(t["bbox"], "xmin"), pc.struct_field(t["bbox"], "ymin")
                return t.filter(pc.and_(pc.and_(pc.greater_equal(x, w), pc.less_equal(x, e)), pc.and_(pc.greater_equal(y, s), pc.less_equal(y, n))))
            except OSError:
                if wait is None:
                    raise
                time.sleep(wait)
    rows, writer = 0, None
    with ThreadPoolExecutor(3) as pool:
        for i, t in enumerate(pool.map(fetch, todo)):
            writer = writer or pq.ParquetWriter(out + ".part", t.schema, compression="zstd")
            writer.write_table(t)
            rows += t.num_rows
            if i % 20 == 0:
                print(f"{i + 1}/{len(todo)} parts, {rows:,} places", flush=True)
    writer.close()
    os.replace(out + ".part", out)
    for old in os.listdir(FOLDER):
        if (old.startswith("overture-") if kind == "overture" else re.fullmatch(rf"region-[^_]+_{re.escape(box)}\.parquet", old)) and f"{FOLDER}/{old}" != out:
            os.remove(f"{FOLDER}/{old}")
    print(f"Done: {rows:,} places in {out}")


if __name__ == "__main__":
    if len(sys.argv) < 2 and not REGION:
        sys.exit("which region? west,south,east,north")
    main(tuple(float(v) for v in sys.argv[1].split(",")) if len(sys.argv) > 1 else REGION)
