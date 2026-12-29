"""How the street and outdoors maps look, by day and by night.

The colours are those of Organic Maps (https://github.com/organicmaps/organicmaps, data/styles, Apache License 2.0), the widths follow
theirs. A look is (dark, outdoors, scale): outdoors is False, True or OVER (ways and names on satellite pictures), scale the number of the
screen's own dots for one unit of size, so that nothing is blurred.
"""
import colorsys


def rgb(s):
    return tuple(int(s[i:i + 2], 16) / 255 for i in (1, 3, 5))


DAY = {k: rgb(v) for k, v in {
    "land": "#F2EFE4", "water": "#8BD3E0", "tidal": "#C4E9EF", "river": "#36B0BF", "wetland": "#C5DBD3", "beach": "#FBF0B4", "rock": "#D9D2BF",
    "scree": "#CCC7BA", "ice": "#FFFFFF", "forest": "#C3D59B", "grass": "#DCE6BE", "scrub": "#CFDCA9", "park": "#C6DDA0", "farmland": "#EFE9C8",
    "town": "#E6E2D5", "shops": "#F0E2CE", "industrial": "#E4E2EB", "school": "#F8E4BA", "hospital": "#F8D9D9", "cemetery": "#C6CF93",
    "military": "#EFD4CE", "sport": "#D1CDA7", "parking": "#F2F2D4", "airport": "#D4CDE8",
    "building": "#D3D1C4", "building_edge": "#B4B2A6", "border": "#73726B",
    "motorway": "#FF7326", "trunk": "#FF7A26", "primary": "#FF9440", "secondary": "#FFBF52", "tertiary": "#FFFFFF", "minor": "#FFFFFF", "service": "#FAFAF7",
    "casing": "#BDB9AA", "casing_big": "#C9601F",
    "walk": "#A05012", "cycle": "#5654FF", "horse": "#6B5A1E", "track": "#635730", "atv": "#B5179E", "snow": "#0077C8", "mine": "#00796B",
    "rail": "#969586", "rail_gap": "#EEEEEE", "ferry": "#4499BB", "contour": "#8A7B4C", "contour_label": "#6A5C32",
    "text": "#222222", "text2": "#444444", "halo": "#FFFFFF", "water_text": "#2F7FA3", "park_text": "#3A7921", "city_text": "#333333",
    "poi_text": "#444444", "number": "#65655E", "shield": "#FFFFFF", "shield_edge": "#555555", "shield_text": "#111111"}.items()}
NIGHT = {k: rgb(v) for k, v in {
    "land": "#141414", "water": "#003A42", "tidal": "#0B2226", "river": "#0A5560", "wetland": "#16262A", "beach": "#2B2A1A", "rock": "#302A2A",
    "scree": "#242020", "ice": "#2A2E33", "forest": "#1F2A14", "grass": "#1C2211", "scrub": "#20260F", "park": "#1E2E15", "farmland": "#1D1B0E",
    "town": "#1D1C1B", "shops": "#262222", "industrial": "#1B1923", "school": "#2A2010", "hospital": "#2E1012", "cemetery": "#22290F",
    "military": "#2B1615", "sport": "#24220F", "parking": "#20200E", "airport": "#292133",
    "building": "#2E2E2E", "building_edge": "#474747", "border": "#777777",
    "motorway": "#A84A12", "trunk": "#A34A12", "primary": "#965016", "secondary": "#8A6416", "tertiary": "#5C5C5C", "minor": "#4B4B4B", "service": "#3E3E3E",
    "casing": "#0A0A0A", "casing_big": "#050505",
    "walk": "#C9722C", "cycle": "#8C8AFF", "horse": "#9A8748", "track": "#A08C50", "atv": "#F072DC", "snow": "#4FB4F5", "mine": "#35D0BA",
    "rail": "#5A5060", "rail_gap": "#1A1A1A", "ferry": "#3D7F93", "contour": "#5E6B4A", "contour_label": "#8FA070",
    "text": "#D8D8D8", "text2": "#B0B0B0", "halo": "#0A0A0A", "water_text": "#4FA9BF", "park_text": "#7DA85E", "city_text": "#E2E2E2",
    "poi_text": "#BDBDBD", "number": "#8F8F8F", "shield": "#1C1C1C", "shield_edge": "#A8A8A8", "shield_text": "#E6E6E6"}.items()}
