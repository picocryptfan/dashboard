"""On foot: the panel while a trail is followed, and the heights along the way at the bottom of the map."""
import math
import threading
import time

import cairo
from gi.repository import GLib, Gtk

import dem
import look
import radio
import units
import wxlayer
from icons import sym
from look import bold, write
from page_tracks import SpeedChart
from ui import L, hbox, vbox

PACE = 4.5              # km/h, until the tablet has seen how fast we go
CLIMB = 600             # metres of climbing that take as long as an hour (Naismith)


def way_time(left_km, climb_m, pace):
    """Hours still to go."""
    return left_km / max(0.5, pace) + (climb_m or 0) / CLIMB * min(1, PACE / max(PACE, pace))


def ahead(profile, km):
    """(metres up, metres down) from this point on."""
    up = down = 0.0
    last = None
    for d, e in zip(profile["d"], profile["e"]):
        if d >= km:
            if last is not None:
                up, down = up + max(0, e - last), down + max(0, last - e)
            last = e
    return up, down


def paint(cr, w, h, p, km=None):
    """The heights p along a way. km: how far along we are, None: not on it yet."""
    ink, ink2, course = look.rgb("ink"), look.rgb("ink2"), look.rgb("course")
    lo, hi = min(0, p["min"]) if p["min"] < 30 else math.floor(p["min"] / 10) * 10, max(p["max"], p["min"] + 20)
    left, base, top, whole = 46 if units.HEIGHT == "m" else 58, h - 20, 6, max(p["d"][-1], 1e-6)

    def X(d):
        return left + d / whole * (w - left - 6)

    def Y(e):
        return base - (e - lo) / (hi - lo) * (base - top)
    one = units.FOOT if units.HEIGHT == "ft" else 1            # the marks stand at whole hundreds of the unit that is shown
    step = one * next(s for s in (10, 20, 50, 100, 200, 500, 1000, 5000, 20000) if (hi - lo) / one / s <= 3.5)
    v = math.ceil(lo / step) * step
    while v <= hi:
        cr.set_source_rgba(*ink, 0.25)
        cr.rectangle(left, round(Y(v)), w - left - 6, 1)
        cr.fill()
        write(cr, units.height(v), left - 6, Y(v) + 5, ink2, 14, True, 1)
        v += step
    here = min(max(km or 0, 0), whole)
    for a, b, col in ((0, X(here) - left, ink2), (X(here) - left, w, course)):
        cr.save()
        cr.rectangle(left + a, 0, b - a, base + 1)
        cr.clip()
        cr.move_to(X(p["d"][0]), base)
        for d, e in zip(p["d"], p["e"]):
            cr.line_to(X(d), Y(e))
        cr.line_to(X(p["d"][-1]), base)
        cr.close_path()
        cr.set_source_rgba(*col, 0.22)
        cr.fill()
        for i, (d, e) in enumerate(zip(p["d"], p["e"])):
            (cr.line_to if i else cr.move_to)(X(d), Y(e))
        cr.set_source_rgb(*col)
        cr.set_line_width(2.5)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.stroke()
        cr.restore()
    e = next((e for d, e in zip(p["d"], p["e"]) if d >= here), p["e"][-1])
    if km is not None:
        cr.set_source_rgb(*ink)
        cr.rectangle(X(here) - 1, 0, 2, base)
        cr.arc(X(here), Y(e), 5, 0, 2 * math.pi)
        cr.fill()
    one = units.MILE / 1000 if units.FAR == "mi" else 1
    step = next(s for s in (0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 500, 2000) if whole / one / s <= 8)
    d = 0.0
    while d * one <= whole + 1e-9:
        last = (d + step) * one > whole
        write(cr, f"{d:g} {units.FAR}" if last else f"{d:g}", min(X(d * one), w - 24 if last else w), h - 4, ink2, 14)
        d = round(d + step, 3)

