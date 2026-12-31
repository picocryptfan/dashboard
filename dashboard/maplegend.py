"""What the signs on the map mean. The sea charts' signs are those of the international standard for electronic charts (IHO S-52, Presentation
Library 4.0.3); they are drawn here, not copied from a chart. What Dashboard adds itself is listed as far as it is switched on."""
import math

import cairo

import datalayers
import hazards
import icons
import mapstyle
import places
from mapview import FONT, MapArea

LAND, WATER, SHALLOW, DEEP, DRIES = (tuple(int(c[i:i + 2], 16) / 255 for i in (0, 2, 4)) for c in ("CEC58A", "9ECEFC", "82BDFF", "DDF1EE", "78B796"))
MAGENTA, GREY, BLACK, BROWN, LINE = (0.77, 0.27, 0.76), (0.49, 0.54, 0.55), (0.03, 0.03, 0.03), (0.55, 0.40, 0.12), (0.32, 0.35, 0.36)
RED, GREEN, YELLOW, HAZE = (0.95, 0.33, 0.41), (0.41, 0.89, 0.34), (0.96, 0.85, 0.28), (0.83, 0.65, 0.85)
WIDE, HIGH = 66, 44                             # of a sample


# ------------------------------------------------------------------ small tools: every sample is drawn around its middle at 0, 0
def pen(cr, rgb, width=1.4, dash=()):
    cr.set_source_rgb(*rgb)
    cr.set_line_width(width)
    cr.set_dash(dash)


def line(cr, *pts, close=False):
    cr.new_path()
    for p in pts:
        cr.line_to(*p)
    if close:
        cr.close_path()


def ring(cr, x, y, r):
    cr.new_path()
    cr.arc(x, y, r, 0, 2 * math.pi)


def words(cr, t, x, y, rgb=BLACK, size=15, small=""):
    """Centred on x; small: the part of a depth after the point, lower and smaller."""
    cr.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
    cr.set_source_rgb(*rgb)
    cr.set_font_size(size)
    a = cr.text_extents(t).x_advance
    cr.set_font_size(size * 0.7)
    b = cr.text_extents(small).x_advance if small else 0
    cr.set_font_size(size)
    cr.move_to(x - (a + b) / 2, y)
    cr.show_text(t)
    if small:
        cr.set_font_size(size * 0.7)
        cr.move_to(x + (a - b) / 2, y + size * 0.22)
        cr.show_text(small)
    return x - (a + b) / 2, x + (a + b) / 2


def paper(rgb):
    def fill(cr):
        cr.set_source_rgb(*rgb)
        cr.paint()
    return fill


def on(rgb, draw):
    """A sign on water or land of this colour."""
    def both(cr):
        paper(rgb)(cr)
        draw(cr)
    return both


# ------------------------------------------------------------------ depth
def depth(cr):
    words(cr, "5", -15, 6, small="2")
    words(cr, "34", 13, 6, (0.55, 0.60, 0.62))


def dries(cr):
    a, b = words(cr, "1", 0, 6, small="8")
    pen(cr, BLACK, 1.2)
    line(cr, (a, 9), (a + 7, 9))
    cr.stroke()


def safety(cr):
    paper(WATER)(cr)
    cr.set_source_rgb(*DEEP)
    cr.new_path()
    cr.move_to(-33, 22)
    cr.line_to(-33, 8)
    cr.curve_to(-10, -4, 4, 14, 33, -10)
    cr.line_to(33, 22)
    cr.fill()
    pen(cr, LINE, 3)
    cr.move_to(-33, 8)
    cr.curve_to(-10, -4, 4, 14, 33, -10)
    cr.stroke()


def crossing(cr):
    pen(cr, GREY, 0.9)
    for x in (-44, -22, 0, 22, 44):
        line(cr, (x - 11, -24), (x + 13, 24))
        cr.stroke()
        line(cr, (x + 13, -24), (x - 11, 24))
        cr.stroke()


def bottom(cr):
    words(cr, "S   M   R", 0, 5, size=14)


def star(cr, x, y, r=4):
    for k in range(3):
        a = math.pi * k / 3
        line(cr, (x - r * math.cos(a), y - r * math.sin(a)), (x + r * math.cos(a), y + r * math.sin(a)))
        cr.stroke()


