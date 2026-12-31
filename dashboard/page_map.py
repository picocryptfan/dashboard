"""Map page: full-bleed offline map with floating controls, layers & list sheets, nav tools."""
import math
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone

from gi.repository import GLib, Gtk

import anchor_watch
import aprs
import areas
import blackbox
import datalayers
import dem
import feeds
import hazards
import mapareas
import lastheard
import layers
import marine
import mesh
import nav
import page_vhf
import radio
import regional
import smallwin
import tracks
from voicenav import hours
import units
import voicenav
from engine import TILE, View
from geo import compass_point, dist_bearing, fmt_dm, fmt_latlon, from_grid, tile_x, tile_y, to_grid
from mapview import MapArea, grid_centre
from icons import FONT, sym
from ui import (L, IconLabel, ago, button, clear, dropdown, esc, face, hbox, icon_button, row,
                scrolled, snr_chip, spawn, steady, toggle_group, two_taps, vbox, warn)

WINDOWS = [("15 min", 900), ("1 hour", 3600), ("3 hours", 10800), ("24 hours", 86400), ("7 days", 604800)]
BAND_NAMES = ["All"] + [b[0] for b in radio.BANDS]

_NOTES = regional.get("LAYER_NOTES", {})
LAYER_GROUPS = [
    ("Ham radio", [("grid", "Grid squares", ""), ("spots", "My decodes", "WSJT-X / JS8Call"),
                   ("paths", "Paths to my decodes", ""), ("heat", "Band heat map", "best SNR per grid"),
                   ("psk", "PSK Reporter results", "from the Radio page search"),
                   ("aprs", "APRS stations", "Direwolf (radio) or internet"),
                   ("mesh", "Mesh nodes", "Meshtastic and MeshCore radios"),
                   ("sats", "Satellites", "positions, tracks & coverage"),
                   ("pota", "POTA activators", "internet"), ("muf", "MUF ionosondes", "internet"),
                   ("reach", "Where a band reaches", "shortwave prediction for this hour; band: Radio page, Propagation"),
                   ("greyline", "Greyline (day / night)", "")]),
    ("Traffic", [("aircraft", "Aircraft (ADS-B)", "RTL-SDR or internet"),
                 ("sondes", "Weather balloons", "radiosonde decoder (SDR)"),
                 ("ships", "Ships (AIS)", "RTL-SDR or internet (key)")]),
    ("Water", [("lanes", "Shipping lanes", "on Marine: traffic lanes, recommended tracks and ferries, from the official charts"),
               ("tides", "Tide stations", "cached 7 days"), ("seamark", "Sea marks & buoys", "internet, cached")]),
    ("Weather", [("wxmap", "Weather map", "forecast wind, gusts, rain, snow and waves; works offline once saved"),
                 ("radar", "Weather radar", "internet, ECCC"), ("lightning", "Lightning", "internet, ECCC")]),
    ("Terrain", [("hillshade", "Hillshade", "3D-looking relief from offline elevation data"),
                 ("contours", "Contour lines", "every 10-200 m depending on zoom"),
                 ("slope", "Slope angle", "yellow 20°+, orange 27-35°, red 35°+, purple 45°+")]),
    ("On land and water", [("hazards", "Hazards and closed roads", "your marks, road closures, wildfires; kept for offline"),
                           ("atv", "ATV trails", _NOTES.get("atv", "purple; Canada, from Downloads")),
                           ("snow", "Snowmobile trails", _NOTES.get("snow", "blue; Canada, from Downloads")),
                           ("bathymetry", "Depths", "metres, GEBCO ocean model, a point every 450 m. Not for navigation. Marine charts have their own"),
                           ("harbours", "Harbours and boat launches", _NOTES.get("harbours", "marinas too; Canada, from Downloads")),
                           ("airports", "Airports", _NOTES.get("airports", "with runways and radio frequencies; Canada, from Downloads")),
                           ("radio", "Licensed radio stations", _NOTES.get("radio", "towers with their frequencies, zoom in; Canada, from Downloads")),
                           ("protected", "Parks and protected areas", _NOTES.get("protected", "Canada, from Downloads")), ("crown", "Crown and public land", _NOTES.get("crown", "Canada, from Downloads")),
                           ("hunting", "Hunting and wildlife zones", "tap a place for the zones of every species"),
                           ("fishing", "Fishing areas", "NAFO and lobster; tap for every species")]),
    ("Navigation", [("waypoints", "Waypoints", ""),
                    ("areas", "Area alerts", "circles, shapes and lines you drew"),
                    ("path", "Where I went", "the last 24 hours"),
                    ("mine", "My trails and roads", "legs of your tracks that you kept on the map"),
                    ("ruler", "Rulers", "distances along the left and top of the map"),
                    ("rings", "Range rings", "around you; nmi on Marine, km otherwise")]),
]
LAYER_GROUPS = [(title, [x for x in items if layers.offered(x[0])]) for title, items in LAYER_GROUPS]
ZONES = ("protected", "crown", "hunting", "fishing")
LIST_KINDS = [("near", "Nearby"), ("spots", "My decodes"), ("psk", "PSK Reporter"), ("aprs", "APRS"),
              ("aircraft", "Aircraft"), ("ships", "Ships"), ("wpt", "Waypoints"), ("areas", "Area alerts"), ("hazards", "Hazards"), ("gpx", "Trails & tracks"), ("route", "Route"),
              ("search", "Search results")]


# what is on the map -> its icon in the lists and on the info card
KIND_ICONS = {"wpt": "flag", "aprs": "cell_tower", "ship": "directions_boat", "plane": "flight", "tide": "water", "pota": "park",
              "mesh": "hub", "report": "air", "vhf": "radio", "data": "location_on", "sat": "satellite_alt", "sonde": "sensors", "gpx": "hiking",
              "place": "location_on", "step": "directions_car", "spot": "graphic_eq", "psk": "graphic_eq", "muf": "public", "area": "notifications_active"}


