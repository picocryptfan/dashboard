"""House numbers from a newer edition: only the files that are older are made anew, and a bad edition never takes the place of a good one.
Everything in a folder of its own; nothing from the internet."""
import os
import sys
import tempfile
import time

home = tempfile.TemporaryDirectory()
os.environ["HOME"] = home.name
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pyarrow as pa  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402

import addresses_build  # noqa: E402
import addresses_fetch  # noqa: E402
import houses  # noqa: E402
import libraries  # noqa: E402
import packs  # noqa: E402
import regions  # noqa: E402

EDITION = "2026-12-16.0"
many, asked = [40], []


def fetched(region=None, folder=None, country="CA", state=None, say=None):
    """As addresses_fetch.main leaves it: a file of made-up houses."""
    os.makedirs(folder, exist_ok=True)
    asked.append((folder, state))
    n = many[0]
    pq.write_table(pa.table({"street": ["Main Street"] * n, "number": [str(i + 1) for i in range(n)], "city": ["Toronto"] * n,
                             "levels": [[{"value": "ON"}, {"value": "Toronto"}]] * n, "lon": [-79.38] * n, "lat": [43.65] * n}), f"{folder}/{EDITION}_x.parquet")
    return n


addresses_fetch.main, addresses_fetch.newest = fetched, lambda *_: EDITION
packs.room = lambda *_: None
day = time.mktime(time.strptime(EDITION[:10], "%Y-%m-%d"))
ontario = packs.address_db(regions.region("Ontario"))
said = []

assert libraries.addresses(said.append) == 0 and not asked, "what isn't here isn't fetched"
os.makedirs(os.path.dirname(ontario))
addresses_fetch.REGION = None
fetched(folder=home.name + "/first")
addresses_build.main(ontario, home.name + "/first/*.parquet")
asked.clear()
assert libraries.addresses(said.append) == 0 and not asked, "this edition is here"
os.utime(ontario, (day - 86400 * 30,) * 2)
many[0] = 45
assert libraries.addresses(said.append) == 1 and addresses_build.count(ontario) == 45 and asked[0][1] == "ON" and any("Ontario" in t for t in said), (asked, said)
assert libraries.addresses(said.append) == 0, "made anew: it is up to date"
os.utime(ontario, (day - 86400 * 30,) * 2)
many[0] = 9
try:
    libraries.addresses(said.append)
    raise SystemExit("an edition with a fifth of the houses was taken")
except ValueError as e:
    assert "the old one stays" in str(e), e
assert addresses_build.count(ontario) == 45 and not [f for f in os.listdir(os.path.dirname(ontario)) if f.endswith(".new")]

os.utime(ontario)
many[0] = 50                    # a region of one's own: its parts change with it, and only after the search file is whole
addresses_fetch.REGION = (-80, 43, -79, 44)
os.makedirs(addresses_fetch.FOLDER + "/parts")
open(addresses_fetch.FOLDER + "/parts/2026-11-18.0_x.parquet", "w").close()
addresses_build.build(houses.DB, [[("Main Street", "1", "Toronto", "ON", 43.65, -79.38)]])
os.utime(houses.DB, (day - 86400 * 30,) * 2)
assert libraries.addresses(said.append) == 1 and addresses_build.count(houses.DB) == 50
assert os.listdir(addresses_fetch.FOLDER + "/parts") == [f"{EDITION}_x.parquet"] and not os.path.exists(addresses_fetch.FOLDER + "/parts-new")
libraries.businesses = lambda say: "Up to date: edition of 2026-12-16"
assert libraries.places(said.append) == "Up to date: edition of 2026-12-16"
os.utime(houses.DB, (day - 86400 * 30,) * 2)
assert libraries.places(said.append) == "Up to date: edition of 2026-12-16. House numbers: 1 file made anew"
print("libraries tests: all passed")
