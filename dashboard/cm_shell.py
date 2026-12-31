"""The look "Chart and margin": the frame around the pages.

A strip of instruments on top, the six sections below, tabs above a page, and the alarms over everything. It uses
the pages and widgets that gridsquare.py and the page_ files make and keep up to date, so each function exists once. Style sheet: chart.css. The design: ~/Documents/dashboard-redesign.
"""
import math
import os
import time

import cairo
from gi.repository import Adw, Gio, GLib, Gtk

import battery
import look
import units
import upright
from cm_amateur import ChartAmateur
from cm_connect import Connected
from cm_phone import PhoneFrame
from cm_library import ChartLibrary
from cm_map import ChartMap, css, kids, take
from cm_radio import ChartRadio
from cm_tablet import ChartTablet
from cm_schedule import SchedulePage
from cm_radios import RadiosPage
from cm_weather import ChartWeather
from engine import Compass
from geo import dist_bearing, to_grid
from icons import sym
from page_cam import rec_sign
from snug import Snug
from ui import IconLabel, L, hbox, icon_button, spawn, steady, tabkeys, vbox

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser("~")
SECTIONS = [  # name, word, icon, its tabs: (page, word). The pages are those of the page_ files.
    ("map", "Map", "map", [("map", "Map")]),
    ("weather", "Weather", "partly_cloudy_day", [("weather", "Forecast"), ("marine", "Marine"), ("tides", "Tides and light"), ("warnings", "Warnings"), ("coast", "Coast radio"), ("wxmap", "Weather map")]),
    ("receiver", "Radio", "radio", [("sdr", "Radio"), ("scan", "Scan"), ("freqs", "Frequencies"), ("signals", "Identify"), ("decode", "Decode"), ("sats", "Satellites"),
                                            ("tx", "Transmit"), ("portapack", "PortaPack"), ("radios", "Radios")]),
    ("amateur", "Amateur", "cell_tower", [("radio", "Station"), ("reports", "Reports"), ("aprsmesh", "APRS and mesh"), ("prop", "Propagation"), ("azimuth", "Azimuth map"), ("log", "Log")]),
    ("library", "Library", "menu_book", [("docs", "Documents"), ("ask", "Ask"), ("add", "Add")]),
    ("tablet", "System", "tune", [("system", "Status"), ("gps", "GPS"), ("cam", "Camera"), ("downloads", "Downloads"), ("settings", "Settings"), ("backup", "Backup")])]
SECTION_OF = {page: s[0] for s in SECTIONS for page, _ in s[3] if page != "wxmap"}
STRIP = 62              # as high as the bar at the bottom
ALARM = 96
WARNING, WARNING_PHONE = 64, 92     # there it goes on in more lines: how far away it is stands at the end


