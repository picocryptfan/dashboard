"""The weather on the map: colours for wind, gusts, rain, snow or waves, and what moves over them.

As on Windy.com each has its own look: wind and gusts drift along as streaks, rain falls as drops where it rains,
snow is a field of snowflakes, and waves are short crests that roll the way the waves go.
The forecast itself comes from wxgrid. The colours are worked out on a coarse grid with numpy and stretched smoothly
over the map; between two forecast hours the values are blended.
"""
import math
import time

import cairo
import numpy as np
from gi.repository import Gdk, GLib, Gtk

from engine import View, inv_merc_y
from icons import FONT
from picture import Picture, covers, point, rect, texture
from wxgrid import SNOW_WATER

STEP = 12               # px between the points where the colours are worked out
MARGIN = 20             # and this many of them past the screen on every side, so the map can be moved
AROUND = 32             # the streaks are drawn this far past the screen (px)
CREST = 6               # half the length of a wave crest (px)
SPACING = {"wind": 1700, "waves": 2300}     # one streak or crest for this many square px

STRENGTH = 0.65         # of the colours over the map: the user found the full strength too much (December 2026)
MOVING = 0.7            # and of the streaks, drops, flakes and crests that move over them
# what can be shown: name, unit, what moves over it, colours (value, r, g, b, opacity)
KINDS = {
    "wind": ("Wind", "km/h", "wind", ((0, 98, 113, 183, .25), (10, 74, 148, 169, .45), (20, 77, 167, 92, .55),
                                      (35, 200, 170, 50, .62), (50, 214, 110, 48, .66), (65, 196, 52, 72, .7),
                                      (90, 150, 40, 140, .74), (120, 92, 40, 150, .78))),
    "rain": ("Rain", "mm/h", "drops", ((0, 60, 116, 160, 0), (.1, 60, 116, 160, .5), (.5, 59, 126, 161, .64),
                                       (1.5, 59, 158, 161, .7), (2.5, 59, 161, 61, .72), (4, 145, 161, 59, .74),
                                       (7, 170, 59, 55, .78), (12, 161, 59, 161, .82), (25, 168, 168, 168, .85))),
    "snow": ("Snow", "cm/h", "flakes", ((0, 70, 83, 151, 0), (.05, 70, 83, 151, .5), (.2, 66, 98, 165, .66),
                                        (.5, 62, 140, 170, .7), (1, 66, 155, 120, .72), (2, 150, 157, 60, .74),
                                        (3, 171, 110, 62, .78), (5, 172, 62, 95, .82), (8, 150, 45, 140, .85))),
    "waves": ("Waves", "m", "waves", ((0, 110, 170, 185, .5), (.5, 48, 157, 185, .66), (1, 48, 98, 141, .72),
                                      (1.5, 56, 104, 191, .74), (2, 57, 60, 142, .76), (2.5, 187, 90, 191, .76),
                                      (3, 154, 48, 151, .78), (4, 133, 48, 48, .8), (5, 191, 51, 95, .8),
                                      (7, 191, 103, 87, .82), (10, 191, 191, 191, .85))),
}
KINDS["gust"] = ("Gusts",) + KINDS["wind"][1:]
ORDER = ("wind", "gust", "rain", "snow", "waves")


def _table(stops):
    """512 premultiplied BGRA colours for 0..last stop, evenly spaced in the square root (more detail when low)."""
    top = stops[-1][0]
    v = np.linspace(0, 1, 512) ** 2 * top
    at = [s[0] for s in stops]
    r, g, b, a = (np.interp(v, at, [s[i] for s in stops]) for i in (1, 2, 3, 4))
    a = a * STRENGTH
    return top, np.stack([b * a, g * a, r * a, a * 255], 1).round().astype(np.uint8)


TABLES = {k: _table(KINDS[k][3]) for k in KINDS}


def colour(kind, value):
    """(r, g, b) 0..1 for the legend and labels."""
    stops = KINDS[kind][3]
    return tuple(float(np.interp(value, [s[0] for s in stops], [s[i] for s in stops])) / 255 for i in (1, 2, 3))