# over satellite pictures only ways and names are drawn: light, with a dark edge
PICTURE = {**NIGHT, **{k: rgb(v) for k, v in {
    "motorway": "#FF8A3C", "trunk": "#FF944A", "primary": "#FFB066", "secondary": "#FFD070", "tertiary": "#FFFFFF", "minor": "#FFFFFF", "service": "#F2F2F2",
    "casing": "#2A2A2A", "casing_big": "#5A2A08", "border": "#FFF0A0", "rail": "#D8D4E0", "rail_gap": "#4A4A4A", "ferry": "#9FD8EA", "river": "#8FD6E2",
    "contour": "#FFE3A0", "contour_label": "#FFE9B8", "walk": "#FFB37A", "cycle": "#C6C4FF", "horse": "#E2D3A0", "track": "#EBDDA8", "atv": "#FF9BEF", "snow": "#8FD2FF",
    "text": "#FFFFFF", "text2": "#F2F2F2", "halo": "#000000", "water_text": "#C4ECFF", "park_text": "#DDF7C2", "city_text": "#FFFFFF", "poi_text": "#FFFFFF",
    "number": "#FFFFFF"}.items()}}
OVER = 2                    # the value of "outdoors" in a look for that
OUTDOORS = {False: {"forest": rgb("#B7CF8C"), "park": rgb("#BAD692"), "grass": rgb("#DAE7B8")},
            True: {"forest": rgb("#22300F"), "park": rgb("#21350F")}}

LANDCOVER = {"wood": "forest", "forest": "forest", "scrub": "scrub", "heath": "scrub", "grass": "grass", "grassland": "grass", "meadow": "grass",
             "farmland": "farmland", "orchard": "farmland", "vineyard": "farmland", "allotments": "farmland", "park": "park", "garden": "park",
             "golf_course": "park", "village_green": "park", "recreation_ground": "park", "wetland": "wetland", "ice": "ice", "sand": "beach",
             "beach": "beach", "rock": "rock", "bare_rock": "rock", "scree": "scree"}
LANDUSE = {"residential": "town", "suburb": "town", "neighbourhood": "town", "industrial": "industrial", "garages": "industrial", "railway": "industrial",
           "quarry": "scree", "commercial": "shops", "retail": "shops", "cemetery": "cemetery", "military": "military", "hospital": "hospital",
           "school": "school", "university": "school", "college": "school", "kindergarten": "school", "pitch": "sport", "playground": "sport",
           "stadium": "sport", "track": "sport", "zoo": "park", "theme_park": "shops"}

# road class: width at zoom 5, 6, 7 ... 18 (0: not shown)
WIDTH = {
    "motorway": (1.0, 1.2, 1.4, 1.6, 1.8, 2.2, 2.6, 3.0, 4.0, 5.2, 6.2, 8.4, 11, 14),
    "trunk": (0.9, 1.1, 1.3, 1.5, 1.7, 2.0, 2.4, 2.8, 3.8, 5.0, 5.8, 8.0, 10.6, 14),
    "primary": (0, 0, 0.9, 1.1, 1.4, 1.7, 2.0, 2.4, 3.2, 4.4, 5.2, 6.8, 9.0, 12.5),
    "secondary": (0, 0, 0, 0.8, 1.1, 1.5, 1.8, 2.2, 3.0, 4.2, 5.0, 6.6, 8.8, 12.2),
    "tertiary": (0, 0, 0, 0, 0, 0.9, 1.2, 1.7, 2.4, 3.6, 4.8, 6.4, 8.6, 12),
    "minor": (0, 0, 0, 0, 0, 0, 0.6, 0.9, 1.5, 2.4, 3.4, 4.6, 6.6, 9),
    "service": (0, 0, 0, 0, 0, 0, 0, 0, 0.6, 1.1, 1.7, 2.3, 3.0, 4.5)}
