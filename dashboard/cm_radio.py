"""The receiver section: Listen, Scan, Frequencies, Identify, Decode, Satellites, Transmit, PortaPack.

page_sdr.py, sdr_ui.py, page_freqs.py and page_signals.py make the widgets and do the work; here each part
gets a page of its own that fits the screen, and what is only drawn differently is drawn anew.
"""
import math
import re
import time

import cairo
import numpy as np
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Graphene, Gsk, Gtk

import freqdb
import doppler
import look
import radios
import sdr_banks
import sdr_dsp
import sdr_jobs
import sigmarks
import store
import upright
from cm_map import Panel, css, follow, inset, kids, take
from cm_sigcard import SignalCard
from falling import Clock
from geo import compass_point
from icons import sym
from page_sdr import DECODER_APPS, JOBS, TX_PRESETS, PortaMirror, Waterfall
from sdr_ui import RANGE_PRESETS
from ui import L, button, channel_button, clear, dropdown, hbox, icon_button, keyboard_on_focus, steady, toggle_group, two_taps, vbox
from upright import Column, Columns, Flow, SideList, not_on_phones, not_on_tablets, see, widths

MODES = [("fm", "FM"), ("am", "AM"), ("wbfm", "WFM"), ("usb", "USB"), ("lsb", "LSB")]
SERVICES = (("Marine Ch ", "Marine", ""), ("Ch ", "Marine", ""), ("CB ", "CB", "CB "), ("FRS/GMRS ", "FRS, GMRS", "FRS "), ("NOAA WX", "Weather", "WX"), ("MURS ", "MURS", "MURS "))
TASKS = [  # job, name, what it does, needs a frequency
    ("aircraft", "Aircraft", "Positions from 1090 MHz, on the map", False), ("ships", "Ships", "AIS from channels 87B and 88B, on the map", False),
    ("aprs", "APRS", "Amateur positions and messages, 144.390 MHz", False), ("sensors", "Sensors", "Weather stations and tires, 433 and 315 MHz", False),
    ("acars", "ACARS", "Text messages of aircraft, 130 to 131.5 MHz", False), ("vdl2", "VDL2", "Data messages of aircraft, 136.9 MHz", False),
    ("sonde", "Weather balloon", "Vaisala RS41, 400 to 406 MHz, on the map", True), ("digital", "Digital voice", "DMR, P25, NXDN, D-STAR, YSF, not encrypted", True),
    ("rds", "FM with station name", "Broadcast radio, 88 to 108 MHz", True)]


def channel(name):
    """('16', 'Marine', '16') for 'Marine Ch 16': the number, the service, and both in short. Empty for what has no channel number."""
    for start, service, short in SERVICES:
        if name.startswith(start) and re.fullmatch(r"\d+[AB]?", name[len(start):]):
            n = name[len(start):].lstrip("0")
            return ("WX" + n if service == "Weather" else n), service, short + n
    return "", "", ""


def known(hz):
    """The entry of the frequency list at this frequency; one with a channel number first."""
    near = [e for e in freqdb.F if abs(e[2] * 1e6 - hz) <= 1500]
    return min(near, key=lambda e: (abs(e[2] * 1e6 - hz) > 100, not channel(e[1])[0], abs(e[2] * 1e6 - hz)), default=None)


def use(notes):
    return notes.replace("DISTRESS", "Distress").replace(" — ", ", ")


def mhz_text(hz):
    """156.800: always with at least three decimals."""
    s = f"{hz / 1e6:.6f}".rstrip("0")
    return s + "0" * (3 - len(s.split(".")[1]))


def mark_word(m):
    """What stands over a memory in the spectrum: its name if it is short, or else the frequency."""
    return m["name"] if len(m["name"]) <= 12 else mhz_text(m["hz"])


def block(title, *children, right=None, spacing=8, **kw):
    if isinstance(right, Gtk.Label) and not right.get_ellipsize():
        right.set_ellipsize(3)                  # as long as there is room it is whole; on a phone there isn't always
    head = hbox(L(title, "title", wrap=False, hexpand=True), *([right] if right else []), spacing=8)
    return vbox(head, *children, spacing=spacing, cls="block", **kw)


def sheet(*parts, **kw):
    """A page of its own, with the margins every page has."""
    return vbox(*parts, margin_start=20, margin_end=20, margin_top=12, margin_bottom=12, **kw)


def column(width, child):
    """Exactly this wide, however long the texts in it are."""
    return Column(width, child)


def fitted(child):
    """A list that scrolls by itself, so the page needn't."""
    return Gtk.ScrolledWindow(child=child, hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True, hexpand=True)


def slider(title, scale, beside=None):
    """Name and value above, the whole width for the finger."""
    take(scale)
    scale.set_draw_value(False)
    say = L("", "num s", wrap=False)

    def show(s):
        say.set_text(s.words(s.get_value()) if hasattr(s, "words") else f"{s.get_value():.0f}")
    scale.connect("value-changed", show)
    show(scale)
    return vbox(hbox(L(title, "lb", wrap=False, hexpand=True), *([beside] if beside else []), say, spacing=8), scale, spacing=0, hexpand=True)


def tick_row(word, switch):
    """A switch of a page_ file, with its name, in a row of 40."""
    return hbox(L(word, "body", wrap=False, hexpand=True, ellipsize=3), take(switch), spacing=8, cls="slim")


ANY = [(1e4, 6e9)]                      # what the receivers here can have between them


def understood(typed, ranges=None):
    """(Hz, whether that can be heard) of what was typed, or (0, False). With a point it is MHz. Without one it is MHz too if that can be heard, and otherwise kHz or
    Hz, if only one of them can: 7096 on a shortwave radio is 7.096."""
    try:
        n = float(typed)
    except ValueError:
        return 0, False

    def heard(hz):
        return any(lo <= hz <= hi for lo, hi in ranges or ANY)
    mhz = int(round(n * 1e6))
    if "." not in typed and not heard(mhz):
        fits = [hz for hz in (int(n * 1000), int(n)) if heard(hz)]
        if len(fits) == 1:
            return fits[0], True
    return mhz, mhz > 0 and heard(mhz)


class Keypad(Gtk.Popover):
    """Digits as large as a thumb: a frequency without the on-screen keyboard. go(Hz). ranges(): what the radio hears, [(lowest, highest)] in Hz, or None."""

    def __init__(self, word, go, ranges=lambda: None):
        super().__init__(css_classes=["keypad"])
        self.word, self.go, self.ranges, self.typed = word, go, ranges, ""
        self.shown, self.hint = L("", "big", wrap=False, xalign=1, hexpand=True), L("", "sm", wrap=False, ellipsize=3)
        grid = Gtk.Grid(column_spacing=8, row_spacing=8, column_homogeneous=True)
        for i, d in enumerate("789456123.0"):
            b = button(d, lambda d=d: self.press(d), "key digit")
            grid.attach(b, i % 3, i // 3, 1, 1)
        grid.attach(button("Delete", lambda: self.press(""), "key"), 2, 3, 1, 1)
        self.main = button(word, self.enter, "key main digit")
        self.main.get_child().set_ellipsize(3)
        self.unit = L("MHz", "unit", wrap=False, valign=Gtk.Align.END)
        self.set_child(vbox(hbox(self.shown, self.unit), self.hint, grid, self.main, spacing=8, width_request=300,
                            margin_top=8, margin_bottom=8, margin_start=8, margin_end=8))
        self.connect("show", lambda *_: self.begin())
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)       # a real keyboard types here too
        keys.connect("key-pressed", self.on_key)
        self.add_controller(keys)

    def on_key(self, _c, key, _code, mods):
        name = (Gdk.keyval_name(key) or "").removeprefix("KP_")
        d = {"period": ".", "comma": ".", "Decimal": ".", "Separator": ".", "BackSpace": ""}.get(name, name if name in tuple("0123456789") else None)
        if name in ("Return", "Enter"):
            if self.main.get_sensitive():
                self.enter()
            return True
        if d is None or mods & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        self.press(d)
        return True

    def begin(self):
        self.typed = ""
        self.show_typed()

    def press(self, d):
        new = self.typed + d if d else self.typed[:-1]
        if re.fullmatch(r"\d{0,10}|\d{0,4}\.\d{0,6}", new):
            self.typed = new
        self.show_typed()

    def hz(self):
        return understood(self.typed, self.ranges())[0]

    def show_typed(self):
        hz, heard = understood(self.typed, self.ranges())
        self.shown.set_text(self.typed or "0")
        self.unit.set_text("MHz" if not hz or "." in self.typed or hz >= float(self.typed) * 1e6 else "kHz" if hz >= float(self.typed) * 1000 else "Hz")
        e = known(hz) if hz and heard else None
        self.hint.set_text(e[1] if e else "Type it in MHz, for example 7.096" if not hz else "" if heard else "This is out of range. Is the point missing?" if "." not in self.typed
                           else "This is out of range")
        self.main.get_child().set_text(f"{self.word} {mhz_text(hz)}" if hz and heard else self.word)
        self.main.set_sensitive(hz > 0 and heard)

    def enter(self):
        self.popdown()
        self.go(self.hz())


