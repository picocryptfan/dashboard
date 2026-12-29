"""The search box on the map: suggestions while typing, the list of all matches after Enter, and their pins on the map."""
import math
import os
import re
import threading

from gi.repository import GLib, Gtk

import search
import units
from engine import TILE
from geo import compass_point, dist_bearing, from_grid
from mapview import grid_centre
from ui import clear, esc, hbox, keyboard_on_focus, row, spawn, vbox

ROWS = 6                        # suggestions at a time: as many as fit above the on-screen keyboard
KEYBOARD_PX = 290               # its height


def coordinates(text):
    """(lat, lon) if the text is a position like "45.42, -75.70" or "45.42 75.70 W"."""
    m = re.fullmatch(r"\s*(-?\d{1,2}(?:\.\d+)?)\s*°?\s*([NS]?)[,;\s]+(-?\d{1,3}(?:\.\d+)?)\s*°?\s*([EWO]?)\s*", text, re.I)
    if not m or "." not in m[1] + m[3]:
        return None
    lat, lon = float(m[1]), float(m[3])
    if m[2].upper() == "S":
        lat = -abs(lat)
    if m[4].upper() in ("W", "O"):
        lon = -abs(lon)
    return (lat, lon) if abs(lat) <= 85 and abs(lon) <= 180 else None


