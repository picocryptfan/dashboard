"""Finding places by name or kind, without internet: suggestions while typing, and the full list after Enter.

Sources: the index of shops, services, roads and towns (places.py), the official names, airports, harbours and radio stations
(datalayers), and for house numbers the search of the offline street map (OSM Scout). The best match near the tablet comes first.
Results: {"title", "region" (kind and address), "lat", "lon", "type", "icon", "phone", "web", "data", "km"}
"""
import difflib
import json
import math
import re
import threading
import urllib.parse

import datalayers
import layers
import feeds
import houses
import places
import streetmap
from geo import km_apart
from places import KINDS, fold

PROVINCES = {"prince edward island": "PE", "new brunswick": "NB", "nova scotia": "NS", "quebec": "QC", "newfoundland and labrador": "NL",
             "ontario": "ON", "manitoba": "MB", "saskatchewan": "SK", "alberta": "AB", "british columbia": "BC", "yukon": "YT",
             "northwest territories": "NT", "nunavut": "NU"}
SHORT = {"street": "st", "avenue": "ave", "road": "rd", "drive": "dr", "highway": "hwy", "boulevard": "blvd", "crescent": "cres", "saint": "st",
         "mount": "mt", "north": "n", "south": "s", "east": "e", "west": "w"}


def result(p, here):
    """A place of the index as a search result."""
    k = KINDS[p["kind"]]
    return {"title": p["name"], "region": " · ".join(x for x in (k[0], p["address"], places.about(p)) if x), "lat": p["lat"], "lon": p["lon"], "type": p["kind"],
            "icon": k[2], "phone": p["phone"], "web": p["web"], "has": p.get("has") or "", "data": None, "km": km_apart(*here, p["lat"], p["lon"])}


def kinds_for(text, most=2):
    """The kinds of places the typed words may mean: "gas", "camp", "coffee"."""
    t = fold(text).strip()
    if len(t) < 3:
        return []
    real = {k: v for k, v in KINDS.items() if v[1]}
    exact = [k for k, v in real.items() if t == fold(v[1]) or t in v[5].split() or t.endswith("s") and t[:-1] in v[5].split()]
    begins = [k for k, v in real.items() if any((" " + x).find(" " + t) >= 0 for x in (v[5], fold(v[1])))]
    return (exact + [k for k in begins if k not in exact])[:most]


def near(kinds, here, limit=30):
    """The nearest places of these kinds: as far as needed to have a few."""
    out = []
    for reach in (15, 60, 250):
        out = [result(p, here) for p in places.by_kind(kinds, here, reach, limit)]
        if len(out) >= 6:
            break
    return sorted(out, key=lambda r: r["km"])


def town_at(lat, lon):
    """(name with province, km away) of the town we are in or near, or None. A city reaches further than a village."""
    box = lat - 0.4, lon - 0.6, lat + 0.4, lon + 0.6
    towns = layers.query("names", *box, 22, kinds=("city", "town", "vilg"))
    towns += [t for t in layers.query("names", *box, 22, kinds=("unp",)) if t["name"] in places.MERGED and t["props"].get("province") == "Nova Scotia"]
    size = {"City": 8, "Town": 3, "Community": 3}
    best = min(((km_apart(lat, lon, *t["geom"]), t) for t in towns), key=lambda x: x[0] - size.get(x[1]["props"].get("generic"), 0), default=None)
    if not best:
        return None
    prov = best[1]["props"].get("province") or ""
    return ", ".join(x for x in (best[1]["name"], PROVINCES.get(fold(prov), prov)) if x), best[0]


def regions(text, here, limit=5):
    """Towns, parks, bays and the like, but no shops and streets: for the weather there."""
    res, _err = find(text, here, 40)
    return [r for r in res if r["type"] not in ("road", "path", "address", "radio") and not KINDS.get(r["type"], [None] * 4)[3]][:limit]


def fits(text, r):
    """How well a name fits what was typed: 0 the same, 3 not at all."""
    name = fold(r["title"])
    if name == text:
        return 0
    if name.startswith(text):               # "tim": Tim Hortons before Timberland
        return (0.2 if name[len(text)] == " " else 0.5) + min(0.2, len(name) / 200)
    if (" " + text) in (" " + name):
        return 0.8
    parts = re.findall(r"\w+", name + " " + fold(r["region"]))
    return 1.4 if all(any(p.startswith(w) or SHORT.get(p) == w or SHORT.get(w) == p for p in parts) for w in re.findall(r"\w+", text)) else 3


