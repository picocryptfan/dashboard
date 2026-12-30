"""The weather for the Dashboard: Environment Canada (MSC GeoMet OGC API, no key); for places elsewhere wx_world.py.

Fetches current conditions + forecast for the nearest city page, active alerts covering
your position, and the marine forecast for nearby zones. Everything is cached on disk
so the last forecast is still readable offline.
"""
import json
import threading
import time
import urllib.parse
from datetime import datetime, timezone

import feeds
import nav
import store
import wx_world
from geo import km_apart

API = "https://api.weather.gc.ca/collections"
CACHE = f"{feeds.CACHE}/weather.json"
FAR = 40           # km: a forecast is for a town and its surroundings, not for the next one
ELSEWHERE = f"{feeds.CACHE}/weather-places.json"        # the last places looked at, for offline


def _v(d, *path, lang="en"):
    for p in path:
        if not isinstance(d, dict):
            return None
        d = d.get(p)
    if isinstance(d, dict) and lang in d:
        return d[lang]
    return d


def _items(coll, lat, lon, r, limit=20):
    lat, lon = round(lat, 1), round(lon, 1)         # they needn't know exactly where we are
    bbox = f"{lon - r:.3f},{lat - r * 0.7:.3f},{lon + r:.3f},{lat + r * 0.7:.3f}"
    q = urllib.parse.urlencode({"f": "json", "bbox": bbox, "limit": limit, "lang": "en"})
    return json.loads(feeds.http(f"{API}/{coll}/items?{q}", timeout=30)).get("features", [])


def _inside(lat, lon, geom):
    """Point-in-polygon for GeoJSON Polygon / MultiPolygon."""
    if not geom:
        return False
    polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]] \
        if geom["type"] == "Polygon" else []
    for poly in polys:
        ring = poly[0]
        c = False
        j = len(ring) - 1
        for i in range(len(ring)):
            xi, yi = ring[i][0], ring[i][1]
            xj, yj = ring[j][0], ring[j][1]
            if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi:
                c = not c
            j = i
        if c:
            return True
    return False


def _centroid(geom):
    try:
        pts = geom["coordinates"] if geom["type"] == "Point" else None
        if pts:
            return pts[1], pts[0]
        ring = (geom["coordinates"][0][0] if geom["type"] == "MultiPolygon" else geom["coordinates"][0])
        return sum(p[1] for p in ring) / len(ring), sum(p[0] for p in ring) / len(ring)
    except (KeyError, IndexError, TypeError, ZeroDivisionError):
        return None


def parse_city(f):
    p = f["properties"]
    cc = p.get("currentConditions") or {}
    out = {"name": _v(p, "name"), "region": _v(p, "region"), "updated": p.get("lastUpdated"),
           "now": {"cond": _v(cc, "condition"), "temp": _v(cc, "temperature", "value"),
                   "chill": _v(cc, "windChill", "value"), "humidex": _v(cc, "humidex", "value"),
                   "hum": _v(cc, "relativeHumidity", "value"), "dew": _v(cc, "dewpoint", "value"),
                   "wind": _v(cc, "wind", "speed", "value"), "gust": _v(cc, "wind", "gust", "value"),
                   "dir": _v(cc, "wind", "direction", "value"), "kpa": _v(cc, "pressure", "value"),
                   "tend": _v(cc, "pressure", "tendency"), "vis": _v(cc, "visibility", "value"),
                   "station": _v(cc, "station", "value"), "time": _v(cc, "timestamp"),
                   "icon": _v(cc, "iconCode", "value")},
           "periods": [], "hourly": []}
    for fc in (p.get("forecastGroup") or {}).get("forecasts", []):
        temps = _v(fc, "temperatures", "temperature") or []
        t = temps[0] if temps else {}
        out["periods"].append({"name": _v(fc, "period", "textForecastName"),
                               "short": _v(fc, "abbreviatedForecast", "textSummary"),
                               "text": _v(fc, "textSummary"),
                               "icon": _v(fc, "abbreviatedForecast", "icon", "value"),
                               "temp": _v(t, "value"), "cls": _v(t, "class"),
                               "pop": _v(fc, "abbreviatedForecast", "pop", "value")})
    for h in (p.get("hourlyForecastGroup") or {}).get("hourlyForecasts", [])[:24]:
        out["hourly"].append({"time": h.get("timestamp"), "temp": _v(h, "temperature", "value"),
                              "cond": _v(h, "condition"), "pop": _v(h, "lop", "value"),
                              "wind": _v(h, "wind", "speed", "value"), "gust": _v(h, "wind", "gust", "value"),
                              "dir": _v(h, "wind", "direction", "value"), "icon": _v(h, "iconCode", "value")})
    return out


