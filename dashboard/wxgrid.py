"""Forecast of wind, gusts, rain, snow and waves for the map, hour by hour, saved for use without internet.

The forecast of one of four weather services (MODELS) and an ocean wave model, all from open-meteo.com: free for
personal use, no key, up to 10,000 places a day. The area around us is always kept up to date; other places are
fetched when the map shows them with the weather switched on.
"""
import json
import os
import threading
import time
import urllib.parse

import numpy as np

import feeds
import store
from geo import km_apart

FOLDER = f"{feeds.CACHE}/wxgrid"
AIR = "https://api.open-meteo.com/v1/forecast"
SEA = "https://marine-api.open-meteo.com/v1/marine"
HOURS = 54                      # with two days saved ahead
DAYS = [(2, "2 days"), (3, "3 days"), (5, "5 days"), (7, "7 days")]     # all of MODELS reach that far, on land and at sea
ROWS, COLS = 22, 25             # places in an area ...
# near, far and close by: degrees tall and wide, update after (s); the models run every 6 hours
SIZES = ((7.2, 10.0, 6 * 3600), (28.8, 40.0, 12 * 3600), (2.4, 3.6, 6 * 3600))
# whose forecast: short name, full name, the service's names for its weather and wave models
MODELS = {"ca": ("Canada", "Environment Canada", "gem_seamless", "meteofrance_wave", "Météo-France"),
          "eu": ("Europe", "European Centre ECMWF", "ecmwf_ifs", "ecmwf_wam", "European Centre ECMWF"),
          "us": ("USA", "US Weather Service GFS", "gfs_seamless", "ncep_gfswave025", "US Weather Service"),
          "de": ("Germany", "German Weather Service ICON", "icon_seamless", "gwam", "German Weather Service")}
PER_MINUTE, PER_DAY = 550, 9000     # places; the service allows 600 and 10,000
KEEP = 14                       # areas on disk
FIELDS = ("east", "north", "gust", "rain", "snow", "waves", "period", "wave_east", "wave_north")
# these are about the hour before the time they are given for (a sum, or the strongest), so its middle is what counts
HOUR_BEFORE = {"gust", "rain", "snow"}
SNOW_WATER = 0.7                # cm of snow from 1 mm of water, as the service counts it


class Area:
    """The forecast for one part of the map: FIELDS -> array [hour, row, column], NaN where there is none."""

    def __init__(self, key, times, data, fetched):
        self.key, self.times, self.data, self.fetched = key, times, data, fetched
        self.lat, self.lon, self.size, self.model = key         # its middle, which of SIZES, and of MODELS
        self.lats, self.lons = places(*key[:3])

    def covers(self, lat, lon):
        return self.lats[0] <= lat <= self.lats[-1] and self.lons[0] <= lon <= self.lons[-1]

    def suits(self, lat, lon, size, model, hours=0):
        """Whether it still does for this place: of that size and model, long enough, not too old, and the place well inside."""
        tall, wide, max_age = SIZES[size]
        return (self.size == size and self.model == model and len(self.times) >= hours and time.time() - self.fetched < max_age
                and abs(lat - self.lat) < tall * 0.3 and abs(lon - self.lon) < wide * 0.3)

    def at_time(self, field, t):
        """The field at time t, blended between the two hours around it; None outside the forecast."""
        x = (t - self.times[0]) / 3600 + (0.5 if field in HOUR_BEFORE else 0)
        if field not in self.data or not -1 <= x <= len(self.times) - 0.5:
            return None
        x = min(max(x, 0), len(self.times) - 1)
        i = min(int(x), len(self.times) - 2)
        f = x - i
        a = self.data[field]
        return a[i] * (1 - f) + a[i + 1] * f


def places(lat, lon, size):
    tall, wide, _ = SIZES[size]
    return (lat - tall / 2 + np.arange(ROWS) * tall / (ROWS - 1),
            lon - wide / 2 + np.arange(COLS) * wide / (COLS - 1))


