"""The second layout's panel while steering by legs: on the water, or on foot in a straight line."""
import math
import time

from gi.repository import Gtk

import hazards
import look
import marine
from ui import L, hbox, vbox

NM = marine.NM


def cell(title, big="num l", unit=True, cls="cell-in"):
    """A small title over a number -> (the cell, its number, its unit)."""
    n, u = L("–", big, wrap=False, valign=Gtk.Align.BASELINE), L("", "unit", wrap=False, valign=Gtk.Align.BASELINE)
    t = L(title, "lb", wrap=False)
    c = vbox(t, hbox(n, u, spacing=5), spacing=1, cls=cls, hexpand=True)
    c.title = t
    u.set_visible(unit)
    return c, n, u


def short(s):
    """11 h 40, 25 min"""
    m = max(0, round(s / 60))
    return f"{m // 60} h {m % 60:02d}" if m >= 60 else f"{m} min"


class Times(Gtk.Box):
    """Three times side by side, each with a few small words below."""

    def __init__(self, *titles):
        super().__init__(homogeneous=True, css_classes=["cells"])
        self.cells = []
        for t in titles:
            n, more = L("–", "num l", wrap=False), L("", "sm", wrap=False, ellipsize=3)
            self.append(vbox(L(t, "lb", wrap=False), n, more, spacing=1))
            self.cells.append((n, more))

    def show(self, *facts):
        for (n, more), (a, b) in zip(self.cells, facts):
            n.set_text(a)
            more.set_text(b)


class Arrivals(Gtk.Button):
    """The stops of a trip and where it ends, each on one line: when we are there, and how far it is."""
    MOST, HIGH = 5, 33

    def __init__(self, tap):
        self.box = vbox(spacing=0)
        super().__init__(child=self.box, css_classes=["arrivals"], visible=False)
        self.connect("clicked", lambda *_: tap())
        self.lines = []
        for _ in range(self.MOST):
            n, name, far, at = L("", "arr-n", wrap=False), L("", "arr-name", wrap=False, ellipsize=3, hexpand=True), L("", "arr-far", wrap=False), L("", "arr-at", wrap=False)
            line = hbox(n, name, far, at, spacing=8, height_request=self.HIGH)
            self.lines.append((line, n, name, far, at))
            self.box.append(line)

    @staticmethod
    def fitted(rows, room):
        """What fits: the next ones and the end of the trip, and between them how many more there are. [(number, name, far, at)]"""
        rows = [(str(i + 1), *r) for i, r in enumerate(rows)]
        if len(rows) <= room:
            return rows
        if room < 3:
            return rows[:max(1, room)]
        return [*rows[:room - 2], ("", f"{len(rows) - room + 1} more stops", "", ""), rows[-1]]

    def show(self, rows, room):
        """rows: [(name, far, at)]"""
        rows = self.fitted(rows, min(room, self.MOST))
        self.set_visible(bool(rows))
        for i, (line, *labels) in enumerate(self.lines):
            line.set_visible(i < len(rows))
            if i < len(rows):
                for w, text in zip(labels, rows[i]):
                    if w.get_text() != text:
                        w.set_text(text)


