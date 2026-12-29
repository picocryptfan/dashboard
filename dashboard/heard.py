"""What the radio of a connector heard, and where it belongs: ships, aircraft and APRS stations on the map, other stations among the decoded ones,
a distress call into the alarm. Nothing is guessed: what is missing stays missing, and what was received with errors says so. No screen in here."""
import math
import re

from aprs import symbol_info
from geo import to_grid

WHAT = ("station", "ship", "aircraft", "object", "weather", "distress", "text")
OURS = "Dashboard"                                      # the origin of a position that we give to a radio
DOUBT = {"partly": "Received with errors, may be wrong", "no": "Received badly, probably wrong"}


def words(x, most=120):
    return " ".join(x.split())[:most] if isinstance(x, str) else ""


def number(x, low=-math.inf, high=math.inf):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and low <= x <= high else None


def clean(m, now):
    """The message with nothing in it but what is right, or None. Without a word about it, it counts as received with errors, and as heard now."""
    at = number(m.get("at", now), 1, now + 60)
    if m.get("what") not in WHAT or at is None:
        return None
    lat, lon = number(m.get("lat"), -90, 90), number(m.get("lon"), -180, 180)
    d = {"what": m["what"], "at": min(at, now), "by": words(m.get("by"), 12), "certain": m.get("certain") if m.get("certain") in ("yes", "no") else "partly",
         "key": words(str(m["key"]) if isinstance(m.get("key"), int) else m.get("key"), 40), "name": words(m.get("name"), 40), "from": words(m.get("from"), 40), "to": words(m.get("to"), 40),
         "text": words(m.get("text"), 300), "hz": number(m.get("hz"), 0), "course": number(m.get("course"), 0, 360), "speed_kn": number(m.get("speed_kn"), 0, 2000),
         "test": m.get("test") is True, "nmea": [x for x in (m["nmea"] if isinstance(m.get("nmea"), list) else [m.get("nmea")]) if isinstance(x, str)][:9], "lat": None, "lon": None, "place": None}
    if lat is not None and lon is not None and (lat, lon) != (0, 0):
        d.update(lat=lat, lon=lon, place=m.get("place") if m.get("place") in ("sent", "square", "list") else "sent")
    return d


def place(m, now):
    """A position that a radio's own GPS measured, as gpsd would say it, or None: not old, not vague, and not the one we gave it ourselves."""
    lat, lon, at = number(m.get("lat"), -90, 90), number(m.get("lon"), -180, 180), number(m.get("at"), now - 10, now + 60)
    acc, origin = number(m.get("accuracy_m"), 0, 500), words(m.get("origin"), 60)
    if None in (lat, lon, at, acc) or (lat, lon) == (0, 0) or not origin or origin == OURS:
        return None
    return {"class": "TPV", "mode": 2, "lat": lat, "lon": lon, "eph": max(acc, 1.0), "device": origin}


def who(d):
    return d["name"] or d["from"] or d["key"]


def is_distress(d):
    """A test counts as one unless it was read without errors."""
    return d["what"] == "distress" and not (d["test"] and d["certain"] == "yes")


def distress_words(d):
    """(what the band says, what is spoken)"""
    name = who(d)
    first = f"Distress call from {name}" if name else "Distress call, sender unknown"
    more = [d["text"]] if d["text"] else []
    if d["certain"] != "yes":
        more.append(DOUBT[d["certain"]])
    return ". ".join([first, *more]), ". ".join([first, *more])


def on_map(d):
    """Whether it gets a mark: a place, and not received badly."""
    return d["lat"] is not None and d["certain"] != "no"


def ship(d, radio):
    """(number, fields) for the ships, or None."""
    n = re.sub(r"\D", "", d["key"] or d["from"])
    if not on_map(d) or not 7 <= len(n) <= 9:
        return None
    return int(n), {"lat": d["lat"], "lon": d["lon"], "name": d["name"], "sog": d["speed_kn"], "cog": d["course"], "ts": d["at"], "src": radio}


def aircraft(d, radio):
    """(hex, entry) for the aircraft, or None."""
    k = d["key"].lower() or who(d).lower()
    if not on_map(d) or not k:
        return None
    return k, {"id": k, "call": d["name"] or d["from"] or k.upper(), "lat": d["lat"], "lon": d["lon"], "alt": 0, "ground": False, "gs": d["speed_kn"], "track": d["course"],
               "type": "", "reg": "", "squawk": "", "ts": d["at"], "src": radio}


def station(d):
    """An entry like those of APRS, or None. A place that was only looked up, or is the middle of a grid square, isn't one."""
    name = who(d)
    if not on_map(d) or not name or d["place"] != "sent":
        return None
    sym, col = symbol_info("/", "")
    said = d["text"][:120] + (f" ({DOUBT[d['certain']].lower()})" if d["certain"] != "yes" else "")
    return {"call": name, "src": d["from"] or name, "lat": d["lat"], "lon": d["lon"], "table": "/", "code": "", "kind": "object" if d["what"] == "object" else "station", "sym": sym, "col": col,
            "course": d["course"], "speed": None if d["speed_kn"] is None else d["speed_kn"] * 1.852, "comment": said.strip(), "path": "", "ts": d["at"]}


def spot(d):
    """(call, grid or None) for the decoded stations, or None."""
    call = d["from"].upper()
    if d["certain"] == "no" or not re.fullmatch(r"[A-Z0-9/]{3,12}", call) or not re.search(r"\d", call) or not d["hz"]:
        return None
    return call, to_grid(d["lat"], d["lon"], 4 if d["place"] == "square" else 6) if d["lat"] is not None and d["place"] != "list" else None


class Distress:
    """Which distress calls ring. The same one is repeated every few minutes until somebody answers it: after OK it is quiet for ten minutes."""
    QUIET = 600

    def __init__(self):
        self.calls, self.okayed = [], {}         # the newest last

    @staticmethod
    def key(d):
        return d["key"] or d["from"] or d["name"] or f"{d['lat']},{d['lon']}"

    def add(self, d, now):
        """True if it rings."""
        k = self.key(d)
        if now - d["at"] > 3600:                # an old one that comes late is in the list of what was heard
            return False
        if now - self.okayed.get(k, -1e9) < self.QUIET:
            return False
        self.calls = [c for c in self.calls if self.key(c) != k] + [d]
        return True

    def ok(self, now):
        self.okayed.update({self.key(c): now for c in self.calls})
        self.calls = []