def score(text, r):
    """The smaller the better: how well the name fits, how far it is, and that a town outranks a road."""
    big = r["type"] in ("city", "town") and r["title"] in places.BIG
    rank = {"city": -1.5, "town": -1.1, "village": -0.5, "area": -0.1, "road": 0.1, "path": 0.3, "work": 0.5, "beauty": 0.5, "river": 0.5,
            "radio": 1.0, "code": -4, "atm": 0.3}.get("city" if big else r["type"], 1.0 if r["type"].endswith("beacon") or "Closed" in r["type"] else 0)
    return fits(text, r) + rank + (0.7 if big else 1.2) * math.log10(1 + r["km"] / 3)


def official(text, here, thorough):
    """The official names, airports, harbours and (after Enter) radio stations, as search results."""
    t = fold(text).strip()
    for r in datalayers.find(text, here, 24 if thorough else 12, quick=not thorough):
        what = r["type"]
        code = r["data"] and t.upper() in (r["data"]["props"].get(k) for k in ("icao", "iata", "ident", "call"))
        if what == "Radio station" and not (thorough or code):
            continue
        bits = [PROVINCES.get(fold(x), x) for x in r["region"].split(", ")]
        kind = "code" if code else {"City": "city", "Town": "town", "Radio station": "radio"}.get(what, what)
        yield dict(r, type=kind, region=" · ".join(x for x in (what, ", ".join(bits[1:])) if x), km=km_apart(*here, r["lat"], r["lon"]),
                   icon="flight" if what in ("Airport", "Heliport") else "anchor" if "harbour" in what.lower() else "radio" if kind == "radio" else
                   "water" if what in ("Lake", "Bay", "River", "Creek", "Brook", "Pond", "Harbour") else "location_on")


def addresses(text, here):
    """House numbers: the index doesn't have them, the search of the offline street map does."""
    number, street, none = re.match(r"\s*(\d+[a-z]?)\s+\S", text, re.I), None, True
    known = _typed(text, here)
    yield from known
    q = urllib.parse.urlencode({"search": text.strip(), "limit": 30, "lat": round(here[0], 4), "lng": round(here[1], 4), "zoom": 16})
    for r in json.loads(feeds.http(f"{feeds.SCOUT}/v2/search?{q}", timeout=15)).get("result") or []:
        parts = [p.strip() for p in (r.get("admin_region") or r.get("title") or "").split(",")]
        i = next((i for i, p in enumerate(parts[:3]) if p[:1].isdigit() and len(p) < 8), None)
        if "lat" not in r or i is None or i + 1 >= len(parts):
            if "lat" in r and street is None and set(_core(parts[0] if parts else "")) <= set(re.findall(r"\w+", fold(text))) and _core(text.strip().split(" ", 1)[-1])[0] in _core(parts[0]) \
                    and r.get("type") in ("Residential", "Secondary", "Tertiary", "Primary", "Unclassified", "Living street", "Service", "Trunk"):
                street = r, parts
            continue
        none = none and not (number and parts[i].lower() == number[1].lower())
        if any(fold(k["title"]).split()[0] == fold(parts[i]) and km_apart(k["lat"], k["lon"], r["lat"], r["lng"]) < 0.3 for k in known):
            continue
        rest = [PROVINCES.get(fold(p).split(" / ")[0], p) for p in parts[i + 2:] if not re.search(r"county|canada|municipal|city of|town of", p, re.I)]
        yield {"title": f"{parts[i]} {parts[i + 1]}", "region": " · ".join(x for x in (parts[0] if i else "Address", ", ".join(rest[:3])) if x),
               "lat": r["lat"], "lon": r["lng"], "type": "address", "icon": "home", "data": None, "km": km_apart(*here, r["lat"], r["lng"])}
    if number and none and street and not known:              # many small towns have no numbers in the map: at least the street
        r, parts = street
        rest = [PROVINCES.get(fold(p).split(" / ")[0], p) for p in parts[1:] if not re.search(r"county|canada|municipal|agglom|secteur|city of|town of", p, re.I)]
        yield {"title": f"{number[1]} {parts[0]}", "region": " · ".join(x for x in ("Middle of the street, number not on the map", ", ".join(rest[:2])) if x),
               "lat": r["lat"], "lon": r["lng"], "type": "address", "icon": "home", "data": None, "km": km_apart(*here, r["lat"], r["lng"])}