def _drops(n, length, seed):
    """A tile with n drops of falling rain, none of them cut off at its edge."""
    rng = np.random.default_rng(seed)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, TILE * 2, TILE * 2)
    surf.set_device_scale(2, 2)
    cr = cairo.Context(surf)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    for x, y, k in rng.random((n, 3)):
        ln = length * (0.75 + 0.5 * k)
        x, y = 1 + ln * SLANT + x * (TILE - 2 - ln * SLANT), 1 + y * (TILE - 2 - ln)
        cr.move_to(x, y)
        cr.line_to(x - ln * SLANT, y + ln)
        cr.set_line_width(1.2 + 0.5 * k)
        cr.set_source_rgba(1, 1, 1, (0.55 + 0.4 * k) * MOVING)
        cr.stroke()
    return texture(surf)


def _flakes():
    """A tile with snowflakes and small crosses in turn."""
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, TILE * 2, TILE * 2)
    surf.set_device_scale(2, 2)
    cr = cairo.Context(surf)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_source_rgba(1, 1, 1, 0.95 * MOVING)
    for i in range(FLAKES):
        for j in range(FLAKES):
            x, y = (i + 0.5) * TILE / FLAKES, (j + 0.5) * TILE / FLAKES
            r, arms = (4.4, 3) if (i + j) % 2 else (1.7, 2)
            for k in range(arms):
                a = math.pi * k / arms + (math.pi / 6 if arms == 3 else 0)
                cr.move_to(x - r * math.cos(a), y - r * math.sin(a))
                cr.line_to(x + r * math.cos(a), y + r * math.sin(a))
    cr.set_line_width(1.2)
    cr.stroke()
    return texture(surf)


EIGHTH, SEVEN = np.uint64(3), np.uint64(7)              # for Trail.fade
LOW5, LOW7, ONES = (np.uint64(b * 0x0101010101010101) for b in (0x1f, 0x7f, 1))
PIECE = 6144
_part, _some = np.empty(PIECE, np.uint64), np.empty(PIECE, np.uint64)
SLANT = 0.22            # of falling rain
TILE = 80               # px; rain and snow are laid out in tiles, each as strong as the forecast says there
FLAKES = 6              # snowflakes and crosses across a tile
# rain: from this much (mm/h, all there at the second value) these drops (how many, how long) fall this fast (px/s)
RAIN = ((.05, .4, 4, 9, 130), (1.0, 3.0, 5, 11, 170), (4.0, 9.0, 8, 13, 210))
SNOW = (.02, .15)       # cm/h
SNOWFALL = 8            # px/s