class Head(Gtk.Box):
    """Channel number and frequency, always together. Touching the frequency opens the digits."""

    def __init__(self, entry, word, go, ranges=lambda: None):
        super().__init__(spacing=14, valign=Gtk.Align.CENTER)
        self.entry = entry
        self.no, self.service = L("", "big no", wrap=False, xalign=0.5), L("", "sm", wrap=False, xalign=0.5)
        self.box = vbox(self.no, self.service, spacing=0, cls="channel-box", valign=Gtk.Align.CENTER)
        self.mhz, self.what = L("", "big", wrap=False), L("", "lb", wrap=False, ellipsize=3)
        press = self.press = Gtk.MenuButton(css_classes=["freq-key"], tooltip_text="Type a frequency", popover=Keypad(word, go, ranges))
        press.set_child(hbox(self.mhz, L("MHz", "unit", wrap=False, valign=Gtk.Align.END, margin_bottom=6), spacing=6))
        self.append(self.box)
        self.append(vbox(press, self.what, spacing=0, valign=Gtk.Align.CENTER))
        entry.connect("changed", lambda *_: self.refresh())
        self.refresh()

    def refresh(self, name=None):
        try:
            hz = float(self.entry.get_text().replace(",", ".")) * 1e6
        except ValueError:
            hz = 0
        e = known(hz) if hz else None
        no, service, _ = channel(e[1]) if e else ("", "", "")
        self.box.set_visible(bool(no))
        self.no.set_text(no)
        (self.no.add_css_class if len(no) > 2 else self.no.remove_css_class)("tight")
        self.service.set_text(service)
        self.mhz.set_text(mhz_text(hz) if hz else "–––.–––")
        self.what.set_text(use(e[5]) if no else e[1] if e else name or ("Touch the number to type a frequency" if not hz else "Not in the frequency list"))


class Meter(Gtk.DrawingArea):
    """How loud it is: 30 blocks from -60 to 0 dB."""

    def __init__(self):
        super().__init__(content_height=26, hexpand=True)
        self.level = None
        self.set_draw_func(self.draw)

    def show(self, level):
        n = None if level is None else max(0, min(30, round((level + 60) / 2)))
        if n != self.level:
            self.level = n
            self.queue_draw()

    def draw(self, area, cr, w, h):
        step = w / 30
        for i in range(30):
            cr.set_source_rgba(*look.rgb("ink"), 1 if self.level and i < self.level else 0.22)
            cr.rectangle(i * step, 0, step - 3, h)
            cr.fill()


SPARE = 6               # rows of the past beyond those that are seen: some are still above the edge


def texture(data, w, h):
    return Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED, GLib.Bytes.new(bytes(data)), w * 4)


def curve(ys, w, h, thick, col, tint=0.16):
    """A line through ys (from the top, in pixels) over w columns, with a tint below it: a picture of h rows. In each column the line is one
    upright piece, so only its two ends have to be worked out."""
    a = np.arange(256)
    mix = np.dstack([(a * v).astype(np.uint8) for v in (col[2], col[1], col[0], 1)]).copy().view(np.uint32).reshape(256)
    at = np.linspace(0, w, len(ys))
    e = np.interp(np.arange(w + 1), at, ys)
    top, low, at = np.minimum(e[:-1], e[1:]), np.maximum(e[:-1], e[1:]), np.minimum(at.astype(np.intp), w - 1)
    np.minimum.at(top, at, ys)                  # a peak between two columns counts too
    np.maximum.at(low, at, ys)
    top, low = np.clip(top - thick / 2, 0, h), np.clip(low + thick / 2, 0, h)
    y0, y1, x = np.ceil(top).astype(np.intp), np.floor(low).astype(np.intp), np.arange(w)
    what = np.zeros((h + 1, w), np.uint8)       # 1 where the line begins and 1 where it ends: added up downwards, 0 is above it, 1 in it, 2 below
    what[y0, x] = 1
    what[y1, x] += 1
    for i in range(int(y0.min()) + 1, h):       # row by row: three times as fast as numpy's own way along this axis
        np.add(what[i], what[i - 1], out=what[i])
    out = np.array([0, mix[255], mix[int(tint * 255)]], np.uint32).take(what[:h], mode="clip")
    part = y0 - top                             # the ends lie between two pixels
    on = part > 0
    out[y0[on] - 1, x[on]] = mix[(part[on] * 255).astype(np.uint8)]
    part = low - y1
    on = part > 0
    out[y1[on], x[on]] = mix[((part[on] + tint * (1 - part[on])) * 255).astype(np.uint8)]
    return out


class Part:
    """PART rows of the past as a picture, the newest at the top; row number m always lies in the same line of it."""
    def __init__(self, k, n):
        self.k, self.img, self.tex = k, np.zeros((PART + 1, n, 4), np.uint8), None
        self.first = self.last = self.row = None        # numbers of the oldest and the newest row in it, and the newest itself


def rgba(c):
    return Gdk.RGBA(*c, 1.0)


PART = 64                       # rows of the past in one picture