def survey(cr):
    pen(cr, LINE, 1.1)
    line(cr, (-31, -15), (1, -15), (-15, 16), close=True)
    cr.stroke()
    for x, y in ((-24, -10), (-15, -10), (-6, -10), (-19, -1), (-11, -1), (-15, 7)):
        star(cr, x, y, 3)
    cr.new_path()
    cr.arc(9, 0, 6, math.pi / 2, math.pi * 1.5)
    cr.arc(25, 0, 6, -math.pi / 2, math.pi / 2)
    cr.close_path()
    cr.stroke()
    words(cr, "U", 17, 4, LINE, 12)


def dredged(cr):
    cr.set_source_rgb(*GREY)
    for x in range(-32, 34, 5):
        for y in range(-20, 24, 5):
            cr.rectangle(x, y, 1.2, 1.2)
    cr.fill()


# ------------------------------------------------------------------ dangers
def dotted(cr, rgb=SHALLOW, rx=13, ry=11):
    cr.save()
    cr.scale(rx, ry)
    ring(cr, 0, 0, 1)
    cr.restore()
    cr.set_source_rgb(*rgb)
    cr.fill_preserve()
    pen(cr, BLACK, 1.8, (0.1, 3.6))
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.stroke()
    cr.set_line_cap(cairo.LINE_CAP_BUTT)
    cr.set_dash(())


def isolated(cr):
    line(cr, *((10 * math.cos(math.pi * (k + 0.5) / 4), 10 * math.sin(math.pi * (k + 0.5) / 4)) for k in range(8)), close=True)
    cr.set_source_rgb(*MAGENTA)
    cr.fill()
    pen(cr, DEEP, 3)
    for a in (1, -1):
        line(cr, (-5, -5 * a), (5, 5 * a))
        cr.stroke()


def under(cr):
    dotted(cr)
    words(cr, "9", 0, 5, size=14, small="7")


def sunken(cr):
    dotted(cr)
    pen(cr, BLACK, 1.8)
    line(cr, (-6, 0), (6, 0))
    cr.stroke()
    line(cr, (0, -6), (0, 6))
    cr.stroke()


def awash(cr):
    pen(cr, BLACK, 1.8)
    star(cr, 0, 0, 9)


def hull(cr, x=0, size=1.0):
    pen(cr, BLACK, 1.8)
    line(cr, (x - 11 * size, 0), (x + 11 * size, 0))
    cr.stroke()
    for dx, h in ((-6, 4), (0, 7), (6, 4)):
        line(cr, (x + dx * size, -h * size), (x + dx * size, h * size))
        cr.stroke()


def bad_wreck(cr):
    dotted(cr, rx=16, ry=11)
    hull(cr, size=0.9)


def seen_wreck(cr):
    pen(cr, GREY, 3)
    line(cr, (-14, 8), (14, 8))
    cr.stroke()
    line(cr, (-9, 6), (-2, -3), (10, 6))
    cr.stroke()
    line(cr, (0, 0), (-5, -13))
    cr.stroke()


def foul(cr):
    pen(cr, GREY, 2.4)
    for d in (-4, 4):
        line(cr, (-10, d * 1.1), (10, d * 1.1))
        cr.stroke()
        line(cr, (d - 3, 10), (d + 3, -10))
        cr.stroke()


# ------------------------------------------------------------------ buoys and lights
def base(cr, x, y, half=8):
    """The line a mark stands on, with the circle at its exact place."""
    pen(cr, BLACK, 2)
    line(cr, (x - half, y), (x + half, y))
    cr.stroke()
    ring(cr, x, y, 2.6)
    cr.set_source_rgb(*WATER)
    cr.fill_preserve()
    pen(cr, BLACK, 1.8)
    cr.stroke()


def pillar(cr, x=0, y=10):
    pen(cr, BLACK, 2)
    line(cr, (x - 6, y), (x + 3, y - 19), (x + 8, y - 18), (x + 7, y))
    cr.stroke()
    base(cr, x, y)