KIND_OF_STREET = set("street st avenue ave av road rd drive dr lane ln court ct crescent cres place pl boulevard boul blvd bd way trail highway hwy route rte rue chemin chem ch "
                     "rang cote montee allee impasse terrace circle square parkway close row north south east west nord sud est ouest n s e w o du de des la le les l d the".split())


def _core(name):
    """The words of a street that tell it from others."""
    w = re.findall(r"\w+", fold(name))
    for i, x in enumerate(w[:-1]):      # "St Peters Road" is a saint, "Main St E" isn't
        if x == "ste" or x == "st" and w[i + 1] not in KIND_OF_STREET:
            w[i] = "saint" if x == "st" else "sainte"
    return [x for x in w if x not in KIND_OF_STREET] or [x for x in w if x in SIDES] or [_KINDS.get(x, x) for x in w]          # South Drive, Parkway Drive


SIDES = {"n": "n", "north": "n", "nord": "n", "s": "s", "south": "s", "sud": "s", "e": "e", "east": "e", "est": "e", "w": "w", "o": "w", "west": "w", "ouest": "w"}


def _side(name):
    """The side of town in the name of a street: Rue Sherbrooke Ouest -> w."""
    return next((SIDES[x] for x in reversed(re.findall(r"\w+", fold(name))[1:]) if x in SIDES), None)


_KINDS = {w: ws[0] for ws in (x.split() for x in ("street st rue", "avenue ave av", "road rd chemin chem ch", "drive dr promenade prom", "lane ln", "court ct crt", "crescent cres croissant", "place pl",
                                                "boulevard boul blvd bd", "way", "trail", "highway hwy route rte", "rang", "cote", "montee", "allee", "impasse", "terrace terrasse", "circle cercle", "square carre",
                                                "parkway", "close", "row")) for w in ws}


def _right_kind(found, street, name=lambda r: r["title"]):
    """"Maple Drive" isn't Maple Court: those of the kind that was said, if there are any."""
    kinds = {_KINDS[w] for w in re.findall(r"\w+", fold(street)) if w in _KINDS}
    return [r for r in found if kinds & {_KINDS[w] for w in re.findall(r"\w+", fold(name(r))) if w in _KINDS}] or found if kinds else found


def _registered(number, street, town, here):
    """The address in the National Address Register -> [result with "town"]: exactly that house, or with a town the nearest number."""
    at = (town["lat"], town["lon"]) if town else None
    rows = houses.streets(" ".join(sorted(_core(street))), at)
    side = _side(street)
    rows = _right_kind(rows, street, lambda r: r[1])
    rows = [r for r in rows if _side(r[1]) == side] or rows
    if town:                                # the next town may have a Main Street too; and a suburb's belongs to the city
        rows = [r for r in rows if r[6] == houses.plain(town["name"])] or rows
    out = []
    for i, name, place, prov, _la, _lo, _t in rows:
        h = houses.find(number, i)
        if h:
            out.append({"title": f"{number} {houses.shown(name)}", "region": f"{place}, {prov}", "lat": h[0], "lon": h[1], "type": "address", "icon": "home", "data": None, "km": km_apart(*here, h[0], h[1]),
                        "town": town["name"] if town else place, "no": h[2]})
    no = int(re.match(r"\d+", number)[0])
    exact = [r for r in out if r["no"] == no]
    if exact:
        exact = sorted(exact, key=lambda r: km_apart(*(at or here), r["lat"], r["lon"]))
        return [{k: v for k, v in r.items() if k != "no"} for r in (exact[:1] if town else exact)]
    near = min(out, key=lambda r: abs(r["no"] - no), default=None) if town else None
    if near and abs(near["no"] - no) <= max(60, no * 0.08):
        return [{**{k: v for k, v in near.items() if k != "no"}, "street_only": True, "near_no": near["no"], "region": f"Close to number {near['no']}, the number itself is not on the map"}]
    return []