def between(grid, lats, lons, lat, lon):
    """Values of the grid at the given places (arrays of one shape), smoothly blended; NaN outside it.
    Places without a value (land, for waves) are left out of the blend, so the coast has no false low values."""
    y = (lat - lats[0]) / (lats[1] - lats[0])
    x = (lon - lons[0]) / (lons[1] - lons[0])
    inside = (y >= 0) & (y <= len(lats) - 1) & (x >= 0) & (x <= len(lons) - 1)
    i = np.clip(np.nan_to_num(y).astype(int), 0, len(lats) - 2)
    j = np.clip(np.nan_to_num(x).astype(int), 0, len(lons) - 2)
    fy, fx = y - i, x - j
    total = weight = 0.0
    for di, dj, w in ((0, 0, (1 - fy) * (1 - fx)), (0, 1, (1 - fy) * fx), (1, 0, fy * (1 - fx)), (1, 1, fy * fx)):
        g = grid[i + di, j + dj]
        ok = np.isfinite(g)
        total = total + np.where(ok, g, 0) * w
        weight = weight + ok * w
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(inside & (weight >= 0.5), total / weight, np.nan)


def on_grid(grid, lats, lons, rows, cols):
    """The same as between() for every one of the latitudes `rows` with every one of the longitudes `cols`, faster."""
    ok = np.isfinite(grid)
    val, weight = np.where(ok, grid, 0), ok.astype(np.float32)
    out = []
    for axis, at, given in ((0, rows, lats), (1, cols, lons)):
        p = (at - given[0]) / (given[1] - given[0])
        i = np.clip(p.astype(int), 0, len(given) - 2)
        f = (p - i).astype(np.float32)
        f = f[:, None] if axis == 0 else f
        val, weight = (a.take(i, axis) * (1 - f) + a.take(i + 1, axis) * f for a in (val, weight))
        out.append((p >= 0) & (p <= len(given) - 1))
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(out[0][:, None] & out[1] & (weight >= 0.5), val / weight, np.nan)


def _toward(speed, coming_from):
    """Speed and the direction it comes from -> parts towards east and north."""
    a = np.radians(coming_from)
    return -speed * np.sin(a), -speed * np.cos(a)


