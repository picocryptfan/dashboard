"""The offline map data (layers.py) as layers of the map: depths, parks, public land, hunting and fishing areas,
airports, harbours and licensed radio stations. They are drawn into the map picture by the map maker's process; what
is at a tapped place, and what the search finds, is looked up in the dashboard. No GTK in here.
"""
import math

import cairo
import numpy as np

import icons
import layers
import regional
import soundings
import mapstyle
import tracks
from geo import km_apart
from icons import FONT

FILLED = ("protected", "crown")             # the others overlap too much: only their borders
LINES = {"fishing": ("nafo_division", "lfa")}       # drawn; a tap lists the areas of every species
FROM = {"protected": 6, "crown": 8, "hunting": 6, "fishing": 4, "bathymetry": 6, "airports": 6, "harbours": 8, "radio": 9, "lanes": 5,
        "atv": 7, "snow": 7}                # both from the file "trails"
TRAILS = ("snow", "atv")
NOT_PUBLIC = ("nation_yt", "inuit_nu")      # in the same file as the Crown land, in grey: where no Crown land layer exists, this is what is known
ICONS = {"airports": ("flight", (0.45, 0.12, 0.50)), "harbours": ("anchor", (0.05, 0.27, 0.55)),
         "radio": ("cell_tower", (0.70, 0.13, 0.13))}
TITLES = {"protected": "Protected", "crown": "Land", "hunting": "Hunting", "fishing": "Fishing"}
KINDS = {"crown_ns": "Crown land", "crown_nb": "Crown land", "public_pe": "Public land", "public_qc_zone": "Public land zone",
         "crown_on": "Crown land", "crown_nt": "Public land", "green_ab": "Mostly public land", "zone_ab": "Public land zone", "forest_bc": "Provincial forest",
         "forest_sk": "Provincial forest", "forest_mb": "Provincial forest", "wildlife_sk": "Crown land", "nation_yt": "Not public", "inuit_nu": "Not public",
         "small_airport": "Small airport", "medium_airport": "Airport", "large_airport": "Airport", "heliport": "Heliport",
         "closed": "Closed airport", "seaplane_base": "Seaplane base", "wharf": "Wharf", "marina": "Marina",
         "sch_fishing": "Fishing harbour", "sch_recreational": "Harbour", "sch_other": "Harbour", "boat_launch": "Boat launch",
         "water_access": "Water access", "land_mobile": "Radio station", "aero": "Aeronautical station",
         "maritime": "Maritime station", "broadcast_fm": "FM broadcast", "broadcast_am": "AM broadcast", "broadcast_tv": "TV broadcast"}


def kind_name(f):
    k = f["kind"]
    return KINDS.get(k) or (k.replace("navaid_", "").replace("_", "-").upper() + " beacon" if k.startswith("navaid_")
                            else f["props"].get("generic") or f["props"].get("type") or k.replace("_", " "))


# ------------------------------------------------------------------ drawing (in the map maker)
def draw_areas(cr, v, keys, cancel):
    """Parks, public land, hunting and fishing areas: under the names of the map."""
    for key in ("fishing", "crown", "protected", "hunting"):
        if key not in keys or v.zoom < FROM[key]:
            continue
        s, w, n, e = v.bounds()
        r, g, b, a = next(l["color"] for l in layers.LAYERS if l["key"] == key)
        cr.set_line_width(1.6 if key in FILLED else 2)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        for f in layers.query(key, s, w, n, e, v.zoom, limit=6000, kinds=LINES.get(key)):
            if cancel.is_set():
                return
            cr.new_path()
            for ring in f["geom"]:
                outline(cr, v, ring)
            red, green, blue = (0.45, 0.45, 0.50) if f["kind"] in NOT_PUBLIC else (r, g, b)
            if key in FILLED:
                cr.set_source_rgba(red, green, blue, a)
                cr.fill_preserve()
            # Ontario and the North list their Crown land by survey squares: lines between public and public say nothing
            cr.set_source_rgba(red * 0.7, green * 0.7, blue * 0.7, 0.28 if f["kind"] in ("crown_on", "crown_nt") else 0.75)
            cr.stroke()


PURPLE = (0.62, 0.08, 0.52)


