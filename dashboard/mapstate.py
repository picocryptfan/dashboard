"""Which maps of a region are on this device, how far those are that are on their way, and getting the ones a person picks: for the key on the map (cm_here.py).
In Canada the topographic map, the elevation and the charts come in squares of some 110 km too (mapareas.py): there it can be only what the map shows."""
import os
import re
import shutil
import sqlite3
import subprocess

import chart_fetch
import feeds
import map_around
import mapareas
import packs
import page_downloads
import regional
import regions
import store
from geo import tile_x, tile_y

SHORT = {"streets": "Streets", "addresses": "House numbers", "businesses": "Businesses", "topo": "Topo", "charts": "Charts", "depths": "Depths", "elevation": "Elevation", "land": "Trails", "sites": "Places", "licences": "Radio stations"}
MATTER = {"marine": ("charts", "depths"), "topo": ("topo", "elevation", "land"), "satellite": ("streets", "topo")}      # what the key speaks of on which map
DRIVE = ("streets", "businesses", "addresses")
SERVICE = {"topo": "topo-sheets.service", "elevation": "dem-fetch.service", "charts": "chart-fetch.service"}
SHEET, TILE = 5_150_000, 60_000             # bytes of a topographic sheet and of a tile of elevation
FULL = 0.995


def sheets(boxes):
    """(saved, all known of) the topographic sheets whose middle lies in these boxes."""
    try:
        db = sqlite3.connect(f"file:{page_downloads.TOPO}/sheets-50k.mbtiles?mode=ro", uri=True, timeout=5)
        try:
            return tuple(sum(v) for v in zip((0, 0), *(db.execute(
                "SELECT COUNT(sheets.done), COUNT(*) FROM plan LEFT JOIN sheets USING (name) WHERE (s + n) / 2 BETWEEN ? AND ? AND (w + e) / 2 BETWEEN ? AND ?", (s, n, w, e)).fetchone() for s, w, n, e in boxes)))
        finally:
            db.close()
    except sqlite3.Error:                   # none yet
        return 0, 0


def heights(boxes, z=11):
    return tuple(sum(v) for v in zip((0, 0), *(page_downloads.tile_fraction(page_downloads.DEM, z, b) for b in boxes)))


def charts(boxes, deep=11):
    """(saved, missing) in tiles of the zoom `deep`, or None where there are no charts at all. A picture with nothing on it: no chart there, so nothing closer in.
    deep: at least chart_fetch.FOLLOW_FROM. At that zoom itself only the files are counted: a whole province in no time."""
    path, have, need, z = feeds.TileFetcher(lambda _k: None).path, 0, 0, chart_fetch.FOLLOW_FROM
    level = {(x, y) for s, w, n, e in boxes for x in range(tile_x(w, z), tile_x(e, z) + 1) for y in range(tile_y(n, z), tile_y(s, z) + 1)}
    while level:
        there = {(x, y) for x, y in level if os.path.exists(path("chs", z, x, y))}
        need += (len(level) - len(there)) * 4 ** (deep - z)
        if z >= deep:
            have = len(there)
            break
        there = {(x, y) for x, y in there if chart_fetch.something(path("chs", z, x, y), z >= chart_fetch.ZMAX)}
        level, z = {(2 * x + i, 2 * y + j) for x, y in there for i in (0, 1) for j in (0, 1)}, z + 1
    return (have, need) if have or need else None


def asked(kind, boxes):
    """Whether these boxes are among those the downloads of Canada cover."""
    all_ = [*mapareas.home("charts" if kind == "charts" else "topo"), *mapareas.added(kind), *([regional.get("SHEETS", None)] if kind == "topo" and mapareas.own() else [])]
    return all(mapareas.covered(b, all_) for b in boxes)


def active(services):
    r = subprocess.run(["systemctl", "--user", "is-active", *services], capture_output=True, text=True).stdout.split()
    return {s for s, a in zip(services, r) if a in ("active", "activating")}


def progress(text):
    """0 to 1 out of "1,234/5,000 saved", or None."""
    m = re.search(r"([\d,]*\d)/([\d,]*\d)", text or "")
    a, b = (int(v.replace(",", "")) for v in m.groups()) if m else (0, 0)
    return min(1, a / b) if b else None


