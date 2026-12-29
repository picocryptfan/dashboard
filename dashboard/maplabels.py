"""Names, route signs and places on the street and outdoors maps. They are drawn over the finished map in the screen's own resolution,
the important ones first, and never over each other.

A label is a list, as the drawn tiles keep them (vector.py):
  ["pt", x, y, text, size, colour, importance, style]     a name at a point; style: 0 plain, 1 bold, 2 slanted
  ["ln", [[x, y], ...], text, size, colour, importance]   a name along a road or river
  ["sh", x, y, text, class, importance]                   a route number
  ["pk", x, y, text, importance]                          a peak
  ["no", x, y, text]                                      a house number
  ["ht", x, y, text]                                      the height of a contour line
  ["poi", x, y, kind, text, importance, named]            a place (places.KINDS); named: with its name
"""
import math

import cairo

import icons
import mapstyle
from places import COLOURS, KINDS

LETTERS = "Noto Sans"
HALO = 2.6
_sizes = {}


def _font(cr, size, style):
    cr.select_font_face(LETTERS, cairo.FONT_SLANT_ITALIC if style == 2 else cairo.FONT_SLANT_NORMAL,
                        cairo.FONT_WEIGHT_BOLD if style == 1 else cairo.FONT_WEIGHT_NORMAL)
    cr.set_font_size(size)


def _size(cr, text, size, style):
    """(width, height above the line, x bearing) of a text in the font that is set."""
    key = text, size, style
    s = _sizes.get(key)
    if s is None:
        if len(_sizes) > 20000:
            _sizes.clear()
        e = cr.text_extents(text)
        s = _sizes[key] = e.width, size * 0.72, e.x_bearing
    return s


FIRST = {"fuel", "hospital", "airport", "ferry", "rest", "police", "harbour", "marina"}


def rank(kind, weight):
    """How early a place gets its room: what one may need in a hurry before the names of the main streets (5), shops after them."""
    return 2.8 if kind in FIRST and weight >= 64 else 7.6 - weight / 33


def lettered(text):
    """Without the letters that the map's typeface doesn't have (Chinese, Arabic): they would be empty boxes."""
    if text.isascii():
        return text
    return " ".join("".join(ch for ch in text if ch < "\u0530" or "\u1e00" <= ch < "\u2150").replace("()", "").split()).strip(" -|/,")