class MapPage:
    # ------------------------------------------------------------------ build
    def build_map_page(self):
        ov = Gtk.Overlay()
        self.dusk = -1e9, False         # when we last looked whether it is dark outside, and whether it was
        self.map = MapArea(self)
        GLib.timeout_add_seconds(20, steady(self.tick_dusk))
        if self.state.get("base") == "marine":
            GLib.timeout_add_seconds(40, self.check_chart_server)
        ov.set_child(self.map)
        ov.add_overlay(self.build_marine_bar())
        guide_btns = self.build_guide(ov) + [self.build_los_button()]
        for tick in (self.tick_guide, self.tick_trail, self.tick_map, self.tick_marine, self.tick_rec):
            GLib.timeout_add(1000, steady(tick))
        self.route_n = 0             # counts route requests: a late answer to an old one is dropped
        self.route_shown = False     # the info card is about the current route

        self.build_search(ov)           # top-left

        # banners (top-centre): MOB / anchor / recording
        self.mob_banner = hbox(spacing=14, cls="banner-mob", halign=Gtk.Align.CENTER, valign=Gtk.Align.START,
                               margin_top=12, visible=False)
        self.mob_lbl = L("", "value-l", wrap=False)
        self.mob_sub = L("", "body", wrap=False)
        self.mob_banner.append(vbox(L("Man overboard", "card-title", wrap=False), self.mob_lbl, self.mob_sub,
                                    spacing=0))
        self.mob_banner.append(button("Clear", self.on_mob_clear, "pill"))
        ov.add_overlay(self.mob_banner)
        self.navchips = hbox(spacing=8, halign=Gtk.Align.CENTER, valign=Gtk.Align.START, margin_top=14)
        self.anchor_chip = IconLabel("anchor", "", "banner-info", visible=False)
        self.navchips.append(self.anchor_chip)
        ov.add_overlay(self.navchips)
        ov.add_overlay(self.build_rec_bar())
        self.trail = self.trail_state = None    # the trail that is followed, and where on it we are
        self.trail_chip = IconLabel("hiking", "", "banner-info", wrap=True)
        stop = button("Stop", self.stop_trail, "pill")
        self.trail_box = hbox(self.trail_chip, stop, spacing=8, halign=Gtk.Align.CENTER, valign=Gtk.Align.END,
                              margin_bottom=14, visible=False)
        ov.add_overlay(self.trail_box)

        # top-right: layers + list
        self.layers_btn = icon_button("layers", "Map layers", toggle=True)
        self.list_btn = icon_button("format_list_bulleted", "Lists", toggle=True)
        self.layers_btn.connect("toggled", lambda b: self.show_sheet("layers" if b.get_active() else None))
        self.list_btn.connect("toggled", lambda b: self.show_sheet("list" if b.get_active() else None))
        self.map_tool = None
        self.plan_pts = []
        self.cup_btn = icon_button(None, "North up / course up (map turns with your heading)", "fab words", toggle=True,
                                   label=" ")
        self.cup_btn.set_active(self.state.get("course_up", False))
        self.show_course_up()
        self.cup_btn.connect("toggled", self.on_course_up)
        self.plan_btn = icon_button("route", "Plan a route: tap the map to add turn points", toggle=True)
        self.plan_btn.connect("toggled", lambda b: self.set_map_tool("plan" if b.get_active() else None))
        self.measure_btn = icon_button("straighten", "Measure distances and directions over any number of points", toggle=True)
        self.measure_btn.connect("toggled", lambda b: self.set_map_tool("measure" if b.get_active() else None))
        tr = vbox(self.layers_btn, self.list_btn, self.build_wx_button(), spacing=10, halign=Gtk.Align.END, valign=Gtk.Align.START,
                  margin_top=12, margin_end=12)
        self.area_btn = icon_button("notifications_active", "Area alerts: draw a circle, a shape or a line", toggle=True)
        self.area_btn.connect("toggled", lambda b: self.set_map_tool("area" if b.get_active() else None))
        self.hazard_btn = icon_button("warning", "Mark a hazard: closed or flooded road, fire, shallow entrance…", toggle=True)
        self.hazard_btn.connect("toggled", lambda b: self.on_hazard_tool(b.get_active()))
        tools = hbox(self.cup_btn, self.plan_btn, self.hazard_btn, self.area_btn, self.measure_btn, spacing=10, halign=Gtk.Align.END,
                     valign=Gtk.Align.START, margin_top=12, margin_end=86)
        ov.add_overlay(tools)
        # route planning banner
        self.plan_lbl = L("Tap the map to add turn points", "body", wrap=False)
        self.plan_bar = hbox(self.plan_lbl,
                             button("Undo", self.on_plan_undo, "pill"),
                             button("Go", self.on_plan_go, "pill accent-btn"),
                             button("Cancel", lambda: self.plan_btn.set_active(False), "pill"),
                             spacing=10, cls="infocard", halign=Gtk.Align.CENTER, valign=Gtk.Align.END,
                             margin_bottom=14, visible=False)
        ov.add_overlay(self.plan_bar)
        ov.add_overlay(self.build_area_bar())
        ov.add_overlay(self.build_measure_bar())
        ov.add_overlay(self.build_satellite_bar())
        ov.add_overlay(self.build_hazard_bar())
        ov.add_overlay(self.build_road_box())
        # bottom-right: zoom + locate + follow
        zin = icon_button("add", "Zoom in")
        zout = icon_button("remove", "Zoom out")
        zin.connect("clicked", lambda *_: self.map.zoom_at(1))
        zout.connect("clicked", lambda *_: self.map.zoom_at(-1))
        me = icon_button("my_location", "Centre on me")
        me.connect("clicked", self.on_me)
        self.follow_btn = icon_button("navigation", "Follow me (keeps you centred)", toggle=True)
        self.follow_btn.connect("toggled", self.on_follow)
        br = vbox(zin, zout, Gtk.Box(height_request=10), me, self.follow_btn, spacing=10,
                  halign=Gtk.Align.END, valign=Gtk.Align.END, margin_bottom=14, margin_end=12)
        # bottom-left: nav tools
        wpt = icon_button("flag", "Save my position as a waypoint")
        wpt.connect("clicked", lambda *_: self.on_waypoint_here())
        self.rec_btn = icon_button("fiber_manual_record-fill", "Record track (GPX)", "fab rec", toggle=True)
        self.rec_btn.connect("toggled", self.on_record)
        self.anchor_btn = icon_button("anchor", "Anchor alarm")
        self.anchor_btn.connect("clicked", self.on_anchor_menu)
        mob = icon_button(None, "Man overboard: marks this spot and guides you back", "fab mob", label="MOB")
        mob.connect("clicked", lambda *_: self.on_mob())
        bl = vbox(wpt, self.rec_btn, self.anchor_btn, mob, spacing=10, halign=Gtk.Align.START,
                  valign=Gtk.Align.END, margin_bottom=14, margin_start=12)
        # selection card (bottom-centre)
        self.info_title = IconLabel(None, "", "infotitle", wrap=True, spacing=9)
        self.info_body = L("", "body", markup=True, max_width_chars=92)     # beside the buttons, never over them
        self.info_body.set_selectable(False)
        self.route_btn = button("Route here", self.on_route, "pill accent-btn", "route")
        self.save_wpt_btn = button("Save", self.on_save_selected, "pill", "bookmark_add")
        self.aim_btn = button("Copy grid", self.on_copy_grid, "pill")
        self.topo_mode = toggle_group([("road", "Road"), ("trail", "Trail"), ("direct", "Direct")],
                                      self.state.get("topo_route", "road"), self.set_topo_mode)
        self.topo_mode.set_tooltip_text("How to route on the Topo map")
        self.trail_btn = button("Follow trail", lambda: self.on_follow_trail(False), "pill accent-btn")
        self.trail_rev_btn = button("Reverse", lambda: self.on_follow_trail(True), "pill")
        self.del_wpt_btn = two_taps(button("Delete", None, "pill destructive-action", "delete"),
                                    "Tap again to delete", self.on_delete_selected_wpt)
        self.exact_btn = button("Mark exactly", self.on_mark_exactly, "pill", "my_location")
        self.area_sw_btn = button("Turn off", self.on_area_switch, "pill")
        close = icon_button("close", "Close", "pill")
        close.connect("clicked", self.close_card)
        actions = hbox(self.topo_mode, self.trail_btn, self.trail_rev_btn, self.route_btn, *guide_btns,
                       self.save_wpt_btn, self.exact_btn, self.area_sw_btn, self.build_hazard_buttons(), self.del_wpt_btn, self.aim_btn, Gtk.Box(hexpand=True), close, spacing=8)
        self.prof_area = Gtk.DrawingArea(height_request=78, hexpand=True, visible=False)
        self.prof_area.set_draw_func(self.draw_profile)
        ic = vbox(self.info_title, self.info_body, self.prof_area, actions, spacing=8, cls="infocard")
        self.info_rev = Gtk.Revealer(child=ic, transition_type=Gtk.RevealerTransitionType.SLIDE_UP,
                                     halign=Gtk.Align.CENTER, valign=Gtk.Align.END, margin_bottom=14,
                                     width_request=640)
        self.info_rev.connect("notify::reveal-child", lambda *_: GLib.idle_add(self.card_gone))
        for w in (tr, br, bl, self.build_wx_bar(), self.build_reach_bar(), self.info_rev):
            ov.add_overlay(w)

        # side sheets
        self.sheet_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.sheet_stack.add_named(self.build_layers_sheet(), "layers")
        self.sheet_stack.add_named(self.build_list_sheet(), "list")
        self.sheet_stack.add_named(self.build_track_sheet(), "track")
        sheet = vbox(self.sheet_stack, cls="sheet", width_request=390)
        self.sheet_rev = Gtk.Revealer(child=sheet, transition_type=Gtk.RevealerTransitionType.SLIDE_LEFT,
                                      reveal_child=False)
        self.sheet_rev.set_hexpand(False)
        page = hbox(ov, self.sheet_rev, spacing=0)
        ov.set_hexpand(True)
        return page

    def build_layers_sheet(self):
        v = vbox(spacing=14, margin_top=16, margin_bottom=16, margin_start=16, margin_end=16)
        v.append(L("Map layers", "sheet-title"))
        v.append(L("Base map", "card-title"))
        self.base_pick = toggle_group([("street", "Street"), ("topo", "Topo"), ("marine", "Marine"), ("satellite", "Satellite"), ("online", "Online")],
                                      self.state.get("base", "street"), self.set_base)
        self.base_pick.set_homogeneous(False)           # "Satellite" needs more room than "Topo"
        self.base_pick.add_css_class("tight")
        v.append(self.base_pick)
        v.append(self.build_satellite_options())
        self.sheets_pick = toggle_group([("drawn", "Outdoors"), ("sheets", "Official sheets")],
                                        "sheets" if self.state.get("topo_sheets") else "drawn", lambda k: self.set_look("topo_sheets", k == "sheets"))
        self.sheets_pick.set_visible(self.state.get("base") == "topo")
        v.append(self.sheets_pick)
        v.append(L("Map colours", "card-title"))
        v.append(toggle_group([("light", "Light"), ("dark", "Dark"), ("auto", "Dark after sunset")],
                              self.state.get("map_colours", "auto"), lambda k: self.set_look("map_colours", k)))
        v.append(L("Street and Topo work offline. Marine shows Canadian Hydrographic Service charts "
                   "(not for navigation) and keeps what you view for offline use. "
                   "Satellite shows pictures from space and from the air, and what you save of them offline. "
                   "Online uses OpenStreetMap and saves what you view.", "row-sub"))
        self.chart_save_btn = button("Save marine charts for this area", self.on_save_charts, "pill")
        self.chart_save_lbl = L("Zoom to the area first. Saves 4 zoom levels from the current one.", "row-sub")
        v.append(self.chart_save_btn)
        v.append(self.chart_save_lbl)
        self.chart_bg_lbl = L("", "row-sub", visible=False)
        v.append(self.chart_bg_lbl)
        self.layer_switches = {}
        for title, items in LAYER_GROUPS:
            v.append(L(title, "card-title", margin_top=4))
            lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
            lb.add_css_class("boxed-list")
            for key, lbl, sub in items:
                sw = Gtk.Switch(active=self.layers.get(key, False), valign=Gtk.Align.CENTER)
                sw.connect("notify::active", lambda s, _p, k=key: self.on_layer(k, s.get_active()))
                self.layer_switches[key] = sw
                r = row(esc(lbl), esc(sub) if sub else None, right=sw)
                r.set_activatable(False)
                lb.append(r)
                if key == "aprs":
                    lb.append(self.build_aprs_range())
            v.append(lb)
        v.append(L("My decodes filter", "card-title", margin_top=4))
        bsel = self.state.get("band", "All")
        self.band_dd = dropdown(BAND_NAMES, BAND_NAMES.index(bsel) if bsel in BAND_NAMES else 0,
                                lambda *_: self.refresh_spots(force=True))
        self.win_dd = dropdown([w[0] for w in WINDOWS], min(self.state.get("window", 1), len(WINDOWS) - 1),
                               lambda *_: self.refresh_spots(force=True))
        v.append(hbox(self.band_dd, self.win_dd, homogeneous=True))
        leg = L("", "small", markup=True)
        leg.set_markup("SNR  <span background='#60a5fa' foreground='#000'> −24 </span> "
                       "<span background='#5eead4' foreground='#000'> −15 </span> "
                       "<span background='#fbbf24' foreground='#000'> −5 </span> "
                       "<span background='#f87171' foreground='#000'> +5 dB </span>")
        v.append(leg)
        return scrolled(v)

    def build_aprs_range(self):
        """The slider under the APRS switch: how far around us stations are fetched from the internet."""
        lo, hi = aprs.RANGE_KM
        far = L("", "row-sub")
        slide = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, 50)
        slide.set_draw_value(False)
        slide.set_size_request(-1, 44)

        def asked():
            self.aprs_due = None
            threading.Thread(target=self.aprs.new_area, daemon=True).start()

        def moved(*_):
            km = int(round(slide.get_value() / 50) * 50)
            far.set_text(f"Internet: stations within {units.far(km * 1000)} of you. By radio: all that are heard.")
            if km != self.state.get("aprs_km", lo):
                self.state["aprs_km"] = km
                self.save_state()
                if self.aprs_due:
                    GLib.source_remove(self.aprs_due)
                self.aprs_due = GLib.timeout_add(700, asked)     # once the finger rests
        self.aprs_due = None
        slide.set_value(self.state.get("aprs_km", lo))
        slide.connect("value-changed", moved)
        moved()
        self.aprs_range = Gtk.ListBoxRow(child=vbox(far, slide, spacing=0, margin_top=8, margin_start=12, margin_end=12),
                                         activatable=False, visible=self.layers.get("aprs", False))
        return self.aprs_range

    def build_list_sheet(self):
        v = vbox(spacing=10, margin_top=16, margin_bottom=10, margin_start=12, margin_end=12)
        names = [k[1] for k in LIST_KINDS]
        self.list_dd = dropdown(names, 0, lambda *_: self.fill_list())
        self.list_hdr = L("", "row-sub")
        v.append(hbox(L("Lists", "sheet-title", hexpand=True), self.list_dd))
        v.append(self.list_hdr)
        self.listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.listbox.add_css_class("rows")
        self.listbox.connect("row-activated", self.on_row)
        v.append(scrolled(self.listbox))
        return v

    def show_sheet(self, name):
        if name != "list" and self.tk:         # the layers, or nothing: the open track is saved already
            self.tk = self.tk_leg = self.tk_at = None
            self.map.queue_draw()
        for card in (self.info_rev, self.plan_bar, self.area_bar, self.road_box, self.trail_box, self.wx_bar, self.reach_bar):    # less room: keep clear of MOB
            card.set_margin_start(92 if name else 0)
        self.search_box.set_size_request(330 if name else 400, -1)
        if name:
            self.sheet_stack.set_visible_child_name(name)
            other = self.list_btn if name == "layers" else self.layers_btn
            if other.get_active():
                other.set_active(False)
                (self.layers_btn if name == "layers" else self.list_btn).set_active(True)
            self.sheet_rev.set_reveal_child(True)
            if name == "list":
                self.fill_list()
        elif not (self.layers_btn.get_active() or self.list_btn.get_active()):
            self.sheet_rev.set_reveal_child(False)

    def list_kind(self):
        return LIST_KINDS[self.list_dd.get_selected()][0]

    def open_list(self, kind):
        idx = [k[0] for k in LIST_KINDS].index(kind)
        self.list_dd.set_selected(idx)
        self.list_btn.set_active(True)
        self.show_sheet("list")
        self.fill_list()

    # ------------------------------------------------------------------ layers
    def set_base(self, k):
        if not k:
            return
        if k == "marine":
            GLib.timeout_add_seconds(25, self.check_chart_server)
        self.state["base"] = k
        self.sheets_pick.set_visible(k == "topo")
        self.sat_part.set_visible(k == "satellite")
        if self.base_pick.get_active_name() != k:       # chosen by something else than this key
            self.base_pick.set_active_name(k)
        if k != "satellite" and self.map_tool == "frame":
            self.sat_btn.set_active(False)
        self.map.request_render()
        self.save_state()

    def set_look(self, key, value):
        if value is not None and self.state.get(key) != value:
            self.state[key] = value
            self.map.request_render()
            self.save_state()

    def map_dark(self):
        """Whether the map is drawn in its dark colours now."""
        want = self.state.get("map_colours", "auto")
        if want != "auto":
            return want == "dark"
        now = time.monotonic()
        if now - self.dusk[0] > 60:
            self.dusk = now, radio.sun_elevation(*self.home(), *radio.sun_position()) < -2
        return self.dusk[1]

    def tick_dusk(self):
        have = self.map.picture
        if have and have.what.get("dark") != self.map_dark():
            self.map.request_render()
        return True

    def places_shown(self):
        """Whether the map shows shops and other places: on our own drawing, not on ready-made sheets and charts."""
        base = self.state.get("base", "street")
        return base == "street" or base == "topo" and not self.state.get("topo_sheets")

    # ------------------------------------------------------------------ trail following
    def on_follow_trail(self, reverse):
        t = self.sel_obj if self.sel_kind == "gpx" else None
        if not t:
            return
        self.trail = nav.TrailFollow(t, reverse)
        self.toast(f"Following {t['name']}" + (" (reversed)" if reverse else ""))
        self.info_rev.set_reveal_child(False)
        self.trail_chip.set_visible(True)
        self.map.queue_draw()

    def stop_trail(self, *_):
        self.trail = None
        self.trail_chip.set_visible(False)
        self.trail_box.set_visible(False)
        self.map.queue_draw()

    def tick_trail(self):
        tr = self.trail
        self.trail_box.set_visible(bool(tr))
        if not tr or not self.me:
            return True
        if self.gps_lost:
            self.trail_chip.set_markup(f"{esc(tr.name)}: " + warn("<b>GPS lost</b>, waiting for a position"))
            return True
        st = self.trail_state = tr.update(self.me)
        kmh = (self.speed or 0) * 3.6
        limit = 150 if kmh > 15 else 50          # metres off-trail before the alarm
        off = st["off_m"]
        txt = f"{esc(tr.name)}: <b>{units.far(st['left_km'] * 1000)}</b> to go"
        if st.get("climb_left"):
            txt += f" · {units.height(st['climb_left'])} climb left"
        if kmh >= 1.5:
            txt += f" · {self.fmt_ttg(st['left_km'] / kmh)} at {units.fast(kmh)}"
        if off > limit:
            tr.off_since = tr.off_since or time.time()
            txt += f"\n<b>Off trail {off:,.0f} m</b>: head {st['brg']:03.0f}° to get back"
            if time.time() - tr.off_since > 10 and not tr.alarmed:
                tr.alarmed = True
                nav.play(nav.WARN_SOUND, 3)
                nav.notify("Off trail", f"{off:,.0f} m off {tr.name}. Head {st['brg']:03.0f}°.", True)
            self.trail_chip.add_css_class("banner-mob")
        else:
            tr.off_since = None
            if tr.alarmed:
                tr.alarmed = False
                self.toast("Back on the trail")
            self.trail_chip.remove_css_class("banner-mob")
        if st["done"] and not getattr(tr, "arrived", False):
            tr.arrived = True
            self.toast(f"End of {tr.name}")
        self.trail_chip.set_markup(txt)
        self.map.queue_draw()
        return True

    # ------------------------------------------------------------------ map tools
    def show_course_up(self):
        face(self.cup_btn, "Course\nup" if self.cup_btn.get_active() else "North\nup")

    def on_course_up(self, b):
        on = b.get_active()
        self.show_course_up()
        self.state["course_up"] = on
        if not on:
            self.map.set_rotation(0)
        self.save_state()

    def set_map_tool(self, tool):
        if tool == self.map_tool:
            return
        # only one tool at a time
        for t, btn in (("plan", self.plan_btn), ("measure", self.measure_btn), ("area", self.area_btn), ("hazard", self.hazard_btn), ("frame", self.sat_btn)):
            if t != tool and btn.get_active():
                btn.set_active(False)
        self.map_tool = tool
        if tool == "plan":
            self.plan_pts = []
            self.info_rev.set_reveal_child(False)
            self.update_plan_lbl()
        self.plan_bar.set_visible(tool == "plan")
        if tool == "area":
            self.draft_pts = []
            self.info_rev.set_reveal_child(False)
            self.show_draft()
        self.area_bar.set_visible(tool == "area")
        self.start_measure(tool == "measure")
        self.start_frame(tool == "frame")
        self.map.queue_draw()

    def on_map_tool_tap(self, lat, lon):
        if self.map_tool == "measure":
            self.ms_tap(lat, lon)
        elif self.map_tool == "plan":
            self.plan_pts.append((lat, lon))
            self.update_plan_lbl()
        elif self.map_tool == "area":
            self.add_draft(lat, lon)
        elif self.map_tool == "hazard":
            self.hazard_tap(lat, lon)
        self.map.queue_draw()

    def plan_points(self):
        return ([self.me] if self.me else []) + self.plan_pts

    def update_plan_lbl(self):
        pts = self.plan_points()
        n = len(self.plan_pts)
        if n == 0:
            self.plan_lbl.set_text("Tap the map to add turn points" + ("" if self.me else " (no GPS: starts at first tap)"))
            return
        km = sum(dist_bearing(*pts[i], *pts[i + 1])[0] for i in range(len(pts) - 1))
        water = self.state.get("base") == "marine"
        self.plan_lbl.set_text(f"{n} point{'s' if n != 1 else ''} · " +
                               (f"{km / marine.NM:.2f} nmi" if water else f"{km:.2f} km"))

    def on_plan_undo(self):
        if self.plan_pts:
            self.plan_pts.pop()
            self.update_plan_lbl()
            self.map.queue_draw()

    def on_plan_go(self):
        pts = self.plan_points()
        if len(pts) < 2:
            self.toast("Add at least one point")
            return
        water = self.state.get("base") == "marine"
        r = marine.planned(pts, self.declination(), water, self.map.renderer, self.water_need(), self.settings.get("air_m"))
        self.plan_btn.set_active(False)
        self.selected = pts[-1]
        self.sel_kind, self.sel_obj = "point", "Planned route"
        self.route_n += 1
        self.route_done(r, "", self.route_n)

    # ------------------------------------------------------------------ chartplotter (Marine mode)
    MBAR = [("sog", "SOG"), ("cog", "COG"), ("leg", "LEG"), ("brg", "BRG"), ("dtw", "DTW"),
            ("xte", "XTE"), ("ttg", "TTG"), ("eta", "ETA")]

    def build_marine_bar(self):
        bar = hbox(spacing=0, cls="infocard", halign=Gtk.Align.START, valign=Gtk.Align.START,
                   margin_top=84, margin_start=12)
        bar.add_css_class("marinebar")
        self.mbar_bar = bar
        self.mbar = {}
        for key, title in self.MBAR:
            val = L("–", "value-l", wrap=False)
            cell = vbox(L(title, "card-title", wrap=False), val, spacing=0, margin_start=10, margin_end=10)
            bar.append(cell)
            self.mbar[key] = (cell, val)
        self.mbar_alert = L("", "banner-info", wrap=True, visible=False, halign=Gtk.Align.START)
        self.mbar_alert.add_css_class("banner-mob")
        box = vbox(bar, self.mbar_alert, spacing=8, halign=Gtk.Align.START, valign=Gtk.Align.START,
                   visible=False)
        self.mbar_box = box
        return box

    @staticmethod
    def fmt_ttg(hours):
        if hours is None or hours != hours or hours > 999:
            return "–"
        m = int(round(hours * 60))
        return f"{m // 60} h {m % 60:02d}" if m >= 60 else f"{m} min"

    def tick_map(self):
        if self.state.get("course_up") and self.course is not None and (self.speed or 0) > 0.5:
            self.map.set_rotation(self.course)
        try:
            with open(os.path.expanduser("~/.cache/gridsquare/chart-fetch.status")) as f:
                txt = "Marine chart download: " + f.read().strip()
            if self.chart_bg_lbl.get_text() != txt:
                self.chart_bg_lbl.set_text(txt)
            self.chart_bg_lbl.set_visible(True)
        except OSError:
            pass
        return True

    def tick_marine(self):
        on = self.state.get("base") == "marine"
        if self.mbar_box.get_visible() != on:
            self.mbar_box.set_visible(on)
        if not on:
            return True
        kn = (self.speed or 0) * 1.943844 if self.me else None
        if kn is not None and kn < 0.5:     # GPS wander when stopped
            kn = 0.0
        cog = self.course if (self.course is not None and kn and kn >= 0.5) else None
        decl = self.declination()
        v = self.mbar
        v["sog"][1].set_text("–" if kn is None else f"{kn:.1f} kn")
        v["cog"][1].set_text("–" if cog is None else f"{cog:03.0f}°T {(cog - decl) % 360:03.0f}°M")
        r = self.route if (self.route and self.route.get("marine")) else None
        tgt = None
        if r and self.me:
            i, brg, dkm, rest = marine.progress(r, self.me)
            if r.get("leg_i") != i:
                if r.get("leg_i") is not None and i > r["leg_i"] and not self.guiding:    # guidance shows it itself
                    L_ = r["legs"][i]
                    self.toast(f"Leg {i + 1}: steer {L_['brg']:03.0f}° T ({L_['mag']:03.0f}° M)")
                r["leg_i"] = i
            if rest < 0.05:
                if not r.get("arrived"):
                    r["arrived"] = True
                    self.toast("Arrived at destination")
            x = marine.xte(self.me, r["legs"][i]) / marine.NM
            tgt = (f"{i + 1}/{len(r['legs'])}", f"{brg:03.0f}°T", f"{dkm / marine.NM:.2f} nmi",
                   f"{abs(x):.2f} {'R' if x > 0 else 'L'}", rest / marine.NM)
        elif self.selected and self.me:
            dkm, brg = dist_bearing(*self.me, *self.selected)
            tgt = ("–", f"{brg:03.0f}°T", f"{dkm / marine.NM:.2f} nmi", "–", dkm / marine.NM)
        for key in ("leg", "brg", "dtw", "xte", "ttg", "eta"):
            v[key][0].set_visible(tgt is not None and not (key in ("leg", "xte") and tgt[0] == "–"))
        if tgt:
            v["leg"][1].set_text(tgt[0])
            v["brg"][1].set_text(tgt[1])
            v["dtw"][1].set_text(tgt[2])
            v["xte"][1].set_text(tgt[3])
            nm_left = tgt[4]
            if kn and kn >= 0.5:
                hrs = nm_left / kn
                v["ttg"][1].set_text(self.fmt_ttg(hrs))
                v["eta"][1].set_text(time.strftime("%H:%M", time.localtime(time.time() + hrs * 3600)))
            else:
                v["ttg"][1].set_text("–")
                v["eta"][1].set_text("–")
        # AIS collision watch: CPA under 0.5 nmi within 20 min
        warn = None
        if self.me and self.layers.get("ships"):
            with self.ships.lock:
                ships = list(self.ships.ships.values())
            for sh in ships:
                c = marine.cpa(self.me, kn or 0, cog or 0, sh)
                if c and c[0] < 0.5 and 0 <= c[1] <= 20 and (warn is None or c[1] < warn[2]):
                    warn = (sh, c[0], c[1])
        if warn:
            sh, cp, tc = warn
            self.mbar_alert.set_text(f"AIS {sh.get('name') or sh['id']}: closest approach "
                                     f"{cp:.2f} nmi in {tc:.0f} min")
        self.mbar_alert.set_visible(bool(warn))
        return True

    def check_chart_server(self):
        f = self.map.renderer.fetcher
        if self.state.get("base") == "marine" and f.src_fail.get("chs", 0) >= 2:
            self.toast("Marine charts: the government chart server isn't responding. "
                       "Areas you've already viewed still show.")
        return False

    def on_save_charts(self, *_):
        fetcher = self.map.renderer.fetcher
        if getattr(fetcher, "prefetching", False):
            fetcher.prefetch_stop = True
            self.chart_save_lbl.set_text("Stopping…")
            return
        if not feeds.Online.ok():
            self.chart_save_lbl.set_text("Needs internet. Try again when online.")
            return
        m = self.map
        v = View(m.lat, m.lon, m.zoom, m.get_width(), m.get_height())
        n_lat, w_lon = v.to_ll(0, 0)
        s_lat, e_lon = v.to_ll(v.w, v.h)
        z0 = max(8, int(round(m.zoom)))
        keys = []
        for z in range(z0, min(z0 + 4, 17)):
            n = 1 << z
            for x in range(tile_x(w_lon, z), tile_x(e_lon, z) + 1):
                for y in range(tile_y(n_lat, z), tile_y(s_lat, z) + 1):
                    keys.append((z, x % n, y))
        if len(keys) > 4000:
            self.chart_save_lbl.set_text(f"That area needs {len(keys):,} tiles. Zoom in closer (limit 4,000).")
            return

        def progress(done, total, finished=False):
            def ui():
                if finished:
                    self.chart_save_btn.set_label("Save marine charts for this area")
                    if getattr(fetcher, "prefetch_error", None):
                        self.chart_save_lbl.set_text(
                            ("The download broke off by itself " if fetcher.prefetch_error == "failed" else "The government chart server isn't responding, so the download stopped ") +
                            f"({done:,} of {total:,} checked). Charts already saved still work. Try again later.")
                    elif done < total:
                        self.chart_save_lbl.set_text(f"Stopped at {done:,} of {total:,}.")
                    else:
                        self.chart_save_lbl.set_text(f"Done: all {total:,} chart tiles are saved and work offline.")
                else:
                    self.chart_save_lbl.set_text(f"Downloading charts… {done:,} / {total:,} (tap to stop)")
                return False
            GLib.idle_add(ui)
        if fetcher.prefetch("chs", keys, progress):
            self.chart_save_btn.set_label("Stop saving charts")
            self.chart_save_lbl.set_text(f"Downloading charts… 0 / {len(keys):,}")

    def on_layer(self, key, on):
        self.layers[key] = on
        if key == "wxmap":
            self.show_weather(on)
            if on and self.layers.get("reach"):
                self.set_layer("reach", False)
        if key == "reach":
            self.show_reach(on)
        if key in ("greyline", "seamark", "radar", "lightning", "hillshade", "contours", "slope", *datalayers.FROM):
            self.map.request_render()
        if on and layers.get_it(key):
            self.toast(layers.get_it(key))
        elif key == "bathymetry" and on and self.state.get("base") == "marine":
            self.toast("On Marine the chart's own depths are used. Tap the water where there is no chart, or use Street or Topo.")
        if key == "aprs":
            self.aprs_range.set_visible(on)
            if on:
                self.toast("APRS: listening by radio and on the internet. A station shows up once it has sent something, so the map fills "
                           "in over the next half hour.")
        self.map.queue_draw()
        self.save_state()

    def set_layer(self, key, on):
        sw = self.layer_switches.get(key)
        if sw and sw.get_active() != on:
            sw.set_active(on)
        else:
            self.on_layer(key, on)

    # ------------------------------------------------------------------ list
    def fill_list(self):
        if not self.sheet_rev.get_reveal_child() or self.sheet_stack.get_visible_child_name() != "list":
            return
        clear(self.listbox)
        kind = self.list_kind()
        self.map.queue_draw()           # the pins of the search results come and go with their list
        me = self.me
        ref = me or (self.map.lat, self.map.lon)
        now = time.time()

        def dist(lat, lon):
            if not me:
                return ""
            d, b = dist_bearing(*me, lat, lon)
            return f"{units.far(d * 1000)} {compass_point(b)}" if d >= 10 else \
                f"{units.far(d * 1000)} {compass_point(b)}"

        def km(lat, lon):
            return dist_bearing(*ref, lat, lon)[0]

        def away(k, o):
            la, lo, state, age = lastheard.place(k, o, now)
            return dist(la, lo) + ("" if k == "aprs" and state == "old" else lastheard.tag(state, age))
        items = []  # (title, sub, right_widget, kind, obj)
        if kind == "near":
            pool = []
            for w in self.nav.waypoints:
                pool.append((km(w["lat"], w["lon"]), esc(w["name"]), "waypoint", "wpt", w))
            with self.aprs.lock:
                for st in self.aprs.stations.values():
                    pool.append((km(st["lat"], st["lon"]), esc(st["call"]), f"APRS {st['sym']}", "aprs", st))
            with self.ships.lock:
                for s in self.ships.ships.values():
                    if "lat" in s:
                        pool.append((km(s["lat"], s["lon"]), esc(s.get("name") or s["id"]),
                                     f"ship {s.get('type', '')}", "ship", s))
            for a in list(self.aircraft.planes.values()):
                pool.append((km(a["lat"], a["lon"]), esc(a["call"]), f"aircraft {a['alt']:,} ft",
                             "plane", a))
            for s in sorted(self.tides.stations, key=lambda s: km(s["lat"], s["lon"]))[:4]:
                pool.append((km(s["lat"], s["lon"]), esc(s["name"]), "tide station", "tide", s))
            for p in self.pota.spots if self.layers.get("pota") else []:
                pool.append((km(p["latitude"], p["longitude"]), esc(p["activator"]),
                             f"POTA {esc(p['reference'])}", "pota", p))
            pool.sort(key=lambda x: x[0])
            for d, t, sub, k, o in pool[:150]:
                pos = (o["lat"], o["lon"]) if "lat" in o else (o["latitude"], o["longitude"])
                items.append((t, f"{sub} · {dist(*pos) or f'{units.far(d * 1000)}'}", None, k, o))
        elif kind == "spots":
            for sp in self.stations[:300]:
                c = grid_centre(sp["grid"])
                items.append((f"{esc(sp['call'])}  <span alpha='60%'>{esc(sp['grid'])}</span>",
                              f"{sp['band']} {esc(sp['mode'] or '')} · {dist(*c) if c else ''} · "
                              f"{int((now - sp['ts']) / 60)} min ago", snr_chip(sp["snr"]), "spot", sp))
        elif kind == "psk":
            for r in sorted(self.psk_reports, key=lambda r: -(r["snr"] if r["snr"] is not None else -99))[:300]:
                items.append((f"{esc(r['tx'])} → {esc(r['rx'])}",
                              f"{radio.band_of(r['freq'])} {esc(r['mode'])} · {esc(r['rx_loc'][:6])} · "
                              f"{int((now - r['ts']) / 60)} min ago", snr_chip(r["snr"]), "psk", r))
        elif kind == "aprs":
            with self.aprs.lock:
                sts = list(self.aprs.stations.values())
            for st in sorted(sts, key=lambda s: km(s["lat"], s["lon"]))[:300]:
                wxd = st.get("wx") or {}
                extra = f" · {wxd['temp_c']:.0f}°C" if "temp_c" in wxd else ""
                items.append((f"{esc(st['call'])} <span alpha='60%'>{esc(st['sym'])}</span>",
                              f"{away('aprs', st)} · {esc(st['via'])} · {ago(st['ts'])}{extra}"
                              f"\n{esc(st['comment'][:70])}", None, "aprs", st))
        elif kind == "aircraft":
            for a in sorted(self.aircraft.planes.values(), key=lambda a: km(a["lat"], a["lon"]))[:200]:
                items.append((f"{esc(a['call'])} <span alpha='60%'>{esc(a['type'])}</span>",
                              f"{a['alt']:,} ft · {away('plane', a)}", None, "plane", a))
        elif kind == "ships":
            with self.ships.lock:
                ss = [s for s in self.ships.ships.values() if "lat" in s]
            for s in sorted(ss, key=lambda s: km(s["lat"], s["lon"]))[:200]:
                items.append((esc(s.get("name") or s["id"]),
                              f"{esc(s.get('type', ''))} · {(s.get('sog') or 0):.1f} kn · {away('ship', s)}",
                              None, "ship", s))
        elif kind == "wpt":
            for w in sorted(self.nav.waypoints, key=lambda w: km(w["lat"], w["lon"])):
                dl = Gtk.Button(icon_name=sym("delete"), valign=Gtk.Align.CENTER)
                dl.add_css_class("flat")
                two_taps(dl, "Tap again to delete", lambda w=w: (self.nav.remove_waypoint(w), self.fill_list(),
                                                                 self.map.queue_draw()))
                items.append((esc(w["name"]), f"{w['grid']} · {dist(w['lat'], w['lon'])} · "
                              f"{time.strftime('%b %d %H:%M', time.localtime(w['ts']))}", dl, "wpt", w))
        elif kind == "areas":
            for a in self.areas.items:
                at = areas.label_at(a)
                dl = Gtk.Button(icon_name=sym("delete"), valign=Gtk.Align.CENTER)
                dl.add_css_class("flat")
                two_taps(dl, "Tap again to delete", lambda a=a: (self.remove_area(a), self.fill_list()))
                items.append((esc(a["name"]), f"{areas.describe(a)} · {dist(*at)}", dl, "area", a))
        elif kind == "hazards":
            items = self.hazard_rows(dist)
        elif kind == "gpx":
            if len(self.trace.recent) > 2:
                items.append(("Go back the way I came", "Follow today's path in reverse", None, "back", None))
                items.append(("Make a track of today's path", "From where you went since the last long stop, to edit and keep", None, "today", None))
            for pth in nav.list_gpx()[:200]:
                items.append((esc(os.path.basename(pth)),
                              f"{esc(os.path.dirname(pth).replace(os.path.expanduser('~'), '~'))} · "
                              f"{time.strftime('%b %d %Y', time.localtime(os.path.getmtime(pth)))}",
                              None, "gpx", {"path": pth}))
            if not items:
                items.append(("No GPX files yet", "Put .gpx files in ~/Tracks or ~/Downloads, or record a track",
                              None, None, None))
        elif kind == "route" and self.route:
            for st in self.route["steps"]:
                items.append((esc(st["text"]), units.far(st['km'] * 1000), None, "step", st))
        elif kind == "search":
            for r in self.search_results:
                items.append((esc(r["title"]), f"{dist(r['lat'], r['lon'])} · {esc(r['region'][:80])}", None, "place", r))
        self.list_hdr.set_text(f"{len(items)} item{'s' if len(items) != 1 else ''}"
                               + (" · sorted by distance" if kind in ("near", "aprs", "aircraft", "ships", "wpt", "hazards")
                                  else " · tap one" if kind == "search"
                                  else ""))
        def add(t, sub, right, k, o):
            r = row(t, sub, right=right, left=KIND_ICONS.get(k) if kind == "near" else o.get("icon") if kind == "search" else hazards.KINDS[o["kind"]][1] if k == "hazard" else
                    voicenav.ARROWS.get(o.get("type")) if kind == "route" and o else None)
            r.item = (k, o)
            self.listbox.append(r)

        def more():                 # a long list a few rows at a time, or the screen would stand still for it
            if self.list_rest is not rest:
                return False        # another list has been opened
            for it in rest[:6]:
                add(*it)
            del rest[:6]
            return bool(rest)
        for it in items[:16]:
            add(*it)
        self.list_rest = rest = items[16:]
        if rest:
            GLib.idle_add(more, priority=GLib.PRIORITY_LOW)
        if not items:
            self.listbox.append(row("<span alpha='60%'>Nothing here yet</span>", None))

    def on_row(self, lb, r):
        if hasattr(r, "item") and r.item[0] == "back":
            self.on_way_back()
        elif hasattr(r, "item") and r.item[0] == "today":
            self.track_of_today()
        elif hasattr(r, "item"):
            self.select_object(*r.item, centre=True)

    # ------------------------------------------------------------------ search / select
    def on_me(self, *_):
        if self.me:
            self.map.set_center(*self.me, max(self.map.zoom, 12 if self.follow else 10))
        else:
            self.toast("No GPS position yet.")

    def on_follow(self, b):
        self.follow = b.get_active()
        if self.follow:
            self.on_me()

    def select(self, lat, lon, keep_highlight=False, label=None):
        self.selected = (lat, lon)
        self.sel_kind, self.sel_obj = "point", label
        if not keep_highlight:
            self.highlight = from_grid(to_grid(lat, lon, 6))
        self.update_info()
        self.map.queue_draw()

    def select_object(self, kind, obj, centre=False):
        if kind == "leg":                       # of the open track
            self.pick_leg(obj)
            return
        if kind == "gpx" and "pts" not in obj and tracks.ours(obj["path"]):
            self.open_track(obj["path"])
            return
        pos = None
        self.highlight = None
        if kind == "spot":
            pos = grid_centre(obj["grid"])
            self.highlight = from_grid(obj["grid"])
        elif kind == "psk":
            other = obj["rx_loc"] if self.psk_target and obj["tx"].upper() == self.psk_target else obj["tx_loc"]
            pos = grid_centre(other[:6])
            self.highlight = from_grid(other[:6])
        elif kind in lastheard.FRESH:
            pos = lastheard.place(kind, obj)[:2]
        elif kind in ("tide", "place", "muf", "wpt", "mesh", "sat", "sonde", "report", "vhf", "data", "chart"):
            pos = (obj["lat"], obj["lon"])
        elif kind == "pota":
            pos = (obj["latitude"], obj["longitude"])
        elif kind == "step":
            pos = obj["pt"]
        elif kind == "area":
            pos = areas.label_at(obj)
        elif kind == "hazard":
            pos = hazards.middle(obj)
        elif kind == "gpx":
            t = obj if "pts" in obj else nav.read_gpx(obj["path"])
            if not t:
                self.toast("Couldn't read that GPX file.")
                return
            obj = t
            pts = [(p[0], p[1]) for p in t["pts"]]
            if "profile" not in t:
                self.load_profile(t, pts)
            s_, n_ = min(p[0] for p in pts), max(p[0] for p in pts)
            w_, e_ = min(p[1] for p in pts), max(p[1] for p in pts)
            pos = pts[0]
            if centre:
                self.map.set_center((s_ + n_) / 2, (w_ + e_) / 2)
                zoom = math.log2(360 / max(e_ - w_, (n_ - s_) * 1.5, 1e-4) * (self.map.get_width() * 0.6) / TILE)
                self.map.set_center((s_ + n_) / 2, (w_ + e_) / 2, min(16, zoom))
                centre = False
        if not pos:
            return
        self.selected = pos
        self.sel_kind, self.sel_obj = kind, obj
        if centre:
            self.map.set_center(*pos, max(self.map.zoom, 13 if kind in ("place", "step", "wpt") else 6))
        self.update_info()
        self.map.queue_draw()

    def update_info(self):
        if not self.selected:
            self.info_rev.set_reveal_child(False)
            return
        lat, lon = self.selected
        k, o = self.sel_kind, self.sel_obj
        now = time.time()
        title, lines = "", []
        old = lastheard.words(k, o, now) if k in lastheard.FRESH else None
        if old:
            lines.append(old)
        if k == "spot":
            title = f"{esc(o['call'])}  <span alpha='55%'>{o['grid']}</span>"
            lines.append(f"Heard {o['snr']:+d} dB (best {o['best']:+d}, {o['count']}×) · {o['freq'] / 1e6:.3f} MHz "
                         f"{o['band']} {esc(o['mode'] or '')} · {int((now - o['ts']) / 60)} min ago")
            n = self.logbook.worked(o["call"])
            lines.append(f"In your log {n}×" if n else "Not in your log yet")
        elif k == "psk":
            title = f"{esc(o['tx'])} → {esc(o['rx'])}"
            lines.append(f"{o['snr'] if o['snr'] is not None else '?'} dB · {o['freq'] / 1e6:.4f} MHz {o['mode']} · "
                         f"{o['tx_loc']} → {o['rx_loc']} · {int((now - o['ts']) / 60)} min ago")
            a, b = grid_centre(o["tx_loc"][:6]), grid_centre(o["rx_loc"][:6])
            if a and b:
                lines.append(f"Path {units.far((dist_bearing(*a, *b)[0]) * 1000)}")
        elif k == "plane":
            title = f"{esc(o['call'])}  <span alpha='55%'>{esc(o['type'])} {esc(o['reg'])}</span>"
            alt = "on ground" if o.get("ground") else f"{o['alt']:,} ft"
            lines.append(f"{alt} · {(o.get('gs') or 0) * 1.852:.0f} km/h · track {o.get('track') or 0:.0f}° · "
                         f"squawk {o.get('squawk')} · {o['src']}, {int(now - o['ts'])} s ago")
        elif k == "ship":
            title = f"{esc(o.get('name') or 'MMSI ' + str(o['id']))}  <span alpha='55%'>{esc(o.get('type', ''))}</span>"
            lines.append(f"{o.get('sog') or 0:.1f} kn · COG {o.get('cog') or 0:.0f}° · to {esc(o.get('dest') or '?')} · "
                         f"{esc(o.get('call', ''))} MMSI {o['id']} · {int((now - o.get('ts', now)) / 60)} min ago")
            if self.me:
                c = marine.cpa(self.me, (self.speed or 0) * 1.943844, self.course, o)
                if c:
                    cp, tc = c
                    if 0 <= tc < 600:
                        lines.append(f"Closest approach <b>{cp:.2f} nmi</b> in <b>{tc:.0f} min</b>")
                    else:
                        lines.append(f"Not closing (now {cp:.2f} nmi at closest)" if tc < 0 else
                                     f"Closest approach {cp:.2f} nmi")
                elif "ts" in o:
                    lines.append("That report is too old to predict its closest approach")
        elif k == "tide":
            title = f"{esc(o['name'])}"
            t = self.tides.summary(o["lat"], o["lon"])
            nowd = datetime.now(timezone.utc)
            if t and self.tides.preds.get(o["id"]):
                evs = [e for e in t[2] if e[0] > nowd][:4]
                lines.append(" · ".join(f"{e[2]} {time.strftime('%a %H:%M', time.localtime(e[0].timestamp()))} "
                                        f"{e[1]:.1f} m" for e in evs))
            else:
                lines.append("Tide station · predictions are saved for the 3 stations nearest you")
        elif k == "pota":
            title = f"{esc(o['activator'])}  <span alpha='55%'>{esc(o['reference'])}</span>"
            lines.append(f"{esc(o.get('name', ''))} · {o.get('frequency')} kHz {esc(o.get('mode', ''))} · "
                         f"{esc(o.get('comments') or '')[:60]}")
        elif k == "muf":
            title = f"Ionosonde {esc(o['name'])}"
            lines.append(f"MUF(3000) {o['mufd']:.1f} MHz · foF2 {o.get('fof2')} MHz · {o['time']} UTC")
        elif k == "aprs":
            title = f"{esc(o['call'])}  <span alpha='55%'>{esc(o['sym'])}</span>"
            mv = f" · {units.fast(o['speed'])} {o['course']}°" if o.get("speed") and o.get("course") else ""
            lines.append(f"APRS via {esc(o['via'])} · {ago(o['ts'])}{mv}")
            wxd = o.get("wx") or {}
            if wxd:
                lines.append(" · ".join(x for x in (
                    f"{wxd['temp_c']:.1f} °C" if "temp_c" in wxd else "",
                    f"wind {wxd['wind_kmh']} km/h" if "wind_kmh" in wxd else "",
                    f"gust {wxd['gust_kmh']}" if "gust_kmh" in wxd else "",
                    f"{wxd['hum']}% RH" if "hum" in wxd else "",
                    f"{wxd['baro_kpa']:.1f} kPa" if "baro_kpa" in wxd else "") if x))
            if o.get("comment"):
                lines.append(esc(o["comment"]))
        elif k == "mesh":
            title = f"{esc(o.get('long') or o['id'])}  <span alpha='55%'>{esc(o.get('short', ''))} · {esc(o.get('hw', ''))}</span>"
            bits = [" ".join(x for x in (mesh.NAMES.get(o.get("net"), ""), esc(o.get("kind", "")), esc(o["id"].removeprefix("mc:"))) if x)]
            if o.get("snr") is not None:
                bits.append(f"SNR {o['snr']:.1f} dB")
            if o.get("hops") is not None:
                bits.append(f"{o['hops']} hop{'s' if o['hops'] != 1 else ''}")
            if o.get("batt") is not None:
                bits.append(f"battery {o['batt']}%")
            if o.get("heard"):
                bits.append(f"heard {ago(o['heard'])}")
            lines.append(" · ".join(bits))
        elif k == "report":
            title = f"{esc(o['name'])}  <span alpha='55%'>{esc(o['via'])}</span>"
            lines.append(" · ".join(x for x in (
                f"measured {ago(o['ts'])}",
                f"wind {compass_point(o['dir']) + ' ' if 'dir' in o else ''}{o['wind']:.0f} km/h" if "wind" in o else "",
                f"gusts {o['gust']:.0f}" if "gust" in o else "", f"{o['temp']:.1f} °C" if "temp" in o else "",
                f"rain {o['rain']:.1f} mm/h" if "rain" in o else "") if x))
        elif k == "vhf":
            title, lines = page_vhf.card_lines(o)
        elif k == "data":
            title, lines = self.data_card(o)
        elif k == "chart":
            title, lines = self.chart_words(o)
        elif k == "hazard":
            title, lines = self.hazard_card(o)
        elif k == "sat":
            s_ = o["sat"]
            title = f"{esc(o['name'])}  <span alpha='55%'>{s_.meta[2]:.3f} MHz {esc(s_.meta[3])}</span>"
            lines.append(f"Altitude {o['alt']:,.0f} km · {esc(s_.meta[4])}")
            if self.me:
                ps = s_.passes(*self.me, time.time(), 24, 5)
                if ps:
                    p0 = ps[0]
                    lines.append(f"Next pass {time.strftime('%a %H:%M', time.localtime(p0['aos']))} · max "
                                 f"{p0['max_el']:.0f}° · {int((p0['los'] - p0['aos']) / 60)} min")
        elif k == "sonde":
            title = f"{esc(o['id'])}  <span alpha='55%'>{esc(o.get('type', 'radiosonde'))}</span>"
            lines.append(f"{o.get('alt', 0):,.0f} m · climb {o.get('vel_v', 0):+.1f} m/s · "
                         f"{o.get('freq', 0):.3f} MHz · {ago(o['ts'])}")
        elif k == "gpx":
            pts = o["pts"]
            km = sum(dist_bearing(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1])[0] for i in range(len(pts) - 1))
            title = f"{esc(o['name'])}"
            ln = f"Trail <b>{units.far(km * 1000)}</b> · {len(pts):,} points"
            pf = o.get("profile")
            if pf:
                ln += f" · climb <b>{units.height(pf['climb'])}</b> · descent {units.height(pf['descent'])} · high {units.height(pf['max'])}"
            lines.append(ln)
            if self.me:
                d0 = dist_bearing(*self.me, pts[0][0], pts[0][1])
                lines.append(f"Start is {units.far(d0[0] * 1000)} away, bearing {d0[1]:03.0f}°")
        elif k == "wpt":
            title = f"{esc(o['name'])}"
            lines.append(f"Saved {time.strftime('%a %b %d %H:%M', time.localtime(o['ts']))}")
            if self.average_line(o):
                lines.append(self.average_line(o))
        elif k == "area":
            title = esc(o["name"])
            lines.append(areas.describe(o))
        elif k == "place":
            title = f"{esc(o['title'])}"
            lines += [esc(s) for s in datalayers.details(o["data"])] if o.get("data") else [esc(o["region"][:110])]
            tel = re.sub(r"^\+?1?(\d{3})(\d{3})(\d{4})$", r"\1-\2-\3", o.get("phone") or "")
            web = re.sub(r"^https?://(www\.)?|[?#].*$|/$", "", o.get("web") or "")
            if tel or web:
                lines.append(esc("  ·  ".join(x for x in (tel, web[:60]) if x)))
        elif k == "step":
            title = f"{esc(o['text'])}"
            lines.append(units.far(o['km'] * 1000))
        else:
            g8 = to_grid(lat, lon, 8)
            title = (f"{esc(o)} · " if o else "") + f"{g8[:6]} <span alpha='55%'>{g8[6:]}</span>"
        el = dem.elevation(lat, lon) if dem.available() else None
        elv = f"  ·  elevation {units.height(el)}" if el is not None and el > 0.5 else ""
        lines.append(f"<span alpha='70%'>{fmt_latlon(lat, lon)}  ·  {fmt_dm(lat, lon)}  ·  {to_grid(lat, lon, 6)}"
                     f"{elv}</span>")
        if self.place_info and self.place_info[0] == self.selected:
            lines += self.place_info[1]
        if self.map.weather.kind and self.wx_text(lat, lon):
            lines.append(self.wx_text(lat, lon))
        if self.me:
            d, b = dist_bearing(*self.me, lat, lon)
            lines.append(f"From you <b>{d:,.1f} km</b> ({d * 0.539957:,.1f} nmi) · <b>{b:.0f}° T</b> "
                         f"{compass_point(b)} · {(b - self.declination()) % 360:.0f}° M")
        # route details only on the card of the place it goes to
        r = self.route
        self.route_shown = mine = bool(r) and (k == "step" or dist_bearing(lat, lon, *r["dest"])[0] < 0.02)
        if r and not mine:
            lines.append("<span alpha='70%'>The current route goes somewhere else. Route here replaces it.</span>")
        if mine and r.get("marine"):
            nm = r["km"] / marine.NM
            kn = (self.speed or 0) * 1.943844
            ln = f"Water route <b>{nm:,.1f} nmi</b> · {len(r['legs'])} legs{r.get('note', '')}"
            if kn >= 0.5:
                ln += f" · ETA at {kn:.1f} kn <b>{self.fmt_ttg(nm / kn)}</b>"
            else:
                ln += f" · at {self.boat_kn():g} kn {self.fmt_ttg(nm / self.boat_kn())}"
            lines.append(ln)
            if r.get("shoal") and r.get("need"):
                lines.append(self.shoal_words(r["shoal"], r["need"]))
            if r.get("rocks"):
                lines.append(self.rock_words(r["rocks"]))
            lines += self.over_words(r)
            lines += self.lane_words(r)
            lines += self.sea_words(r)
            if r.get("land_legs"):
                lines.append(warn("<b>Crosses land on leg " + ", ".join(map(str, r["land_legs"])) + "</b>"))
            if r.get("shallow_legs"):
                lines.append(warn("<b>May be too shallow on leg " + ", ".join(map(str, r["shallow_legs"])) + "</b>: at lowest tide the chart promises less than "
                                  + (f"the {units.depth(r['need'])} your boat needs" if r.get("need") else units.depth(marine.ANY_BOAT_M))))
            if r.get("planned") and not r["land_checked"]:
                lines.append(warn("Not checked for land: there is no offline coastline data"))
            lines.append("<span alpha='70%'>Not for navigation: use the chart and a lookout.</span>")
        elif mine and r.get("direct") and r.get("planned"):
            kmh = (self.speed or 0) * 3.6
            ln = f"Planned route <b>{units.far(r['km'] * 1000)}</b> · {len(r['legs'])} legs"
            ln += (f" · <b>{self.fmt_ttg(r['km'] / kmh)}</b> at {units.fast(kmh)}" if kmh >= 1.5 else
                   f" · walking ~{self.fmt_ttg(r['km'] / 4.0)}")
            lines.append(ln)
        elif mine and r.get("direct"):
            L_ = r["legs"][0]
            kmh = (self.speed or 0) * 3.6
            ln = (f"Direct <b>{units.far(r['km'] * 1000)}</b> · bearing <b>{L_['brg']:03.0f}° T</b> "
                  f"({L_['mag']:03.0f}° M)")
            ln += (f" · <b>{self.fmt_ttg(r['km'] / kmh)}</b> at {units.fast(kmh)}" if kmh >= 1.5 else
                   f" · walking ~{self.fmt_ttg(r['km'] / 4.0)}")
            lines.append(ln)
            lines.append("<span alpha='70%'>Straight line: check the contours for cliffs, water and steep ground.</span>")
        elif mine:
            name = "Trail route" if r.get("mode") == "trail" else "Route"
            lines.append(f"{name} <b>{units.far(r['km'] * 1000)}</b>, about <b>{hours(r['s'])}</b>"
                         + f" · arrive {time.strftime('%H:%M', time.localtime(time.time() + r['s']))} if you leave now"
                         + (" · includes ferry" if r.get("ferry") else "") + (" · tolls" if r.get("toll") else ""))
        if mine and r.get("profile"):
            pf = r["profile"]
            lines.append(f"Climb <b>{units.height(pf['climb'])}</b> · descent <b>{units.height(pf['descent'])}</b> · "
                         f"lowest {units.height(pf['min'])} · highest {units.height(pf['max'])}")
        lines += self.los_lines()
        self.prof_area.set_visible(bool(mine and r.get("profile")) or
                                   bool(k == "gpx" and o and o.get("profile")) or bool(self.los_lines()))
        self.prof_area.queue_draw()
        self.info_title.set_markup(title)
        if mine:
            lines += [warn(s) if s.startswith("On this") else s for s in self.route_hazards(r)]
        self.info_title.set_icon("route" if mine and k != "step" else hazards.KINDS[o["kind"]][1] if k == "hazard" else
                                 KIND_ICONS.get(k, "location_on"))
        self.info_body.set_markup("\n".join(lines))
        self.route_btn.set_sensitive(bool(self.me))
        self.save_wpt_btn.set_visible(k not in ("wpt", "area", "hazard"))
        self.hz_buttons.set_visible(k == "hazard" and "source" not in o and not mine)
        self.hz_still.set_visible(k == "hazard" and bool(o.get("until")))
        self.exact_btn.set_visible(k == "wpt" and not mine)
        face(self.exact_btn, "Stop" if self.average and self.average[1] is o else "Mark exactly", "my_location")
        self.area_sw_btn.set_visible(k == "area")
        if k == "area":
            face(self.area_sw_btn, "Turn off" if o.get("on", True) else "Turn on")
        self.topo_mode.set_visible(self.state.get("base") == "topo")
        self.del_wpt_btn.set_visible(k in ("wpt", "area"))
        self.trail_btn.set_visible(k == "gpx")
        self.trail_rev_btn.set_visible(k == "gpx")
        self.route_btn.set_visible(k != "gpx")
        self.del_wpt_btn.set_sensitive(True)
        self.update_guide_buttons()
        self.los_btn.set_visible(not mine and k != "gpx")
        self.aim_btn.set_visible(not mine)
        if mine:           # keep the card compact once a route is shown
            self.save_wpt_btn.set_visible(False)
        if not self.guiding or k != "step" and self.goal and self.selected != self.goal[0]:     # on the way: only for something that was touched
            self.info_rev.set_reveal_child(True)

    def show_goal(self):
        """The card of where the route goes."""
        self.highlight = None
        self.selected, self.sel_kind, self.sel_obj = self.goal or (tuple(self.route["dest"]), "point", None)
        self.update_info()
        self.map.queue_draw()

    def close_card(self, *_):
        """Its close key. The route goes only with its own card, and never while it is being followed."""
        if self.guiding:
            self.show_goal()
            self.info_rev.set_reveal_child(False)
        elif self.route and not self.route_shown:
            self.show_goal()
        else:
            self.on_clear()

    def card_gone(self):
        """No card, no selected place: nothing may stay marked on the map that can't be put away any more."""
        if self.selected and not self.info_rev.get_reveal_child():
            self.selected, self.sel_kind, self.sel_obj = (self.route and self.goal) or (None, None, None)
            self.highlight = None
            self.map.queue_draw()
        return False

    def on_copy_grid(self, *_):
        if self.selected:
            g = to_grid(*self.selected, 6)
            self.win.get_clipboard().set(g)
            self.toast(f"Copied {g}")

    def on_route(self, *_):
        if not (self.me and self.selected):
            return
        a, b = self.me, self.selected
        kind = self.way_wanted()
        self.route_n += 1
        n = self.route_n
        if kind == "direct":
            self.route_done(*marine.direct(a, b, self.declination()), n)
            return
        self.toast({"marine": "Working out a water route…",
                    "trail": "Finding a trail/footpath route offline…"}.get(kind, "Calculating road route offline…"))
        working = [True]

        def done(r, err):
            working.clear()
            self.route_done(r, err, n)

        def still():
            if working and n == self.route_n:
                self.toast("Still working out the water route…")
                return True
            return False
        if kind == "marine":                # around a cape, or with charts that have to be fetched first, it can take a minute
            GLib.timeout_add_seconds(9, still)
        self.find_route(kind, a, b, done)

    def way_wanted(self):
        """How to go there: the map that is open decides."""
        base = self.state.get("base")
        return "marine" if base == "marine" else self.state.get("topo_route", "road") if base == "topo" else "road"

    def find_route(self, kind, a, b, done):
        """Work out a route in the background, then call done(route or None, error text)."""
        decl, opts = self.declination(), dict(self.route_opts())
        heading = self.course if kind == "road" and self.moving() and (self.speed or 0) > 4 else None       # no turning round on the road

        def work():
            began = time.time()
            try:
                if kind == "marine":
                    r, err = self.water_route(a, b, decl)
                elif kind == "trail":
                    r, err = feeds.route([a, b], costing="pedestrian")
                    if r:
                        r["mode"] = "trail"
                else:
                    r, err = feeds.route([a, b], opts=opts, heading=heading)
                    if r:
                        r = self.around_closed(r, a, b, opts, heading)
                if r:
                    r["dest"] = b
                    self.route_hazards(r)           # here, where it can't hold up the screen
            except Exception as e:
                sys.excepthook(*sys.exc_info())
                r, err = None, f"Routing failed ({e.__class__.__name__})."
            blackbox.note("route", kind=kind, to=list(b), km=r and round(r["km"], 1), s=round(time.time() - began, 1), err=err)
            GLib.idle_add(lambda: done(r, err) and False)
        threading.Thread(target=work, daemon=True).start()

    def load_profile(self, obj, pts):
        """Work out the climb along a route or GPX track in the background, then show it."""
        obj["profile"] = None
        if not dem.available():
            return

        def work():
            with_ele = obj.get("pts")
            if with_ele and all(p[2] is None for p in with_ele):
                with_ele = [(la, lo, dem.elevation(la, lo)) for la, lo, _ in with_ele]
            GLib.idle_add(done, dem.profile(pts), with_ele)

        def done(profile, with_ele):
            obj["profile"] = profile
            if with_ele:
                obj["pts"] = with_ele
            if obj is self.route or obj is self.sel_obj:
                self.update_info()
            return False
        threading.Thread(target=work, daemon=True).start()

    def draw_profile(self, area, cr, w, h):
        if self.draw_los_profile(cr, w, h):
            return
        pf = self.route.get("profile") if self.route and self.route_shown else None
        if not pf and self.sel_kind == "gpx" and self.sel_obj:
            pf = self.sel_obj.get("profile")
        if not pf:
            return
        d, e = pf["d"], pf["e"]
        lo, hi = pf["min"], max(pf["max"], pf["min"] + 10)
        pad_l, pad_b = 46, 16
        W, H = w - pad_l - 4, h - pad_b - 4
        km = max(d[-1], 1e-6)

        def X(v): return pad_l + v / km * W

        def Y(v): return 4 + H - (v - lo) / (hi - lo) * H
        cr.set_source_rgba(1, 1, 1, 0.08)
        cr.rectangle(pad_l, 4, W, H)
        cr.fill()
        cr.move_to(X(d[0]), Y(lo))
        for dv, ev in zip(d, e):
            cr.line_to(X(dv), Y(ev))
        cr.line_to(X(d[-1]), Y(lo))
        cr.close_path()
        cr.set_source_rgba(0.98, 0.62, 0.15, 0.35)
        cr.fill_preserve()
        cr.new_path()
        for i, (dv, ev) in enumerate(zip(d, e)):
            (cr.move_to if i == 0 else cr.line_to)(X(dv), Y(ev))
        cr.set_source_rgb(0.98, 0.62, 0.15)
        cr.set_line_width(2)
        cr.stroke()
        cr.set_source_rgba(1, 1, 1, 0.75)
        cr.select_font_face(FONT)
        cr.set_font_size(12)
        for v in (lo, hi):
            cr.move_to(2, Y(v) + 4)
            cr.show_text(units.height(v))
        cr.move_to(pad_l, h - 2)
        cr.show_text("0")
        lab = units.far(km * 1000)
        cr.move_to(w - 4 - cr.text_extents(lab).width, h - 2)
        cr.show_text(lab)
        # where we are along the route
        if self.me and self.route and pf is self.route.get("profile"):
            best = min(range(len(self.route["shape"])),
                       key=lambda i: dist_bearing(*self.me, *self.route["shape"][i])[0])
            done = sum(dist_bearing(*self.route["shape"][i], *self.route["shape"][i + 1])[0] for i in range(best))
            if done <= km:
                cr.new_path()       # or the dot is joined to the text by a line
                cr.set_source_rgb(0.2, 0.55, 1.0)
                cr.arc(X(done), 4 + H / 2, 4, 0, 2 * math.pi)
                cr.fill()

    def set_topo_mode(self, k):
        if not k:
            return
        self.state["topo_route"] = k
        self.save_state()
        if self.route and self.me and self.selected:   # redo the current route in the new mode
            self.on_route()

    def route_done(self, r, err, n):
        if n != self.route_n:           # something else was asked for in the meantime
            return
        if not r:
            self.toast(err or "No route.")
            return
        if self.guiding:
            self.stop_guide()
        r.setdefault("dest", r["shape"][-1])
        self.route = r
        self.goal = (tuple(r["dest"]), "point", None)
        if self.selected and dist_bearing(*self.selected, *r["dest"])[0] < 0.02:
            self.goal = (self.selected, self.sel_kind, self.sel_obj)
        self.highlight = None               # the route shows where it is
        if not self.testing and len(r.get("shape", ())) > 1:        # its maps can come while there's Wi-Fi
            mapareas.note_route(r["shape"])
            subprocess.Popen(["systemctl", "--user", "start", "--no-block", "map-around.service"])
        self.forecast.route = tuple(r["shape"][len(r["shape"]) // 2][:2]) if r.get("marine") else None
        self.forecast.wake.set()
        if not r.get("marine"):
            self.load_profile(r, r["shape"])
        self.open_list("route")
        self.update_info()
        self.map.queue_draw()

    def remove_area(self, a):
        self.areas.remove(a)
        self.g_park.set_active(bool(self.parked()))
        if self.sel_obj is a:
            self.on_clear()
        self.toast(f"Deleted {a['name']}")
        self.map.queue_draw()

    def on_delete_selected_wpt(self):
        if self.sel_kind == "area":
            self.remove_area(self.sel_obj)
            if self.list_btn.get_active():
                self.fill_list()
            return
        w = self.sel_obj if self.sel_kind == "wpt" else None
        if not w:
            return
        self.nav.remove_waypoint(w)
        self.toast(f"Deleted waypoint {w['name']}")
        self.on_clear()
        if self.list_btn.get_active():
            self.fill_list()

    def on_clear(self, *_):
        self.route_n += 1
        if self.guiding:
            self.stop_guide()
        self.route = self.goal = None
        self.selected = None
        self.highlight = None
        self.sel_kind = self.sel_obj = None
        self.info_rev.set_reveal_child(False)
        self.map.queue_draw()

    # ------------------------------------------------------------------ nav tools
    def on_waypoint_here(self):
        if not self.me:
            self.toast("No GPS position yet — tap the map and use Save instead.")
            return
        w = self.nav.add_waypoint(*self.me)
        self.select_object("wpt", w)
        self.toast(f"Saved {w['name']} at {w['grid']}")
        self.map.queue_draw()

    def on_save_selected(self, *_):
        if not self.selected:
            return
        name = None
        o = self.sel_obj
        if self.sel_kind == "place":
            name = o["title"]
        elif self.sel_kind in ("spot", "aprs"):
            name = o["call"]
        elif self.sel_kind == "point" and o:
            name = str(o)
        w = self.nav.add_waypoint(*self.selected, name=name)
        self.select_object("wpt", w)
        self.toast(f"Saved waypoint {w['name']}")

    def on_record(self, b):
        if b.get_active():
            if not self.nav.recording and not self.nav.start_recording():       # recording: it goes on after a restart
                self.toast("Can't save a track: ~/Tracks can't be written. Is the disk full?")
                b.set_active(False)
                return
        elif self.nav.recording:
            path, _n = self.nav.stop_recording()
            self.rec_stopped(path)
        self.tick_rec()
        self.update_navchips()

    def on_anchor_menu(self, btn):
        pop = smallwin.new()
        pop.set_parent(btn)
        v = vbox(spacing=8, margin_top=10, margin_bottom=10, margin_start=10, margin_end=10)
        anchor = self.nav.anchor
        if anchor:
            d = self.nav.anchor_state["dist_m"]
            v.append(L(f"Anchored · {d:.0f} m from anchor (limit {anchor['radius_m']:.0f} m)"
                       if d is not None else "Anchored", "body"))
            v.append(button("Raise anchor (stop alarm)", lambda: (pop.popdown(), self.on_raise_anchor()),
                            "big danger-btn"))
        else:
            v.append(L("Drop anchor here: alarm if you drift more than", "body"))
            g = Gtk.FlowBox(max_children_per_line=3, selection_mode=Gtk.SelectionMode.NONE, homogeneous=True)
            for m in (25, 40, 60, 80, 100, 150):
                g.append(button(f"{m} m", lambda m=m: self.on_anchor_drop(m, pop), "big"))
            v.append(g)
        v.append(L("It also sounds if the GPS is lost or too inaccurate, the device battery gets low, or "
                   "the watch itself stops. It keeps watching if this app closes.", "row-sub", max_width_chars=36))
        v.append(button("Test the alarm sound (loud)", lambda: spawn(
            [sys.executable, anchor_watch.__file__, "--test"]), "big"))
        pop.set_child(v)
        pop.popup()

    def on_anchor_drop(self, radius, pop):
        pop.popdown()
        if self.sim:
            self.toast("End the simulation first: the anchor needs your real position.")
        elif not self.me or self.gps_lost:
            self.toast("No GPS position right now, so the anchor alarm can't be set.")
        elif not self.nav.drop_anchor(*self.anchor_place()[:2], radius, by=self.anchor_place()[2]):
            self.toast("The anchor alarm could NOT be set: the disk can't be written.")
        elif not anchor_watch.can_sound():
            self.toast("The anchor is watched, but this system has NO program that can play the alarm. Install alsa-utils, then tap Test the alarm.")
        else:
            by = self.nav.anchor["from"]
            self.toast(f"Anchor alarm set: {radius} m" + (f". The {by}'s GPS watches it, because this device has no position: keep it on board." if by != "device" else ""))
        self.update_navchips()
        self.map.queue_draw()

    def on_raise_anchor(self):
        self.nav.raise_anchor()
        self.toast("Anchor raised. The alarm is off.")
        self.update_navchips()
        self.map.queue_draw()

    def on_silence(self):
        anchor_watch.silence()
        self.update_navchips()

    def on_mob(self):
        m = self.nav.man_overboard()
        if not m:
            self.toast("No GPS position — can't mark MOB!")
            return
        if m["fix_age"] > 10:
            self.toast(f"GPS is lost: marked the last known position, {ago(time.time() - m['fix_age'])}.")
        self.go_page("map")
        self.map.set_center(m["lat"], m["lon"], max(self.map.zoom, 15))
        self.update_navchips()

    def on_mob_clear(self):
        self.nav.clear_mob()
        self.update_navchips()
        self.map.queue_draw()

    def update_navchips(self):
        n = self.nav
        if n.mob:
            self.mob_banner.set_visible(True)
            if self.me:
                d, b = dist_bearing(*self.me, n.mob["lat"], n.mob["lon"])
                self.mob_lbl.set_text(f"{d * 1000:,.0f} m  ·  {b:.0f}° T {compass_point(b)}")
            self.mob_sub.set_text(f"Marked {int(time.time() - n.mob['ts'])} s ago · {fmt_dm(n.mob['lat'], n.mob['lon'])}")
        else:
            self.mob_banner.set_visible(False)
        st = n.anchor_state
        if n.anchor:
            d = st["dist_m"]
            self.anchor_chip.set_text((f"{d:.0f} / {n.anchor['radius_m']:.0f} m" if d is not None else "Anchored")
                                      + (" · ALARM" if n.anchor_alarm else ""))
            (self.anchor_chip.add_css_class if n.anchor_alarm else self.anchor_chip.remove_css_class)("alarm")
        self.anchor_chip.set_visible(bool(n.anchor))
        self.alarm_bar.set_visible(n.anchor_alarm)
        if n.anchor_alarm:
            self.alarm_lbl.set_text(st["msg"] + (" (silenced for now)" if st["silenced"] else "")
                                    + (" THE ALARM SOUND ISN'T PLAYING." if st.get("sound_failing") else ""))
            self.silence_btn.set_sensitive(not st["silenced"])
        self.navchips.set_visible(not n.mob)

