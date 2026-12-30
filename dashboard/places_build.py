"""Makes the index of places (~/Maps/places/places.db, read by places.py) from three sources: the official names of cities, towns
and villages, the search data of the offline street map (OpenStreetMap, all of Canada) and Overture Maps (places_fetch.py).
Takes a few minutes: python3 places_build.py"""
import glob
import json
import lzma
import math
import os
import re
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import places  # noqa: E402
import regions  # noqa: E402
from places import KINDS, fold  # noqa: E402

FOLDER = os.path.expanduser("~/Maps/places")
OSM = os.path.expanduser("~/Maps.OSM/geocoder-nlp/north-america-canada-*/geonlp-primary.sqlite")
PROV = {"alberta": "AB", "british-columbia": "BC", "manitoba": "MB", "new-brunswick": "NB", "newfoundland-and-labrador": "NL",
        "northwest-territories": "NT", "nova-scotia": "NS", "nunavut": "NU", "ontario": "ON", "prince-edward-island": "PE",
        "quebec": "QC", "saskatchewan": "SK", "yukon": "YT"}
SURE = 0.45                 # Overture says how sure it is that a place exists; less than this is left out


def table(text):
    return {k: kind for kind, names in (line.split(": ") for line in text.strip().splitlines()) for k in names.split()}


# OpenStreetMap's kinds -> ours. Those not listed: shop_* is a shop, office_* and craft_* a business, the rest is left out
FROM_OSM = table("""
fuel: amenity_fuel
restaurant: amenity_restaurant amenity_food_court
fastfood: amenity_fast_food amenity_ice_cream
cafe: amenity_cafe shop_coffee shop_tea
bakery: shop_bakery shop_pastry
bar: amenity_bar amenity_pub craft_brewery amenity_biergarten
supermarket: shop_supermarket shop_greengrocer shop_butcher shop_seafood
convenience: shop_convenience
liquor: shop_alcohol shop_wine shop_beverages
hardware: shop_hardware shop_doityourself shop_trade shop_paint shop_agrarian
department: shop_department_store shop_mall shop_variety_store shop_general shop_wholesale
outdoor: shop_outdoor shop_sports shop_fishing shop_hunting shop_boat amenity_outfitter shop_bicycle
electronics: shop_electronics shop_computer shop_mobile_phone shop_radiotechnics
pharmacy: amenity_pharmacy shop_chemist
hospital: amenity_hospital
clinic: amenity_clinic amenity_doctors healthcare_centre healthcare_clinic healthcare_physiotherapist
dentist: amenity_dentist
vet: amenity_veterinary
hotel: tourism_hotel tourism_motel tourism_guest_house tourism_hostel tourism_chalet
camp: tourism_camp_site tourism_caravan_site
garage: shop_car_repair shop_tyres shop_truck_repair amenity_vehicle_inspection
carparts: shop_car_parts
carwash: amenity_car_wash
dealer: shop_car shop_motorcycle shop_truck shop_caravan shop_atv shop_snowmobile
rental: amenity_car_rental amenity_boat_rental
charging: amenity_charging_station
parking: amenity_parking
rest: highway_rest_area highway_services
toilets: amenity_toilets amenity_shower
drinking: amenity_drinking_water amenity_water_point
bank: amenity_bank
atm: amenity_atm
post: amenity_post_office
laundry: shop_laundry
police: amenity_police
fire: amenity_fire_station
civic: amenity_townhall office_government amenity_library amenity_community_centre amenity_courthouse amenity_social_facility tourism_information
school: amenity_school amenity_college amenity_university
worship: amenity_place_of_worship
marina: leisure_marina
ramp: leisure_slipway
harbour: landuse_harbour harbour man_made_pier industrial_port
ferry: amenity_ferry_terminal
airport: aeroway_aerodrome aeroway_heliport
lighthouse: man_made_lighthouse
beach: natural_beach leisure_swimming_area
park: leisure_park leisure_nature_reserve boundary_national_park boundary_protected_area leisure_dog_park
picnic: tourism_picnic_site leisure_picnic_table
view: tourism_viewpoint waterway_waterfall
hut: tourism_wilderness_hut tourism_alpine_hut amenity_shelter
attraction: tourism_attraction tourism_museum tourism_gallery historic_memorial historic_monument historic_ruins historic_fort tourism_theme_park tourism_zoo
sports: leisure_sports_centre leisure_fitness_centre leisure_golf_course leisure_ice_rink leisure_swimming_pool leisure_stadium leisure_bowling_alley
theatre: amenity_theatre amenity_cinema amenity_arts_centre
beauty: shop_hairdresser shop_beauty shop_massage shop_tattoo
road: highway_motorway highway_trunk highway_primary highway_secondary highway_tertiary highway_unclassified highway_residential highway_living_street highway_pedestrian highway_service
path: highway_path highway_track highway_cycleway highway_footway highway_bridleway
city: place_city
town: place_town
village: place_village place_hamlet place_suburb
area: place_locality place_neighbourhood place_quarter boundary_administrative landuse_industrial place_isolated_dwelling
island: place_island place_islet place_archipelago
cape: natural_cape natural_peninsula
bay: natural_bay natural_strait
lake: natural_water water_lake
river: waterway_river waterway_stream waterway_canal
peak: natural_peak natural_volcano natural_hill
work: landuse_quarry man_made_works amenity_animal_shelter amenity_childcare amenity_taxi amenity_bus_station shop_funeral_directors""")

