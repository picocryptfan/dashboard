"""The world as seen from one place: every straight line from the middle is the shortest way there, its angle the direction to turn
an antenna to, its length the distance (azimuthal equidistant projection). No window here: only the figures, the places and the drawing."""
import math
import os
import re
import threading
from contextlib import suppress

import cairo
import numpy as np

import mapstyle
import radio
from callsigns import COUNTRY, country
from geo import dist_bearing, from_grid

R = 6371.0088
ALL = math.pi * R                       # km to the other end of the world
RIM = 30                                # room for the degrees around the map
FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "world.npz")
# parts of countries that have callsigns of their own
AREAS = {"Alaska": (64.2, -152.5), "Alberta": (55, -115), "Azores": (37.8, -25.5), "Balearic Islands": (39.6, 2.9), "British Caribbean": (18.4, -64.6), "British Columbia": (54, -125),
         "Canary Islands": (28.3, -15.6), "Ceuta and Melilla": (35.6, -4.1), "Corsica": (42.1, 9.1), "Crete": (35.2, 24.9), "Dodecanese": (36.4, 27.9), "Dutch Caribbean": (12.2, -68.3),
         "England": (52.5, -1.5), "French Guiana": (4, -53), "Gibraltar": (36.14, -5.35), "Guadeloupe": (16.2, -61.5), "Hawaii": (20.8, -156.9), "Jan Mayen": (71, -8.3), "Labrador": (54, -61),
         "Madeira": (32.7, -17), "Manitoba": (54.5, -97.5), "Martinique": (14.6, -61), "New Brunswick": (46.5, -66.4), "Newfoundland": (48.7, -56), "Northern Ireland": (54.6, -6.7),
         "Northwest Territories": (64, -119), "Nova Scotia": (45, -63.2), "Nunavut": (69, -92), "Ontario": (47, -82), "Prince Edward Island": (46.4, -63.3), "Quebec": (49, -72),
         "Réunion": (-21.1, 55.5), "Sable Island": (43.93, -59.9), "Saint Paul Island": (47.2, -60.15), "Sardinia": (40.1, 9), "Saskatchewan": (54, -106), "Scotland": (56.8, -4.2),
         "Svalbard": (78.5, 17), "Wales": (52.3, -3.7), "Yukon": (63, -135)}


# ---------------------------------------------------------------------------- the projection
def project(lat, lon, at):
    """km east and north of the middle, for arrays of degrees."""
    la, dl, p = np.radians(np.asarray(lat, float)), np.radians(np.asarray(lon, float) - at[1]), math.radians(at[0])
    east = np.cos(la) * np.sin(dl)
    north = math.cos(p) * np.sin(la) - math.sin(p) * np.cos(la) * np.cos(dl)
    ahead = math.sin(p) * np.sin(la) + math.cos(p) * np.cos(la) * np.cos(dl)
    side = np.hypot(east, north)
    k = R * np.arctan2(side, ahead) / np.maximum(side, 1e-15)
    return east * k, north * k


def other_end(lat, lon):
    """The place on the opposite side of the world."""
    return -lat, (lon + 360) % 360 - 180 if lon else 180.0


def figures(a, b, declination=0.0):
    """Everything there is to know about the way from a to b."""
    km, to = dist_bearing(*a, *b)
    back = dist_bearing(*b, *a)[1]
    return {"km": km, "true": to, "magnetic": (to - declination) % 360, "back": back, "long": (to + 180) % 360, "long_km": 2 * ALL - km}


def steps(reach):
    """The distance between the rings: 3 to 6 of them."""
    for unit in (1, 10, 100, 1000, 10000):
        for n in (1, 2, 5):
            if reach / (n * unit) <= 6:
                return n * unit
    return 5000


