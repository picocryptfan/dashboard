"""Places without internet: shops, services, towns, roads and nature, for the search and the names on the map.

~/Maps/places/places.db is made by places_build.py from the offline street map's data (OpenStreetMap) and Overture Maps.
KINDS says for each kind of place what it is called, its icon and colour, from which zoom it is on the map, and what to type for it.
"""
import csv
import functools
import glob
import math
import os
import sqlite3
import threading
import unicodedata

DB = os.path.expanduser("~/Maps/places/places.db")

# colours of the signs on the map: (light map, dark map)
FOOD, SHOP, HEALTH, BED, CAR, CIVIC, NATURE, BOAT, MONEY, PLAY, WORK = "food shop health bed car civic nature boat money play work".split()
COLOURS = {FOOD: ((0.80, 0.42, 0.08), (0.93, 0.62, 0.30)), SHOP: ((0.25, 0.42, 0.72), (0.52, 0.68, 0.95)),
           HEALTH: ((0.80, 0.18, 0.20), (0.95, 0.45, 0.45)), BED: ((0.62, 0.26, 0.55), (0.85, 0.55, 0.80)),
           CAR: ((0.20, 0.30, 0.62), (0.55, 0.65, 0.95)), CIVIC: ((0.36, 0.38, 0.46), (0.68, 0.70, 0.78)),
           NATURE: ((0.18, 0.46, 0.22), (0.48, 0.75, 0.48)), BOAT: ((0.08, 0.40, 0.62), (0.40, 0.72, 0.92)),
           MONEY: ((0.30, 0.44, 0.30), (0.58, 0.74, 0.58)), PLAY: ((0.52, 0.36, 0.14), (0.82, 0.66, 0.42)),
           WORK: ((0.42, 0.42, 0.44), (0.66, 0.66, 0.68))}