# Overture's basic categories -> ours (None: left out)
FROM_OVERTURE = table("""
fuel: gas_station fueling_station
restaurant: restaurant casual_eatery food_court food_service food_truck_stand food_and_drink
fastfood: fast_food_restaurant smoothie_juice_bar non_alcoholic_beverage_venue
cafe: coffee_shop cafe
bar: bar brewery lounge winery distillery dance_club nightlife_venue alcoholic_beverage_venue
supermarket: food_and_beverage_store farmers_market warehouse_club_store market
convenience: convenience_store kiosk
hardware: hardware_home_and_garden_store
department: department_store shopping_mall discount_store superstore
outdoor: sporting_goods_store
electronics: electronics_store
shop: fashion_and_apparel_store shopping flowers_and_gifts_store specialty_store arts_crafts_and_hobby_store second_hand_store books_music_and_video_store animal_and_pet_store personal_care_and_beauty_store office_supply_store toys_and_games_store musical_instrument_and_pro_audio_store
pharmacy: pharmacy_and_drug_store
hospital: hospital emergency_department emergency_or_urgent_care_facility general_hospital urgent_care_clinic
clinic: primary_care_or_general_clinic walk_in_clinic outpatient_care_facility health_care medical_service specialized_health_care physical_medicine_and_rehabilitation vision_or_eye_care_clinic pediatric_clinic diagnostics_imaging_or_lab_service
dentist: dental_clinic
vet: animal_or_pet_service
hotel: hotel lodging bed_and_breakfast resort inn private_lodging
camp: campground rv_park
garage: automotive_service vehicle_service
carparts: vehicle_parts_store
dealer: auto_dealer vehicle_dealer
rental: rental_service recreational_equipment_rental
charging: ev_charging_station
rest: rest_stop
toilets: public_restroom
bank: bank_or_credit_union
atm: atm
post: shipping_or_delivery_service
laundry: laundry_service
police: police_station
fire: fire_station
civic: government_office government_department library community_center civic_organization courthouse social_or_community_service community_and_government food_bank public_utility
school: elementary_school high_school middle_school college_university place_of_learning specialty_school education preschool
worship: christian_place_of_worship place_of_worship religious_organization muslim_place_of_worship jewish_place_of_worship hindu_place_of_worship buddhist_place_of_worship
marina: marina
harbour: pier
ferry: ferry_service
airport: airport
lighthouse: lighthouse
beach: beach
park: park national_park nature_reserve
attraction: museum art_gallery attraction amusement_park monument cultural_center zoo aquarium fort amusement_attraction historic_site
sports: gym golf_course fitness_studio sport_or_fitness_facility skating_rink swimming_pool stadium_arena sports_and_recreation sport_or_recreation_club skate_park sport_field
theatre: movie_theater theatre_venue music_venue performing_arts_venue event_venue
beauty: personal_or_beauty_service wellness_service""")
# finer kinds that the basic category hides
FINER = table("""
liquor: liquor_store beer_wine_and_spirits wine_store beer_store
bakery: bakery donut_shop
marina: marina
ramp: boat_launch
garage: automotive_repair tire_dealer_and_repair towing_service truck_repair auto_body_shop
carwash: car_wash
vet: veterinarian animal_hospital
hut: cabin mountain_hut
view: lookout scenic_viewpoint
picnic: picnic_area
post: post_office
outdoor: hunting_and_fishing_supply_store outdoor_gear bait_and_tackle boat_dealer
hardware: hardware_store home_improvement_store building_supply_store
fuel: truck_stop
propane: propane_supplier""")
OUT = {"lake", "river", "historic_site", "mountain", "geographic_entities", "bridge", "condominium", "apartment", "island", "canal", "forest", "land_feature",
       "waterfall", "cemetery", "building", "built_feature", "recreational_trail_or_path", "public_fountain", "sculpture_statue", "campus_building",
       "public_plaza", "monument", "adult_entertainment_venue", "astrological_advising", "psychic_advising", "spiritual_advising", "playground",
       "sport_court", "street_art", "sport_league", "sport_team", "parking", "parking_garage", "parking_lot"}
