#!/usr/bin/env python3
"""Fetches the reports of the authorities for the map: road closures, fires, warnings to ships. reports.timer runs it
every ten minutes, apart from the dashboard and only with the time the screen leaves over; it asks each source as
often as is useful, and keeps the last answer of each in reports/<source>.json for the way without internet.

  python3 reports.py            all that are due
  python3 reports.py quebec …   these, now
"""
import calendar
import csv
import datetime
import gzip
import html
import io
import json
import math
import os
import re
import sys
import time
import urllib.parse
import urllib.request

import govpace
import map_around
import mapareas
import regional
import regions
import store
from geo import km_apart

DIR = os.path.expanduser("~/.local/share/gridsquare/reports")
STATE = os.path.expanduser("~/.config/gridsquare.json")
SETTINGS = os.path.expanduser("~/.config/truck-dashboard.json")
FIRMS = "https://firms.modaps.eosdis.nasa.gov/data/active_fire/"
SATELLITES = ("suomi-npp-viirs-c2/csv/SUOMI_VIIRS_C2", "noaa-20-viirs-c2/csv/J1_VIIRS_C2", "noaa-21-viirs-c2/csv/J2_VIIRS_C2")
FIRES = "https://services.arcgis.com/wjcPoefzjpzCgffS/ArcGIS/rest/services/activefires/FeatureServer/0"
QUEBEC = ("https://ws.mapserver.transports.gouv.qc.ca/swtq?service=wfs&version=2.0.0&request=getfeature&typename=ms:evenements"
          "&srsname=EPSG:4326&outputformat=geojson")
BRITISH_COLUMBIA = "https://api.open511.gov.bc.ca/events?format=json&status=ACTIVE&limit=500"
# these need a key
PROVINCES = {"ab": ("Alberta", "https://511.alberta.ca"), "mb": ("Manitoba", "https://www.manitoba511.ca"), "nb": ("New Brunswick", "https://511.gnb.ca"),
             "nl": ("Newfoundland and Labrador", "https://511nl.ca"), "ns": ("Nova Scotia", "https://511.novascotia.ca"), "on": ("Ontario", "https://511on.ca"),
             "pe": ("Prince Edward Island", "https://511.gov.pe.ca"), "sk": ("Saskatchewan", "https://hotline.gov.sk.ca"), "yt": ("Yukon", "https://511yukon.ca")}
OPEN = {"bc": "British Columbia", "quebec": "Quebec"}       # these don't: asked when we, or a planned route, are within ROADS_KM of them
ROADS_KM, WATERS_KM = 400, 100
SHIPS = "https://nis.ccg-gcc.gc.ca/public/rest/messages/en/search"
# the Coast Guard's numbers of all Canadian waters, and about where they are (S W N E)
WATERS = {250: (47.5, -139.0, 56.0, -122.0), 253: (48.9, -130.0, 60.0, -114.0), 123: (58.0, -141.1, 83.5, -60.0), 68: (56.0, -137.0, 70.0, -108.0), 62: (49.0, -101.5, 55.0, -95.0),
          95: (41.3, -92.5, 49.2, -74.4), 245: (44.2, -78.5, 47.6, -74.3), 243: (44.9, -74.8, 52.0, -57.0), 18: (42.5, -68.0, 48.5, -57.0), 6: (45.5, -60.0, 52.5, -46.5), 34: (51.3, -65.0, 61.0, -55.0)}
SOURCES = {"quebec": "Transports Québec", "bc": "DriveBC", "satellite": "NASA satellites", "fires": "Canadian Wildland Fire Information System",
           "coastguard": "Canadian Coast Guard", **{k: f"511 {name}" for k, (name, _) in PROVINCES.items()}}
EVERY = {"quebec": 600, "bc": 600, "satellite": 3600, "fires": 3 * 3600, "coastguard": 3 * 3600}       # s; the provinces: 600


