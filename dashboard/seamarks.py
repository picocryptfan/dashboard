"""Buoys, beacons, lights, fog signals and radar beacons of the official Canadian and American charts, with what the chart knows about each: its name,
colour, how its light flashes. For the finger that touches one of them on the map: what is that?

They come in the same answer as the rocks (rocks.py) when an area's charts are downloaded, so they are there without internet too, and are kept
in ~/.cache/gridsquare/marks.db. Not for navigation: buoys drift, are taken in for the winter, and charts have mistakes."""
import contextlib
import json
import math
import os
import re
import sqlite3
import textwrap
import time
import urllib.parse

import govpace
import rocks
from geo import tile_x, tile_y

FILE = os.path.expanduser("~/.cache/gridsquare/marks.db")
Z = 11                      # the same tiles as those of the rocks
OLD = 365 * 86400
TABLE = {"CA": "tiles", "US": "tiles_us"}
DOT = 0.00028               # metres: a dot of the screen, as map servers count it
SAME = 1.5                  # metres: things on one chart that are this close stand on one another
# what is kept of the chart's words, and how the American server calls it
KEEP = {"OBJNAM": "Object name", "COLOUR": "Colour", "COLPAT": "Colour pattern", "CATLAM": "Category of lateral mark", "CATCAM": "Category of cardinal mark",
        "CATSPM": "Category of special purpose mark", "BOYSHP": "Buoy shape", "BCNSHP": "Beacon shape", "CATMOR": "Category of mooring/warping facility", "STATUS": "Status",
        "LITCHR": "Light characteristic", "SIGGRP": "Signal group", "SIGPER": "Signal period", "HEIGHT": "Height", "VALNMR": "Value of nominal range", "CATLIT": "Category of light",
        "SECTR1": "Sector limit one", "SECTR2": "Sector limit two", "CATFOG": "Category of fog signal", "CATRTB": "Category of radar transponder beacon"}
BODY = ("BOYLAT", "BOYCAR", "BOYISD", "BOYSAW", "BOYSPP", "BOYINB", "BCNLAT", "BCNCAR", "BCNISD", "BCNSAW", "BCNSPP", "LITFLT", "LITVES", "MORFAC")       # what carries the rest
CARRIED = ("LIGHTS", "FOGSIG", "RTPBCN", "DAYMAR")


# ------------------------------------------------------------------ taking them out of the server's answer
def _value(a, key):
    for k in (key, KEEP[key], KEEP[key] + " "):         # some of the American names end with a blank
        v = a.get(k)
        if v not in (None, "", "Unknown", "Null"):
            return str(v)[:80]
    return ""


def _n(a, key):
    try:
        v = float(a.get(key))
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def drawn(least, px):
    """Whether something that is only shown on maps of 1 : least and closer is there with so many metres a dot."""
    return not least or px / DOT <= least * 1.4


def read(results):
    """[{"lat", "lon", "scale", "least", "id", "things": [{"kind", ...}]}]: what stands at one place of one chart belongs together, the one that carries the others first."""
    places = {}
    for x in results:
        a, g = x.get("attributes") or {}, x.get("geometry") or {}
        kind = a.get("objectType")
        if kind not in BODY + CARRIED or "x" not in g:
            continue
        try:
            la, lo, scale, least = float(g["y"]), float(g["x"]), int(float(a.get("compilationScale") or 0)), int(_n(a, "SCAMIN") or _n(a, "Scale minimum") or 0)
        except (TypeError, ValueError):
            continue
        cell = str(a.get("cellName") or "")
        key = cell, round(la * 111_195 / SAME), round(lo * 111_195 * math.cos(math.radians(la)) / SAME)
        p = places.setdefault(key, {"lat": round(la, 6), "lon": round(lo, 6), "scale": scale, "least": 0, "id": f"{cell} {a.get('rcid')}", "things": []})
        p["least"] = max(p["least"], least or 10 ** 9)              # drawn on a map of this scale and closer: for as long as any of them is
        p["things"].append({"kind": kind, **{k: v for k in KEEP if (v := _value(a, k))}})
    for p in places.values():
        p["things"].sort(key=lambda t: (BODY + CARRIED).index(t["kind"]))
    return list(places.values())