WEIGHT = {"city": 100, "town": 92, "village": 80, "island": 62, "airport": 70, "hospital": 72, "fuel": 66, "supermarket": 60, "department": 60,
          "ferry": 66, "marina": 58, "harbour": 56, "police": 56, "camp": 55, "hotel": 52, "pharmacy": 52, "hardware": 52, "cafe": 50, "liquor": 48,
          "restaurant": 48, "fastfood": 48, "rest": 60, "fire": 46, "bank": 46, "post": 46, "area": 44, "road": 34, "path": 30, "peak": 34, "cape": 30,
          "bay": 32, "lake": 30, "river": 26, "island ": 30, "beach": 46, "park": 42, "lighthouse": 46, "work": 16, "beauty": 18, "propane": 46, "shop": 32, "parking": 5}
ROAD_WEIGHT = {"highway_motorway": 12, "highway_trunk": 12, "highway_primary": 9, "highway_secondary": 6, "highway_tertiary": 4, "highway_service": -8}
GREATER = re.compile(r"golden horseshoe|county|comt|region|région|district|municipalit|canada|agglom|paroisse|parish|mrc|unincorporated|unorganized|québec|quebec|"
                     r"ontario|manitoba|saskatchewan|alberta|british columbia|yukon|nunavut|northwest territories|brunswick|scotia|prince edward island|newfoundland|labrador|eastern|western|northern|central", re.I)
TOWN = re.compile(r"^(?:city|town|village|municipality|ville|cité) (?:of|de) ", re.I)


def towns(add, log, boxes=None):
    """Cities, towns and villages as the governments list them (places.towns); the street map calls them all "administrative area".
    boxes: [(west, south, east, north)] of what else is put in: somebody whose maps are all in Europe has no use for the towns of Canada."""
    here = not boxes or any(w < -52 and e > -141 and n > 41.6 for w, _s, e, n in boxes)
    n = sum(add(name, kind, where, "", "", lat, lon, WEIGHT[kind], True) for name, kind, where, lat, lon in places.towns(here))
    log(f"official names: {n:,} cities, towns and villages")