def parse_marine(f):
    p = f["properties"]
    out = {"zone": _v(p, "area", "value"), "region": _v(p, "area", "subRegion"), "updated": p.get("lastUpdated"),
           "regular": [], "extended": [], "waves": [], "warnings": []}

    def part(loc):
        """Which part of the zone, e.g. "eastern half" ("" for all of it)."""
        name = _v(loc, "name")
        return name.rsplit(" - ", 1)[-1] if isinstance(name, str) and name != out["zone"] else ""
    rf = p.get("regularForecast") or {}
    for loc in rf.get("locations", []):
        wc = loc.get("weatherCondition") or {}
        out["regular"].append({"part": part(loc), "period": _v(wc, "periodOfCoverage"), "wind": _v(wc, "wind"),
                               "weather": _v(wc, "weatherVisibility"), "air": _v(wc, "airTemperature"),
                               "freezing": _v(wc, "freezingSpray")})
    out["issued"] = rf.get("issuedDatetimeLocal")
    for loc in (p.get("extendedForecast") or {}).get("locations", []):
        for fp in (loc.get("weatherCondition") or {}).get("forecastPeriods", []):
            out["extended"].append({"part": part(loc), "name": _v(fp, "name"), "text": _v(fp, "value")})
    for loc in (p.get("waveForecast") or {}).get("locations", []):
        out["waves"].append({"name": _v(loc, "name"), "period": _v(loc, "weatherCondition", "periodOfCoverage"),
                             "text": _v(loc, "weatherCondition", "textSummary")})
    for loc in (p.get("warnings") or {}).get("locations", []):
        for ev in (loc.get("events") or [loc]):
            name = _v(ev, "name") or _v(ev, "type") or _v(ev, "description")
            if name:
                out["warnings"].append(str(name))
    return out


def parse_alert(f, lat, lon):
    p = f["properties"]
    return {"name": p.get("alert_name_en") or p.get("alert_short_name_en"),
            "short": p.get("alert_short_name_en"), "type": p.get("alert_type"),
            "text": p.get("alert_text_en") or "", "area": p.get("feature_name_en") or "",
            "issued": p.get("publication_datetime"), "expires": p.get("expiration_datetime"),
            "here": _inside(lat, lon, f.get("geometry")),
            "id": p.get("id") or f.get("id")}