def draw_lanes(cr, v, cancel):
    """Shipping lanes with the way the ships go, the zones between them, recommended tracks and ferries."""
    if v.zoom < FROM["lanes"]:
        return
    fs = layers.query("lanes", *v.bounds(), v.zoom)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
    for kinds, alpha in ((("lane", "two_way", "direction"), 0.14), (("zone", "crossing"), 0.38)):
        cr.push_group()                 # charts of several scales overlap: together, so none gets darker
        for f in fs:
            if f["kind"] in kinds:
                cr.new_path()
                for ring in f["geom"]:
                    outline(cr, v, ring)
                cr.set_source_rgb(*PURPLE)
                cr.fill()
        cr.pop_group_to_source()
        cr.paint_with_alpha(alpha)
        if cancel.is_set():
            return
    for kind, width, dash, alpha in (("ferry", 1.4, (7, 5), 0.55), ("leading", 1.2, (), 0.6), ("track", 1.6, (12, 4), 0.75),
                                     ("edge", 1.8, (9, 5), 0.8)):
        cr.set_line_width(width)
        cr.set_dash(dash)
        cr.set_source_rgba(*((0.25, 0.30, 0.38) if kind == "ferry" else PURPLE), alpha)
        cr.new_path()
        for f in fs:
            if f["kind"] == kind:
                for line in f["geom"]:
                    outline(cr, v, line)
        cr.stroke()
    cr.set_dash(())
    placed = []
    for f in sorted((f for f in fs if f["kind"] in ("lane", "direction")), key=lambda f: f["bbox"][0] - f["bbox"][2]):
        s, w, n, e = f["bbox"]
        (xa, ya), (xb, yb) = v.to_px(n, w), v.to_px(s, e)
        if "deg" not in f["props"] or max(xb - xa, yb - ya) < 34:
            continue
        x, y = v.to_px(*f["props"]["at"])
        if all(math.hypot(x - q[0], y - q[1]) > 44 for q in placed):
            placed.append((x, y))
            arrow(cr, x, y, f["props"]["deg"])