class OffLine(Gtk.DrawingArea):
    """How far off the line, seen from above: the line in the middle, the boat where it is."""

    def __init__(self):
        super().__init__(content_height=54, hexpand=True)
        self.x, self.full, self.boat = 0.0, 0.1, True
        self.set_draw_func(self.draw)

    def show(self, x, boat):
        """x: in the unit of the panel, + right of the line."""
        full = next((f for f in (0.1, 0.5, 2, 10) if abs(x) <= f), 50)
        if (round(x, 3), full, boat) != (round(self.x, 3), self.full, self.boat):
            self.x, self.full, self.boat = x, full, boat
            self.queue_draw()

    def draw(self, _a, cr, w, h):
        mid, half, y = w / 2, w / 2 - 28, 18
        cr.set_source_rgb(*look.rgb("ink2"))
        cr.set_line_width(1.5)
        cr.select_font_face("Barlow Semi Condensed")
        cr.set_font_size(14)
        for i in range(-4, 5):
            if i:
                x = mid + half * i / 4
                cr.move_to(x, y - 9)
                cr.line_to(x, y + 9)
                cr.stroke()
            if i in (-4, -2, 2, 4):
                word = f"{self.full * abs(i) / 4:g}"
                cr.move_to(mid + half * i / 4 - cr.text_extents(word).x_advance / 2, h - 5)
                cr.show_text(word)
        cr.set_source_rgb(*look.rgb("course"))
        cr.rectangle(mid - 2, y - 15, 4, 30)
        cr.fill()
        x = mid + half * max(-1.05, min(1.05, self.x / self.full))
        cr.set_source_rgb(*look.rgb("ink"))
        cr.move_to(x, y - 14)                       # a hull, bow up
        cr.curve_to(x + 7, y - 6, x + 7, y, x + 5, y + 13)
        cr.line_to(x - 5, y + 13)
        cr.curve_to(x - 7, y, x - 7, y - 6, x, y - 14)
        cr.fill()
        gap = mid - x
        if abs(gap) > 30:                           # which way back
            s = math.copysign(1, gap)
            a, b = x + s * 12, x + s * 24
            cr.set_line_width(2)
            cr.move_to(a, y)
            cr.line_to(b, y)
            cr.move_to(b - s * 5, y - 5)
            cr.line_to(b, y)
            cr.line_to(b - s * 5, y + 5)
            cr.stroke()