class Forecast(threading.Thread):
    def __init__(self, app):
        super().__init__(daemon=True)
        self.app = app
        self.areas = []                 # replaced, never changed in place: the map reads it while we work
        self.status = ""
        self.look_at = None             # (lat, lon, size) of the map while the weather is shown, else None
        self.route = None               # (lat, lon): the middle of a boat's route, for the wind and waves on the way
        self.wake = threading.Event()
        self.asked = []                 # (monotonic time, places) of the last minute
        self.retry = {}                 # area key -> not before (monotonic)
        self.load()

    # ---------------- on disk
    def load(self):
        areas = []
        try:
            names = os.listdir(FOLDER)
        except OSError:
            return
        for n in names:
            if not n.endswith(".npz"):
                continue
            try:
                with np.load(f"{FOLDER}/{n}", allow_pickle=False) as z:
                    a = Area((float(z["lat"]), float(z["lon"]), int(z["size"]), str(z["model"]) if "model" in z else "ca"),
                             z["times"], {f: z[f] for f in FIELDS if f in z},
                             float(z["fetched"]))
                    if any(d.shape != (len(a.times), ROWS, COLS) for d in a.data.values()):
                        continue
            except (OSError, ValueError, KeyError, EOFError):
                continue
            if a.times[-1] > time.time():
                areas.append(a)
            elif not store.READONLY:
                os.unlink(f"{FOLDER}/{n}")          # all of it is in the past
        self.areas = self.in_order(areas)

    @staticmethod
    def path(a):
        return f"{FOLDER}/{a.lat:g}_{a.lon:g}_{a.size}{'' if a.model == 'ca' else '_' + a.model}.npz"

    def in_order(self, areas):
        """The finer ones first, those around us before others, then the newest."""
        home = self.app.home()
        return sorted(areas, key=lambda a: (SIZES[a.size][0], not a.covers(*home), -a.fetched))

    def save(self, a):
        if store.READONLY:
            return
        os.makedirs(FOLDER, exist_ok=True)
        path = self.path(a)
        with open(path + ".tmp", "wb") as f:
            np.savez_compressed(f, lat=a.lat, lon=a.lon, size=a.size, model=a.model, times=a.times, fetched=a.fetched, **a.data)
        os.replace(path + ".tmp", path)

    # ---------------- fetching
    def wanted(self):
        """Keys of the areas that need fetching: around us first, then what the map shows, then the far view."""
        home, look, model = self.app.home(), self.look_at, self.model
        out = []
        # close by comes on top of the near one, which reaches further
        for lat, lon, size in [x for x in ((*home, 0), self.route and (*self.route, 0), look and look[2] == 2 and (*look[:2], 0), look, (*home, 1)) if x]:
            if any(a.suits(lat, lon, size, model, self.hours) for a in self.areas):
                continue
            step = (1, 4, 0.5)[size]
            key = (float(round(lat / step) * step), float(round(lon / step) * step), size, model)
            if key not in out and time.monotonic() >= self.retry.get(key, 0) and abs(lat) + SIZES[size][0] / 2 < 85:
                out.append(key)
        return out

    def run(self):
        while not store.READONLY:       # test runs only show what is saved
            if feeds.Online.ok():
                key = next(iter(self.wanted()), None)       # one at a time: what is wanted may change meanwhile
                if key:
                    try:
                        self.fetch(key)
                        continue
                    except Exception as e:
                        self.retry[key] = time.monotonic() + 600
                        self.status = f"Forecast update failed ({type(e).__name__}); trying again in 10 min"
                        self.app.feed_updated()
            self.wake.wait(30)
            self.wake.clear()

    @property
    def model(self):
        """The weather service chosen, one of MODELS."""
        m = self.app.state.get("wx_model")
        return m if m in MODELS else "ca"

    @property
    def days(self):
        """So many days are saved ahead, as chosen."""
        d = getattr(self.app, "settings", {}).get("wx_days")
        return d if d in dict(DAYS) else 2

    @property
    def hours(self):
        return self.days * 24 + 6

    def show(self, pos, zoom=8):
        """The map now shows this place with the weather on (None: weather off)."""
        look = (*pos, 1 if zoom < 7 else 0 if zoom < 9.5 else 2) if pos else None
        moved = look and (not self.look_at or look[2] != self.look_at[2]
                          or km_apart(*pos, *self.look_at[:2]) > (15 if look[2] == 2 else 50))
        self.look_at = look
        if moved:
            self.wake.set()

    def ask(self, url, lat, lon, hourly, **more):
        """One request per 110 places, within the service's limits. Returns [place]{variable: values}."""
        out = []
        for i in range(0, len(lat), 110):
            la, lo = lat[i:i + 110], lon[i:i + 110]
            self.pace(len(la))
            q = urllib.parse.urlencode({"latitude": ",".join(f"{v:.2f}" for v in la),
                                        "longitude": ",".join(f"{v:.2f}" for v in lo), "hourly": ",".join(hourly),
                                        "forecast_hours": self.hours, "timeformat": "unixtime",
                                        "cell_selection": "nearest", **more}, safe=",")
            d = json.loads(feeds.http(f"{url}?{q}", timeout=40))
            d = d if isinstance(d, list) else [d]
            if len(d) != len(la):
                raise ValueError("wrong number of places")
            out += [x["hourly"] for x in d]
        return out

    def pace(self, n):
        path = f"{FOLDER}/asked.json"
        today = time.strftime("%Y-%m-%d", time.gmtime())
        d = store.read_json(path, {})
        used = d.get("n", 0) if d.get("day") == today else 0
        if used + n > PER_DAY:
            raise RuntimeError("today's limit reached")
        while True:
            now = time.monotonic()
            self.asked = [x for x in self.asked if now - x[0] < 61]
            if sum(x[1] for x in self.asked) + n <= PER_MINUTE:
                break
            time.sleep(1)
        self.asked.append((now, n))
        store.write_json(path, {"day": today, "n": used + n})

    def fetch(self, key):
        lats, lons = places(*key[:3])
        _short, _name, air, sea_model, _waves = MODELS[key[3]]
        la, lo = (g.ravel() for g in np.meshgrid(lats, lons, indexing="ij"))
        self.status = "Getting the forecast…"
        self.app.feed_updated()
        got = self.ask(AIR, la, lo, ("wind_speed_10m", "wind_direction_10m", "wind_gusts_10m", "rain", "showers",
                                     "snowfall"), models=air)
        times = np.array(got[0]["time"], np.int64)

        def grid(rows, name, where=None):
            g = np.full((len(times), ROWS * COLS), np.nan, np.float32)
            g[:, slice(None) if where is None else where] = np.array([r[name] for r in rows], np.float32).T
            return g.reshape(len(times), ROWS, COLS)
        east, north = _toward(grid(got, "wind_speed_10m"), grid(got, "wind_direction_10m"))
        data = {"east": east, "north": north, "gust": grid(got, "wind_gusts_10m"),
                "rain": grid(got, "rain") + np.nan_to_num(grid(got, "showers")), "snow": grid(got, "snowfall")}
        old = next((a for a in self.areas if a.key == key), None)
        for f in ("waves", "period", "wave_east", "wave_north"):    # the last ones, until the new ones are here
            if old and f in old.data and len(old.times) == len(times) and old.times[0] == times[0]:
                data[f] = old.data[f]
        self.put(Area(key, times, data, time.time()))
        # waves: once we know which places are on land, those aren't asked for again
        sea = np.arange(ROWS * COLS)
        if old and "waves" in old.data:
            sea = np.flatnonzero(np.isfinite(old.data["waves"]).any(axis=0).ravel())
        if len(sea):
            got = self.ask(SEA, la[sea], lo[sea], ("wave_height", "wave_direction", "wave_period"), models=sea_model)
            if got[0]["time"] != times.tolist():
                raise ValueError("waves are for other hours")
            waves = grid(got, "wave_height", sea)
            period = grid(got, "wave_period", sea)
            data = dict(data, waves=waves, period=period)
            # how fast waves of this period run over deep water, in km/h
            data["wave_east"], data["wave_north"] = _toward(5.62 * period, grid(got, "wave_direction", sea))
            self.put(Area(key, times, data, time.time()))
        self.status = ""
        self.app.feed_updated()

    def put(self, area):
        now = time.time()
        areas = [area] + [a for a in self.areas if a.key != area.key and a.times[-1] > now]
        areas = areas[:1] + sorted(areas[1:], key=lambda a: (not a.covers(*self.app.home()), -a.fetched))
        self.areas = self.in_order(areas[:KEEP])
        self.save(area)
        if not store.READONLY:
            for a in areas[KEEP:]:
                try:
                    os.unlink(self.path(a))
                except OSError:
                    pass
        self.app.feed_updated()

    # ---------------- reading
    def near(self, lat, lon):
        """The areas for these places, all of one weather service: the chosen one, or what is saved of another."""
        there = [a for a in self.areas if not (a.lats[0] > np.max(lat) or a.lats[-1] < np.min(lat)
                                               or a.lons[0] > np.max(lon) or a.lons[-1] < np.min(lon))]
        for a in there:
            if a.model == self.model:
                return [b for b in there if b.model == a.model]
        return [b for b in there if b.model == there[0].model]

    def _values(self, fields, lat, lon, t, blend=between):
        """One array per field, from the first area that knows each place; None if no area does."""
        out = None
        for a in self.near(lat, lon):
            grids = [a.at_time(f, t) for f in fields]
            if any(g is None for g in grids):
                continue
            vals = [blend(g, a.lats, a.lons, lat, lon) for g in grids]
            out = vals if out is None else [np.where(np.isfinite(o), o, v) for o, v in zip(out, vals)]
            if np.isfinite(out[0]).all():
                break
        return out

    def sample(self, kind, lats, lons, t):
        """Values of "wind", "gust", "rain", "snow" or "waves" on rows of lats and columns of lons, or None."""
        if kind == "wind":
            v = self._values(("east", "north"), lats, lons, t, on_grid)
            return None if v is None else np.hypot(*v)
        if kind == "rain":              # with the snow in it, as water: what falls, whatever it is
            v = self._values(("rain", "snow"), lats, lons, t, on_grid)
            return None if v is None else v[0] + np.nan_to_num(v[1]) / SNOW_WATER
        v = self._values((kind,), lats, lons, t, on_grid)
        return None if v is None else v[0]

    def flow(self, what, lats, lons, t):
        """[east, north] movement (km/h) of the "wind" or the "waves" on rows of lats and columns of lons, or None."""
        return self._values(("east", "north") if what == "wind" else ("wave_east", "wave_north"), lats, lons, t, on_grid)

    def at(self, lat, lon, t):
        """What the forecast says for one place: {"wind", "dir" (from), "gust", "rain", "snow", "waves",
        "period"}, or {}."""
        la, lo = np.array([float(lat)]), np.array([float(lon)])
        out = {}
        w = self._values(("east", "north"), la, lo, t)
        if w is not None and np.isfinite(w[0][0]):
            out["wind"] = float(np.hypot(w[0][0], w[1][0]))
            out["dir"] = float(np.degrees(np.arctan2(-w[0][0], -w[1][0])) % 360)
        for k in ("gust", "rain", "snow", "waves", "period"):
            v = self._values((k,), la, lo, t)
            if v is not None and np.isfinite(v[0][0]):
                out[k] = float(v[0][0])
        return out

    def area(self, lat, lon):
        """The Area used for this place, or None."""
        return next((a for a in self.near(lat, lon) if a.covers(lat, lon)), None)
