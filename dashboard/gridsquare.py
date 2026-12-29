#!/usr/bin/env python3
"""Dashboard — one touch screen for the truck, the trail and the boat.

Map (offline street/topo, search, routing, waypoints, tracks, anchor alarm, MOB, live layers),
Radio (rig, decodes, PSK Reporter, APRS, propagation), Log (QSOs, POTA), Weather (ECCC, marine, tides),
Docs (offline Kiwix library) and System (power, heater, GPS, SDR, settings).
Works offline; anything online fills in when there is internet.
"""
import glob
import json
import math
import os
import signal
import sys
import time
import warnings

warnings.filterwarnings("ignore", category=DeprecationWarning)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gi  # noqa: E402
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

import aprs  # noqa: E402
import battery  # noqa: E402
import blackbox  # noqa: E402
import gpstrust  # noqa: E402
import mesh  # noqa: E402
import sats  # noqa: E402
import store  # noqa: E402
import feeds  # noqa: E402
import icons  # noqa: E402
import lastheard  # noqa: E402
import logbook  # noqa: E402
import nav  # noqa: E402
import radio  # noqa: E402
import wx  # noqa: E402
import wxgrid  # noqa: E402
from engine import GPS, Compass  # noqa: E402
from geo import compass_point, dist_bearing, fmt_latlon, km_apart, to_grid  # noqa: E402
from page_docs import DocsPage  # noqa: E402
from page_log import LogPage  # noqa: E402
from page_map import BAND_NAMES, WINDOWS, MapPage  # noqa: E402
from page_radio import RadioPage  # noqa: E402
from page_prop import PropPage  # noqa: E402
from page_data import DataLayers  # noqa: E402
from page_hazards import HazardPage  # noqa: E402
import datalayers  # noqa: E402
import units  # noqa: E402
import update  # noqa: E402
from rounds import RoundsKeys  # noqa: E402
from tips import TipsKeys  # noqa: E402
from page_sdr import SdrPage  # noqa: E402
from page_signals import SignalPage  # noqa: E402
from page_search import SearchBox  # noqa: E402
from page_tracks import TrackPage  # noqa: E402
from page_freqs import FreqPage  # noqa: E402
from page_system import SystemPage  # noqa: E402
from page_downloads import DownloadsPage  # noqa: E402
from page_gps import GpsPage  # noqa: E402
from page_fuel import FuelPage  # noqa: E402
from page_cam import CamPage  # noqa: E402
from page_saver import SaverPage  # noqa: E402
from page_voice import SpokenAsk  # noqa: E402
from page_going import GoingOn  # noqa: E402
from page_guide import GuidePage  # noqa: E402
from page_los import LosPage  # noqa: E402
from page_measure import MeasurePage  # noqa: E402
from page_satellite import SatellitePage  # noqa: E402
from page_azimuth import AzimuthPage  # noqa: E402
from page_ask import AskPage  # noqa: E402
from page_weather import WeatherPage  # noqa: E402
from page_vhf import VhfWeather  # noqa: E402
from page_wxmap import WeatherMap  # noqa: E402
from picture import Hurry  # noqa: E402
import smallwin  # noqa: E402
from ui import CSS, HOME, IconLabel, L, button, face, hbox, icon_button, spawn, steady, tabkeys, two_taps, vbox  # noqa: E402
from wmm import WMM  # noqa: E402

STATE = f"{HOME}/.config/gridsquare.json"
SETTINGS = f"{HOME}/.config/truck-dashboard.json"
CACHE = feeds.CACHE
TRYING = f"{CACHE}/layout-start.json"
PAGES = [("map", "Map", "map"), ("radio", "Radio", "radio"), ("log", "Log", "edit_note"), ("weather", "Weather", "partly_cloudy_day"),
         ("sdr", "SDR", "graphic_eq"), ("freqs", "Freqs", "format_list_bulleted"), ("docs", "Docs", "menu_book"),
         ("ask", "Ask", "forum"), ("downloads", "Downloads", "download"), ("system", "System", "settings")]
EXTRA_CSS = """
windowcontrols button { min-width: 46px; min-height: 46px; padding: 0; }
windowcontrols button image { -gtk-icon-size: 20px; }
.guide-arrow { -gtk-icon-size: 60px; color: #f5a742; min-width: 64px; }
.guide-dist { font-size: 29px; font-weight: 700; font-feature-settings: "tnum"; }
.guide-text { font-size: 20px; font-weight: 600; }
.guidecard { padding: 12px 18px; }
.ask-answer { font-size: 19px; }
.big-entry { min-height: 48px; font-size: 18px; }
"""