class Sail(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        speed, self.sog, self.sog_u = cell("Speed over ground", "big")
        course, self.cog, _ = cell("Course over ground", "big", unit=False)
        self.mag = L("", "sm", wrap=False)
        course.append(self.mag)
        course.add_css_class("next")
        self.append(hbox(speed, course, spacing=0, homogeneous=True, cls="row"))
        steer, self.brg, _ = cell("", "big", unit=False)
        far, self.dist, self.dist_u = cell("Distance", "big")
        for w in (far.title, far):
            w.set_halign(Gtk.Align.END)
        self.point = steer.title
        self.append(hbox(steer, far, spacing=0, cls="course steer"))
        self.off = L("", "num s", wrap=False, hexpand=True, xalign=1)
        self.line = OffLine()
        self.append(vbox(hbox(L("Off the line", "lb", wrap=False), self.off, spacing=8), self.line, spacing=4, cls="row cell-in"))
        self.times = Times("At this point", "At the end", "Whole trip")
        self.append(self.times)
        self.rows, self.told = {}, 0
        for k in ("Tide", "Wind", "Ship"):
            num, head, more = L("", "num", wrap=False), L("", "num s", wrap=False, ellipsize=3), L("", "sm", wrap=False, ellipsize=3)
            num.set_size_request(88, -1)
            word = L(k, "sm", wrap=False)
            word.set_size_request(42, -1)
            r = hbox(word, num, vbox(head, more, spacing=0, hexpand=True, valign=Gtk.Align.CENTER), spacing=8, cls="row sail-row", visible=False)
            self.rows[k] = (r, num, head, more)
            self.append(r)

    def tell(self, k, facts):
        r, *labels = self.rows[k]
        r.set_visible(bool(facts))
        for lbl, text in zip(labels, facts or ()):
            lbl.set_text(text)

    def update(self, app):
        r, me = app.route, app.me
        if not (r and me and r.get("legs")):
            return
        boat = bool(r.get("marine"))
        one, unit = (NM, "nm") if boat else (1.0, "km")
        fast = (app.speed or 0) * (1.943844 if boat else 3.6)
        i, brg, dkm, rest = marine.progress(r, me)
        cog = app.course if app.course is not None and fast >= 0.5 else None
        num = lambda d: f"{d:.2f}" if d < 10 else f"{d:.1f}" if d < 100 else f"{d:.0f}"         # noqa: E731
        self.sog.set_text(f"{fast if fast >= 0.5 else 0:.1f}")
        self.sog_u.set_text("kn" if boat else "km/h")
        self.cog.set_text("–" if cog is None else f"{cog:03.0f}°")
        self.mag.set_text("" if cog is None else f"{(cog - app.declination()) % 360:03.0f}° magnetic")
        n = len(r["legs"])
        self.point.set_text(f"To point {i + 1} of {n}, steer" if n > 1 else "Steer")
        self.brg.set_text(f"{brg:03.0f}°")
        self.dist.set_text(num(dkm / one))
        self.dist_u.set_text(unit)
        x = marine.xte(me, r["legs"][i])
        side, back = (("port", "starboard") if x < 0 else ("starboard", "port")) if boat else ("left", "right") if x < 0 else ("right", "left")
        m = abs(x) * 1000
        self.off.set_text("On the line" if m < 8 else f"{m:.0f} m to {side}, steer {back}" if m < 1000 else f"{num(abs(x) / one)} {unit} to {side}, steer {back}")
        self.line.show(x / one, boat)
        t = app.trip_now
        if t:
            to = t["left_s"] * dkm / rest if rest else 0        # at the speed of the last minutes, not of this second
            now = time.time()
            self.times.show((time.strftime("%H:%M", time.localtime(now + to)), f"in {short(to)}"),
                            (time.strftime("%H:%M", time.localtime(now + t["left_s"])), f"{short(t['left_s'])} left"),
                            (short(t["whole_s"]), f"{num(rest / one)} {unit} left"))
        if time.monotonic() - self.told > 10 or not self.told:
            self.told = time.monotonic()
            self.tell("Tide", self.tide(app, me) if boat else None)
            self.tell("Wind", self.wind(app, boat))
            self.tell("Ship", self.ship(app, me, fast, cog) if boat else None)

    @staticmethod
    def tide(app, me):
        t = app.tides.summary(*me)
        if not t or t[1] > 60:
            return None
        now, ev = time.time(), [(e[0].timestamp(), e[1], e[2]) for e in t[2]]
        high = hazards.tide_at([e[:2] for e in ev], now)
        nxt = next((e for e in ev if e[0] > now), None)
        if high is None or not nxt:
            return None
        return (f"{high:.1f} m", "Rising" if nxt[2] == "High" else "Falling",
                f"{nxt[2].lower()} {nxt[1]:.1f} m at {time.strftime('%H:%M', time.localtime(nxt[0]))}, {t[0]['name']}")

    @staticmethod
    def wind(app, boat):
        n = (app.weather.data.get("city") or {}).get("now") or {}
        try:
            k = 1 / 1.852 if boat else 1
            wind, gust = float(n["wind"]) * k, float(n.get("gust") or 0) * k
        except (KeyError, TypeError, ValueError):
            return None
        if app.weather.age_h() >= 3:
            return None
        unit = "kn" if boat else "km/h"
        return f"{wind:.0f} {unit}", f"From {n['dir']}" if n.get("dir") else "", f"gusts to {gust:.0f} {unit}" if gust > wind else "no gusts reported"

    @staticmethod
    def ship(app, me, fast, cog):
        """The one that comes closest within the hour; otherwise the nearest."""
        if not app.layers.get("ships"):
            return None
        with app.ships.lock:
            ships = [dict(s) for s in app.ships.ships.values() if "lat" in s and time.time() - s.get("ts", 0) < marine.AIS_OLD_S]
        best = None
        for s in ships:
            d = math.hypot((s["lon"] - me[1]) * math.cos(math.radians(me[0])), s["lat"] - me[0]) * 60
            c = marine.cpa(me, fast, cog or 0, s) if d < 30 else None
            meets = bool(c and c[0] < 2 and 0 <= c[1] <= 60)
            if d < 30 and (best is None or (not meets, c[1] if meets else d) < best[0]):
                best = (not meets, c[1] if meets else d), d, s, c if meets else None
        if not best:
            return None
        _, d, s, c = best
        return f"{d:.1f} nm", s.get("name") or f"MMSI {s['id']}", f"passes {c[0]:.1f} nm off in {c[1]:.0f} min" if c else "not coming closer"