def draw_trails(cr, v, keys, colours, cancel):
    """Trails for quads and snowmobiles. Returns their numbers as labels for maplabels.py."""
    numbers = []
    kinds = [k for k in TRAILS if k in keys and v.zoom >= FROM[k]]
    if not kinds:
        return numbers
    fs = layers.query("trails", *v.bounds(), v.zoom, limit=6000, kinds=kinds)
    wide = min(3.0, max(1.1, 1.1 + (v.zoom - 9) * 0.38))
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.set_line_cap(cairo.LINE_CAP_BUTT)
    for kind in kinds:
        mine = [f for f in fs if f["kind"] == kind]
        # where both use the same way the snowmobiles' colour shows on both sides of the quads'
        broad = wide + (min(2.2, wide) if kind == "snow" and "atv" in kinds else 0)
        for extra, colour, alpha in ((2, colours["halo"], 0.55), (0, colours[kind], 0.95)):
            cr.new_path()
            for f in mine:
                for part in f["geom"]:
                    outline(cr, v, part)
            cr.set_source_rgba(*colour, alpha)
            cr.set_line_width(broad + extra)
            cr.stroke()
        if cancel.is_set():
            return numbers
        if v.zoom >= 9:
            for f in mine:
                no = f["props"].get("no")
                line = max(f["geom"], key=len)
                if no and v.zoom >= {"provincial": 9, **regional.get("TRAIL_ZOOM", {})}.get(f["props"].get("class"), 11):
                    numbers.append(["sh", *v.to_px(*line[len(line) // 2]), no, kind, 4.6])
    return numbers


def draw_mine(cr, v, colours):
    """The own trails and roads: legs of recorded tracks that were kept on the map. Returns their names as labels."""
    names = []
    s, w, n, e = v.bounds()
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    for leg in tracks.kept():
        pts = leg["pts"]
        if min(p[0] for p in pts) > n or max(p[0] for p in pts) < s or min(p[1] for p in pts) > e or max(p[1] for p in pts) < w:
            continue
        road = leg["keep"] == "road"
        wide = min(6 if road else 3.4, max(1.6, (v.zoom - 8) * (0.75 if road else 0.45)))
        line(cr, v, pts)
        cr.set_source_rgba(*colours["halo"], 0.9)
        cr.set_line_width(wide + 2.4)
        cr.stroke_preserve()
        cr.set_source_rgb(*colours["mine"])
        cr.set_line_width(wide)
        if not road:
            cr.set_line_cap(cairo.LINE_CAP_BUTT)
            cr.set_dash([9, 4])
        cr.stroke()
        cr.set_dash([])
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        if leg["name"] and v.zoom >= 11:
            px = [v.to_px(*p) for p in pts]
            names.append(["ln", [q for q in px if -50 < q[0] < v.w + 50 and -50 < q[1] < v.h + 50] or px, leg["name"], 12, "mine", 4.4])
    return names


def mine_at(lat, lon, zoom):
    """What to say about an own trail at a tapped place."""
    return [f"Your {leg['keep']}: {', '.join(x for x in (leg['name'], f'{leg['km']:,.1f} km', leg['note']) if x)}"
            for leg in tracks.kept() if off_line(leg["pts"], lat, lon, zoom) <= 1]


def off_line(pts, lat, lon, zoom, px=14):
    """How far a tapped place is from a line, in finger's widths."""
    d = px * 360 / (256 * 2 ** zoom)
    p = (np.asarray(pts, float) - (lat, lon)) / (d * math.cos(math.radians(lat)), d)
    a, b = p[:-1], p[1:]
    t = np.clip(-(a * (b - a)).sum(1) / np.maximum(((b - a) ** 2).sum(1), 1e-12), 0, 1)
    return float(np.hypot(*(a + (b - a) * t[:, None]).T).min())


def arrow(cr, x, y, deg, size=15):
    cr.save()
    cr.translate(x, y)
    cr.rotate(math.radians(deg))
    cr.new_path()
    for i, p in enumerate(((0, -1), (0.62, -0.1), (0.24, -0.1), (0.24, 1), (-0.24, 1), (-0.24, -0.1), (-0.62, -0.1))):
        (cr.line_to if i else cr.move_to)(p[0] * size, p[1] * size)
    cr.close_path()
    cr.set_source_rgba(*PURPLE, 0.85)
    cr.fill_preserve()
    cr.set_source_rgba(1, 1, 1, 0.8)
    cr.set_line_width(1)
    cr.stroke()
    cr.restore()


def outline(cr, v, ring):
    """Add a border to the path, without the points that make no difference at this zoom."""
    p = np.asarray(ring, float)
    x = (p[:, 1] + 180) / 360 * v.size - v.ox
    y = (0.5 - np.arcsinh(np.tan(np.radians(p[:, 0]))) / (2 * math.pi)) * v.size - v.oy
    if x.max() < -5 or x.min() > v.w + 5 or y.max() < -5 or y.min() > v.h + 5:
        return
    cell = np.round(x).astype(np.int64) * 1000003 + np.round(y).astype(np.int64)
    keep = np.concatenate([[True], cell[1:] != cell[:-1]])
    pts = np.stack([x[keep], y[keep]], 1).tolist()
    cr.move_to(*pts[0])
    for q in pts[1:]:
        cr.line_to(*q)


_flat = {}                  # id of a list of points -> (how many, its first point, x, y): their places on the flat world, 0 to 1


def flat(pts):
    """The points of a route or path on the flat world. Kept, because the same list is drawn again and again; one that only
    grew at its end is only worked out there."""
    n, first = len(pts), tuple(pts[0][:2])
    had = _flat.get(id(pts))
    if had and had[1] == first and had[0] <= n:
        done, _, fx, fy, _last = had
        if done == n and tuple(pts[-1][:2]) == had[4]:
            return fx, fy
    else:
        done, fx, fy = 0, np.empty(0), np.empty(0)
    if done == n:                                       # the last point moved
        done, fx, fy = n - 1, fx[:-1], fy[:-1]
    p = np.array([q[:2] for q in pts[done:]], float)
    fx = np.concatenate([fx, (p[:, 1] + 180) / 360])
    fy = np.concatenate([fy, 0.5 - np.arcsinh(np.tan(np.radians(p[:, 0]))) / (2 * math.pi)])
    if len(_flat) > 60:
        _flat.clear()
    _flat[id(pts)] = n, first, fx, fy, tuple(pts[-1][:2])
    return fx, fy


def line(cr, v, pts, spare=40):
    """Add a route or track to the path: every bend of it that is on the screen (or `spare` px beside it), nothing else."""
    if len(pts) < 2:
        return
    fx, fy = flat(pts) if isinstance(pts, list) else flat(list(pts))
    x, y = fx * v.size - v.ox, fy * v.size - v.oy
    seen = np.flatnonzero((np.maximum(x[1:], x[:-1]) > -spare) & (np.minimum(x[1:], x[:-1]) < v.w + spare)
                          & (np.maximum(y[1:], y[:-1]) > -spare) & (np.minimum(y[1:], y[:-1]) < v.h + spare))
    if not len(seen):
        return
    cell = np.round(x * 2).astype(np.int64) * 1000003 + np.round(y * 2).astype(np.int64)
    for part in np.split(seen, np.flatnonzero(np.diff(seen) > 1) + 1):
        i = np.arange(part[0], part[-1] + 2)
        i = i[np.concatenate([[True], cell[i[1:]] != cell[i[:-1]]])]
        if i[-1] != part[-1] + 1 or len(i) < 2:
            i = np.append(i, part[-1] + 1)
        q = np.stack([x[i], y[i]], 1).tolist()
        cr.move_to(*q[0])
        for a in q[1:]:
            cr.line_to(*a)


def draw_points(cr, v, keys, cancel, dark=False, turn=0):
    """Names of the areas, depths and signs: on top of the map, upright when it is shown turned by so many degrees."""
    c, si = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    cr.save()
    cr.rotate(math.radians(turn))

    def lie(x, y):
        return x * c + y * si, y * c - x * si
    try:
        _points(cr, v, keys, cancel, dark, lie)
    finally:
        cr.restore()


def _points(cr, v, keys, cancel, dark, lie):
    s, w, n, e = v.bounds()
    placed = []

    def free(x0, y0, x1, y1):
        if any(x0 < b[2] and b[0] < x1 and y0 < b[3] and b[1] < y1 for b in placed):
            return False
        placed.append((x0, y0, x1, y1))
        return True
    cr.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    for key in ("harbours", "airports", "radio"):
        if key not in keys or v.zoom < FROM[key]:
            continue
        icon, rgb = ICONS[key]
        signs = []
        for f in layers.query(key, s, w, n, e, v.zoom):
            if f["kind"] == "closed" and v.zoom < 11:
                continue
            x, y = lie(*v.to_px(*f["geom"]))
            if free(x - 10, y - 10, x + 10, y + 10):        # one sign for all that are at the same place
                signs.append((x, y, f))
        for x, y, f in signs:
            if cancel.is_set():
                return
            cr.new_path()
            cr.arc(x, y, 10, 0, 2 * math.pi)
            cr.set_source_rgba(*rgb, 0.95)
            cr.fill_preserve()
            cr.set_source_rgba(1, 1, 1, 0.95)
            cr.set_line_width(1.5)
            cr.stroke()
            icons.draw(cr, "sailing" if f["kind"] == "boat_launch" else icon, x, y, 14)
        if v.zoom >= FROM[key] + 2:
            cr.set_font_size(12)
            for x, y, f in signs:
                name = short(f)
                width = cr.text_extents(name).x_advance
                if free(x + 12, y - 7, x + 14 + width, y + 7):
                    write(cr, x + 13, y + 4, name, rgb, dark=dark)
    if "bathymetry" in keys and v.zoom >= FROM["bathymetry"]:
        cr.set_font_size(12.5)
        fine = soundings.points(s, w, n, e, v.zoom)           # every 90 m where that is saved, the world model elsewhere
        coarse = [(*f["geom"], float(f["name"])) for f in layers.query("bathymetry", s, w, n, e, max(6, v.zoom - 1)) if not soundings.has(*f["geom"])]
        for la, lo, metres in fine + coarse:
            x, y = lie(*v.to_px(la, lo))
            depth = f"{metres:.0f}" if metres >= 10 or metres == int(metres) else f"{metres:.1f}"
            width = cr.text_extents(depth).x_advance
            if free(x - width / 2 - 3, y - 7, x + width / 2 + 3, y + 7):
                shallow = metres < 10
                write(cr, x - width / 2, y + 4, depth, (0.02, 0.22, 0.62) if shallow else (0.16, 0.33, 0.50), 0.5, dark)
    cr.set_font_size(13)
    for key in ("protected", "hunting", "fishing"):
        if key not in keys or v.zoom < FROM[key]:
            continue
        rgb = tuple(c * 0.6 for c in next(l["color"] for l in layers.LAYERS if l["key"] == key)[:3])
        for f in layers.query(key, s, w, n, e, v.zoom, limit=6000, kinds=LINES.get(key)):
            if cancel.is_set():
                return
            y1, x1, y0, x0 = f["bbox"][0], f["bbox"][3], f["bbox"][2], f["bbox"][1]
            (xa, ya), (xb, yb) = v.to_px(y0, x0), v.to_px(y1, x1)
            width = cr.text_extents(f["name"]).x_advance
            if xb - xa < width * 0.9 or yb - ya < 24:
                continue
            x, y = (max(xa, 0) + min(xb, v.w)) / 2, (max(ya, 0) + min(yb, v.h)) / 2
            within = inside(f["geom"], *v.to_ll(x, y))
            x, y = lie(x, y)
            if within and free(x - width / 2, y - 9, x + width / 2, y + 6):
                write(cr, x - width / 2, y + 4, f["name"], rgb, dark=dark)


def write(cr, x, y, s, rgb, halo=0.85, dark=False):
    cr.move_to(x, y)
    cr.text_path(s)
    cr.set_source_rgba(*((0.04, 0.04, 0.05) if dark else (1, 1, 1)), halo)
    cr.set_line_width(3)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.stroke_preserve()
    cr.set_source_rgb(*(mapstyle.at_night(rgb) if dark else rgb))
    cr.fill()


def short(f):
    p = f["props"]
    if f["key"] == "airports":
        return p.get("icao") or p.get("ident") or f["name"]
    return f["name"].strip()[:28]


# ------------------------------------------------------------------ looking up (in the dashboard, not in its main thread)
def inside(rings, lat, lon):
    """Whether a place is within an area (rings as in layers.py; holes count)."""
    odd = False
    for ring in rings:
        p = np.asarray(ring, float)
        a, o = p[:, 0], p[:, 1]
        a2, o2 = np.roll(a, -1), np.roll(o, -1)
        cross = (a > lat) != (a2 > lat)
        if cross.any():
            at = o[cross] + (lat - a[cross]) / (a2[cross] - a[cross]) * (o2[cross] - o[cross])
            odd ^= bool((at > lon).sum() % 2)
    return odd


def fishing_name(f):
    """"Capelin Fishing Area 16" -> "capelin 16"."""
    if f["kind"] == "lfa":
        return f["name"].replace("LFA", "lobster")
    if f["kind"] in ("nafo_division", "dfo_unit_area"):
        return ("NAFO " if f["kind"] == "nafo_division" else "unit area ") + f["name"]
    head, _, area = f["name"].partition(" Fishing Area ")
    return f"{head[:1].lower()}{head[1:]} {area}".strip()


def areas_at(lat, lon, keys):
    """The areas a place is in: [(what, name)]."""
    out = []
    for key in ("protected", "crown", "hunting", "fishing"):
        if key in keys:
            for f in layers.query(key, lat, lon, lat, lon, 22):
                if inside(f["geom"], lat, lon):
                    name = fishing_name(f) if key == "fishing" else f["name"].strip() or kind_name(f)
                    if key == "crown" and f["props"].get("vocation"):
                        name = f"{name}: {f['props']['vocation'].lower()}"
                    if (TITLES[key], name) not in out:
                        out.append((TITLES[key], name))
    return out


def compass(deg):
    return ("north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest")[round(deg / 45) % 8]


def lane_at(lat, lon):
    """The part of a traffic separation scheme here: (kind, way the ships go in degrees or None), or None."""
    found = {}
    for f in layers.query("lanes", lat, lon, lat, lon, 22, kinds=("lane", "zone", "crossing", "two_way", "direction", "inshore")):
        if f["props"].get("at") and inside(f["geom"], lat, lon):
            found.setdefault(f["kind"], f["props"].get("deg"))
    return next(((k, found[k]) for k in ("crossing", "zone", "lane", "two_way", "direction", "inshore") if k in found), None)


def lines_near(key, lat, lon, zoom, kinds, px=14):
    """The lines drawn within a finger's width of a tapped place, the nearest first."""
    d = px * 360 / (256 * 2 ** zoom)
    dl = d * math.cos(math.radians(lat))
    near = [(off_line(line, lat, lon, zoom, px), f["id"], f) for f in layers.query(key, lat - dl, lon - d, lat + dl, lon + d, zoom, kinds=kinds)
            for line in f["geom"]]
    return [f for r, _id, f in sorted(near, key=lambda x: x[:2]) if r <= 1]


def trail_lines(lat, lon, zoom, keys):
    """What to say about the quad and snowmobile trails at a tapped place."""
    out = []
    for kind in TRAILS[::-1]:
        for f in lines_near("trails", lat, lon, zoom, (kind,))[:1] if kind in keys else ():
            p = f["props"]
            what = f["name"] or ("ATV trail" if kind == "atv" else "Snowmobile trail")
            if p.get("by") == "OSM" and f["name"]:
                what += ", open to quads" if kind == "atv" else ", for snowmobiles"
            season = {"all year": "open all year", "summer": "summer only", "winter": "winter only"}.get(p.get("season"), "") if kind == "atv" else ""
            out.append(", ".join(x for x in (what, p.get("class"), season, "side-by-sides allowed" if p.get("wide") else "", "over ice" if p.get("ice") else "",
                                             p.get("surface"), p.get("club")) if x))
    return out


def lane_lines(lat, lon, zoom):
    """What to say about the shipping lanes at a tapped place."""
    out, here = [], lane_at(lat, lon)
    if here:
        kind, deg = here
        way = f": ships go {compass(deg)} ({deg:.0f}° true)" if deg is not None else ""
        out.append({"lane": f"Shipping lane{way}. Cross it at a right angle",
                    "zone": "Separation zone between shipping lanes: keep out, except to cross",
                    "crossing": "Crossing of shipping lanes: ships from several directions",
                    "two_way": "Two-way shipping route", "direction": f"Recommended direction of traffic{way}",
                    "inshore": "Inshore traffic zone, beside the shipping lanes"}[kind])
    for f in lines_near("lanes", lat, lon, zoom, ("track", "leading", "ferry"))[:1]:
        p = f["props"]
        out.append(", ".join(x for x in ({"track": "Recommended track", "leading": "Leading line", "ferry": "Ferry route"}[f["kind"]],
                                         f["name"], f"{p['deg']:.0f}° true" if "deg" in p else "", p.get("traffic"), p.get("note")) if x))
    return out


def points_at(lat, lon, zoom, keys, px=24):
    """The airports, harbours and radio stations drawn near a tapped place, the nearest first."""
    d = px * 360 / (256 * 2 ** zoom)
    dl = d * math.cos(math.radians(lat))
    out = []
    for key in ICONS:
        if key in keys and zoom >= FROM[key]:
            out += layers.query(key, lat - dl, lon - d, lat + dl, lon + d, zoom)
    return sorted(out, key=lambda f: km_apart(lat, lon, *f["geom"]))


def depth_at(lat, lon):
    """(least, most) depth in metres of the points around a place on the water, or None if none is near."""
    if soundings.has(lat, lon):
        return soundings.near(lat, lon)
    for d in (0.02, 0.05):              # points are 1' apart in shallow water, 2' elsewhere
        r = layers.query("bathymetry", lat - d * 0.7, lon - d, lat + d * 0.7, lon + d, 22)
        if len(r) >= 3:
            near = sorted(r, key=lambda f: km_apart(lat, lon, *f["geom"]))[:4]
            v = [float(f["name"]) for f in near]
            return min(v), max(v)
    return None


def emission(code):
    """(mode in words, how the SDR page can play it or None) for an emission code such as 11K0F3E."""
    kind = code[4:7].upper()
    if kind in ("F3E", "G3E"):
        return "FM", "fm"
    if kind == "A3E":
        return "AM", "am"
    if kind[:2] in ("F8", "F9") and code[:3].isdigit():
        return "WFM", "wfm"
    if kind in ("J3E", "R3E", "H3E"):
        return "SSB", "usb"
    if kind[1:] in ("XE", "7E", "1E", "2E", "7W", "XW", "1W", "9W"):
        return "Digital voice", None
    return ("Data" if kind else ""), None


def surface(runway):
    s = (runway.get("surface") or "").upper()
    return next((name for code, name in (("ASP", "asphalt"), ("CON", "concrete"), ("PEM", "asphalt"), ("GR", "gravel" if "GRV" in s
                 or "GRAVEL" in s or s == "GRE" else "grass"), ("GVL", "gravel"), ("TURF", "grass"), ("WAT", "water"),
                 ("DIRT", "dirt")) if code in s), "")


def details(f):
    """The lines of a feature's card, plain text."""
    p, out = f["props"], [kind_name(f)]
    if f["key"] == "airports":
        out[0] += "".join(f" · {x}" for x in (p.get("icao") or p.get("ident"), p.get("municipality")) if x)
        if p.get("elev_ft"):
            out[0] += f" · elevation {int(float(p['elev_ft'])):,} ft"
        fr = [f"{q.get('type') or q.get('desc')} {float(q['mhz']):.3f}" for q in p.get("freqs", []) if q.get("mhz")]
        if fr:
            out.append("Radio (MHz): " + ", ".join(dict.fromkeys(fr)))
        rw = [f"{r.get('le_ident', '?')}/{r.get('he_ident', '?')} {int(float(r['length_ft'])):,} ft {surface(r)}".strip()
              for r in p.get("runways", []) if r.get("length_ft") and r.get("closed") != "1"]
        if rw:
            out.append("Runways: " + ", ".join(rw[:4]))
        if p.get("frequency_khz"):
            out.append(f"{p['frequency_khz']} kHz")
    elif f["key"] == "harbours":
        out[0] += "".join(f" · {x}" for x in (p.get("type"), p.get("managed_by")) if x and x.lower() != out[0].lower())
    elif f["key"] == "radio":
        out[0] += "".join(f" · {x}" for x in (p.get("licensee"), p.get("location")) if x and x != f["name"])
        fr = p.get("freqs", [])
        tx = list(dict.fromkeys(f"{q['mhz']:.4f}".rstrip("0").ljust(7, "0") if q["mhz"] < 1000 else f"{q['mhz']:.1f}"
                                for q in fr if q.get("fn") == "TX"))
        if tx:
            out.append(f"Transmits on (MHz): {', '.join(tx[:10])}" + (f" and {len(tx) - 10} more" if len(tx) > 10 else ""))
        best = max((q["erp_dbw"] for q in fr if q.get("erp_dbw") is not None), default=None)
        if best is not None:
            out.append(f"Up to {10 ** (best / 10):,.0f} W effective power" if best >= 0 else "Less than 1 W effective power")
    return out


def find(text, near, limit=12, quick=False):
    """Offline search in the official names, airports, harbours and radio stations, in the form of feeds.geocode."""
    out, wanted = [], text.strip().upper()
    found = layers.search(text, limit * 3, near=near, quick=quick)
    codes = [f for f in found if wanted in (f["props"].get("icao"), f["props"].get("iata"), f["props"].get("ident"), f["props"].get("call"))]
    for f in codes + [f for f in found if f["score"] <= 2 and f not in codes]:
        p = f["props"]
        where = p.get("location") or p.get("municipality") or p.get("licensee") or ""
        prov = p.get("province") or p.get("prov") or (p.get("region") or "").replace("CA-", "")
        if not any(r["title"] == f["name"] and km_apart(r["lat"], r["lon"], *f["geom"]) < 3 for r in out):
            out.append({"title": f["name"].strip(), "region": ", ".join(x for x in (kind_name(f), where, prov) if x),
                        "lat": f["geom"][0], "lon": f["geom"][1], "type": kind_name(f), "data": f if f["key"] in ICONS else None})
    return out[:limit]
