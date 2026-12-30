"""In which province, state or country of regions.py a place lies: by its real border, not by its box (given/borders.npz, made by tools/make_borders.py
from Natural Earth, public domain). At sea it is the one whose shore is nearest."""
import functools
import os

import numpy as np

import regions

FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "given", "borders.npz")
SEA_KM = 200                                # farther out it is nobody's
ROUGH_KM = 2                                # so far the borders here are off the real ones


@functools.lru_cache(1)
def outlines():
    """{region: [(points as lon and lat, (west, south, east, north)), …]}; "": the land of neighbours that aren't in the list"""
    with np.load(FILE) as d:
        names, starts, pts = d["names"], d["starts"], d["points"].astype(float)
    out = {}
    for name, a, b in zip(names.tolist(), starts, starts[1:]):
        p = pts[a:b]
        out.setdefault(name, []).append((p, (*p.min(axis=0), *p.max(axis=0))))
    return out


def inside(p, lat, lon):
    """Whether a place lies in this outline: a line from it to the east crosses the border an odd number of times."""
    x, y = p[:, 0], p[:, 1]
    x1, y1, x2, y2 = x[:-1], y[:-1], x[1:], y[1:]
    over = (y1 > lat) != (y2 > lat)
    return bool(np.count_nonzero(lon < (x2[over] - x1[over]) * (lat - y1[over]) / (y2[over] - y1[over]) + x1[over]) % 2)


def km_to(p, lat, lon):
    """How far the nearest piece of this outline is."""
    q = (p - (lon, lat)) * (111.3 * np.cos(np.radians(lat)), 111.2)
    a, d = q[:-1], np.diff(q, axis=0)
    t = np.clip(-(a * d).sum(axis=1) / np.maximum((d * d).sum(axis=1), 1e-12), 0, 1)
    return float(np.sqrt(((a + d * t[:, None]) ** 2).sum(axis=1).min()))


def region_at(lat, lon):
    """The name of the region, or None where the list of regions has none."""
    near, all_ = [], outlines()
    for group in regions.groups().values():
        for name, (_code, (s, w, n, e), coast) in group.items():
            if not (s - 2 <= lat <= n + 2 and w - 3 <= lon <= e + 3):
                continue
            for p, (w1, s1, e1, n1) in all_.get(name, ()):
                if w1 <= lon <= e1 and s1 <= lat <= n1 and inside(p, lat, lon):
                    return name
                far = max(max(w1 - lon, lon - e1, 0) * 111.3 * np.cos(np.radians(lat)), max(s1 - lat, lat - n1, 0) * 111.2)
                if coast and far < SEA_KM:
                    near.append((far, name, p))
    best, whose = SEA_KM, None
    for far, name, p in sorted(near, key=lambda x: x[0]):
        if far >= best:
            break
        km = km_to(p, lat, lon)
        if km < best:
            best, whose = km, name
    if whose and best > ROUGH_KM and any(w <= lon <= e and s <= lat <= n and inside(p, lat, lon) for p, (w, s, e, n) in all_.get("", ())):
        return None                         # a neighbour's land: Mexico, Greenland, Morocco …
    return whose