# ------------------------------------------------------------------ keeping
def _open(write=False):
    if write:
        os.makedirs(os.path.dirname(FILE), exist_ok=True)
    db = sqlite3.connect(FILE if write else f"file:{urllib.parse.quote(FILE)}?mode=ro", uri=not write, timeout=20)
    if write:
        db.executescript("".join(f"CREATE TABLE IF NOT EXISTS {t} (x INT, y INT, at REAL, PRIMARY KEY (x, y)) WITHOUT ROWID;" for t in TABLE.values())
                         + "CREATE TABLE IF NOT EXISTS marks (id TEXT PRIMARY KEY, x INT, y INT, lat REAL, lon REAL, mark TEXT);"
                         "CREATE INDEX IF NOT EXISTS lat ON marks (lat); CREATE INDEX IF NOT EXISTS tile ON marks (x, y);")
    return contextlib.closing(db)


def saved(keys, now=None, who="CA"):
    """Those of these tiles that are saved and not too old."""
    if not keys or not os.path.exists(FILE):
        return set()
    xs, ys, now = [k[0] for k in keys], [k[1] for k in keys], now or time.time()
    try:
        with _open() as db:
            return {(x, y) for x, y in db.execute(f"SELECT x, y FROM {TABLE[who]} WHERE x BETWEEN ? AND ? AND y BETWEEN ? AND ? AND at > ?",
                                                  (min(xs), max(xs), min(ys), max(ys), now - OLD))} & set(keys)
    except sqlite3.Error:
        return set()


def keep(results, x0, y0, x1, y1, who="CA"):
    """Save what the answer about these tiles has. Raises OSError if it can't be written."""
    rows = [(m["id"], tile_x(m["lon"], Z), tile_y(m["lat"], Z), m["lat"], m["lon"], json.dumps(m, separators=(",", ":"))) for m in read(results)]
    try:
        with _open(True) as db, db:
            db.execute(f"DELETE FROM marks WHERE x BETWEEN ? AND ? AND y BETWEEN ? AND ? AND id {'' if who == 'US' else 'NOT '}LIKE 'US%'", (x0, x1, y0, y1))
            db.executemany("INSERT OR REPLACE INTO marks VALUES (?, ?, ?, ?, ?, ?)", rows)
            db.executemany(f"INSERT OR REPLACE INTO {TABLE[who]} VALUES (?, ?, ?)", [(x, y, time.time()) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)])
    except sqlite3.Error as err:
        raise OSError(f"sea marks not saved: {err}") from err


def near(lat, lon, metres, px=1.0):
    """The marks within so many metres, the nearest first. One that is on two charts comes once, from the more detailed one."""
    if not os.path.exists(FILE):
        return []
    dy, dx = metres / 111_195, metres / (111_195 * math.cos(math.radians(lat)))
    try:
        with _open() as db:
            got = [json.loads(m) for (m,) in db.execute("SELECT mark FROM marks WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?", (lat - dy, lat + dy, lon - dx, lon + dx))]
    except (sqlite3.Error, ValueError):
        return []
    return sort_out(got, lat, lon, metres, px)


def sort_out(marks, lat, lon, metres, px=1.0):
    out, k = [], math.cos(math.radians(lat))

    def far(a, b):
        return math.hypot(a["lat"] - b["lat"], (a["lon"] - b["lon"]) * k) * 111_195
    here = {"lat": lat, "lon": lon}
    for m in sorted(marks, key=lambda m: m["scale"] or 1e9):
        if far(m, here) <= metres and drawn(m.get("least"), px) and not any(o["things"][0]["kind"] == m["things"][0]["kind"] and far(o, m) <= max(15, m["scale"] * 0.001) for o in out):
            out.append(m)
    return sorted(out, key=lambda m: far(m, here))


# ------------------------------------------------------------------ in plain words
SHAPE = {"conical (nun, ogival)": "pointed buoy", "can (cylindrical)": "can buoy", "spherical": "round buoy", "pillar": "pillar buoy", "spar (spindle)": "spar buoy", "barrel (tun)": "barrel buoy",
         "super-buoy": "very large buoy", "ice buoy": "ice buoy", "stake, pole, perch, post": "post", "beacon tower": "tower", "lattice beacon": "lattice mast", "pile beacon": "piles",
         "withy": "stick", "cairn": "pile of stones", "buoyant beacon": "floating beacon"}
