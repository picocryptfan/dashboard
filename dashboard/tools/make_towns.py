"""Makes towns.csv: the cities, towns and villages of Canada as the government lists them (Canadian Geographical Names Database, Natural Resources Canada, Open Government
Licence - Canada). The street map calls them all "administrative area", so the search needs this list; places_build.py puts it in.
  python3 tools/make_towns.py cgn_canada_csv_eng.zip     from ftp.cartes.canada.ca/pub/nrcan_rncan/vector/geobase_cgn_toponyme/prov_csv_eng/ (16 MB)"""
import csv
import io
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from places import MERGED  # noqa: E402
from places_build import PROV  # noqa: E402


def kind(code, generic, name, prov):
    """"city", "town", "village", or None for what isn't a place to go to: counties, districts, reserves' offices."""
    if code == "unp":
        return MERGED[name] if name in MERGED and prov == "Nova Scotia" and generic in ("Community", "Urban Community", "Town") else None
    if generic == "City":
        return "city"
    if code in ("city", "town") or code == "mun1" and (generic in ("District Municipality", "Resort Municipality") and "," not in name or name in ("Jasper", "Strathcona County")):
        return "town"
    return "village" if code in ("vilg", "ham") and not generic.startswith("Regional") else None


def main(path):
    z = zipfile.ZipFile(path)
    seen, rows = set(), []
    for r in csv.DictReader(io.TextIOWrapper(z.open(next(n for n in z.namelist() if n.endswith(".csv"))), encoding="utf-8-sig")):
        prov, name = r["Province - Territory"] or "", " ".join(r["Geographical Name"].split())
        k = kind((r["Concise Code"] or "").lower(), r["Generic Term"] or "", name, prov)
        if k and r["CGNDB ID"] not in seen:
            seen.add(r["CGNDB ID"])
            rows.append((name, k, PROV.get(prov.lower().replace(" ", "-"), prov), f"{float(r['Latitude']):.5f}", f"{float(r['Longitude']):.5f}"))
    with open(f"{HERE}/towns.csv", "w", encoding="utf8", newline="") as f:
        csv.writer(f, delimiter=";", lineterminator="\n").writerows(sorted(rows, key=lambda r: (r[2], r[0])))
    print(f"{len(rows):,} cities, towns and villages")


if __name__ == "__main__":
    main(sys.argv[1])