def rows(name, view=None):
    """[{"kind", "share" 0 to 1, "state", "size" bytes still to come or None, "can", "about"}] for a region. view: only this part of the map (S W N E), as far as that can be had.
    state: "saved", "part", "missing", "coming", "waiting" or "none" (there is no such map there)."""
    r, q, out = regions.region(name), packs.queue(), []
    by_area = r["group"] == "Canada"
    boxes = mapareas.squares(view) if view and by_area else [r["box"]]
    at_work = active(list(SERVICE.values())) if by_area else set()
    for kind, whose, about, size, can in packs.offers(r):
        share, coming = None, False
        if by_area and kind in SERVICE:
            if kind == "topo":
                have, known = sheets(boxes)
                every = known if known and asked(kind, boxes) else max(known, len(boxes) * 12 if view else regions.SHEETS[name])     # 12 sheets in a square; at sea there are fewer, as the list tells once it is known
                share, size = have / every if every else 0, (every - have) * SHEET
            elif kind == "elevation":
                have, every = heights(boxes)
                share, size = have / every, (every - have) * TILE
            else:
                got = charts(boxes, 11 if view else 10)
                share, size = got and got[0] / (sum(got) or 1), None
            coming = SERVICE[kind] in at_work and asked(kind, boxes)
        elif kind == "elevation":
            have, every = heights(boxes)
            share, size = have / every, (every - have) * TILE
        job = ["get", name, kind]
        if share is None and not (by_area and kind == "charts"):
            share = 1.0 if packs.have(r, kind) else 0.0
        state = "none" if share is None else "saved" if share >= (FULL if kind != "topo" else 0.97) else "coming" if coming or q[:1] == [job] else "waiting" if job in q else "part" if share > 0.005 else "missing"
        if state == "coming" and q[:1] == [job]:
            share = progress(store.read_line(packs.STATUS)) or share
        out.append({"kind": kind, "share": share or 0.0, "state": state, "size": None if state in ("saved", "none") else size, "can": can, "about": f"{whose}. {about}", "area": bool(view and by_area and kind in SERVICE)})
    return out


def that_matter(all_, base):
    """Those of them one needs on this kind of map."""
    by = {r["kind"]: r for r in all_}
    return [by[k] for k in MATTER.get(base, DRIVE) if k in by and by[k]["state"] != "none"]


def words(all_, base):
    """What the key on the map says about the maps that matter there."""
    mine = that_matter(all_, base)
    if not mine:
        return "No charts here" if base == "marine" else ""
    if all(r["state"] == "saved" for r in mine):
        return "Maps saved"
    if all(r["state"] == "missing" for r in mine):
        return "No maps saved yet"
    out = []
    for word, states in ((" coming", ("coming", "waiting")), (" missing", ("missing",)), ("", ("part",)), (" saved", ("saved",))):
        names = [SHORT[r["kind"]] + (f" {r['share'] * 100:.0f} %" if r["state"] in ("part", "coming") and r["share"] > 0.005 else "") for r in mine if r["state"] in states]
        if names:
            out.append(", ".join([names[0], *(n[0].lower() + n[1:] for n in names[1:])]) + word)
    return " · ".join(out)


def on_a_phone():
    """Whether the internet comes from a phone's hotspot now, so that a download costs the phone's data."""
    try:
        return map_around.metered()
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def get(name, kinds, view=None):
    """Start these downloads. -> what to tell the person."""
    r = regions.region(name)
    by_area = [k for k in kinds if view and r["group"] == "Canada" and k in SERVICE]
    if by_area:
        boxes = mapareas.squares(view)[:mapareas.MOST]
        size = sum(x["size"] or 0 for x in rows(name, view) if x["kind"] in by_area)
        if shutil.disk_usage(page_downloads.HOME).free < size * 1.2 + 2e9:
            return "The disk is nearly full: there is no room for these"
        mapareas.add(boxes, by_area)
        if on_a_phone():
            mapareas.allow_phone()              # the person was told so before the touch (cm_here.py)
        subprocess.run(["systemctl", "--user", "restart", "--no-block", *(SERVICE[k] for k in by_area)], capture_output=True, timeout=30)
    rest = [["get", name, k] for k in kinds if k not in by_area]
    if rest:
        packs.add(*rest)
    return "Added to the downloads"
