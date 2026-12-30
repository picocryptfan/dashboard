"""fuels.json: which stations of Canada are known to sell diesel, and who fills propane cylinders; given/fuels-us.json.xz: the same for the United States.
Made by hand now and then, not by the dashboard: the map server allows single queries, not programs that ask it again and again.

  python3 -I make_fuels.py osm.json lpg.json ../fuels.json
  python3 -I make_fuels.py osm.json lpg.json ../given/fuels-us.json.xz        (United States: for them only the stations that have fuel:diesel, fuel:HGV_diesel, fuel:propane or fuel:lpg)
osm.json: all amenity=fuel and shop=gas of a country with their tags, asked once at overpass-api.de (OpenStreetMap contributors, ODbL)
lpg.json: api/alt-fuel-stations/v1.json?fuel_type=LPG&country=CA&status=E&access=public at developer.nlr.gov (US Department of Energy with Natural Resources Canada)

An entry: [lat, lon, marks, name, address, phone, hours]; in the American file only the first three where no propane is filled. marks: d sells diesel, n doesn't, p fills propane cylinders or tanks
"""
import json
import lzma
import os
import sys

osm, lpg, out = sys.argv[1:4]
rows = []
for e in json.load(open(osm))["elements"]:
    t, at = e["tags"], e.get("center") or e
    yes = {k[5:].lower() for k, v in t.items() if k.startswith("fuel:") and v in ("yes", "only")}
    no = {k[5:].lower() for k, v in t.items() if k.startswith("fuel:") and v == "no"}
    diesel = {"diesel", "hgv_diesel", "gtl_diesel", "taxfree_diesel"}
    marks = ("d" if yes & diesel else "n" if "diesel" in no else "") + ("p" if yes & {"propane", "lpg"} or t.get("fuel") == "propane" else "")
    if marks:
        rows.append([round(at["lat"], 5), round(at["lon"], 5), marks, t.get("name") or t.get("brand") or "", " ".join(x for x in (t.get("addr:housenumber"), t.get("addr:street")) if x), t.get("phone") or "", ""])
for s in json.load(open(lpg))["fuel_stations"]:
    where = f"{s['street_address'] or ''}, {s['city']} {s['state']}".strip(" ,")
    hours = (s["access_days_time"] or "").strip()
    if s["access_detail_code"] == "CALL":
        hours = ("Call first. " + hours).strip()
    rows.append([round(s["latitude"], 5), round(s["longitude"], 5), "p", s["station_name"], where, (s["station_phone"] or "").split(" ")[0], hours[:120]])
rows.sort()
if out.endswith(".xz"):                     # the question to the map was a box: only what lies in the country itself
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import borders
    import regions
    rows = [r if "p" in r[2] else r[:3] for r in rows if borders.region_at(*r[:2]) in regions.STATES]
with (lzma.open(out, "wt", encoding="utf8", preset=9) if out.endswith(".xz") else open(out, "w")) as f:
    f.write("[" + ",\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":") if out.endswith(".xz") else None) for r in rows) + "]\n")
print(len(rows), "stations;", {m: sum(m in r[2] for r in rows) for m in "dnp"})
