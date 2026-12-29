"""Weather for places outside Canada, in the same form wx.py gives it: the National Weather Service for the United States (forecast,
warnings, marine zones), and for the rest of the world the forecast of Open-Meteo, in Europe with the warnings of MeteoAlarm."""
import json
import re
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

import feeds
import regions
import store
from geo import destination
from wxgrid import Forecast

NWS = "https://api.weather.gov"
MARINE_TEXT = "https://tgftp.nws.noaa.gov/data/forecasts/marine/{}/{}/{}.txt"
GEOCODE = "https://geocoding-api.open-meteo.com/v1/search?"
KNOWN = f"{feeds.CACHE}/weather-world.json"             # what a place belongs to: that doesn't change
# the parts of the world where the American service may have something
AMERICAN = ((23.5, -130, 50, -62), (50, -180, 73, -129), (15, -162, 24, -153), (16.5, -69, 19.5, -63), (12, 143, 21, 147))
CODES = {0: "Clear", 1: "Mainly clear", 2: "Partly cloudy", 3: "Cloudy", 45: "Fog", 48: "Freezing fog", 51: "Light drizzle", 53: "Drizzle", 55: "Drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle", 61: "Light rain",
         63: "Rain", 65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain", 71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains", 80: "Showers", 81: "Showers", 82: "Heavy showers", 85: "Snow showers",
         86: "Heavy snow showers", 95: "Thunderstorm", 96: "Thunderstorm with hail", 99: "Thunderstorm with hail"}
POINTS = "N NNE NE ENE E ESE SE SSE S SSW SW WSW W WNW NW NNW".split()


def ask(url):
    return json.loads(feeds.http(url, timeout=30))


def places(text):
    """Towns of the whole world by name, the large ones first, for the search field. Needs internet."""
    out = []
    for r in ask(GEOCODE + urllib.parse.urlencode({"name": text, "count": 8, "language": "en"})).get("results", []):
        out.append({"title": r["name"], "region": ", ".join(x for x in (r.get("admin1"), r.get("country")) if x), "lat": r["latitude"], "lon": r["longitude"], "type": "town", "icon": "location_on", "cc": r.get("country_code") or "",
                    "km": 0, "data": None})
    return out


def compass(deg):
    return None if deg is None else POINTS[int(deg / 22.5 + 0.5) % 16]


def number(text):
    """"15 to 25 km/h" -> 25"""
    n = re.findall(r"\d+", text or "")
    return int(n[-1]) if n else None


def value(x):
    v = (x or {}).get("value")
    return None if v is None else float(v)


# ------------------------------------------------------------------ the United States
def american(lat, lon):
    """What the National Weather Service calls this point, or None when it isn't its own."""
    if not any(s <= lat <= n and w <= lon <= e for s, w, n, e in AMERICAN):
        return None
    k, known = f"{lat:.1f},{lon:.1f}", store.read_json(KNOWN, {})
    if k not in known:
        try:
            p = ask(f"{NWS}/points/{lat:.2f},{lon:.2f}")["properties"]
            t = (p.get("relativeLocation") or {}).get("properties") or {}
            known[k] = {"forecast": p.get("forecast"), "hourly": p.get("forecastHourly"), "stations": p.get("observationStations"), "name": t.get("city"), "state": t.get("state"), "zone": (p.get("forecastZone") or "").rsplit("/", 1)[-1]}
        except OSError as e:
            if getattr(e, "code", None) != 404:
                raise
            known[k] = None
        store.write_json(KNOWN, dict(list(known.items())[-300:]))
    return known[k]


def marine_zones(lat, lon, most=3):
    """The coastal areas here or within about 30 km: [(id, name)]. Asked once for each place."""
    k, known = f"sea {lat:.1f},{lon:.1f}", store.read_json(KNOWN, {})
    if k not in known:
        out = {}
        for km, b in ((0, 0), *((25, b) for b in range(0, 360, 60))):
            y, x = destination(lat, lon, b, km)
            for f in ask(f"{NWS}/zones?type=coastal&include_geometry=false&point={y:.2f},{x:.2f}").get("features", []):
                out[f["properties"]["id"]] = f["properties"]["name"]
            if len(out) >= most:
                break
        known[k] = list(out.items())[:most]
        store.write_json(KNOWN, dict(list(known.items())[-300:]))
    return known[k]