def nice(name):
    """Not all in capitals: "GASS'S FOOD MART" -> "Gass's Food Mart"."""
    name = " ".join(name.split())
    if not (name.isupper() and sum(c.isalpha() for c in name) > 5):
        return name
    return " ".join(w if len(w) < 4 and i or any(c.isdigit() for c in w) else w[:1] + w[1:].lower() for i, w in enumerate(name.split()))


NUMBER = re.compile(r"\d+[A-Za-z]?([ ,;/&-]+\d*[A-Za-z]?)*")


PUMPS = re.compile(r"petro-?can|\besso\b|\bshell\b|irving|ultramar|husky|co-?op|canadian tire|gas ?(bar|station|\+)|fuel|essence|circle k|couche-tard|service station|station.service|truck ?stop", re.I)
BOTTLES = re.compile(r"propane|blue rhino|solugaz", re.I)
NO_PUMPS = re.compile(r"oil (and|&|n) gas|explor|drilling|pipeline|resources|equipment|consult|holding|heating|chauffage|head office|\.com\b", re.I)
FIELD = re.compile(r"airport|air port|a[ée]roport|airfield|air ?park|air ?strip|landing strip|a[ée]rodrome|h[eé]li(port|pad|station|sta)|water ?drome|seaplane|hydrobase|air base|\bfield\b", re.I)
NO_FIELD = re.compile(r"limo|taxi|parking|park ?.?n.? ?(fly|ride|go)|\bcars?\b|rental|shuttle|transfer|location d|stationnement|service|lounge|hotel|h[ôo]tel|\binn\b|\bcab\b|navette|travel|voyage|"
                      r"tours?\b|transport|duty free|\bgates?\b|security|baggage|store|caf[ée]|restaurant|adventure|check.?in|customs|kiss|cell ?phone", re.I)


def honest(kind, name):
    """What a place of the second source really is: it calls many things a gas station, a hospital or an airport that nobody in need should be sent to."""
    if kind in ("fuel", "propane") and not PUMPS.search(name):
        if BOTTLES.search(name):
            return "propane"                        # cylinders at a shop's door, and who fills them
        if kind == "propane" or NO_PUMPS.search(name):
            return "work"                           # heating, drilling companies
    if kind == "airport" and (NO_FIELD.search(name) or not FIELD.search(name)):
        return "work"                               # limousines to the airport, gates, airlines
    if kind == "hospital":
        if re.search(r"animal|veterin|v[ée]t[ée]rin|\bpets?\b", name, re.I):
            return "vet"
        if re.search(r"foundation|fondation|auxiliary\b(?! hosp)|council|gift shop|parking|stationnement|employees|laborator|volunteer|associates", name, re.I):
            return "work"
        if not re.search(r"hosp|hôp|h[oô]tel-dieu|emergency|urgence|health cent", name, re.I):
            return "clinic"                         # many a doctor's office calls itself one
    return kind


CHAINS = re.compile(r"petro-?canada(?! gas station & petro-pass)|canadian tire|home hardware|\brona\b", re.I)            # they say so on their pages (December 2026)
CHAINS_US = re.compile(r"home depot|\blowe'?s\b(?! foods| market)|walmart(?! neighborhood)", re.I)          # Blue Rhino or AmeriGas in front of the store
NOT_THERE = re.compile(r"petro-pass|auto service|auto cent|service cent|garden|warehouse|distribution|financial|kitchen|design|furniture", re.I)


def usual(d, table):
    """w: a shop of a chain that exchanges propane cylinders at most of its places in this country. Not known for this one, so it is said that way."""
    rows = []
    for chains, states in ((CHAINS, regions.CANADA), (CHAINS_US, regions.STATES)):
        codes = ",".join(f"'{v[0]}'" for v in states.values())
        rows += [(has + "w", i) for i, name, has in d.execute(f"SELECT id, name, has FROM {table} WHERE kind IN ('fuel', 'hardware', 'department', 'propane', 'supermarket') AND substr(address, -2) IN ({codes})").fetchall()
                 if chains.search(name) and not NOT_THERE.search(name) and "x" not in has and "w" not in has]
    d.executemany(f"UPDATE {table} SET has = ? WHERE id = ?", rows)
    return len(rows)