def shapes(cr):
    pen(cr, BLACK, 2)
    line(cr, (-28, 9), (-25, -4), (-11, -4), (-14, 9))              # can
    cr.stroke()
    cr.move_to(-5, 9)
    cr.curve_to(-4, 0, 0, -5, 5, -9)
    cr.curve_to(8, -3, 8, 3, 7, 9)
    cr.stroke()
    pen(cr, BLACK, 4)
    line(cr, (21, 9), (25, -10))
    cr.stroke()
    for x in (-21, 1, 21):
        base(cr, x, 9, 7)


def tower(cr, x=0, y=11):
    pen(cr, BLACK, 2)
    line(cr, (x - 6, y), (x - 3.5, y - 21), (x + 3.5, y - 21), (x + 6, y))
    cr.stroke()
    base(cr, x, y)


def flare(cr, x, y, rgb, turn=135):
    """A light: a drop that hangs from its place."""
    cr.save()
    cr.translate(x, y)
    cr.rotate(math.radians(turn - 180))
    cr.new_path()
    cr.move_to(0, 0)
    cr.line_to(3.6, 13)
    cr.arc(0, 14, 3.7, 0, math.pi)
    cr.close_path()
    cr.set_source_rgb(*rgb)
    cr.fill_preserve()
    pen(cr, BLACK, 1)
    cr.stroke()
    cr.restore()


def flares(cr):
    for x, rgb in ((-26, RED), (-9, GREEN), (8, YELLOW)):
        flare(cr, x, -7, rgb)


def round_light(cr):
    pen(cr, BLACK, 6)
    ring(cr, 0, 0, 16)
    cr.stroke()
    pen(cr, YELLOW, 3.4)
    ring(cr, 0, 0, 16)
    cr.stroke()
    ring(cr, 0, 0, 2)
    cr.set_source_rgb(*BLACK)
    cr.fill()


def rhythm(cr):
    words(cr, "Fl(1)R 4s", 0, -2, size=14)
    words(cr, "5m 3M", 0, 14, size=14)


def fog(cr):
    pen(cr, HAZE, 3)
    for r in (8, 15, 22):
        cr.new_path()
        cr.arc(12, -8, r, math.radians(115), math.radians(170))
        cr.stroke()


def more(cr):
    pen(cr, MAGENTA, 1.6)
    line(cr, (-16, 14), (4, -3))
    cr.stroke()
    cr.new_path()
    cr.rectangle(4, -15, 13, 13)
    cr.stroke()
    ring(cr, 10.5, -11.5, 1.2)
    cr.set_source_rgb(*MAGENTA)
    cr.fill()
    line(cr, (10.5, -9), (10.5, -4.5))
    pen(cr, MAGENTA, 1.8)
    cr.stroke()


def way_in(cr):
    """Coming in from the sea in North America: red on the right."""
    for x, rgb in ((-20, GREEN), (20, RED)):
        pillar(cr, x, 9)
        flare(cr, x, 9, rgb, 90 if x < 0 else 270)
    pen(cr, BLACK, 1.8)
    line(cr, (0, 14), (0, -12))
    cr.stroke()
    line(cr, (-4, -7), (0, -13), (4, -7))
    cr.stroke()


# ------------------------------------------------------------------ lines and areas
def cable(cr):
    pen(cr, MAGENTA, 1.6)
    cr.new_path()
    cr.move_to(-32, 0)
    for k in range(4):
        x = -32 + 16 * k
        cr.curve_to(x + 3, -8, x + 5, -8, x + 8, 0)
        cr.curve_to(x + 11, 8, x + 13, 8, x + 16, 0)
    cr.stroke()


def pipe(cr):
    pen(cr, MAGENTA, 1.6)
    for x in (-30, -9, 12):
        line(cr, (x, 0), (x + 13, 0))
        cr.stroke()
        ring(cr, x + 16, 0, 3)
        cr.stroke()


def limit(cr):
    pen(cr, MAGENTA, 1.8)
    for x in (-30, -14, 2, 18):
        line(cr, (x, -3), (x + 11, -3))
        cr.stroke()
        line(cr, (x + 5.5, -3), (x + 5.5, 4))
        cr.stroke()


