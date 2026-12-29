"""The azimuth map: which way, and how far, from here (or any other place) to anywhere in the world."""
import math
import re
import threading
import time

import cairo
from gi.repository import Adw, GLib, Gtk

import azimuth as az
import look
import search
import units
from geo import destination, dist_bearing, fmt_latlon, to_grid
from mapview import grid_centre, snr_colour
from ui import L, button, card, clear, esc, face, hbox, icon_button, keyboard_on_focus, row, steady, toggle_group, vbox

NEAREST = 100                           # km: closer than this the ordinary map is the better one
SETTLED = {"city", "town", "village", "area", "island", "cape", "peak", "airport", "lighthouse", "radio", "code", "City", "Town", "Village", "Community", "Island", "Airport"}    # not every shop
REACHES = (("world", "World", az.ALL), ("8000", "8,000", 8000), ("2500", "2,500", 2500), ("800", "800", 800), ("200", "200 km", 200))


class AzimuthMap(Gtk.DrawingArea):
    """The round map. One finger: point somewhere (the line follows it). Two fingers: how far it reaches."""

    def __init__(self, app):
        super().__init__(hexpand=True, vexpand=True)
        self.app = app
        self.reach = az.ALL
        self.picture, self.shows, self.wanted, self.busy = None, None, None, False
        self.set_draw_func(self.draw)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", lambda g, x, y: self.point(x, y))
        drag.connect("drag-update", lambda g, dx, dy: self.point(g.get_start_point()[1] + dx, g.get_start_point()[2] + dy))
        drag.connect("drag-end", lambda g, dx, dy: self.app.az_let_go())
        self.add_controller(drag)
        pinch = Gtk.GestureZoom()
        pinch.connect("begin", self.on_pinch_begin)
        pinch.connect("scale-changed", lambda g, k: self.set_reach(self.pinched / max(k, 0.01)))
        pinch.connect("end", lambda *_: self.app.az_reached())
        self.add_controller(pinch)
        wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        wheel.connect("scroll", lambda _c, _dx, dy: (self.set_reach(self.reach * 1.25 ** dy), self.app.az_reached()) and True)
        self.add_controller(wheel)
        self.pinched, self.two = self.reach, False

    # ---------------- sizes and touches
    def size(self):
        return max(120, min(self.get_width(), self.get_height()))

    def scale(self):
        """Dots of the screen for one km."""
        return (self.size() / 2 - az.RIM) / self.reach

    def on_pinch_begin(self, *_):
        self.pinched, self.two = self.reach, True
        self.app.az_undo_point()                # the first finger had already pointed somewhere

    def point(self, x, y):
        if self.two and not self.app.testing:
            return
        dx, dy = x - self.get_width() / 2, self.get_height() / 2 - y
        km = math.hypot(dx, dy) / self.scale()
        if km <= self.reach * 1.12:
            at = destination(*self.app.az_here(), math.degrees(math.atan2(dx, dy)) % 360, min(km, self.reach, az.ALL * 0.9999))
            self.app.az_point(at)

    def set_reach(self, km):
        self.reach = max(NEAREST, min(az.ALL, km))
        self.queue_draw()

    # ---------------- the picture below everything, made in the background
    def refresh(self):
        if not self.get_mapped() or not self.app.az_here():
            return
        night = int(time.time() // 300) * 300 if self.app.state.get("az_night", True) else None
        want = tuple(round(x, 3) for x in self.app.az_here()), round(self.reach), self.size(), self.get_native().get_surface().get_scale(), self.app.map_dark(), night
        if want == self.shows or want == self.wanted:
            return
        self.wanted = want
        if not self.busy:
            self.busy = True
            threading.Thread(target=self.make, daemon=True).start()

    def make(self):
        try:
            while True:
                want = self.wanted
                pic = az.draw(*want, self.app.map.renderer)
                GLib.idle_add(self.arrived, pic, want)
                if want == self.wanted:
                    break
        finally:
            self.busy = False

    def arrived(self, pic, what):
        self.picture, self.shows = pic, what
        self.queue_draw()
        return False

    # ---------------- drawing
    def draw(self, _area, cr, w, h):
        app, size = self.app, self.size()
        here = app.az_here()
        if not here:
            look.write(cr, "No GPS position yet. Search a place, then Centre here.", w / 2, h / 2, look.rgb("ink2"), 17, False)
            return
        self.refresh()
        r, k = size / 2 - az.RIM, self.scale()
        ink, ink2, course = look.rgb("ink"), look.rgb("ink2"), look.rgb("course")
        cr.translate(w / 2, h / 2)
        if self.picture and self.shows[0] == tuple(round(x, 3) for x in here):
            old = self.shows
            z = (old[2] / 2 - az.RIM) / old[1] / k          # while two fingers move: the last picture, larger or smaller
            cr.save()
            cr.arc(0, 0, r, 0, 2 * math.pi)
            cr.clip()
            cr.scale(1 / z, 1 / z)
            cr.set_source_surface(self.picture, -old[2] / 2, -old[2] / 2)
            cr.get_source().set_filter(cairo.FILTER_BILINEAR if abs(z - 1) > 1e-3 else cairo.FILTER_NEAREST)
            cr.paint()
            cr.restore()
        az.rim(cr, r, ink, ink2)
        cr.new_path()                           # a text leaves the pen where it ends

        def at(place):
            d, b = dist_bearing(*here, *place)
            a = math.radians(b)
            return d * k * math.sin(a), -d * k * math.cos(a), d
        if app.state.get("az_heard"):
            for place, colour in app.az_stations():
                x, y, d = at(place)
                if d <= self.reach:
                    cr.arc(x, y, 3.5, 0, 2 * math.pi)
                    cr.set_source_rgba(*colour, 0.95)
                    cr.fill_preserve()
                    cr.set_source_rgba(0, 0, 0, 0.6)
                    cr.set_line_width(0.8)
                    cr.stroke()
        for p in app.az_places():
            x, y, d = at((p["lat"], p["lon"]))
            if d <= self.reach:
                cr.arc(x, y, 5, 0, 2 * math.pi)
                cr.set_source_rgb(1, 1, 1)
                cr.fill_preserve()
                cr.set_source_rgb(0.05, 0.08, 0.1)
                cr.set_line_width(2)
                cr.stroke()
        heading = app.az_heading()
        if heading is not None:                 # where the tablet's top edge points
            cr.save()
            cr.rotate(math.radians(heading))
            cr.move_to(0, -r + 1)
            cr.line_to(-8, -r + 17)
            cr.line_to(8, -r + 17)
            cr.close_path()
            cr.set_source_rgb(0.05, 0.08, 0.1)
            cr.fill_preserve()
            cr.set_source_rgb(1, 1, 1)
            cr.set_line_width(1.6)
            cr.stroke()
            cr.restore()
        t = app.az_target
        if t:
            x, y, d = at(t["at"])
            a = math.radians(dist_bearing(*here, *t["at"])[1])
            ex, ey = r * math.sin(a), -r * math.cos(a)
            for wide, colour, alpha in ((6, (1, 1, 1), 0.85), (2.8, course, 1)):
                cr.set_source_rgba(*colour, alpha)
                cr.set_line_width(wide)
                cr.move_to(0, 0)
                cr.line_to(*((x, y) if d < self.reach else (ex, ey)))
                cr.stroke()
            if d < self.reach:
                cr.set_source_rgba(*course, 0.9)            # on to the rim, to read the degrees there
                cr.set_line_width(1.4)
                cr.set_dash([3, 5])
                cr.move_to(x, y)
                cr.line_to(ex, ey)
                cr.stroke()
                cr.set_dash([])
                cr.arc(x, y, 7, 0, 2 * math.pi)
                cr.set_source_rgb(1, 1, 1)
                cr.fill_preserve()
                cr.set_source_rgb(*course)
                cr.set_line_width(3)
                cr.stroke()
            text = f"{math.degrees(a) % 360:03.0f}°"
            look.bold(cr, 16)
            wide = cr.text_extents(text).x_advance
            cr.set_source_rgb(*course)
            cr.rectangle(ex * (r + 16) / r - wide / 2 - 5, ey * (r + 16) / r - 11, wide + 10, 22)
            cr.fill()
            look.write(cr, text, ex * (r + 16) / r, ey * (r + 16) / r + 6, look.rgb("on"), 16)
        cr.new_path()
        cr.arc(0, 0, 5.5, 0, 2 * math.pi)
        cr.set_source_rgb(1, 1, 1)
        cr.fill_preserve()
        cr.set_source_rgb(0.10, 0.40, 1.0) if not app.az_from else cr.set_source_rgb(0.05, 0.08, 0.1)
        cr.set_line_width(3.5)
        cr.stroke()


class AzimuthPage:
    def build_azimuth_page(self):
        """The first layout's page. The second one takes the parts and arranges them itself."""
        self.az_target, self.az_from, self.az_before, self.az_n = None, None, None, 0
        self.az_map = AzimuthMap(self)
        self.az_map.reach = max(NEAREST, min(az.ALL, self.state.get("az_reach", az.ALL)))
        self.az_entry = keyboard_on_focus(Gtk.SearchEntry(placeholder_text="Town, country, callsign, grid square or position", hexpand=True), self)
        self.az_entry.set_search_delay(150)
        self.az_entry.connect("search-changed", lambda *_: self.az_typed())
        self.az_entry.connect("activate", lambda *_: self.az_typed(True))
        self.az_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["rows"])
        self.az_list.connect("row-activated", lambda _l, r: self.az_choose(r.item))
        self.az_name = L("", "infotitle", wrap=False, ellipsize=3)
        self.az_where = L("", "row-sub", wrap=False, ellipsize=3)
        self.az_deg, self.az_mag = L("", "value-l", wrap=False), L("", "body", wrap=False)
        self.az_km, self.az_nm = L("", "value-l", wrap=False), L("", "body", wrap=False)
        self.az_back, self.az_long = L("", "body", wrap=False), L("", "body", wrap=False)
        self.az_turn = L("", "body", wrap=False, ellipsize=3)
        self.az_from_lbl = L("", "row-sub", wrap=False, ellipsize=3)
        self.az_keep = button("Keep", self.on_az_keep, "pill", "bookmark_add")
        self.az_centre = button("Centre here", self.on_az_centre, "pill")
        self.az_show = button("On the map", self.on_az_show, "pill", "map")
        self.az_reach_pick = toggle_group([(k, word) for k, word, _ in REACHES], None, self.on_az_reach)
        self.az_night, self.az_heard = (icon_button(None, tip, "pill", toggle=True, label=word) for word, tip in
                                        (("Day and night", "Where it is dark now"), ("Stations heard", "What this station and PSK Reporter heard lately")))
        for b, key, usual in ((self.az_night, "az_night", True), (self.az_heard, "az_heard", False)):
            b.set_active(self.state.get(key, usual))
            b.connect("toggled", lambda b, key=key: self.az_option(key, b.get_active()))
        GLib.timeout_add(500, steady(self.az_tick))
        self.az_show_all()
        return self.az_page()

    def az_page(self):
        back = icon_button("arrow_back", "Back", "fab")
        back.connect("clicked", lambda *_: self.go_page("radio"))
        facts = Gtk.Grid(column_spacing=18, row_spacing=2)
        for i, (word, a, b) in enumerate((("Direction", self.az_deg, self.az_mag), ("Distance", self.az_km, self.az_nm))):
            facts.attach(L(word, "row-sub", wrap=False), i, 0, 1, 1)
            facts.attach(a, i, 1, 1, 1)
            facts.attach(b, i, 2, 1, 1)
        found = Gtk.ScrolledWindow(child=self.az_list, hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        right = vbox(hbox(back, L("Azimuth map", "value-m", wrap=False), self.az_from_lbl, spacing=12),
                     card(None, self.az_name, self.az_where, facts, self.az_back, self.az_long, self.az_turn, hbox(self.az_keep, self.az_centre, self.az_show, spacing=8), spacing=4),
                     self.az_entry, found, hbox(self.az_night, self.az_heard, spacing=8), spacing=8)
        right = Adw.Clamp(child=right, maximum_size=470, tightening_threshold=470, width_request=470, hexpand=False)
        left = vbox(self.az_map, hbox(self.az_reach_pick, halign=Gtk.Align.CENTER), spacing=6, hexpand=True)
        return hbox(left, right, spacing=12, margin_start=12, margin_end=12, margin_top=8, margin_bottom=8)

    def open_azimuth(self, place=None):
        """place: {"name", "at"} to show at once."""
        for b in self.nav_btns.values():        # it isn't in the page list of the first layout
            if b.get_active() and self.layout == "cards":
                b.set_active(False)
        self.on_nav("azimuth")
        if place:
            self.az_choose(place)

    # ---------------- where from, where to
    def az_here(self):
        return self.az_from["at"] if self.az_from else tuple(self.me) if self.me else None

    def az_places(self):
        return self.state.get("az_places", [])

    def az_heading(self):
        compass = getattr(self, "compass", None)            # it is made after the pages
        return self.course if compass and self.moving() else compass.heading() if compass else None

    def az_stations(self):
        """[(place, colour)] of what was heard lately, by this station and in the reports."""
        out = {s["call"]: (grid_centre(s["grid"]), snr_colour(s["snr"])) for s in self.stations if s.get("grid")}
        for r in self.psk_reports[:400]:
            for call, loc in ((r["tx"], r["tx_loc"]), (r["rx"], r["rx_loc"])):
                out.setdefault(call, (grid_centre(loc[:6]), snr_colour(r["snr"])))
        return [(p, c) for p, c in out.values() if p]

    def az_point(self, at):
        """A finger on the map."""
        if self.az_before is None:
            self.az_before = (self.az_target,)
        self.az_target = {"name": None, "at": at}
        self.az_show_all()

    def az_undo_point(self):
        if self.az_before:
            self.az_target, self.az_before = self.az_before[0], None
            self.az_show_all()

    def az_let_go(self):
        self.az_before, self.az_map.two = None, False
        t = self.az_target
        if t and not t["name"]:
            def work():
                name = self.az_place_name(*t["at"])
                GLib.idle_add(lambda: (t.update(name=name), self.az_show_all()) and False)
            threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def az_place_name(lat, lon):
        """From the own list of places in Canada, which knows the villages; elsewhere from the towns of the world."""
        try:
            town = search.town_at(lat, lon)
        except Exception:                       # that list isn't there
            town = None
        return f"Near {town[0]}" if town else az.World.get().name_at(lat, lon)

    def az_choose(self, item):
        self.az_target = {"name": item["name"], "at": tuple(item["at"])}
        here = self.az_here()
        if here and dist_bearing(*here, *item["at"])[0] > self.az_map.reach:
            self.az_map.set_reach(min(az.ALL, 1.25 * dist_bearing(*here, *item["at"])[0]))
            self.az_reached()
        if self.az_entry.get_text():
            self.az_entry.set_text("")
        self.az_map.grab_focus()
        self.az_show_all()

    def on_az_keep(self):
        t = self.az_target
        if not t:
            return
        kept = [p for p in self.az_places() if (p["lat"], p["lon"]) != tuple(t["at"])]
        if len(kept) == len(self.az_places()):
            kept.append({"name": t["name"] or fmt_latlon(*t["at"], 2), "lat": t["at"][0], "lon": t["at"][1]})
        self.state["az_places"] = kept
        self.save_state()
        self.az_show_all()

    def on_az_centre(self):
        """The map from the chosen place; again: from here."""
        t = self.az_target
        if self.az_from and (not t or tuple(t["at"]) == tuple(self.az_from["at"])):
            self.az_from = None
        elif t:
            self.az_from, self.az_target = {"name": t["name"] or fmt_latlon(*t["at"], 2), "at": tuple(t["at"])}, None
        self.az_show_all()

    def on_az_show(self):
        if self.az_target:
            self.go_page("map")
            self.map.set_center(*self.az_target["at"])
            self.select(*self.az_target["at"])

    # ---------------- how far, and what else
    def on_az_reach(self, k):
        km = next((r for name, _, r in REACHES if name == k), None)
        if km and round(km) != round(self.az_map.reach):
            self.az_map.set_reach(km)
            self.az_reached()

    def az_reached(self):
        self.az_map.two = False
        self.state["az_reach"] = round(self.az_map.reach)
        self.save_state()
        name = next((k for k, _, km in REACHES if abs(km - self.az_map.reach) < 1), None)
        if self.az_reach_pick.get_active_name() != name:
            self.az_reach_pick.set_active_name(name)
        self.az_map.queue_draw()

    def az_option(self, key, on):
        self.state[key] = on
        self.save_state()
        self.az_map.queue_draw()

    # ---------------- searching
    def az_typed(self, take_first=False):
        text = self.az_entry.get_text().strip()
        self.az_n += 1
        n = self.az_n
        if len(text) < 2:
            self.az_rows()
            return

        def work():
            found = [{"name": name, "what": what, "at": at} for name, what, at in az.find(text)]
            if not re.search(r"^[A-R]{2}\d\d|\d.*,", text, re.I):       # the own map knows the places around here
                try:
                    near = [r for r in search.find(text, self.me, 12)[0] if r["type"] in SETTLED][:4]
                except Exception:
                    near = []
                have = {f["name"].lower() for f in found}
                found[2:2] = [{"name": r["title"], "what": r.get("region") or "", "at": (r["lat"], r["lon"])} for r in near if r["title"].lower() not in have]

            def show():
                if n == self.az_n:
                    if take_first and found:
                        self.az_choose(found[0])
                    else:
                        self.az_rows(found)
                return False
            GLib.idle_add(show)
        threading.Thread(target=work, daemon=True).start()

    def az_rows(self, found=None):
        """What was found, or the places that were kept."""
        clear(self.az_list)
        here = self.az_here()
        items = found if found is not None else [{"name": p["name"], "what": "", "at": (p["lat"], p["lon"]), "kept": True} for p in self.az_places()]
        for it in items[:9]:
            way = ""
            if here:
                d, b = dist_bearing(*here, *it["at"])
                way = f"{b:03.0f}°   {units.far(d * 1000)}"
            r = row(esc(it["name"]), esc(it["what"]) or None, L(way, "az-way", wrap=False))
            r.item = it
            self.az_list.append(r)
        if not items:
            text = "Nothing found." if found is not None else "Places you keep are listed here."
            self.az_list.append(Gtk.ListBoxRow(child=L(text, "row-sub"), activatable=False))

    # ---------------- the figures
    def az_show_all(self):
        t, here = self.az_target, self.az_here()
        self.az_from_lbl.set_text(f"From {self.az_from['name']}" if self.az_from else "From where you are" if self.me else "No position")
        f = az.figures(here, t["at"], self.declination() if not self.az_from else 0) if t and here else None
        self.az_name.set_text((t["name"] or "…") if t else "Touch the map")
        self.az_where.set_text(f"{fmt_latlon(*t['at'], 3)}   {to_grid(*t['at'], 6)}" if t else "or search a place")
        self.az_deg.set_text(f"{f['true']:03.0f}°" if f else "—")
        self.az_mag.set_text(f"{f['magnetic']:03.0f}° magnetic" if f and not self.az_from else "true north" if f else "")
        self.az_km.set_text(("" if not f else f"{f['km'] * 1000:,.0f} m" if f["km"] < 1 else f"{f['km']:,.1f} km" if f["km"] < 100 else f"{f['km']:,.0f} km") or "—")
        self.az_nm.set_text(f"{f['km'] / 1.852:,.0f} nm, {f['km'] / 1.609344:,.0f} mi" if f else "")
        self.az_back.set_text(f"From there back {f['back']:03.0f}°" if f else "")
        self.az_long.set_text(f"The long way round {f['long']:03.0f}°, {units.far(f['long_km'] * 1000)}" if f else "")
        kept = bool(t) and any((p["lat"], p["lon"]) == tuple(t["at"]) for p in self.az_places())
        face(self.az_keep, "Remove" if kept else "Keep", "delete" if kept else "bookmark_add")
        back = self.az_from and (not t or tuple(t["at"]) == tuple(self.az_from["at"]))
        self.az_centre.set_label("Back to where I am" if back else "Centre here")
        for b in (self.az_keep, self.az_show):
            b.set_sensitive(bool(t))
        self.az_centre.set_sensitive(bool(t) or bool(self.az_from))
        self.az_turned = None
        self.az_aim()
        if len(self.az_entry.get_text().strip()) < 2:
            self.az_rows()
        self.az_map.queue_draw()

    def az_aim(self):
        """Which way to turn the tablet, or an antenna one looks along."""
        t, here, hd = self.az_target, self.az_here(), self.az_heading()
        if not (t and here) or hd is None or self.az_from:
            self.az_turn.set_text("")
            return
        off = (dist_bearing(*here, *t["at"])[1] - hd + 540) % 360 - 180
        self.az_turn.set_text("The device's top edge points there" if abs(off) < 3 else f"Turn the device {abs(off):.0f}° to the {'right' if off > 0 else 'left'}")

    def az_tick(self):
        """Twice a second while the page is open: the compass, and the own position when it changed."""
        if self.az_map.get_mapped():
            hd, here = self.az_heading(), self.az_here()
            now = None if hd is None else round(hd), here and tuple(round(x, 3) for x in here), int(time.time() // 300)
            if now != self.az_turned:
                moved = self.az_turned and now[1] != self.az_turned[1]
                self.az_turned = now
                if moved:
                    self.az_show_all()
                self.az_aim()
                self.az_map.queue_draw()
        return True