FOR = {"general warning mark": "A warning: look for a note on it", "leading mark": "Leading mark: two of these in one line show the way", "recreation zone mark": "Edge of an area for swimming or sport",
       "speed limit mark": "A speed limit begins or ends here", "ODAS (Ocean-Data-Acquisition-System)": "Measures weather and waves", "TSS mark (Traffic Separation Scheme)": "Edge of a shipping lane",
       "control mark": "Something isn't allowed here: look for the sign on it", "entry prohibited mark": "Don't go in", "anchoring prohibited mark": "Don't anchor", "berthing prohibited mark": "Don't tie up here",
       "anchorage mark": "Edge of an anchorage", "marine farm mark": "Fish or shellfish farm", "private mark": "A private mark", "yellow buoy": "", "mooring mark": "For tying up", "recording mark": "Measures something: keep clear", "measured distance mark": "End of a measured mile"}


def _colours(t):
    c = [x.strip() for x in t.get("COLOUR", "").split(",") if x.strip()]
    if len(c) > 3 or not c:
        return " and ".join(dict.fromkeys(c))
    return c[0] if len(set(c)) == 1 else "-".join(c)


def _meaning(t):
    """What to do about it. Canada and the US: red on the right coming in from the sea."""
    side, corner = t.get("CATLAM", ""), t.get("CATCAM", "")
    if side.startswith("preferred"):
        return f"Two channels part here. For the main one keep it on your {'right' if 'to port' in side else 'left'}, coming in from the sea"
    if side:
        return f"Keep it on your {'left' if side.startswith('port') else 'right'} when you come in from the sea or go upstream"
    if corner:
        return f"The safe water is {corner.split()[0]} of it"
    if t["kind"][3:] == "ISD":
        return "Stands on a danger, with safe water all around it"
    if t["kind"][3:] == "SAW":
        return "Safe water all around it, often where a channel begins"
    out = []
    for s in filter(None, (s.strip() for s in t.get("CATSPM", "").split(","))):
        thing = re.sub(r" ?mark\b", "", s)
        out.append(FOR.get(s, "" if "unknown" in s else f"Marks {'an' if thing[:1] in 'aeiou' else 'a'} {thing}"))
    return "; ".join(x for x in out if x)


def _name(t):
    kind, shape = t["kind"], SHAPE.get(t.get("BOYSHP") or t.get("BCNSHP"), "")
    if kind == "MORFAC":
        what = t.get("CATMOR", "mooring").replace("(s)", "s")
    elif kind in ("LITFLT", "LITVES"):
        what = "light ship"
    else:
        what = shape or ("buoy" if kind.startswith("BOY") else "beacon")
    return " ".join(x for x in (_colours(t), what) if x)


def light(t):
    """How its light looks, in words: "red, 2 flashes every 6 s"."""
    if t.get("CATLIT", "").startswith("air obstruction"):
        return "Warning light for aircraft"
    how, every = t.get("LITCHR", ""), t.get("SIGPER", "")
    group = re.search(r"\d+(?:\+\d+)*", t.get("SIGGRP", ""))
    n = group[0] if group and group[0] not in ("0", "1") else ""
    every = f"every {float(every):g} s" if re.fullmatch(r"[\d.]+", every) and float(every) else ""
    if "isophase" in how:
        does = f"{float(t['SIGPER']) / 2:g} s on, {float(t['SIGPER']) / 2:g} s off" if every else "as long on as off"
    elif "occulting" in how:
        does = f"goes dark {n + ' times ' if n else ''}{every}" if every else "with short breaks"
    elif how == "fixed":
        does = "steady"
    elif "flash" in how or "quick" in how:
        kind = "quick flash" if "quick" in how else "long flash" if "long" in how else "flash"
        does = f"{n} {kind}es {every}" if n else f"a {kind} {every}" if every else f"{kind}es"
        if how.startswith("fixed"):
            does = "steady, and " + does
    elif "alternating" in how:
        does = f"changes colour {every}"
    elif "morse" in how.lower():
        does = f"Morse {t.get('SIGGRP', '').strip('()')} {every}"
    else:
        does = every
    out = ", ".join(x for x in (_colours(t), does.strip()) if x) or "no more is known"
    if t.get("SECTR1") and t.get("SECTR2"):
        out += f", from {float(t['SECTR1']):.0f}° to {float(t['SECTR2']):.0f}°"
    more = [f"{float(t['HEIGHT']):g} m high" if t.get("HEIGHT") else "", f"seen for {float(t['VALNMR']):g} nautical miles" if t.get("VALNMR") else ""]
    return "Light: " + ", ".join(x for x in (out, *more) if x)