def _typed(text, here):
    """Houses while one is typing: "275 fitz" and more."""
    m = re.match(r"\s*(\d+[a-z]?)[ ,]+(.*[^\W\d].*)", re.sub(r"[.,]", " ", text), re.I)
    if not m or not houses.ok():
        return []
    street, town = _town_in(re.sub(r"\s+", " ", m[2]).strip(), here)
    r = [x for x in _registered(m[1], street, town, here) if not x.get("street_only")]
    if not r and not town:
        no = int(re.match(r"\d+", m[1])[0])
        for i, name, place, prov, *_ in _right_kind(houses.beginning(" ".join(sorted(_core(street))), here), street, lambda x: x[1]):
            h = houses.find(m[1], i)
            if h and h[2] == no:
                r.append({"title": f"{m[1]} {houses.shown(name)}", "region": f"{place}, {prov}", "lat": h[0], "lon": h[1], "type": "address", "icon": "home", "data": None, "km": km_apart(*here, h[0], h[1])})
    return r[:6]


def _right_side(found, street):
    """Those on the side that was said, if there are any."""
    side = _side(street)
    return [r for r in found if _side(r["title"]) == side] or found


def _town_in(t, here):
    """(what stands before it, the town) of an address that ends with a town, or (t, None)."""
    w = t.split()
    for n in (4, 3, 2, 1):
        if len(w) > n:
            tail = fold(" ".join(w[-n:]))
            tail = re.sub(r" (?:quebec|qc|new brunswick|nb|pei|pe|prince edward island|nova scotia|ns|ontario|on|newfoundland|nl|manitoba|mb|saskatchewan|sk|alberta|ab|british columbia|bc|yukon|yt|nunavut|nu|northwest territories|nt)$", "", tail)
            tail = {"quebec city": "quebec"}.get(tail, tail)
            if tail in KIND_OF_STREET or len(w) - n == 1 and fold(w[0]) in KIND_OF_STREET:
                continue
            same = [p for p in places.by_name(tail, here, 40, named=True) + places.by_name(tail, None, 80, named=True) if p["kind"] in ("city", "town", "village") and re.sub(r"\W+", " ", fold(p["name"])) == re.sub(r"\W+", " ", tail)]
            if same:
                return " ".join(w[:-n]), min(same, key=lambda p: ({"city": 0, "town": 60}.get(p["kind"], 150) + km_apart(*here, p["lat"], p["lon"])))
    return t, None


def _roads(at, km=15):
    """[(name, lat, lon)] of the streets around a town."""
    dlat, dlon = km / 111, km / 111 / math.cos(math.radians(at[0]))
    d = places.db()                     # streets aren't in the index of places by position: this takes half a second
    return d.execute("select name, lat, lon from place where kind = 'road' and lat between ? and ? and lon between ? and ?",
                     (at[0] - dlat, at[0] + dlat, at[1] - dlon, at[1] + dlon)).fetchall() if d else []


def _neighbour(number, street, centre, town=None):
    """(name of the street, lat, lon, its number) of the known house on that street with the nearest number, or None."""
    want, side, no = set(_core(street)), _side(street), int(re.match(r"\d+", number)[0])
    near = []
    for p in places.by_name(" ".join(re.findall(r"\w+", street) if len(want) < 1 else sorted(x for x in want if x not in ("saint", "sainte")) or want), centre, 400):
        m = re.match(r"(\d+)[a-z]? ([^,]+)", p["address"] or "", re.I)
        if m and set(_core(m[2])) == want and km_apart(*centre, p["lat"], p["lon"]) < 25:
            near.append((side is not None and _side(m[2]) != side, abs(int(m[1]) - no), km_apart(*centre, p["lat"], p["lon"]), m[2].strip(), p["lat"], p["lon"], int(m[1]),
                         town is not None and fold(town) in fold(p["address"].rsplit(",", 1)[-1])))
    here = [n for n in near if n[7]]        # in the town itself: the next one may have a Main Street too
    near = [n[:7] for n in here or near]
    if not near or min(near)[0]:
        return None
    b = min(near)
    return b[3:] if b[1] <= max(60, no * 0.08) else None