TRAIL_WIDTH = (0, 0, 0, 0, 0, 0, 0, 0.8, 1.0, 1.4, 1.7, 2.1, 2.6, 3.2)
RAIL_WIDTH = (0, 0, 0, 0, 0.6, 0.8, 0.9, 1.0, 1.3, 1.7, 2.1, 2.6, 3.2, 4)
ORDER = ("service", "minor", "tertiary", "secondary", "primary", "trunk", "motorway")
BIG = ("motorway", "trunk", "primary", "secondary")
# trails: colour, dashes at zoom 14 (None: a full line)
TRAILS = {"walk": (4, 2.6), "cycle": (6, 2.5), "horse": (2.5, 2.2), "track": (8, 3), "atv": None, "snow": (7, 2.5)}

# places: (size of the letters, from zoom)
PLACE = {"country": (17, 3), "state": (14, 5), "city": (17, 5.5), "town": (14.5, 8), "village": (12.5, 10), "island": (12, 9), "suburb": (12.5, 11.5),
         "hamlet": (11.5, 12), "neighbourhood": (11, 13.5), "isolated_dwelling": (10.5, 14)}


def width(table, zoom):
    """The width for any zoom, between those of the whole ones."""
    z = min(max(zoom, 5), 18) - 5
    i = int(z)
    a, b = table[i], table[min(i + 1, len(table) - 1)]
    return 0 if not a else a + (b - a) * (z - i)


def colours(look):
    dark, outdoors, _ = look
    if outdoors == OVER:
        return PICTURE
    c = NIGHT if dark else DAY
    return {**c, **OUTDOORS[dark]} if outdoors else c


def trail(p):
    """What a path or track of the map is made for: "track" (vehicles), "cycle", "horse" or "walk"."""
    if p.get("class") == "track":
        return "track"
    sub = p.get("subclass")
    if sub == "cycleway":
        return "cycle"
    if sub == "bridleway":
        return "horse"
    return "walk"


def name(look):
    """The name of a look in the folder of drawn tiles."""
    dark, outdoors, scale = look
    if outdoors == OVER:
        return f"over-{scale:g}"
    return f"{'night' if dark else 'day'}{'-out' if outdoors else ''}-{scale:g}"


def night_picture(surf):
    """A ready-made map picture (topo sheet, nautical chart) for the night: light and dark change places, the colours stay."""
    import cairo
    import numpy as np
    w, h = surf.get_width(), surf.get_height()
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    cr = cairo.Context(out)
    cr.set_source_surface(surf, 0, 0)
    cr.paint()
    out.flush()
    a = np.ndarray((h, out.get_stride() // 4, 4), np.uint8, out.get_data())
    px = a[:, :w, :3].astype(np.int16)
    light = px.max(2, keepdims=True) + px.min(2, keepdims=True)
    seen = a[:, :w, 3:].astype(np.int16)                        # see-through parts stay so: the values are premultiplied
    a[:, :w, :3] = np.clip((seen - light + px) * 0.80 + seen * 0.05, 0, seen).astype(np.uint8)
    out.mark_dirty()
    return out


def at_night(c):
    """A colour for lettering on the dark map: the same one, but light."""
    h, li, s = colorsys.rgb_to_hls(*c)
    return colorsys.hls_to_rgb(h, max(li, 0.74), s * 0.85)


def soften(c, k):
    """The colour a little darker (k < 1) or lighter."""
    h, li, s = colorsys.rgb_to_hls(*c)
    return colorsys.hls_to_rgb(h, min(1, li * k), s)
