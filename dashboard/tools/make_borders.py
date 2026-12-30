"""Makes given/borders.npz: the borders of the regions in regions.py, from Natural Earth's free files (public domain).
python3 -I tools/make_borders.py FOLDER OUT    FOLDER holds the unpacked ne_10m_admin_1_states_provinces and ne_10m_admin_0_countries, each in a folder of its name"""
import os
import sys

import numpy as np

sys.path[:0] = [os.path.dirname(os.path.abspath(__file__)), os.path.dirname(os.path.dirname(os.path.abspath(__file__)))]
import regions  # noqa: E402
from make_world import shapes, table  # noqa: E402


def thin(p, tol):
    """Douglas and Peucker: only the points that matter by more than tol degrees."""
    keep, todo = np.zeros(len(p), bool), [(0, len(p) - 1)]
    keep[[0, -1]] = True
    wide = np.array([np.cos(np.radians(p[:, 1].mean())), 1.0])
    q = p * wide
    while todo:
        a, b = todo.pop()
        if b - a < 2:
            continue
        d, m = q[b] - q[a], q[a + 1:b] - q[a]
        far = np.hypot(*(m - np.outer(np.clip(m @ d / max(d @ d, 1e-12), 0, 1), d)).T)
        i = int(far.argmax())
        if far[i] > tol:
            keep[a + 1 + i] = True
            todo += [(a, a + 1 + i), (a + 1 + i, b)]
    return p[keep]


def area(p):
    x, y = p[:, 0] * np.cos(np.radians(p[:, 1].mean())), p[:, 1]
    return abs(np.sum(x[:-1] * y[1:] - x[1:] * y[:-1])) / 2


def rings(folder, name):
    path = os.path.join(folder, name, name)
    return list(zip(table(path + ".dbf"), shapes(path + ".shp")))


def main(folder, out):
    states, countries = rings(folder, "ne_10m_admin_1_states_provinces"), rings(folder, "ne_10m_admin_0_countries")
    names, starts, pts, n = [], [], [], 0
    for group, all_ in regions.groups().items():
        for name, (code, (s, w, north, e), _coast) in all_.items():
            if group == "Europe":
                found = [g for r, g in countries if r["ISO_A2_EH"] == code]
            else:
                found = [g for r, g in states if r["ISO_3166_2"] == ("US-" if group == "United States" else "CA-") + code]
            parts = [p for g in found for p in g if p[:, 1].max() > s and p[:, 1].min() < north and p[:, 0].max() > w and p[:, 0].min() < e]
            assert parts, name
            tol = min(0.01, 0.01 * np.sqrt(max(area(p) for p in parts)))
            big = max(area(p) for p in parts)
            for p in parts:
                if area(p) < min(3e-3, big / 50):       # islets: the nearest land counts there anyway
                    continue
                q = thin(p, tol).astype("<f4")
                if len(q) > 3:
                    names.append(name)
                    starts.append(n)
                    pts.append(q)
                    n += len(q)
    ours = [(v[1][0] - 2, v[1][1] - 3, v[1][2] + 2, v[1][3] + 3) for all_ in regions.groups().values() for v in all_.values()]
    codes = {v[0] for v in regions.COUNTRIES.values()} | {"US", "CA"}
    for r, g in countries:                          # the neighbours that aren't in the list, under no name: their land is nobody's sea
        if r["ISO_A2_EH"] in codes:
            continue
        for p in g:
            (w1, s1), (e1, n1) = p.min(axis=0), p.max(axis=0)
            if area(p) > 0.02 and any(w1 < e and e1 > w and s1 < n0 and n1 > s for s, w, n0, e in ours):
                q = thin(p, 0.02).astype("<f4")
                names.append("")
                starts.append(n)
                pts.append(q)
                n += len(q)
    np.savez_compressed(out, names=np.array(names), starts=np.array([*starts, n], "<i4"), points=np.concatenate(pts))
    print(len(set(names)), "regions,", len(names), "outlines,", n, "points,", os.path.getsize(out), "bytes")


if __name__ == "__main__":
    main(*sys.argv[1:3])