# ---------------------------------------------------------------------------- the places
class World:
    """Countries, borders, lakes and towns (Natural Earth, public domain)."""
    one, lock = None, threading.Lock()

    def __init__(self):
        with np.load(FILE) as d:
            for k in d.files:
                setattr(self, k, d[k])
        self.names = {fold(n): (str(n), (float(a), float(b))) for n, (a, b) in zip(self.country, self.label)}
        self.names.update({fold(n): (n, p) for n, p in AREAS.items()})
        self.towns = [fold(t) for t in self.town]
        self.box = [(*self.land[a:b].min(axis=0), *self.land[a:b].max(axis=0)) for a, b in zip(self.land_at, self.land_at[1:])]

    @classmethod
    def get(cls):
        with cls.lock:
            if cls.one is None:
                cls.one = cls()
        return cls.one

    def rings_around(self, lat, lon):
        """The outlines a place lies in: that of its country, and that of a hole in another one if there is any."""
        for i, (w, s, e, n) in enumerate(self.box):
            if w <= lon <= e and s <= lat <= n and in_ring(*self.land[self.land_at[i]:self.land_at[i + 1]].T, lon, lat):
                yield i

    def country_at(self, lat, lon):
        """The country a place is in, or ""."""
        mine = [self.whose[i] for i in self.rings_around(lat, lon)]
        inside = [i for i in mine if mine.count(i) == 1]            # twice: in a hole of that country
        return str(self.country[inside[0]]) if inside else ""

    def name_at(self, lat, lon):
        """The nearest large town if there is one, and the country."""
        where = self.country_at(lat, lon)
        near = np.abs(self.town_at[:, 0] - lat) < 1.2
        best = min(((dist_bearing(lat, lon, *map(float, self.town_at[i]))[0], i) for i in np.nonzero(near)[0] if abs(self.town_at[i, 1] - lon) < 3), default=(999, 0))
        town = str(self.town[best[1]]) if best[0] < 60 else ""
        return f"Near {town}, {where}" if town and where else f"Near {town}" if town else where or "At sea"


def fold(s):
    """For comparing: small letters without accents."""
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", str(s).lower()) if not unicodedata.combining(c)).replace("-", " ").strip()


def coordinates(text):
    from page_search import coordinates as read
    return read(text)


def find(text, here=None, most=8):
    """[(name, what it is, (lat, lon))] for a position, a grid square, a callsign or its beginning, a country or a town."""
    t = text.strip()
    if len(t) < 2:
        return []
    out, w = [], World.get()
    at = coordinates(t)
    if at:
        return [(f"{at[0]:.4f}, {at[1]:.4f}", w.name_at(*at), at)]
    up = t.upper()
    if re.fullmatch(r"[A-R]{2}\d\d([A-X]{2}(\d\d)?)?", up):
        with suppress(ValueError, TypeError):
            at = middle(up)
            out.append((up[:4] + up[4:6].lower() + up[6:], f"Grid square, {w.name_at(*at)}", at))
    f = fold(t)
    call = "" if out else country(up) if re.fullmatch(r"[A-Z0-9/]{3,12}", up) and re.search(r"\d", up) else COUNTRY.get(up, "") if len(up) <= 3 else ""
    if call and fold(call) in w.names:
        out.append((up, f"Callsign from {call}", w.names[fold(call)][1]))
    hits = sorted((n for n in w.names if n.startswith(f) or f" {f}" in n), key=lambda n: (not n.startswith(f), len(n)))
    out += [(w.names[n][0], "Country" if w.names[n][0] not in AREAS else "Region", w.names[n][1]) for n in hits[:4]]
    towns = [i for i, n in enumerate(w.towns) if n.startswith(f)]           # the largest first
    out += [(str(w.town[i]), str(w.town_in[i]), tuple(map(float, w.town_at[i]))) for i in sorted(towns, key=lambda i: (w.towns[i] != f, i))[:most]]
    return out[:most]


def middle(grid):
    """The middle of a grid square."""
    from mapview import grid_centre
    return grid_centre(grid) or from_grid(grid)


# ---------------------------------------------------------------------------- the drawing
def outlines(cr, x, y, starts, k, reach, close):
    """The pieces of x, y (km) as one path. Points that fall on the same dot are left out, and pieces that lie outside altogether."""
    px, py = np.round(x * k * 2) / 2, np.round(-y * k * 2) / 2
    far = np.hypot(x, y) <= reach * 1.03
    for a, b in zip(starts, starts[1:]):
        if b - a < 2 or not close and not far[a:b].any():
            continue
        u, v = px[a:b], py[a:b]
        if close and (u.max() < -reach * k or u.min() > reach * k or v.max() < -reach * k or v.min() > reach * k):
            continue
        keep = np.ones(b - a, bool)
        keep[1:] = (np.diff(u) != 0) | (np.diff(v) != 0)
        pts = np.column_stack((u[keep], v[keep])).tolist()
        if len(pts) < 2 + close:
            continue
        cr.move_to(*pts[0])
        for p in pts[1:]:
            cr.line_to(*p)
        if close:
            cr.close_path()


