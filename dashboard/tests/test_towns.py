"""The search of somebody who has only what the dashboard downloads: no names file and no street map. Found missing on 29 December 2026, when a whole province was fetched
into an empty home folder for the first time: the build of the search ended with an error."""
import os
import sys
import tempfile

home = tempfile.TemporaryDirectory()
os.environ["HOME"] = home.name
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import pyarrow as pa  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402

import places  # noqa: E402
import places_build  # noqa: E402
import search  # noqa: E402
from run_tests import run_all  # noqa: E402

FOLDER = f"{home.name}/Maps/places"
os.makedirs(FOLDER)


def shop(name, cat, lat, lon, town, region, street):
    return {"names": {"primary": name}, "basic_category": cat, "taxonomy": {"primary": cat}, "confidence": 0.95, "websites": None, "phones": ["+14165550100"], "addresses": [
        {"freeform": street, "locality": town, "region": region, "country": region[:2]}], "operating_status": "open", "brand": {"names": None}, "bbox": {"xmin": lon, "ymin": lat}}


def build(box, shops, towns=""):
    for f in os.listdir(FOLDER):
        os.remove(f"{FOLDER}/{f}")
    pq.write_table(pa.Table.from_pylist(shops), f"{FOLDER}/region-2026-12-16.0_{box}.parquet")
    if towns:
        with open(f"{FOLDER}/towns-2026-12-16.0_{box}.csv", "w", encoding="utf8") as f:
            f.write(towns)
    places_build.main()
    places._local.__dict__.clear()


TORONTO = 43.6532, -79.3832


def test_a_province():
    build("-95.2_41.6_-74.3_56.9", [shop("Example Animal Hospital", "veterinarian", 43.6535, -79.3835, "Toronto", "CA-ON", "1 Queen St W"),
                                    shop("St. Example's Hospital", "hospital", 43.70, -79.40, "Toronto", "CA-ON", "2 Bond St")])
    res, err = search.find("toronto", TORONTO)
    assert not err and res[0]["title"] == "Toronto" and res[0]["type"] == "city", res
    assert search.find("ottawa", TORONTO)[0][0]["type"] == "city" and search.find("whistler", TORONTO)[0][0]["type"] == "town"
    res = search.find("hospital", TORONTO)[0]
    assert [r["type"] for r in res[:2]] == ["hospital", "vet"], "the animal hospital comes before the one for people"
    assert search.town_at(*TORONTO)[0] == "Toronto, ON" and search.town_at(75.0, -45.0) is None


def test_another_country():
    build("4.7_52.2_5.1_52.5", [shop("Example Bakery", "bakery", 52.37, 4.89, "Amsterdam", "NL-NH", "Damrak 1")],
          "Amsterdam;city;NL;52.37308;4.89245\nAmstelveen;town;NL;52.30807;4.85733\n")
    res, _ = search.find("amsterdam", (52.37, 4.9))
    assert res[0]["title"] == "Amsterdam" and res[0]["type"] == "city", res
    assert not [r for r in search.find("toronto", (52.37, 4.9))[0] if r["type"] == "city"], "the towns of Canada in the search of somebody in Europe"
    assert search.town_at(52.31, 4.86)[0] == "Amstelveen, NL"
    assert "St. John's" in {t[0] for t in places.towns() if t[2] == "NL"}, "Newfoundland and the Netherlands have the same two letters"


def test_the_list_itself():
    all_ = list(places.towns())
    assert 3000 < len(all_) < 3500 and {k for _n, k, *_ in all_} == {"city", "town", "village"}
    assert {p for _n, _k, p, *_ in all_} == {"AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT"}
    big = {n for n, k, *_ in all_ if k != "village"}
    assert not places.BIG - big, places.BIG - big


if __name__ == "__main__":
    run_all(globals(), "towns")