class Room:
    """What is taken already: boxes, found by squares of the picture."""
    CELL = 64

    def __init__(self):
        self.cells = {}

    def cells_of(self, b):
        c = self.CELL
        for j in range(int(b[1] // c), int(b[3] // c) + 1):
            for i in range(int(b[0] // c), int(b[2] // c) + 1):
                yield i, j

    def free(self, boxes):
        return not any(b[0] < o[2] and o[0] < b[2] and b[1] < o[3] and o[1] < b[3]
                       for b in boxes for c in self.cells_of(b) for o in self.cells.get(c, ()))

    def take(self, boxes):
        for b in boxes:
            for c in self.cells_of(b):
                self.cells.setdefault(c, []).append(b)


def wrap(text, most=18):
    """A long name in two lines, as even as possible."""
    if len(text) <= most or " " not in text:
        return [text]
    cuts = [i for i, c in enumerate(text) if c == " "]
    i = min(cuts, key=lambda i: abs(i - len(text) / 2))
    return [text[:i], text[i + 1:]]


def along(pts, need):
    """Where to write a text of this length along a line: (points with the distance so far, start), or None if it doesn't fit.
    The straightest stretch wins; the line is turned so that the text isn't upside down."""
    at = [0.0]
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        at.append(at[-1] + math.hypot(bx - ax, by - ay))
    if at[-1] < need + 8:
        return None
    way = [math.atan2(b[1] - a[1], b[0] - a[0]) for a, b in zip(pts, pts[1:])]
    best = None
    spare = at[-1] - need
    for k in range(5):
        start = spare * (0.5 + (0, -0.2, 0.2, -0.4, 0.4)[k])
        turn = most = 0
        i = 0
        while i < len(way) - 1 and at[i + 1] < start:
            i += 1
        while i < len(way) - 1 and at[i + 1] < start + need:
            d = abs((way[i + 1] - way[i] + math.pi) % (2 * math.pi) - math.pi)
            turn, most, i = turn + d, max(most, d), i + 1
        if most < 0.6 and turn < 1.8 and (best is None or turn < best[0] - 0.2):
            best = turn, start
    if best is None:
        return None
    start = best[1]
    ax, bx = _point(pts, at, start)[0], _point(pts, at, start + need)[0]
    if bx < ax:
        return pts[::-1], [at[-1] - a for a in reversed(at)], at[-1] - start - need
    return pts, at, start


def _point(pts, at, d):
    """(x, y, direction) at distance d along the line."""
    lo, hi = 0, len(at) - 1
    while hi - lo > 1:
        m = (lo + hi) // 2
        if at[m] <= d:
            lo = m
        else:
            hi = m
    (ax, ay), (bx, by) = pts[lo], pts[lo + 1]
    k = (d - at[lo]) / ((at[lo + 1] - at[lo]) or 1)
    return ax + (bx - ax) * k, ay + (by - ay) * k, math.atan2(by - ay, bx - ax)


def turned(labels, turn):
    """The labels as they lie on the screen when the map is turned by so many degrees (the way we drive is up)."""
    a = math.radians(-turn)
    c, s = math.cos(a), math.sin(a)
    out = []
    for b in labels:
        if b[0] == "ln":
            out.append(["ln", [(x * c - y * s, x * s + y * c) for x, y in b[1]], *b[2:]])
        else:
            out.append([b[0], b[1] * c - b[2] * s, b[1] * s + b[2] * c, *b[3:]])
    return out


def draw(cr, labels, look, turn=0, big=1.0):
    """turn: the map will be shown turned by so many degrees; the names are to stand upright then. big: how much larger than usual."""
    if turn:
        cr.save()
        cr.rotate(math.radians(turn))
        draw(cr, turned(labels, turn), look, big=big)
        cr.restore()
        return
    c = mapstyle.colours(look)
    dark = look[0]
    room, near = Room(), {}
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    numbered = {"pt": 6, "ln": 5, "sh": 5, "pk": 4, "poi": 5}
    labels.sort(key=lambda b: b[numbered[b[0]]] if b[0] in numbered else 9)
    for b in labels:
        i = {"pt": 3, "ln": 2}.get(b[0])
        if i and ";" in b[i]:                   # "Ottawa River;Rivière des Outaouais"
            b[i] = b[i].split(";")[0]

    def halo(rgb, width=HALO):
        cr.set_source_rgba(*c["halo"], 0.9)
        cr.set_line_width(width)
        cr.stroke_preserve()
        cr.set_source_rgb(*rgb)
        cr.fill()

    def again(text, x, y, far):
        """Whether the same name is near already."""
        if any(math.hypot(x - a, y - b) < far for a, b in near.get(text, ())):
            return True
        near.setdefault(text, []).append((x, y))
        return False

    def lines(x, y, text, size, colour, style, most=18):
        """A name with its middle at x, y. False: no room."""
        size *= big
        _font(cr, size, style)
        rows = wrap(text, most)
        sizes = [_size(cr, r, size, style) for r in rows]
        high = size * 1.16
        top = y - high * (len(rows) - 1) / 2
        boxes = [(x - w / 2 - 3, top + i * high - h / 2 - 3, x + w / 2 + 3, top + i * high + h / 2 + 3) for i, (w, h, _) in enumerate(sizes)]
        if not room.free(boxes):
            return False
        room.take(boxes)
        for i, (row, (w, h, bear)) in enumerate(zip(rows, sizes)):
            cr.move_to(x - w / 2 - bear, top + i * high + h / 2)
            cr.text_path(row)
        halo(c[colour])
        return True

    for b in labels:
        what = b[0]
        if what == "pt":
            _, x, y, text, size, colour, _imp, style = b
            if not again(text, x, y, 160):
                lines(x, y, text, size, colour, style)
        elif what == "ln":
            _, pts, text, size, colour, _imp = b
            size *= big
            _font(cr, size, 0)
            fit = along(pts, _size(cr, text, size, 0)[0])
            if not fit:
                continue
            pts, at, d = fit
            glyphs = []
            for ch in text:
                key = ch, size, 4
                adv = _sizes.get(key)
                if adv is None:
                    adv = _sizes[key] = cr.text_extents(ch).x_advance
                glyphs.append((ch, *_point(pts, at, min(at[-1], d + adv / 2)), adv))
                d += adv
            half = size * 0.55
            boxes = [(x - half, y - half, x + half, y + half) for _c, x, y, _w, _a in glyphs[::2]]
            mid = glyphs[len(glyphs) // 2]
            if any(math.hypot(mid[1] - a, mid[2] - o) < 230 for a, o in near.get(text, ())) or not room.free(boxes):
                continue
            near.setdefault(text, []).append((mid[1], mid[2]))
            room.take(boxes)
            for ch, x, y, way, adv in glyphs:
                if ch == " ":
                    continue
                cr.save()
                cr.translate(x, y)
                cr.rotate(way)
                cr.move_to(-adv / 2, size * 0.34)
                cr.text_path(ch)
                cr.restore()
            halo(c[colour])
        elif what == "sh":
            _, x, y, text, cls, _imp = b
            _font(cr, 10.5 * big, 1)
            w, h, bear = _size(cr, text, 10.5 * big, 1)
            box = (x - w / 2 - 6, y - h / 2 - 4.5, x + w / 2 + 6, y + h / 2 + 4.5)
            if any(math.hypot(x - a, y - o) < 240 for a, o in near.get("#" + text, ())) or not room.free([box]):
                continue
            near.setdefault("#" + text, []).append((x, y))
            room.take([box])
            r, (l_, t, rt, bt) = 4, box
            cr.new_sub_path()
            cr.arc(rt - r, t + r, r, -math.pi / 2, 0)
            cr.arc(rt - r, bt - r, r, 0, math.pi / 2)
            cr.arc(l_ + r, bt - r, r, math.pi / 2, math.pi)
            cr.arc(l_ + r, t + r, r, math.pi, 1.5 * math.pi)
            cr.close_path()
            big = cls in ("motorway", "trunk", "atv", "snow")
            cr.set_source_rgb(*((mapstyle.DAY[cls] if cls in ("atv", "snow") else (0.12, 0.42, 0.24)) if big else c["shield"]))
            cr.fill_preserve()
            cr.set_source_rgb(*((1, 1, 1) if big else c["shield_edge"]))
            cr.set_line_width(1.3)
            cr.stroke()
            cr.move_to(x - w / 2 - bear, y + h / 2)
            cr.set_source_rgb(*((1, 1, 1) if big else c["shield_text"]))
            cr.show_text(text)
        elif what == "pk":
            _, x, y, text, _imp = b
            if not room.free([(x - 6, y - 6, x + 6, y + 5)]):
                continue
            room.take([(x - 6, y - 6, x + 6, y + 5)])
            cr.move_to(x, y - 6)
            cr.line_to(x - 6, y + 4)
            cr.line_to(x + 6, y + 4)
            cr.close_path()
            halo(c["walk"])
            if text:
                lines(x, y + 14, text, 11, "walk", 0)
        elif what == "no":
            _, x, y, text = b
            lines(x, y, text, 9.5, "number", 0)
        elif what == "ht":
            _, x, y, text = b
            lines(x, y, text, 11, "contour_label", 1)
        elif what == "poi":
            _, x, y, kind, text, _imp, named = b
            text = lettered(text)
            k = KINDS.get(kind)
            if not k or not k[3] or again(f"{kind} {text}", x, y, 40):
                continue
            small = kind in ("work", "beauty", "shop", "atm")
            r = (7 if small else 9.5) * (big + 1) / 2
            box = (x - r - 2, y - r - 2, x + r + 2, y + r + 2)
            if not room.free([box]):
                continue
            room.take([box])
            colour = COLOURS[k[3]][dark]
            # by day a coloured sign, at night a dark one with a coloured icon, so that it doesn't glare
            icons.sign(cr, k[2], x, y, r, tuple(0.62 * v for v in colour) if dark else colour, (0.12, 0.12, 0.12) if dark else (1, 1, 1))
            if named and text:
                size = (12 if small else 13.5) * big        # to be read while driving
                _font(cr, size, 1)
                rows = wrap(text, 16)
                sizes = [_size(cr, t, size, 1) for t in rows]
                high, h = size * 1.14, size * 0.72
                wide = max(s[0] for s in sizes)
                below = y + r + 5 + h / 2
                mid = y - high * (len(rows) - 1) / 2
                for x0, y0, side in ((x, below, 0), (x + r + 5, mid, 1), (x - r - 5, mid, -1)):
                    lefts = [x0 - s[0] / 2 if side == 0 else x0 if side == 1 else x0 - s[0] for s in sizes]
                    box = (min(lefts) - 1, y0 - h / 2 - 1, min(lefts) + wide + 1, y0 + high * (len(rows) - 1) + h / 2 + 2)
                    if room.free([box]):
                        room.take([box])
                        for i, (row, left, s) in enumerate(zip(rows, lefts, sizes)):
                            cr.move_to(left - s[2], y0 + i * high + h / 2)
                            cr.text_path(row)
                        halo(tuple(0.4 * v + 0.6 * t for v, t in zip(colour, c["poi_text"])), 3.4)
                        break