def detailed(shape, at, reach, least):
    """The coast from the large file for the surroundings: x, y in km and where each outline starts."""
    dlat = math.degrees(reach / R) * 1.05
    s, n = at[0] - dlat, at[0] + dlat
    dlon = 180 if n > 85 or s < -85 else math.degrees(reach / R) * 1.1 / math.cos(math.radians(min(89, max(abs(s), abs(n)))))
    rings = []
    for shift in (0, 360, -360):                # over the date line
        w, e = at[1] - dlon + shift, at[1] + dlon + shift
        if e > -180 and w < 180:
            rings += [np.frombuffer(p, dtype=np.float64).reshape(-1, 2) for p in shape.polygons(s, max(w, -180), n, min(e, 180), least)]
    if not rings:
        return None
    pts = np.concatenate(rings)
    return (*project(pts[:, 1], pts[:, 0], at), np.cumsum([0] + [len(r) for r in rings]))


def draw(at, reach, size, scale=1.0, dark=False, night=None, renderer=None):
    """The map as a picture: size (in units of the screen) wide and high, the middle of the world `at`, `reach` km to its edge."""
    c = mapstyle.colours((dark, False, 1))
    w = World.get()
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, round(size * scale), round(size * scale))
    surf.set_device_scale(scale, scale)
    cr = cairo.Context(surf)
    cr.translate(size / 2, size / 2)
    r = size / 2 - RIM
    k = r / reach
    cr.save()
    cr.arc(0, 0, r, 0, 2 * math.pi)
    cr.clip()
    cr.set_source_rgb(*c["water"])
    cr.paint()
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    fine = None
    if reach <= 3000 and renderer is not None:
        name = "low" if reach > 600 else "high"
        if name in renderer.shapes:
            fine = detailed(renderer.shape(name), at, reach, reach / 111 / r * (1.5 if name == "high" else 0.7))
    cr.set_source_rgb(*c["land"])
    if fine:
        cr.set_fill_rule(cairo.FILL_RULE_WINDING)
        outlines(cr, *fine, k, reach, True)
        cr.fill()
    else:
        x, y = project(w.land[:, 1], w.land[:, 0], at)
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        outlines(cr, x, y, w.land_at, k, reach, True)
        for _ in w.rings_around(*other_end(*at)):       # the far end of the world lies in it: its inside is outside its line here
            cr.new_sub_path()
            cr.arc(0, 0, 1.2 * ALL * k, 0, 2 * math.pi)
        cr.fill()
    x, y = project(w.lakes[:, 1], w.lakes[:, 0], at)
    cr.set_source_rgb(*c["water"])
    cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
    outlines(cr, x, y, w.lakes_at, k, reach, True)
    cr.fill()
    if reach < 9000:
        x, y = project(w.lines[:, 1], w.lines[:, 0], at)
        cr.set_source_rgba(*c["border"], 0.45)
        cr.set_line_width(0.8)
        cr.set_dash([4, 3])
        outlines(cr, x, y, w.lines_at, k, reach, False)
        cr.stroke()
        cr.set_dash([])
    x, y = project(w.borders[:, 1], w.borders[:, 0], at)
    cr.set_source_rgba(*c["border"], 0.8 if reach < 9000 else 0.55)
    cr.set_line_width(1.1 if reach < 9000 else 0.7)
    outlines(cr, x, y, w.borders_at, k, reach, False)
    cr.stroke()
    if night is not None:
        shade(cr, at, night, k, dark)
    net(cr, reach, r, k, c, dark)
    cr.restore()
    labels(cr, w, at, reach, r, k, c)
    surf.flush()
    return surf


def shade(cr, at, ts, k, dark):
    """The night side: half the world, around the place opposite the sun."""
    dec, lon = radio.sun_position(ts)
    a = np.radians(np.arange(0, 360, 0.1))               # close together: near the far end of the world a degree is half the rim
    p, q = math.radians(-dec), math.radians(lon + 180)          # opposite the sun
    lat = np.arcsin(np.cos(p) * np.cos(a))
    lons = q + np.arctan2(np.sin(a) * np.cos(p), -np.sin(p) * np.sin(lat))
    x, y = project(np.degrees(lat), np.degrees(lons), at)
    mid = project(-dec, lon + 180, at)
    cr.set_source_rgba(0, 0, 0.08, 0.42 if dark else 0.30)
    cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
    for i, (u, v) in enumerate(zip(x * k, -y * k)):
        (cr.line_to if i else cr.move_to)(u, v)
    cr.close_path()
    # the line goes around the middle of the map on one side only: if it is day here, and the far end of the world lies in the night, the night is outside it
    if radio.sun_elevation(*at, dec, lon) > 0:
        inside = in_ring(x, y, *map(float, mid))
        if not inside or in_ring(x, y, 0, 0):
            cr.arc(0, 0, 1.2 * ALL * k, 0, 2 * math.pi)
    cr.fill()


