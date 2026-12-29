"""Makes marine_zones.json: the outlines of all marine forecast areas of Canada, for marine_radio.py and the map.
Usage: python3 -I tools/make_marine_zones.py ANSWER.json     ANSWER: https://api.weather.gc.ca/collections/marineweather-realtime/items?f=json&limit=300"""
import json
import os
import re
import sys
import time

zones = {}
with open(sys.argv[1]) as f:
    for z in json.load(f)["features"]:
        name = ((z["properties"].get("area") or {}).get("value") or {}).get("en")
        if name:
            half = re.fullmatch(r"(.+) - (\w+ (?:half|basin))", name)
            rings = [[[round(la, 3), round(lo, 3)] for lo, la in ring[:-1]] for ring in z["geometry"]["coordinates"]]
            zones.setdefault(half[1] if half else name, {}).setdefault(half[2] if half else "", []).extend(rings)
out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "marine_zones.json")
with open(out, "w") as f:
    json.dump({"source": f"Environment and Climate Change Canada, marineweather-realtime at api.weather.gc.ca, {time.strftime('%-d %B %Y', time.gmtime())}. "
               'Zone -> part ("": all of it) -> outlines [[latitude, longitude], ...]', "zones": dict(sorted(zones.items()))}, f, ensure_ascii=False, separators=(",", ":"))
print(len(zones), "zones", os.path.getsize(out), "bytes")