class WeatherLayer:
    def __init__(self, forecast):
        self.forecast = forecast        # wxgrid.Forecast
        self.kind = None                # None: off
        self.t = None                   # the time shown; None: now
        self.playing = False
        self.streaks = None
        self.trail = None               # the picture the streaks have left behind, see mark()
        self.colours = None             # a Picture of the colours,
        self.wet = self.white = None    # and how much rain and snow falls at each of its points
        self.flow = None                # or (direction right, direction down, speed) of the wind or waves there
        self.cost = 0.0                 # how long the last colours took (s), and when that was
        self.done_at = 0.0
        self.fallen = 0.0               # seconds of falling rain and snow
        self.tiles = None
        self.sheets = {}                # falling rain and snow laid out over the screen, by speed
        self.rng = np.random.default_rng()

    def shown_time(self):
        return self.t or time.time()

    def falling(self):
        return self.kind in ("rain", "snow")

    def draw(self, snap, v, w, h, rot=0, land=None):
        """Put the weather on a screen of w x h px that shows the map v turned by rot degrees.
        land: a Picture of the land part of the map, which covers the waves.
        Only whole pictures are placed here: masks and the like would make the graphics driver set up several
        buffers as big as the screen every time, which took more than all the rest."""
        if not self.kind:
            self.colours = self.wet = self.white = self.flow = None
            return
        self.work_out(v)
        flow = KINDS[self.kind][2]
        if self.colours:
            self.on_map(snap, v, w, h, rot, self.colours)
        if flow in SPACING and self.trail and self.trail.zoom == v.zoom:
            self.on_map(snap, v, w, h, rot, self.trail)
        if self.kind == "waves" and land:
            self.on_map(snap, v, w, h, rot, land)
        if self.falling() and self.colours:
            self.draw_falling(snap, v, w, h, rot)

    @staticmethod
    def on_map(snap, v, w, h, rot, pic):
        snap.save()
        if rot:
            snap.translate(point(w / 2, h / 2))
            snap.rotate(-rot)
            snap.translate(point(-v.w / 2, -v.h / 2))
        pic.place(snap, v)
        snap.restore()

    # ---------------- colours
    def work_out(self, v):
        """Make the colours for this place, time and kind, if the ones we have aren't those."""
        what = self.kind, self.shown_time() // 60, getattr(self.forecast, "areas", None)
        have = self.colours
        if have and have.what[:2] == what[:2] and have.what[2] is what[2]:
            if covers(have.view, v):
                return
            if have.view.zoom != v.zoom and time.monotonic() - self.done_at < 4 * self.cost:
                return              # being zoomed: stretch these for a moment
        t0 = time.monotonic()
        margin = 0 if self.playing else MARGIN
        cols, rows = int(v.w) // STEP + 2 + 2 * margin, int(v.h) // STEP + 2 + 2 * margin
        area = View(v.lat, v.lon, v.zoom, cols * STEP, rows * STEP)
        ox, oy = area.origin()
        lons = ((np.arange(cols) + 0.5) * STEP + ox) / v.size * 360 - 180
        lats = np.array([inv_merc_y(((y + 0.5) * STEP + oy) / v.size) for y in range(rows)])
        val = self.forecast.sample(self.kind, lats, lons, self.shown_time())
        self.colours = self.wet = self.white = self.flow = None
        if val is not None:
            top, table = TABLES[self.kind]
            known = np.isfinite(val)
            val = np.where(known, val, 0)
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, cols, rows)
            px = np.ndarray((rows, cols, 4), np.uint8, surf.get_data(), strides=(surf.get_stride(), 4, 1))
            px[:] = table[(np.sqrt(np.clip(val / top, 0, 1)) * 511).astype(np.int16)] * known[:, :, None]
            surf.mark_dirty()
            self.colours = Picture(surf, area, what)
            if KINDS[self.kind][2] in SPACING:
                way = self.forecast.flow(KINDS[self.kind][2], lats, lons, self.shown_time())
                if way is not None:
                    east, north = (np.nan_to_num(a) for a in way)
                    speed = np.hypot(east, north)
                    self.flow = east / np.maximum(speed, 0.1), -north / np.maximum(speed, 0.1), speed
            if self.kind in ("rain", "snow"):
                snow = val if self.kind == "snow" else self.forecast.sample("snow", lats, lons, self.shown_time())
                snow = np.zeros_like(val) if snow is None else np.nan_to_num(snow)
                self.wet, self.white = val - snow / SNOW_WATER if self.kind == "rain" else None, snow
        self.done_at = time.monotonic()
        self.cost = self.done_at - t0

    # ---------------- rain and snow
    def draw_falling(self, snap, v, w, h, rot):
        if self.tiles is None:
            self.tiles = [[_drops(n, ln, 10 * i + k) for k in range(4)] for i, (_a, _b, n, ln, _s) in enumerate(RAIN)]
            self.tiles.append([_flakes()])
        layers = [(self.white, *SNOW, SNOWFALL, 0, self.tiles[-1])]
        if self.wet is not None:
            layers += [(self.wet, a, b, speed, SLANT, t) for (a, b, _n, _ln, speed), t in zip(RAIN, self.tiles)]
        for amount, start, full, speed, slant, tiles in layers:
            if amount.max() <= start:
                continue
            down = self.fallen * speed
            step = math.floor(down / TILE)
            # laid out anew for every tile it has fallen, in between it only moves
            what = step, start, self.colours, v.ox, v.oy, v.zoom, w, h, rot
            sheet = self.sheets.get(speed)
            if not sheet or sheet[0] != what:
                left = -math.floor(-down * slant / TILE)
                x = (np.arange(w // TILE + 2) + 0.5) * TILE
                y = (np.arange(-1, h // TILE + 1) + 0.5) * TILE
                much = np.clip((self.amount(amount, v, *np.meshgrid(x - (TILE / 2 if slant else TILE), y + TILE / 2), w, h, rot) - start)
                               / (full - start), 0, 1)
                part = Gtk.Snapshot()
                for r, c in np.argwhere(much > 0.04).tolist():
                    part.push_opacity(float(much[r, c]))
                    part.append_texture(tiles[((r - step) * 7 + (c + left) * 3) % len(tiles)],
                                        rect(float(x[c]) - TILE / 2, float(y[r]) - TILE / 2, TILE, TILE))
                    part.pop()
                sheet = self.sheets[speed] = what, part.to_node(), left
            if sheet[1]:
                snap.save()
                snap.translate(point(-down * slant + (sheet[2] - 1) * TILE, down - step * TILE))
                snap.append_node(sheet[1])
                snap.restore()

    def amount(self, field, v, x, y, w, h, rot):
        """How much of a field worked out with the colours there is at these places on the screen."""
        if rot:
            a = math.radians(rot)
            dx, dy = x - w / 2, y - h / 2
            x, y = v.w / 2 + dx * math.cos(a) - dy * math.sin(a), v.h / 2 + dx * math.sin(a) + dy * math.cos(a)
        area = self.colours.view
        k = area.size / v.size
        i = np.clip((((y + v.oy) * k - area.oy) / STEP).astype(int), 0, field.shape[0] - 1)
        j = np.clip((((x + v.ox) * k - area.ox) / STEP).astype(int), 0, field.shape[1] - 1)
        return field[i, j]

    # ---------------- streaks of wind, crests of waves
    def move(self, v, dt):
        """Let everything move on for dt seconds. Streaks live in map coordinates, so they stay put when it's dragged."""
        self.fallen += dt
        what = KINDS[self.kind][2] if self.kind else None
        if what in SPACING:
            self.work_out(v)
        if what not in SPACING or not self.flow:
            self.streaks = self.trail = None
            return
        n = max(60, min(700, int(v.w * v.h / SPACING[what])))
        ox, oy = v.origin()
        s = self.streaks
        if s is None or s["n"] != n or s["zoom"] != v.zoom:
            at = np.stack([(self.rng.random(n) * v.w + ox) / v.size, (self.rng.random(n) * v.h + oy) / v.size])
            s = self.streaks = {"n": n, "zoom": v.zoom, "at": at, "left": self.rng.random(n) * 4}
            self.trail = None
        area = self.colours.view            # where they go, from the nearest point of the colours
        k = area.size
        j = np.clip(((s["at"][0] * k - area.ox) / STEP).astype(int), 0, self.flow[0].shape[1] - 1)
        i = np.clip(((s["at"][1] * k - area.oy) / STEP).astype(int), 0, self.flow[0].shape[0] - 1)
        right, down, speed = (a[i, j] for a in self.flow)
        way, there = np.stack([right, down]), speed > 0
        # px a second: easy to tell a breeze from a gale, without the gale being a blur
        before = s["at"]
        s["at"] = before + way * (8.5 if what == "wind" else 3) * np.sqrt(speed) * dt / v.size
        self.mark(v, what, before[:, there] * v.size, s["at"][:, there] * v.size, way[:, there], dt)
        s["left"] = s["left"] - dt
        x, y = s["at"][0] * v.size - ox, s["at"][1] * v.size - oy
        new = ~there | (s["left"] <= 0) | (x < -40) | (y < -40) | (x > v.w + 40) | (y > v.h + 40)
        m = int(new.sum())
        if m:
            s["at"][:, new] = np.stack([(self.rng.random(m) * v.w + ox) / v.size, (self.rng.random(m) * v.h + oy) / v.size])
            s["left"][new] = 2 + self.rng.random(m) * 3

    def mark(self, v, what, start, end, way, dt):
        """Add to the trail what moved from start to end (px on the map of the world), and let the rest of it fade.
        That is how Windy does it: a tenth of the work of drawing every streak anew."""
        w, h = int(v.w) + 2 * AROUND, int(v.h) + 2 * AROUND
        left, top = math.floor(v.ox) - AROUND, math.floor(v.oy) - AROUND
        t = self.trail
        if t is None or t.zoom != v.zoom or t.px.shape != (h + 1, w + 1):
            t = self.trail = Trail(v.zoom, left, top, w, h)
        t.move_to(left, top)
        t.fade(max(1, min(6, round(dt / 0.04))) * (1 if what == "wind" else 2))
        if what == "wind":
            n = int(min(40, np.abs(end - start).max(initial=0) * 1.2 + 2))
            part = np.linspace(0, 1, n)[:, None]
            x, y = (start[i] * (1 - part) + end[i] * part for i in (0, 1))
        else:                           # a short crest across the way the waves go
            along = np.linspace(-CREST, CREST, 2 * CREST + 1)[:, None]
            x, y = (np.concatenate([end[i] + side * along + way[i] * d for d in (-.6, .6)])
                    for i, side in ((0, -way[1]), (1, way[0])))
        t.dots(x - left, y - top)


class Trail:
    """A picture of soft white dots that fades; as much of the map as its zoom, corner and size say."""

    def __init__(self, zoom, left, top, w, h):
        self.zoom, self.left, self.top, self.w, self.h = zoom, left, top, w, h
        self.new_px()
        self.texture = None

    def new_px(self):
        # two equal bytes a dot: white, and as much of it as it covers; with room for dots on the edge
        n = (self.h + 1) * (self.w + 1)
        self.eight = np.zeros((n * 2 + 7) // 8, np.uint64)          # the same memory, eight bytes at a time
        self.px = self.eight.view(np.uint16)[:n].reshape(self.h + 1, self.w + 1)
        self.fades = 0

    def move_to(self, left, top):
        dx, dy = left - self.left, top - self.top
        if dx or dy:
            self.left, self.top = left, top
            old, (h, w) = self.px, self.px.shape
            self.new_px()
            if abs(dx) < w and abs(dy) < h:
                self.px[max(0, -dy):h - max(0, dy), max(0, -dx):w - max(0, dx)] = \
                    old[max(0, dy):h - max(0, -dy), max(0, dx):w - max(0, -dx)]

    def fade(self, times):
        """Take away an eighth, and now and then a little more so that nothing stays. Eight bytes at once: the bits
        that fall into the next byte are masked out, and no byte gets less than nothing. In pieces that stay in the
        processor's own memory: ten times faster than all at once."""
        for _ in range(times):
            self.fades += 1
            for a in range(0, len(self.eight), PIECE):
                x = self.eight[a:a + PIECE]
                part, some = _part[:len(x)], _some[:len(x)]
                np.right_shift(x, EIGHTH, out=part)
                np.bitwise_and(part, LOW5, out=part)
                if self.fades % 3 == 0:                 # one off every byte that isn't zero
                    np.bitwise_and(x, LOW7, out=some)
                    np.add(some, LOW7, out=some)
                    np.bitwise_or(some, x, out=some)
                    np.right_shift(some, SEVEN, out=some)
                    np.bitwise_and(some, ONES, out=some)
                    np.bitwise_or(part, some, out=part)     # (so where an eighth is even, that is one more)
                np.subtract(x, part, out=x)
        self.texture = None

    def dots(self, x, y):
        on = (x >= 0) & (y >= 0) & (x < self.w) & (y < self.h)
        x, y = x[on], y[on]
        left, top = x.astype(np.int32), y.astype(np.int32)
        fx, fy = x - left, y - top
        line = self.w + 1
        at, flat = top * line + left, self.px.ravel()
        for step, share in ((0, (1 - fx) * (1 - fy)), (1, fx * (1 - fy)), (line, (1 - fx) * fy), (line + 1, fx * fy)):
            np.maximum.at(flat, at + step, (242 * MOVING * np.minimum(1, 1.6 * share)).astype(np.uint16) * 257)

    def place(self, snap, v):
        if self.texture is None:
            self.texture = Gdk.MemoryTexture.new(self.w + 1, self.h + 1, Gdk.MemoryFormat.G8A8_PREMULTIPLIED,
                                                 GLib.Bytes.new(self.px.tobytes()), 2 * self.w + 2)
        snap.append_texture(self.texture, rect(self.left - v.ox, self.top - v.oy, self.w + 1, self.h + 1))


def draw_legend(cr, w, h, kind, knots=False):
    """A bar of the colours with their values under it."""
    _name, unit, _flow, stops = KINDS[kind]
    knots = knots and unit == "km/h"
    n = len(stops) - 1
    bar = h - 14
    grad = cairo.LinearGradient(0, 0, w, 0)
    for i, s in enumerate(stops):
        grad.add_color_stop_rgba(i / n, *(c / 255 for c in s[1:4]), max(s[4], 0.15) ** 0.5)
    cr.new_path()
    r = bar / 2
    cr.arc(r, r, r, math.pi / 2, 3 * math.pi / 2)
    cr.arc(w - r, r, r, -math.pi / 2, math.pi / 2)
    cr.close_path()
    cr.set_source(grad)
    cr.fill()
    cr.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    cr.set_font_size(12)
    cr.set_source_rgba(1, 1, 1, 0.75)
    for i, s in enumerate(stops):
        t = (f"{s[0] / 1.852:.0f}" if knots else f"{s[0]:g}") + (f" {'kn' if knots else unit}" if i == n else "")
        e = cr.text_extents(t)
        cr.move_to(min(max(i / n * w - e.width / 2, 0), w - e.width - 2), h - 1)
        cr.show_text(t)