def get(url, timeout=40):
    req = urllib.request.Request(url, headers={"User-Agent": store.UA, "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = r.read()
        return gzip.decompress(d) if r.headers.get("Content-Encoding") == "gzip" else d


# ------------------------------------------------------------------ reading what they send
def _stamp(s):
    try:
        return calendar.timegm(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S"))
    except (TypeError, ValueError):
        return None


ENGLISH = {
    "Fermeture": "Road closed", "Fermeture complète": "Road closed", "Circulation en alternance": "Alternating traffic",
    "Circulation à contresens": "Two-way traffic on one side", "Circulation interdite aux véhicules lourds": "Closed to heavy trucks",
    "Fermeture de 1 voie sur 2": "1 of 2 lanes closed", "Fermeture de 1 voie sur 3": "1 of 3 lanes closed",
    "Fermeture de 2 voies sur 3": "2 of 3 lanes closed", "Inondation": "flooding", "Bris": "damage", "Érosion": "erosion",
    "Bris de la structure": "damaged bridge or culvert", "Fermeture hivernale": "closed for the winter", "Inspection": "inspection",
    "Conditions météorologiques difficiles": "bad weather", "Mesures préventives": "as a precaution", "Accident": "accident",
    "Glissement de terrain": "landslide", "Travaux": "road work", "Incendie": "fire", "Feu de forêt": "wildfire",
    "Affaissement": "road subsiding", "Affaissement de la chaussée": "road subsiding", "Arbre": "fallen tree", "Débris": "debris"}


def quebec_roads(text):
    """Transports Quebec's road warnings (GeoJSON)."""
    out = []
    for f in json.loads(text)["features"]:
        p, g = f["properties"], f.get("geometry") or {}
        pts = {"Point": lambda c: [c], "LineString": lambda c: c, "MultiLineString": lambda c: c[0]}.get(
            g.get("type"), lambda c: [])(g.get("coordinates"))
        if not pts:
            continue
        what, why = (p.get("entrave") or "").strip(), (p.get("cause") or "").strip()
        shut = what.lower() in ("fermeture", "fermeture complète", "route fermée")
        heavy = "véhicules lourds" in what
        kind = ("flood" if "nondation" in why else "closed") if shut else "roadwork"
        road = f"Route {p['numeroRoute']}" if p.get("numeroRoute") else ""
        notice = "" if len(what) < 60 else what         # a whole sentence instead of the usual few words
        name = ENGLISH.get(what, what) if what and not notice else "Notice"
        out.append({"id": f"qc{p['identifiant']}", "kind": kind, "pts": [[round(c[1], 6), round(c[0], 6)] for c in pts[::max(1, len(pts) // 60)]],
                    "name": " · ".join(x for x in (road, name) if x),
                    "note": " · ".join(x for x in (ENGLISH.get(why, why), p.get("localisation"), p.get("municipalite"), notice,
                                                     f"detour: {p['detour']}" if p.get("detour") else "") if x),
                    "ts": _stamp(p.get("enVigueurDepuis")), "blocks": shut,
                    "trucks": heavy, "quiet": not shut})
    return out


def columbia_roads(text):
    """British Columbia's road events (DriveBC, Open511). Winter conditions are left out: they are on nearly every road."""
    out = []
    for e in json.loads(text)["events"]:
        g, roads = e.get("geography") or {}, e.get("roads") or [{}]
        pts = {"Point": lambda c: [c], "LineString": lambda c: c, "MultiLineString": lambda c: c[0]}.get(g.get("type"), lambda c: [])(g.get("coordinates"))
        shut = any(r.get("state") == "CLOSED" for r in roads)
        if not pts or e.get("event_type") == "ROAD_CONDITION" and not shut:
            continue
        note = re.sub(r"\s*Last update: .*?[ap]m \w+\.", "", e.get("description") or "").strip()
        flood = any(w in note.lower() for w in ("flood", "washout", "washed out", "water over"))
        try:
            ts = datetime.datetime.fromisoformat(e["updated"]).timestamp()
        except (KeyError, TypeError, ValueError):
            ts = None
        out.append({"id": f"bc{e['id'].rsplit('/', 1)[-1]}", "kind": ("flood" if flood else "closed") if shut else "roadwork",
                    "pts": [[round(c[1], 6), round(c[0], 6)] for c in pts[::max(1, len(pts) // 60)]],
                    "name": " · ".join(x for x in (roads[0].get("name"), "Closed" if shut else (e.get("event_type") or "").replace("_", " ").capitalize()) if x),
                    "note": note, "ts": ts, "blocks": shut, "quiet": not shut})
    return out


def road_events(text, prefix):
    """Events of a province's 511 service: those of PROVINCES share one format."""
    out = []
    for e in json.loads(text):
        la, lo = e.get("Latitude"), e.get("Longitude")
        if not la or not lo:
            continue
        note = (e.get("Description") or "").strip()
        shut = bool(e.get("IsFullClosure"))
        flood = any(w in note.lower() for w in ("flood", "washout", "washed out", "water over"))
        kind = ("flood" if flood else "closed") if shut else "roadwork"
        pts = [[round(float(la), 6), round(float(lo), 6)]]
        if e.get("LatitudeSecondary") and e.get("LongitudeSecondary"):
            pts.append([round(float(e["LatitudeSecondary"]), 6), round(float(e["LongitudeSecondary"]), 6)])
        out.append({"id": f"{prefix}{e.get('ID')}", "kind": kind, "pts": pts,
                    "name": " · ".join(x for x in (e.get("RoadwayName"), "Closed" if shut else e.get("EventType")) if x),
                    "note": note, "ts": e.get("LastUpdated") or e.get("Reported"), "blocks": shut, "quiet": not shut})
    return out


def satellite_fires(texts):
    """Hot spots the satellites saw in the last day (NASA FIRMS, CSV), those next to each other as one. In summer that
    can be tens of thousands, so they are sorted into cells of about 1 km, and cells that touch belong together."""
    cells = {}
    for text in texts:
        for r in csv.DictReader(io.StringIO(text)):
            if r.get("confidence", "").lower() in ("low", "l"):
                continue
            t = calendar.timegm(time.strptime(f"{r['acq_date']} {int(r['acq_time']):04d}", "%Y-%m-%d %H%M"))
            la, lo = float(r["latitude"]), float(r["longitude"])
            cells.setdefault((math.floor(la / 0.01), math.floor(lo / 0.015)), []).append((la, lo, t))
    out, left = [], set(cells)
    while left:
        first = min(left)
        left.remove(first)
        todo, group = [first], []
        while todo:
            c = todo.pop()
            group.append(c)
            for n in ((c[0] + i, c[1] + j) for i in (-1, 0, 1) for j in (-1, 0, 1)):
                if n in left and abs(n[0] - first[0]) < 12 and abs(n[1] - first[1]) < 12:  # a long front: as several
                    left.remove(n)
                    todo.append(n)
        g = [s for c in group for s in cells[c]]
        la, lo = sum(s[0] for s in g) / len(g), sum(s[1] for s in g) / len(g)
        r = max(km_apart(la, lo, s[0], s[1]) for s in g) + 0.4
        out.append({"id": f"sat{la:.2f}{lo:.2f}", "kind": "fire", "pts": [[round(la, 4), round(lo, 4)]], "radius_m": round(r * 1000),
                    "name": "Heat seen by satellite",
                    "note": f"{len(g)} hot spot{'s' if len(g) != 1 else ''} in the last day. Can also be a factory or a controlled fire.",
                    "ts": max(s[2] for s in g)})
    return out


def reported_fires(text):
    """Active wildfires as the provinces report them (Canadian Wildland Fire Information System)."""
    out = []
    for f in json.loads(text)["features"]:
        a = f["attributes"]
        la, lo, ha = a.get("Latitude"), a.get("Longitude"), a.get("Hectares__Ha_") or 0
        if la is None or lo is None or a.get("Stage_of_Control") == "EX":
            continue
        state = {"OC": "out of control", "BH": "being held", "UC": "under control"}.get(a.get("Stage_of_Control"), "")
        out.append({"id": f"fire{a.get('Agency')}{a.get('Fire_Name')}", "kind": "fire", "pts": [[round(la, 4), round(lo, 4)]],
                    "radius_m": round(math.sqrt(ha * 10_000 / math.pi)), "name": f"Wildfire {a.get('Fire_Name') or ''}".strip(),
                    "note": " · ".join(x for x in (state, f"{ha:,.0f} hectares" if ha >= 1 else "under 1 hectare") if x),
                    "ts": (a.get("Start_Date") or 0) / 1000 or None, "quiet": state == "under control"})
    return out


# ------------------------------------------------------------------ the Coast Guard's warnings to ships (NAVWARN)
PLACE = re.compile(r"(?P<head>Polyline|Polygon|Circle)|Pt (?P<corner>\d+):|"
                   r"(\d+)° *([\d.]+)' *([NS]) +(\d+)° *([\d.]+)' *([EW])(?: *\(([^)]*)\))?")
DEPTH = re.compile(r"(\d+(?:\.\d+)?) ?(?:m|metres|meters|mètres)\b(?! (?:in (?:length|height|width|diameter|size)|long|wide|high|tall|by|x)\b)")
BENCH = re.compile(r"(?:All )?(?:depths|soundings)[^.]*? referenced to\b.*?above chart datum\.?|Elevation[: ]*[+-]? ?\d+(?:\.\d+)? ?(?:m|metres|meters)\b[^.]*", re.I)
DEPTH_M = re.compile(r"(\d+\.\d+) ?M\b")        # "5.5M": only in notices about depths, elsewhere M are miles
ROW = re.compile(r"(\d\d)[ -](\d\d(?:\.\d+)?)'? ?N,? +(\d{2,3})[ -](\d\d(?:\.\d+)?)'? ?W,?(?: -)? +(\d{1,2}(?:\.\d+)?)(?![\d°.]| ?\d\d\.\d+'? ?[NW]|[ -]\d\d\.\d+ ?N)")      # position and depth
OF_PLACE = re.compile(r"\d{2,3}[ -]\d\d(\.\d+)?'? ?[NSEW]")
NUMBER = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d+)?(?![\d.])")
WIDE = 40               # km: a notice for a whole region is in the list, but not drawn all over the map
DEEP = 5.0              # m: shallow places deeper than this are shown, but don't sound a warning on a small boat
SHIP_KINDS = (          # the first whose words are in the title
    ("aid", ("aids to navigation", "racon", "fog signal", "dgps", "gnss")),
    ("notice", ("mooring", "scientific", "instrument", "bridge", "lock", "mcts", "sea trial", "waterway", "season", r"ice\b")),
    ("shallow", ("shallow", "shoal", "depth")),
    ("rock", ("wreck", "rock", "danger", "obstruction", "submerged", "boulder", "sunken", "unexploded")),
    ("debris", ("drift", "debris", "deadhead", "log", "whale", "container", "derelict")),
    ("gear", ("aquaculture", "fishing", "fish")),
    ("danger", ("hazard", "firing", "gunnery", "military", "explosive", "tsunami", "closing harbour", "harbour closed", "rocket", "missile")),
)


def words(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def shapes(text):
    """[[points, "point" / "line" / "area", remark]] from the places of a message."""
    out, line, corner = [], False, 0
    for m in PLACE.finditer(text):
        if m["head"]:
            line = m["head"] == "Polyline"
        elif m["corner"]:
            corner = int(m["corner"])
        else:
            la, lo = int(m[3]) + float(m[4]) / 60, int(m[6]) + float(m[7]) / 60
            p = [round(-la if m[5] == "S" else la, 6), round(-lo if m[8] == "W" else lo, 6)]
            if not corner:
                out.append([[p], "point", m[9] or ""])
            elif corner > 1 and out and out[-1][1] != "point":
                out[-1][0].append(p)
            else:                       # a point just before the corners is only the middle of the area
                remark = out.pop()[2] if out and out[-1][1] == "point" and not line else ""
                out.append([[p], "line" if line else "area", remark])
            corner = 0
    if any(re.search("reported|temporary|new", s[2], re.I) for s in out):       # moved: only where it is now
        out = [s for s in out if s[1] != "point" or (s[2] and "advertised" not in s[2].lower())]
    for s in out:
        if s[1] == "area" and len(s[0]) < 3:
            s[1] = "line"
    return out


def own_part(s):
    """The text of one message, with the tables in it: up to where the table ends that it stands in."""
    deep = 0
    for m in re.finditer(r"<(/?)table\b", s):
        deep += -1 if m[1] else 1
        if deep < 0:
            return s[:m.start()]
    return s


def depths(kind, places, told, table, first):
    """(places, depths in metres). One depth for each place, None where it isn't said; [] if there are none at all.
    told: the message; table: what follows the word Latitude in it; first: the message up to the end of its first table."""
    if kind not in ("shallow", "rock"):
        return places, []
    deep = [float(m[1]) if m else None for m in (DEPTH.search(p[2]) for p in places)]           # said for each place
    if kind == "shallow" and places and not all(d is not None for d in deep):
        points = [p for p in places if p[1] == "point"]
        rows = [((round(int(a) + float(b) / 60, 6), round(-int(c) - float(d) / 60, 6)), float(e)) for a, b, c, d, e in ROW.findall(told)]
        lists = [[float(x) for x in NUMBER.findall(OF_PLACE.sub("", t))] for t in (table, first.partition("Latitude")[2])]
        fits = next((x for x in lists if len(x) == len(places)), None)
        if len(rows) > len(points):             # the message says more than the list of its places does
            places = [[[list(p)], "point", ""] for p, _ in rows][:40] + [p for p in places if p[1] != "point"]
            deep = [d for _, d in rows][:40] + [None] * (len(places) - min(40, len(rows)))
        elif fits:
            deep = fits
        elif rows:
            deep = [dict(rows).get(tuple(p[0][0]), d) if p[1] == "point" else d for p, d in zip(places, deep)]
    if all(d is None for d in deep):
        said = [float(x) for x in DEPTH.findall(told)] if kind == "shallow" or re.search(r"\b(depth|deep|below|shoal)", told, re.I) else []
        said = said or [float(x) for x in DEPTH_M.findall(told) if kind == "shallow"]
        if not said:
            return places, []
        deep = said if len(said) == len(places) else [min(said)] * len(places)                  # not one for each place: the least for all
    least = min(d for d in deep if d is not None)

    def inside(area):
        """The measured places within the frame of an area: it isn't deeper than they are."""
        (s, w), (n, e) = map(min, zip(*area)), map(max, zip(*area))
        return [d for p, d in zip(places, deep) if d is not None and p[1] == "point" and s <= p[0][0][0] <= n and w <= p[0][0][1] <= e]
    return places, [d if p[1] != "area" else least if d is None else min([d, *inside(p[0])]) for p, d in zip(places, deep)]


def ship_warnings(page):
    """({number: its hazards}, {numbers that are cancelled}, how many there are in all) from one page of the list."""
    page = page[page.find("displayed in a detailed view"):] if "displayed in a detailed view" in page else ""
    total = re.search(r"of ([\d,]+) total|from ([\d,]+) total", page)
    msgs, gone = {}, set()
    for part in re.split(r'<td class="h5">\s*<a href="/public/rest/messages/en/message/\d+">', page)[1:]:
        cell = [words(c) for c in part.split("</td>", 5)]
        no = re.search(r"NW-[A-Z]+-\d+-\d+", cell[0])
        if not no or len(cell) < 6:
            continue
        no, title, text = no[0], cell[2], words(own_part(part.split("</td>", 5)[5]))
        text = text.split(" NW-", 1)[0] if text.startswith("NW-") else text
        gone |= set(re.findall(r"Cancels (NW-[A-Z]+-\d+-\d+)", text))
        text = re.sub(r"\s*Cancels NW-[A-Z]+-\d+-\d+", "", text)
        told = BENCH.sub(" ", text)             # the height of the surveyors' reference mark on land isn't a depth
        kind = next((k for k, w in SHIP_KINDS if re.search(rf"\b({'|'.join(w)})", title.lower())), "notice")
        name, h, places = title, {}, shapes(cell[0])[:40]
        if kind == "aid" and "Aids:" in text:
            state, _, aid = text.partition("Aids:")
            aid = re.split(r" LL \d|,| {2}", aid.strip())[0]
            name = f"{aid}: {state.strip()[:1].lower()}{state.strip()[1:]}" if len(state) < 60 else aid
        about, _, table = told.partition("Latitude")                # a table of positions, perhaps with depths
        about = re.sub(r"[\s:]*(located|confirmed|identified)?( at)?[\s:]*$", "", about)
        if kind == "notice" and re.search(r"shallow(er)? (depth|area|water)", f"{title} {text}", re.I):
            kind = "shallow"
        places, deep = depths(kind, places, told, table, words(part.split("</td>", 5)[5].split("</table>")[0]))
        if deep and kind == "shallow" and not re.search("shallow|shoal|depth", name, re.I):
            name = "Shallow water"
        text = about if deep and about else text
        if len(places) > 2:             # a long list of positions, which the map shows
            text = re.sub(r"\b\d{2,3} \d\d(\.\d+)?' ?[NSEW]\b|\b\d{2,3} \d\d(\.\d+)?[NSEW]\b", "", text)
        dates = [_stamp(f"{d}T{t}:00") for d, t in re.findall(r"(\d{4}-\d\d-\d\d) (\d\d:\d\d) UTC", cell[1])]
        if len(dates) > 1:
            h["end"] = dates[1]
        note = " · ".join(x for x in (text[:500], cell[3], f"chart {re.sub(r'[(][^)]*[)]', '', cell[4])}" if cell[4] else "", no) if x)
        far = [km_apart(min(p[0] for p in s), min(p[1] for p in s), max(p[0] for p in s), max(p[1] for p in s)) > WIDE
               for s, *_ in places]
        msgs[no] = [{"id": no if i == 0 else f"{no}/{i}", "no": no, "kind": kind, "pts": pts, **h,
                     "name": f"{name[:90]}: {int(deep[i] * 10 + 1e-6) / 10:g} m" if deep and deep[i] is not None else name[:90], "note": f"{remark} · {note}" if remark and not deep else note,
                     "ts": dates[0] if dates else None, "quiet": kind in ("aid", "notice") or far[i] or (bool(deep) and deep[i] is not None and deep[i] >= DEEP),      # of unknown depth: say so
                     **({"wide": True} if far[i] else {}),
                     **({"depth_m": deep[i]} if deep and deep[i] is not None else {}), **({"area": True} if how == "area" else {})}
                    for i, (pts, how, remark) in enumerate(places)]
    return msgs, gone, int((total[1] or total[2]).replace(",", "")) if total else 0


def places():
    """Where we are, and where a planned route goes."""
    me = store.read_json(STATE, {}).get("last_me")
    return [tuple(me[:2]), *mapareas.route()] if me else mapareas.route()


def close(box, spots, km):
    """Whether one of these spots lies in the box S W N E, or at most km away from it."""
    s, w, n, e = box
    return any(km_apart(la, lo, min(max(la, s), n), min(max(lo, w), e)) <= km for la, lo in spots)


def waters(spots):
    """The numbers of the waters to ask about."""
    return sorted({*regional.get("WATERS", ()), *(k for k, box in WATERS.items() if close(box, spots, WATERS_KM))})


def coastguard(old, page_of=None):
    """All warnings for our waters: once a day the whole list, in between only what is new. Asked for one page at a
    time, at the pace of all programs that use the government's servers."""
    ours = waters(places())
    if not ours and not page_of:
        return {"items": []}

    def ask(n):
        govpace.turn()
        return get(SHIPS + "?" + urllib.parse.urlencode({"areas": ours, "status": "PUBLISHED", "sortBy": "DATE", "maxHits": 40,
                                                         "page": n}, doseq=True), 60).decode("utf-8", "replace")
    page_of = page_of or ask
    have = {no: [] for no in old.get("numbers", ())}
    for h in old.get("items", ()):
        have.setdefault(h["no"], []).append(h)
    whole = time.time() - old.get("whole", 0) > 22 * 3600 or not set(ours) <= set(old.get("waters", ours))        # or we came to other waters
    new, gone, n, trouble = {}, set(), 1, None
    while True:
        try:
            msgs, cancelled, total = ship_warnings(page_of(n))
            if not msgs:
                raise ValueError("the page looks different")
        except (OSError, ValueError) as e:
            if not new:
                raise
            trouble = f"stopped at page {n}: {e.__class__.__name__}"
            break
        known = all(no in have for no in msgs)
        new.update(msgs)
        gone |= cancelled
        if n * 40 >= total or (known and not whole):
            break
        n += 1
    done = whole and not trouble
    now = new if done else {**have, **new}
    now = {no: hs for no, hs in now.items() if no not in gone}
    return {"items": [h for hs in now.values() for h in hs], "numbers": list(now), "whole": time.time() if done else old.get("whole", 0),
            "waters": ours if done else old.get("waters", ours),
            **({"trouble": trouble} if trouble else {})}


# ------------------------------------------------------------------ asking
def ask(source, keys, old):
    if source == "quebec":
        return {"items": quebec_roads(get(QUEBEC))}
    if source == "bc":
        return {"items": columbia_roads(get(BRITISH_COLUMBIA))}
    if source == "satellite":
        return {"items": satellite_fires([get(f"{FIRMS}{s}_Canada_24h.csv").decode() for s in SATELLITES])}
    if source == "fires":
        edited = json.loads(get(f"{FIRES}?f=json")).get("editingInfo", {}).get("dataLastEditDate", 0) / 1000
        if time.time() - edited > 7 * 86400:            # outside the fire season nobody updates it
            return {"items": []}
        return {"items": reported_fires(get(f"{FIRES}/query?where=1%3D1&outFields=*&returnGeometry=false&f=json"))}
    if source == "coastguard":
        return coastguard(old)
    return {"items": road_events(get(f"{PROVINCES[source][1]}/api/v2/get/event?format=json&key={urllib.parse.quote(keys[source])}"), source)}


def path(source):
    return f"{DIR}/{source}.json"


def due(source, d, now):
    """Whether to ask again: after a failure sooner, but never at once."""
    every = EVERY.get(source, 600)
    return now - d.get("at", 0) >= every if not d.get("trouble") else now - d.get("tried", 0) >= min(every, 1800)


def main(only=()):
    net = map_around.network()
    if net == "none":
        return
    keys = store.read_json(SETTINGS, {}).get("road_keys", {})
    spots = places()
    for source in [s for s in SOURCES if s in EVERY or keys.get(s)]:       # the slow one is asked last
        if source in OPEN and not only and spots and not close(regions.CANADA[OPEN[source]][1], spots, ROADS_KM):
            continue
        old = store.read_json(path(source), {})
        if (only and source not in only) or not (only or due(source, old, time.time())):
            continue
        if net == "paid" and source == "coastguard" and time.time() - old.get("at", 0) < 86400:
            continue
        try:
            d = {"at": time.time(), **ask(source, keys, old)}
            for h in d["items"]:
                h["source"] = source
        except Exception as e:              # whatever they send, the other sources are asked too
            wrong = getattr(e, "code", 0) in (400, 401, 403) and source in PROVINCES
            d = {**old, "tried": time.time(), "trouble": "wrong key?" if wrong else e.__class__.__name__}
        if d.get("trouble"):
            d["tried"] = time.time()
        store.write_json(path(source), d)
        print(f"{source}: {len(d.get('items', ()))} reports" + (f" ({d['trouble']})" if d.get("trouble") else ""), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
