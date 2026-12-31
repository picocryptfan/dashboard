"""Areas the map downloads for Canada cover: the provinces that were chosen (packs.py), and wherever the GPS or a planned route has
taken us. map_around.py adds them; topo_sheets.py, dem_fetch.py and chart_fetch.py get their maps, before the rest."""
import math
import os
import time

import regional
import regions
from geo import dist_bearing, km_apart
from store import read_json, write_json

FILE = os.path.expanduser("~/.local/share/gridsquare/map-areas.json")
ROUTE = os.path.expanduser("~/.local/share/gridsquare/map-route.json")
CHOSEN = os.path.expanduser("~/.config/truck-dashboard-regions.json")        # {"topo": [province, …], "charts": […], "regional": true}
CANADA = (41.6, -141.1, 83.2, -52.0)
STEP = 1.0, 1.5                             # one area: degrees of latitude and longitude, some 110 x 110 km
REACH = 60                                  # km around us
MOST = 30                                   # areas added at a time
PHONE_H = 12                                # how long a "yes" to the phone's data holds
KINDS = ("topo", "elevation", "charts")     # what comes by area: an entry in FILE without a list of these means all of them


def chosen():
    return read_json(CHOSEN, {})


def choose(name, kind):
    """kind: "topo" or "charts". From now on the downloads of Canadian maps cover this province."""
    d = chosen()
    if name not in d.setdefault(kind, []):
        d[kind].append(name)
        write_json(CHOSEN, d)


def auto(state):
    """How maps come by themselves for where we are: "off", "wifi", or "all": over a phone's hotspot too. state: what the dashboard keeps."""
    v = state.get("auto_maps", "off")           # not chosen: off. The key on the map (cm_here.py) says what is missing, and a person picks
    return v if v in ("wifi", "all", "off") else "off" if not v else "all" if chosen().get("regional") else "wifi"


def own(name="BOXES"):
    """What this device covers from the start (regional.py), if that is switched on."""
    return list(regional.get(name, ())) if chosen().get("regional") else []


def home(kind="topo"):
    """The boxes S W N E that were chosen: an area of one's own, and provinces one by one."""
    d = chosen()
    return own() + [regions.CANADA[n][1] for n in d.get(kind, []) if n in regions.CANADA]


def covered(box, boxes):
    """Whether these boxes together cover it, but for a corner (mostly open sea): looked at in 12 x 12 places."""
    s, w, n, e = box
    return sum(in_any(s + (n - s) * (i + 0.5) / 12, w + (e - w) * (j + 0.5) / 12, boxes) for i in range(12) for j in range(12)) >= 122


def allow_phone():
    """A person started a download while the internet came from a phone's hotspot: it may use the phone's data for the next hours."""
    d = read_json(FILE, {})
    d["phone"] = int(time.time())
    write_json(FILE, d)


def phone_allowed():
    return 0 <= time.time() - read_json(FILE, {}).get("phone", 0) < PHONE_H * 3600


def added(kind=None):
    """The areas (S, W, N, E) added so far, the newest first: those that get this kind of map, or those that get all of them."""
    want = {kind} if kind else set(KINDS)
    return [tuple(a[:4]) for a in reversed(read_json(FILE, {}).get("areas", [])) if len(a) < 6 or want <= set(a[5])]


def note_route(shape):
    """Remember where a planned route goes, for map_around.py: a point every few km will do."""
    out = [shape[0]]
    for p in shape[1:]:
        if km_apart(*out[-1], *p) > 10:
            out.append(p)
    write_json(ROUTE, {"points": [[round(v, 3) for v in p[:2]] for p in [*out, shape[-1]]]})


def route():
    return [tuple(p) for p in read_json(ROUTE, {}).get("points", [])]


def in_any(lat, lon, boxes):
    return any(s <= lat <= n and w <= lon <= e for s, w, n, e in boxes)


def around(lat, lon, reach=REACH):
    """The areas within reach km of a place, the one it is in first."""
    dlat, dlon = reach / 111, reach / (111 * max(0.1, math.cos(math.radians(lat))))
    out = []
    for i in range(math.floor((lat - dlat) / STEP[0]), math.floor((lat + dlat) / STEP[0]) + 1):
        for j in range(math.floor((lon - dlon) / STEP[1]), math.floor((lon + dlon) / STEP[1]) + 1):
            box = i * STEP[0], j * STEP[1], (i + 1) * STEP[0], (j + 1) * STEP[1]
            near = min(max(lat, box[0]), box[2]), min(max(lon, box[1]), box[3])
            if km_apart(lat, lon, *near) <= reach:
                out.append((km_apart(lat, lon, *near), box))
    return [box for _, box in sorted(out)]


def along(points, step=40):
    """A place every `step` km or so on the way along these points."""
    out = list(points[:1])
    for a, b in zip(points, points[1:]):
        km = dist_bearing(*a, *b)[0]
        n = max(1, math.ceil(km / step))
        out += [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(1, n + 1)]
    return out


def missing(points):
    """The areas around these places that neither home nor the added ones have yet, the nearest first."""
    have, out, ours = set(added()), [], home()
    for lat, lon in points:
        for box in around(lat, lon):
            middle = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            if box not in have and not in_any(*middle, ours):
                have.add(box)
                out.append(box)
    return out


def squares(box):
    """The areas a part of the map lies in, those in its middle first."""
    s, w, n, e = box
    out = [(i * STEP[0], j * STEP[1], (i + 1) * STEP[0], (j + 1) * STEP[1]) for i in range(math.floor(s / STEP[0]), math.ceil(n / STEP[0])) for j in range(math.floor(w / STEP[1]), math.ceil(e / STEP[1]))]
    return sorted(out, key=lambda b: abs(b[0] + b[2] - s - n) * 1.5 + abs(b[1] + b[3] - w - e))


def add(boxes, kinds=KINDS):
    """These areas shall have these kinds of map too. What an area had already stays."""
    d = read_json(FILE, {})
    old = {tuple(a[:4]): a for a in d.get("areas", [])}
    new = []
    for b in reversed(boxes):
        a = old.pop(tuple(b), None)
        had = () if a is None else KINDS if len(a) < 6 else a[5]
        all_ = [k for k in KINDS if k in had or k in kinds]
        new.append([*b, int(time.time())] + ([] if len(all_) == len(KINDS) else [all_]))
    d["areas"] = list(old.values()) + new
    write_json(FILE, d)