def marked(w, log):
    """What fuels.json (tools/make_fuels.py) knows about stations: diesel or none, propane filled there, and when it is open. In the column
    "has": d diesel, n no diesel, p fills propane, x exchanges cylinders, w usually does (usual). Where nobody noted it, nothing is said."""
    at = {}
    for i, name, kind, lat, lon in w.execute("SELECT id, name, kind, lat, lon FROM t WHERE kind IN ('fuel', 'propane')").fetchall():
        at.setdefault((int(lat * 100), int(lon * 70)), []).append((lat, lon, i, name, kind))
    has, hours = {}, {}

    def near(lat, lon, reach, kinds):
        y, x = int(lat * 100), int(lon * 70)
        some = [(math.hypot(p[0] - lat, (p[1] - lon) * math.cos(math.radians(lat))) * 111200, p) for j in (y - 1, y, y + 1) for i in (x - 1, x, x + 1) for p in at.get((j, i), ()) if p[4] in kinds]
        d, p = min(some, default=(1e9, None), key=lambda v: v[0])
        return p[2] if d < reach else None
    here, known = os.path.dirname(os.path.abspath(__file__)), []
    try:
        with open(f"{here}/fuels.json") as f:
            known = json.load(f)
    except (OSError, ValueError):
        pass
    try:
        with lzma.open(f"{here}/given/fuels-us.json.xz", "rt", encoding="utf8") as f:
            around = {(y + j, x + i) for y, x in {(round(k[0] / 100), round(k[1] / 70)) for k in at} for j in (-1, 0, 1) for i in (-1, 0, 1)}
            known += [(*r, "", "", "", "")[:7] for r in json.load(f) if (round(r[0]), round(r[1])) in around]         # only where places were downloaded
    except (OSError, ValueError, lzma.LZMAError):
        pass
    new = 0
    for lat, lon, marks, name, where, phone, when in known:
        i = near(lat, lon, 120, ("fuel",)) or near(lat, lon, 150, ("propane",))
        if i is None and "p" in marks:              # also when the shop itself is in the list, as a hardware store or a car rental
            i = w.execute("INSERT INTO t(name, kind, address, phone, web, lat, lon, weight) VALUES(?, 'propane', ?, ?, '', ?, ?, ?)",
                          (name or "Propane", where, phone, lat, lon, WEIGHT["propane"] + 4)).lastrowid
            at.setdefault((int(lat * 100), int(lon * 70)), []).append((lat, lon, i, name, "propane"))
            new += 1
        if i is not None:
            has[i] = has.get(i, "") + marks
            hours[i] = when or hours.get(i, "")
    for i, name, kind in w.execute("SELECT id, name, kind FROM t WHERE kind IN ('fuel', 'propane')").fetchall():
        if kind == "fuel" and re.search(r"truck ?stop|travel cent|card ?lock|petro-pass|flying j|\bpilot\b", name, re.I):
            has[i] = has.get(i, "").replace("n", "") + "d"          # what trucks go there for
        if kind == "propane" and re.search(r"exchange|blue rhino|[ée]change", name, re.I):
            has[i] = has.get(i, "") + "x"
    w.executemany("UPDATE t SET has = ?, hours = ? WHERE id = ?", (("".join(c for c in "dnpx" if c in m and not (c == "n" and "d" in m)), hours.get(i, ""), i) for i, m in has.items()))
    log(f"{usual(w, 't'):,} shops of chains that usually exchange propane cylinders")
    log(f"fuels: {sum('d' in m for m in has.values()):,} stations with diesel, {sum('p' in m for m in has.values()):,} fill propane ({new:,} of them new), {sum('x' in m for m in has.values()):,} exchange cylinders")


