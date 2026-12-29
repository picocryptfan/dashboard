"""Satellite tracking: TLEs from CelesTrak (cached for offline use), SGP4 positions, pass predictions."""
import math
import os
import threading
import time
import urllib.request

import numpy as np

import store

try:
    from sgp4.api import Satrec, jday
except ImportError:  # pragma: no cover
    Satrec = None

CACHE = os.path.expanduser("~/.cache/gridsquare/tle.json")
RE = 6378.137
F = 1 / 298.257223563

# name, NORAD id, downlink MHz, mode, note, listen action
SATS = [
    ("ISS", 25544, 145.800, "FM", "Voice / SSTV events; APRS digi 145.825; repeater 437.800", "fm"),
    ("SO-50", 27607, 436.795, "FM", "FM repeater — uplink 145.850, 67 Hz tone", "fm"),
    ("AO-91", 43017, 145.960, "FM", "FM repeater (daylight only) — uplink 435.250, 67 Hz", "fm"),
    ("AO-7", 7530, 145.950, "SSB/CW", "1974 linear transponder (mode B 432→145)", "usb"),
    ("FO-29", 24278, 435.850, "SSB/CW", "Linear transponder 435.800–435.900", "usb"),
    ("RS-44", 44909, 435.640, "SSB/CW", "Linear transponder 435.610–435.670", "usb"),
    ("METEOR-M2-3", 57166, 137.900, "LRPT", "Weather pictures — record with SatDump", None),
    ("METEOR-M2-4", 59051, 137.100, "LRPT", "Weather pictures — record with SatDump", None),
]


def gmst(jd_ut1):
    t = (jd_ut1 - 2451545.0) / 36525.0
    g = 67310.54841 + (876600 * 3600 + 8640184.812866) * t + 0.093104 * t * t - 6.2e-6 * t ** 3
    return math.radians((g % 86400) / 240.0)


def geodetic_to_ecef(lat, lon, alt_km=0.0):
    la, lo = math.radians(lat), math.radians(lon)
    e2 = F * (2 - F)
    n = RE / math.sqrt(1 - e2 * math.sin(la) ** 2)
    return ((n + alt_km) * math.cos(la) * math.cos(lo), (n + alt_km) * math.cos(la) * math.sin(lo),
            (n * (1 - e2) + alt_km) * math.sin(la))


class Sat:
    def __init__(self, name, l1, l2, meta):
        self.name = name
        self.rec = Satrec.twoline2rv(l1, l2)
        self.meta = meta  # (name, id, mhz, mode, note, action)

    def ecef(self, t):
        g = time.gmtime(t)
        jd, fr = jday(g.tm_year, g.tm_mon, g.tm_mday, g.tm_hour, g.tm_min, g.tm_sec + (t % 1))
        e, r, _ = self.rec.sgp4(jd, fr)
        if e:
            return None
        th = gmst(jd + fr)
        c, s = math.cos(th), math.sin(th)
        return (c * r[0] + s * r[1], -s * r[0] + c * r[1], r[2])

    def subpoint(self, t):
        p = self.ecef(t)
        if not p:
            return None
        x, y, z = p
        lon = math.degrees(math.atan2(y, x))
        rxy = math.hypot(x, y)
        lat = math.atan2(z, rxy)
        e2 = F * (2 - F)
        for _ in range(4):
            n = RE / math.sqrt(1 - e2 * math.sin(lat) ** 2)
            lat = math.atan2(z + e2 * n * math.sin(lat), rxy)
        alt = rxy / math.cos(lat) - RE / math.sqrt(1 - e2 * math.sin(lat) ** 2)
        return math.degrees(lat), lon, alt

    def look(self, t, lat, lon, alt_km=0.0):
        p = self.ecef(t)
        if not p:
            return None
        ox, oy, oz = geodetic_to_ecef(lat, lon, alt_km)
        dx, dy, dz = p[0] - ox, p[1] - oy, p[2] - oz
        la, lo = math.radians(lat), math.radians(lon)
        s = math.sin(la) * math.cos(lo) * dx + math.sin(la) * math.sin(lo) * dy - math.cos(la) * dz
        e = -math.sin(lo) * dx + math.cos(lo) * dy
        u = math.cos(la) * math.cos(lo) * dx + math.cos(la) * math.sin(lo) * dy + math.sin(la) * dz
        rng = math.sqrt(dx * dx + dy * dy + dz * dz)
        el = math.degrees(math.asin(u / rng))
        az = (math.degrees(math.atan2(e, -s)) + 360) % 360
        return az, el, rng

    def shift(self, t, lat, lon):
        """Doppler: by which part of its frequency it is heard too high (+: it comes nearer) at this place, or 0 where the orbit data gives nothing."""
        a, b = self.look(t - 0.5, lat, lon), self.look(t + 0.5, lat, lon)
        return (a[2] - b[2]) / 299792.458 if a and b else 0.0           # km in one second

    def footprint_km(self, t):
        sp = self.subpoint(t)
        if not sp:
            return 0
        return RE * math.acos(RE / (RE + sp[2]))

    def heights(self, t, lat, lon):
        """Degrees above the horizon at many times at once (an array of seconds); -90 where the orbit data gives nothing."""
        days = t / 86400 + 2440587.5
        jd = np.floor(days)
        bad, r, _v = self.rec.sgp4_array(jd, days - jd)
        c = (days - 2451545.0) / 36525.0
        g = 67310.54841 + (876600 * 3600 + 8640184.812866) * c + 0.093104 * c * c - 6.2e-6 * c ** 3
        th = np.radians((g % 86400) / 240.0)
        o = geodetic_to_ecef(lat, lon)
        dx = np.cos(th) * r[:, 0] + np.sin(th) * r[:, 1] - o[0]
        dy = np.cos(th) * r[:, 1] - np.sin(th) * r[:, 0] - o[1]
        dz = r[:, 2] - o[2]
        la, lo = math.radians(lat), math.radians(lon)
        up = math.cos(la) * math.cos(lo) * dx + math.cos(la) * math.sin(lo) * dy + math.sin(la) * dz
        return np.where(bad == 0, np.degrees(np.arcsin(up / np.sqrt(dx * dx + dy * dy + dz * dz))), -90.0)

    def passes(self, lat, lon, start, hours=24, min_el=10, step=30):
        t = start + np.arange(int(hours * 3600 / step) + 1) * step
        el = self.heights(t, lat, lon)
        up = el > 0
        turn = np.flatnonzero(up[1:] != up[:-1]) + 1            # the first time after rising or setting
        rises = ([0] if up[0] else []) + [int(i) for i in turn if up[i]]
        out = []
        for a, b in zip(rises, [int(i) for i in turn if not up[i]]):
            top = a + int(el[a:b].argmax())
            if el[top] >= min_el:
                aos = self._refine(t[a] - step, t[a], lat, lon, True) if a else float(t[0])
                los = self._refine(t[b] - step, t[b], lat, lon, False)
                out.append({"aos": aos, "los": los, "max_el": float(el[top]), "tca": float(t[top]),
                            "aos_az": self.look(aos, lat, lon)[0], "los_az": self.look(los, lat, lon)[0]})
        return out

    def _refine(self, a, b, lat, lon, rising):
        for _ in range(12):
            m = (a + b) / 2
            above = self.look(m, lat, lon)[1] > 0
            if above == rising:
                b = m
            else:
                a = m
        return (a + b) / 2