def anchor(cr, x=0, crossed=False):
    pen(cr, MAGENTA, 2)
    line(cr, (x, -11), (x, 10))
    cr.stroke()
    line(cr, (x - 5, -7), (x + 5, -7))
    cr.stroke()
    cr.new_path()
    cr.arc(x, 1, 9, math.radians(20), math.radians(160))
    cr.stroke()
    if crossed:
        line(cr, (x - 11, 11), (x + 11, -12))
        cr.stroke()


def track(cr):
    pen(cr, LINE, 1.6)
    line(cr, (-32, 4), (-22, 4))
    cr.stroke()
    line(cr, (-14, 0), (-20, 4), (-14, 8))
    cr.stroke()
    line(cr, (-10, 4), (10, 4))
    cr.stroke()
    line(cr, (14, 0), (20, 4), (14, 8))
    cr.stroke()
    line(cr, (22, 4), (32, 4))
    cr.stroke()
    words(cr, "058 deg", 0, -5, size=13)


def channel(cr):
    pen(cr, LINE, 1.4)
    for x in (-31, -15, 1, 17):
        line(cr, (x, -4), (x + 11, -4), (x + 11, 2))
        cr.stroke()


def ferry(cr):
    pen(cr, MAGENTA, 1.6)
    line(cr, (-32, 0), (-20, 0))
    cr.stroke()
    cr.rectangle(-16, -4, 14, 8)
    cr.stroke()
    for x in (2, 14, 26):
        line(cr, (x, 0), (x + 8, 0))
        cr.stroke()


def caution(cr):
    pen(cr, MAGENTA, 1.8)
    ring(cr, 0, 0, 12)
    cr.stroke()
    pen(cr, MAGENTA, 2.4)
    line(cr, (0, -7), (0, 2))
    cr.stroke()
    ring(cr, 0, 6, 1.6)
    cr.fill()


def calling(cr):
    pen(cr, MAGENTA, 1.8)
    ring(cr, 0, 0, 7)
    cr.stroke()
    for s in (-1, 1):
        line(cr, (-5.5, s * 5), (0, s * 14), (5.5, s * 5))
        cr.stroke()


def upright(cr):
    pen(cr, GREY, 1.4)
    for x in (-24, -8, 8, 24):
        line(cr, (x, -23), (x, 23))
        cr.stroke()


def scale_edge(cr):
    pen(cr, GREY, 3.2)
    line(cr, (-33, -3), (33, -3))
    cr.stroke()
    pen(cr, GREY, 1.2)
    line(cr, (-33, 3), (33, 3))
    cr.stroke()


# ------------------------------------------------------------------ on land
def marina(cr):
    pen(cr, (0.60, 0.05, 0.50), 1.6)
    ring(cr, 0, 0, 11)
    cr.stroke()
    cr.set_source_rgb(0.60, 0.05, 0.50)
    line(cr, (1, -8), (1, 3), (7, 3), close=True)
    cr.fill()
    line(cr, (-1, -5), (-1, 3), (-6, 3), close=True)
    cr.fill()
    line(cr, (-8, 5), (8, 5), (5, 8), (-5, 8), close=True)
    cr.fill()


def fishing(cr):
    pen(cr, MAGENTA, 1.8)
    ring(cr, 0, 0, 11)
    cr.stroke()
    for s in (-1, 1):
        cr.new_path()
        cr.move_to(-11, 0)
        cr.curve_to(-4, -8 * s, 4, -6 * s, 9, 4 * s)
        cr.stroke()


def church(cr):
    cr.set_source_rgb(*BLACK)
    for k in range(4):
        cr.save()
        cr.rotate(k * math.pi / 2)
        line(cr, (-1.5, 0), (-6, -11), (6, -11), (1.5, 0), close=True)
        cr.fill()
        cr.restore()


def landmark(cr):
    pen(cr, BLACK, 3)
    ring(cr, 0, 0, 7.5)
    cr.stroke()
    ring(cr, 0, 0, 2)
    cr.fill()


def summit(cr):
    pen(cr, BLACK, 1.8)
    ring(cr, -15, 0, 4)
    cr.stroke()
    words(cr, "34 m", 11, 5, size=14)


def heights(cr):
    pen(cr, BROWN, 1.2)
    for r in (7, 14, 21, 28):
        cr.save()
        cr.scale(1.35, 0.8)
        ring(cr, 0, 0, r)
        cr.restore()
        cr.stroke()