def own_name(name, extra, kind):
    """(house number, name). The source puts the house number of a place with an address first, and its real name into a second column."""
    if kind in ("road", "path") or not NUMBER.fullmatch(name):
        return "", name
    return name, (extra or "").strip()


def osm(add, log, known):
    """known: the towns that are there already: {name: [(lat, lon)]}."""
    for path in sorted(glob.glob(OSM)):
        region = path.split("north-america-canada-")[1].split("/")[0]
        src = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
        types = dict(src.execute("SELECT id, name FROM type"))
        ours = {}
        for i, t in types.items():
            k = FROM_OSM.get(t) or ("shop" if t.startswith("shop_") and t != "shop_vacant" else "work" if t.startswith(("office_", "craft_", "healthcare_")) else None)
            if k:
                ours[i] = k
        chain = {}

        def above(i):
            """(street with number, town) of the thing this one lies in."""
            if not i:
                return "", ""
            if i in chain:
                return chain[i]
            r = src.execute("SELECT name, type_id, parent FROM object_primary WHERE id = ?", (i,)).fetchone()  # noqa: B023
            if not r:
                return "", ""
            street, town = above(r[2])
            t = types.get(r[1], "")                                                                             # noqa: B023
            if t.startswith("highway_"):
                street = r[0]
            elif t in ("place_house", "building_house") and r[0][:1].isdigit():
                street = f"{r[0]} {street}".strip()
            elif t.startswith("place_") or t == "boundary_administrative":
                if TOWN.match(r[0]):
                    town = TOWN.sub("", r[0])
                elif t in ("place_city", "place_town", "place_village") or not town and not GREATER.search(r[0]):
                    town = r[0]
            chain[i] = street, town                                                                             # noqa: B023
            return street, town

        n, roads = 0, {}
        for i, name, extra, phone, web, parent, tid, lat, lon in src.execute(
                "SELECT id, name, name_extra, phone, website, parent, type_id, latitude, longitude FROM object_primary WHERE name <> '' AND type_id IN "
                f"({','.join(map(str, ours))})"):
            kind, t = ours[tid], types[tid]
            number, name = own_name(name, extra, kind)
            if not name:
                continue
            street, town = above(parent)
            if number and street and not street[:1].isdigit():
                street = f"{number} {street}"
            if t == "boundary_administrative" and TOWN.match(name):
                kind = {"c": "city", "t": "town"}.get(fold(name)[0], "village") if not name.startswith(("Cité", "Ville")) else "town"
                name = TOWN.sub("", name)
            if kind in ("road", "path", "city", "town", "village", "area"):
                street = ""
            if town == name:
                town = ""
            if kind in ("city", "town", "village"):     # the official names come first: once is enough
                if any(abs(lat - a) < 0.12 and abs(lon - o) < 0.18 for a, o in known.get(fold(name), ())):
                    continue
                known.setdefault(fold(name), []).append((lat, lon))
            elif kind == "area" and any(abs(lat - a) < 0.12 and abs(lon - o) < 0.18 for a, o in known.get(fold(name), ())):
                continue
            if kind in ("road", "path", "river"):   # many pieces of one road: once for each town
                key = name, town
                if any(abs(lat - a) < 0.15 and abs(lon - o) < 0.2 for a, o in roads.get(key, ())):
                    continue
                roads.setdefault(key, []).append((lat, lon))
            where = ", ".join(x for x in (street, f"{town} {PROV[region]}".strip()) if x)
            add(name, kind, where, phone or "", web or "", lat, lon, WEIGHT.get(kind, 40) + ROAD_WEIGHT.get(t, 0) + (6 if web or phone else 0), True)
            n += 1
        src.close()
        log(f"{region}: {n:,} places")