def american_marine(zone, name):
    """The forecast of a coastal area, from the text the service gives out for it."""
    t = feeds.http(MARINE_TEXT.format("coastal", zone[:2].lower(), zone.lower()), timeout=30)
    t = (t.decode("utf-8", "replace") if isinstance(t, bytes) else t).replace("\r", "")
    until = re.search(r"Expires:(\d{12})", t)
    if until and datetime.strptime(until[1], "%Y%m%d%H%M").replace(tzinfo=timezone.utc) < datetime.now(timezone.utc) - timedelta(hours=12):
        return None                                             # an old one left lying there
    body = t.split(f"{zone[:3].upper()}{zone[3:]}", 1)[-1]
    one = lambda s: re.sub(r"\s+", " ", s).strip()              # noqa: E731
    warnings = [re.sub(r"\b(mon|tues|wednes|thurs|fri|satur|sun)day\b", lambda m: m[0].capitalize(), one(w).capitalize()) for w in re.findall(r"^\.\.\.(.+?)\.\.\.$", re.split(r"\n\.[A-Z]", body, maxsplit=1)[0], re.M | re.S)]
    days = [(one(a).capitalize(), one(b)) for a, b in re.findall(r"^\.([A-Z][A-Z ]+?)\.\.\.(.*?)(?=^\.[A-Z]|^\$\$|\Z)", body, re.M | re.S)]
    if not days:
        return None
    short = {"Sun": "Sunday", "Mon": "Monday", "Tue": "Tuesday", "Wed": "Wednesday", "Thu": "Thursday", "Fri": "Friday", "Sat": "Saturday"}
    days = [(" ".join(short.get(w.capitalize(), w) for w in a.split()), b) for a, b in days]
    issued = re.search(r"^(\d{3,4} [AP]M \w+ \w{3} \w{3} \d+ \d{4})$", body, re.M)
    return {"zone": name, "region": "", "updated": None, "issued": None, "said": issued[1] if issued else "", "warnings": warnings, "waves": [], "regular": [{"period": a, "wind": b} for a, b in days[:3]],
            "extended": [{"part": "", "name": a, "text": b} for a, b in days[3:7]]}


def few(areas, most=6):
    """"Coastal York; Knox; …": the first ones, and how many more."""
    a = areas.split("; ")
    return ", ".join(a[:most]) + (f" and {len(a) - most} more" if len(a) > most else "")


def american_alert(f, here):
    p = f["properties"]
    e = p.get("event") or "Weather statement"
    return {"name": e, "short": e, "type": next((k for k in ("warning", "watch", "advisory") if e.lower().endswith(k)), "statement"), "text": "\n\n".join(x for x in (p.get("description"), p.get("instruction")) if x),
            "area": few(p.get("areaDesc") or ""), "issued": p.get("sent"), "expires": p.get("ends") or p.get("expires"), "here": here, "id": p.get("id")}


def from_nws(lat, lon, p):
    d = {"fetched": time.time(), "lat": lat, "lon": lon, "source": "National Weather Service", "alerts": [], "marine": []}
    sea = marine_zones(lat, lon)
    seen = set()
    for url, here in ((f"point={lat:.2f},{lon:.2f}", True), *([("zone=" + ",".join(z for z, _n in sea), False)] if sea else [])):
        for f in ask(f"{NWS}/alerts/active?{url}").get("features", []):
            a = american_alert(f, here)
            if a["id"] not in seen and f["properties"].get("status") == "Actual":
                seen.add(a["id"])
                d["alerts"].append(a)
    d["alerts"].sort(key=lambda a: (not a["here"], {"warning": 0, "watch": 1, "advisory": 2}.get(a["type"], 3)))
    for z, name in sea:
        try:
            m = american_marine(z, name)
        except OSError:
            m = None
        if m:
            d["marine"].append(m)
    if not p.get("forecast"):                                   # out at sea: the forecast from the models
        d["city"] = from_models(lat, lon)["city"]
        return d
    hours = ask(p["hourly"] + "?units=si")["properties"]["periods"]
    city = {"name": f"{p['name']}, {p['state']}", "region": "", "updated": None, "now": {}, "periods": [], "hourly": [], "km": 0}
    for h in hours[:24]:
        city["hourly"].append({"time": h["startTime"], "temp": h["temperature"], "cond": h["shortForecast"], "pop": value(h.get("probabilityOfPrecipitation")), "wind": number(h.get("windSpeed")), "gust": number(h.get("windGust")),
                               "dir": h.get("windDirection"), "icon": None})
    for q in ask(p["forecast"] + "?units=si")["properties"]["periods"]:
        city["periods"].append({"name": q["name"].replace(" Night", " night"), "short": q["shortForecast"], "text": q["detailedForecast"], "icon": None, "temp": q["temperature"], "cls": "high" if q["isDaytime"] else "low",
                                "pop": value(q.get("probabilityOfPrecipitation"))})
    try:                                                        # what a station near there measured last; without it the forecast for this hour
        st = ask(p["stations"])["features"][0]["properties"]
        o = ask(f"{NWS}/stations/{st['stationIdentifier']}/observations/latest")["properties"]
        kpa = value(o.get("seaLevelPressure")) or value(o.get("barometricPressure"))
        r = lambda x, n=None: None if x is None else round(x, n)          # noqa: E731
        city["now"] = {"cond": o.get("textDescription"), "temp": r(value(o.get("temperature")), 1), "chill": r(value(o.get("windChill"))), "humidex": r(value(o.get("heatIndex"))), "hum": r(value(o.get("relativeHumidity"))),
                       "dew": r(value(o.get("dewpoint")), 1), "wind": r(value(o.get("windSpeed"))), "gust": r(value(o.get("windGust"))), "dir": compass(value(o.get("windDirection"))), "kpa": r(kpa and kpa / 1000, 1), "tend": None,
                       "vis": r((value(o.get("visibility")) or 0) / 1000, 1) or None, "station": st["name"], "time": o.get("timestamp"), "icon": None}
    except (OSError, KeyError, IndexError, TypeError, ValueError):
        pass
    if city["now"].get("temp") is None and city["hourly"]:
        h = city["hourly"][0]
        city["now"] = {**{k: h[k] for k in ("cond", "temp", "wind", "gust", "dir", "time")}, "station": "no station, from the forecast"}
    d["city"] = city
    return d