def pile(cr):
    cr.set_source_rgb(*BLACK)
    for x in (-10, 0, 10):
        ring(cr, x, 0, 3)
        cr.fill()


def colours(cr):
    tower(cr, -12)
    cr.save()
    pen(cr, BROWN, 2)
    line(cr, (8, 11), (10.5, -10), (17.5, -10), (20, 11))
    cr.stroke()
    line(cr, (6, 11), (22, 11))
    cr.stroke()
    cr.restore()


# ------------------------------------------------------------------ the chart's signs: tab -> [(sample, name, what it says)]
MARINE = {
    "Depth": [
        (on(WATER, depth), "Depth in metres", "This is 5.2 at low water"),
        (on(DRIES, dries), "Dries", "Underlined: metres above low water"),
        (paper(DRIES), "Dry at low water", ""),
        (paper(SHALLOW), "Very shallow", ""),
        (paper(WATER), "Shallow", ""),
        (paper(DEEP), "Deep", ""),
        (safety, "Safety line", "Thick, between shallow and deep"),
        (on(WATER, crossing), "Thin crossing lines", "Shallower than the safety line"),
        (on(WATER, dredged), "Dredged channel", ""),
        (on(WATER, bottom), "Bottom", "S sand, M mud, R rock, G gravel"),
        (on(DEEP, survey), "Quality of the survey", "Six stars: best. U: not rated"),
    ],
    "Dangers": [
        (on(DEEP, isolated), "Danger in deeper water", "Rock, wreck or other: keep clear"),
        (on(WATER, under), "Danger under water", "With the depth over it"),
        (on(WATER, sunken), "Dangerous rock under water", "Depth not known"),
        (on(WATER, awash), "Rock", "Comes out at low water, or just awash"),
        (on(WATER, dotted), "Obstruction", "Depth not known"),
        (on(WATER, lambda cr: dotted(cr, DRIES)), "Obstruction that dries", "Comes out at low water"),
        (on(WATER, bad_wreck), "Dangerous wreck", "Depth not known"),
        (on(DEEP, hull), "Wreck, not dangerous", "Depth not known"),
        (on(WATER, seen_wreck), "Wreck you can see", "Part of it is above low water"),
        (on(WATER, foul), "Foul ground", "Safe to pass over, not to anchor"),
    ],
    "Buoys": [
        (on(WATER, pillar), "Buoy", "The small circle is its exact place"),
        (on(WATER, shapes), "Can, cone, spar", "The buoy's own shape"),
        (on(LAND, tower), "Tower or beacon", "Stands on land or on the bottom"),
        (on(WATER, flares), "Light", "Its colour; a white one is yellow"),
        (on(WATER, round_light), "Strong light", "Seen from 10 nautical miles or more"),
        (on(WATER, rhythm), "How a light flashes", "Every 4 s, red, 5 m high, 3 miles"),
        (on(WATER, way_in), "Coming in from the sea", "Red on your right, green left"),
        (on(WATER, fog), "Fog signal", ""),
        (on(WATER, more), "More in the chart's data", "It can't be opened here"),
    ],
    "Lines": [
        (on(WATER, track), "Recommended track", "With its true course"),
        (on(WATER, channel), "Edge of a channel or area", ""),
        (on(WATER, ferry), "Ferry", ""),
        (on(WATER, cable), "Cable on the bottom", "Don't anchor"),
        (on(WATER, pipe), "Pipeline", "Don't anchor"),
        (on(WATER, limit), "Edge of a restricted area", ""),
        (on(WATER, lambda cr: (anchor(cr, -16), anchor(cr, 15, True))), "Anchorage, no anchoring", ""),
        (on(WATER, caution), "Caution", "A special note applies here"),
        (on(WATER, calling), "Radio calling point", "Ships report by radio here"),
        (on(WATER, scale_edge), "Edge of a detailed chart", "Beyond it more or less detail"),
        (on(WATER, upright), "Zoomed in too far", "Closer than the chart was drawn for"),
    ],
    "Shore": [
        (on(LAND, marina), "Marina", ""),
        (on(LAND, fishing), "Fishing harbour", ""),
        (on(LAND, colours), "Black and brown", "Black: easy to see from the water"),
        (on(LAND, church), "Church, easy to see", ""),
        (on(LAND, landmark), "Landmark, easy to see", ""),
        (on(LAND, summit), "Hilltop or measured point", "Height in metres"),
        (on(LAND, heights), "Height lines", ""),
        (on(WATER, pile), "Posts in the water", ""),
    ]}


