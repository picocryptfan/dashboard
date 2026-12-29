"""Brings the offline libraries up to date, when asked on the Downloads page: `python3 libraries.py signals` or `places`."""
import glob
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tarfile
import time
import urllib.request

import sigid
import store

CACHE = os.path.expanduser("~/.cache/gridsquare")
AGENT = {"User-Agent": "TruckDashboard/1.0 (personal ham radio tablet; low volume)"}
INFO = "https://raw.githubusercontent.com/AresValley/Artemis/HEAD/config/release-info.json"
FROM = "https://github.com/AresValley/Artemis-Database/releases/download/"


def signals(say):
    """The Signal Identification Wiki as packed by the Artemis project: about 300 MB."""
    with urllib.request.urlopen(urllib.request.Request(INFO, headers=AGENT), timeout=30) as r:
        new = json.load(r)["sigID_DB"]
    have = version()
    if have and have >= new["version"]:
        return f"Up to date: version {have}, {len(sigid.library())} signals"
    if not new["url"].startswith(FROM) or not 1e6 < new["total_bytes"] < 2e9:
        raise ValueError("the project's list names an unexpected address")
    if shutil.disk_usage(os.path.expanduser("~")).free < 4 * new["total_bytes"]:
        raise OSError("not enough free disk space")
    raw = f"{sigid.HOME}/raw/{new['version']}.tar"
    os.makedirs(os.path.dirname(raw), exist_ok=True)
    seen, check = 0, hashlib.sha256()
    with urllib.request.urlopen(urllib.request.Request(new["url"], headers=AGENT), timeout=60) as r, open(raw + ".part", "wb") as f:
        while b := r.read(1 << 20):
            f.write(b)
            check.update(b)
            seen += len(b)
            say(f"Downloading {seen // 1_000_000:,}/{new['total_bytes'] // 1_000_000:,} MB")
    if check.hexdigest() != new["sha256_hash"]:
        os.unlink(raw + ".part")
        raise ValueError("the download is damaged; try again")
    say("Unpacking")
    fresh = f"{sigid.HOME}/db.new"
    shutil.rmtree(fresh, ignore_errors=True)
    with tarfile.open(raw + ".part") as t:
        t.extractall(fresh, filter="data")
    os.unlink(raw + ".part")
    old = f"{sigid.HOME}/db.old"
    shutil.rmtree(old, ignore_errors=True)
    if os.path.exists(f"{sigid.HOME}/db"):
        os.rename(f"{sigid.HOME}/db", old)
    os.rename(fresh, f"{sigid.HOME}/db")
    say("Listening to all the recordings, so that sounds can be compared (some minutes)")
    n = sigid.make_prints()
    shutil.rmtree(old, ignore_errors=True)
    return f"Up to date: version {new['version']}, {len(sigid.library())} signals, {n} pieces of recordings"


def version():
    try:
        c = sqlite3.connect(f"file:{sigid.DB}?mode=ro", uri=True)
        try:
            return c.execute("SELECT version FROM info").fetchone()[0]
        finally:
            c.close()
    except (sqlite3.Error, TypeError):
        return None


def older(path, edition):
    """Whether a file was made before this edition ("2026-12-16.0") came out; it takes a day or two until it is there."""
    day = time.mktime(time.strptime(edition[:10], "%Y-%m-%d"))
    return os.path.exists(path) and os.path.getmtime(path) < day + 2 * 86400


def addresses(say):
    """House numbers from the same source: the files that are here, each from the newest edition. The old one stays until the new one is whole."""
    import addresses_build
    import addresses_fetch
    import houses
    import packs
    import regions
    edition = addresses_fetch.newest()
    done = 0
    if addresses_fetch.REGION and older(houses.DB, edition):
        parts, fresh = f"{addresses_fetch.FOLDER}/parts", f"{addresses_fetch.FOLDER}/parts-new"
        addresses_fetch.main(folder=fresh, say=lambda t: say(f"House numbers: {t}"))
        say("House numbers: building the search")
        addresses_build.main(houses.DB, fresh + "/*.parquet")
        shutil.rmtree(parts, ignore_errors=True)
        os.rename(fresh, parts)
        done += 1
    for name in [n for all_ in regions.groups().values() for n in all_]:
        if older(packs.address_db(regions.region(name)), edition):
            packs.get(name, "addresses", say=say)
            done += 1
    return done


def places(say):
    """Businesses and house numbers from Overture Maps; a new edition comes out every month."""
    said = businesses(say)
    n = addresses(say)
    return said if not n else f"{said}. House numbers: {n} {'files' if n > 1 else 'file'} made anew" if said.startswith("Up") else f"House numbers: {n} {'files' if n > 1 else 'file'} made anew"


def businesses(say):
    import places_build
    import places_fetch
    if not places_fetch.REGION:             # only what was added (packs.py)
        added = {os.path.basename(f)[:-8].split("_", 1)[1] for f in glob.glob(f"{places_fetch.FOLDER}/region-*_*.parquet")}
        if not added:
            return "Nothing to update yet: add a region first, under Get maps"
        for i, box in enumerate(sorted(added), 1):
            say(f"Downloading the newest edition, {i} of {len(added)}")
            places_fetch.main(tuple(map(float, box.split("_"))), "region")
        say("Building the search index (about 10 minutes)")
        places_build.main()
        return "Up to date"
    before = set(glob.glob(f"{places_fetch.FOLDER}/overture-*.parquet"))
    say("Downloading the newest edition (about 110 MB)")
    places_fetch.main()
    new = set(glob.glob(f"{places_fetch.FOLDER}/overture-*.parquet")) - before
    if new:
        say("Building the search index (about 10 minutes)")
        places_build.main()
        for f in before:                    # the edition before
            os.unlink(f)
    edition = os.path.basename(max(new or before)).split("_")[0].removeprefix("overture-")
    return f"Up to date: edition of {edition}"


if __name__ == "__main__":
    what = sys.argv[1]
    status = f"{CACHE}/library-{what}.status"
    try:
        store.write_status(status, {"signals": signals, "places": places}[what](lambda m: store.write_status(status, m)))
    except Exception as e:                  # no internet, no space: said on the page, the old one stays in use
        store.write_status(status, f"Not updated: {e}")
        raise SystemExit(1)