# ------------------------------------------------------------------ the rest of the world
def from_models(lat, lon, name=""):
    Forecast.pace(PACER, 2)
    d = ask("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
        "latitude": f"{lat:.2f}", "longitude": f"{lon:.2f}", "timezone": "auto", "forecast_days": 7, "forecast_hours": 24,
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,dew_point_2m,weather_code,wind_speed_10m,wind_gusts_10m,wind_direction_10m,pressure_msl",
        "hourly": "temperature_2m,weather_code,precipitation_probability,wind_speed_10m,wind_gusts_10m,wind_direction_10m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,precipitation_probability_max,wind_speed_10m_max,wind_gusts_10m_max,wind_direction_10m_dominant"}, safe=","))
    zone = timezone(timedelta(seconds=d.get("utc_offset_seconds", 0)))
    at = lambda s: datetime.fromisoformat(s).replace(tzinfo=zone).isoformat()                 # noqa: E731
    c, h, y = d["current"], d["hourly"], d["daily"]
    r = lambda x: None if x is None else round(x)                                              # noqa: E731
    now = {"cond": CODES.get(c["weather_code"]), "temp": c["temperature_2m"], "chill": r(c["apparent_temperature"]), "humidex": None, "hum": c["relative_humidity_2m"], "dew": c["dew_point_2m"], "wind": r(c["wind_speed_10m"]),
           "gust": r(c["wind_gusts_10m"]), "dir": compass(c["wind_direction_10m"]), "kpa": round(c["pressure_msl"] / 10, 1), "tend": None, "vis": None, "station": "the models of Open-Meteo, not measured", "time": at(c["time"]), "icon": None}
    hourly = [{"time": at(t), "temp": r(h["temperature_2m"][i]), "cond": CODES.get(h["weather_code"][i]), "pop": h["precipitation_probability"][i], "wind": r(h["wind_speed_10m"][i]), "gust": r(h["wind_gusts_10m"][i]),
               "dir": compass(h["wind_direction_10m"][i]), "icon": None} for i, t in enumerate(h["time"])]
    periods = []
    for i, t in enumerate(y["time"]):
        day, cond = datetime.fromisoformat(t).strftime("%A"), CODES.get(y["weather_code"][i]) or ""
        hi, lo, wind, gust, rain, pop = (y[k][i] for k in ("temperature_2m_max", "temperature_2m_min", "wind_speed_10m_max", "wind_gusts_10m_max", "precipitation_sum", "precipitation_probability_max"))
        text = f"{cond}. High {r(hi)}, low {r(lo)}. Wind {compass(y['wind_direction_10m_dominant'][i])} up to {r(wind)} km/h, gusts {r(gust)}." + (f" Rain or snow {rain:.0f} mm, {pop} % likely." if rain and rain >= 0.5 else "")
        periods.append({"name": day, "short": cond, "text": text, "icon": None, "temp": r(hi), "cls": "high", "pop": pop})
        periods.append({"name": day + " night", "short": cond, "text": f"Low {r(lo)}.", "icon": None, "temp": r(lo), "cls": "low", "pop": None})
    return {"fetched": time.time(), "lat": lat, "lon": lon, "source": "Open-Meteo", "alerts": [], "marine": sea_state(lat, lon, zone), "city": {"name": name, "region": "", "updated": None, "now": now, "periods": periods, "hourly": hourly, "km": 0}}