# kind: (name, name of many, icon, colour, on the map from zoom, words to type)
KINDS = {
    "fuel": ("Gas station", "Gas stations", "local_gas_station", CAR, 10.5, "gas fuel petrol diesel gasoline"),
    "propane": ("Propane", "Propane", "propane", CAR, 14.5, "propane lpg bbq cylinder refill exchange"),
    "restaurant": ("Restaurant", "Restaurants", "restaurant", FOOD, 15, "restaurant food eat lunch supper dinner breakfast"),
    "fastfood": ("Fast food", "Fast food", "restaurant", FOOD, 15, "fast food takeout burger pizza"),
    "cafe": ("Coffee shop", "Coffee", "local_cafe", FOOD, 14.5, "coffee cafe tea"),
    "bakery": ("Bakery", "Bakeries", "local_cafe", FOOD, 15.5, "bakery bread donuts"),
    "bar": ("Bar", "Bars and pubs", "restaurant", FOOD, 15.5, "bar pub brewery"),
    "supermarket": ("Grocery store", "Groceries", "shopping_cart", SHOP, 14, "groceries grocery supermarket food"),
    "convenience": ("Convenience store", "Convenience stores", "shopping_cart", SHOP, 15.5, "convenience corner store"),
    "liquor": ("Liquor store", "Liquor stores", "shopping_cart", SHOP, 15, "liquor beer wine alcohol"),
    "hardware": ("Hardware store", "Hardware stores", "build", SHOP, 14.5, "hardware lumber building supplies tools"),
    "department": ("Department store", "Department stores", "shopping_cart", SHOP, 14, "department store mall"),
    "outdoor": ("Outdoor and sports store", "Outdoor and sports stores", "shopping_cart", SHOP, 15.5, "outdoor sports hunting fishing tackle bait"),
    "electronics": ("Electronics store", "Electronics stores", "shopping_cart", SHOP, 16, "electronics computer phone radio"),
    "shop": ("Shop", "Shops", "shopping_cart", SHOP, 16.5, "shop store"),
    "pharmacy": ("Pharmacy", "Pharmacies", "local_pharmacy", HEALTH, 14.5, "pharmacy drugstore drug medicine"),
    "hospital": ("Hospital", "Hospitals", "local_hospital", HEALTH, 11, "hospital emergency hopital urgence"),
    "clinic": ("Clinic", "Clinics", "local_hospital", HEALTH, 15.5, "clinic doctor walk-in medical"),
    "dentist": ("Dentist", "Dentists", "local_hospital", HEALTH, 16.5, "dentist"),
    "vet": ("Veterinary", "Vets", "pets", HEALTH, 16, "vet veterinary animal"),
    "hotel": ("Hotel or motel", "Hotels and motels", "hotel", BED, 14.5, "hotel motel lodging inn room bed"),
    "camp": ("Campground", "Campgrounds", "camping", NATURE, 12, "camping campground campsite rv"),
    "garage": ("Garage", "Garages", "build", CAR, 15.5, "garage mechanic car repair tire tires tow towing"),
    "carparts": ("Car parts", "Car parts", "build", CAR, 16, "car parts auto parts"),
    "carwash": ("Car wash", "Car washes", "local_car_wash", CAR, 16, "car wash truck wash"),
    "dealer": ("Vehicle dealer", "Vehicle dealers", "directions_car", CAR, 16, "dealer car truck rv atv motorcycle"),
    "rental": ("Vehicle rental", "Vehicle rental", "directions_car", CAR, 16, "rental car rental truck rental"),
    "charging": ("Charging station", "Charging stations", "ev_station", CAR, 15, "charging charger electric"),
    "parking": ("Parking", "Parking", "local_shipping", CAR, 99, "parking"),
    "rest": ("Rest area", "Rest areas", "wc", CAR, 11.5, "rest area truck stop"),
    "toilets": ("Washroom", "Washrooms", "wc", CIVIC, 16, "washroom toilet bathroom restroom"),
    "drinking": ("Drinking water", "Drinking water", "water_drop", BOAT, 16, "drinking water"),
    "bank": ("Bank", "Banks", "payments", MONEY, 15.5, "bank credit union"),
    "atm": ("Cash machine", "Cash machines", "payments", MONEY, 16.5, "atm cash money"),
    "post": ("Post office", "Post offices", "mail", CIVIC, 15, "post office mail courier"),
    "laundry": ("Laundry", "Laundries", "local_laundry_service", CIVIC, 16, "laundry laundromat"),
    "police": ("Police", "Police", "local_police", CIVIC, 13, "police rcmp"),
    "fire": ("Fire station", "Fire stations", "local_fire_department", HEALTH, 14.5, "fire station fire department"),
    "civic": ("Public service", "Public services", "info", CIVIC, 15.5, "town hall government library service"),
    "school": ("School", "Schools", "library_books", CIVIC, 15.5, "school college university"),
    "worship": ("Place of worship", "Places of worship", "home", CIVIC, 16, "church worship"),
    "marina": ("Marina", "Marinas", "sailing", BOAT, 11.5, "marina yacht club"),
    "ramp": ("Boat launch", "Boat launches", "directions_boat", BOAT, 13, "boat launch ramp slipway"),
    "harbour": ("Harbour", "Harbours", "anchor", BOAT, 11.5, "harbour harbor wharf"),
    "ferry": ("Ferry terminal", "Ferry terminals", "directions_boat", BOAT, 11, "ferry"),
    "airport": ("Airport", "Airports", "flight", CIVIC, 10.5, "airport"),
    "lighthouse": ("Lighthouse", "Lighthouses", "light_mode", BOAT, 13, "lighthouse"),
    "beach": ("Beach", "Beaches", "waves", BOAT, 13.5, "beach swimming"),
    "park": ("Park", "Parks", "park", NATURE, 14, "park"),
    "picnic": ("Picnic site", "Picnic sites", "park", NATURE, 15, "picnic"),
    "view": ("Lookout", "Lookouts", "visibility", NATURE, 14, "lookout viewpoint scenic"),
    "hut": ("Shelter or cabin", "Shelters and cabins", "home", NATURE, 13.5, "shelter cabin hut"),
    "trailhead": ("Trail", "Trails", "hiking", NATURE, 99, "trail hiking hike"),
    "attraction": ("Attraction", "Attractions", "star", PLAY, 15, "attraction museum gallery"),
    "sports": ("Sports and recreation", "Sports and recreation", "sports_score", PLAY, 15.5, "gym rink golf pool sports"),
    "theatre": ("Theatre or cinema", "Theatres and cinemas", "star", PLAY, 15.5, "movies cinema theatre"),
    "beauty": ("Hair and beauty", "Hair and beauty", "person_pin_circle", SHOP, 17, "hair barber salon beauty"),
    "work": ("Business", "Businesses", "location_on", WORK, 17, "business company contractor"),
    # what isn't a business: only for the search
    "city": ("City", "", "location_on", None, 99, ""), "town": ("Town", "", "location_on", None, 99, ""),
    "village": ("Village", "", "location_on", None, 99, ""), "area": ("Area", "", "location_on", None, 99, ""),
    "road": ("Road", "", "signpost", None, 99, ""), "path": ("Trail", "", "hiking", None, 99, ""),
    "island": ("Island", "", "landscape", None, 99, ""), "cape": ("Point", "", "landscape", None, 99, ""),
    "bay": ("Bay", "", "water", None, 99, ""), "lake": ("Lake", "", "water", None, 99, ""),
    "river": ("River or stream", "", "water", None, 99, ""), "peak": ("Peak", "", "landscape", None, 99, ""),
}
_local = threading.local()