def same_address(text, here, most=5):
    """A spoken address -> [result with "town"], one for each town that has it, the nearest first. Said without a town there may be many.
    "street_only": the number isn't known. "guess": no such street there, but one that sounds like it."""
    t = re.sub(r"(?<=\d) (?=\d\b)", "", re.sub(r"[.,]", " ", text)).strip()          # "1 2 0 0 rue principale"
    t = re.sub(r"^(\d\d) (\d\d)(?= [^\W\d])", r"\1\2", t)                              # "12 00 rue principale"
    t = re.sub(r"\s+", " ", re.sub(r"\b(?:in|at|the city of|the town of|city of|town of|number)\b(?! \d)", " ", t)).strip()
    t = re.sub(r"^(one|two|three|four|five|six|seven|eight|nine) (?=\D)", lambda m: str("one two three four five six seven eight nine".split().index(m[1].lower()) + 1) + " ", t, flags=re.I)
    t = re.sub(r" (?:unit|suite|apt|apartment|app|appartement|bureau|local) \w+\b", "", t, flags=re.I)
    m = re.match(r"(\d+[a-z]?) +(.*[^\W\d].*)", t, re.I)
    if not m:
        return []
    number, (street, town) = m[1], _town_in(m[2], here)
    want, centre = set(_core(street)), (town["lat"], town["lon"]) if town else None

    def numbered(name):
        """The house itself, when the map has it."""
        return [r for r in addresses(f"{number} {name}" + (f" {town['name']}" if town else ""), centre or here)
                if fold(r["title"]).split(" ")[0] == fold(number) and set(_core(name)) <= set(_core(r["title"].split(" ", 1)[-1])) and "number not on the map" not in r["region"]
                and (not centre or km_apart(*centre, r["lat"], r["lon"]) < 25)]

    def middle(name, lat, lon, **more):
        return {"title": f"{number} {name}", "region": "Middle of the street, number not on the map", "lat": lat, "lon": lon, "type": "address", "icon": "home", "data": None,
                "km": km_apart(*here, lat, lon), "street_only": True, **more}
    found = _registered(number, street, town, here) if houses.ok() else []
    if found and town and not found[0].get("street_only"):
        return found
    found = found if found and not town else numbered(street) or found
    if not found:
        roads = _roads(centre) if centre else [(p["name"], p["lat"], p["lon"]) for p in {p["id"]: p for p in places.by_name(street, here, 60, named=True) + places.by_name(street, None, 200, named=True)}.values() if p["kind"] == "road"]
        found = [middle(*r) for r in roads if set(_core(r[0])) == want] or [middle(*r) for r in roads if centre and want < set(_core(r[0]))]
        found = _right_kind(_right_side(found, street), street)
        same = [f for f in found if fold(f["title"]) == fold(f"{number} {street}")]
        found = found if centre else same or found          # "Rue Principale" is not "Rue du Principale"
        if not found and centre:
            said = " ".join(_core(street))
            roads = [*roads, *((x[2], x[5], x[6]) for x in houses.around(centre, town=town["name"]))]
            near = max(((difflib.SequenceMatcher(None, said, " ".join(_core(r[0]))).ratio(), r) for r in roads), key=lambda x: x[0], default=(0, None))
            if near[0] >= 0.7:
                name = near[1][0]
                exact = _registered(number, name, town, here) or numbered(name)
                found = [{**exact[0], "guess": True}] if exact else [middle(*near[1], guess=True)]
    if centre and found and found[0].get("street_only") and not found[0].get("near_no"):
        name = found[0]["title"].split(" ", 1)[1]
        by = _neighbour(number, name if found[0].get("guess") else street, centre, town["name"])
        if by:
            found = [{**found[0], "lat": by[1], "lon": by[2], "title": f"{number} {name if set(_core(name)) == set(_core(by[0])) and _side(name) == _side(by[0]) else by[0]}",
                      "region": f"Close to number {by[3]}, the number itself is not on the map", "near_no": by[3]}]
            if str(by[3]) == number:
                found[0] = {k: v for k, v in found[0].items() if k not in ("near_no", "street_only")} | {"region": ""}
    out = []
    for r in sorted(found, key=lambda r: km_apart(*centre, r["lat"], r["lon"]) if centre else r["km"]):
        r["km"] = km_apart(*here, r["lat"], r["lon"])
        at = None if town or r.get("town") else town_at(r["lat"], r["lon"])
        name = town["name"] if town else r["town"] if r.get("town") else at[0].split(",")[0] if at else ""
        if not any(fold(o["town"]) == fold(name) or km_apart(o["lat"], o["lon"], r["lat"], r["lon"]) < 1.5 for o in out):
            r = {**r, "town": name}
            out.append(_house(r, number) if r.get("street_only") else r)
            if len(out) == most:
                break
    return out