class Tape(Compass):
    """The heading as a tape, 84 degrees wide. Drawn anew only when something on it moved by half a degree."""
    WIDE = 84
    WINDS = {0: "N", 45: "NE", 90: "E", 135: "SE", 180: "S", 225: "SW", 270: "W", 315: "NW"}

    def __init__(self, app):
        super().__init__(app)
        self.set_content_width(150)            # at least; it takes all the room the other cells leave
        self.set_content_height(STRIP - 1)
        self.shown = None

    def now(self):
        """(heading or None, bearing to the destination, bearing to the person overboard)"""
        a = self.app
        hd = a.course if a.moving() else self.heading()
        mob = dist_bearing(*a.me, a.nav.mob["lat"], a.nav.mob["lon"])[1] if a.nav.mob and a.me else None
        return hd, a.target_bearing(), mob

    def refresh(self):
        new = tuple(None if x is None else round(x * 2) / 2 for x in self.now())
        if new != self.shown:
            self.shown = new
            Gtk.DrawingArea.queue_draw(self)

    def queue_draw(self):
        """The dial of engine.py is drawn after every reading; the tape only when there is something new to see."""
        self.refresh()

    def draw(self, area, cr, w, h):
        c = self.get_color()
        ink = c.red, c.green, c.blue
        hd, dest, mob = self.now()
        k = h / 43                              # drawn for a strip of this height
        cr.scale(k, k)
        w, h = w / k, h / k
        px, mid = w / self.WIDE, w / 2

        def text(t, x, y, size, bold, col):
            cr.select_font_face("Barlow Semi Condensed", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
            cr.set_font_size(size)
            e = cr.text_extents(t)
            cr.set_source_rgb(*col)
            cr.move_to(x - e.width / 2 - e.x_bearing, y)
            cr.show_text(t)
        if hd is not None:
            half = self.WIDE / 2
            for d in range(math.ceil((hd - half) / 5) * 5, int(hd + half) + 1, 5):
                x, big = mid + (d - hd) * px, d % 15 == 0
                cr.set_source_rgba(*ink, 0.75)
                cr.set_line_width(1.6 if big else 1)
                cr.move_to(x, h)
                cr.line_to(x, h - (11 if big else 6))
                cr.stroke()
                if big and abs(x - mid) > 48 and 16 < x < w - 16:
                    n = self.WINDS.get(d % 360)
                    text(n or f"{d % 360:03d}", x, 24, 18 if n else 15, bool(n), ink)
            for to, col in ((dest, (1, 0.43, 0.71)), (mob, (0.93, 0.27, 0.32))):
                if to is None:
                    continue
                rel = (to - hd + 180) % 360 - 180
                x = mid + max(-half, min(half, rel)) * px
                cr.set_source_rgb(*col)
                if abs(rel) < half - 2:
                    cr.move_to(x, h - 22)
                    for a, b in ((8.5, 14), (8.5, 0), (-8.5, 0), (-8.5, 14)):
                        cr.line_to(x + a, h - b)
                else:                                   # outside: an arrow at the edge, pointing the shorter way round
                    s = 1 if rel > 0 else -1
                    cr.move_to(x - 2 * s, h - 11)
                    cr.line_to(x - 16 * s, h - 21)
                    cr.line_to(x - 16 * s, h - 1)
                cr.close_path()
                cr.fill()
        cr.set_source_rgb(*ink)
        cr.rectangle(mid - 31, 4, 62, 27)
        cr.fill()
        cr.move_to(mid - 7, 31)
        cr.line_to(mid + 7, 31)
        cr.line_to(mid, 39)
        cr.fill()
        text(f"{round(hd) % 360:03d}°" if hd is not None else "–––", mid, 25, 22, True, (0.055, 0.08, 0.09))


class ChartShell:

    # ------------------------------------------------------------------ colours
    def dress(self, win, display):
        prov = Gtk.CssProvider()
        prov.connect("parsing-error", lambda _p, sec, e: print(f"chart.css line {sec.get_start_location().lines + 1}: {e.message}", flush=True))
        prov.load_from_path(f"{HERE}/chart.css")
        Gtk.StyleContext.add_provider_for_display(display, prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        win.add_css_class("cm")
        self.cm_night = None
        self.dusk = -1e9, False
        self.theme()

    def theme(self):
        """Light by day, dark at night, or always one of them: the same choice as for the map."""
        night = self.map_dark()
        if night == self.cm_night:
            return
        self.cm_night = night
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK if night else Adw.ColorScheme.FORCE_LIGHT)
        look.use("night" if night else "day")
        self.win.remove_css_class("day" if night else "night")
        self.win.add_css_class("night" if night else "day")

        def anew(w):
            if isinstance(w, Gtk.DrawingArea):
                Gtk.DrawingArea.queue_draw(w)
            c = w.get_first_child()
            while c:
                anew(c)
                c = c.get_next_sibling()
        anew(self.win)

    def set_look(self, key, value):
        super().set_look(key, value)
        if key == "map_colours":
            self.theme()

    # ------------------------------------------------------------------ the pages this layout has more of
    def build_pages(self):
        self.cm_pages, self.cm_ends = {}, {}        # name: page; name of a page: what stands at the end of the tabs with it
        super().build_pages()
        for name, page in self.cm_pages.items():
            page.add_css_class("page")
            self.stack.add_named(page, name)

    # ------------------------------------------------------------------ the frame
    def lay_out(self):
        strip, sections = self.build_topbar(), self.build_sections()
        self.stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.stack.set_vhomogeneous(False)              # a page's size is its own affair, not that of the whole window
        self.stack.set_hhomogeneous(False)
        self.cm_snug = Snug(self.toasts, lambda s, need, room: s < 1 and print(f"page {self.stack.get_visible_child_name()}: {need[0]} x {need[1]}, room for {room[0]} x {room[1]}, drawn at {s:.2f}", flush=True))
        self.cm_work = vbox(self.build_tabs(), self.cm_snug, spacing=0, vexpand=True)
        bands = vbox(self.build_alarm_bar(), self.build_area_banner(), spacing=0, valign=Gtk.Align.START)
        self.cm_bands = bands
        for b in (self.alarm_bar, self.area_banner):
            b.connect("notify::visible", lambda *_: self.place_bands())
        root = Gtk.Overlay(child=vbox(strip, self.cm_work, sections, spacing=0))
        root.add_overlay(bands)
        self.place_bands()
        self.stack.connect("notify::visible-child-name", lambda *_: self.show_where())
        self.show_where()
        upright.follow(self.win, self.turned)
        return root

    def make_compass(self):
        return Tape(self)

    def build_topbar(self):
        """The strip. gridsquare.py and the page_ files write into these by their names."""
        self.compass = self.make_compass()
        self.my_grid, self.my_grid_x = L("------", "num", wrap=False), L("", "num height", wrap=False)
        self.my_sub = L("Waiting for GPS", "sm place", wrap=False, ellipsize=3)
        self.spd_lbl, self.spd_unit = L("0", "num l", wrap=False, valign=Gtk.Align.BASELINE), L("km/h", "unit", wrap=False, valign=Gtk.Align.BASELINE)
        self.chip_wx = IconLabel(None, "", "num", halign=Gtk.Align.CENTER)
        self.chip_bat, self.chip_net = IconLabel("battery_full", "", "num"), IconLabel("wifi", "", "num")
        self.chip_net.lbl.set_visible(False)
        self.cm_sats = IconLabel("satellite_alt", "–", "num")
        self.clock_loc, self.clock_utc = L("", "num l", wrap=False), L("", "sm", wrap=False)
        # written by gridsquare.py and the page_ files, shown here in other places
        self.hdg_lbl, self.tgt_lbl = L(), IconLabel()
        self.chip_alert, self.chip_gps = Gtk.Button(), Gtk.Button()

        def cell(child, width, do=None, **kw):
            b = child if do is None else Gtk.Button(child=child)
            if do:
                b.connect("clicked", lambda *_: do())
            c = Gtk.Box(css_classes=["cell"], **kw)
            c.set_size_request(width, -1)
            b.set_hexpand(True)
            c.append(b)
            c.set_hexpand(bool(kw.get("hexpand")))          # said outright, or it takes over what is in it
            return c
        pos = vbox(hbox(self.my_grid, self.my_grid_x, spacing=9), self.my_sub, spacing=0, valign=Gtk.Align.CENTER)
        speed = hbox(self.spd_lbl, self.spd_unit, spacing=5, halign=Gtk.Align.CENTER)
        self.cm_gps_cell = cell(hbox(self.cm_sats, halign=Gtk.Align.CENTER), 64, self.open_gps)
        self.cm_bat_time = L("", "sm", wrap=False, xalign=0.5, visible=False)
        self.cm_bat_cell = cell(hbox(self.chip_bat, self.cm_bat_time, spacing=8, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER), 126, lambda: self.go_page("system"))
        self.cm_cam_cell = cell(rec_sign(), 44, lambda: self.go_page("cam"), visible=False)
        self.cm_cam_cell.add_css_class("lost")
        least = Gtk.Overlay(child=hbox(cell(self.chip_wx, 100, lambda: self.go_page("weather")), self.cm_gps_cell, self.cm_bat_cell, self.cm_cam_cell,
                                       cell(hbox(self.chip_net, halign=Gtk.Align.CENTER), 44, lambda: self.go_page("system")), spacing=0))
        least.add_overlay(self.cx_stop_key())           # Stop covers them while a radio sends
        self.cm_clock = hbox(self.clock_loc, self.clock_utc, spacing=10, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        bar = hbox(cell(pos, 150, self.copy_grid), cell(self.compass, 150, hexpand=True), cell(speed, 112, lambda: self.go_page("system")), least,
                   cell(self.cm_clock, 140), spacing=0, cls="strip frame")
        self.cm_cells = [(c, c.get_size_request()[0]) for box in (bar, least.get_child()) for c in kids(box) if c is not least]
        return Gtk.WindowHandle(child=bar)

    def turned(self, up):
        """The frame, when the screen is held upright: narrower cells, the words of the sections below their signs, and what stands at the end of the tabs in a row of its own."""
        for (c, wide), narrow in zip(self.cm_cells, (150, 110, 92, 86, 84, 56, 72, 44, 40)):
            c.set_size_request(narrow if up else wide, -1)
        self.cm_clock.set_orientation(Gtk.Orientation.VERTICAL if up else Gtk.Orientation.HORIZONTAL)
        self.cm_clock.set_spacing(0 if up else 10)
        for b in self.cm_sections.values():
            b.get_child().set_orientation(Gtk.Orientation.VERTICAL if up else Gtk.Orientation.HORIZONTAL)
            b.get_child().set_spacing(1 if up else 10)
            b.get_child().set_valign(Gtk.Align.CENTER)
        take(self.alert_badge)      # the number of warnings: beside the word, or on the sign where the word is below it
        self.alert_badge.set_halign(Gtk.Align.END if up else Gtk.Align.FILL)
        self.alert_badge.set_valign(Gtk.Align.START if up else Gtk.Align.CENTER)
        (self.cm_weather_sign.add_overlay if up else self.cm_sections["weather"].get_child().append)(self.alert_badge)
        for w in dict.fromkeys(self.cm_ends.values()):
            take(w)
            (self.cm_tabs_below if up else self.cm_tabs).append(w)
            w.set_margin_start(20 if up else 0)
            w.set_hexpand(up)
            w.get_first_child().set_hexpand(up)
        if upright.phone or self.ph_on:
            self.ph_turn(upright.phone)
        self.show_where()

    def copy_grid(self):
        text = to_grid(*self.me, 8) if self.me else ""
        if self.me:
            self.win.get_clipboard().set(text)
            self.toast(f"Copied {text}")

    def build_sections(self):
        bar = hbox(spacing=0, cls="sections frame")
        self.cm_mob = Gtk.Button(label="MOB", css_classes=["mob"])
        self.cm_mob.connect("clicked", lambda *_: self.on_mob_key())
        bar.append(self.cm_mob)
        six = Gtk.Box(homogeneous=True, hexpand=True)
        bar.append(six)
        self.cm_sections = {}
        for name, word, icon, _ in SECTIONS:
            kids = hbox(Gtk.Image(icon_name=sym(icon)), L(word, wrap=False), spacing=10, halign=Gtk.Align.CENTER)
            if name == "weather":
                sign = kids.get_first_child()
                kids.remove(sign)
                self.cm_weather_sign = Gtk.Overlay(child=sign)
                kids.prepend(self.cm_weather_sign)
                self.alert_badge = L("", "count", wrap=False, valign=Gtk.Align.CENTER, visible=False)
                kids.append(self.alert_badge)
            b = Gtk.ToggleButton(child=kids)
            b.connect("clicked", lambda _b, n=name: self.on_section(n))
            self.cm_sections[name] = b
            six.append(b)
        self.cm_side_only = []
        if tabkeys():
            kb = icon_button("keyboard", "On-screen keyboard", "side-key")
            kb.connect("clicked", lambda *_: spawn([f"{HOME}/.local/bin/tabkeys"]))
            bar.append(kb)
            self.cm_side_only = [kb]
        self.cm_dim = icon_button("dark_mode", "Dim, warm screen", "side-key", toggle=True)
        self.cm_dim.connect("clicked", lambda *_: spawn([f"{HOME}/.local/bin/night-mode"]))
        bar.append(self.cm_dim)
        state = Gio.File.new_for_path(f"{HOME}/.cache/night-mode.state")        # there while the screen is dim, whoever dimmed it
        self.cm_dim_watch = state.monitor_file(Gio.FileMonitorFlags.NONE, None)
        self.cm_dim_watch.connect("changed", lambda *_: self.cm_dim.set_active(state.query_exists(None)))
        self.cm_dim.set_active(state.query_exists(None))
        self.fs_btn = icon_button("fullscreen", "Full screen", "side-key", toggle=True)
        self.fs_btn.connect("toggled", lambda b: self.win.fullscreen() if b.get_active() else self.win.unfullscreen())
        bar.append(self.fs_btn)
        return bar

    def build_tabs(self):
        self.cm_tabs = hbox(spacing=0, cls="tabs")
        self.nav_btns, self.cm_tab_of, self.cm_section_of = {}, {}, dict(SECTION_OF)
        for name, _, _, tabs in SECTIONS:
            for page, word in tabs:
                b = Gtk.ToggleButton(label=word)
                if page == "warnings":
                    self.cm_warn_count = L("", "count", wrap=False, valign=Gtk.Align.CENTER, visible=False)
                    b.set_child(hbox(L(word, wrap=False), self.cm_warn_count, spacing=8))
                b.connect("clicked", lambda _b, p=page: self.go_page(p))
                self.cm_tab_of[b] = name
                self.cm_tabs.append(b)
                if page == "wxmap":
                    b.add_css_class("door")         # a door to the map, not a page
                else:
                    self.nav_btns[page] = b
        self.cm_tabs.append(Gtk.Box(hexpand=True))
        for w in dict.fromkeys(self.cm_ends.values()):
            self.cm_tabs.append(w)
        self.cm_tabs_below = hbox(spacing=0, cls="tabs", halign=Gtk.Align.FILL, visible=False)
        return vbox(self.cm_tabs, self.cm_tabs_below, self.make_phone_row(), spacing=0)

    def on_section(self, name):
        """Its last tab; its first one when it is open already."""
        tabs = [p for p, _ in dict((s[0], s[3]) for s in SECTIONS)[name]]
        if self.cm_section_of.get(self.stack.get_visible_child_name()) == name:
            page = tabs[0]
            if name == "map":
                self.map_again()
        else:
            page = (self.state.get("cm_tab") or {}).get(name, tabs[0])
        self.go_page(page if page in self.nav_btns else tabs[0])
        self.show_where()

    def go_page(self, name):
        if name == "wxmap":
            self.go_page("map")
            self.set_layer("wxmap", True)
            return
        self.on_nav(name if name in self.nav_btns else "map")

    def on_nav(self, name):
        super().on_nav(name)
        self.show_where()

    def show_where(self):
        """The section and the tab that are open, however the page was opened."""
        page = self.stack.get_visible_child_name() or "map"
        here = self.cm_section_of.get(page, "map")
        for name, b in self.cm_sections.items():
            b.set_active(name == here)
        for b, name in self.cm_tab_of.items():
            b.set_visible(name == here and self.cm_tab_there(b, page))
            b.set_active(self.cm_tab_now(page) is b)
        self.cm_tabs.set_visible(here != "map")
        for w in self.cm_ends.values():
            w.set_visible(w is self.cm_ends.get(page))
        self.cm_tabs_below.set_visible(upright.now and here != "map" and page in self.cm_ends)
        self.ph_show(page, here)
        if here != "map":
            self.state.setdefault("cm_tab", {})[here] = page

    def on_mob_key(self):
        """One touch marks the spot; with one marked already, it only shows it: the first mark is the one that counts."""
        if self.nav.mob:
            self.go_page("map")
            self.cm_want("mob", False)              # on top of whatever was opened over it
            self.cm_want("mob", True)
            self.map.set_center(self.nav.mob["lat"], self.nav.mob["lon"], max(self.map.zoom, 15))
            self.update_navchips()
        else:
            self.on_mob()

    # ------------------------------------------------------------------ alarms and warnings
    def build_alarm_bar(self):
        super().build_alarm_bar()                   # makes the parts
        silence, up = self.silence_btn, self.alarm_bar.get_last_child()
        for w in (self.alarm_lbl, silence, up):
            take(w)
        css(silence, "first")
        css(up, "")
        self.cm_alarm_title, self.cm_alarm_more = L("", "title", wrap=False, ellipsize=3), upright.by_shape(L("", wrap=False, ellipsize=3), lambda w: (w.set_wrap(upright.phone), w.set_lines(3 if upright.phone else -1)))
        icon = Gtk.Image(icon_name=sym("anchor"), pixel_size=52, margin_start=24)
        up.set_margin_end(16)
        for b in (silence, up):
            b.set_valign(Gtk.Align.CENTER)
        self.alarm_bar = upright.Columns(hbox(icon, vbox(self.cm_alarm_title, self.cm_alarm_more, spacing=2, hexpand=True, valign=Gtk.Align.CENTER), spacing=20, hexpand=True),
                                         hbox(silence, up, spacing=20), spacing=20, narrow=4, phone_only=True, css_classes=["alarm"], visible=False)
        seen = Gtk.GestureClick(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        seen.connect("pressed", lambda *_: self.stop_flashing())
        self.alarm_bar.add_controller(seen)
        self.cm_flash = 0
        return self.alarm_bar

    def build_area_banner(self):
        super().build_area_banner()
        ok = self.area_banner.get_last_child()
        take(self.area_msg)
        take(ok)
        css(ok, "ok")
        css(self.area_msg, "title")
        self.area_msg.set_ellipsize(3)
        upright.by_shape(self.area_msg, lambda w: (w.set_wrap(upright.phone), w.set_lines(4 if upright.phone else -1)))
        self.area_banner = hbox(Gtk.Image(icon_name=sym("warning"), pixel_size=30, margin_start=20), self.area_msg, ok,
                                spacing=14, cls="warning", visible=False)
        return self.area_banner

    def place_bands(self):
        """An alarm lies over the strip, a warning below it; the work area starts lower, so neither hides anything."""
        alarm = self.alarm_bar.get_visible()
        self.cm_bands.set_margin_top(0 if alarm else STRIP + 1)
        self.cm_work.set_margin_top((ALARM - STRIP if alarm else 0) + ((WARNING_PHONE if upright.phone else WARNING) if self.area_banner.get_visible() else 0))
        loud = bool(self.area_event and (self.area_event[0].get("loud") or self.area_event[0].get("parked")))
        (self.area_banner.add_css_class if loud else self.area_banner.remove_css_class)("loud")
        if alarm and not self.cm_flash:
            self.alarm_bar.remove_css_class("flash")
            self.cm_flash = GLib.timeout_add(500, steady(self.flash))
        elif not alarm:
            self.stop_flashing()

    def flash(self):
        b = self.alarm_bar
        (b.remove_css_class if b.has_css_class("flash") else b.add_css_class)("flash")
        return True

    def stop_flashing(self):
        """Touched, or over: it stays plain red as long as the cause is there."""
        if self.cm_flash > 0:
            GLib.source_remove(self.cm_flash)
        self.cm_flash = -1 if self.alarm_bar.get_visible() else 0
        self.alarm_bar.remove_css_class("flash")

    def update_navchips(self):
        super().update_navchips()
        if self.nav.anchor_alarm:
            st = self.nav.anchor_state
            head, _, rest = st["msg"].partition(": ")
            self.cm_alarm_title.set_text(head.capitalize())
            self.cm_alarm_more.set_text("The alarm sound is not playing. " * bool(st.get("sound_failing")) + rest + " Silenced for now." * bool(st["silenced"]))
        afloat = self.nav.mob or self.picker.mode == "boat" or self.state.get("base") == "marine"
        (self.cm_mob.add_css_class if afloat else self.cm_mob.remove_css_class)("afloat")

    # ------------------------------------------------------------------ what the strip says
    def show_clock(self, now):
        self.clock_loc.set_text(time.strftime("%H:%M", time.localtime(now)))
        self.clock_utc.set_text(time.strftime("%H:%MZ", time.gmtime(now)))
        if self.stack.get_visible_child_name() == "radio":
            self.cm_show_cycle()
        self.theme()

    def show_speed(self, known):
        knots = self.state.get("base") == "marine" or self.picker.mode == "boat"
        v, unit = units.speed(self.speed or 0, knots)
        knots = unit == "kn"
        self.spd_unit.set_text(unit)
        self.spd_lbl.set_text("–" if not known else "0" if v < (0.8 if knots else 1.5) else f"{v:.1f}" if knots else f"{v:.0f}")

    def update_heading(self):
        self.compass.refresh()

    def tick_gps(self):
        on = super().tick_gps()
        level = self.trust_now[0]
        lost = self.gps_lost or level == "none"
        self.cm_sats.set_text("lost" if lost else "weak" if level in ("weak", "doubtful") else str(self.sats or "–"))
        for c, yes in (("lost", lost and self.fix_at is not None), ("weak", not lost and level in ("weak", "doubtful"))):
            (self.cm_gps_cell.add_css_class if yes else self.cm_gps_cell.remove_css_class)(c)
        return on

    def refresh_topbar(self):
        super().refresh_topbar()
        self.cm_cam_cell.set_visible(hasattr(self, "cam") and self.cam.on)
        wx = self.chip_wx.lbl.get_text()
        self.chip_wx.set_text(wx.replace("°C", "°").replace(" · ", "  "))
        try:
            pct = int(self.chip_bat.lbl.get_text().rstrip("%"))
        except ValueError:
            pct = 100
        self.chip_bat.set_text(str(pct))
        left = battery.words(self.bat_hours) if pct < 99 or self.on_battery else ""
        self.cm_bat_time.set_text(left)
        self.cm_bat_time.set_visible(bool(left) and not upright.now)
        if self.saver:
            self.chip_bat.img.set_from_icon_name(sym("battery_saver"))
        flat = self.chip_bat.has_css_class("bad") or self.chip_bat.has_css_class("warn")       # not charging
        for c, yes in (("lost", flat and pct <= 10), ("weak", flat and 10 < pct <= 20)):
            (self.cm_bat_cell.add_css_class if yes else self.cm_bat_cell.remove_css_class)(c)
        for w in (self.chip_bat, self.chip_net):
            for c in ("good", "warn", "bad"):
                w.remove_css_class(c)
        n = len(self.weather.alerts_here(*self.home()))
        self.alert_badge.set_text(str(n))


def make(Dashboard):
    """The program with its frame. (A function, because gridsquare.py is the main program and can't be imported twice.)"""
    class ChartDashboard(Connected, SchedulePage, ChartShell, PhoneFrame, ChartMap, RadiosPage, ChartRadio, ChartWeather, ChartAmateur, ChartLibrary, ChartTablet, Dashboard):
        pass
    return ChartDashboard
