"""Wind and waves along a boat's route, and whether another time to leave is calmer. From the forecast that is saved for the map (wxgrid.py).

For every full hour of the forecast the route is gone through at the boat's speed: what blows at each place when the boat is there counts, not what
blows now. Only full stretches are judged: a trip that ends after the forecast does, or goes where there is none, is said to be known in part."""
import time

import numpy as np

from geo import dist_bearing

KN = 1.852
HOURS = 48                  # how far ahead a departure is looked for
DAY = range(5, 20)          # hours of the day when leaving is suggested
STRONG_KN, HIGH_M = 20, 1.5        # from here on it is a warning: a strong wind, and waves that a small boat should know of


def places(pts, most=40):
    """(latitudes, longitudes, km from the start) along a route, some 5 km or less apart."""
    km = np.concatenate([[0], np.cumsum([dist_bearing(*p[:2], *q[:2])[0] for p, q in zip(pts, pts[1:])])])
    at = np.linspace(0, km[-1], int(min(most, max(2, km[-1] / 5 + 2))))
    return np.interp(at, km, [p[0] for p in pts]), np.interp(at, km, [p[1] for p in pts]), at


def table(forecast, lat, lon, start, hours):
    """{"wind", "gust" (kn), "waves" (m)}: [full hour from `start` on, place], NaN where nothing is known."""
    out = {k: np.full((hours, len(lat)), np.nan) for k in ("wind", "gust", "waves")}
    for h in range(hours):
        t = start + 3600 * h
        w = forecast._values(("east", "north"), lat, lon, t)
        if w is None:
            continue
        out["wind"][h] = np.hypot(*w) / KN
        for k, by in (("gust", KN), ("waves", 1)):
            v = forecast._values((k,), lat, lon, t)
            if v is not None:
                out[k][h] = v[0] / by
    return out


def trip(all_, km, kmh, start, leave):
    """What a boat meets that leaves at this time: {"leave", "wind", "gust", "waves" (the most, waves None: not known), "at": km where it is worst, "known": share of
    the way with a forecast}, or None without any."""
    x = (leave - start) / 3600 + km / kmh
    n = len(all_["wind"])
    i = np.clip(np.floor(x).astype(int), 0, n - 2)
    f, j = np.clip(x - i, 0, 1), np.arange(len(km))
    got = {k: np.where((x >= 0) & (x <= n - 1), v[i, j] * (1 - f) + v[i + 1, j] * f, np.nan) for k, v in all_.items()}
    known = np.isfinite(got["wind"])
    if not known.any():
        return None

    def most(v):
        return float(np.nanmax(v)) if np.isfinite(v).any() else None
    rough = np.fmax(got["wind"] / STRONG_KN, got["waves"] / HIGH_M)
    return {"leave": leave, **{k: most(v) for k, v in got.items()}, "at": float(km[int(np.nanargmax(rough))]), "rough": float(np.nanmax(rough)), "known": float(known.mean())}


def advise(forecast, pts, kn, now=None, hours=HOURS):
    """{"now": trip(), "calmer": trip() or None, "kn"}, or None without a forecast. Calmer: the earliest one by day that is about as calm as it gets,
    if that makes a real difference."""
    now = time.time() if now is None else now
    if len(pts) < 2 or kn < 0.5 or not getattr(forecast, "areas", None):
        return None
    lat, lon, km = places(pts)
    start = now - now % 3600
    all_ = table(forecast, lat, lon, start, hours + 8)
    first = trip(all_, km, kn * KN, start, now)
    if not first:
        return None
    later = [t for h in range(1, hours) if time.localtime(start + 3600 * h).tm_hour in DAY and (t := trip(all_, km, kn * KN, start, start + 3600 * h)) and t["known"] >= max(0.95, first["known"])
             and (t["waves"] is None) == (first["waves"] is None)]
    best = min((t["rough"] for t in later), default=9)
    calmer = next((t for t in later if t["rough"] <= best + 0.05), None)
    return {"now": first, "calmer": calmer if calmer and first["rough"] >= 0.5 and calmer["rough"] <= 0.7 * first["rough"] else None, "kn": kn}