def in_ring(x, y, u, v):
    x2, y2 = np.roll(x, -1), np.roll(y, -1)
    cut = (y > v) != (y2 > v)
    return bool(np.count_nonzero(x[cut] + (v - y[cut]) / (y2[cut] - y[cut]) * (x2[cut] - x[cut]) > u) % 2)


def net(cr, reach, r, k, c, dark):
    """Rings of equal distance and lines of equal direction."""
    cr.set_source_rgba(*c["text"], 0.30 if dark else 0.24)
    cr.set_line_width(0.8)
    for a in range(0, 360, 30):
        cr.move_to(0, 0)
        cr.line_to(r * math.sin(math.radians(a)), -r * math.cos(math.radians(a)))
    cr.stroke()
    step = steps(reach)
    for i in range(1, int(reach / step) + 1):
        cr.arc(0, 0, i * step * k, 0, 2 * math.pi)
        cr.stroke()


def labels(cr, w, at, reach, r, k, c):
    """Distances on the rings, then names of countries and towns where there is room."""
    taken = [(-7, -7, 14, 14)]

    def put(text, x, y, size, col, must=False, heavy=False):
        cr.select_font_face("Barlow Semi Condensed", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if heavy else cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(size)
        wide = cr.text_extents(text).x_advance
        box = (x - wide / 2 - 3, y - size * 0.8, wide + 6, size * 1.15)
        if not must and (math.hypot(abs(x) + wide / 2, abs(y) + size / 2) > r - 2 or
                         any(box[0] < b[0] + b[2] and b[0] < box[0] + box[2] and box[1] < b[1] + b[3] and b[1] < box[1] + box[3] for b in taken)):
            return False
        taken.append(box)
        cr.move_to(x - wide / 2, y + size * 0.3)
        cr.text_path(text)
        cr.set_source_rgba(*c["halo"], 0.85)
        cr.set_line_width(3)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.stroke_preserve()
        cr.set_source_rgb(*col)
        cr.fill()
        return True
    step, a = steps(reach), math.radians(195)
    for i in range(1, int(reach / step) + 1):
        d = i * step * k
        if d < r - 14:
            put(f"{i * step:,} km", d * math.sin(a), -d * math.cos(a), 12, c["text2"], True)
    cr.save()
    if reach > 2500:
        x, y = project(w.label[:, 0], w.label[:, 1], at)
        size = 13 if reach < 9000 else 12
        for i in np.argsort(w.rank, kind="stable"):
            if w.rank[i] <= (4 if reach > 9000 else 6) and math.hypot(x[i], y[i]) < reach:
                put(str(w.country[i]), x[i] * k, -y[i] * k, size, c["text"], heavy=True)
    if reach < 9000:
        x, y = project(w.town_at[:, 0], w.town_at[:, 1], at)
        near = np.nonzero(np.hypot(x, y) < reach)[0]
        shown = 0
        for i in near:
            if shown >= 45:
                break
            u, v = x[i] * k, -y[i] * k
            if put(str(w.town[i]), u, v - 9, 12.5, c["text"]):
                shown += 1
                cr.new_path()
                cr.arc(u, v, 2.2, 0, 2 * math.pi)
                cr.set_source_rgb(*c["text"])
                cr.fill()
    cr.restore()


def rim(cr, r, ink, ink2):
    """The compass rose around the map: a line every 5 degrees, a number every 30."""
    cr.set_line_width(1.2)
    cr.set_source_rgb(*ink2)
    cr.arc(0, 0, r, 0, 2 * math.pi)
    cr.stroke()
    for a in range(0, 360, 5):
        long = 9 if a % 30 == 0 else 6 if a % 10 == 0 else 3
        s, c = math.sin(math.radians(a)), -math.cos(math.radians(a))
        cr.move_to(r * s, r * c)
        cr.line_to((r + long) * s, (r + long) * c)
    cr.stroke()
    for a in range(0, 360, 30):
        text, heavy = {0: "N", 90: "E", 180: "S", 270: "W"}.get(a, f"{a:03d}"), a % 90 == 0
        cr.select_font_face("Barlow Semi Condensed", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(17 if heavy else 13)
        e = cr.text_extents(text)
        s, c = math.sin(math.radians(a)), -math.cos(math.radians(a))
        cr.set_source_rgb(*(ink if heavy else ink2))
        cr.move_to((r + 19) * s - e.x_advance / 2, (r + 19) * c + e.height / 2)
        cr.show_text(text)