class SearchBox:
    # ------------------------------------------------------------------ the box and its list
    def build_search(self, ov):
        self.entry = keyboard_on_focus(Gtk.SearchEntry(placeholder_text="Search places, addresses, callsigns…", hexpand=True), self)
        self.entry.set_search_delay(120)
        self.entry.connect("activate", self.on_search)
        self.entry.connect("search-changed", self.on_typed)
        self.entry.connect("stop-search", lambda *_: self.leave_search())
        for m in ("top", "bottom", "start", "end"):
            getattr(self.entry, f"set_margin_{m}")(6)
        self.hint_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, can_focus=False)
        self.hint_list.add_css_class("rows")
        self.hint_list.connect("row-activated", lambda _l, r: self.pick(r.item))
        self.hint_box = Gtk.ScrolledWindow(child=self.hint_list, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True,
                                           visible=False, margin_start=6, margin_end=6, margin_bottom=6)
        self.search_box = vbox(hbox(self.entry, spacing=0), self.hint_box, spacing=0, cls="float", halign=Gtk.Align.START,
                               valign=Gtk.Align.START, margin_top=12, margin_start=12, width_request=400)
        ov.add_overlay(self.search_box)
        focus = Gtk.EventControllerFocus()
        focus.connect("enter", lambda *_: self.on_typed())
        self.entry.add_controller(focus)
        self.search_results, self.finder, self.search_n = [], None, 0

    def leave_search(self):
        """Done with the search box: its list and the keyboard go."""
        if self.hint_box.get_visible():
            self.hint_box.set_visible(False)
        if self.entry.has_focus() or self.entry.get_focus_child():
            self.map.grab_focus()
            if self.settings.get("auto_keyboard", True) and not self.testing:
                spawn([os.path.expanduser("~/.local/bin/tabkeys-hide")])

    # ------------------------------------------------------------------ suggestions
    def on_typed(self, *_):
        text = self.entry.get_text().strip()
        self.search_n += 1
        if not (self.entry.has_focus() or self.entry.get_focus_child() or self.testing) or text == getattr(self, "picked_text", None):
            return
        self.picked_text = None
        if len(text) < 2:
            self.show_hints([] if text else [("place", r) for r in self.state.get("recent_places", [])[:ROWS]])
            return
        if self.finder is None:
            self.finder = search.Newest(self.find_hints)
        self.finder.ask((self.search_n, text, self.home()))

    def find_hints(self, job):
        """In the background: what to suggest for the text."""
        n, text, here = job
        res, _err = search.find(text, here, ROWS + 1)
        GLib.idle_add(self.hints_found, n, text, res)

    def hints_found(self, n, text, res):
        if n == self.search_n:
            own = self.own_matches(text)
            kinds = [("kind", k) for k in search.kinds_for(text, 1 if own else 2)]
            self.show_hints((own + kinds + [("place", r) for r in res])[:ROWS])
        return False

    def own_matches(self, text):
        """What only this dashboard knows: grid squares, positions, waypoints, stations heard, ships and aircraft."""
        t, call = search.fold(text), text.upper().strip()
        out = []
        at = coordinates(text)
        if at:
            out.append(("point", (*at, "Position")))
        if len(call) in (4, 6, 8) and from_grid(call):
            out.append(("grid", call))
        out += [("wpt", w) for w in self.nav.waypoints if (" " + t) in " " + search.fold(w["name"])][:2]
        if len(call) >= 3:
            heard = [("spot", s) for s in self.stations if s["call"].startswith(call)][:2]
            with self.aprs.lock:
                heard += [("aprs", s) for k, s in self.aprs.stations.items() if k.startswith(call)][:2]
            with self.ships.lock:
                heard += [("ship", s) for s in self.ships.ships.values() if "lat" in s and (s.get("name") or "").upper().startswith(call)][:2]
            heard += [("plane", a) for a in list(self.aircraft.planes.values()) if a["call"].upper().startswith(call)][:2]
            out += heard[:3]
        return out

    def hint_row(self, kind, o):
        def far(lat, lon):
            d, b = dist_bearing(*self.home(), lat, lon)
            return f"{units.far(d * 1000)} {compass_point(b)}" if d >= 10 else f"{units.far(d * 1000)} {compass_point(b)}"
        if kind == "place":
            title, sub, icon = o["title"], " · ".join(x for x in (far(o["lat"], o["lon"]), o["region"]) if x), o.get("icon", "location_on")
        elif kind == "kind":
            title, sub, icon = f"{search.KINDS[o][1]} near you", "Show them on the map", search.KINDS[o][2]
        elif kind == "grid":
            title, sub, icon = f"Grid square {o}", far(*grid_centre(o)), "public"
        elif kind == "point":
            title, sub, icon = f"{o[0]:.5f}, {o[1]:.5f}", f"Position · {far(*o[:2])}", "location_on"
        elif kind == "wpt":
            title, sub, icon = o["name"], f"{far(o['lat'], o['lon'])} · Waypoint", "flag"
        elif kind == "spot":
            title, sub, icon = o["call"], f"Heard in {o['grid']} · {o['band']} {o['mode'] or ''}", "graphic_eq"
        elif kind == "ship":
            title, sub, icon = o["name"], f"{far(o['lat'], o['lon'])} · Ship", "directions_boat"
        else:
            title, sub, icon = o["call"], f"{far(o['lat'], o['lon'])} · {'Aircraft' if kind == 'plane' else 'APRS station'}", \
                "flight" if kind == "plane" else "cell_tower"
        r = row(esc(title), esc(sub), left=icon)
        for lb in (w for w in (r.get_child().get_last_child().get_first_child(), r.get_child().get_last_child().get_last_child())):
            lb.set_wrap(False)                  # one line each, so that the rows all fit
            lb.set_ellipsize(3)
        r.item = (kind, o)
        return r

    def show_hints(self, items):
        clear(self.hint_list)
        for it in items:
            self.hint_list.append(self.hint_row(*it))
        self.hint_box.set_max_content_height(max(180, self.map.get_height() - KEYBOARD_PX - 90))
        self.hint_box.set_visible(bool(items))

    # ------------------------------------------------------------------ choosing
    def pick(self, item):
        kind, o = item
        name = o["title"] if kind == "place" else search.KINDS[o][1] if kind == "kind" else o.get("name") or o.get("call") if isinstance(o, dict) else None
        if name:
            self.picked_text = name             # setting the text must not start another search
            self.entry.set_text(name)
        self.leave_search()
        if kind == "kind":
            self.show_near(o)
        elif kind == "grid":
            self.show_grid(o)
        elif kind == "point":
            self.map.set_center(o[0], o[1], max(self.map.zoom, 13))
            self.select(o[0], o[1], label=o[2])
        else:
            if kind == "place":
                self.remember_place(o)
            self.select_object(kind, o, centre=True)

    def remember_place(self, r):
        keep = {k: r.get(k) for k in ("title", "region", "lat", "lon", "type", "icon", "phone", "web")} | {"data": None}
        old = [x for x in self.state.get("recent_places", []) if (x["title"], x["lat"]) != (keep["title"], keep["lat"])]
        self.state["recent_places"] = [keep, *old][:8]
        self.save_state()

    def show_grid(self, name):
        s, w, n, e = self.highlight = from_grid(name)
        lat, lon = (s + n) / 2, (w + e) / 2
        self.map.set_center(lat, lon, math.log2(360 / max(e - w, 1e-6) * (self.map.get_width() * 0.45) / TILE))
        self.select(lat, lon, keep_highlight=True, label=name)

    def on_search(self, *_):
        """Enter: straight to what can only be one thing, otherwise all matches to choose from."""
        q = self.entry.get_text().strip()
        if not q:
            return
        self.search_n += 1
        t, call = search.fold(q), q.upper()
        for kind, o in self.own_matches(q):
            if kind in ("grid", "point") or kind == "wpt" and search.fold(o["name"]) == t or kind in ("spot", "aprs") and o["call"] == call:
                self.pick((kind, o))
                return
        gr = self.db.known_grid(call)
        self.leave_search()
        if gr:
            c = grid_centre(gr)
            self.map.set_center(*c, max(self.map.zoom, 6))
            self.select(*c, label=f"{call} (last heard in {gr})")
            return
        kinds = [k for k in search.kinds_for(q) if t == search.fold(search.KINDS[k][1]) or t.rstrip("s") in search.KINDS[k][5].split() or
                 t in search.KINDS[k][5].split()]
        here, n = self.home(), self.search_n

        def work():
            res, err = search.find(q, here, 40, thorough=True)
            if kinds and not (res and search.fold(res[0]["title"]) == t):       # "gas": the gas stations, not Gasoline Alley
                res, err = search.near(kinds, here), ""
            GLib.idle_add(self.search_done, n, q, res, err)
        threading.Thread(target=work, daemon=True).start()

    def show_near(self, kind):
        here, n = self.home(), self.search_n

        def work():
            GLib.idle_add(self.search_done, n, search.KINDS[kind][1].lower(), search.near([kind], here), "")
        threading.Thread(target=work, daemon=True).start()

    def search_done(self, n, q, res, err):
        if n != self.search_n:
            return False
        if err or not res:
            self.toast(err or f"Nothing found for “{q}”. Try a town, address, or business name.")
            return False
        self.search_results = res
        if len(res) == 1:
            self.remember_place(res[0])
            self.select_object("place", res[0], centre=True)
            return False
        self.open_list("search")
        GLib.idle_add(self.fit_results)         # once the list has taken its place next to the map
        return False

    def fit_results(self):
        """Show us and the nearest results on the map; those far away don't make everything small."""
        r = self.search_results
        close = [x for x in r[:12] if x["km"] <= max(5, 4 * r[0]["km"])] or r[:1]
        pts = [(x["lat"], x["lon"]) for x in close]
        if min(x["km"] for x in close) < 60:
            pts.append(self.home())
        self.fit_map(pts)
        self.map.queue_draw()
        return False

    def fit_map(self, pts, most=15):
        s, n = min(p[0] for p in pts), max(p[0] for p in pts)
        w, e = min(p[1] for p in pts), max(p[1] for p in pts)
        width, height = max(200, self.map.get_width() - 140), max(200, self.map.get_height() - 200)
        k = math.cos(math.radians((s + n) / 2))
        zoom = min(math.log2(360 / max(e - w, 1e-5) * width / TILE), math.log2(360 / max((n - s) / k, 1e-5) * height / TILE))
        self.map.set_center((s + n) / 2, (w + e) / 2, min(most, zoom))

    def pins(self):
        """The search results to mark on the map: as long as their list is open."""
        return self.search_results if self.search_results and self.list_btn.get_active() and self.list_kind() == "search" else []