def of_kind(kind, title=""):
    """The sample for one thing of the chart's data (its S-57 name), or None. For the card of what a finger touched (seamarks.py)."""
    if kind == "SOUNDG":
        return on(DRIES, dries) if title.startswith("Dries") else on(WATER, depth)
    draw = {"LIGHTS": flares, "FOGSIG": fog, "LITFLT": flares, "LITVES": flares, "UWTROC": awash, "OBSTRN": dotted, "WRECKS": bad_wreck, "DEPCNT": safety, "DRGARE": dredged, "SBDARE": bottom,
            "CBLSUB": cable, "CBLARE": cable, "PIPSOL": pipe, "PIPARE": pipe, "RECTRC": track, "NAVLNE": track, "RDOCAL": calling, "RESARE": limit, "ACHARE": anchor, "ACHBRT": anchor,
            "CTNARE": caution, "PRCARE": caution, "FERYRT": ferry, "SMCFAC": marina, "HRBFAC": marina, "LNDMRK": landmark, "PILPNT": pile, "RTPBCN": more, "DAYMAR": tower}.get(kind)
    if not draw:
        draw = pillar if kind[:3] == "BOY" or kind == "MORFAC" else tower if kind[:3] == "BCN" else None
    return draw and (draw if kind == "DEPCNT" else on(LAND if kind in ("LNDMRK", "SMCFAC", "HRBFAC", "DAYMAR") or kind[:3] == "BCN" else WATER, draw))


# ------------------------------------------------------------------ what Dashboard adds
def stroke(rgb, width=4, dash=(), edge=True):
    def draw(cr):
        for w, c in (((width + 3, (1, 1, 1)),) if edge else ()) + ((width, rgb),):
            pen(cr, c, w, dash if c == rgb else ())
            line(cr, (-28, 8), (-6, -6), (8, 5), (28, -9))
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            cr.stroke()
    return draw


def sign(icon, rgb, r=14):
    return lambda cr: icons.sign(cr, icon, 0, 0, r, rgb)


def spot(rgb, r=6.5):
    def draw(cr):
        ring(cr, 0, 0, r + 1.5)
        cr.set_source_rgb(1, 1, 1)
        cr.fill()
        ring(cr, 0, 0, r)
        cr.set_source_rgb(*rgb)
        cr.fill()
    return draw


def several(*draws, step=20):
    def draw(cr):
        for i, d in enumerate(draws):
            cr.save()
            cr.translate((i - (len(draws) - 1) / 2) * step, 0)
            d(cr)
            cr.restore()
    return draw


def pointer(rgb, size=10, turn=45):
    def draw(cr):
        cr.save()
        cr.rotate(math.radians(turn))
        line(cr, (0, -size), (size * 0.55, size * 0.7), (0, size * 0.35), (-size * 0.55, size * 0.7), close=True)
        cr.set_source_rgb(1, 1, 1)
        cr.set_line_width(3)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.stroke_preserve()
        cr.set_source_rgb(*rgb)
        cr.fill()
        cr.restore()
    return draw


def flag(cr):
    pen(cr, (0.15, 0.15, 0.15), 1.6)
    line(cr, (-5, 12), (-5, -11))
    cr.stroke()
    line(cr, (-5, -11), (10, -6), (-5, -1), close=True)
    cr.set_source_rgb(0.95, 0.6, 0.05)
    cr.fill()


def tide(cr):
    cr.set_source_rgb(1, 1, 1)
    cr.rectangle(-8, -8, 16, 16)
    cr.fill()
    cr.set_source_rgb(0.05, 0.35, 0.75)
    cr.rectangle(-7, -7, 14, 14)
    cr.fill()
    words(cr, "T", 0, 5, (1, 1, 1), 13)


def rings(cr):
    pen(cr, (0.85, 0.1, 0.6), 1.6, (5, 4))
    for r in (9, 18):
        ring(cr, 0, 0, r)
        cr.stroke()
    cr.set_dash(())