def words(m):
    """(title, lines) for the card of a mark."""
    first, lines = m["things"][0], []
    if first["kind"] in CARRIED:
        title = {"LIGHTS": "Light", "FOGSIG": "Fog signal", "RTPBCN": "Radar beacon", "DAYMAR": "Board seen by day"}[first["kind"]]
    else:
        title = _name(first)
        title = title[:1].upper() + title[1:]
        lines.append(_meaning(first))
    name = next((t["OBJNAM"] for t in m["things"] if t.get("OBJNAM")), "")
    if name:
        title = f"{title}: {name}"
    lights = [light(t) for t in m["things"] if t["kind"] == "LIGHTS"]
    lines += list(dict.fromkeys(lights))[:3]
    if len(set(lights)) > 3:
        lines.append(f"And {len(set(lights)) - 3} more lights in other directions")
    for t in m["things"]:
        if t["kind"] == "FOGSIG":
            lines.append(f"In fog: {t.get('CATFOG', 'a sound')}")
        elif t["kind"] == "RTPBCN":
            lines.append("Shows itself on a radar" + (f" as {t['SIGGRP'].strip('()')} in Morse" if t.get("SIGGRP") else ""))
        elif t["kind"] == "DAYMAR" and t.get("COLOUR"):
            lines.append(f"Board: {_colours(t)}")
    if any("private" in t.get("STATUS", "") for t in m["things"][:1]):
        lines.append("Put there privately, not by the coast guard")
    return title, [x for x in lines if x]


def entry(m):
    return *words(m), m["things"][0]["kind"], (m["lat"], m["lon"])


# ------------------------------------------------------------------ everything else at a place, asked for when the finger is there
AREAS = {"RESARE": "Restricted area", "ACHARE": "Anchorage", "ACHBRT": "Place to anchor", "CTNARE": "Caution area", "CBLARE": "Cables on the bottom", "PIPARE": "Pipelines on the bottom",
         "MARCUL": "Fish or shellfish farm", "DRGARE": "Dredged channel", "FAIRWY": "Fairway", "TSSLPT": "Shipping lane, one way", "TSEZNE": "Between two shipping lanes: stay out", "TSSRON": "Roundabout for ships",
         "PRCARE": "Take special care here", "ISTZNE": "Inshore traffic zone", "FERYRT": "Ferry route", "MIPARE": "Military practice area", "SPLARE": "Seaplane landing area", "DMPGRD": "Dumping ground",
         "DWRTPT": "Route for deep ships", "ICEARE": "Ice", "OSPARE": "Offshore works", "SUBTLN": "Submarine lane", "WEDKLP": "Weed or kelp", "SNDWAV": "Sand waves on the bottom",
         "TIDEWY": "Tide way", "WATTUR": "Rough water: eddies, breakers or overfalls", "UNSARE": "Not surveyed", "TWRTPT": "Two-way route", "RCTLPT": "Recommended direction of traffic", "CTSARE": "Cargo is moved between ships here"}
THINGS = {"CBLSUB": ("Cable on the bottom", "Don't anchor"), "PIPSOL": ("Pipeline on the bottom", "Don't anchor"), "CBLOHD": ("Power line overhead", ""), "BRIDGE": ("Bridge", ""),
          "RECTRC": ("Recommended track", ""), "NAVLNE": ("Leading line", "Two marks in one line show it"), "RDOCAL": ("Radio calling point", "Ships report by radio here"),
          "SMCFAC": ("For small boats", ""), "HRBFAC": ("Harbour", ""), "LNDMRK": ("Landmark", ""), "PILPNT": ("Post in the water", ""), "PILBOP": ("Pilots board here", ""), "SILTNK": ("Tank or silo", ""),
          "CRANES": ("Crane", ""), "BERTHS": ("Berth", ""), "SLCONS": ("Built on the shore", ""), "OBSTRN": ("Obstruction", "Keep clear"), "UWTROC": ("Rock", "Keep clear"), "WRECKS": ("Wreck", ""),
          "CGUSTA": ("Coast guard station", ""), "RSCSTA": ("Rescue station", ""), "RADSTA": ("Radar station", ""), "RDOSTA": ("Radio station", ""), "SISTAT": ("Signal station, traffic", ""),
          "SISTAW": ("Signal station, warnings", ""), "SPRING": ("Spring on the bottom", ""), "TS_FEB": ("Tidal stream", ""), "CURENT": ("Current", ""), "LOGPON": ("Log pond", ""), "GATCON": ("Gate", ""),
          "DAMCON": ("Dam", ""), "FSHFAC": ("Fishing gear or trap", ""), "FLODOC": ("Floating dock", ""), "HULKES": ("Hulk", ""), "PONTON": ("Pontoon", ""), "OFSPLF": ("Platform", "Keep clear"),
          "CONVYR": ("Conveyor", ""), "PIPOHD": ("Pipeline overhead", ""), "OILBAR": ("Oil barrier", ""), "LOKBSN": ("Lock", ""), "DYKCON": ("Dike", ""), "AIRARE": ("Airport", "")}