class _Pacer:
    """Counts what is asked at Open-Meteo together with the map's forecast: one limit for both."""
    asked = []


PACER = _Pacer()


def sea_state(lat, lon, zone):
    """Waves near there by the models, in the form of a marine forecast. Empty inland."""
    Forecast.pace(PACER, 1)
    try:
        y = ask("https://marine-api.open-meteo.com/v1/marine?" + urllib.parse.urlencode({
            "latitude": f"{lat:.2f}", "longitude": f"{lon:.2f}", "timezone": "auto", "forecast_days": 5, "cell_selection": "sea",
            "daily": "wave_height_max,wave_period_max,wave_direction_dominant,swell_wave_height_max"}, safe=","))
    except OSError:
        return []
    if abs(y["latitude"] - lat) > 0.4 or abs(y["longitude"] - lon) > 0.6:
        return []
    out = [(datetime.fromisoformat(t).strftime("%A"), *(y["daily"][k][i] for k in ("wave_height_max", "wave_period_max", "wave_direction_dominant", "swell_wave_height_max"))) for i, t in enumerate(y["daily"]["time"])]
    out = [f"{day}: up to {hs:.1f} m from {compass(b)}, {per:.0f} s" + (f", swell {sw:.1f} m" if sw else "") + "." for day, hs, per, b, sw in out if hs is not None]
    return [{"zone": "The sea near here", "region": "", "updated": None, "issued": None, "said": "", "warnings": [], "extended": [], "regular": [], "source": "Open-Meteo, computed, not an official marine forecast",
             "waves": [{"name": "", "text": " ".join(out)}]}] if out else []


def european_alerts(country, place=""):
    """The warnings in force in a country. They name their areas in words only, so only a name tells whether one is for the place."""
    d = ask("https://feeds.meteoalarm.org/api/v1/warnings/feeds-" + country.lower().replace(" and ", "-").replace(" ", "-"))
    now, out, seen = datetime.now(timezone.utc), [], set()
    words = [w for w in re.split(r"[,·]\s*", place) if len(w) > 3 and w != country]
    for w in d.get("warnings", []):
        info = w["alert"].get("info", [])
        i = next((i for i in info if (i.get("language") or "").lower().startswith("en")), info[0] if info else None)
        if not i or w["alert"].get("status") != "Actual" or w["alert"].get("msgType") == "Cancel":
            continue
        level = next((p["value"] for p in i.get("parameter", []) if p.get("valueName") == "awareness_level"), "")
        try:
            over = datetime.fromisoformat(i["expires"]) < now
        except (KeyError, TypeError, ValueError):
            over = False
        area = ", ".join(a.get("areaDesc") or "" for a in i.get("area", []))
        key = i.get("event"), area, i.get("onset")
        if over or "green" in level or key in seen:
            continue
        seen.add(key)
        strong = "red" in level or "orange" in level
        out.append({"name": i.get("event") or i.get("headline"), "short": i.get("event"), "type": "warning" if strong else "advisory", "text": "\n\n".join(x for x in (i.get("headline"), i.get("description"), i.get("instruction")) if x),
                    "area": area[:300], "issued": w["alert"].get("sent"), "expires": i.get("expires"), "here": any(x.lower() in area.lower() for x in words), "id": w["alert"].get("identifier")})
    out.sort(key=lambda a: (not a["here"], a["type"] != "warning"))
    return out[:25]


def country_at(lat, lon):
    """The country of Europe, if only one comes into question."""
    hits = [n for n, (_c, (s, w, n_, e), _k) in regions.COUNTRIES.items() if s <= lat <= n_ and w <= lon <= e]
    return hits[0] if len(hits) == 1 else None


def gather(lat, lon, cc="", name=""):
    """The weather of a place that isn't in Canada, or None: ask Environment Canada."""
    if cc in ("", "US", "PR", "VI", "GU"):
        p = american(lat, lon)
        if p:
            return from_nws(lat, lon, p)
        if not cc and 41 < lat < 84 and -142 < lon < -52:
            return None
    if cc == "CA":
        return None
    d = from_models(lat, lon, name.split(",")[0])
    country = next((n for n, r in regions.COUNTRIES.items() if r[0] == cc), None) if cc else country_at(lat, lon)
    if country:
        try:
            d["alerts"], d["source"] = european_alerts(country, name), "Open-Meteo, warnings MeteoAlarm"
        except OSError:
            d["source"] = "Open-Meteo, the warnings didn't come"
    else:
        d["source"] = "Open-Meteo. " + ("There are no official warnings for this country here" if cc else "Choose the place by its name to see the warnings of its country")
    return d