def _core_of(want=""):
    def core(name):
        return frozenset(_core(name))
    core.want = core(want)
    return core


def _house(r, number):
    """The same address with its place improved from the house numbers the map shows along the street."""
    name = r["title"].split(" ", 1)[1]
    try:
        h = streetmap.house(number, _core_of(name), (r["lat"], r["lon"]))
    except Exception:                       # a broken tile: what we have is good enough
        return r
    digits_ = int(re.match(r"\d+", number)[0])
    if not h or r.get("near_no") and abs(r["near_no"] - digits_) <= abs(h[2] - digits_):
        return r
    r = {**r, "lat": h[0], "lon": h[1], "near_no": h[2], "region": f"Close to number {h[2]}, the number itself is not on the map"}
    return {k: v for k, v in r.items() if k not in ("near_no", "street_only")} | {"region": r["town"]} if h[2] == digits_ else r


def corner(text, here):
    """"The corner of Main and Church in Toronto" -> the place where they meet, or None: that isn't a corner, or there is none."""
    t = re.sub(r"\s+", " ", re.sub(r"[.,]", " ", text)).strip()
    m = re.match(r"(?:the )?(?:corner|intersection|junction|crossing|coin) (?:of|at|de|between|where)? ?(.+)", t, re.I)
    x = re.fullmatch(r"(.+?) (?:and|et|at|&|meets?|crosses|crossing) (.+)", m[1] if m else t, re.I)
    if not x:
        return None
    a = re.sub(r"^(?:the|where) ", "", x[1])
    b, town = _town_in(re.sub(r" (?:in|at) ", " ", re.sub(r"^the ", "", x[2])), here)
    kinds = KIND_OF_STREET - set(SIDES) - set("du de des la le les l d the".split())
    if not m and not all(set(re.findall(r"\w+", fold(s))) & kinds for s in (a, b)):
        return None                         # "Bed Bath and Beyond"
    at = (town["lat"], town["lon"]) if town else here
    c = streetmap.corner(a, b, _core_of(), at)
    if not c:
        return None
    place = town_at(c[0], c[1])
    where = town["name"] if town else place[0].split(",")[0] if place else ""
    return {"title": f"{c[2]} and {c[3]}" + (f", {where}" if where else ""), "region": "Corner", "lat": c[0], "lon": c[1], "type": "address", "icon": "location_on", "data": None,
            "km": km_apart(*here, c[0], c[1])}


def exit_at(text, here, way=()):
    """"Exit 120 on Highway 401" -> [the exit in each direction], or []. way: the route; exits on it come first."""
    m = re.search(r"\b(?:exit|sortie)(?: number)? (\d+(?: ?-?[a-z]\b)?)", text, re.I)
    if not m:
        return []
    r = re.search(r"\b(?:highway|autoroute|route|hwy|the|a|on|trans-?canada)[ -]?(\d{1,3})\b", text[:m.start()] + " " + text[m.end():], re.I)
    found = streetmap.exits(m[1], here, r and r[1])
    if not found and re.search(r"\d ?-?[a-z]$", m[1], re.I):
        found = streetmap.exits(re.match(r"\d+", m[1])[0], here, r and r[1])
    if way:
        on = [e for e in found if min((km_apart(e[0], e[1], *p[:2]) for p in way), default=9) < 1.5]
        found = on or found
    same = [e for e in found if e[3] == found[0][3] and km_apart(e[0], e[1], found[0][0], found[0][1]) < 4]
    return [{"title": f"Exit {e[2].split(';')[0]}" + (f" on Highway {re.sub(r'[^0-9]', '', e[3])}" if re.search(r"\d", e[3]) else ""), "region": e[4].replace(";", ", ") or "Highway exit",
             "lat": q[0], "lon": q[1], "type": "address", "icon": "location_on", "data": None, "km": e[5]} for e in same[:4] for q in [streetmap.ramp_end(e[:2]) or e[:2]]]