class Weather(threading.Thread):
    def __init__(self, app):
        super().__init__(daemon=True)
        self.app = app
        self.data = store.read_json(CACHE, {})
        self.status = "waiting for internet" if not self.data else "cached"
        self.elsewhere = store.read_json(ELSEWHERE, {})         # "45.4,-75.7" -> the weather there
        self.looking = {}               # the same keys: "" while it is being fetched, else what went wrong

    @staticmethod
    def key(lat, lon):
        return f"{lat:.1f},{lon:.1f}"

    def look(self, lat, lon, cc="", name=""):
        """Get the weather of another place, in the background, unless what we have is fresh."""
        k = self.key(lat, lon)
        have = self.elsewhere.get(k)
        if self.looking.get(k) == "" or have and self.age_h(have) < 1 / 3:
            return

        def work():
            try:
                if not feeds.Online.ok():
                    raise ConnectionError
                got = self.gather(lat, lon, cc, name)
                keep = sorted({**self.elsewhere, k: got}.items(), key=lambda x: -x[1]["fetched"])
                self.elsewhere = dict(keep[:12])
                store.write_json(ELSEWHERE, self.elsewhere)
                self.looking.pop(k)
                self.app.tides.refresh((lat, lon))
            except ConnectionError:
                self.looking[k] = "no internet"
            except Exception as e:
                self.looking[k] = f"update failed ({type(e).__name__})"
            self.app.feed_updated()
        self.looking[k] = ""
        threading.Thread(target=work, daemon=True).start()

    def run(self):
        due, at, failed = 0, None, 0    # when to update next (monotonic), where the last one was for, and how often in a row it went wrong
        while True:
            *pos, cc, name = self.app.wx_home()
            if (time.monotonic() >= due or km_apart(*pos, *at) > 20) and feeds.Online.ok():
                at = pos
                try:
                    self.fetch(*pos, cc, name)
                    due, failed = time.monotonic() + 1200, 0
                except Exception as e:
                    self.status = f"update failed ({type(e).__name__})"
                    due, failed = time.monotonic() + self.wait(failed), failed + 1
            time.sleep(30)

    @staticmethod
    def wait(failed):
        """Seconds until the next try: 2 minutes, then longer and longer. A server that has shut us out doesn't open while somebody keeps knocking."""
        return min(120 * 2 ** failed, 1200)

    @staticmethod
    def gather(lat, lon, cc="", name=""):
        """Everything the weather service of a place has for it. cc: its country, if that is known."""
        d = wx_world.gather(lat, lon, cc, name)
        if d:
            return d
        d = {"fetched": time.time(), "lat": lat, "lon": lon, "source": "Environment Canada"}
        city = []
        for r in (0.7, 1.5, 3.0):
            city = _items("citypageweather-realtime", lat, lon, r, 10)
            if city:
                break
        if city:
            city.sort(key=lambda f: km_apart(lat, lon, *(_centroid(f["geometry"]) or (0, 0))))
            d["city"] = parse_city(city[0])
            c = _centroid(city[0]["geometry"])
            d["city"]["km"] = km_apart(lat, lon, *c) if c else None
        alerts = _items("weather-alerts", lat, lon, 0.6, 100)
        seen, al = set(), []
        for f in alerts:
            a = parse_alert(f, lat, lon)
            key = (a["name"], a["text"][:80])
            if key in seen:
                if a["here"]:           # the same warning for several areas: name the one we are in
                    next(x for x in al if (x["name"], x["text"][:80]) == key).update(here=True, area=a["area"])
                continue
            seen.add(key)
            al.append(a)
        al.sort(key=lambda a: (not a["here"], {"warning": 0, "watch": 1, "advisory": 2}.get(a["type"], 3)))
        d["alerts"] = al
        marine = []
        for r in (0.5, 1.2, 2.5):
            marine = _items("marineweather-realtime", lat, lon, r, 6)
            if marine:
                break
        d["marine"] = [parse_marine(f) for f in marine[:3]]
        return d

    def fetch(self, lat, lon, cc="", name=""):
        """The weather where we are, or without GPS at the chosen place. New warnings sound."""
        d = self.gather(lat, lon, cc, name)
        al = d["alerts"]
        old = {(a["name"], a["text"][:80]) for a in self.data.get("alerts", [])}
        for a in al:
            if a["here"] and a["type"] in ("warning", "watch") and (a["name"], a["text"][:80]) not in old:
                nav.play(nav.WARN_SOUND)
                nav.notify((a["name"] or "Weather alert").title(), (a["area"] or "") + " — see Weather page",
                           a["type"] == "warning")
        self.data = d
        store.write_json(CACHE, d)
        self.status = "updated " + time.strftime("%H:%M")
        self.app.feed_updated()

    def alerts(self, d=None):
        """The alerts that haven't run out (the saved ones may be old when offline)."""
        d = self.data if d is None else d
        now = datetime.now(timezone.utc)

        def current(a):
            try:
                return datetime.fromisoformat(a["expires"]) > now
            except (KeyError, TypeError, ValueError):
                return self.age_h(d) < 24       # no usable end time
        return [a for a in d.get("alerts", []) if current(a)]

    def away(self, lat, lon):
        """How many km from here the place is that the saved weather was fetched for; 0 while it is near enough to be ours. (On the way there was no internet.)"""
        d = self.data
        km = km_apart(d["lat"], d["lon"], lat, lon) if d.get("lat") is not None else 0
        return km if km > FAR else 0

    def now(self, lat, lon):
        """What was measured, unless that is no longer "now", or was measured somewhere else."""
        return {} if self.age_h() >= 3 or self.away(lat, lon) else (self.data.get("city") or {}).get("now") or {}

    def alerts_here(self, lat, lon):
        return [] if self.away(lat, lon) else [a for a in self.alerts() if a.get("here")]

    def age_h(self, d=None):
        return (time.time() - (self.data if d is None else d).get("fetched", 0)) / 3600
