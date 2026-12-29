"""Measuring on the map over any number of points.

A cross stays in the middle of the free part of the map, and the map is moved under it. A point is only set with the key
"Add point", so moving, zooming or touching the map can never set one by accident. Touching a place brings it under the
cross; touching a point that was set takes it up again, to put it down somewhere else.
The lines are drawn by the graphics chip with every picture, so they follow the finger without a delay."""
import math
import threading

from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk, Pango

import dem
import units
from geo import dist_bearing
from picture import rect
from ui import L, button, face, hbox, icon_button, vbox

R = 6371.0088
NM, MILE = 1.852, 1.609344
LINE, HALO, INK, PAPER = (0.80, 0.0, 0.42, 1), (1, 1, 1, 0.92), (0.05, 0.08, 0.1, 1), (1, 1, 1, 0.94)


# ---------------------------------------------------------------------------- working it out
def legs(pts, closed=False):
    """[(km, bearing at the start)] from each point to the next; of a shape also back to the first."""
    if closed and len(pts) > 2:
        pts = [*pts, pts[0]]
    return [dist_bearing(*a, *b) for a, b in zip(pts, pts[1:])]


def area_km2(pts):
    """What the points go around, on the globe."""
    total = 0.0
    for (a, b), (c, d) in zip(pts, [*pts[1:], *pts[:1]]):
        turn = (d - b + 540) % 360 - 180
        total += math.radians(turn) * (2 + math.sin(math.radians(a)) + math.sin(math.radians(c)))
    return abs(total) * R * R / 2


def between(a, b, n):
    """n - 1 places on the shortest way from a to b: far apart it isn't a straight line on the map."""
    p, q = [(math.cos(math.radians(la)) * math.cos(math.radians(lo)), math.cos(math.radians(la)) * math.sin(math.radians(lo)), math.sin(math.radians(la)))
            for la, lo in (a, b)]
    angle = math.acos(max(-1, min(1, sum(x * y for x, y in zip(p, q)))))
    out = []
    for i in range(1, n if angle > 1e-6 else 1):
        s, t = math.sin(angle * (1 - i / n)) / math.sin(angle), math.sin(angle * i / n) / math.sin(angle)
        x, y, z = (s * u + t * v for u, v in zip(p, q))
        out.append((math.degrees(math.atan2(z, math.hypot(x, y))), math.degrees(math.atan2(y, x))))
    return out


def far(km, sea=False):
    """A distance in the unit in use: metres and km, or nautical miles at sea."""
    if sea:
        return f"{km / NM:.2f} nm" if km < 18.52 else f"{km / NM:,.1f} nm"
    return f"{km * 1000:,.0f} m" if km < 1 else f"{km:,.2f} km" if km < 100 else f"{km:,.0f} km"


def also(km, sea=False):
    """The same distance in the other units."""
    return f"{far(km)}, {km / MILE:,.2f} miles" if sea else f"{km / NM:,.2f} nm, {km / MILE:,.2f} miles"


def size(km2):
    return f"{km2 * 1e6:,.0f} m²" if km2 < 0.01 else f"{km2 * 100:,.1f} ha, {km2 * 247.105:,.1f} acres" if km2 < 10 else f"{km2:,.1f} km²"