def unsure(p):
    """What to say about an address whose house number the map doesn't have, or ""."""
    if not p.get("street_only"):
        return ""
    if p.get("no_number"):
        return "You gave no house number, so I am taking you to the middle of the street."
    number, street = p["title"].split(" ", 1)
    how = f"to number {p['near_no']}, the closest one it has" if p.get("near_no") else "to the middle of the street"
    return f"Careful: the map does not know house number {number} on {street.split(', ')[0]}. I am taking you {how}."


def street_in(text, here):
    """"Sherbrooke Street in Montreal", without a number -> the middle of it, or None."""
    t = re.sub(r"\s+", " ", re.sub(r"\b(?:in|at)\b", " ", re.sub(r"[.,]", " ", text))).strip()
    kinds = KIND_OF_STREET - set(SIDES) - set("du de des la le les l d the".split())
    if not set(re.findall(r"\w+", fold(t))) & kinds:
        return None
    street, town = _town_in(t, here)
    if not town or not set(re.findall(r"\w+", fold(street))) & kinds:
        return None
    centre, want = (town["lat"], town["lon"]), set(_core(street))
    r = [{"title": n, "lat": la, "lon": lo} for n, la, lo in _roads(centre) if set(_core(n)) == want]
    if not r:
        return None
    r = min(_right_side(r, street), key=lambda x: km_apart(*centre, x["lat"], x["lon"]))
    return {**r, "title": f"{r['title']}, {town['name']}", "region": "Middle of the street", "type": "address", "icon": "home", "data": None, "km": km_apart(*here, r["lat"], r["lon"]),
            "street_only": True, "no_number": True}


def town_named(text, here):
    """The city or town with exactly this name, also "London, Ontario" and "Riviere du Loup". None: there is none."""
    t = "x x " + re.sub(r"\s+", " ", re.sub(r"[.,]", " ", text)).strip()          # as if it stood behind a street
    left, town = _town_in(t, here)
    if not town or left != "x x" or town["kind"] == "village":
        return None
    at = town_at(town["lat"], town["lon"])
    return {"title": town["name"], "region": at[0] if at else "", "lat": town["lat"], "lon": town["lon"], "type": town["kind"], "icon": "location_city", "data": None,
            "km": km_apart(*here, town["lat"], town["lon"])}


def find(text, here, limit=7, thorough=False):
    """(results, error). thorough: after Enter, also what only contains the words somewhere."""
    t = fold(text).strip()
    if len(t) < 2:
        return [], ""
    pool, err = [], ""
    if places.ok():
        n = 150 if thorough else 60
        pool = [result(p, here) for p in places.by_name(text, here, n, named=True) + places.by_name(text, here, n) + places.by_name(text, None, n, True)]
    pool += official(text, here, thorough or not pool and len(t) in (3, 4))     # perhaps the code of an airport
    if re.match(r"\d+ \w{2}", t) or thorough and len(pool) < 3 or not places.ok():
        try:
            pool += addresses(text, here)
        except (OSError, ValueError) as e:
            err = f"The address search doesn't answer ({e.__class__.__name__}). Is OSM Scout Server running?"
    pool.sort(key=lambda r: score(t, r))
    out, seen = [], {}
    for r in pool:
        if fits(t, r) > 2 and not (r["type"] in ("code", "address") or thorough):
            continue
        name = re.sub(r"^(city|town|village|ville) (of|de) ", "", fold(r["title"]))
        apart = 25 if r["type"] == "road" else 0.15 if KINDS.get(r["type"], [None] * 4)[3] else 4
        if any(km_apart(r["lat"], r["lon"], *at) < max(apart, other) for *at, other in seen.get(name, ())):
            continue
        seen.setdefault(name, []).append((r["lat"], r["lon"], 0 if apart == 25 else apart if apart < 1 else 0))
        out.append(r)
    return out[:limit], "" if out else err


class Newest:
    """Runs work(job) in the background for the newest job only; those it had no time for are skipped."""

    def __init__(self, work):
        self.work, self.job = work, None
        self.wake = threading.Event()
        threading.Thread(target=self.loop, daemon=True).start()

    def ask(self, job):
        self.job = job
        self.wake.set()

    def loop(self):
        while True:
            self.wake.wait()
            self.wake.clear()
            job, self.job = self.job, None
            if job is not None:
                try:
                    self.work(job)
                except Exception as e:          # one search that went wrong must not end the suggestions
                    print("search:", repr(e))