# Nova Scotia merged these into regions; the official list calls them communities, but they are the towns everybody means
MERGED = {"Halifax": "city", "Dartmouth": "city", "Sydney": "city", "Bedford": "town", "Glace Bay": "town", "New Waterford": "town",
          "North Sydney": "town", "Sydney Mines": "town", "Louisbourg": "town", "Liverpool": "town", "Windsor": "town"}

# known to everybody from afar; Quebec's official list calls its cities towns
BIG = {"Toronto", "Vancouver", "Calgary", "Edmonton", "Winnipeg", "Regina", "Saskatoon", "Kelowna", "Burnaby", "Surrey", "Kamloops", "Nanaimo", "Lethbridge", "Red Deer", "Thunder Bay",
       "Whitehorse", "Yellowknife", "Iqaluit", "Montréal", "Québec", "Ottawa", "Halifax", "Hamilton", "Mississauga", "Brampton", "Laval", "Gatineau", "Longueuil", "Sherbrooke",
       "Saguenay", "Lévis", "Trois-Rivières", "St. John's", "Moncton", "Fredericton", "Saint John", "Charlottetown", "Sydney", "Kingston"}


def fold(s):
    """Lower case, without accents."""
    return "".join(c for c in unicodedata.normalize("NFKD", (s or "").lower()) if not unicodedata.combining(c))


def towns(canada=True):
    """[(name, "city", "town" or "village", province, state or country, lat, lon)]: those of Canada, which come with the dashboard (tools/make_towns.py), and what was
    fetched with a region elsewhere (places_fetch.towns)."""
    own = os.path.join(os.path.dirname(os.path.abspath(__file__)), "towns.csv")
    for path in ([own] if canada else []) + sorted(glob.glob(os.path.join(os.path.dirname(DB), "towns-*.csv"))):
        with open(path, encoding="utf8", newline="") as f:
            yield from ((n, k, p, float(la), float(lo)) for n, k, p, la, lo in csv.reader(f, delimiter=";"))


@functools.lru_cache(1)
def towns_by_square(_stamp):
    """{(whole degree north, east): [town]}"""
    out = {}
    for t in towns():
        out.setdefault((math.floor(t[3]), math.floor(t[4])), []).append(t)
    return out


