"""Makes world.npz: countries, provinces and cities for the azimuth map, from Natural Earth's free files (public domain).
python3 -I tools/make_world.py FOLDER OUT    FOLDER holds the unpacked ne_50m_admin_0_countries, ne_50m_admin_1_states_provinces_lines, ne_50m_admin_0_boundary_lines_land,
ne_50m_lakes, ne_10m_populated_places_simple"""
import struct
import sys

import numpy as np


SHORT = {"Brunei Darussalam": "Brunei", "Czech Republic": "Czechia", "Côte d'Ivoire": "Ivory Coast", "Dem. Rep. Korea": "North Korea", "Republic of Korea": "South Korea",
         "Democratic Republic of the Congo": "DR Congo", "Republic of the Congo": "Congo", "Faeroe Islands": "Faroe Islands", "Falkland Islands / Malvinas": "Falkland Islands",
         "Federated States of Micronesia": "Micronesia", "Kingdom of eSwatini": "Eswatini", "Lao PDR": "Laos", "Northern Mariana Islands": "Mariana Islands", "Republic of Cabo Verde": "Cape Verde",
         "Russian Federation": "Russia", "Saint Pierre and Miquelon": "Saint-Pierre and Miquelon", "Saint Vincent and the Grenadines": "Saint Vincent", "São Tomé and Principe": "São Tomé and Príncipe",
         "The Gambia": "Gambia", "Turks and Caicos Islands": "Turks and Caicos", "United States Virgin Islands": "Virgin Islands", "Åland Islands": "Åland", "Wallis and Futuna Islands": "Wallis and Futuna"}


def table(path):
    """The rows of a .dbf file as dicts of text."""
    d = open(path, "rb").read()
    n, head, size = struct.unpack_from("<IHH", d, 4)
    fields, at = [], 32
    while d[at] != 13:
        fields.append((d[at:at + 11].split(b"\0")[0].decode().upper(), d[at + 16]))
        at += 32
    out = []
    for i in range(n):
        p, row = head + i * size + 1, {}
        for name, w in fields:
            row[name] = d[p:p + w].decode("utf-8", "replace").strip("\0 ")
            p += w
        out.append(row)
    return out


def shapes(path):
    """For each record its rings or lines as arrays of (lon, lat)."""
    d, at, out = open(path, "rb").read(), 100, []
    while at < len(d):
        length = struct.unpack_from(">i", d, at + 4)[0] * 2
        p = at + 8
        kind = struct.unpack_from("<i", d, p)[0]
        if kind == 1:
            out.append(struct.unpack_from("<2d", d, p + 4))
        elif kind in (3, 5):
            parts, n = struct.unpack_from("<2i", d, p + 36)
            starts = [*struct.unpack_from(f"<{parts}i", d, p + 44), n]
            pts = np.frombuffer(d, "<f8", 2 * n, p + 44 + 4 * parts).reshape(-1, 2)
            out.append([pts[a:b] for a, b in zip(starts, starts[1:])])
        else:
            out.append([])
        at += 8 + length
    return out


def close_up(ring, step=1.0):
    """No piece longer than a degree: straight on the usual map is a curve on this one."""
    d = np.abs(np.diff(ring, axis=0)).max(axis=1)
    if not len(d) or d.max() <= step:
        return ring
    out = []
    for a, b, far in zip(ring, ring[1:], d):
        n = max(1, int(np.ceil(far / step)))
        out.append(a + (b - a) * (np.arange(n) / n)[:, None])
    return np.concatenate([*out, ring[-1:]])


def packed(rings):
    return np.concatenate(rings).astype(np.float32), np.cumsum([0] + [len(r) for r in rings]).astype(np.int32)


def main(folder, out):
    p = f"{folder}/ne_50m_admin_0_countries/ne_50m_admin_0_countries"
    rows, rings, whose = table(p + ".dbf"), [], []
    for i, parts in enumerate(shapes(p + ".shp")):
        for r in parts:
            rings.append(close_up(r))
            whose.append(i)
    land, land_at = packed(rings)
    p = f"{folder}/ne_50m_admin_1_states_provinces_lines/ne_50m_admin_1_states_provinces_lines"
    lines, lines_at = packed([close_up(r) for parts in shapes(p + ".shp") for r in parts])
    p = f"{folder}/ne_50m_admin_0_boundary_lines_land/ne_50m_admin_0_boundary_lines_land"
    borders, borders_at = packed([close_up(r) for parts in shapes(p + ".shp") for r in parts])
    p = f"{folder}/ne_50m_lakes/ne_50m_lakes"
    lakes, lakes_at = packed([close_up(r) for parts in shapes(p + ".shp") for r in parts])
    p = f"{folder}/ne_10m_populated_places_simple/ne_10m_populated_places_simple"
    towns = sorted(zip(table(p + ".dbf"), shapes(p + ".shp")), key=lambda t: -float(t[0]["POP_MAX"] or 0))
    np.savez_compressed(out, land=land, land_at=land_at, whose=np.array(whose, dtype=np.int16),
                        country=np.array([SHORT.get(r["NAME_LONG"], r["NAME_LONG"]) for r in rows]), rank=np.array([float(r["LABELRANK"]) + (4 if r["TYPE"] in ("Dependency", "Indeterminate", "Lease", "Disputed") else 0) - min(0.9, float(r["POP_EST"] or 0) / 1e9) for r in rows], dtype=np.float32),
                        label=np.array([(float(r["LABEL_Y"]), float(r["LABEL_X"])) for r in rows], dtype=np.float32),
                        lines=lines, lines_at=lines_at, borders=borders, borders_at=borders_at, lakes=lakes, lakes_at=lakes_at,
                        town=np.array([t["NAME"] for t, _ in towns]), town_in=np.array([t["ADM0NAME"] for t, _ in towns]),
                        town_at=np.array([(y, x) for _, (x, y) in towns], dtype=np.float32),
                        town_rank=np.array([float(t["SCALERANK"]) for t, _ in towns], dtype=np.float32))
    print(len(rows), "countries,", len(rings), "outlines,", len(land), "points;", len(lines), "points of borders inside;", len(towns), "towns")


if __name__ == "__main__":
    main(*sys.argv[1:])