class Tracker(threading.Thread):
    """Keeps TLEs fresh (weekly when online) and exposes Sat objects."""

    def __init__(self, app=None):
        super().__init__(daemon=True)
        self.app = app
        self.sats = []
        self.worked_out = None, 0, []       # (for what, when, passes)
        self.status = "no orbit data yet"
        self.updated = 0
        self.load()

    def load(self):
        if Satrec is None:
            self.status = "python-sgp4 not installed"
            return
        d = store.read_json(CACHE)
        if not d:
            return
        sats = []
        for meta in SATS:
            tle = d.get("tle", {}).get(str(meta[1]))
            if tle:
                try:
                    sats.append(Sat(meta[0], tle[0], tle[1], meta))
                except Exception:
                    pass
        self.sats = sats
        self.updated = d.get("ts", 0)
        age = (time.time() - self.updated) / 86400
        self.status = f"orbits from {time.strftime('%b %d', time.localtime(self.updated))}" + \
            (" — getting old, connect to update" if age > 21 else "")

    def fetch(self):
        out = {}
        for meta in SATS:
            url = f"https://celestrak.org/NORAD/elements/gp.php?CATNR={meta[1]}&FORMAT=tle"
            try:
                req = urllib.request.Request(url, headers={"User-Agent": store.UA})
                lines = urllib.request.urlopen(req, timeout=20).read().decode().strip().splitlines()
                l1 = next(x for x in lines if x.startswith("1 "))
                l2 = next(x for x in lines if x.startswith("2 "))
                out[str(meta[1])] = [l1.strip(), l2.strip()]
            except Exception:
                continue
            time.sleep(1)
        if out:
            old = store.read_json(CACHE, {}).get("tle", {})
            store.write_json(CACHE, {"ts": time.time(), "tle": {**old, **out}})
            self.load()
        return bool(out)

    def run(self):
        while True:
            if Satrec is not None and time.time() - self.updated > 5 * 86400:
                self.fetch()
            time.sleep(3600)

    def next_passes(self, lat, lon, hours=24, min_el=10):
        """[(satellite, pass)], the next one first. Worked out again every 20 minutes or after 10 km."""
        now, sats = time.time(), self.sats
        what = round(lat, 1), round(lon, 1), hours, min_el, [id(s) for s in sats]
        if what != self.worked_out[0] or not 0 <= now - self.worked_out[1] < 1200:
            res = [(s, p) for s in sats for p in s.passes(lat, lon, now - 900, hours, min_el)]
            self.worked_out = what, now, sorted(res, key=lambda x: x[1]["aos"])
        return [x for x in self.worked_out[2] if x[1]["los"] > now]