def overture(add, log):
    import pyarrow.parquet as pq
    files = sorted(glob.glob(f"{FOLDER}/overture-*.parquet"))[-1:] + sorted(glob.glob(f"{FOLDER}/region-*.parquet"))
    n = 0
    for batch in (b for f in files for b in pq.ParquetFile(f).iter_batches(20000)):
        for r in batch.to_pylist():
            name = (r["names"] or {}).get("primary")
            cat, sure = r["basic_category"], r["confidence"] or 0
            fine = (r["taxonomy"] or {}).get("primary")
            if not name or sure < SURE or cat in OUT or cat is None or r["operating_status"] == "permanently_closed" or len(name) > 90 \
                    or re.search(r"\btemplate\b|\bdo not use\b|\btest (page|store)\b", name, re.I):
                continue
            kind = FINER.get(fine) or FROM_OVERTURE.get(cat, "work")
            kind = honest(kind, name)
            a = (r["addresses"] or [{}])[0] or {}
            region = (a.get("region") or "").split("-")[-1]
            town = a.get("locality") or ""
            where = ", ".join(x for x in (nice(a.get("freeform") or "").strip(" ,"), f"{nice(town) if '|' not in town else ''} {region}".strip()) if x)
            weight = WEIGHT.get(kind, 40) + (sure - 0.7) * 20 + (6 if (r["brand"] or {}).get("names") else 0)
            n += add(nice(name), kind, where, (r["phones"] or [""])[0], (r["websites"] or [""])[0], r["bbox"]["ymin"], r["bbox"]["xmin"], weight, False)
    log(f"Overture: {n:,} places that the street map doesn't have")


def plain(name):
    """The name without what differs between the sources: "Canadian Tire - Toronto, ON" -> "canadiantire"."""
    s = re.split(r" [-–|(]", fold(name))[0]
    return "".join(c for c in s if c.isalnum())


def cell(lat, lon):
    """The word that stands for a half-degree square in the index (see places.by_name)."""
    return f"qq{int((lat + 90) * 2)}x{int((lon + 180) * 2)}"