# ---------------------------------------------------------------------------- the tool
class MeasurePage:
    MS_BETWEEN = "  ·  "

    def build_measure_bar(self):
        """The widgets, and the bar of the first layout."""
        self.ms_pts, self.ms_held, self.ms_closed, self.ms_steps, self.ms_heights = [], None, False, [], None
        self.ms_add_word, self.ms_seen = "Add point", None
        self.ms_total = L("", "value-m", wrap=False)
        self.ms_also = L("", "row-sub", wrap=False)
        self.ms_cross = L("", "body", wrap=False)
        self.ms_list = L("", "row-sub", wrap=False)
        self.ms_add = button("Add point", self.on_ms_add, "pill accent-btn", "add")
        self.ms_me = button("My position", self.on_ms_me, "pill", "my_location")
        self.ms_undo = button("Undo", self.on_ms_undo, "pill")
        self.ms_shape = button("Close shape", self.on_ms_shape, "pill")
        self.ms_clear = button("Clear", self.on_ms_clear, "pill")
        self.ms_shut = icon_button("close", "Close", "pill")
        self.ms_shut.connect("clicked", lambda *_: self.measure_btn.set_active(False))
        keys = hbox(self.ms_add, self.ms_me, self.ms_undo, self.ms_shape, self.ms_clear, self.ms_shut, spacing=8)
        self.ms_legs = Gtk.ScrolledWindow(child=self.ms_list, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True, max_content_height=66)
        self.ms_bar = vbox(hbox(self.ms_total, self.ms_also, spacing=12), self.ms_legs, self.ms_cross, keys, spacing=6, cls="infocard", halign=Gtk.Align.CENTER, valign=Gtk.Align.END,
                           margin_bottom=14, visible=False)
        return self.ms_bar

    def start_measure(self, on):
        """From set_map_tool(). What was measured last is still there when the tool is opened again."""
        self.ms_held = None
        if on:
            self.follow_btn.set_active(False)           # or the next GPS position would move the map away
            self.info_rev.set_reveal_child(False)
        self.ms_bar.set_visible(on)
        self.ms_show()

    # ---------------- where the cross is
    def ms_spot(self):
        """On the screen: beside the panel, and above whatever may appear along the bottom. Always the same spot, or the
        place under the cross would change while someone aims."""
        m = self.map
        left = m.covered[0]
        return left + (m.get_width() - left) / 2, round(m.get_height() * 0.39)

    def ms_at(self):
        """The place under the cross."""
        return self.map.view().to_ll(*self.map.to_view(*self.ms_spot()))

    def ms_bring(self, lat, lon):
        """Move the map so that this place lies under the cross."""
        m, v = self.map, self.map.view()
        x, y = v.to_px(lat, lon)
        cx, cy = m.to_view(*self.ms_spot())
        m.lat, m.lon = v.to_ll(v.w / 2 + x - cx, v.h / 2 + y - cy)
        m.request_render(moved=True)
        self.ms_show()

    # ---------------- keys
    def ms_change(self):
        """Before anything is changed: remember it for Undo."""
        self.ms_steps = (self.ms_steps + [(list(self.ms_pts), self.ms_closed)])[-100:]

    def on_ms_add(self):
        at = self.ms_at()
        if self.ms_held is not None:
            if self.ms_pts[self.ms_held] != at:
                self.ms_change()
                self.ms_pts[self.ms_held] = at
            self.ms_held = None
        elif self.ms_pts and not self.ms_closed and dist_bearing(*self.ms_pts[-1], *at)[0] < 1e-4:
            self.toast("Move the map first: there is a point here already.")
            return
        else:
            self.ms_change()
            self.ms_pts.append(at)
        self.ms_done()

    def on_ms_me(self):
        if not self.me:
            self.toast("No GPS position yet.")
            return
        self.ms_change()
        if self.ms_held is not None:
            self.ms_pts[self.ms_held], self.ms_held = tuple(self.me), None
        else:
            self.ms_pts.append(tuple(self.me))
        self.ms_done()

    def on_ms_undo(self):
        if self.ms_held is not None:                    # put it back where it was
            self.ms_held = None
        elif self.ms_steps:
            self.ms_pts, self.ms_closed = self.ms_steps.pop()
        self.ms_done()

    def on_ms_shape(self):
        if len(self.ms_pts) > 2:
            self.ms_change()
            self.ms_closed = not self.ms_closed
            self.ms_done()

    def on_ms_clear(self):
        if self.ms_pts:
            self.ms_change()
        self.ms_pts, self.ms_closed, self.ms_held = [], False, None
        self.ms_done()

    def ms_tap(self, lat, lon):
        """The map was touched: take up the point there, or bring the place under the cross."""
        v = self.map.view()
        x, y = v.to_px(lat, lon)
        near = min(((math.hypot(x - a, y - b), i) for i, (a, b) in enumerate(v.to_px(*p) for p in self.ms_pts)), default=(99, 0))
        if near[0] < 26 and self.ms_held is None:
            self.ms_held = near[1]
            self.ms_bring(*self.ms_pts[near[1]])
        else:
            self.ms_bring(lat, lon)

    # ---------------- showing it
    def ms_done(self):
        self.ms_heights = None
        self.ms_show()
        pts = list(self.ms_pts) + (self.ms_pts[:1] if self.ms_closed else [])
        if len(pts) < 2 or not dem.available() or sum(d for d, _ in legs(pts)) > 1000:
            return

        def work():
            found = dem.profile(pts)

            def show():
                now = list(self.ms_pts) + (self.ms_pts[:1] if self.ms_closed else [])
                if now == pts:
                    self.ms_heights = found
                    self.ms_show()
                return False
            GLib.idle_add(show)
        threading.Thread(target=work, daemon=True).start()

    def ms_words(self, d, b):
        return f"{far(d, self.state.get('base') == 'marine')}, {b:03.0f}° true, {(b - self.declination()) % 360:03.0f}° magnetic"

    def ms_show(self):
        sea = self.state.get("base") == "marine"
        run = legs(self.ms_pts, self.ms_closed)
        km = sum(d for d, _ in run)
        self.ms_total.set_text(far(km, sea) if run else "No line yet" if self.ms_pts else "No point yet")
        up = f"{units.height(self.ms_heights['climb'])} up, {units.height(self.ms_heights['descent'])} down" if self.ms_heights else ""
        around = f"Inside: {size(area_km2(self.ms_pts))}" if self.ms_closed else ""
        self.ms_also.set_text(self.MS_BETWEEN.join(x for x in (also(km, sea) if run else "Move the map until the cross is on the place" if not self.ms_pts else "", around, up) if x))
        self.ms_list.set_text("\n".join(reversed([f"{i} to {i % len(self.ms_pts) + 1}   {self.ms_words(*leg)}" for i, leg in enumerate(run, 1)])))
        self.ms_legs.set_visible(bool(run))
        self.ms_undo.set_sensitive(bool(self.ms_steps) or self.ms_held is not None)
        self.ms_clear.set_sensitive(bool(self.ms_pts))
        self.ms_shape.set_sensitive(len(self.ms_pts) > 2)
        self.ms_shape.set_label("Open shape" if self.ms_closed else "Close shape")
        word = "Put it here" if self.ms_held is not None else "Add point"
        if word != self.ms_add_word:
            self.ms_add_word = word
            face(self.ms_add, word, "add")
        self.ms_seen = None
        self.map.show_again()

    def ms_follow(self, at):
        """The line about the cross. Called while the map is drawn, so the text is changed a moment later."""
        if self.ms_held is not None:
            text = f"Point {self.ms_held + 1} is taken up. Move the map, then press Put it here."
        elif self.ms_pts and not self.ms_closed:
            d, b = dist_bearing(*self.ms_pts[-1], *at)
            text = f"To the cross {self.ms_words(d, b)}" + (f", in all {far(sum(k for k, _ in legs(self.ms_pts)) + d, self.state.get('base') == 'marine')}" if len(self.ms_pts) > 1 else "")
        elif self.me and not self.ms_pts:
            text = f"From you to the cross {self.ms_words(*dist_bearing(*self.me, *at))}"
        else:
            text = "Touch a point to move it" if self.ms_pts else "Then press Add point"
        if text != self.ms_seen:
            self.ms_seen = text
            GLib.idle_add(lambda: self.ms_cross.set_text(text) and False)

    def draw_measure(self, snap, m, v, w, h):
        """With every picture of the map: the lines, the points, the lengths and the cross."""
        cx, cy = self.ms_spot()
        at = self.ms_at()
        pts = list(self.ms_pts)
        if self.ms_held is not None:
            pts[self.ms_held] = at
        self.ms_follow(at)

        def on_screen(p):
            return m.to_screen(*v.to_px(*p))

        def way(points):
            b = Gsk.PathBuilder.new()
            for i, p in enumerate(points):
                x, y = on_screen(p)
                if not i:
                    b.move_to(x, y)
                    continue
                d = dist_bearing(*points[i - 1], *p)[0]
                for q in between(points[i - 1], p, min(60, int(d / 50) + 1)) if d > 100 else ():
                    b.line_to(*on_screen(q))
                b.line_to(x, y)
            return b.to_path()

        def stroke(path, wide, colour, dash=()):
            s = Gsk.Stroke.new(wide)
            s.set_line_cap(Gsk.LineCap.ROUND)
            s.set_line_join(Gsk.LineJoin.ROUND)
            if dash:
                s.set_dash(list(dash))
            snap.append_stroke(path, s, rgba(colour))

        ring = [*pts, pts[0]] if self.ms_closed and len(pts) > 2 else pts
        if self.ms_closed and len(pts) > 2:
            snap.append_fill(way(ring), Gsk.FillRule.EVEN_ODD, rgba((*LINE[:3], 0.14)))
        if len(ring) > 1:
            path = way(ring)
            stroke(path, 7.5, HALO)
            stroke(path, 3.6, LINE)
        start = pts[-1] if pts and not self.ms_closed and self.ms_held is None else self.me if self.me and not pts else None
        if start:
            path = way([start, at])
            stroke(path, 5, HALO)
            stroke(path, 2.2, LINE if pts else INK, (7, 6))
        for i, p in enumerate(pts):
            x, y = on_screen(p)
            if not (-40 < x < w + 40 and -40 < y < h + 40) or i == self.ms_held:
                continue
            disc(snap, x, y, 12, HALO)
            disc(snap, x, y, 10, LINE)
            words(snap, m, str(i + 1), x, y, 11, (1, 1, 1, 1))
        sea = self.state.get("base") == "marine"
        for a, b in [*zip(ring, ring[1:]), *([(start, at)] if start else [])]:
            (x0, y0), (x1, y1) = on_screen(a), on_screen(b)
            if math.hypot(x1 - x0, y1 - y0) > 90:       # between points close together there is no room
                km = dist_bearing(*a, *b)[0]
                mid = between(a, b, 2)[0] if km > 100 else ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                words(snap, m, far(km, sea), *on_screen(mid), 12.5, INK, PAPER)
        # the cross: a gap in the middle, so that the place itself can be seen
        b = Gsk.PathBuilder.new()
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            b.move_to(cx + dx * 7, cy + dy * 7)
            b.line_to(cx + dx * 26, cy + dy * 26)
        b.add_circle(Graphene.Point().init(cx, cy), 15)
        path = b.to_path()
        stroke(path, 5.5, HALO)
        stroke(path, 2.2, INK)
        disc(snap, cx, cy, 2, LINE)