def towns_near(lat, lon):
    """All towns that are less than a degree away."""
    try:
        stamp = os.path.getmtime(os.path.dirname(DB))
    except OSError:
        stamp = 0
    squares, y, x = towns_by_square(stamp), math.floor(lat), math.floor(lon)
    return [t for j in (y - 1, y, y + 1) for i in (x - 1, x, x + 1) for t in squares.get((j, i), ())]


def ok():
    return os.path.exists(DB)


def db():
    """This thread's connection; a newer file is noticed."""
    try:
        made = os.stat(DB).st_mtime_ns
    except OSError:
        return None
    if getattr(_local, "made", None) != made:
        _local.db, _local.made = sqlite3.connect(f"file:{DB}?mode=ro&immutable=1", uri=True), made
        _local.fields = FIELDS + (", p.has, p.hours" if any(c[1] == "has" for c in _local.db.execute("PRAGMA table_info(place)")) else ", '', ''")      # lists made before 28 December 2026
        _local.last = dict(_local.db.execute("SELECT kind, id FROM last"))
    return _local.db


FIELDS = "p.id, p.name, p.kind, p.address, p.phone, p.web, p.lat, p.lon, p.weight"


OWN = []            # [latitude, longitude, name, marks] from the person: a small letter for what it has, a capital for what it hasn't ("dP")
SELLS = {"fuel": "dpx", "propane": "px", "hardware": "x", "department": "x"}        # what can be said about these kinds


def own_entry(p):
    """What the person said about this place: its line in OWN, or None."""
    k = _cos(p["lat"])
    near = [(math.hypot(o[0] - p["lat"], (o[1] - p["lon"]) * k) * 111.2, o[2] != p["name"], o) for o in OWN if abs(o[0] - p["lat"]) < 0.002]
    near = [x for x in near if x[0] < (0.15 if not x[1] else 0.03)]          # a new edition of the list may move it a little, or name it anew
    return min(near, key=lambda x: (x[1], x[0]))[2] if near else None


def merged(has, own):
    """The marks of the list, put right by the person's."""
    for c in own:
        low = c.lower()
        has = has.replace(low, "").replace({"d": "n", "x": "w"}.get(low, low), "") + (low if c.islower() else "n" if low == "d" else "")
    return has


def _place(r):
    p = dict(zip(("id", "name", "kind", "address", "phone", "web", "lat", "lon", "weight", "has", "hours"), r))
    if OWN and p["kind"] in SELLS:
        o = own_entry(p)
        if o:
            p["has"] = merged(p["has"] or "", o[3])
    return p


def say(p, mark, yes):
    """The person says that this place has diesel, propane or an exchange, or hasn't."""
    o = own_entry(p)
    if not o:
        o = [p["lat"], p["lon"], p["name"], ""]
        OWN.append(o)
    o[3] = o[3].replace(mark, "").replace(mark.upper(), "") + (mark if yes else mark.upper())


def words(text):
    """The typed words, for the index: every word must begin a word of the place's name or address."""
    clean = "".join(c if c.isalnum() else " " for c in fold(text)).split()
    return " ".join(f'"{w}"*' for w in clean)


def by_name(text, here=None, limit=60, named=False):
    """Places whose name or address (named: only the name) holds the typed words, the important ones first.
    here: only those within about 50 km."""
    d, q = db(), words(text)
    if d is None or not q:
        return []
    if named:
        q = f"name : ({q})"
    if here:                            # the index has a word for each half-degree square
        y, x = int((here[0] + 90) * 2), int((here[1] + 180) * 2)
        q += " AND (" + " OR ".join(f'"qq{j}x{i}"' for j in (y - 1, y, y + 1) for i in (x - 1, x, x + 1)) + ")"
    return [_place(r) for r in d.execute(f"SELECT {_local.fields} FROM (SELECT rowid AS id FROM names WHERE names MATCH ? ORDER BY rowid LIMIT ?) n "
                                         "JOIN place p ON p.id = n.id ORDER BY p.id", (q, limit))]