def area(rgb, alpha=0.3):
    def draw(cr):
        cr.set_source_rgba(*rgb, alpha)
        cr.paint()
        pen(cr, rgb, 2)
        line(cr, (-33, 14), (-6, 4), (4, 22))
        cr.stroke()
    return draw


OWN = (0.90, 0.47, 0.05)


def added(layers, base):
    """The signs that the layers switched on now can put on this map. layers: {name: on}."""
    sea, ship = base == "marine", MapArea.SHIP_COL
    out = [(stroke((0.1, 0.35, 0.95), 5), "Your route", ""),
           (stroke((0.85, 0.15, 0.55), 4, edge=False), "The track you record", "")]

    def when(name, *entry):
        if layers.get(name):
            out.append(entry)
    when("waypoints", flag, "Your waypoint", "")
    when("rings", rings, "Distance rings around you", "")
    if sea:
        when("hazards", several(*(sign(i, OWN, 10) for i in ("warning", "directions_boat", "anchor")), step=23), "Danger, notice, buoy or light", "Touch it to read")
    else:
        when("hazards", several(sign("construction", OWN, 12), sign("block", (0.80, 0.10, 0.10), 12), step=30), "Hazard, closed road", "Touch it to read")
    if layers.get("hazards"):
        out.append((sign("warning", (0.45, 0.45, 0.50), 12), "Old report", "Grey: nobody has checked it lately"))
    if layers.get("ships"):
        out += [(several(pointer(ship["Cargo"]), pointer(ship["Tanker"]), pointer(ship["Passenger"])), "Cargo, tanker, passenger", "The tip points where the ship goes"),
                (several(pointer(ship["Fishing"]), pointer(ship["Sailing"]), pointer(ship["Tug"])), "Fishing, pleasure, tug", "A dot: it lies still")]
    when("aircraft", several(pointer((0.9, 0.3, 0.2), 11), pointer((0.55, 0.6, 0.55), 11), pointer((0.2, 0.3, 0.9), 11)), "Aircraft", "Red low, blue high")
    icon = datalayers.ICONS
    when("harbours", several(sign(icon["harbours"][0], icon["harbours"][1], 11), sign("sailing", icon["harbours"][1], 11), step=28), "Harbour, boat launch", "")
    when("airports", sign(*icon["airports"], 11), "Airport", "")
    when("radio", sign(*icon["radio"], 11), "Licensed radio station", "")
    when("tides", tide, "Tide station", "Touch it for the times")
    when("aprs", spot((0.8, 0.2, 0.2)), "APRS station", "")
    when("mesh", several(spot((0.40, 0.73, 0.42)), spot((0.36, 0.62, 0.84))), "Meshtastic, MeshCore", "")
    when("sondes", spot((0.85, 0.2, 0.6)), "Weather balloon", "")
    when("lanes", area((0.65, 0.10, 0.55), 0.16), "Shipping lane", "") if sea else None
    if not sea:
        when("atv", stroke(mapstyle.DAY["atv"], 3), "ATV trail", "")
        when("snow", stroke(mapstyle.DAY["snow"], 3), "Snowmobile trail", "")
        when("protected", area((0.20, 0.60, 0.25), 0.25), "Park or protected area", "")
        when("crown", area((0.80, 0.60, 0.20), 0.22), "Crown or public land", "")
        when("hunting", area((0.90, 0.40, 0.05), 0.12), "Hunting zone", "")
        when("fishing", area((0.15, 0.35, 0.80), 0.08), "Fishing area", "")
    return out


# ------------------------------------------------------------------ the road and topo maps, which Dashboard draws itself
def road(c, kind, wide=6):
    def draw(cr):
        paper(c["land"])(cr)
        for w, rgb in ((wide + 2, c["casing"]), (wide, c[kind])):
            pen(cr, rgb, w)
            line(cr, (-34, 6), (-8, 3), (10, -4), (34, -6))
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            cr.stroke()
    return draw


def way(c, kind, wide=2.6, dash=()):
    def draw(cr):
        paper(c["land"])(cr)
        pen(cr, c[kind], wide, dash)
        line(cr, (-34, 6), (-8, 3), (10, -4), (34, -6))
        cr.stroke()
    return draw