# ---------------------------------------------------------------------------- drawing with the graphics chip
def rgba(c):
    out = Gdk.RGBA()
    out.red, out.green, out.blue, out.alpha = c
    return out


def disc(snap, x, y, r, colour):
    b = Gsk.PathBuilder.new()
    b.add_circle(Graphene.Point().init(x, y), r)
    snap.append_fill(b.to_path(), Gsk.FillRule.WINDING, rgba(colour))


def words(snap, widget, text, x, y, pt, colour, paper=None, align=0.5):
    """Text with its middle at x, y (align=0: its left end); on a plate of the colour paper, if that is given."""
    lay = widget.create_pango_layout(text)
    font = Pango.FontDescription()
    font.set_family("Barlow Semi Condensed")
    font.set_weight(Pango.Weight.SEMIBOLD)
    font.set_absolute_size(pt * 1.2 * Pango.SCALE)
    lay.set_font_description(font)
    w, h = lay.get_pixel_size()
    x += w * (0.5 - align)
    if paper:
        frame = Gsk.RoundedRect()
        frame.init_from_rect(rect(x - w / 2 - 6, y - h / 2 - 1, w + 12, h + 2), 3)
        snap.push_rounded_clip(frame)
        snap.append_color(rgba(paper), rect(x - w / 2 - 6, y - h / 2 - 1, w + 12, h + 2))
        snap.pop()
    snap.save()
    snap.translate(Graphene.Point().init(x - w / 2, y - h / 2))
    snap.append_layout(lay, rgba(colour))
    snap.restore()
