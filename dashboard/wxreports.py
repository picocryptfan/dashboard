"""Weather measured nearby and received by radio, in one form for the map.

A report is a dict: name, via, lat, lon, ts, and whichever of these it has: wind, gust (km/h), dir (degrees, where
it comes from), temp (C), rain (mm/h), waves (m).
"""
import time

MAX_AGE = 2 * 3600


def _report(name, via, lat, lon, ts, values):
    r = {"name": name, "via": via, "lat": lat, "lon": lon, "ts": ts}
    r.update((k, float(v)) for k, v in values.items() if isinstance(v, (int, float)))
    return r


def from_aprs(st):
    w = st.get("wx") or {}
    return _report(st["call"], f"APRS {st.get('via') or ''}".strip(), st["lat"], st["lon"], st["ts"],
                   {"wind": w.get("wind_kmh"), "gust": w.get("gust_kmh"), "dir": w.get("wind_dir"),
                    "temp": w.get("temp_c"), "rain": w.get("rain_mm_h")})


def from_sensor(name, m, pos):
    """A home weather station decoded by rtl_433. It doesn't say where it is, but it is always close to us."""
    kmh = m.get("wind_avg_km_h")
    if kmh is None and isinstance(m.get("wind_avg_m_s"), (int, float)):
        kmh = m["wind_avg_m_s"] * 3.6
    top = m.get("wind_max_km_h")
    if top is None and isinstance(m.get("wind_max_m_s"), (int, float)):
        top = m["wind_max_m_s"] * 3.6
    return _report(name, "433 MHz sensor", *pos, m["_ts"],
                   {"wind": kmh, "gust": top, "dir": m.get("wind_dir_deg"), "temp": m.get("temperature_C"),
                    "rain": m.get("rain_rate_mm_h")})


def current(app):
    """All reports from the last two hours, newest first."""
    with app.aprs.lock:
        out = [from_aprs(s) for s in app.aprs.stations.values() if s.get("wx")]
    out += [from_sensor(n, m, app.home()) for n, m in getattr(app, "sensors", {}).items()
            if "wind_avg_km_h" in m or "wind_avg_m_s" in m]
    now = time.time()
    return sorted((r for r in out if now - r["ts"] < MAX_AGE and len(r) > 5), key=lambda r: -r["ts"])