def railway(c):
    def draw(cr):
        way(c, "rail", 3.4)(cr)
        pen(cr, c["rail_gap"], 1.8, (6, 6))
        line(cr, (-34, 6), (-8, 3), (10, -4), (34, -6))
        cr.stroke()
    return draw


def halves(a, b):
    def draw(cr):
        cr.set_source_rgb(*a)
        cr.rectangle(-WIDE / 2, -HIGH / 2, WIDE / 2, HIGH)
        cr.fill()
        cr.set_source_rgb(*b)
        cr.rectangle(0, -HIGH / 2, WIDE / 2, HIGH)
        cr.fill()
    return draw


def relief(c):
    def draw(cr):
        paper(c["forest"])(cr)
        pen(cr, c["contour"], 1.2)
        for r in (7, 14, 21, 28):
            cr.save()
            cr.scale(1.35, 0.8)
            ring(cr, 0, 0, r)
            cr.restore()
            cr.stroke()
    return draw


def drawn(base, dark):
    """The tabs of a map drawn here. Over satellite pictures only the ways are drawn."""
    c, over = mapstyle.colours((dark, mapstyle.OVER if base == "satellite" else base == "topo", 1)), base == "satellite"
    if over:
        c = {**c, "land": (0.27, 0.33, 0.25)}
    dash = mapstyle.TRAILS
    ways = [(road(c, "motorway", 9), "Highway", "Green shield: its number" if not over else ""), (road(c, "primary", 8), "Main road", ""), (road(c, "secondary", 7), "Smaller main road", ""),
            (road(c, "minor", 6), "Street", ""), (way(c, "track", 3, dash["track"]), "Track", "For vehicles, often rough"), (way(c, "walk", 2.6, dash["walk"]), "Footpath", "Pale: no access"),
            (way(c, "cycle", 2.6, dash["cycle"]), "Cycle path", ""), (way(c, "horse", 2.6, dash["horse"]), "Riding path", ""), (railway(c), "Railway", ""), (way(c, "ferry", 1.8, (6, 4)), "Ferry", "")]
    if over:
        return {"Ways": ways}
    ground = [(paper(c["water"]), "Water", ""), (paper(c["forest"]), "Forest", ""), (halves(c["park"], c["grass"]), "Park, grass", ""), (halves(c["scrub"], c["farmland"]), "Bushes, farmland", ""),
              (halves(c["wetland"], c["beach"]), "Wetland, beach", ""), (halves(c["rock"], c["scree"]), "Rock, loose stones or quarry", ""), (halves(c["town"], c["shops"]), "Homes, shops", ""),
              (halves(c["industrial"], c["airport"]), "Industry, airport", ""), (halves(c["school"], c["hospital"]), "School, hospital", ""), (paper(c["military"]), "Military", "")]
    if base == "topo":
        ground.append((relief(c), "Contour lines", "Their height stands on them"))

    def two(*kinds):
        return several(*(sign(places.KINDS[k][2], places.COLOURS[places.KINDS[k][3]][0], 11) for k in kinds), step=28)
    town = [(two("fuel", "propane"), "Gas station, propane", ""), (two("restaurant", "cafe"), "Restaurant, coffee", ""), (two("supermarket", "hardware"), "Shop, hardware store", ""),
            (two("hotel", "camp"), "Hotel, camping", ""), (two("hospital", "pharmacy"), "Hospital, pharmacy", ""), (two("toilets", "drinking"), "Toilets, drinking water", ""),
            (two("bank", "post"), "Bank, post office", ""), (two("marina", "ramp"), "Marina, boat ramp", ""), (two("view", "trailhead"), "Viewpoint, trailhead", ""), (two("attraction", "police"), "Sight, police", "")]
    return {"Ways": ways, "Ground": ground, "Places": town}


def tabs(layers, base, dark=False):
    """{tab: entries} for this kind of map."""
    return {**(MARINE if base == "marine" else {} if base == "online" else drawn(base, dark)), "Dashboard": added(layers, base)}


assert {"warning", "anchor", "directions_boat", "construction", "block"} <= {k[1] for k in hazards.KINDS.values()}, "the samples show signs that the map doesn't use"