BOTTOM = {"covers and uncovers": "comes out at low water", "always under water/submerged": "always under water", "awash": "just awash at low water", "always dry": "always dry"}
DETAIL = ("CATREA", "RESTRN", "CATACH", "CATSCF", "CATHAF", "CATLMK", "CATWRK", "CATOBS", "CATCBL", "CATPIP", "CATMFA", "CATSLC", "CATWED")
AROUND = 22                 # px around the finger
# the same names as the American server writes them, some with a blank at the end
WRITTEN = {"Depth range value 1": "DRVAL1", "Depth range value 2": "DRVAL2", "Value of depth contour": "VALDCO", "Value of sounding": "VALSOU", "Water level effect": "WATLEV",
           "Nature of surface": "NATSUR", "Restriction": "RESTRN", "Orientation": "ORIENT", "Information": "INFORM", "Object name": "OBJNAM", "Scale minimum": "SCAMIN",
           "Vertical clearance": "VERCLR", "Vertical clearance, safe": "VERCSA", "Vertical clearance, closed": "VERCCL", "Category of restricted area": "CATREA", "Category of anchorage": "CATACH",
           "Category of small craft facility": "CATSCF", "Category of harbour facility": "CATHAF", "Category of landmark": "CATLMK", "Category of wreck": "CATWRK", "Category of obstruction": "CATOBS",
           "Category of cable": "CATCBL", "Category of pipeline / pipe": "CATPIP", "Category of marine farm/culture": "CATMFA", "Category of shoreline construction": "CATSLC",
           "Category of weed/kelp": "CATWED"}


def _way(p, q, k):
    """Metres from the finger (0, 0) to the line from p to q."""
    dx, dy = q[0] - p[0], q[1] - p[1]
    t = max(0, min(1, -(p[0] * dx + p[1] * dy) / (dx * dx + dy * dy or 1)))
    return math.hypot(p[0] + t * dx, p[1] + t * dy)


def _far(g, lat, lon):
    """Metres from the finger to a point or line; 0 inside an area."""
    k = 111_195 * math.cos(math.radians(lat))
    if "x" in g:
        return math.hypot((g["x"] - lon) * k, (g["y"] - lat) * 111_195)
    if "rings" in g:
        inside = False
        for ring in g["rings"]:
            for p, q in zip(ring, ring[1:]):
                if (p[1] > lat) != (q[1] > lat) and lon < (q[0] - p[0]) * (lat - p[1]) / (q[1] - p[1]) + p[0]:
                    inside = not inside
        return 0 if inside else 1e9
    parts = [[((p[0] - lon) * k, (p[1] - lat) * 111_195) for p in line] for line in g.get("paths") or ()]
    return min((_way(p, q, k) for line in parts for p, q in zip(line, line[1:])), default=1e9)