def main():
    t0 = time.time()
    os.nice(10)
    log = lambda s: print(f"{time.time() - t0:4.0f} s  {s}", flush=True)       # noqa: E731
    work = f"{FOLDER}/build.db"
    for f in (work, work + ".new"):
        if os.path.exists(f):
            os.remove(f)
    w = sqlite3.connect(work, isolation_level=None)
    w.execute("PRAGMA journal_mode=OFF")
    w.execute("PRAGMA synchronous=OFF")
    w.execute("BEGIN")
    w.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, name, kind, address, phone, web, lat, lon, weight, has DEFAULT '', hours DEFAULT '')")
    pumps = {}                          # gas stations by the same squares: (lat, lon, "612 water", id)
    near, fixes = {}, []                # what is already there, by squares of about 200 m; what the second source adds to it
    count = 0

    def add(name, kind, where, phone, web, lat, lon, weight, first):
        nonlocal count
        business = KINDS[kind][3] is not None
        if business:
            key, y, x = plain(name), int(lat * 500), int(lon * 350)
            for j in (y - 1, y, y + 1):
                for i in (x - 1, x, x + 1):
                    for k, group, other, full in near.get((j, i), ()):
                        same = k == key or len(key) > 4 and len(k) > 4 and (k.startswith(key) or key.startswith(k))
                        if same and (k == key or group == KINDS[kind][3]):
                            if not first and not full:
                                fixes.append((where, phone, web, other))
                            return 0
            if kind == "fuel":          # the station, its shop and its brand under three names are one place
                house = re.match(r"(\d+)\W+(\w+)", fold(where))
                house = house and " ".join(house.groups())
                for j in (y - 1, y, y + 1):
                    for i in (x - 1, x, x + 1):
                        for la, lo, there, other in pumps.get((j, i), ()):
                            if house and house == there or math.hypot(la - lat, (lo - lon) * 0.7) * 111000 < 70:
                                if not first:
                                    fixes.append((where, phone, web, other))
                                return 0
                pumps.setdefault((y, x), []).append((lat, lon, house, count + 1))
        count += 1
        w.execute("INSERT INTO t(id, name, kind, address, phone, web, lat, lon, weight) VALUES(?,?,?,?,?,?,?,?,?)", (count, name, kind, where, phone, web, round(lat, 6), round(lon, 6), round(weight, 1)))
        if business:
            near.setdefault((y, x), []).append((key, KINDS[kind][3], count, bool(phone and where[:1].isdigit())))
        return 1
    towns(add, log, [tuple(map(float, os.path.basename(f)[:-8].split("_")[-4:])) for f in glob.glob(f"{FOLDER}/*.parquet")])
    known = {}
    for name, lat, lon in w.execute("SELECT name, lat, lon FROM t"):
        known.setdefault(fold(name), []).append((lat, lon))
    osm(add, log, known)
    overture(add, log)
    marked(w, log)
    w.executemany("UPDATE t SET address = CASE WHEN ?1 GLOB '[0-9]*' AND NOT address GLOB '[0-9]*' THEN ?1 ELSE address END, "
                  "phone = CASE WHEN phone = '' THEN ?2 ELSE phone END, web = CASE WHEN web = '' THEN ?3 ELSE web END, weight = weight + 4 WHERE id = ?4",
                  fixes)
    w.execute("COMMIT")
    log(f"{len(fixes):,} places of the street map completed with address, phone or website; making the index")
    near.clear()
    d = sqlite3.connect(work + ".new", isolation_level=None)
    d.create_function("cell", 2, cell, deterministic=True)
    d.execute("PRAGMA journal_mode=OFF")
    d.execute("PRAGMA synchronous=OFF")
    d.execute("ATTACH ? AS b", (work,))
    d.execute("BEGIN")
    # numbered by importance: the index then gives the important ones first without sorting
    d.execute("CREATE TABLE place(id INTEGER PRIMARY KEY, name TEXT, kind TEXT, address TEXT, phone TEXT, web TEXT, lat REAL, lon REAL, weight REAL, has TEXT, hours TEXT)")
    d.execute("INSERT INTO place SELECT row_number() OVER (ORDER BY weight DESC, id), name, kind, address, phone, web, lat, lon, weight, has, hours FROM b.t")
    d.execute("CREATE VIRTUAL TABLE names USING fts5(name, address, cell, content='', columnsize=0, detail=column, prefix='2 3', "
              "tokenize='unicode61 remove_diacritics 2')")
    d.execute("INSERT INTO names(rowid, name, address, cell) SELECT id, name, address, cell(lat, lon) FROM place")
    d.execute("CREATE VIRTUAL TABLE spot USING rtree(id, south, north, west, east)")
    d.execute(f"INSERT INTO spot SELECT id, lat, lat, lon, lon FROM place WHERE kind IN ({','.join('?' * len(KINDS))})",
              [k if v[3] and v[4] < 30 else "" for k, v in KINDS.items()])
    d.execute("CREATE TABLE last(kind TEXT PRIMARY KEY, id INTEGER)")       # places.on_map needn't look past these
    d.execute("INSERT INTO last SELECT kind, max(id) FROM place GROUP BY kind")
    d.execute("COMMIT")
    d.execute("DETACH b")
    d.execute("INSERT INTO names(names) VALUES('optimize')")
    n = d.execute("SELECT count(*) FROM place").fetchone()[0]
    d.close()
    w.close()
    os.remove(work)
    os.replace(work + ".new", f"{FOLDER}/places.db")
    log(f"Done: {n:,} places, {os.path.getsize(f'{FOLDER}/places.db') >> 20} MB")


if __name__ == "__main__":
    main()