class Dashboard(Adw.Application, RoundsKeys, TipsKeys, AskPage, AzimuthPage, DownloadsPage, FuelPage, SpokenAsk, CamPage, SaverPage, GpsPage, GoingOn, GuidePage, LosPage, MeasurePage, SatellitePage, MapPage, SearchBox, TrackPage, RadioPage, PropPage, DataLayers, HazardPage, LogPage, WeatherPage, DocsPage, SystemPage, SdrPage, SignalPage, FreqPage,
                WeatherMap, VhfWeather):
    layout = "cards"

    def __init__(self):
        # TD_TOUR: separate test instance that walks every page, saves screenshots, and changes nothing
        self.testing = bool(os.environ.get("TD_TOUR"))
        self.hurry = (lambda *_: None) if self.testing else Hurry()
        super().__init__(application_id="local.gridsquare.test" if self.testing else "local.gridsquare",
                         flags=Gio.ApplicationFlags.NON_UNIQUE if self.testing else Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.me = None
        self.sondes = {}
        self.course = self.speed = self.alt = self.sats = None
        self.fix = "no GPS"
        self.selected = None
        self.sel_kind = self.sel_obj = None
        self.highlight = None
        self.stations = []
        self.heat = {}
        self.prop = {}
        self.route = None
        self.goal = None            # (place, kind, object): what was selected when the route was made
        self.trip = None            # voicenav.Trip while guiding
        self.follow = False
        self.on_battery = False
        self.alt_shown = None
        self.time_left, self.bat_hours, self.bat_told = battery.TimeLeft(), None, False
        self.psk_reports = []
        self.psk_target = None
        self.listen_status = {"wsjtx": "WSJT-X: starting", "js8": "JS8Call: starting"}
        self.fix_at = None          # monotonic time of the last real GPS position
        self.gps_lost = self.lost_told = False
        self.sim = None
        self.state_due = None       # pending save of the screen state
        self.state = store.read_json(STATE, {}, precious=True)
        if self.testing:                    # a test picture never shows where the user is or has been
            lat, lon = (float(v) for v in os.environ.get("TD_TOUR_POS", "43.6532,-79.3832").split(";")[0].split(","))
            self.state.update({"lat": lat, "lon": lon, "zoom": 13, "recent_places": [], "last_me": None, "last_me_at": 0})
        self.state_file = store.Later(STATE)
        self.time_left.watts = self.state.get("bat_watts")
        units.use(self.state)
        self.state_saved = json.dumps(self.state)
        self.settings = store.read_json(SETTINGS, {}, precious=True)
        if not self.settings.get("callsign"):
            self.settings["callsign"] = "N0CALL"  # generic placeholder until the user sets theirs
        defaults = (("grid", True), ("spots", True), ("paths", True), ("heat", False), ("psk", True),
                    ("greyline", False), ("muf", False), ("pota", False), ("aircraft", False), ("ships", True),
                    ("tides", True), ("seamark", False), ("radar", False), ("lightning", False), ("wxmap", False),
                    ("aprs", False), ("waypoints", True), ("hillshade", False), ("contours", False), ("slope", False), ("rings", False), ("ruler", True), ("reach", False), *((k, k == "lanes") for k in datalayers.FROM), ("areas", True), ("hazards", True), ("path", True), ("mine", True), ("mesh", True), ("sats", False), ("sondes", True))
        self.layers = {k: self.state.get(f"layer_{k}", d) for k, d in defaults}
        self.db = radio.SpotDB()
        self.db_seen = -1
        try:
            self.wmm = WMM()
        except Exception:
            self.wmm = None
        self.decl_cache = (None, 0.0)
        self.feed_dirty = False
        self.psk = feeds.PSKReporter()
        self.forecast = wxgrid.Forecast(self)
        self.wx_reports = []        # weather measured nearby, received by radio
        self.nav = nav.Nav(self)
        self.logbook = logbook.Logbook(self)
        self.logbook.on_change = lambda: GLib.idle_add(self.on_log_change)
        self.init_gps()
        self.init_prop()
        self.init_data()
        self.init_hazards()

    # ------------------------------------------------------------------ persistence / helpers
    def save_state(self):
        """Remember map position, layers and so on. Called constantly, so it is written every 15 s at most."""
        if not self.state_due:
            self.state_due = GLib.timeout_add_seconds(15, self.write_state, False)

    def write_state(self, now=True):
        """now=False: in the background."""
        self.state_due = None
        self.state.update({"lat": self.map.lat, "lon": self.map.lon, "zoom": self.map.zoom,
                           "band": BAND_NAMES[self.band_dd.get_selected()], "window": self.win_dd.get_selected()})
        self.state.update({f"layer_{k}": v for k, v in self.layers.items()})
        text = json.dumps(self.state)
        if text != self.state_saved:
            self.state_saved = text
            self.state_file.put(self.state)
        if now and not self.state_file.flush():
            self.state_saved = None             # try again next time
        return False

    def save_settings(self):
        if not store.write_json(SETTINGS, self.settings, precious=True, private=True):
            self.toast("Couldn't save the settings. Is the disk full?")

    def declination(self):
        pos = self.me or (self.map.lat, self.map.lon)
        key = (round(pos[0], 1), round(pos[1], 1))
        if self.decl_cache[0] != key and self.wmm:
            self.decl_cache = (key, self.wmm.declination(*pos))
        return self.decl_cache[1]

    def layer_on(self, k):
        return self.layers.get(k, False)

    def feed_centre(self):
        return (self.map.lat, self.map.lon) if hasattr(self, "map") else (43.65, -79.38)       # at the very first start there is no map yet

    def wx_home(self):
        """(lat, lon, country, name) of the weather that counts for us: where we are; without GPS for a day (or ever) the place chosen on the Weather page."""
        p = self.state.get("wx_place")
        if p and not self.me and not (self.state.get("last_me") and time.time() - self.state.get("last_me_at", 0) < 86400):
            return p["lat"], p["lon"], p.get("cc") or "", ", ".join(x for x in (p["title"], p.get("region")) if x)
        return *self.home(), "", ""

    def home(self):
        """Where we are: the GPS position, or the last one known, or (never had one) the place chosen for the weather, or what the map shows."""
        p = self.state.get("wx_place")
        return self.me or tuple(self.state.get("last_me") or ((p["lat"], p["lon"]) if p else self.feed_centre()))

    def aprs_area(self):
        """(lat, lon, km): around where the tablet is, not around what the map shows. From any thread."""
        return *self.home(), self.state.get("aprs_km", aprs.RANGE_KM[0])

    def feed_box(self):
        """The area on screen, rounded outwards to whole degrees. Safe to call from any thread."""
        s, w, n, e = self.map.bounds_now
        q = lambda a, f: math.floor(a) if f else math.ceil(a)  # noqa: E731
        return [[max(-90, q(s, 1) - 1), max(-180, q(w, 1) - 1)], [min(90, q(n, 0) + 1), min(180, q(e, 0) + 1)]]

    def feed_updated(self):
        if not self.feed_dirty:
            self.feed_dirty = True
            GLib.timeout_add(1000, self._feed_redraw)

    def _feed_redraw(self):
        self.feed_dirty = False
        self.map.refresh_soon()
        if self.sel_kind in ("ship", "plane", "aprs"):
            self.update_info()
        return False

    def launch(self, desktop_id):
        try:
            info = Gio.DesktopAppInfo.new(desktop_id)
            if info:
                info.launch([], None)
                return
        except Exception:
            pass
        self.toast(f"Can't find {desktop_id}")

    def toast(self, text):
        blackbox.note("toast", text=text)
        t = Adw.Toast(title=GLib.markup_escape_text(text), timeout=4 + len(text) // 30)
        t.set_custom_title(Gtk.Label(label=text, wrap=True, lines=2, ellipsize=3, xalign=0, max_width_chars=52, margin_top=6, margin_bottom=6))       # a long one goes on in a second line
        self.toasts.add_toast(t)

    def offer(self, text, key, go):
        """A message with a key on it, there for half a minute."""
        blackbox.note("offer", text=text)
        t = Adw.Toast(title=GLib.markup_escape_text(text), timeout=30, button_label=key)
        t.set_custom_title(Gtk.Label(label=text, wrap=True, lines=3, ellipsize=3, xalign=0, max_width_chars=52, margin_top=6, margin_bottom=6))
        t.connect("button-clicked", lambda _t: go())
        self.toasts.add_toast(t)

    # ------------------------------------------------------------------ UI
    def do_activate(self):
        if getattr(self, "win", None):
            self.win.present()
            return
        try:
            self.start_up()
        except Exception:
            if self.layout == "cards" or self.testing:
                raise
            sys.excepthook(*sys.exc_info())     # note why, and come back with the safe start
            tries(2, f"{sys.exc_info()[0].__name__}: {sys.exc_info()[1]}"[:200])
            os.execv(sys.executable, [sys.executable, os.path.abspath(__file__)])

    def dress(self, win, display):
        """Colours and style sheet."""
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        prov = Gtk.CssProvider()
        prov.load_from_string(CSS + EXTRA_CSS)
        Gtk.StyleContext.add_provider_for_display(display, prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        win.add_css_class("td")

    def start_up(self):
        icons.install(Gdk.Display.get_default())
        win = Adw.ApplicationWindow(application=self, title="Dashboard", default_width=1280,
                                    default_height=800)
        self.win = win
        self.dress(win, Gdk.Display.get_default())
        touched = Gtk.EventControllerLegacy(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        touched.connect("event", lambda *_: (self.saver_touch(), self.hurry()) and None)           # a finger on the screen: something will move
        win.add_controller(touched)
        self.build_pages()
        win.set_content(self.lay_out())
        win.maximize()
        if not self.testing:                # the pictures of test runs are measured above the taskbar
            self.fs_btn.set_active(True)
        win.present()
        self.start_services()
        if hasattr(self, "first_start"):
            GLib.idle_add(self.first_start)
        if self.layout == "cards" and not self.testing:
            before = update.mine() and update.earlier()
            if before and before != update.mine():
                self.offer(f"This is the safe start: version {update.mine()} didn't start as usual. Map and directions work.", f"Go back to {before}", self.start_as_before)
            else:
                self.offer("This is the safe start, because the dashboard couldn't start as usual. Map and directions work.", "Start as usual", self.start_as_usual)
        elif hasattr(self, "daily_version") and not self.testing:
            GLib.timeout_add_seconds(3600, steady(self.daily_version))
            GLib.timeout_add_seconds(180, lambda: steady(self.daily_version)() and False)

    def start_as_before(self):
        update.back()
        self.start_as_usual()

    def start_as_usual(self):
        tries(0)
        self.start_again("The dashboard starts again.")

    def build_pages(self):
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=120,
                               vexpand=True, hexpand=True)
        self.toasts = Adw.ToastOverlay(child=self.stack)
        builders = {"map": self.build_map_page, "radio": self.build_radio_page, "log": self.build_log_page,
                    "weather": self.build_weather_page, "sdr": self.build_sdr_page, "freqs": self.build_freqs_page, "docs": self.build_docs_page, "ask": self.build_ask_page,
                    "downloads": self.build_downloads_page, "system": self.build_system_page}
        for name, title, icon in PAGES:
            pg = builders[name]()
            if isinstance(pg, Gtk.ScrolledWindow):     # never let one wide page push the window off screen
                pg.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            pg.add_css_class("page")
            self.stack.add_named(pg, name)
        gps = self.build_gps_page()         # opened from the GPS sign, not in the page list
        if isinstance(gps, Gtk.ScrolledWindow):
            gps.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        gps.add_css_class("page")
        self.stack.add_named(gps, "gps")
        prop = self.build_prop_page()       # opened from the Radio page
        if isinstance(prop, Gtk.ScrolledWindow):
            prop.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        prop.add_css_class("page")
        self.stack.add_named(prop, "prop")
        azimuth = self.build_azimuth_page()
        azimuth.add_css_class("page")
        self.stack.add_named(azimuth, "azimuth")
        signals = self.build_signal_page()  # opened from the SDR and Freqs pages
        signals.add_css_class("page")
        self.stack.add_named(signals, "signals")

    def lay_out(self):
        """What the window holds: the page list, the top bar and the pages."""
        content = vbox(self.build_topbar(), self.build_alarm_bar(), self.build_area_banner(), self.toasts, spacing=0, hexpand=True)
        return hbox(self.build_rail(), content, spacing=0)

    def start_services(self):
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            GLib.unix_signal_add(GLib.PRIORITY_HIGH, sig, lambda: self.quit() or True)

        # background services
        if not self.testing:            # the test run makes up its own positions
            GPS(self.on_gps).start()
        self.start_gps()
        wl = radio.WSJTXListener(self.db, self.on_listener)
        jl = radio.JS8Listener(self.db, self.on_listener)
        wl.on_log = jl.on_log = lambda adif, src: self.logbook.add_adif(adif, src)
        wl.start()
        jl.start()
        radio.PropData(lambda d: GLib.idle_add(self.on_prop, d)).start()
        self.aircraft = feeds.Aircraft(self)
        self.ships = feeds.Ships(self)
        self.pota = feeds.Pota(self)
        self.tides = feeds.Tides(self)
        self.rig = feeds.Rig(self)
        self.aprs = aprs.APRS(self)
        self.bring_heard()
        self.weather = wx.Weather(self)
        self.sattrack = sats.Tracker(self)
        self.mesh = mesh.Mesh(self)
        for t in (self.aircraft, self.ships, self.pota, self.tides, self.rig, self.aprs, self.weather,
                  self.sattrack, self.mesh, self.forecast, self.reports):
            t.start()
        last = store.read_json(f"{CACHE}/psk_last.json", {})
        self.psk_reports = last.get("reports", [])
        self.psk_target = last.get("target")
        self.map.request_render()
        if self.layers["wxmap"]:
            self.show_weather(True)
        elif self.layers["reach"]:
            self.show_reach(True)
        GLib.timeout_add(1000, steady(self.tick))
        GLib.timeout_add(1000, steady(self.tick_gps))
        GLib.timeout_add(2000, steady(self.refresh_spots))
        GLib.timeout_add_seconds(3, steady(self.refresh_pages))
        self.refresh_spots(force=True)
        self.go_page(os.environ.get("TD_PAGE") or self.state.get("page", "map"))
        if hasattr(self, "cx_begin"):                       # the radios of connectors: the second layout
            steady(self.cx_begin)()
        steady(self.start_going)()
        steady(self.start_cam)()
        steady(self.start_saver)()
        act = Gio.SimpleAction.new("gas", None)             # gapplication action local.gridsquare gas
        act.connect("activate", lambda *_: self.on_gas())
        self.add_action(act)
        act = Gio.SimpleAction.new("stop", GLib.VariantType("(dds)"))       # gapplication action local.gridsquare stop "(43.7, -79.4, 'Name')"
        act.connect("activate", lambda _a, v: self.stop_at(*v.unpack()))
        self.add_action(act)
        act = Gio.SimpleAction.new("goal", GLib.VariantType("(dds)"))       # the same for where the whole trip ends
        act.connect("activate", lambda _a, v: self.set_goal(*v.unpack()))
        self.add_action(act)
        act = Gio.SimpleAction.new("heard", GLib.VariantType("s"))          # what was said into the talk button
        act.connect("activate", lambda _a, v: self.heard(v.unpack()))
        self.add_action(act)
        if self.testing or os.environ.get("TD_MEASURE"):
            import tour
            tour.start(self)

    def bring_heard(self):
        """What was heard before the last restart, and from now on kept every five minutes."""
        got = lastheard.load(self.state.get("last_heard", "always")) if not self.testing else {}
        for mine, kind in ((self.aircraft.planes, "plane"), (self.ships.ships, "ship"), (self.aprs.stations, "aprs")):
            for k, o in got.get(kind, {}).items():
                mine.setdefault(k, o)
        GLib.timeout_add_seconds(300, steady(self.keep_heard))
        GLib.timeout_add_seconds(10, steady(self.move_guessed))

    def keep_heard(self):
        with self.ships.lock, self.aprs.lock:
            groups = {"plane": dict(self.aircraft.planes), "ship": {k: dict(o) for k, o in self.ships.ships.items()}, "aprs": dict(self.aprs.stations)}
        lastheard.save(groups)
        return True

    def move_guessed(self):
        """Estimated positions go on although nothing new comes in."""
        if self.map.guessing and self.map.get_mapped():
            self.map.refresh_soon()
        return True

    def do_shutdown(self):
        """Window closed, logged out or shut down: save everything and stop what must not run on."""
        if hasattr(self, "win"):
            if self.state_due:
                GLib.source_remove(self.state_due)
            for step in (self.end_cam, self.end_going, self.keep_heard, self.write_state, self.nav.save_trip, self.stop_gps, self.sdr_shutdown):
                steady(step)()
        Adw.Application.do_shutdown(self)

    def build_rail(self):
        outer = vbox(spacing=4, cls="rail")
        rail = vbox(spacing=2)
        self.nav_btns = {}
        first = None
        for name, title, icon in PAGES:
            b = Gtk.ToggleButton()
            b.add_css_class("nav")
            img = Gtk.Image(icon_name=icons.sym(icon))
            ov = Gtk.Overlay(child=img)
            if name == "weather":
                self.alert_badge = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.START, margin_start=30,
                                           visible=False)
                self.alert_badge.add_css_class("badge")
                ov.add_overlay(self.alert_badge)
            b.set_child(vbox(ov, Gtk.Label(label=title), spacing=3, valign=Gtk.Align.CENTER))
            if first:
                b.set_group(first)
            else:
                first = b
            b.connect("toggled", lambda btn, n=name: btn.get_active() and self.on_nav(n))
            self.nav_btns[name] = b
            rail.append(b)
        # the page list scrolls if the screen is short, so the window always fits above the taskbar
        sc = Gtk.ScrolledWindow(child=rail, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                vscrollbar_policy=Gtk.PolicyType.AUTOMATIC, propagate_natural_height=False)
        sc.set_overlay_scrolling(True)
        outer.append(sc)
        rail = outer
        kb = icon_button("keyboard", "On-screen keyboard", "small")
        kb.connect("clicked", lambda *_: spawn([f"{HOME}/.local/bin/tabkeys"]))
        night = icon_button("dark_mode", "Night mode (dim, warm screen)", "small")
        night.connect("clicked", lambda *_: spawn([f"{HOME}/.local/bin/night-mode"]))
        self.fs_btn = icon_button("fullscreen", "Full screen", "small", toggle=True)
        self.fs_btn.connect("toggled", lambda b: self.win.fullscreen() if b.get_active() else self.win.unfullscreen())
        for w in (*([kb] if tabkeys() else []), night, self.fs_btn):
            rail.append(w)
        return rail

    def make_compass(self):
        return Compass(self)

    def build_topbar(self):
        bar = hbox(spacing=16, cls="topbar")
        self.compass = self.make_compass()
        self.compass.set_content_width(58)
        self.compass.set_content_height(58)
        bar.append(self.compass)
        self.my_grid = L("------", "grid-big", wrap=False)
        self.my_grid_x = L("", "grid-small", wrap=False, valign=Gtk.Align.BASELINE)
        self.my_sub = L("waiting for GPS…", "dim small", wrap=False, ellipsize=3, max_width_chars=34)
        bar.append(vbox(hbox(self.my_grid, self.my_grid_x, spacing=4), self.my_sub, spacing=0,
                        valign=Gtk.Align.CENTER))
        self.spd_lbl = L("0", "speed", wrap=False)
        self.spd_unit = L("km/h", "unit", wrap=False, valign=Gtk.Align.BASELINE)
        self.hdg_lbl = L("", "dim small", wrap=False, ellipsize=3, max_width_chars=30)
        bar.append(vbox(hbox(self.spd_lbl, self.spd_unit, spacing=4), self.hdg_lbl, spacing=0,
                        valign=Gtk.Align.CENTER, margin_start=8))
        self.tgt_lbl = IconLabel(None, "", "small accent", valign=Gtk.Align.CENTER)
        bar.append(self.tgt_lbl)
        bar.append(Gtk.Box(hexpand=True))
        self.chip_alert = icon_button("warning", "Weather warnings", "chip alert")
        self.chip_alert.set_visible(False)
        self.chip_alert.set_valign(Gtk.Align.CENTER)
        self.chip_alert.connect("clicked", lambda *_: self.go_page("weather"))
        self.chip_gps = icon_button("satellite_alt", "", "chip", label="No GPS")
        self.chip_gps.set_valign(Gtk.Align.CENTER)
        self.chip_gps.connect("clicked", lambda *_: self.open_gps())
        self.chip_wx, self.chip_bat, self.chip_net = (
            IconLabel(i, "", "chip", valign=Gtk.Align.CENTER) for i in ("air", "battery_full", "wifi"))
        self.clock_utc = L("", "clock", wrap=False)
        self.clock_loc = L("", "dim small", wrap=False)
        for w in (self.chip_alert, self.chip_wx, self.chip_gps, self.chip_bat, self.chip_net):
            bar.append(w)
        bar.append(vbox(self.clock_utc, self.clock_loc, spacing=0, valign=Gtk.Align.CENTER))
        bar.append(Gtk.WindowControls(side=Gtk.PackType.END, valign=Gtk.Align.CENTER))
        return Gtk.WindowHandle(child=bar)

    def build_alarm_bar(self):
        """Across the top of every page while the anchor alarm is sounding."""
        self.alarm_lbl = L("", "row-title", wrap=True, hexpand=True, valign=Gtk.Align.CENTER)
        self.silence_btn = button("Silence 2 min", self.on_silence, "pill")
        up = two_taps(button("Raise anchor", None, "pill"), "Tap again to raise", self.on_raise_anchor)
        self.alarm_bar = hbox(self.alarm_lbl, self.silence_btn, up, spacing=10, cls="banner-mob", visible=False,
                              margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
        return self.alarm_bar

    def go_page(self, name):
        if name not in self.nav_btns:
            name = "map"
        self.nav_btns[name].set_active(True)
        self.on_nav(name)

    def on_nav(self, name):
        self.stack.set_visible_child_name(name)
        self.state["page"] = name
        blackbox.note("page", name=name)
        if name == "docs":
            self.docs_opened()
        self.refresh_pages()

    # ------------------------------------------------------------------ timers
    def show_clock(self, now):
        self.clock_utc.set_text(time.strftime("%H:%M:%SZ", time.gmtime(now)))
        self.clock_loc.set_text(time.strftime("%a %b %d · %H:%M local", time.localtime(now)))

    def show_speed(self, known):
        kmh = (self.speed or 0) * 3.6
        self.spd_lbl.set_text("—" if not known else "0" if kmh < 1.5 else f"{kmh:.0f}")     # GPS wander at rest

    def tick(self):
        now = time.time()
        self.show_clock(now)
        self.nav.check_anchor()
        self.check_gps()
        self.update_navchips()
        if self.nav.mob:
            self.map.queue_draw()
        return True

    def check_gps(self):
        """No position for 10 seconds: say so, and stop showing the old speed and course as if they were live."""
        if self.sim or self.fix_at is None:
            return
        age = time.monotonic() - self.fix_at
        lost = age > 10
        if lost:
            self.speed = self.course = None
            self.spd_lbl.set_text("—")
            ago_ = f"{age:.0f} s ago" if age < 120 else f"{age / 60:.0f} min ago"
            self.my_sub.set_text(f"GPS LOST {ago_}" + (", estimating" if self.estimating else ""))
        if lost != self.gps_lost:
            self.gps_lost = lost
            (self.my_sub.add_css_class if lost else self.my_sub.remove_css_class)("poor")
            self.map.queue_draw()
        if self.guiding and (age > 30 if not self.lost_told else not lost):         # a short gap is only shown: each announcement stops the music
            self.lost_told = not self.lost_told
            self.speaker.say(("GPS signal lost. Estimating." if self.estimating else "GPS signal lost.") if self.lost_told else "GPS signal is back.", urgent=True)

    def refresh_pages(self):
        name = self.stack.get_visible_child_name()
        try:
            if name in self.RADIO_PAGES:
                self.refresh_radio()
            elif name == "log":
                self.refresh_log()
            elif name in self.WEATHER_PAGES:
                self.refresh_weather()
            elif name == "system":
                self.refresh_system()
            elif name == "docs":
                self.refresh_docs()
            elif name in self.SDR_PAGES:
                self.refresh_sdr_page()
            self.refresh_topbar()
        except Exception as e:
            import traceback
            traceback.print_exc()
            print("refresh error:", e, file=sys.stderr)
        return True

    def refresh_topbar(self):
        st = feeds.battery_status()
        self.on_battery = not st.get("ac")
        self.show_battery(st)
        pct = st.get("bat_pct")
        self.chip_bat.set_text(f"{pct}%")
        self.chip_bat.set_icon("battery_charging_full" if st.get("ac") else "battery_full")
        for c in ("good", "warn", "bad"):
            self.chip_bat.remove_css_class(c)
        try:
            self.chip_bat.add_css_class("bad" if int(pct) < 20 and not st.get("ac") else
                                        "warn" if int(pct) < 40 and not st.get("ac") else "good")
        except (TypeError, ValueError):
            pass
        on = feeds.Online.ok()
        self.chip_net.set_text("Online" if on else "Offline")
        self.chip_net.set_icon("wifi" if on else "wifi_off")
        self.chip_net.remove_css_class("good" if not on else "warn")
        self.chip_net.add_css_class("good" if on else "warn")
        n = (self.weather.data.get("city") or {}).get("now") or {}
        if n.get("temp") is not None and self.weather.age_h() < 3:      # older than that isn't "now"
            wind = f" · {n.get('dir') or ''} {n['wind']}" if n.get("wind") is not None else ""
            self.chip_wx.set_text(f"{n['temp']:.0f}°C{wind}")
            self.chip_wx.set_visible(True)
        else:
            self.chip_wx.set_visible(False)
        alerts = [a for a in self.weather.alerts() if a.get("here")]
        if alerts:
            a = alerts[0]
            face(self.chip_alert, (a["short"] or a["name"] or "Alert").title()
                 + (f" +{len(alerts) - 1}" if len(alerts) > 1 else ""), "warning")
            (self.chip_alert.remove_css_class if a["type"] == "warning" else self.chip_alert.add_css_class)("minor")
            self.chip_alert.set_visible(True)
        else:
            self.chip_alert.set_visible(False)
        self.alert_badge.set_visible(bool(alerts))

    # ------------------------------------------------------------------ spots
    def on_listener(self, key, text):
        GLib.idle_add(lambda: self.listen_status.__setitem__(key, text) or False)

    def on_prop(self, d):
        self.prop = d
        self.map.queue_draw()
        self.prop_tick()
        return False

    def refresh_spots(self, force=False):
        if not force and self.db.version == self.db_seen and int(time.time()) % 30 > 2:
            return True
        self.db_seen = self.db.version
        band = BAND_NAMES[self.band_dd.get_selected()]
        win = WINDOWS[self.win_dd.get_selected()][1]
        self.stations, self.heat = self.db.latest(win, band)
        if self.sheet_rev.get_reveal_child() and self.sheet_stack.get_visible_child_name() == "list":
            from page_map import LIST_KINDS
            if LIST_KINDS[self.list_dd.get_selected()][0] in ("spots", "near", "aircraft", "ships", "aprs"):
                self.fill_list()
        self.map.queue_draw()
        return True

    # ------------------------------------------------------------------ GPS / heading
    def on_gps(self, m):
        """A message from the GPS receiver, or from the trip simulator ("sim")."""
        sim = bool(m.get("sim"))
        fixed = m["class"] == "TPV" and m.get("mode", 0) >= 2 and "lat" in m and "lon" in m
        rough = fixed and (m.get("eph") or 0) > gpstrust.ROUGH      # too few satellites, mostly indoors: it jumps about
        if rough:
            m = {**m, "speed": None, "track": None}
        if fixed and not sim:           # trip meter, track and MOB only ever use real positions
            self.fix_at = time.monotonic()
            self.nav.on_fix(m["lat"], m["lon"], m.get("speed"), m.get("altMSL", m.get("alt")), rough, m.get("eph"))
            self.on_real_fix(m)
            self.box.fix(m, self.trust_now[0], self.picker.mode)
            if km_apart(m["lat"], m["lon"], *(self.state.get("last_me") or (0, 0))) > 1 + (m.get("eph") or 0) / 1000:
                self.state["last_me"] = [m["lat"], m["lon"]]
                self.state["last_me_at"] = 0
            if time.time() - self.state.get("last_me_at", 0) > 3600:
                self.state["last_me_at"] = time.time()
                self.save_state()
        if self.sim and not sim:
            return False
        if m["class"] == "ERR":
            self.fix = "gpsd not reachable"
        elif m["class"] == "SKY":
            self.sats = m.get("uSat", self.sats)
            self.trust.sats(m)
        elif fixed:
            first = self.me is None
            self.me = (m["lat"], m["lon"])
            self.speed = m.get("speed")
            self.course = m.get("track")
            self.alt = m.get("altMSL", m.get("alt"))
            self.fix = f"{m['mode']}D" + (f" · {self.sats} sats" if self.sats else "")
            g8 = to_grid(*self.me, 8)
            self.my_grid.set_text(g8)
            if self.alt is not None:            # it wanders by a few metres: smoothed
                self.alt_shown = self.alt if self.alt_shown is None or abs(self.alt - self.alt_shown) > 30 else self.alt_shown + (self.alt - self.alt_shown) * 0.05
                self.my_grid_x.set_text(units.height(self.alt_shown, 10 if units.HEIGHT == "ft" else 5))
            if first:
                self.refresh_spots(force=True)
                if "lat" not in self.state:
                    self.map.set_center(*self.me, 10)
            self.show_fix(m)
            if self.follow:
                self.map.follow_to(*self.shown[:2])
            self.map.position_moved()
        elif m["class"] == "TPV":
            self.fix = "no fix"
        self.check_gps()
        if not self.gps_lost:
            # shorter while the bearing to the destination needs the room
            self.my_sub.set_text(fmt_latlon(*self.me, 3 if self.selected else 4) if self.me else self.fix)
            self.show_speed(bool(self.me) and not rough)
        return False

    def moving(self):
        return self.speed is not None and self.speed > 2.0 and self.course is not None

    def target_bearing(self):
        if self.me and self.selected:
            return dist_bearing(*self.me, *self.selected)[1]
        return None

    def update_heading(self):
        hd = self.compass.heading()
        if self.moving():
            self.hdg_lbl.set_text(f"{self.course:.0f}° {compass_point(self.course)}"
                                  + ("" if self.selected else f" · {self.speed * 1.943844:.1f} kn"))
        elif hd is not None:
            self.hdg_lbl.set_text(("" if self.selected else "facing ") + f"{hd:.0f}° {compass_point(hd)}")
        else:
            self.hdg_lbl.set_text("not moving")
        tb = self.target_bearing()
        if tb is not None:
            d = dist_bearing(*self.me, *self.selected)[0]
            ref = self.course if self.moving() else hd
            rel = ""
            if ref is not None:
                r = (tb - ref + 540) % 360 - 180
                rel = f"turn {abs(r):.0f}° {'right' if r > 0 else 'left'}" if abs(r) > 2 else "dead ahead"
            self.tgt_lbl.set_text(f"{tb:.0f}° · {units.far(d * 1000)}\n{rel}")
            self.tgt_lbl.set_visible(True)
        else:
            self.tgt_lbl.set_visible(False)

    def show_compass_menu(self, widget):
        pop = smallwin.new()
        pop.set_parent(widget)
        pop.set_child(self.compass_menu(pop.popdown))
        pop.connect("closed", lambda p: GLib.idle_add(p.unparent))
        pop.popup()

    def compass_menu(self, done):
        """What there is to set about the compass; done() closes it."""
        box = vbox(spacing=8, margin_start=10, margin_end=10, margin_top=10, margin_bottom=10)
        known = [f"{k}: {d.headings()} of 8 directions" for k, d in self.deviation.items() if d.fit]
        box.append(L("The compass learns its error by itself while you drive straight.\n"
                     + ("Learned, " + ", ".join(known) if known else "Nothing learned yet."), "body"))
        if known:
            box.append(button("Forget what it learned", lambda: (self.forget_compass(), done()), "big"))
        lbl = L(f"Correction by hand, used until then and on foot: {self.state.get('compass_offset', 0.0):+.0f}°", "body")
        box.append(lbl)

        def adj(d):
            self.state["compass_offset"] = (self.state.get("compass_offset", 0.0) + d + 180) % 360 - 180
            lbl.set_text(f"Correction by hand: {self.state['compass_offset']:+.0f}°")
            self.save_state()
        row = hbox(spacing=6, homogeneous=True)
        for d in (-10, -1, 1, 10):
            row.append(button(f"{d:+d}°", lambda d=d: adj(d), "big"))
        box.append(row)

        def do_sync():
            if self.moving() and self.compass.mag is not None:
                raw = (self.compass.mag + self.declination()) % 360
                self.state["compass_offset"] = (self.course - raw + 540) % 360 - 180
                lbl.set_text(f"Correction by hand: {self.state['compass_offset']:+.0f}°")
                self.save_state()
            else:
                lbl.set_text("Need to be moving > 7 km/h with a GPS fix")
        box.append(button("Match GPS course (while driving straight)", do_sync, "big"))
        box.append(button("Reset correction", lambda: adj(-self.state.get("compass_offset", 0.0)), "big"))
        dec = self.declination()
        box.append(L(f"Blue mark = device's top edge. Declination here {abs(dec):.1f}°{'E' if dec >= 0 else 'W'}.\n"
                     "Steel and engines disturb compasses; GPS course is used when moving.", "row-sub"))
        return box


ERROR_LOG = (os.path.join(os.environ["TD_TOUR"], "errors.log") if os.environ.get("TD_TOUR")
             else os.path.expanduser("~/.cache/gridsquare/errors.log"))


def go_first():
    """Give this program the first claim on the processor and disk among all the programs of the user."""
    import subprocess
    try:
        with open("/proc/self/cgroup") as f:
            unit = f.read().strip().rsplit("/", 1)[-1]
        if "gridsquare" in unit:            # not when started from a terminal: that would raise the terminal
            subprocess.Popen(["systemctl", "--user", "set-property", "--runtime", unit, "CPUWeight=2000", "IOWeight=2000"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


def install_profiler():
    """kill -s RTMIN+3 <pid>: dump all thread stacks; kill -s RTMIN+4 <pid>: profile the UI thread for 20 s;
    kill -s RTMIN+5 <pid>: measure for 5 s how smoothly the map moves.
    Output goes to ~/.cache/gridsquare/profile.txt (for finding CPU hogs)."""
    import faulthandler
    import signal
    out = os.path.expanduser("~/.cache/gridsquare/profile.txt")
    try:
        faulthandler.register(signal.SIGRTMIN + 3, file=open(out + ".stacks", "w"), all_threads=True)
    except (OSError, ValueError, AttributeError):
        pass

    def start(*_):
        import cProfile
        import pstats
        pr = cProfile.Profile()
        pr.enable()

        def stop():
            pr.disable()
            with open(out, "w") as f:
                pstats.Stats(pr, stream=f).sort_stats("tottime").print_callers(12)
            return False
        GLib.timeout_add_seconds(20, stop)

    def smoothness():
        m = Gio.Application.get_default().map
        clock, t0, m.draw_ms, gaps = m.get_frame_clock(), time.monotonic(), [], []
        last = [clock.get_frame_time()]

        def frame(*_):
            gaps.append((clock.get_frame_time() - last[0]) / 1000)
            last[0] = clock.get_frame_time()
        h = clock.connect("after-paint", frame)

        def stop():
            clock.disconnect(h)
            ms, m.draw_ms = sorted(m.draw_ms) or [0], None
            g = sorted(gaps) or [0]
            with open(out, "w") as f:
                f.write(f"{time.strftime('%H:%M:%S')} weather {m.weather.kind}: {len(ms) / (time.monotonic() - t0):.1f} pictures/s, "
                        f"drawing {sum(ms) / len(ms):.1f} ms (worst {ms[-1]:.1f}); between frames usually "
                        f"{g[len(g) // 2]:.0f} ms, 1 in 20 over {g[int(len(g) * .95)]:.0f} ms, worst {g[-1]:.0f} ms\n")
            return False
        GLib.timeout_add_seconds(5, stop)
        return False
    try:
        signal.signal(signal.SIGRTMIN + 4, lambda *a: GLib.idle_add(start))
        signal.signal(signal.SIGRTMIN + 5, lambda *a: GLib.idle_add(smoothness))
    except ValueError:
        pass


def install_error_log():
    """Record every uncaught error (UI callbacks and background threads) for later bug review."""
    import threading
    import traceback

    def write(kind, et, ev, tb):
        try:
            os.makedirs(os.path.dirname(ERROR_LOG), exist_ok=True)
            if os.path.exists(ERROR_LOG) and os.path.getsize(ERROR_LOG) > 2_000_000:
                os.replace(ERROR_LOG, ERROR_LOG + ".old")
            with open(ERROR_LOG, "a") as f:
                f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} {kind}\n")
                f.write("".join(traceback.format_exception(et, ev, tb)))
        except OSError:
            pass
        blackbox.note("error", text="".join(traceback.format_exception(et, ev, tb))[-1500:])
    old = sys.excepthook

    def hook(et, ev, tb):
        write("ui", et, ev, tb)
        old(et, ev, tb)
    sys.excepthook = hook
    threading.excepthook = lambda a: (write(f"thread {a.thread.name if a.thread else '?'}",
                                            a.exc_type, a.exc_value, a.exc_traceback),
                                      sys.__excepthook__(a.exc_type, a.exc_value, a.exc_traceback))


def this_version():
    """Changes with every update, so a new version is tried in the usual way again."""
    return round(max(os.path.getmtime(f) for f in glob.glob(f"{os.path.dirname(os.path.abspath(__file__))}/*.py")), 3)


def tries(times=None, why=""):
    """How often the usual dashboard was started without lasting 20 seconds. With a number: notes it."""
    if times is None:
        t = store.read_json(TRYING, {})
        return t.get("times", 0) if t.get("version") == this_version() else 0
    store.write_json(TRYING, {"times": times, "version": this_version(), "why": why})


def chosen_layout():
    """"chart" (cm_shell.py). If that was started twice in a row without lasting 20 seconds: "cards", the plain first look, as a safe start."""
    want = os.environ.get("TD_LAYOUT")
    if want:
        return want
    tried = tries()
    if tried >= 2:
        return "cards"
    tries(tried + 1)
    GLib.timeout_add_seconds(20, lambda: tries(0) and False)
    return "chart"


def program():
    if chosen_layout() == "chart":
        try:
            import cm_shell
            return cm_shell.make(Dashboard)()
        except Exception:
            sys.excepthook(*sys.exc_info())
            tries(2, f"{sys.exc_info()[0].__name__}: {sys.exc_info()[1]}"[:200])
    return Dashboard()


if __name__ == "__main__":
    install_error_log()
    install_profiler()
    go_first()
    sys.exit(program().run(sys.argv))