def explain(results, lat, lon, metres, px=1.0):
    """[(title, lines, S-57 kind, its place or None)] of what the chart has under the finger, the most telling first. px: metres a dot, which decides
    what is drawn at all."""
    out, best = [entry(m) for m in sort_out(read(results), lat, lon, metres, px)[:2]], {}
    for x in results:
        a, g = x.get("attributes") or {}, x.get("geometry") or {}
        a = {WRITTEN.get(k.strip(), k): v for k, v in a.items()}
        kind, least = a.get("objectType"), _n(a, "SCAMIN")
        far = _far(g, lat, lon) if kind and kind not in BODY + CARRIED else 1e9
        if far > metres or not drawn(least, px):
            continue
        scale = _n(a, "compilationScale") or 1e9
        rank = (scale, far)
        if kind not in best or rank < best[kind][0]:
            best[kind] = rank, a, (g["y"], g["x"]) if "x" in g else None
    deep = None
    for kind, (_rank, a, at) in best.items():
        name = str(a["OBJNAM"]) if a.get("OBJNAM") not in (None, "", "Unknown", "Null") else ""
        more = [str(a[k]).replace("(s)", "s").replace(",", ", ").replace(",  ", ", ") for k in DETAIL if a.get(k) not in (None, "", "Unknown", "Null")]
        sounding = _n(a, "VALSOU")
        if kind == "SOUNDG":
            d = _n(a, "Depth")
            if d is not None:
                out.append((f"Depth {d:g} m" if d >= 0 else f"Dries: {-d:g} m above low water", ["At the lowest normal tide"], kind, at))
        elif kind == "DEPCNT" and _n(a, "VALDCO") is not None:
            out.append((f"Depth line, {_n(a, 'VALDCO'):g} m", [], kind, at))
        elif kind in ("DEPARE", "DRGARE"):
            lo, hi = _n(a, "DRVAL1"), _n(a, "DRVAL2")
            deep = "Dry at low water here" if hi is not None and hi <= 0 else f"Between {max(0, lo or 0):g} and {hi:g} m deep here" if hi is not None and hi < 9000 else f"{lo:g} m deep or more here" if lo else deep
            if kind == "DRGARE":
                out.append((AREAS[kind], [], kind, at))
        elif kind == "SBDARE":
            if a.get("NATSUR") not in (None, "", "Unknown"):
                out.append((f"Bottom: {str(a['NATSUR']).replace(',', ', ')}", [], kind, at))
        elif kind in AREAS or kind in THINGS:
            title, what = (AREAS[kind], "") if kind in AREAS else THINGS[kind]
            lines = [what] + [m[:1].upper() + m[1:] for m in more[:3]]
            if kind in ("UWTROC", "OBSTRN", "WRECKS"):
                lines.append(f"{sounding:g} m of water over it at low water" if sounding and sounding > 0 else f"Stands {-sounding:g} m above low water" if sounding else
                             BOTTOM.get(a.get("WATLEV"), "").capitalize() or "How deep is not known")
            for k, text in (("VERCLR", "{:g} m free height"), ("VERCSA", "{:g} m free height"), ("VERCCL", "{:g} m free height when closed"), ("ORIENT", "Course {:.0f}° true")):
                if _n(a, k) is not None:
                    lines.append(text.format(_n(a, k)))
            if kind in ("RESARE", "CTNARE", "PRCARE", "TSSLPT") and a.get("INFORM") not in (None, "", "Unknown", "Null"):
                lines.append(textwrap.shorten(str(a["INFORM"]), 170, placeholder=" …"))
            out.append((f"{title}: {name}" if name else title, [s for s in dict.fromkeys(lines) if s], kind, at))
    if deep:
        out.append((deep, [], "DEPARE", None))
    order = [*BODY, *CARRIED, "WRECKS", "UWTROC", "OBSTRN", "SOUNDG", *THINGS, *AREAS, "DEPCNT", "SBDARE", "DEPARE"]
    return sorted(out, key=lambda e: order.index(e[2]) if e[2] in order else 99)


def offline(lat, lon, px):
    """The same from what is saved: buoys, lights, rocks and wrecks. Depths, cables and areas only the server knows."""
    metres = AROUND * px
    out = [entry(m) for m in near(lat, lon, metres, px)[:2]]
    dy, dx = metres / 111_195, metres / (111_195 * math.cos(math.radians(lat)))
    here = [(min(_far({"x": lo, "y": la}, lat, lon) for la, lo in r["pts"]), r) for r in rocks.near(lat - dy, lon - dx, lat + dy, lon + dx)]
    for far, r in sorted(here, key=lambda x: x[0])[:1]:
        if far <= metres or r["area"]:
            d = r["depth"]
            out.append((rocks.title(r), ["How deep is not known" if d is None else f"{d:g} m of water over it at low water" if d > 0 else f"Stands {-d:g} m above low water" if d else
                                         "Just awash at low water"], {v: k for k, v in rocks.KINDS.items()}[r["rock"]], tuple(r["pts"][0]) if not r["area"] else None))
    return out


def ask(lat, lon, px, timeout=25):
    """explain() of what the chart server says now. Raises OSError. px: metres a dot of the map as it is on the screen: that decides which chart is meant."""
    metres = AROUND * px
    dy, dx = metres / 111_195, metres / (111_195 * math.cos(math.radians(lat)))
    box, got = (lat - dy, lon - dx, lat + dy, lon + dx), []
    for who, url in (("CA", rocks.URL), ("US", rocks.NOAA)):
        if who in rocks.whose(*box, beyond=0.2) and govpace.there(url, ours=who == "CA"):
            got += rocks.ask(*box, timeout, True, who, "1,2,3,4,5,6,7", px)
    return explain(got, lat, lon, metres, px)