MARKS = {"d": "Diesel", "n": "No diesel", "p": "Fills propane", "x": "Propane exchange", "w": "Usually exchanges propane"}         # in the column "has" (places_build.marked)


def about(p, marks="dnpxw", hours=True):
    """What is known about a station or a propane place, in a few words."""
    return ", ".join([*(MARKS[c] for c in marks if c in (p.get("has") or "")), *([p["hours"]] if hours and p.get("hours") else [])])


def by_kind(kinds, here, reach, limit=30, has=""):
    """The nearest places of these kinds within reach km. has: only those with one of these MARKS."""
    found = _by_kind(kinds, here, reach, limit, has)
    if not has or not OWN:
        return found
    found = [p for p in found if any(c in p["has"] for c in has)]            # the person said that it hasn't
    ids, k = {p["id"] for p in found}, _cos(here[0])
    away = lambda p: math.hypot(p["lat"] - here[0], (p["lon"] - here[1]) * k) * 111.2
    for o in OWN:
        if any(c in o[3] for c in has) and away({"lat": o[0], "lon": o[1]}) <= reach:
            for p in _by_kind(kinds, o, 0.2, 9):
                if p["id"] not in ids and any(c in p["has"] for c in has):
                    ids.add(p["id"])
                    found.append(p)
    return sorted(found, key=away)[:limit]


def _by_kind(kinds, here, reach, limit=30, has=""):
    d = db()
    if d is None or has and "p.has" not in _local.fields:
        return []
    dlat = reach / 111.2
    k = _cos(here[0])
    dlon = reach / (111.2 * max(0.2, k))
    return [_place(r) for r in d.execute(
        f"SELECT {_local.fields} FROM spot s JOIN place p ON p.id = s.id WHERE s.south >= ? AND s.north <= ? AND s.west >= ? AND s.east <= ? "
        f"AND p.kind IN ({','.join('?' * len(kinds))}) {'AND (' + ' OR '.join(f"instr(p.has, '{c}')" for c in has if c in MARKS) + ')' if has else ''} ORDER BY (p.lat - ?) * (p.lat - ?) + (p.lon - ?) * (p.lon - ?) * ? LIMIT ?",
        (here[0] - dlat, here[0] + dlat, here[1] - dlon, here[1] + dlon, *kinds, here[0], here[0], here[1], here[1], k * k, limit))]


def on_map(south, west, north, east, zoom, limit=900):
    """The places to draw, the most important first."""
    d = db()
    kinds = [k for k, v in KINDS.items() if zoom >= v[4]]
    if d is None or not kinds:
        return []
    # they are numbered by importance: far out only the first ones need a look, or a big city would take a second
    return [_place(r) for r in d.execute(
        f"SELECT {_local.fields} FROM (SELECT id FROM spot WHERE south >= ? AND north <= ? AND west >= ? AND east <= ? AND id <= ? ORDER BY id LIMIT -1) s "
        f"CROSS JOIN place p ON p.id = s.id WHERE p.kind IN ({','.join('?' * len(kinds))}) ORDER BY s.id LIMIT ?",
        (south, north, west, east, max(_local.last.get(k, 0) for k in kinds), *kinds, limit))]


def _cos(lat):
    return math.cos(math.radians(lat))


def at(lat, lon, zoom, px=20):
    """The place whose sign on the map was tapped, or None."""
    d = px * 360 / (256 * 2 ** zoom)
    dl = d * math.cos(math.radians(lat))
    near = sorted(on_map(lat - dl, lon - d, lat + dl, lon + d, zoom), key=lambda p: math.hypot((p["lat"] - lat) / dl, (p["lon"] - lon) / d) - p["weight"] / 300)
    return near[0] if near else None