class Falls(Waterfall):
    """The spectrum and its history in this layout's colours: dark on light by day, light on dark at night; channel numbers above."""

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.set_content_height(180)
        self.set_vexpand(True)
        self.marks = []                         # (Hz, short name)
        self.empty = ("Choose a range and start the spectrum.", "Touch a signal in it to hear it.")
        self.on_mark, self.touch = None, []     # what a touch on a question mark does; (x, y, mark) of those drawn
        self.luts = {}
        self.range_now, self.pic = None, None   # (when, floor, top), and the pictures of the past: only the newest one changes with a new row
        self.deep, self.clock = 200, Clock()    # so many rows are seen; when they came
        self.front, self.line, self.wake = None, None, 0        # the scale and the words; the spectrum's curve; the timer of the next step

    def levels(self, rows):
        """(floor, top) in dB: looked at once a second, and changed only when it would be seen."""
        now, was = time.monotonic(), self.range_now
        if was and was[3] == len(rows[-1]) and len(rows) > 8 and now - was[0] < 1:
            return was[1:3]
        recent = np.concatenate(rows[-60:])
        floor = float(np.percentile(recent, 20))
        top = max(float(np.percentile(recent, 99.8)) + 4, floor + 25)
        if was and was[3] == len(rows[-1]) and abs(floor - was[1]) < 1.5 and abs(top - was[2]) < 3:
            floor, top = was[1:3]
        self.range_now = now, floor, top, len(rows[-1])
        return floor, top

    def past(self, rows, count, floor, top):
        """The past as pictures of PART rows each, the oldest first. count: the number of the newest row."""
        def paint(row):
            t = np.clip((row - floor - 2) / (top - floor - 2), 0, 1) ** 0.85
            return self.table()[(t * 255).astype(np.uint8)]
        key = floor, top, look.now, len(rows[-1])
        if self.pic is None or self.pic[0] != key:
            self.pic = key, {}
        had, have, first = self.pic[1], {}, count - min(len(rows), self.deep + SPARE) + 1
        for k in range(first // PART, count // PART + 1):
            a, b = max(first, k * PART - 1), min(count, k * PART + PART - 1)    # with the newest row of the older picture: it lies under the seam
            p = had.get(k)
            if not p or p.first > a or p.last > b or count - p.last >= len(rows) or rows[p.last - count - 1] is not p.row:
                p = Part(k, len(rows[-1]))
                p.first = a
            for m in range(a if p.last is None else p.last + 1, b + 1):
                p.img[k * PART + PART - 1 - m] = paint(rows[m - count - 1])
                p.tex = None
            p.last, p.row = b, rows[b - count - 1]
            have[k] = p
        self.pic = key, have
        return [have[k] for k in sorted(have)]

    def came(self):
        self.clock.came()

    def queue_draw(self):
        """Something has changed. When it only moves on, Gtk's own is called: see glide()."""
        self.front = None
        super().queue_draw()

    def moved(self):
        """Only a new row: the scale and the words stay as they are."""
        Gtk.DrawingArea.queue_draw(self)

    def glide(self):
        self.wake = 0
        Gtk.DrawingArea.queue_draw(self)
        return False

    def do_snapshot(self, snap):
        """Three layers: the past, which the graphics chip moves down a pixel at a time; the curve, made anew with each row; the scale and the words, only when they change."""
        w, h, sharp = self.get_width(), self.get_height(), self.get_native().get_surface().get_scale()
        with self.lock:
            rows, count, lo, hi = list(self.rows), self.clock.count, self.lo, self.hi
        head, y1, y2 = (float(y) for y in self.parts(h))
        paper, _tray, none = self.colours()
        size = w, h, sharp, look.now

        def box(x, y, wide, high):
            return Graphene.Rect().init(x, y, wide, high)
        snap.append_color(rgba(paper), box(0, 0, w, y1 if rows else h))
        if rows:
            floor, top = self.levels(rows)
            key = *size, count, floor, top, id(rows[-1])
            if self.line is None or self.line[0] != key:
                sm = np.convolve(np.pad(rows[-1], 1, mode="edge"), np.ones(3) / 3, mode="valid")
                ys = (y1 - head - (np.clip(sm, floor - 5, top) - (floor - 5)) / (top - floor + 5) * (y1 - head - 4)) * sharp
                img = curve(ys, round(w * sharp), round((y1 - head) * sharp), 2 * sharp, look.rgb("info"))
                self.line = key, texture(img, img.shape[1], img.shape[0])
            snap.append_scaled_texture(self.line[1], Gsk.ScalingFilter.NEAREST, box(0, head, self.line[1].get_width() / sharp, self.line[1].get_height() / sharp))
            under = box(0, y2, w, h - y2)
            snap.append_color(rgba(none), under)
            snap.push_clip(under)
            high = (h - y2) * sharp / self.deep         # of a row, in pixels of the screen
            gone = math.floor(self.clock.at() * high + 1e-6)
            for p in self.past(rows, count, floor, top):
                if p.tex is None:
                    i = p.k * PART + PART - 1
                    img = p.img[i - p.last:i - p.first + 1]
                    p.tex = texture(img, img.shape[1], img.shape[0])
                exact = p.tex.get_width() == round(w * sharp)           # a point for every pixel stays sharp; anything else is smoothed
                snap.append_scaled_texture(p.tex, Gsk.ScalingFilter.NEAREST if exact else Gsk.ScalingFilter.LINEAR, box(0, y2 + (gone - p.last * high) / sharp, w, p.tex.get_height() * high / sharp))
            x = self.place(w)
            if x is not None:
                snap.append_color(rgba(look.rgb("ink")), box(x - 1, y2, 2, h - y2))
            snap.pop()
            wait = self.clock.wait(high)
            if wait is not None and not self.wake:
                self.wake = GLib.timeout_add(max(15, math.ceil(wait * 1000)), self.glide)
        key = *size, bool(rows), lo, hi, self.tuned, self.peak if not self.tuned else None, len(self.marks), [(m["hz"], m["width"]) for m in list(self.finder.marks)]
        if self.front is None or self.front[0] != key:
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, math.ceil(w * sharp), math.ceil(round(y2 + 40 if rows else h) * sharp))
            surf.set_device_scale(sharp, sharp)
            self.draw(self, cairo.Context(surf), w, h)
            surf.flush()
            self.front = key, texture(surf.get_data(), surf.get_width(), surf.get_height()), box(0, 0, surf.get_width() / sharp, surf.get_height() / sharp)
        snap.append_scaled_texture(self.front[1], Gsk.ScalingFilter.NEAREST, self.front[2])

    def parts(self, h):
        """(the top of the spectrum, its bottom, the top of the past)"""
        head, scale = 24, 24
        y1 = head + int((h - head - scale) * 0.36)
        return head, y1, y1 + scale

    def colours(self):
        """(the paper, the tray of the scale, where there is no past yet)"""
        return ((1, 1, 1), (0.85, 0.87, 0.88), (1, 1, 1)) if look.now == "day" else ((0.05, 0.08, 0.09), (0.1, 0.14, 0.155), (0.05, 0.08, 0.09))

    def place(self, w):
        """Where the tuned frequency is across, or None."""
        return (self.tuned - self.lo) / (self.hi - self.lo) * w if self.tuned and self.lo <= self.tuned <= self.hi else None

    def table(self):
        if look.now not in self.luts:
            stops = [(0, "#F4F6F6"), (0.35, "#CBDCE8"), (0.65, "#4C8DBE"), (1, "#062A4F")] if look.now == "day" else \
                [(0, "#0D1417"), (0.35, "#173447"), (0.65, "#3F88B8"), (1, "#E4F3FF")]
            lut, xs = np.zeros((256, 4), np.uint8), np.linspace(0, 1, 256)
            for c in range(3):
                lut[:, 2 - c] = np.interp(xs, [p for p, _ in stops], [int(col[1 + 2 * c:3 + 2 * c], 16) for _, col in stops])
            lut[:, 3] = 255
            self.luts[look.now] = lut
        return self.luts[look.now]

    def text(self, cr, t, x, y, col, size=15, box=None):
        cr.select_font_face("Barlow Semi Condensed", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(size)
        w = cr.text_extents(t).x_advance
        x = max(4, min(self.get_width() - w - 4, x - w / 2))
        if box:
            cr.set_source_rgb(*box)
            cr.rectangle(x - 7, y - 15, w + 14, 20)
            cr.fill()
        cr.set_source_rgb(*col)
        cr.move_to(x, y)
        cr.show_text(t)
        return x - 7, x + w + 7

    def draw(self, area, cr, w, h):
        """The scale and the words."""
        ink, ink2 = look.rgb("ink"), look.rgb("ink2")
        paper, tray, _none = self.colours()
        head, y1, y2 = self.parts(h)
        with self.lock:
            rows = list(self.rows)
        if not rows:
            for i, t in enumerate(self.empty):
                self.text(cr, t, w / 2, h / 2 - 8 + i * 26, ink2, 17)
            return
        floor, _top = self.levels(rows)
        span = self.hi - self.lo

        def at(hz):
            return (hz - self.lo) / span * w
        # the scale: round numbers
        step = 10 ** math.floor(math.log10(span / 1e6 / 4))
        step *= next(m for m in (1, 2, 5, 10) if span / 1e6 / (step * m) <= 9)
        dec = max(0, -math.floor(math.log10(step) + 1e-9))
        cr.set_source_rgb(*tray)
        cr.rectangle(0, y1, w, y2 - y1)
        cr.fill()
        f = math.ceil(self.lo / 1e6 / step) * step
        while f * 1e6 < self.hi:
            x = at(f * 1e6)
            cr.set_source_rgba(*ink, 0.25)
            cr.rectangle(round(x), head, 1, y1 - head)
            cr.fill()
            if 24 < x < w - 24:
                self.text(cr, f"{f:.{dec}f}", x, y1 + 18, ink)
            f += step
        # the channels that are known here, and the one being heard
        taken = [(-1e9, 0)]
        on = self.tuned if self.tuned and self.lo <= self.tuned <= self.hi else None
        if on:
            x = at(on)
            cr.set_source_rgb(*ink)
            cr.rectangle(x - 1, head, 2, y1 - head)
            cr.fill()
            word = next((s for hz, s in self.marks if abs(hz - on) < 1500), mhz_text(on))
            taken.append(self.text(cr, word, x, 17, paper, 15, ink))
        elif self.peak:
            pf, pv = self.peak
            taken.append(self.text(cr, f"{mhz_text(round(pf / 2500) * 2500)}, {pv - floor:.0f} dB over the noise", at(pf), 17, ink, 15, tray))
        for hz, s in self.marks:
            x = at(hz)
            if self.lo <= hz <= self.hi and all(x + 20 < a or x - 20 > b for a, b in taken):
                taken.append(self.text(cr, s, x, 17, ink, 15, tray))
        self.question_marks(cr, at, y2 + 20, paper, ink)

    def question_marks(self, cr, at, y, paper, ink):
        """By everything that stands out: a question mark, or the name it was saved under."""
        touch, taken = [], []
        for m in list(self.finder.marks):
            x = min(max(at(m["hz"]), 16), self.get_width() - 16)
            mine = sigmarks.named(m["hz"], m["width"])
            half = 14
            if mine:
                word = mine["name"] if len(mine["name"]) < 19 else mine["name"][:17] + "…"
                cr.select_font_face("Barlow Semi Condensed", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
                cr.set_font_size(15)
                half = cr.text_extents(word).x_advance / 2 + 7
            if any(x + half + 4 > a and x - half - 4 < b for a, b in taken):       # the stronger one has the place
                continue
            taken.append((x - half, x + half))
            touch.append((x, y, m))
            if mine:
                self.text(cr, word, x, y + 5, paper, 15, ink)
                continue
            cr.new_path()                       # else a line leads here from the last text
            cr.arc(x, y, 12, 0, 2 * math.pi)
            cr.set_source_rgb(*paper)
            cr.fill_preserve()
            cr.set_source_rgb(*ink)
            cr.set_line_width(1.6)
            cr.stroke()
            self.text(cr, "?", x, y + 6, ink, 17)
        self.touch = touch

    def on_click(self, g, n, x, y):
        near = [(math.hypot(x - a, y - b), i) for i, (a, b, _m) in enumerate(self.touch)]
        if near and min(near)[0] < 30 and self.on_mark:
            self.on_mark(self.touch[min(near)[1]][2])
            return
        super().on_click(g, n, x, y)


class WholeMirror(PortaMirror):
    """The PortaPack's screen at a whole multiple of the tablet's own pixels, so its letters stay sharp."""

    def geom(self):
        w, h = self.get_width(), self.get_height()
        sw, sh = self.dims
        native = self.get_native()
        real = native.get_surface().get_scale() if native and native.get_surface() else 1
        s = max(1, math.floor(min(w / sw, h / sh) * real)) / real
        return s, (w - sw * s) / 2, (h - sh * s) / 2


class Sky(Gtk.DrawingArea):
    """The way of a satellite over the sky: north at the top, the horizon outside, straight up in the middle."""

    def __init__(self):
        super().__init__(hexpand=True, vexpand=True, content_height=240)
        self.way, self.now = [], None
        self.set_draw_func(self.draw)

    def show(self, way, now):
        self.way, self.now = way, now
        self.queue_draw()

    def draw(self, area, cr, w, h):
        r = min(w, h) / 2 - 20
        cx, cy = w / 2, h / 2

        def at(az, el):
            d = r * (90 - max(0, el)) / 90
            return cx + d * math.sin(math.radians(az)), cy - d * math.cos(math.radians(az))
        ink, ink2, course = look.rgb("ink"), look.rgb("ink2"), look.rgb("course")
        for el in (0, 30, 60):
            cr.set_source_rgba(*ink, 0.7 if el == 0 else 0.25)
            cr.set_line_width(2 if el == 0 else 1)
            cr.arc(cx, cy, r * (90 - el) / 90, 0, 2 * math.pi)
            cr.stroke()
        cr.select_font_face("Barlow Semi Condensed", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(17)
        for az, t in ((0, "N"), (90, "E"), (180, "S"), (270, "W")):
            x, y = at(az, 0)
            cr.set_source_rgb(*ink2)
            e = cr.text_extents(t)
            cr.move_to(x + 12 * math.sin(math.radians(az)) - e.x_advance / 2, y - 12 * math.cos(math.radians(az)) + 6)
            cr.show_text(t)
        if not self.way:
            return
        cr.set_source_rgb(*course)
        cr.set_line_width(4)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        for i, p in enumerate(self.way):
            (cr.line_to if i else cr.move_to)(*at(*p))
        cr.stroke()
        (x0, y0), (x1, y1) = at(*self.way[-2]), at(*self.way[-1])       # an arrow where it sets
        a = math.atan2(y1 - y0, x1 - x0)
        cr.move_to(x1, y1)
        for s in (2.6, -2.6):
            cr.line_to(x1 + 15 * math.cos(a + s), y1 + 15 * math.sin(a + s))
        cr.close_path()
        cr.fill()
        if self.now:
            x, y = at(*self.now)
            cr.set_source_rgb(*ink)
            cr.arc(x, y, 8, 0, 2 * math.pi)
            cr.fill()


class Entry(GObject.Object):
    """One line of the frequency list."""

    def __init__(self, e, starred):
        super().__init__()
        self.e, self.starred = e, starred


class ChartRadio(SignalCard):
    cm_devs = frozenset()               # what is plugged in, as last seen
    SDR_PAGES, TX_PAGE, DECODE_PAGE, PORTAPACK_PAGE = ("sdr", "scan", "decode", "sats", "tx", "portapack", "radios"), "tx", "decode", "portapack"

    REWIND_KEY, REWIND_SUB = "key small", "sm"

    def rewind_shape(self, line, text, keys):
        """In one line, to stand below something."""
        text.set_size_request(250, -1)
        widths(line, -1, 230)
        for b in keys:
            b.set_valign(Gtk.Align.CENTER)
        return Flow(*keys[:4], line, text, keys[4], spacing=8, cls="console-bar")

    def make_waterfall(self):
        return Falls(self)

    def make_mirror(self):
        return WholeMirror(self)

    def build_sdr_page(self):
        first = super().build_sdr_page()        # makes all the parts; its own page isn't used, only kept until they are taken out
        self.cm_pass, self.cm_running, self.cm_editing = None, "off", False
        self.cm_follow, self.cm_follow_dev, self.cm_follow_tick = None, None, 0         # doppler.Follower while a radio follows a satellite, which radio, its timer
        self.cm_ends["sdr"] = self.cm_receivers()
        self.cm_pages.update(scan=self.scan_page(), decode=self.decode_page(), sats=self.sats_page(), tx=self.tx_page(), portapack=self.portapack_page(), radios=self.radios_page())
        for name in ("scan", "decode", "sats", "radios"):
            self.cm_ends[name] = self.cm_ends["sdr"]
        page = self.cm_radio_stack = Gtk.Stack(vexpand=True, hexpand=True, vhomogeneous=False, hhomogeneous=False)     # and a page for each radio of a connector: cm_connect.py
        page.add_named(self.listen_page(), "own")
        del first
        self.fill_bank_list()
        GLib.timeout_add(250, steady(self.cm_listen_tick))
        return page

    # ------------------------------------------------------------------ at the end of the tabs: which receiver, and what it does
    def cm_receivers(self):
        self.cm_rx_says = L("", "live", wrap=False, ellipsize=3, xalign=1, margin_end=16)
        self.cm_radio_names = hbox(spacing=10, margin_end=8, visible=False)
        return hbox(self.cm_rx_says, self.cm_radio_names, spacing=0)

    def show_sdr_page(self, devs, st, passes):
        super().show_sdr_page(devs, st, passes)
        names = [n for d, n in (("rtlsdr", "RTL-SDR"), ("hackrf", "HackRF"), ("malachite", "Malachite"), ("portapack", "PortaPack")) if d in devs]
        if not self.sdr_changing:
            self.cm_running = "off" if st[0] == "off" and not self.wf.proc else st[0]
        busy = self.cm_running != "off" or self.wf.proc
        if self.stack.get_visible_child_name() == "radios":
            self.ra_fill(devs)
        if devs != self.cm_devs:
            self.cm_devs = set(devs)
            self.cx_name_keys()
        self.cm_rx_says.set_text((" and ".join(names) + (" at work" if busy else " ready")) if names else "No receiver plugged in")
        css(self.cm_rx_says, "live" if names else "sm")
        for job, b in self.cm_tasks.items():
            on = job == self.cm_running
            (b.add_css_class if on else b.remove_css_class)("on")
            b.state.set_text("On" if on else "")
        return False

    # ------------------------------------------------------------------ Listen
    def listen_page(self):
        self.ls_freq.set_text(self.ls_freq.get_text() or "156.8000")
        self.cm_head = Head(take(self.ls_freq), "Listen", self.cm_listen_to)
        self.cm_meter, self.cm_heard = Meter(), L("", "num s", wrap=False, xalign=1, hexpand=True, ellipsize=3)
        meter = vbox(hbox(L("Sound", "lb", wrap=False), self.cm_heard), self.cm_meter, take(self.ls_lbl), spacing=6, width_request=190, valign=Gtk.Align.CENTER)
        css(self.ls_lbl, "sm")
        self.ls_lbl.set_wrap(False)
        self.ls_lbl.set_ellipsize(3)
        self.cm_play = button("Listen", self.cm_play_or_stop, "key main tall", "play_arrow-fill")
        css(take(self.ls_rec_btn), "key tall")
        keys = hbox(self.cm_play, self.ls_rec_btn, button("Save", self.on_ls_save, "key tall", "star"), spacing=8, valign=Gtk.Align.CENTER)
        head = Flow(self.cm_head, Gtk.Box(hexpand=True), meter, keys, spacing=14, cls="console-head")
        # the picture, and what it shows
        css(take(self.wf_range), "")
        self.cm_sweep = button("Start", lambda: self.on_wf_stop() if self.wf.proc else self.on_wf_start(), "key small", "play_arrow-fill")
        css(take(self.wf_lbl), "sm")
        self.wf_lbl.set_wrap(False)
        self.wf_lbl.set_ellipsize(3)
        self.wf_lbl.set_hexpand(True)
        bar = Flow(self.wf_range, self.cm_sweep, self.wf_lbl, button("Save signal", self.on_wf_save, "key small", "star"), spacing=8, cls="console-bar")
        # what one reaches for while listening
        self.cm_mode = toggle_group(MODES, "fm", self.cm_set_mode)
        self.ls_mod.connect("notify::selected", lambda *_: self.cm_mode.set_active_name(MODES[self.ls_mod.get_selected()][0]))
        self.cm_side_keys = {}
        for name, word, icon in (("filters", "Filters", "tune"), ("sound", "Sound", "volume_up")):
            b = icon_button(icon, cls="key", toggle=True, label=word)
            b.connect("clicked", lambda b, n=name: self.cm_beside(n if b.get_active() else "bank"))
            self.cm_side_keys[name] = b
        self.flt_nr.add_css_class("inline")
        sliders = Columns(slider("Squelch", self.flt_sq), slider("Noise reduction", self.flt_nr_amt, take(self.flt_nr)), spacing=20, homogeneous=True, hexpand=True, phone_only=True)
        controls = Flow(sliders, self.cm_mode, *self.cm_side_keys.values(), spacing=10, cls="console-keys")
        self.cm_mode.set_valign(Gtk.Align.CENTER)
        for b in self.cm_side_keys.values():
            b.set_valign(Gtk.Align.CENTER)
        self.cm_beside_stack = Gtk.Stack(width_request=341, hexpand=False, css_classes=["beside"])
        for name, p in (("bank", self.bank_panel()), ("filters", self.filter_panel()), ("sound", self.sound_panel()), ("signal", self.signal_panel())):
            self.cm_beside_stack.add_named(p, name)
        self.wf.on_mark = self.on_signal_mark
        left = vbox(head, take(self.wf), bar, self.rewind_row(), controls, spacing=0, hexpand=True)
        return Columns(left, self.cm_beside_stack, spacing=0)

    def cm_beside(self, name):
        self.cm_beside_stack.set_visible_child_name(name)
        if name != "bank":
            see(self.cm_beside_stack)
        for n, b in self.cm_side_keys.items():
            b.set_active(n == name)

    def cm_listen_to(self, hz):
        e = known(hz)
        self.sdr_listen(hz, e[6] if e and e[6] in sdr_banks.MODES else sdr_banks.guess_mode(hz))

    def cm_play_or_stop(self):
        if self.ls_on or self.cm_running == "listen":
            self.on_sdr_job("off")
        else:
            self.on_listen(None, None)

    def cm_set_mode(self, mode):
        """Another mode takes effect at once while something is heard."""
        i = [m for m, _ in MODES].index(mode)
        if i != self.ls_mod.get_selected():
            self.ls_mod.set_selected(i)
            if self.ls_on:
                self.on_listen(None, None)

    def cm_listen_tick(self):
        """Four times a second while the page is open: how loud, and which key says what."""
        if self.stack.get_visible_child_name() != "sdr" or self.cm_radio_stack.get_visible_child_name() != "own":
            return True
        on = self.ls_on
        a = (store.read_json(sdr_dsp.AUDIO_STATUS) or {}) if on else {}
        fresh = on and time.time() - a.get("ts", 0) < 1.5
        heard = fresh and a.get("open", True) and a["level_db"] > -60
        self.cm_meter.show(a["level_db"] if heard else None)
        self.cm_heard.set_text(f"{a['level_db']:.0f} dB" if heard else "Quiet" if fresh else "Tuning" if on or self.ls_lbl.get_text().startswith("Tuning") else "Off")
        self.cm_word(self.cm_play, "Stop" if on else "Listen", "stop-fill" if on else "play_arrow-fill")
        self.cm_word(self.cm_sweep, "Stop" if self.wf.proc else "Start", "stop-fill" if self.wf.proc else "play_arrow-fill")
        hz = self.ls_cur["hz"] if on and self.ls_cur else None
        if self.wf.tuned != hz and (hz or not self.wf.proc):
            self.wf.tuned = hz
            self.wf.queue_draw()
        for r in kids(self.bank_list):
            (r.add_css_class if hz and getattr(r, "hz", None) == hz else r.remove_css_class)("on")
        return True

    @staticmethod
    def cm_word(b, word, icon):
        """The word and the picture on a key, changed only when they differ."""
        if getattr(b, "word_now", None) != word:
            b.word_now = word
            pic, lbl = kids(b.get_child())
            pic.set_from_icon_name(sym(icon))
            lbl.set_text(word)

    # the memories beside it
    def bank_panel(self):
        css(take(self.bank_dd), "")
        css(take(self.bank_lbl), "sm")
        tools = Gtk.Grid(column_homogeneous=True, css_classes=["choice-grid"], visible=False)
        for i, (word, do) in enumerate((("New bank", self.on_bank_new), ("Rename", self.on_bank_rename), ("Delete bank", self.on_bank_delete),
                                        ("Import CSV", self.on_bank_import), ("Export CSV", self.on_bank_export))):
            b = button(word, do, "")
            b.set_size_request(-1, 46)
            tools.attach(b, i % 3, i // 3, 1, 1)
        self.cm_bank_tools = tools
        edit = self.cm_edit_key = Gtk.ToggleButton(label="Edit bank")

        def switch_editing(b):
            self.cm_editing = b.get_active()
            tools.set_visible(self.cm_editing)
            self.fill_bank_list()
        edit.connect("toggled", switch_editing)
        body = vbox(hbox(self.bank_dd, spacing=0, cls="bank-head"), tools, fitted(take(self.bank_list)), hbox(self.bank_lbl, margin_start=14, margin_top=4, margin_bottom=4), spacing=0)
        return Panel(None, body, (button("New memory", lambda: self.sdr_edit_memory(self.bank_sel, None), "", "add"), edit), width=341, scroll=False)

    def fill_bank_list(self):
        """Channel, frequency and use in one line each. A touch listens; while the bank is being edited, it opens the memory."""
        if not hasattr(self, "cm_editing"):
            return
        clear(self.bank_list)
        b = self.banks.get(self.bank_sel) if self.bank_sel else None
        mems = b["memories"] if b else []
        marks = []
        for i, m in enumerate(mems):
            no, service, short = channel(m["name"])
            e = known(m["hz"])
            marks.append((m["hz"], short or mark_word(m)))
            skip = m.get("skip") or self.banks.locked(m["hz"])
            word = use(m.get("notes") or (e[5] if no and e else m["name"]))
            line = hbox(L(short, "num", wrap=False, width_request=54), L(mhz_text(m["hz"]), "num", wrap=False, xalign=1, width_request=78),
                        L(("Skipped. " if skip else "") + word, "sm", wrap=False, ellipsize=3, hexpand=True), spacing=10)
            if self.cm_editing:
                line.append(Gtk.Image(icon_name=sym("edit")))
            r = Gtk.ListBoxRow(child=line, activatable=True, css_classes=["mem"])
            r.mem_index, r.hz = i, m["hz"]
            self.bank_list.append(r)
        if not mems:
            self.bank_list.append(Gtk.ListBoxRow(activatable=False, child=L("This bank is empty. Save puts what you hear into it.", "sm", margin_start=8)))
        self.wf.marks = marks
        self.wf.queue_draw()
        locked = len(self.banks.data["lockouts"])
        self.bank_lbl.set_text(f"{len(mems)} memories" + (f", {locked} skipped when scanning" if locked else ""))

    def on_bank_row(self, lb, row):
        if self.cm_editing and hasattr(row, "mem_index"):
            self.sdr_edit_memory(self.bank_sel, row.mem_index)
        else:
            super().on_bank_row(lb, row)

    def filter_panel(self):
        body = vbox(slider("Low cut", self.flt_hp), slider("High cut", self.flt_lp), slider("Notch", self.flt_notch_hz, take(self.flt_notch)),
                    tick_row("Find the whine by itself", self.flt_notch_auto), tick_row("Clicks, ignition noise", self.flt_nb), tick_row("Hum", self.flt_dc),
                    *(tick_row(word, s) for word, s in self.flt_opts), spacing=2, margin_start=16, margin_end=16, margin_top=6)
        self.flt_notch.add_css_class("inline")
        return Panel("Filters", body, (button("Learn noise", self.on_learn_noise, ""), button("Adapt", self.on_adaptive_noise, ""), button("Reset", self.on_filter_reset, "")),
                     lambda: self.cm_beside("bank"), 341)

    def sound_panel(self):
        apps = Gtk.Grid(column_homogeneous=True, column_spacing=8, row_spacing=8)
        for i, (word, cmd, why) in enumerate(DECODER_APPS):
            b = button(word, lambda c=cmd: self.on_decoder_app(c), "key")
            b.set_tooltip_text(why)
            apps.attach(b, i % 2, i // 2, 1, 1)
        return Panel("Sound", inset(L("Play it through", "lb"), take(self.audio_route), L("Decoder apps hear it when “Decoder apps” or “Both” is chosen here and “Monitor of SDR Audio” is "
                                                                                       "their sound input.", "sm"), apps,
                                    L("fldigi reads RTTY and more; QSSTV shows pictures; SatDump receives weather satellites. NAVTEX and weather fax: Weather, Coast radio.", "sm"), spacing=12),
                     close=lambda: self.cm_beside("bank"), width=341)

    # ------------------------------------------------------------------ Scan
    def scan_page(self):
        presets = dropdown(["Band"] + [p[0] for p in RANGE_PRESETS])
        presets.connect("notify::selected", lambda d, _p: d.get_selected() and self.on_range_preset(RANGE_PRESETS[d.get_selected() - 1]))
        for e in (self.scan_start, self.scan_stop):
            take(e)
            e.set_hexpand(False)
        band = Flow(presets, self.scan_start, L("to", "lb", wrap=False), self.scan_stop, L("MHz, every", "lb", wrap=False), take(self.scan_step), take(self.scan_mode), spacing=8)
        self.scan_stack.remove(self.scan_stack.get_child_by_name("range"))
        self.scan_stack.add_named(band, "range")
        self.scan_stack.set_visible_child_name(self.scan_cfg.get("kind", "bank"))
        self.scan_stack.set_hhomogeneous(False)
        kinds = toggle_group([("bank", "Bank"), ("range", "Band"), ("cat", "List")], self.scan_kind.get_active_name(), lambda k: k and self.scan_kind.set_active_name(k))
        kinds.set_valign(Gtk.Align.CENTER)
        top = Flow(L("Scan", "head", wrap=False), kinds, take(self.scan_stack), spacing=14)
        css(take(self.sc_status), "name")
        self.sc_status.set_wrap(False)
        self.sc_status.set_ellipsize(3)
        css(take(self.sc_sub), "sm")
        self.cm_scan_mhz = L("", "big", wrap=False)
        self.cm_scan_key = button("Scan", lambda: self.on_sdr_job("off") if sdr_jobs.current_job().startswith("scan") else self.on_scan2(), "key main tall", "play_arrow-fill")
        css(take(self.sc_hold_btn), "key tall")
        settings = self.cm_scan_settings = Gtk.ToggleButton(css_classes=["key", "tall"], label="Settings")
        keys = Flow(self.cm_scan_key, button("Skip", lambda: self.scan_cmd("skip"), "key tall"), self.sc_hold_btn, button("Lock out", self.on_scan_lock_current, "key tall"), settings,
                    spacing=8, valign=Gtk.Align.CENTER)
        now = Flow(self.cm_scan_mhz, vbox(self.sc_status, self.sc_sub, spacing=2, hexpand=True, valign=Gtk.Align.CENTER), keys, spacing=16, height_request=84)
        for w in (self.hits_list, self.rec_list, self.hits_lbl, self.rec_lbl, self.sc_lock_lbl):
            take(w)
        clear_hits = button("Clear", self.on_hits_clear, "key small")
        hits = block("Heard", fitted(self.hits_list), right=hbox(self.hits_lbl, clear_hits), vexpand=True)
        take(self.iq_secs)
        css(take(self.iq_btn), "key small")
        recs = block("Recordings", fitted(self.rec_list), Flow(L("Raw samples", "lb", wrap=False), self.iq_secs, self.iq_btn, button("Stop", self.on_iq_stop, "key small"),
                                                               Gtk.Box(hexpand=True), button("Folder", self.on_rec_folder, "key small")), right=self.rec_lbl, vexpand=True)
        css(self.sc_lock_lbl, "sm")
        params = block("Settings", slider("Squelch, above the noise", self.sc_sq), slider("Wait after a signal", self.sc_hang), slider("Stay at most", self.sc_dwell),
                       hbox(L("Priority channel", "lb", wrap=False), take(self.sc_prio)), slider("Look at it", self.sc_prio_every),
                       tick_row("Record everything that is heard", self.sc_rec),
                       hbox(self.sc_lock_lbl, button("Clear lockouts", self.on_clear_lockouts, "key small")), spacing=4)
        right = Gtk.Stack()
        right.add_named(recs, "recs")
        right.add_named(fitted(params), "params")
        settings.connect("toggled", lambda b: right.set_visible_child_name("params" if b.get_active() else "recs"))
        return sheet(top, now, self.rewind_row(), Columns(hits, right, spacing=32, homogeneous=True, vexpand=True), spacing=8)

    def _tick(self):
        super()._tick()
        on = sdr_jobs.current_job().startswith("scan")
        self.cm_word(self.cm_scan_key, "Stop" if on else "Scan", "stop-fill" if on else "play_arrow-fill")
        st = (self.read_scan_status() or {}) if on else {}
        self.cm_scan_mhz.set_text(mhz_text(st["hz"]) if st.get("hz") and st.get("state") == "receiving" else "–––.–––")
        if st.get("hz") and st.get("state") == "receiving":
            e = known(st["hz"])
            no, service, _ = channel(e[1]) if e else ("", "", "")
            self.sc_status.set_text((f"{service} {no}, " if no else "") + (st.get("name") or (e[1] if e else "") or "Not in the list") + f", {st.get('snr') or 0:.0f} dB")

    # ------------------------------------------------------------------ Decode
    def decode_page(self):
        self.cm_tasks = {}
        tasks = vbox(spacing=0, cls="tasks")
        for job, name, what, needs in TASKS:
            b = Gtk.Button()
            b.state = L("", "num s", wrap=False)
            b.set_child(hbox(vbox(L(name, "row-title", wrap=False), L(what, "sm", wrap=False, ellipsize=3), spacing=0, hexpand=True, valign=Gtk.Align.CENTER), b.state, spacing=8))
            b.connect("clicked", lambda _b, j=job, n=needs: self.cm_task(j, n))
            self.cm_tasks[job] = b
            tasks.append(b)
        take(self.dec_freq)
        self.dec_freq.set_placeholder_text("MHz")
        self.dec_freq.set_max_width_chars(9)
        left = block("Decoders", tasks, hbox(L("Frequency for the last three", "lb", wrap=False, hexpand=True), self.dec_freq, L("MHz", "unit", wrap=False)), spacing=4)
        middle = block("Messages", fitted(take(self.sdr_dec_list)), hexpand=True)
        right = block("Sensors heard", fitted(take(self.sens_list)))
        return sheet(Columns(column(392, left), middle, column(360, right), spacing=28, vexpand=True))

    def cm_task(self, job, needs):
        if self.cm_running == job:
            self.on_sdr_job("off")
        elif job in dict(JOBS):
            self.on_sdr_job(job)
        else:
            self.on_decoder(job, needs)

    # ------------------------------------------------------------------ Satellites
    def sats_page(self):
        take(self.sat_list)
        self.sat_list.connect("row-activated", lambda _l, r: hasattr(r, "found") and (self.cm_show_pass(r.found), see(self.cm_sky)))
        css(take(self.sat_lbl), "sm")
        left = block("Next 24 hours", fitted(self.sat_list), self.sat_lbl, hexpand=True)
        self.cm_sky, self.cm_sat_name = Sky(), L("", "name", wrap=False, ellipsize=3)
        self.cm_sat_facts = Gtk.Grid(column_spacing=18, row_spacing=3)
        self.cm_sat_listen = button("Listen", self.cm_sat_go, "key main", "play_arrow-fill")
        show = button("On the map", lambda: (self.set_layer("sats", True), self.go_page("map")), "key", "map")
        keys = hbox(self.cm_sat_listen, show, spacing=8, homogeneous=True)
        right = vbox(self.cm_sat_name, self.cm_sky, self.cm_sat_facts, keys, spacing=8, cls="block")
        return sheet(Columns(left, column(460, right), spacing=32, vexpand=True))

    def fill_sats(self, passes):
        if not self.me or not self.sattrack:
            self.sat_lbl.set_text("Waiting for a GPS position.")
            return
        what = [(s.meta[0], round(p["aos"] / 60)) for s, p in passes], int(time.time() // 30)
        if what == getattr(self, "_sat_key", None):
            return
        self._sat_key = what
        clear(self.sat_list)
        now = time.time()
        for found in passes:
            s, p = found
            name, _id, mhz, mode, _note, _action = s.meta
            live = p["aos"] <= now <= p["los"]
            mins = (p["aos"] - now) / 60
            soon = "now" if live else f"in {mins:.0f} min" if mins < 90 else ""
            r = Gtk.ListBoxRow(activatable=True, child=hbox(
                L(time.strftime("%H:%M", time.localtime(p["aos"])), "num", wrap=False, width_request=58),
                vbox(L(name, "row-title", wrap=False, ellipsize=3), L(f"{mhz:.3f} MHz, {mode}", "sm", wrap=False, ellipsize=3), spacing=0, hexpand=True),
                L(soon, "num s live" if live else "sm", wrap=False), L(f"{p['max_el']:.0f}°", "num", wrap=False, xalign=1, width_request=52), spacing=12))
            r.found = found
            self.sat_list.append(r)
        self.sat_lbl.set_text(f"The angle is the highest point: above 30° is a good pass. {self.sattrack.status[:1].upper()}{self.sattrack.status[1:]}.")
        same = next((f for f in passes if self.cm_pass and f[0].meta == self.cm_pass[0].meta and abs(f[1]["aos"] - self.cm_pass[1]["aos"]) < 300), passes[0] if passes else None)
        if same:
            self.cm_show_pass(same)

    def cm_show_pass(self, found):
        self.cm_pass = s, p = found
        name, _id, mhz, mode, note, action = s.meta
        live = p["aos"] <= time.time() <= p["los"]
        first, last = (mhz * 1e6 * s.shift(p[k], *self.me) for k in ("aos", "los"))
        shift = doppler.words(mhz * 1e6 * s.shift(time.time(), *self.me), mhz) + " now" if live else f"from {first / 1000:+.1f} to {last / 1000:+.1f} kHz".replace("-", "−")
        n, now = 40, time.time()
        way = [s.look(p["aos"] + (p["los"] - p["aos"]) * i / n, *self.me)[:2] for i in range(n + 1)]
        self.cm_sky.show(way, s.look(now, *self.me)[:2] if p["aos"] <= now <= p["los"] else None)
        self.cm_sat_name.set_text(name)
        clear(self.cm_sat_facts)

        def clock(t):
            return time.strftime("%H:%M", time.localtime(t))
        for i, (k, v) in enumerate((("Rises", f"{clock(p['aos'])}, {compass_point(p['aos_az'])}"), ("Highest", f"{clock(p['tca'])}, {p['max_el']:.0f}°"),
                                    ("Sets", f"{clock(p['los'])}, {compass_point(p['los_az'])}"), ("Lasts", f"{(p['los'] - p['aos']) / 60:.0f} minutes"),
                                    ("Listen on", f"{mhz:.3f} MHz, {mode}"), ("Doppler", shift), ("Note", note))):
            self.cm_sat_facts.attach(L(k, "lb", wrap=False, valign=Gtk.Align.START, width_request=70), 0, i, 1, 1)
            self.cm_sat_facts.attach(L(v, "body", hexpand=True, wrap=False, ellipsize=3, tooltip_text=v), 1, i, 1, 1)
        follows = self.cm_follow and self.cm_follow.name == name
        self.cm_word(self.cm_sat_listen, "SatDump" if not action and "SatDump" in note else "Stop following" if follows else "Listen", "stop-fill" if follows else "play_arrow-fill")
        self.cm_sat_listen.set_sensitive(bool(action) or "SatDump" in note)
        for r in kids(self.sat_list):
            (r.add_css_class if getattr(r, "found", None) is found else r.remove_css_class)("on")

    def cm_sat_go(self):
        s, p = self.cm_pass
        name, _id, mhz, _mode, _note, action = s.meta
        if not action:
            self.on_decoder_app("satdump-ui")
            return
        if self.cm_follow and self.cm_follow.name == name:
            self.cm_follow = None
            self.toast(f"{name} isn't followed any more. The radio stays where it is.")
            self.cm_show_pass(self.cm_pass)
            return
        hz = int(mhz * 1e6)
        soon = p["aos"] - doppler.EARLY < time.time() < p["los"]

        def go(dev):
            self.go_page("sdr")
            if not soon or not dev:
                self.on_listen(hz, action, dev)
                return
            f = doppler.Follower(name, lambda t: s.shift(t, *self.me), p["aos"], p["los"], hz, action, lambda to: self.cm_sat_tune(dev, to, action),
                                 5 if dev in radios.connected else 12, 4000 if dev in radios.SDR else None)
            self.cm_follow = None               # another satellite until now
            f.go(time.time())                   # the first time as any other channel: sound, page and all
            if dev not in radios.SDR:
                self.toast(f"The radio follows {name} until it sets. Turn its knob, and it stops." if action == "fm" else
                           f"The radio follows {name} until it sets. Turn its knob to a station, and that one is followed.")
            elif action != "fm":                # a receiver starts anew at each tuning: with SSB that would be all the time
                return
            self.cm_follow, self.cm_follow_dev = f, dev
            if not self.cm_follow_tick:
                self.cm_follow_tick = GLib.timeout_add(1000, steady(self.cm_sat_follow))
        if self.radio_ask("listen", hz, go):
            return
        go(self.radio_for("listen", hz))

    def cm_sat_tune(self, dev, hz, mode):
        """The first time like any channel that is tapped; from then on quietly."""
        if not self.cm_follow:
            self.on_listen(hz, mode, dev)
        elif dev == "rig":
            self.rig.set_freq(hz)
        elif dev in radios.connected:
            r = self.cx_radio(dev)
            if r:
                r.tune(hz)
        else:
            self.sdr_listen(hz, mode, dev=dev)

    def cm_sat_where(self, dev):
        """(where this radio is or None, whether it sends)"""
        if dev == "rig":
            return self.rig.freq, False         # it isn't tuned while it sends: Rig.tune looks itself
        if dev in radios.connected:
            r = self.cx_radio(dev)
            return (r.state.get("hz") or None, r.sending) if r else (None, False)
        c = self.ls_cur
        return (c["hz"] if c and c.get("dev") == dev and (self.ls_on or self.sdr_changing) else None), False

    def cm_sat_follow(self):
        f = self.cm_follow
        if not f or not self.me:
            self.cm_follow, self.cm_follow_tick = None, 0
            return False
        why = f.tick(time.time(), *self.cm_sat_where(self.cm_follow_dev))
        if why:
            self.cm_follow = None
            if self.cm_follow_dev not in radios.SDR or time.time() > f.sets:        # a receiver that was stopped by a tap needs no words
                self.toast(why)
        if self.cm_pass and self.stack.get_visible_child_name() == "sats":
            self.cm_show_pass(self.cm_pass)
        return True

    # ------------------------------------------------------------------ Transmit
    def tx_page(self):
        head = Head(take(self.tx_freq), "Set", lambda hz: self.tx_freq.set_text(mhz_text(hz)))
        presets = hbox(*(channel_button(w, f, lambda f=f: self.tx_freq.set_text(mhz_text(f)), "key two") for w, f in TX_PRESETS), spacing=8, valign=Gtk.Align.CENTER)
        css(take(self.tx_lbl), "name")
        for w in (self.tx_amp, self.tx_test_row, self.tx_cw, self.ptt_btn, self.tx_stop_btn):
            take(w)
        self.tx_gain.words = lambda v: f"{v:.0f} of 47"
        amp = button("Amplifier off", None, "key")
        two_taps(amp, "Again: on", lambda: self.tx_amp.set_active(True))
        off = button("Amplifier on: turn off", lambda: self.tx_amp.set_active(False), "key main")
        follow(self.tx_amp, "active", lambda on: (amp.set_visible(not on), off.set_visible(on)))
        power = block("Power", slider("Gain", self.tx_gain), hbox(amp, off))
        test = block("Test", L("Into a dummy load.", "sm"), self.tx_test_row)
        for b in kids(self.tx_test_row)[:2]:
            css(b, "key")
        test.remove(self.tx_test_row)
        test.append(Flow(*[take(b) or b for b in kids(self.tx_test_row)], spacing=8))
        morse = block("Morse", self.tx_cw, button("Send Morse", self.on_tx_cw, "key"))
        aprs = block("Position", L("One APRS packet with your callsign and where you are.", "sm"), button("Send position", self.on_tx_aprs, "key", "location_on"))
        css(self.ptt_btn, "talk")
        css(self.tx_stop_btn, "stop")
        widths(self.tx_stop_btn, 200, 120, 88)
        self.ptt_btn.set_hexpand(True)
        self.cm_tx_line = Gtk.Box(css_classes=["on-air"], visible=False)
        follow(self.tx_stop_btn, "sensitive", self.cm_tx_line.set_visible)
        page = sheet(Flow(head, Gtk.Box(hexpand=True), presets, spacing=16), self.tx_lbl, Columns(vbox(power, test, spacing=10), vbox(morse, aprs, spacing=10), spacing=32, homogeneous=True, vexpand=True),
                     L("Any frequency from 1 MHz to 6 GHz. Outside the amateur bands use a dummy load. The HackRF has strong harmonics: put a band-pass filter before any antenna.", "sm"),
                     hbox(self.ptt_btn, self.tx_stop_btn, spacing=12), spacing=5)
        page.set_vexpand(True)
        return vbox(self.cm_tx_line, page, spacing=0)

    # ------------------------------------------------------------------ PortaPack
    def portapack_page(self):
        for w in (self.pp_mirror, self.pp_keys, self.pp_apps, self.pp_text, self.pp_live_switch, self.pp_lbl):
            take(w)
        self.pp_mirror.set_hexpand(True)
        self.pp_mirror.set_vexpand(True)
        for b in kids(self.pp_keys):
            css(b, "key")
        self.pp_keys.set_column_spacing(8)
        self.pp_keys.set_row_spacing(8)
        side = vbox(block("Keys", self.pp_keys), block("Apps", hbox(self.pp_apps, button("Open", self.on_pp_app, "key"))), block("Text", self.pp_text),
                    Columns(button("Send GPS and time", self.on_pp_sync, "key", "satellite_alt"), button("HackRF mode", self.on_pp_hackrf, "key"), spacing=8, homogeneous=True, phone_only=True),
                    tick_row("Show its screen live", self.pp_live_switch), self.pp_lbl, spacing=10)
        css(self.pp_lbl, "sm")
        return Columns(self.pp_mirror, column(480, vbox(side, margin_start=20, margin_end=20, margin_top=8, margin_bottom=8)), spacing=0)

    # ------------------------------------------------------------------ Frequencies
    def build_freqs_page(self):
        self.freq_cat = self.state.get("freq_cat", "all")
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, homogeneous=True, css_classes=["side"], width_request=196)
        self.freq_tabs, first = {}, None
        for name, word in freqdb.CATS:
            b = Gtk.ToggleButton(active=name == self.freq_cat)
            b.set_child(L(word.replace(" & ", ", ").replace(" / ", ", "), wrap=False))
            if first:
                b.set_group(first)
            first = first or b
            b.connect("toggled", lambda b, n=name: b.get_active() and self.on_freq_cat(n))
            side.append(b)
            self.freq_tabs[name] = b
        self.freq_search = widths(keyboard_on_focus(Gtk.SearchEntry(placeholder_text="Channel, MHz or use"), self), 250, 120)
        self.freq_search.connect("search-changed", lambda *_: self.fill_freqs())
        add = self.freq_adder()
        css(add, "tab-key")
        self.cm_ends["freqs"] = hbox(self.freq_search, add, spacing=0)
        self.freq_note, self.freq_count = L("", "sm"), L("", "sm", wrap=False)
        self.cm_freqs = Gio.ListStore.new(Entry)
        self.cm_freq_sel = Gtk.SingleSelection(model=self.cm_freqs, autoselect=True)
        self.cm_freq_sel.connect("notify::selected-item", lambda *_: self.cm_show_freq())
        make = Gtk.SignalListItemFactory()
        make.connect("setup", self.cm_freq_setup)
        make.connect("bind", self.cm_freq_bind)
        table = self.cm_freq_table = Gtk.ListView(model=self.cm_freq_sel, factory=make, css_classes=["freq-table"], single_click_activate=False)
        head = hbox(widths(L("Channel", "lb", wrap=False), 150, 84), widths(L("MHz", "lb", wrap=False, xalign=1), 96, 80), not_on_phones(L("Mode", "lb", wrap=False, width_request=74, margin_start=16)),
                    not_on_tablets(Gtk.Box(width_request=12)), L("Use", "lb", wrap=False, hexpand=True), self.freq_count, spacing=0, height_request=32, margin_start=14, margin_end=14)
        middle = vbox(head, fitted(table), hbox(self.freq_note, margin_start=14, margin_end=14, margin_top=8, margin_bottom=8, height_request=52), spacing=0, hexpand=True, cls="middle")
        self.cm_freq_box = vbox(spacing=10, margin_start=20, margin_end=20, margin_top=12, margin_bottom=12)
        self.fill_freqs()
        return Columns(Columns(SideList(side), middle, spacing=0, phone_only=True, heights={1: 440}), Gtk.ScrolledWindow(child=self.cm_freq_box, hscrollbar_policy=Gtk.PolicyType.NEVER, width_request=372), spacing=0, heights={1: 330})

    @staticmethod
    def cm_freq_setup(_f, item):
        line = hbox(widths(L("", "num", wrap=False, ellipsize=3), 150, 84), widths(L("", "num", wrap=False, xalign=1), 96, 80),
                    not_on_phones(L("", "body", wrap=False, ellipsize=3, width_request=74, margin_start=16)), L("", "body", wrap=False, ellipsize=3, hexpand=True, margin_start=12 if upright.phone else 0), Gtk.Image(),
                    spacing=0, height_request=47, margin_start=14, margin_end=14)
        item.set_child(line)

    @staticmethod
    def cm_freq_bind(_f, item):
        _cats, ch, mhz, mode, _bw, notes, _action = item.get_item().e
        a, b, c, d, star = kids(item.get_child())
        a.set_text(channel(ch)[2] or ch)
        a.set_max_width_chars(14)
        b.set_text(mhz_text(mhz * 1e6))
        c.set_text(mode.split(" (")[0])
        c.set_max_width_chars(7)
        d.set_text(use(notes))
        star.set_from_icon_name(sym("star-fill") if item.get_item().starred else None)

    def fill_freqs(self):
        q, favs = self.freq_search.get_text(), self.settings.get("fav_freqs", [])
        stars = {(f["name"], round(f["mhz"], 6)) for f in favs}
        rows = freqdb.entries(self.freq_cat, q, favs)
        was = self.cm_freq_sel.get_selected_item()
        self.cm_freqs.splice(0, self.cm_freqs.get_n_items(), [Entry(e, (e[1], round(e[2], 6)) in stars) for e in rows])
        first = None if q else MAIN.get(self.freq_cat)
        again = next((i for i, e in enumerate(rows) if was and e[1:3] == was.e[1:3]), next((i for i, e in enumerate(rows) if e[2] == first), 0))
        self.cm_freq_sel.set_selected(again)
        GLib.idle_add(lambda: self.cm_freq_table.scroll_to(max(0, again - 1), Gtk.ListScrollFlags.NONE) and False if rows else False)
        self.freq_note.set_text(freqdb.CAT_NOTES.get(self.freq_cat, "").replace("Tap play to listen", "Listen plays it"))
        self.freq_count.set_text(f"{len(rows)} listed")
        self.cm_show_freq()

    def cm_show_freq(self):
        """Everything about the chosen one, large. A frequency that was typed and is in no list can be heard and looked up too."""
        clear(self.cm_freq_box)
        it = self.cm_freq_sel.get_selected_item()
        typed = None
        try:
            typed = float(self.freq_search.get_text().strip().replace(",", "."))
        except ValueError:
            pass
        if not it:
            if not typed or not 0.1 < typed < 6000:
                self.cm_freq_box.append(L("Nothing in the list matches. A frequency in MHz can be typed too.", "body"))
                return
            e = ("", f"{typed:.4f}", typed, sdr_banks.guess_mode(int(typed * 1e6)).upper(), "", "Not in the frequency list.", sdr_banks.guess_mode(int(typed * 1e6)))
        else:
            e = it.e
        cats, ch, mhz, mode, bw, notes, action = e
        no, service, _ = channel(ch)
        big = hbox(vbox(L(service or CATEGORY.get((cats.split() or [""])[0], ""), "lb", wrap=False), hbox(L(mhz_text(mhz * 1e6), "big", wrap=False), L("MHz", "unit", wrap=False, valign=Gtk.Align.END, margin_bottom=6), spacing=6),
                        spacing=0, valign=Gtk.Align.END), spacing=16)
        if no:
            big.prepend(L(no, "big xl", wrap=False))
        self.cm_freq_box.append(big)
        about = vbox(*([] if no or not it else [L(ch, "head")]), L(use(notes), "body"), spacing=4, cls="block")
        for k, v in (("Mode", f"{mode}, {bw}" if bw else mode),):
            about.append(hbox(L(k, "lb", wrap=False, width_request=70), L(v, "num s"), spacing=8, margin_top=4))
        self.cm_freq_box.append(about)
        tune = freqdb.dial(mhz, mode)
        starred = bool(it and it.starred)
        star = button("Saved" if starred else "Save", lambda: self.on_fav_toggle(e), "key", "star-fill" if starred else "star")
        words = {"job:ships": "Show ships", "job:aircraft": "Show aircraft", "job:aprs": "Receive APRS", "job:sensors": "Read sensors", "job:acars": "Decode", "job:vdl2": "Decode", "dec:sonde": "Decode"}
        go = button(words.get(action, "Listen"), lambda: self.on_freq_play(tune, action), "key main tall", "play_arrow-fill")
        go.set_sensitive(bool(action))
        go.set_hexpand(True)
        star.set_size_request(118, -1)
        self.cm_freq_box.append(hbox(go, star, spacing=8))
        more = []
        if action in sdr_banks.MODES:
            more.append(button("Add to bank", lambda: self.sdr_quick_save(int(round(tune * 1e6)), action, ch, notes), "key"))
        if "ham" in cats.split() and action and not action.startswith("job:") and mhz >= 1.8:
            more.append(button("Transmit", lambda: self.on_freq_tx(mhz), "key"))
        if more:
            self.cm_freq_box.append(hbox(*more, spacing=8, homogeneous=True))
        near = block("Licensed near you", spacing=0, visible=False, margin_top=6)
        self.cm_freq_box.append(near)

        def show(found):
            if near.get_parent() is self.cm_freq_box and found:
                near.set_visible(True)
                for f in found[:5]:
                    r = button("", lambda f=f: self.licence_on_map(f), "near-row")
                    r.set_child(hbox(L((f["props"].get("licensee") or f["name"]).strip(), "body", wrap=False, ellipsize=3, hexpand=True), L(f"{f['dist_km']:,.0f} km", "num s", wrap=False), spacing=8))
                    near.append(r)
            return False
        if 1 < mhz < 6000:
            def ask():
                if near.get_parent() is self.cm_freq_box:          # still the chosen one
                    self.licences(mhz, show)
                return False
            GLib.timeout_add(350, ask)

    # ------------------------------------------------------------------ Identify
    def on_nav(self, name):
        super().on_nav(name)
        if name == "signals" and not self.sig_list.get_first_child():
            self.sig_search()

    def build_signal_page(self):
        first = super().build_signal_page()
        for w in (self.sig_said, self.sig_rx, self.sig_mic, self.sig_file, self.sig_entry, self.sig_cat, self.sig_head, self.sig_list, self.sig_name, self.sig_forget, self.sig_play, self.sig_ask,
                  self.sig_pic, self.sig_mine_box, self.sig_facts, self.sig_text):
            take(w)
        del first
        css(self.sig_rx, "key main")
        for b in (self.sig_mic, self.sig_file, self.sig_ask, self.sig_forget):
            css(b, "key")
        css(self.sig_play, "key main")
        for b in (self.sig_ask, self.sig_play, self.sig_forget):      # until a signal is chosen
            b.set_visible(False)
        css(self.sig_head, "sm")
        css(self.sig_name, "name")
        head = Flow(self.sig_said, self.sig_rx, self.sig_mic, self.sig_file, spacing=8)
        left = vbox(hbox(self.sig_entry, self.sig_cat, spacing=8), self.sig_head, fitted(self.sig_list), spacing=6, cls="block")
        flat = Adw.Clamp(orientation=Gtk.Orientation.VERTICAL, unit=Adw.LengthUnit.PX, maximum_size=190, tightening_threshold=190, child=self.sig_pic, hexpand=True)       # or a tall picture leaves no room for the words
        pics = hbox(vbox(L("In the library", "lb"), flat, spacing=4, hexpand=True), self.sig_mine_box, spacing=14, valign=Gtk.Align.START)
        right = vbox(Flow(self.sig_name, self.sig_forget, self.sig_ask, self.sig_play, spacing=8), pics,
                     fitted(vbox(self.sig_facts, self.sig_text, L("Signal Identification Wiki (sigidwiki.com), packed by the Artemis project", "sm"), spacing=10)), spacing=8, cls="block", hexpand=True)
        right.set_visible(False)                # until a signal is chosen: opening one shows its Play key
        self.sig_play.connect("notify::visible", lambda w, _p: right.set_visible(w.get_visible()))
        return sheet(head, Columns(column(470, left), right, spacing=28, vexpand=True), spacing=10)


CATEGORY = dict(freqdb.CATS)
MAIN = {"marine": 156.8, "emergency": 156.8, "air": 121.5, "ham": 146.52, "personal": 27.185}       # MHz: what a list opens at