class Heights(Gtk.Box):
    """The heights along the trail: behind us grey, before us in the colour of the course."""

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, margin_start=14, margin_end=14, margin_top=6, margin_bottom=6)
        self.profile, self.km = None, 0.0
        self.words = L("", "num s", wrap=False)
        self.area = Gtk.DrawingArea(content_height=104, hexpand=True)
        self.area.set_draw_func(self.draw)
        self.append(hbox(L("Height along the way", "num s", wrap=False, hexpand=True), self.words, spacing=8))
        self.inside = self                              # what cm_show_ruler puts there
        self.append(self.area)

    def show(self, profile, km=None):
        """km: how far along we are; None: only a plan."""
        if profile is not self.profile or (km is None) != (self.km is None) or abs((km or 0) - (self.km or 0)) > 0.005:
            self.profile, self.km = profile, km
            up, down = ahead(profile, km or 0) if profile else (0, 0)
            self.words.set_text(f"{units.height(up)} up and {units.height(down)} down" + (" to go" if km is not None else ""))
            self.area.queue_draw()

    def draw(self, _area, cr, w, h):
        p = self.profile
        if not p:
            return
        paint(cr, w, h, p, self.km)


class Speeds(SpeedChart):
    """The speed along a track, every leg in the colour it has on the map."""
    SIDES = 46, 12

    def __init__(self, chosen):
        super().__init__(chosen)
        self.set_content_height(112)
        self.legs = []                                  # (points in it, colour)

    def draw(self, _area, cr, w, h):
        ink, ink2 = look.rgb("ink"), look.rgb("ink2")
        if len(self.km) < 2 or not self.km[-1]:
            return
        one = units.land(1)                             # everything below is in the unit that is shown
        whole = self.km[-1] * one
        left, base, top = self.SIDES[0], h - 20, 8
        X = lambda far: left + far / whole * (w - left - self.SIDES[1])                       # noqa: E731
        if self.speed:
            most = max(max(self.speed), 1) * one * 1.05
            Y = lambda v: base - v / most * (base - top)                                    # noqa: E731
            step = next(s for s in (1, 2, 5, 10, 20, 50, 100, 200, 500, 5000) if most / s <= 3.5)
            for v in range(0, int(most) + 1, step):
                cr.set_source_rgba(*ink, 0.25)
                cr.rectangle(left, round(Y(v)), w - left - self.SIDES[1], 1)
                cr.fill()
                write(cr, f"{v}", left - 8, Y(v) + 5, ink2, 14, True, 1)
            i = 0
            for n, col in self.legs or [(len(self.km), look.rgb("course"))]:
                part = range(i, min(i + n + 1, len(self.km)), max(1, len(self.km) // 1200))
                i += n
                if len(part) < 2:
                    continue
                cr.new_path()
                for k in part:
                    cr.line_to(X(self.km[k] * one), Y(self.speed[k] * one))
                line = cr.copy_path()
                cr.line_to(X(self.km[part[-1]] * one), base)
                cr.line_to(X(self.km[part[0]] * one), base)
                cr.close_path()
                cr.set_source_rgba(*col, 0.22)
                cr.fill()
                cr.append_path(line)
                cr.set_source_rgb(*col)
                cr.set_line_width(2.2)
                cr.set_line_join(cairo.LINE_JOIN_ROUND)
                cr.stroke()
        else:
            write(cr, "This track has no times, so no speeds", w / 2, h / 2, ink2, 16)
        step = next(s for s in (0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 5000) if whole / s <= 8)
        for i in range(int(whole / step + 1e-6) + 1):
            last = (i + 1) * step > whole
            write(cr, f"{i * step:g}" + (f" {units.FAR}" if last else ""), min(X(i * step), w - 26 if last else w), h - 4, ink2, 14)
        if self.at is not None:
            x = X(self.km[self.at] * one)
            cr.set_source_rgb(*ink)
            cr.rectangle(x - 1, 0, 2, base)
            cr.fill()
            if self.speed:
                cr.arc(x, Y(self.speed[self.at] * one), 6, 0, 2 * math.pi)
                cr.fill()


def paint_legend(cr, w, h, kind, knots):
    """The colours of the weather map, a block with its value for each step."""
    _name, unit, _flow, stops = wxlayer.KINDS[kind]
    knots = knots and unit == "km/h"
    unit = "kn" if knots else unit
    bold(cr, 14)
    room = cr.text_extents(unit).x_advance + 8
    each = (w - room) / len(stops)
    back = 0.96 if look.now == "day" else 0.1
    for i, s in enumerate(stops):
        a = max(s[4], 0.15) ** 0.5
        col = [c / 255 * a + back * (1 - a) for c in s[1:4]]
        cr.set_source_rgb(*col)
        cr.rectangle(round(i * each), 0, math.ceil(each), h)
        cr.fill()
        light = 0.3 * col[0] + 0.59 * col[1] + 0.11 * col[2] > 0.42
        write(cr, f"{s[0] / 1.852:.0f}" if knots else f"{s[0]:g}", (i + 0.5) * each, h / 2 + 5, (0.05, 0.08, 0.1) if light else (1, 1, 1), 14)
    write(cr, unit, w, h / 2 + 5, look.rgb("ink2"), 14, True, 1)


def paint_hours_ahead(cr, w, h, hours, now=None):
    """Hours and days under the slider of the weather map. It starts now."""
    now = now or time.time()
    ink, ink2 = look.rgb("ink"), look.rgb("ink2")
    left, right = 18, 18                                # half the slider's grip and the scale's own edge
    first, wide = math.ceil(now / 3600), (w - left - right) / hours      # px for an hour
    named = next((n for n in (6, 12) if n * wide >= 26), 24)            # so many hours between two words; with a week on a phone only the days
    for k in range(first, int(now / 3600 + hours) + 1):
        t = time.localtime(k * 3600)
        x = left + (k * 3600 - now) / 3600 / hours * (w - left - right)
        big = t.tm_hour % named == 0
        if not big and (wide < 4 and t.tm_hour % 6 or wide < 1.5):
            continue
        cr.set_source_rgba(*(ink if big else ink2), 1 if big else 0.6)
        cr.rectangle(round(x), 0, 1.5 if big else 1, 9 if big else 5)
        cr.fill()
        if big and x < w - 14 and (named < 24 or 24 * wide >= 34 or t.tm_yday % 2 == 0):        # every second day, where not all of them fit
            write(cr, time.strftime("%a", t) if t.tm_hour == 0 else f"{t.tm_hour:02d}", x, h - 2, ink if t.tm_hour == 0 else ink2, 14, t.tm_hour == 0)


class Walk(Gtk.Box):
    """How far, how long, how fast, how high, how much daylight, and whether we are still on the trail."""

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.pace, self.profile, self.trail = 0.0, None, None
        self.name, self.far, self.unit = L("", "name", wrap=False, ellipsize=3), L("", "big xl", wrap=False), L(units.FAR, "unit", wrap=False, valign=Gtk.Align.END, margin_bottom=12)
        self.when = L("", "num s", xalign=1, hexpand=True, valign=Gtk.Align.END, margin_bottom=10, justify=Gtk.Justification.RIGHT)
        self.append(vbox(self.name, hbox(self.far, self.unit, self.when, spacing=6), spacing=0, cls="course walk-head"))
        self.speed, self.height, self.speed_unit = L("", "guide-far", wrap=False), L("", "guide-far", wrap=False), L(units.speed_unit(), "unit", wrap=False, valign=Gtk.Align.END, margin_bottom=4)
        cells = Gtk.Box(homogeneous=True, css_classes=["cells"])
        cells.append(vbox(L("Speed", "lb"), hbox(self.speed, self.speed_unit, spacing=5), spacing=0))
        cells.append(vbox(L("Height", "lb"), hbox(self.height, L("m", "unit", wrap=False, valign=Gtk.Align.END, margin_bottom=4), spacing=5), spacing=0))
        self.append(cells)
        self.sun, self.sun_more = L("", "head", wrap=False), L("", "sm", wrap=False, ellipsize=3)
        self.on, self.on_more, self.on_pic = L("", "head", wrap=False), L("", "sm"), Gtk.Image(icon_name=sym("hiking"), pixel_size=28)
        self.append(self.line(Gtk.Image(icon_name=sym("sunny"), pixel_size=28), self.sun, self.sun_more))
        self.off = self.line(self.on_pic, self.on, self.on_more)
        self.append(self.off)

    @staticmethod
    def line(pic, title, sub):
        return hbox(pic, vbox(title, sub, spacing=0, hexpand=True, valign=Gtk.Align.CENTER), spacing=14, cls="walk-line")

    def begin(self, trail, ready):
        """A new trail: its heights are worked out beside, then ready()."""
        self.trail, self.profile = trail, None
        self.name.set_text(trail.name)
        if not dem.available():
            return

        def done(p):
            if self.trail is trail:
                self.profile = p
                ready()
            return False
        threading.Thread(target=lambda: GLib.idle_add(done, dem.profile(trail.pts)), daemon=True).start()

    def update(self, app, st):
        """st: what TrailFollow.update() returned last, or None without a position."""
        kmh = (app.speed or 0) * 3.6
        if kmh > 1.2:
            self.pace = kmh if not self.pace else self.pace + (kmh - self.pace) / 60         # over about a minute
        lost = app.gps_lost or not st
        km = self.trail.km - (st["left_km"] if st else self.trail.km)
        left = st["left_km"] if st else self.trail.km
        far = units.land(left)
        self.far.set_text(f"{far:.2f}" if far < 1 else f"{far:.1f}")
        self.unit.set_text(units.FAR)
        self.speed_unit.set_text(units.speed_unit())
        up = ahead(self.profile, km)[0] if self.profile else 0
        hours = way_time(left, up, self.pace or PACE)
        mins = round(hours * 60)
        self.when.set_text(f"{mins // 60} h {mins % 60:02d} min\nthere at {time.strftime('%H:%M', time.localtime(time.time() + hours * 3600))}" if mins >= 60 else
                           f"{mins} min\nthere at {time.strftime('%H:%M', time.localtime(time.time() + hours * 3600))}")
        v = units.land(kmh)
        self.speed.set_text("–" if lost else f"{v:.1f}" if kmh > 1 and v < 20 else f"{v:.0f}" if v >= 20 else "0")
        here = next((e for d, e in zip(self.profile["d"], self.profile["e"]) if d >= km), None) if self.profile and not lost and st["off_m"] < 100 else app.alt
        self.height.set_text(f"{here:,.0f}" if here is not None else "–")
        now = time.time()
        ev = radio.sun_events(*app.home())
        rise, sets = ev["sunrise"], ev["sunset"]
        if rise and sets and rise < now < sets:
            m = int((sets - now) / 60)
            late = now + hours * 3600 > sets
            self.sun.set_text(f"Sunset {time.strftime('%H:%M', time.localtime(sets))}")
            self.sun_more.set_text((f"{m // 60} h {m % 60:02d} min of daylight left" if m >= 60 else f"{m} min of daylight left") + (", you arrive after dark" if late else ""))
        elif rise:
            nxt = rise if now < rise else radio.sun_events(*app.home(), now + 86400)["sunrise"] or rise
            self.sun.set_text(f"Sunrise {time.strftime('%H:%M', time.localtime(nxt))}")
            self.sun_more.set_text("It is dark now")
        else:
            self.sun.set_text("The sun doesn't rise or set today")
            self.sun_more.set_text("")
        off = st["off_m"] if st else 0
        limit = 150 if kmh > 15 else 50             # as in page_map.tick_trail
        gone = not lost and off > limit
        self.on.set_text("No GPS position" if lost else f"{units.far(off)} off the trail" if gone else "End of the trail" if st["done"] else "On the trail")
        self.on_more.set_text("It goes on when the position is back" if lost else f"Go {st['brg']:03.0f}° to get back to it" if gone else f"You are told if you leave it by {units.height(limit, 10)}")
        (self.off.add_css_class if gone else self.off.remove_css_class)("off-trail")
        return km
