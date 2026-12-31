"""The map: nothing floats on it. Keys at the right, one panel at the left, one ruler below.

The page_ files make every widget and keep them up to date (page_map.py and its neighbours). Here they are taken
out of the boxes they were made for and put into panels. Those old boxes are never shown, but whether they are "visible"
still says what is going on, so each of them switches its panel (follow()).
"""
import math
import re
import threading
import time

from gi.repository import Adw, GLib, Gtk

import feeds
import hazards
import page_fuel
import places
import search
import units
import upright
import voicenav
from cm_here import HereMaps
from cm_sail import Arrivals, Sail, Times, short
from cm_trail import Heights, Speeds, Walk, paint_hours_ahead, paint_legend
from geo import compass_point, dist_bearing, fmt_dm, fmt_latlon, to_grid
from icons import sym
from nav import TrailFollow
from page_guide import clock
from page_map import LAYER_GROUPS, LIST_KINDS, ZONES
from page_tracks import COLOURS
from tracks import lasted
from ui import L, button, clear, dropdown, hbox, icon_button, toggle_group, two_taps, vbox
from upright import Columns, SideList, not_on_tablets

WIDE = 340
RADIO_GROUPS = ("Ham radio", "Traffic")
SHORT = {  # shorter words where a column is 220 wide
    "Hazards and closed roads": "Hazards, closed roads", "Harbours and boat launches": "Harbours, launches", "Licensed radio stations": "Licensed stations",
    "Parks and protected areas": "Parks, protected areas", "Hunting and wildlife zones": "Hunting zones", "Greyline (day / night)": "Day and night line",
    "Aircraft (ADS-B)": "Aircraft", "Ships (AIS)": "Ships", "Paths to my decodes": "Paths to decodes", "My trails and roads": "My trails, roads",
    "Sea marks & buoys": "Sea marks, buoys", "PSK Reporter results": "PSK Reporter", "Where a band reaches": "Reach of a band"}


def take(w):
    """A widget out of the place its page_ file gave it."""
    p = w.get_parent()
    if isinstance(p, Gtk.Overlay):
        if p.get_child() is w:
            p.set_child(None)
        else:
            p.remove_overlay(w)
    elif isinstance(p, (Gtk.Box, Gtk.Grid, Gtk.ListBox, Gtk.FlowBox, Gtk.Stack)):
        p.remove(w)
    elif p is not None:
        p.set_child(None)
    return w


def kids(w):
    out, c = [], w.get_first_child()
    while c:
        out.append(c)
        c = c.get_next_sibling()
    return out


def css(w, classes=""):
    w.set_css_classes(classes.split())
    return w


def follow(widget, prop, do):
    """do(on) whenever a page_ file switches this, and once now."""
    widget.connect(f"notify::{prop}", lambda w, _p: do(w.get_property(prop)))
    do(widget.get_property(prop))


def key(word, do, icon=None, classes="key"):
    b = button(word, do, classes, icon)
    return b


def first_things_first(facts):
    """The lines of a place's card, when a way there is on it: how far, then what is wrong with it, then the rest. Below them there may be no room."""
    way = next((x for x in facts if re.match(r"(Water|Planned|Trail)? ?[Rr]oute <b>|Direct <b>", x)), None)
    if not way:
        return facts
    bad = [x for x in facts if x.startswith("<span foreground=") or x.startswith("With the tide at ")]
    return [way, *bad, *(x for x in facts if x is not way and x not in bad and not (way.startswith("Water") and x.startswith("Elevation ")))]


class Tick(Gtk.ToggleButton):
    """One layer: the whole row is the switch."""

    def __init__(self, word, tip, on, do):
        super().__init__(css_classes=["tick-row"], active=on, tooltip_text=tip or None)
        mark = Gtk.Image(icon_name=sym("check"), pixel_size=16, css_classes=["tick"], valign=Gtk.Align.CENTER)
        self.set_child(hbox(mark, L(word, wrap=False, ellipsize=3), spacing=10))
        self.connect("toggled", lambda b: do(b.get_active()))


class Panel(Gtk.Box):
    """Title and close key, a body that scrolls only if it has to, up to four keys along the bottom."""

    def __init__(self, title, body, footer=(), close=None, width=WIDE, scroll=True, head=()):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, css_classes=["panel"], width_request=width, hexpand=False)
        self.width = width
        self.append(not_on_tablets(Gtk.Box(css_classes=["ph-grip"], halign=Gtk.Align.CENTER)))
        if title is not None:
            self.title = title if isinstance(title, Gtk.Widget) else L(title, "head", wrap=False, ellipsize=3)
            self.title.set_hexpand(True)
            self.title.set_margin_start(16)
            self.title.set_valign(Gtk.Align.CENTER)
            top = hbox(self.title, *head, spacing=0, cls="panel-head")
            if close:
                x = icon_button("close", "Close", "")
                x.connect("clicked", lambda *_: close())
                top.append(x)
            self.append(top)
        if scroll:
            body = Gtk.ScrolledWindow(child=body, hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True, propagate_natural_width=False)
        body.set_vexpand(True)
        self.append(body)
        if footer:
            f = Gtk.Box(homogeneous=True, css_classes=["footer"])
            for b in footer:
                f.append(b)
            self.append(f)


def inset(*parts, spacing=8, **kw):
    return vbox(*parts, spacing=spacing, margin_start=16, margin_end=16, margin_top=10, margin_bottom=12, **kw)


class ChartMap(HereMaps):
    # ------------------------------------------------------------------ putting it together
    def build_map_page(self):
        super().build_map_page()
        self.cm_open, self.cm_panels, self.cm_now = [], {}, None
        self.map.set_overflow(Gtk.Overflow.HIDDEN)
        self.cm_over = Gtk.Overlay(child=take(self.map), hexpand=True, overflow=Gtk.Overflow.HIDDEN)
        self.cm_ruler = vbox(spacing=0, cls="ruler", valign=Gtk.Align.END, visible=False)
        self.cm_line = Gtk.Button(css_classes=["status-line"], valign=Gtk.Align.START, visible=False)
        self.cm_line.connect("clicked", lambda *_: self.cm_line_touched())
        self.cm_road = self.make_road_block()
        self.cm_turn = Gtk.Button(css_classes=["turn-line"], visible=False, tooltip_text="Back to the directions")
        self.cm_turn_pic, self.cm_turn_far, self.cm_turn_text = Gtk.Image(pixel_size=30), L("", "num", wrap=False), L("", "num s", wrap=False, ellipsize=3)
        self.cm_turn_text.set_max_width_chars(1)                # a long one doesn't make the panel wider
        self.cm_turn_text.set_hexpand(True)
        self.cm_turn.set_child(hbox(self.cm_turn_pic, self.cm_turn_far, self.cm_turn_text, spacing=10))
        self.cm_turn.connect("clicked", lambda *_: self.map_again())
        self.cm_side = vbox(self.cm_turn, spacing=0, halign=Gtk.Align.START, visible=False)
        self.cm_none = button("No maps on this device yet. Get maps", lambda: self.go_page("downloads"), "key main", "map")
        for k, v in (("halign", Gtk.Align.CENTER), ("valign", Gtk.Align.END), ("margin_bottom", 84), ("visible", False)):
            self.cm_none.set_property(k, v)
        for w in (self.cm_ruler, self.cm_line, self.cm_road, self.make_here_key(), self.cm_side, self.cm_none):
            self.cm_over.add_overlay(w)
        self.make_panels()
        page = hbox(self.cm_over, self.make_keys(), spacing=0)
        self.wire_panels()
        GLib.timeout_add(1000, self.cm_tick)
        return page

    def make_keys(self):
        col = self.cm_key_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["keys", "frame"], homogeneous=True, hexpand=False)
        self.cm_keys = {}
        for name, word, icon, do in (("search", "Search", "search", lambda: self.cm_toggle("search")),
                                     ("gas", "Stops", "local_gas_station", self.on_gas_key),
                                     ("layers", "Layers", "layers", lambda: self.layers_btn.set_active(not self.layers_btn.get_active())),
                                     ("list", "Lists", "format_list_bulleted", lambda: self.list_btn.set_active(not self.list_btn.get_active())),
                                     ("mark", "Mark", "flag", lambda: self.hazard_btn.set_active(not self.hazard_btn.get_active())),
                                     ("tools", "Tools", "straighten", lambda: self.cm_toggle("tools")),
                                     ("course", "North up", "navigation", lambda: self.cup_btn.set_active(not self.cup_btn.get_active())),
                                     ("follow", "Centre", "my_location", self.on_centre_key),
                                     ("in", "", "add", lambda: self.map.zoom_at(1)), ("out", "", "remove", lambda: self.map.zoom_at(-1))):
            b = Gtk.ToggleButton()
            lbl = L(word, wrap=False, xalign=0.5)
            b.set_child(vbox(Gtk.Image(icon_name=sym(icon), pixel_size=32 if word else 42), *([lbl] if word else []), spacing=1, valign=Gtk.Align.CENTER))
            b.word = lbl
            if name == "course":
                b.add_css_class("part")
            b.connect("clicked", lambda _b, do=do: (do(), self.show_keys()))
            self.cm_keys[name] = b
            col.append(b)
        col.append(self.make_more_key())        # cm_phone.py
        return col

    def show_keys(self):
        """Pressed as long as what it stands for is on; the words of the two that change."""
        k = self.cm_keys
        for name in ("search", "layers", "list", "mark", "tools"):
            k[name].set_active(self.cm_now == name)
        up = self.cup_btn.get_active()
        k["course"].set_active(up)
        k["course"].word.set_text("Course up" if up else "North up")
        k["follow"].set_active(self.follow)
        k["follow"].word.set_text("Follow" if self.follow else "Centre")
        for name in ("in", "out"):
            k[name].set_active(False)
        f = self.fuel_leg() or {}
        k["gas"].set_active(self.cm_now == "fuel" or f.get("what") == "gas" or bool(f.get("stop")))       # also on the way to one picked there, not to an address

    def on_centre_key(self):
        """Once: centre. Again while it is centred: follow. Dragging the map ends following."""
        if self.follow:
            self.follow_btn.set_active(False)
        elif self.me and self.map.near_focus(*self.me):
            self.follow_btn.set_active(True)
        else:
            self.on_me()

    # ------------------------------------------------------------------ the panels
    # ---------------- gas stations to pick from
    def make_fuel(self):
        self.cm_fuel, self.cm_fuel_kind, self.cm_fuel_seen = vbox(spacing=0), "gas", set()
        self.cm_fuel_say = L("", "body")
        self.cm_fuel_title = L("Gas", "head", wrap=False, ellipsize=3)
        self.cm_fuel_skip = key("My stops", lambda: self.open_fuel("mine"))
        self.cm_fuel_more = key("Further on", lambda: self.fill_fuel(more=True))
        tabs, self.cm_fuel_tabs = Gtk.Box(css_classes=["tabs", "fuel-tabs"], homogeneous=True), {}
        for name, (word, _kinds, icon) in page_fuel.TABS.items():
            t = Gtk.ToggleButton(child=Gtk.Image(icon_name=sym(icon), pixel_size=26), group=self.cm_fuel_tabs.get("gas"), active=name == "gas", tooltip_text=word)
            t.connect("clicked", lambda _b, name=name: self.open_fuel(name))
            self.cm_fuel_tabs[name] = t
            tabs.append(t)
        self.cm_fuel_which = toggle_group([(k, v[0]) for k, v in page_fuel.FUELS.items()], "gas", lambda k: k and k != self.cm_fuel_kind and self.cm_fuel_kind in page_fuel.FUELS and self.open_fuel(k))
        self.cm_fuel_which.add_css_class("fuel-which")
        tail = Gtk.Box(homogeneous=True, spacing=8)
        tail.append(self.cm_fuel_more)
        tail.append(self.cm_fuel_skip)
        self.cm_fuel_find = key("Find an address or place", self.find_stop, "search")
        tail.append(self.cm_fuel_find)
        return Panel(self.cm_fuel_title, vbox(tabs, self.cm_fuel_which, self.cm_fuel, inset(self.cm_fuel_say, tail), spacing=0), close=lambda: self.cm_want("fuel", False))

    def on_gas_key(self):
        if self.cm_now == "fuel":
            self.cm_want("fuel", False)
        else:
            self.open_fuel()

    def fill_stops(self):
        """The stops of this trip, the next first."""
        self.cm_fuel_turn = None
        self.cm_fuel_title.set_text("My stops")
        self.cm_fuel_find.set_visible(True)
        self.cm_fuel_skip.set_visible(False)
        stops = self.stops_left()
        now = getattr(self, "trip_now", None)
        times = self.arrivals(now["left_s"], getattr(self, "left_km", 0)) if now else []
        self.cm_fuel_say.set_text("" if stops else "No stops on this trip.")
        self.cm_fuel_say.set_visible(not stops)
        for i, (lat, lon, name) in enumerate(stops[:5]):
            far = ""
            if i < len(times) and times[i][1] is not None:
                far = f"{voicenav.show_dist(times[i][2] * 1000)}, there at {clock(time.time() + times[i][1], self.zone)[-5:]}"
            if self.unsure_at(lat, lon):
                far = "House number not on the map" + (f" · {far}" if far else "")
            words = vbox(L(f"{i + 1}. {name}", "fuel-name", wrap=False, ellipsize=3), L(far, "sm", wrap=False, ellipsize=3), spacing=0, valign=Gtk.Align.CENTER, hexpand=True)
            words.add_css_class("fuel-stop")
            self.cm_fuel.append(hbox(words, button("Leave out", lambda at=(lat, lon): self.leave_out(at), "fuel-shut"), spacing=0))
        f = self.fuel_leg() or {}
        end = f.get("goal") if f.get("dest") else None if f else self.going_now()[0].get("goal", {}).get("name") if self.guiding else None
        if end:
            at = f.get("dest") or (self.route or {}).get("dest")
            no = at and self.unsure_at(*at[:2])
            words = vbox(L(end, "fuel-name", wrap=False, ellipsize=3), L(("House number not on the map" if no else "Destination") + (f", there at {clock(time.time() + times[-1][1], self.zone)[-5:]}" if times and times[-1][1] is not None else ""), "sm", wrap=False, ellipsize=3), spacing=0)
            words.add_css_class("fuel-stop")
            self.cm_fuel.append(words)

    def find_stop(self):
        """Any address: what is found there has the keys to make it a stop or the destination."""
        self.cm_want("fuel", False)
        self.cm_want("search", True)

    def leave_out(self, at):
        i = next((i for i, s in enumerate(self.stops_left()) if tuple(s[:2]) == tuple(at)), None)
        if i is None:
            self.fill_fuel()                    # been there by now
            return
        self.drop_stop(i)
        if i:
            self.fill_fuel()
        else:
            self.cm_want("fuel", False)

    def open_fuel(self, kind="gas"):
        """The stops on the way: gas first, that is when it matters most."""
        self.cm_fuel_kind = kind
        for name, t in self.cm_fuel_tabs.items():
            t.set_active(name == ("gas" if kind in page_fuel.FUELS else kind if kind in self.cm_fuel_tabs or kind == "mine" else "shops"))
        self.cm_fuel_which.set_visible(kind in page_fuel.FUELS)
        if kind in page_fuel.FUELS:
            self.cm_fuel_which.set_active_name(kind)
        if "fuel" in self.cm_open:              # it lies under another panel
            self.cm_open.remove("fuel")
        if self.cm_now != "fuel":
            self.cm_want("fuel", True)
        self.fill_fuel()

    def fill_fuel(self, more=False):
        clear(self.cm_fuel)
        if not more:
            self.cm_fuel_seen = set()
        self.cm_fuel_more.set_visible(False)
        self.cm_fuel_find.set_visible(False)
        self.cm_fuel_say.set_visible(True)
        if self.cm_fuel_kind == "mine":
            self.fill_stops()
            return
        self.cm_fuel_title.set_text(page_fuel.STOPS[self.cm_fuel_kind][0])
        if self.cm_fuel_kind == "shops":        # first which kind
            self.cm_fuel_turn = None
            self.cm_fuel_say.set_visible(False)
            self.cm_fuel_skip.set_visible(False)        # no room for it here
            grid = Gtk.Grid(column_homogeneous=True, column_spacing=8, row_spacing=8, margin_start=16, margin_end=16, margin_top=12)
            for i, (name, (word, _kinds)) in enumerate(page_fuel.SHOPS.items()):
                grid.attach(key(word, lambda name=name: self.open_fuel(name), classes="key small"), i % 2, i // 2, 1, 1)
            self.cm_fuel.append(grid)
            return
        self.cm_fuel_skip.set_visible(bool(self.guiding))
        if not self.me:
            self.cm_fuel_say.set_text("No GPS position yet.")
            return
        self.cm_fuel_say.set_text("Looking along the way")
        self.cm_fuel_turn = turn = object()
        self.fuel_choices(self.fuel_rows(), lambda found: self.cm_fuel_turn is turn and self.show_fuel(found), self.cm_fuel_kind, set(self.cm_fuel_seen))

    def fuel_rows(self):
        """So many fit under each other: one less where something is said below."""
        return page_fuel.LISTED - bool(page_fuel.FUELS.get(self.cm_fuel_kind, [""])[-1])

    def show_fuel(self, found):
        clear(self.cm_fuel)
        note = page_fuel.FUELS.get(self.cm_fuel_kind, [""])[-1]
        self.cm_fuel_say.set_text(note if found else " ".join(("No more on the way." if self.cm_fuel_seen else "None found.", note)).strip())
        self.cm_fuel_say.set_visible(not found or bool(note))
        self.cm_fuel_seen |= {p["id"] for p, _r, _c in found}
        self.cm_fuel_more.set_visible(len(found) == self.fuel_rows())
        now = self.route["dest"] if self.fuel_leg() else None
        for p, r, cost in sorted(found, key=lambda x: x[1]["km"]):
            here = bool(now) and dist_bearing(p["lat"], p["lon"], *now)[0] < 0.15
            far = voicenav.show_dist(r["km"] * 1000)
            more = f"{far}, {max(1, round(cost / 60))} min extra" if cost is not None else f"{far}, {max(1, round(r['s'] / 60))} min"
            words = vbox(L(p["name"], "fuel-name", wrap=False, ellipsize=3), L(" · ".join(x for x in (p.get("town") or p.get("address"), page_fuel.about(p, self.cm_fuel_kind)) if x), "sm", wrap=False, ellipsize=3),
                         L(("Going there, " if here else "") + more, "fuel-far", wrap=False, ellipsize=3), spacing=0, valign=Gtk.Align.CENTER, hexpand=True)
            go = Gtk.Button(child=words, css_classes=["fuel-row"], hexpand=True)
            go.connect("clicked", lambda _b, p=p, r=r: self.pick_fuel(p, r))
            closed = button("Closed?", None, "fuel-shut")
            row = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT, transition_duration=150, vhomogeneous=True)
            row.add_named(hbox(go, closed, spacing=0), "row")
            ask = Gtk.Box(homogeneous=True, css_classes=["fuel-ask"])
            for word, good in (("Closed now", False), ("Closed\nfor good", True)):
                ask.append(button(word, lambda p=p, good=good: self.shut_fuel(p, good), "fuel-shut"))
            ask.append(button("Back", lambda row=row: row.set_visible_child_name("row"), "fuel-shut"))
            row.add_named(ask, "ask")
            closed.connect("clicked", lambda _b, row=row: row.set_visible_child_name("ask"))
            self.cm_fuel.append(row)

    def pick_fuel(self, p, r):
        if self.fuel_busy:
            return
        self.cm_want("fuel", False)
        f, kind = self.fuel_leg(), self.cm_fuel_kind
        if f and f.get("stop", f.get("what", "gas")) != kind:           # of another kind: one more stop. Of the same: this one instead
            self.add_stop(p["lat"], p["lon"], p["name"], "gas" if kind in page_fuel.FUELS else "stop", kind)
            return
        self.fuel_busy = True
        me, opts = self.me, dict(self.route_opts())
        heading = self.course if self.moving() and (self.speed or 0) > 4 else None

        def work():                             # from where we are by now
            new = feeds.route([me, (p["lat"], p["lon"])], opts=opts, heading=heading, off_highway=True)[0]
            GLib.idle_add(lambda: self.fuel_found((p, new or r), "gas" if kind in page_fuel.FUELS else "stop", kind) and False)
        threading.Thread(target=work, daemon=True).start()

    def shut_fuel(self, p, good):
        self.mark_closed(p["lat"], p["lon"], p["name"], good)
        self.fill_fuel()

    def make_panels(self):
        P = self.cm_panels
        P["fuel"] = self.make_fuel()
        P["search"] = self.make_search()
        P["layers"] = self.make_layers()
        P["list"] = self.make_lists()
        P["track"] = self.make_track()
        P["place"] = self.make_place()
        P["mark"] = self.make_mark()
        P["tools"] = self.make_tools()
        P["plan"] = self.make_plan()
        P["measure"] = self.make_measure()
        P["frame"] = self.make_frame()
        P["area"] = self.make_area()
        P["anchor"] = self.make_anchor()
        P["mob"] = self.make_mob()
        P["guide"] = self.make_guide()
        P["trail"] = self.make_trail()
        P["rec"] = self.make_rec()
        P["here"] = self.make_here()
        P["legend"] = self.make_legend()
        P["compass"] = Panel("Compass", inset(), close=lambda: self.cm_want("compass", False))

    def wire_panels(self):
        w = self.cm_want
        follow(self.info_rev, "reveal-child", lambda on: w("place", on))
        follow(self.layers_btn, "active", lambda on: w("layers", on))
        follow(self.list_btn, "active", lambda on: self.cm_list_or_track())
        self.sheet_stack.connect("notify::visible-child-name", lambda *_: self.cm_list_or_track())
        for box, name in ((self.plan_bar, "plan"), (self.area_bar, "area"), (self.hz_bar, "mark"), (self.mob_banner, "mob"),
                          (self.guide_box, "guide"), (self.trail_box, "trail"), (self.rec_bar, "rec")):
            follow(box, "visible", lambda on, name=name: w(name, on))
        follow(self.measure_btn, "active", lambda on: w("measure", on))
        follow(self.sat_btn, "active", lambda on: w("frame", on))
        for bar in (self.wx_bar, self.reach_bar):
            follow(bar, "visible", lambda _on: self.cm_show_ruler())
        self.follow_btn.connect("toggled", lambda *_: self.show_keys())
        self.cup_btn.connect("toggled", lambda *_: self.show_keys())
        self.road_box.connect("notify::visible", lambda *_: self.cm_show())
        self.show_keys()

    def cm_list_or_track(self):
        on = self.list_btn.get_active()
        track = self.sheet_stack.get_visible_child_name() == "track"
        self.cm_want("track", on and track)
        self.cm_want("list", on and not track)

    ALWAYS_BELOW = ("guide", "trail", "rec")            # shown when nothing was opened over them

    def cm_want(self, name, on):
        """This panel is needed, or no longer. The one opened last is seen; closing it brings back the one below."""
        if on == (name in self.cm_open):
            return
        if on:
            self.cm_open.append(name)
        else:
            self.cm_open.remove(name)
        self.cm_show()

    def cm_toggle(self, name):
        on = self.cm_now != name
        if on and name in self.cm_open:
            self.cm_open.remove(name)
        self.cm_want(name, on)
        if name == "search":
            if on:
                self.entry.grab_focus()
            else:
                self.leave_search()

    def cm_show(self):
        over = [n for n in self.cm_open if n not in self.ALWAYS_BELOW]
        below = [n for n in self.ALWAYS_BELOW if n in self.cm_open]
        name = over[-1] if over else below[0] if below else None
        if name != self.cm_now:
            old = self.cm_side.get_last_child()
            if old is not self.cm_turn:
                self.cm_side.remove(old)
            self.cm_now = name
            self.cm_turn.set_visible("guide" in self.cm_open and name != "guide")
            if name:
                self.cm_side.append(self.cm_panels[name])
            self.cm_side.set_visible(bool(name))
        under = self.ph_place_panel()
        self.map.set_free(self.cm_width(), under + (self.cm_ruler.measure(Gtk.Orientation.VERTICAL, -1)[1] if self.cm_ruler.get_visible() else 0))
        self.wx_legend.set_visible(not name)            # no room for it beside a panel
        for w in (self.cm_ruler, self.cm_line, self.cm_road):
            w.set_margin_start(self.cm_width())
        self.cm_road.set_visible(self.road_box.get_visible() and name not in ("guide", "layers", "search"))
        self.show_line()
        if hasattr(self, "cm_keys"):
            self.show_keys()
            self.cm_show_ruler()                    # some panels have a chart there

    def cm_width(self):
        return self.cm_panels[self.cm_now].width if self.cm_now and not self.ph_on else 0

    def map_again(self):
        """Map touched in the section bar while the map is open: the panel goes."""
        for name in [n for n in self.cm_open if n not in self.ALWAYS_BELOW and n != "mob"]:
            self.cm_close(name)

    def cm_close(self, name):
        {"place": self.close_card, "layers": lambda: self.layers_btn.set_active(False), "list": lambda: self.list_btn.set_active(False),
         "track": lambda: self.list_btn.set_active(False), "plan": lambda: self.plan_btn.set_active(False), "area": lambda: self.area_btn.set_active(False),
         "mark": lambda: self.hazard_btn.set_active(False), "measure": lambda: self.measure_btn.set_active(False), "frame": lambda: self.sat_btn.set_active(False),
         "search": self.leave_search}.get(name, lambda: self.cm_want(name, False))()

    # ---------------- search
    def make_search(self):
        for w in (self.entry, self.hint_box):
            take(w)
        for m in ("top", "bottom", "start", "end"):
            getattr(self.entry, f"set_margin_{m}")(0)
            getattr(self.hint_box, f"set_margin_{m}")(0)
        self.entry.set_valign(Gtk.Align.CENTER)
        self.hint_box.set_vexpand(True)
        kinds = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, homogeneous=True, css_classes=["side"], width_request=150, valign=Gtk.Align.START)
        for word, text in (("Fuel", "fuel"), ("Food", "restaurant"), ("Groceries", "grocery"), ("Repairs", "garage"), ("Camping", "camping"), ("Hospital", "hospital")):
            b = Gtk.Button(label=word, height_request=52)
            b.get_child().set_xalign(0)
            b.connect("clicked", lambda _b, t=text: (self.entry.set_text(t), self.entry.set_position(-1)))
            kinds.append(b)
        body = Columns(vbox(self.hint_box, hexpand=True), SideList(kinds), spacing=0, phone_only=True)
        return Panel(self.entry, body, close=self.leave_search, width=690, scroll=False)

    def leave_search(self):
        super().leave_search()
        self.cm_want("search", False)

    def show_hints(self, items):
        super().show_hints(items)
        self.hint_box.set_visible(True)                 # the panel stays as it is, with or without results

    # ---------------- layers
    def make_layers(self):
        page = self.sheet_stack.get_child_by_name("layers")
        take(self.sheets_pick)
        take(self.chart_save_btn)
        for w in (self.chart_save_lbl, self.chart_bg_lbl, self.band_dd, self.win_dd):
            take(w)
        box = page.get_child()
        box = box.get_child() if isinstance(box, Gtk.Viewport) else box
        legend = next(w for w in kids(box) if isinstance(w, Gtk.Label) and "SNR" in w.get_text())
        take(legend)
        base = toggle_group([("street", "Street"), ("topo", "Topo"), ("marine", "Marine"), ("satellite", "Satellite"), ("online", "Online")], self.state.get("base", "street"), self.set_base)
        colours = toggle_group([("light", "Day"), ("dark", "Night"), ("auto", "By the sun")], self.state.get("map_colours", "auto"),
                               lambda k: self.set_look("map_colours", k))
        self.cm_base = base
        base.set_homogeneous(False)
        colours.set_homogeneous(False)
        base.set_hexpand(True)
        far = take(self.aprs_range.get_child())
        self.aprs_range = far
        for m in ("start", "end"):
            getattr(far, f"set_margin_{m}")(0)
        far.set_visible(self.layers.get("aprs", False))
        old, self.layer_switches = self.layer_switches, {}
        columns = {"map": [vbox(spacing=0, hexpand=True) for _ in range(3)], "radio": [vbox(spacing=0, hexpand=True) for _ in range(2)]}
        where = {"Water": 0, "Navigation": 0, "Weather": 1, "Terrain": 1, "On land and water": 2, "Ham radio": 0, "Traffic": 1}
        for title, items in LAYER_GROUPS:
            col = columns["radio" if title in RADIO_GROUPS else "map"][where[title]]
            parts = [items] if title != "On land and water" else [[x for x in items if x[0] not in ZONES], [x for x in items if x[0] in ZONES]]
            for n, part in enumerate(parts):
                if n:
                    col = columns["map"][1]
                col.append(L({"On land and water": "Land and water"}.get(title, title) if not n else "Zones", "lb", margin_top=8, margin_bottom=2))
                for k, word, tip in part:
                    t = Tick(SHORT.get(word, word), tip, old[k].get_active(), lambda on, k=k: self.on_layer(k, on))
                    self.layer_switches[k] = t
                    col.append(t)
                    if k == "aprs":
                        far.set_margin_start(28)
        right = columns["radio"][1]
        right.append(L("My decodes", "lb", margin_top=10, margin_bottom=4))
        right.append(hbox(self.band_dd, self.win_dd, homogeneous=True))
        right.append(legend)
        legend.set_margin_top(8)
        right.append(far)
        stack = Gtk.Stack(vexpand=True)
        for name, cols in columns.items():
            stack.add_named(Gtk.ScrolledWindow(child=Columns(*cols, spacing=14, homogeneous=True, phone_only=True, margin_start=16, margin_end=12, margin_bottom=8),
                                               hscrollbar_policy=Gtk.PolicyType.NEVER), name)
        self.cm_layer_pick = pick = toggle_group([("map", "Map"), ("radio", "Radio")], "map", lambda n: n and stack.set_visible_child_name(n))
        self.chart_save_btn.set_css_classes(["key"])
        self.chart_save_btn.set_label(self.chart_save_btn.get_label())      # a plain word, which may take two lines here
        self.chart_save_btn.get_child().set_wrap(True)
        self.chart_save_btn.get_child().set_justify(Gtk.Justification.CENTER)
        self.cm_chart_row = chart = vbox(L("Marine charts", "lb", margin_top=8, margin_bottom=2), self.chart_save_btn, self.chart_save_lbl, self.chart_bg_lbl, spacing=4)
        for w in (self.chart_save_lbl, self.chart_bg_lbl):
            w.set_max_width_chars(24)
        columns["map"][2].append(chart)             # where there is room
        self.cm_names = Tick("Names and roads", None, self.sat_names.get_active(), self.sat_names.set_active)
        self.cm_sat_row = vbox(L("Satellite", "lb", margin_top=8, margin_bottom=2), self.cm_names,
                               key("Save an area", lambda: self.sat_btn.set_active(True), "download"), spacing=4, visible=self.state.get("base") == "satellite")
        columns["map"][2].append(self.cm_sat_row)
        head = inset(Columns(SideList(base), SideList(colours), spacing=8, phone_only=True), self.sheets_pick)
        head.set_margin_bottom(0)
        chart.set_visible(self.state.get("base") == "marine")
        pick.set_margin_end(12)
        pick.set_valign(Gtk.Align.CENTER)
        return Panel("Layers", vbox(head, stack, spacing=0), close=lambda: self.layers_btn.set_active(False), width=690, scroll=False, head=[pick])

    def set_base(self, k):
        super().set_base(k)
        if k and hasattr(self, "cm_chart_row"):
            self.cm_chart_row.set_visible(k == "marine")
            self.cm_sat_row.set_visible(k == "satellite")
            if self.cm_base.get_active_name() != k:
                self.cm_base.set_active_name(k)

    # ---------------- lists
    def make_lists(self):
        for w in (self.list_dd, self.list_hdr):
            take(w)
        rows = self.listbox.get_parent()
        while not isinstance(rows, Gtk.ScrolledWindow):
            rows = rows.get_parent()
        take(rows)
        grid = Gtk.Grid(column_homogeneous=True, css_classes=["choice-grid"])
        self.cm_kinds = []
        for i, (_, word) in enumerate(LIST_KINDS):
            b = Gtk.ToggleButton(label={"Trails & tracks": "Tracks", "Search results": "Found", "PSK Reporter": "PSK Rep.", "Area alerts": "Areas",
                                        "My decodes": "Decodes"}.get(word, word), height_request=44)
            b.connect("clicked", lambda _b, i=i: (self.list_dd.set_selected(i), self.show_list_kind()))
            self.cm_kinds.append(b)
            grid.attach(b, i % 4, i // 4, 1, 1)
        self.list_dd.connect("notify::selected", lambda *_: self.show_list_kind())
        self.show_list_kind()
        self.list_hdr.set_margin_start(16)
        self.list_hdr.set_margin_end(12)
        rows.set_margin_start(10)
        rows.set_margin_end(4)
        return Panel("Lists", vbox(grid, self.list_hdr, rows, spacing=6), close=lambda: self.list_btn.set_active(False), scroll=False)

    def show_list_kind(self):
        for i, b in enumerate(self.cm_kinds):
            b.set_active(i == self.list_dd.get_selected())

    # ---------------- a track that is open for editing
    def make_track(self):
        page = self.sheet_stack.get_child_by_name("track")
        parts = kids(page)
        for w in parts:
            take(w)
        top = parts[0]
        self.sheet_stack.get_child_by_name("track").append(Gtk.Box())       # the page has to stay: its name says what is open
        name = take(self.tk_name)
        rename = take(kids(top)[-1])
        css(rename, "")
        css(name, "head")
        name.set_ellipsize(3)
        for w in (self.tk_chart, self.tk_here, self.tk_cut, self.tk_note):
            take(w)
        css(self.tk_here, "num s")
        self.tk_here.set_wrap(False)
        self.tk_here.set_ellipsize(3)
        for w in (self.tk_cut, self.tk_note):
            css(w, "key small")
            w.set_valign(Gtk.Align.CENTER)
        self.cm_speeds = vbox(hbox(L("Speed", "num s", wrap=False), self.tk_here, self.tk_cut, self.tk_note, spacing=14), self.tk_chart,
                              spacing=2, margin_start=12, margin_end=12, margin_top=5, margin_bottom=5)
        self.cm_speeds.inside = self.cm_speeds
        parts = [w for w in parts[1:] if w is not self.tk_chart and (w.get_first_child() or not isinstance(w, Gtk.Box))]         # without the emptied row
        return Panel(name, vbox(*parts, spacing=8, margin_start=14, margin_end=10, margin_top=8, margin_bottom=8),
                     close=self.close_track, width=400, scroll=False, head=[rename])

    # ---------------- what was touched
    def make_place(self):
        actions = self.route_btn.get_parent()
        parts = kids(actions)
        wrap = Adw.WrapBox(child_spacing=8, line_spacing=8)
        for w in parts[:-2]:                            # the last two: an empty box and the close key
            take(w)
            if w not in (self.route_btn, self.topo_mode):       # here there are four keys for the ways to go
                wrap.append(w)
        wrap.add_css_class("place-keys")
        self.cm_way_to, self.cm_ways = None, {}
        ways = Gtk.Grid(column_spacing=8, row_spacing=8, column_homogeneous=True)
        for i, (k, word, icon) in enumerate((("road", "By road", "directions_car"), ("trail", "On foot", "hiking"), ("marine", "By boat", "directions_boat"), ("direct", "Straight", "straight"))):
            b = self.cm_ways[k] = key(word, lambda k=k: self.cm_go_by(k), icon)
            ways.attach(b, i % 2, i // 2, 1, 1)
        self.cm_ways_box = vbox(L("Go there", "lb"), ways, spacing=4)
        places.OWN[:] = [list(o) for o in self.state.get("station_marks", [])]
        self.cm_sells = {c: key(word, lambda c=c: self.mark_station(c)) for c, word in (("d", "Diesel"), ("p", "Propane"), ("x", "Exchange"))}
        sells = Gtk.Box(homogeneous=True, spacing=8, css_classes=["place-keys"])
        for b in self.cm_sells.values():
            sells.append(b)
        self.cm_sells_box = vbox(L("It has (touch to put right)", "lb"), sells, spacing=4)
        self.hz_buttons.set_orientation(Gtk.Orientation.VERTICAL)
        for w in (self.info_title, self.info_body):
            take(w)
        self.info_body.set_max_width_chars(36)
        self.info_title.lbl.set_max_width_chars(24)
        sight = Gtk.DrawingArea(content_height=112, hexpand=True)       # heights are drawn along the bottom of the map here
        sight.set_draw_func(lambda _a, cr, w, h: self.draw_los_profile(cr, w, h))
        self.cm_sight = vbox(L("Line of sight: the ground, the straight line and the room it needs", "num s", wrap=False), sight, spacing=2,
                             margin_start=12, margin_end=12, margin_top=6, margin_bottom=6)
        self.cm_sight.inside = self.cm_sight
        self.cm_far, self.cm_far_more = L("", "num xl", wrap=False), L("", "sm")
        self.cm_far_box = vbox(self.cm_far, self.cm_far_more, spacing=0)
        self.cm_coords = L("", "sm", selectable=False)
        self.cm_add_stop = key("Add as a stop", self.on_add_stop, "add", "key main")
        self.cm_last, self.cm_new_goal = key("Go there last", lambda: self.on_add_stop(self.go_last)), key("New destination", self.on_new_goal)
        self.cm_goal_keys = Gtk.Box(homogeneous=True, spacing=8)
        self.cm_goal_keys.append(self.cm_last)
        self.cm_goal_keys.append(self.cm_new_goal)
        self.cm_sign, self.cm_sign_says = Gtk.Box(visible=False, valign=Gtk.Align.START), L("", "body", markup=True, visible=False)
        body = vbox(hbox(self.cm_sign, self.info_title, spacing=10), self.cm_sign_says, self.make_photo(), self.cm_far_box, self.cm_ways_box, vbox(self.cm_add_stop, self.cm_goal_keys, spacing=8), self.cm_sells_box, wrap, self.info_body, self.cm_coords, spacing=12, margin_start=16, margin_end=14, margin_top=12, margin_bottom=12)
        here = key("Mark a danger here", lambda: self.hazard_btn.set_active(True), "warning", "")
        return Panel("Place", body, [here], close=self.close_card)

    def mark_station(self, mark):
        """Touched: it has this, or, when it was thought to have it, it hasn't. Kept here, stronger than the list, also after a new list."""
        o = self.sel_obj
        here = {"lat": o["lat"], "lon": o["lon"], "name": o["title"]}
        places.say(here, mark, mark not in (o.get("has") or ""))
        self.set_state("station_marks", [list(x) for x in places.OWN])
        there = [p for p in places.by_kind([o["type"]], (o["lat"], o["lon"]), 0.05, 9) if p["name"] == o["title"]]
        if there:
            self.sel_obj = search.result(there[0], self.home())
        self.update_info()

    SPEEDS = Speeds

    def fit_points(self, pts):
        """The whole track in the part of the map that the panel and the chart leave free."""
        south, north, west, east = min(p[0] for p in pts), max(p[0] for p in pts), min(p[1] for p in pts), max(p[1] for p in pts)
        lat = (south + north) / 2
        wide, high = max(200, self.map.get_width() - 400), max(150, self.map.get_height() - 160)
        zoom = math.log2(360 / 256 * min(wide * 0.86 / max(east - west, 1e-4), high * 0.82 * math.cos(math.radians(lat)) / max(north - south, 1e-4)))
        self.map.set_center(lat, (west + east) / 2, max(3, min(17, zoom)))

    def show_track(self):
        legs = self.tk["legs"]
        self.tk_chart.legs = [(len(leg["pts"]), COLOURS[i % len(COLOURS)]) for i, leg in enumerate(legs) if self.tk_leg in (None, i)]
        super().show_track()

    def on_add_stop(self, do=None):
        if self.selected:
            at, name = tuple(self.selected), self.info_title.lbl.get_text().strip() or "The place"
            if isinstance(self.sel_obj, dict) and self.sel_obj.get("street_only"):
                self.unsure_of(self.sel_obj)
            self.close_card()
            (do or self.add_stop)(*at, name)

    def on_new_goal(self):
        self.on_add_stop(self.set_goal)

    def cm_go_by(self, k):
        if not self.me:
            self.toast("No GPS position yet.")
            return
        self.cm_way_to = k
        self.on_route()

    def route_done(self, r, err, n):
        super().route_done(r, err, n)
        if r and self.route is r and self.selected and not self.guiding:
            self.list_btn.set_active(False)         # stay on the place, with Start; its Route key opens the list

    def way_wanted(self):
        return self.cm_way_to or super().way_wanted()

    # ---------------- marking
    DANGERS = {"washout": "Washout", "obstacle": "Tree, obstacle", "ice": "Ice, bad road", "animals": "Animals", "shallow": "Shallow", "rock": "Rock, wreck",
               "debris": "Log, debris", "gear": "Nets, gear", "buoy": "Buoy missing"}

    def make_mark(self):
        cells = Gtk.Grid(column_homogeneous=True, css_classes=["choice-grid"])
        for i, k in enumerate(hazards.OWN):
            name, icon = hazards.KINDS[k][:2]
            word = L(self.DANGERS.get(k, name), wrap=False, ellipsize=3)
            b = Gtk.Button(child=hbox(Gtk.Image(icon_name=sym(icon), pixel_size=24), word, spacing=12, margin_start=14), height_request=58, tooltip_text=name)
            b.connect("clicked", lambda _b, k=k: self.mark_hazard(k))
            cells.attach(b, i % 2, i // 2, 1, 1)
        css(take(self.hz_where), "lb")
        self.cm_where = toggle_group([("here", "Where I am"), ("map", "Touch the map")], "here", self.on_mark_where)
        self.cm_where.set_hexpand(True)
        sources = take(kids(self.hz_bar.get_first_child())[2])          # which reports are fetched; the boat's draft
        body = vbox(vbox(self.cm_where, self.hz_where, spacing=8, margin_start=16, margin_end=16, margin_top=10, margin_bottom=6), cells, spacing=0)
        foot = [key("Waypoint", lambda: (self.hazard_btn.set_active(False), self.on_waypoint_here()), None, ""),
                key("Area alert", lambda: self.area_btn.set_active(True), None, ""), key("App fault", self.on_app_problem, None, "")]
        return Panel("Mark", body, foot, close=lambda: self.hazard_btn.set_active(False), head=[sources])

    def on_mark_where(self, k):
        if k == "here" and self.hz_at != self.me:
            self.hz_at = self.me
            self.show_hazard_place("where you are")
        elif k == "map" and self.hz_at == self.me:
            self.hz_at = None
            self.show_hazard_place("")

    def show_hazard_place(self, what):
        super().show_hazard_place(what)
        self.hz_where.set_text(f"A danger {what}" if self.hz_at else "Touch the map where it is, then what it is" if self.me else "No GPS position. Touch the map where it is")
        want = "here" if self.hz_at and what == "where you are" else "map"
        if self.cm_where.get_active_name() != want:
            self.cm_where.set_active_name(want)

    # ---------------- tools
    def make_tools(self):
        rows = vbox(spacing=0)

        def tool(icon, word, do):
            b = Gtk.Button(child=hbox(Gtk.Image(icon_name=sym(icon), pixel_size=26), L(word, wrap=False), spacing=16), css_classes=["tool-row"], height_request=64)
            b.connect("clicked", lambda *_: (self.cm_want("tools", False), do()))
            rows.append(b)
            return b
        tool("route", "Plan a route", lambda: self.plan_btn.set_active(True))
        tool("straighten", "Measure", lambda: self.measure_btn.set_active(True))
        self.cm_rec_row = tool("fiber_manual_record-fill", "Record a track", lambda: self.rec_btn.set_active(not self.rec_btn.get_active()))
        tool("photo_camera", "Photo of this place", self.cam_photo)
        tool("videocam", "Dashcam", lambda: self.go_page("cam"))
        tool("anchor", "Anchor watch", lambda: self.cm_want("anchor", True))
        tool("notifications_active", "Area alert", lambda: self.area_btn.set_active(True))
        tool("undo", "Go back the way I came", self.on_way_back)
        tool("cell_tower", "Line of sight", self.on_los_tool)
        tool("explore", "Azimuth map", lambda: self.open_azimuth({"name": self.az_place_name(*self.selected), "at": self.selected} if self.selected else None))
        return Panel("Tools", rows, close=lambda: self.cm_want("tools", False))

    def on_los_tool(self):
        if self.selected:
            self.info_rev.set_reveal_child(True)
            self.on_los()
        else:
            self.toast("Touch the place on the map first, then Line of sight.")

    def make_plan(self):
        for w in kids(self.plan_bar):
            take(w)
        self.plan_lbl.set_wrap(True)
        body = inset(L("Touch the map to add turn points, in the order you will pass them.", "sm"), self.plan_lbl)
        return Panel("Plan a route", body, [key("Undo", self.on_plan_undo, None, ""), key("Cancel", lambda: self.plan_btn.set_active(False), None, ""),
                                            key("Go", self.on_plan_go, None, "go")], close=lambda: self.plan_btn.set_active(False))

    def make_measure(self):
        for w in (self.ms_total, self.ms_also, self.ms_cross, self.ms_legs, self.ms_add, self.ms_me, self.ms_undo, self.ms_shape, self.ms_clear):
            take(w)
        css(self.ms_total, "num xl")
        for w in (self.ms_also, self.ms_list):
            css(w, "sm")
        css(self.ms_cross, "num s")
        for w in (self.ms_also, self.ms_cross):
            w.set_wrap(True)
            w.set_max_width_chars(34)
        self.ms_cross.set_size_request(-1, 66)          # three lines: the keys below must stay where they are
        self.ms_cross.set_valign(Gtk.Align.END)
        self.ms_cross.set_yalign(1)
        self.ms_legs.set_max_content_height(-1)
        self.ms_legs.set_vexpand(True)
        self.ms_list.set_valign(Gtk.Align.START)
        css(self.ms_add, "key go tall")
        for w in (self.ms_undo, self.ms_shape, self.ms_clear):
            css(w, "")
        css(self.ms_me, "key")
        return Panel("Measure", vbox(inset(self.ms_total, self.ms_also, spacing=2), inset(self.ms_legs, vexpand=True), inset(self.ms_cross, self.ms_me, self.ms_add), spacing=0),
                     [self.ms_undo, self.ms_shape, self.ms_clear], close=lambda: self.measure_btn.set_active(False), scroll=False)

    SAT_KEY, SAT_NAME, SAT_SUB, SAT_BETWEEN, SAT_ROOM = "key small", "num s", "sm", "\n", (44, 84, 52, 44)

    def make_frame(self):
        """Which area of the satellite map to keep, and those that are kept."""
        for w in (self.sat_size, self.sat_about, self.sat_note, self.sat_detail, self.sat_save):
            take(w)
        css(self.sat_size, "num xl")
        for w in (self.sat_about, self.sat_note):
            css(w, "sm")
            w.set_wrap(True)
            w.set_max_width_chars(38)
        self.sat_note.set_size_request(-1, 62)          # up to three lines: what lies below must stay where it is
        self.sat_note.set_yalign(0)
        css(self.sat_save, "key go tall")
        kept = Gtk.ScrolledWindow(child=self.sat_new_list(), hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        return Panel("Satellite offline", vbox(inset(L("Move and zoom the map until the frame holds the area.", "sm"), self.sat_size, self.sat_about, spacing=2),
                                               inset(L("Detail", "lb"), self.sat_detail, self.sat_note, self.sat_save), inset(L("Saved areas", "lb"), kept, vexpand=True), spacing=0),
                     close=lambda: self.sat_btn.set_active(False), scroll=False)

    MS_BETWEEN = "\n"

    def ms_show(self):
        super().ms_show()
        if self.cm_now == "measure":
            self.cm_show_ruler()

    def make_area(self):
        for w in (self.area_kind, self.area_when, self.area_name, self.area_lbl):
            take(w)
        self.area_lbl.set_wrap(True)
        body = inset(self.area_kind, L("Warn when", "lb"), self.area_when, self.area_name, self.area_lbl, button("Put a point where I am", self.on_area_here, "key", "my_location"))
        return Panel("Area alert", body, [key("Undo", self.on_area_undo, None, ""), key("Cancel", lambda: self.area_btn.set_active(False), None, ""),
                                          key("Save", self.on_area_save, None, "main")], close=lambda: self.area_btn.set_active(False))

    # ---------------- the anchor
    def make_anchor(self):
        self.cm_anchor_dist, self.cm_anchor_of = L("", "big xl", wrap=False), L("", "num")
        self.cm_anchor_more = L("", "sm")
        test = key("Test the alarm sound (loud)", self.on_test_alarm, "volume_up")
        up = two_taps(key("Raise anchor", None, None, "key danger"), "Tap again to raise", self.on_raise_anchor)
        self.cm_anchor_set = vbox(L("Alarm if the boat goes further from here than", "body"), spacing=10)
        grid = Gtk.Grid(column_spacing=8, row_spacing=8, column_homogeneous=True)
        for i, m in enumerate((25, 40, 60, 80, 100, 150)):
            grid.attach(key(f"{m} m", lambda m=m: self.on_anchor_drop(m, None)), i % 3, i // 3, 1, 1)
        self.cm_anchor_set.append(grid)
        self.cm_anchor_on = vbox(self.cm_anchor_dist, self.cm_anchor_of, up, spacing=8)
        why = L("It also sounds when the GPS is lost or too inaccurate, when the device's battery gets low, and when the watch itself stops. "
                "It keeps watching if this program closes. A phone or radio on board stands in when this device's GPS fails, as long as this program runs.", "sm")
        return Panel("Anchor watch", inset(self.cm_anchor_on, self.cm_anchor_set, self.cm_anchor_more, why, test, spacing=14),
                     close=lambda: self.cm_want("anchor", False))

    def on_test_alarm(self):
        import sys

        import anchor_watch
        from ui import spawn
        if not self.testing:
            spawn([sys.executable, anchor_watch.__file__, "--test"])

    def on_anchor_drop(self, radius, pop):
        super().on_anchor_drop(radius, pop or Gtk.Popover())
        self.show_anchor()

    def show_anchor(self):
        a, st = self.nav.anchor, self.nav.anchor_state
        self.cm_anchor_on.set_visible(bool(a))
        self.cm_anchor_set.set_visible(not a)
        if a:
            d = st["dist_m"]
            self.cm_anchor_dist.set_text(f"{d:.0f} m" if d is not None else "–")
            self.cm_anchor_of.set_text(f"from the anchor. Alarm at {a['radius_m']:.0f} m")
            self.cm_anchor_more.set_text(st.get("msg") or "")
        self.cm_anchor_more.set_visible(bool(a and st.get("msg")))

    # ---------------- person overboard
    def make_mob(self):
        take(self.mob_sub)
        css(self.mob_sub, "sm")
        self.mob_sub.set_wrap(True)
        self.cm_mob_dist = L("", "big xl", wrap=False)
        self.cm_mob_way = L("", "name")
        red = vbox(self.cm_mob_dist, self.cm_mob_way, self.mob_sub, spacing=4, cls="red-block")
        self.cm_mayday_words = L("", "body")         # with the boat's name from the settings (cm_tablet.py)
        self.cm_mayday = vbox(L("16   156.800 MHz", "num l", wrap=False),
                              L("Hold the radio's distress key, then say:", "body"),
                              self.cm_mayday_words, spacing=8, margin_start=16, margin_end=14, margin_top=12)
        clear = two_taps(key("Clear", None, None, "danger"), "Tap again to clear", self.on_mob_clear)
        guide = key("Show it", lambda: self.on_mob_key(), None, "")
        self.show_boat_words()
        return Panel("Person overboard", vbox(red, self.cm_mayday, spacing=0), [guide, clear])

    def show_mob(self):
        m = self.nav.mob
        if not m:
            return
        if self.me:
            d, b = dist_bearing(*self.me, m["lat"], m["lon"])
            self.cm_mob_dist.set_text(f"{d * 1000:,.0f} m" if d < 10 else units.far(d * 1000))
            ref = self.course if self.moving() else self.compass.heading()
            r = None if ref is None else (b - ref + 540) % 360 - 180
            where = "" if r is None else "Straight ahead" if abs(r) < 15 else "Behind you" if abs(r) > 150 else f"{abs(r):.0f}° to the {'right' if r > 0 else 'left'}"
            self.cm_mob_way.set_text(f"{where}\n{b:03.0f}° true, {compass_point(b)}".strip())
        else:
            self.cm_mob_dist.set_text("–")
            self.cm_mob_way.set_text("No GPS position")

    # ---------------- on the way
    def make_guide(self):
        for w in (self.arrow, self.gdist_lbl, self.gtext_lbl, self.gsub_lbl, self.gthen_lbl, self.mute_btn, self.sim_btn):
            take(w)
        self.arrow.set_pixel_size(104)
        css(self.arrow)
        css(self.gdist_lbl, "guide-far")
        css(self.gtext_lbl, "name")
        self.gtext_lbl.set_max_width_chars(20)
        css(self.gthen_lbl, "num s")
        css(self.gsub_lbl, "num s")
        self.gsub_lbl.set_wrap(True)
        self.cm_sim = hbox(L("Simulation, not your position", "num s", hexpand=True), spacing=0, cls="sim-line")
        turn = vbox(hbox(self.arrow, self.gdist_lbl, spacing=10), self.gtext_lbl, self.gthen_lbl, spacing=4, cls="course turn")
        self.cm_spd, self.cm_spd_unit = L("0", "big xl", wrap=False, valign=Gtk.Align.BASELINE), L("km/h", "unit", wrap=False, valign=Gtk.Align.BASELINE)
        self.cm_road_name = L("", "num s", wrap=False, ellipsize=3)
        self.cm_limit = L("", "limit", wrap=False, xalign=0.5, visible=False, valign=Gtk.Align.CENTER)
        speed = hbox(vbox(self.cm_road_name, hbox(self.cm_spd, self.cm_spd_unit, spacing=8), spacing=0, hexpand=True), self.cm_limit, spacing=8,
                     cls="row speed-row")
        self.cm_sail, self.cm_gps_word = Sail(), L("", "body", margin_start=16, margin_end=12, margin_top=10)
        self.cm_way = Gtk.Stack(vhomogeneous=False, hhomogeneous=False)
        self.cm_times = Times("Left", "Arrive", "Whole trip")
        self.cm_stops, self.cm_above_stops = Arrivals(lambda: self.open_fuel("mine")), (turn, speed, self.cm_times)
        self.cm_way.add_named(vbox(turn, speed, self.cm_times, self.cm_stops, vbox(self.gsub_lbl, margin_start=16, margin_end=12, margin_top=10), spacing=0), "road")
        self.cm_way.add_named(self.cm_sail, "legs")
        body = vbox(self.cm_sim, self.cm_way, self.cm_gps_word, spacing=0)
        css(self.mute_btn)
        css(self.sim_btn)
        end = two_taps(key("End", None, None, "danger"), "Tap again", self.stop_guide)
        route = key("Route", lambda: self.open_list("route"), None, "")
        self.cm_anchor_key = key("Anchor", lambda: self.cm_want("anchor", True), None, "")
        p = Panel(None, body, [self.mute_btn, route, self.cm_anchor_key, self.sim_btn, end])
        return p

    def make_trail(self):
        self.cm_walk, self.cm_heights = Walk(), Heights()
        end = two_taps(key("End", None, None, "danger"), "Tap again", self.stop_trail)
        return Panel(None, self.cm_walk, [key("Turn round", self.cm_turn_round, None, ""), key("Record", lambda: self.rec_btn.set_active(True), None, ""), end])

    def cm_turn_round(self):
        """The same trail back."""
        t = self.trail
        if t:
            self.trail = TrailFollow({"name": t.name, "pts": [(*p, e) for p, e in zip(t.pts, t.ele)]}, reverse=True)
            self.trail_state = None
            self.tick_trail()

    def show_walk(self):
        t = self.trail
        if t is not self.cm_walk.trail:
            if t:
                self.cm_walk.begin(t, self.show_walk)
            else:
                self.cm_walk.trail = self.cm_walk.profile = None
        if t:
            km = self.cm_walk.update(self, self.trail_state)
            self.cm_heights.show(self.cm_walk.profile, km)
        self.cm_show_ruler()

    def tick_trail(self):
        super().tick_trail()
        self.show_walk()
        return True

    def stop_trail(self, *_):
        super().stop_trail()
        self.show_walk()

    def make_rec(self):
        for w in (self.rec_sub, self.rec_pause):
            take(w)
        css(self.rec_sub, "sm")
        css(self.rec_pause)
        self.cm_rec_far, self.cm_rec_time, self.cm_rec_speed, self.cm_rec_leg = L("", "big xl", wrap=False), L("", "guide-far", wrap=False), L("", "guide-far", wrap=False), L("", "head", wrap=False)

        def low(text):
            return L(text, "unit", wrap=False, valign=Gtk.Align.END, margin_bottom=6)
        cells = Gtk.Box(homogeneous=True, css_classes=["cells"])
        cells.append(vbox(L("Time", "lb"), self.cm_rec_time, spacing=0))
        self.cm_rec_units = low(""), low("")
        cells.append(vbox(L("Speed", "lb"), hbox(self.cm_rec_speed, self.cm_rec_units[1], spacing=5), spacing=0))
        dot = Gtk.Box(css_classes=["rec-dot"], valign=Gtk.Align.CENTER)
        body = vbox(hbox(self.cm_rec_far, self.cm_rec_units[0], spacing=6, margin_start=16, margin_top=6, margin_bottom=4), cells,
                    vbox(self.cm_rec_leg, self.rec_sub, spacing=0, margin_start=16, margin_end=12, margin_top=10), spacing=0)
        return Panel(hbox(dot, L("Recording a track", "head", wrap=False), spacing=10), body,
                     [key("Note", self.on_rec_note, None, ""), key("Leg", self.on_rec_leg, None, ""), self.rec_pause,
                      key("Stop", lambda: self.rec_btn.set_active(False), None, "danger")])

    def tick_rec(self):
        super().tick_rec()
        n = self.nav
        if n.recording:
            kmh = units.land((self.speed or 0) * 3.6)
            self.cm_rec_units[0].set_text(units.FAR)
            self.cm_rec_units[1].set_text(units.speed_unit())
            self.cm_rec_far.set_text(f"{units.land(n.track_km()):.2f}")
            self.cm_rec_time.set_text(lasted(time.time() - n.rec_since))
            self.cm_rec_speed.set_text(f"{kmh:.1f}" if 1 < kmh < 20 else f"{kmh:.0f}")
            self.cm_rec_leg.set_text(f"Leg {n.leg_n}")
            if self.rec_sub.get_text().startswith("Leg "):
                self.rec_sub.set_text("A stop divides the track into legs by itself")
        return True

    # ------------------------------------------------------------------ ruler, status line, road and speed
    def cm_show_ruler(self):
        """The time of the weather map or of a band's reach, along the bottom."""
        want = next((b for b in (self.wx_bar, self.reach_bar) if b.get_visible()), None)
        if self.ph_on and self.cm_now and self.cm_now not in self.ALWAYS_BELOW:
            want = None                         # on a phone the room is the panel's; the hours come back when it closes
        if not want and self.cm_now == "track":
            want = self.cm_speeds
        elif not want and self.cm_now == "place" and not self.guiding:
            heights = self.route.get("profile") if self.route and self.route_shown else self.sel_obj.get("profile") if self.sel_kind == "gpx" and self.sel_obj else None
            if self.los_lines():
                want = self.cm_sight
                self.cm_sight.get_last_child().queue_draw()
            elif heights and not self.ph_on:
                self.cm_heights.show(heights)
                want = self.cm_heights
        elif not want and self.cm_now == "measure" and self.ms_heights:
            self.cm_heights.show(self.ms_heights)
            want = self.cm_heights
        elif not want and self.cm_now in ("trail", "rec") and self.trail and self.cm_walk.profile:
            want = self.cm_heights
        now = getattr(self, "cm_ruler_of", None)
        if want is now:
            if self.ph_on and self.cm_now and abs(self.ph_share() * self.cm_over.get_height() - self.ph_under) > 2:
                self.cm_show()                  # a route came or went: the panel gets another height
            return
        old = self.cm_ruler.get_first_child()
        if old:
            self.cm_ruler.remove(old)
        self.cm_ruler_of = want
        if want:
            if want is self.wx_bar and not hasattr(want, "inside"):
                want.inside = self.make_wx_ruler()
            if not hasattr(want, "inside"):
                want.inside = vbox(*[take(w) for w in kids(want)], spacing=4, margin_start=12, margin_end=12, margin_top=6, margin_bottom=6)
            self.cm_ruler.append(want.inside)
        self.cm_ruler.set_visible(bool(want))
        self.he_show_key()
        self.cm_show()

    def make_wx_ruler(self):
        """The bar of the weather map, laid out over the whole width: what and when above, the hours below."""
        source, close = kids(kids(self.wx_bar)[0])[-2:]
        now = kids(kids(self.wx_bar)[1])[-1]
        for w in (self.wx_kinds, source, close, self.wx_play, self.wx_scale, self.wx_when, now, self.wx_legend, self.wx_note):
            take(w)
        css(self.wx_when, "head")
        css(self.wx_note, "sm")
        self.wx_when.set_width_chars(-1)
        self.wx_legend.set_content_height(28)
        self.wx_legend.set_hexpand(False)
        self.wx_legend.set_content_width(286)
        self.wx_legend.set_valign(Gtk.Align.CENTER)
        self.wx_legend.set_draw_func(lambda _a, cr, w, h: paint_legend(cr, w, h, self.wx_kind(), self.in_knots()))
        self.wx_when.set_hexpand(True)
        self.cm_wx_hours = Gtk.DrawingArea(content_height=24, hexpand=True, css_classes=["wx-hours"])
        self.cm_wx_hours.set_draw_func(lambda _a, cr, w, h: paint_hours_ahead(cr, w, h, self.wx_scale.get_adjustment().get_upper()))
        for w in (self.wx_play, now):
            w.set_valign(Gtk.Align.CENTER)
            w.set_size_request(56, 52)
        kinds, rest = SideList(self.wx_kinds), hbox(vbox(self.wx_when, self.wx_note, spacing=0, valign=Gtk.Align.CENTER, hexpand=True), self.wx_legend, source, spacing=12)
        above = hbox(kinds, spacing=12)
        first = Columns(above, rest, spacing=12, narrow=6, phone_only=True)

        def turn(close):
            """On a phone the choice of what is shown stands above, with the close key at its end."""
            old, new = close.get_parent(), above if upright.phone else rest
            if old is not new:                  # getting a new place calls this again
                if old:
                    old.remove(close)
                new.append(close)
            kinds.set_hexpand(upright.phone)
            self.wx_legend.set_content_width(140 if upright.phone else 286)
        upright.by_shape(close, turn)
        return vbox(first, hbox(self.wx_play, now, vbox(self.wx_scale, self.cm_wx_hours, spacing=0, hexpand=True), spacing=8), spacing=4,
                    margin_start=12, margin_end=12, margin_top=6, margin_bottom=6)

    def tick_weather(self):
        super().tick_weather()
        if hasattr(self, "cm_wx_hours") and self.wx_bar.get_visible() and time.time() - getattr(self, "cm_hours_at", 0) > 60:
            self.cm_hours_at = time.time()
            self.cm_wx_hours.queue_draw()               # the hours move on
        return True

    def make_road_block(self):
        self.cm_block_name = L("", "num s", wrap=False, ellipsize=3, max_width_chars=26)
        self.cm_block_spd = L("0", "big xl", wrap=False, valign=Gtk.Align.BASELINE)
        self.cm_block_unit = L("km/h", "unit", wrap=False, valign=Gtk.Align.BASELINE)
        self.cm_block_limit = L("", "limit", wrap=False, xalign=0.5, visible=False, valign=Gtk.Align.CENTER)
        return hbox(vbox(self.cm_block_name, hbox(self.cm_block_spd, self.cm_block_unit, spacing=8), spacing=0, hexpand=True), self.cm_block_limit,
                    spacing=12, cls="road-block", halign=Gtk.Align.START, valign=Gtk.Align.END, visible=False, width_request=300)

    def show_line(self):
        """A recording or an anchor watch that has no panel open is one line on the map."""
        self.cm_road.set_margin_bottom(self.ph_under + (26 if self.layers.get("ruler", True) else 0))          # the ruler of the map stays in sight below it
        n = self.nav
        if n.recording and self.cm_now != "rec":
            words = f"Recording   {self.rec_km.get_text().replace(' · ', '   ')}"
            self.cm_line_for = "rec"
        elif n.anchor and self.cm_now != "anchor":
            d = n.anchor_state["dist_m"]
            words = f"Anchored   {d:.0f} of {n.anchor['radius_m']:.0f} m" if d is not None else "Anchored   no GPS position"
            self.cm_line_for = "anchor"
        else:
            words = ""
        ship = self.mbar_alert.get_visible()                # one that comes too close goes before everything
        if ship:
            words, self.cm_line_for = self.mbar_alert.get_text().replace(": closest approach", "   closest"), "ship"
        (self.cm_line.add_css_class if ship else self.cm_line.remove_css_class)("near")
        self.cm_line.set_label(words)
        self.cm_line.set_visible(bool(words) and self.cm_now not in ("layers", "search"))

    def cm_line_touched(self):
        name = self.cm_line_for
        if name == "ship":
            self.open_list("ships")
            return
        if name in self.cm_open:
            self.cm_open.remove(name)
        if name == "rec":
            for n in [n for n in self.cm_open if n not in self.ALWAYS_BELOW]:
                self.cm_close(n)
        self.cm_want(name, True)

    def show_speeds(self):
        num, unit = self.spd_lbl.get_text(), self.spd_unit.get_text()
        for a, b in ((self.cm_spd, self.cm_spd_unit), (self.cm_block_spd, self.cm_block_unit)):
            a.set_text(num)
            b.set_text(unit)
        r = self.matcher.road if self.shown and self.shown[2] in ("road", "estimated") else None
        limit = r["limit"] if r else None
        for w in (self.cm_limit, self.cm_block_limit):
            w.set_text(f"{units.speed(limit / 3.6)[0]:.0f}" if limit else "")
            w.set_visible(bool(limit))
            (w.add_css_class if limit and (self.speed or 0) * 3.6 > limit * 1.05 + 2 else w.remove_css_class)("fast")
        name = r["name"] if r else ""
        self.cm_road_name.set_text(name)
        self.cm_block_name.set_text(name)

    def show_times(self, t, left, whole):
        super().show_times(t, left, whole)
        self.gsub_lbl.set_text("")                  # in numbers here
        at = time.time() + t["left_s"]
        there, here = clock(at, self.zone), clock(at)
        day = there[:-5].strip()                    # Sun 07:10
        under = f"{here} here" if self.zone else {"": "today"}.get(day, day)
        if self.zone and day:
            under = f"{day}, {here[-5:]} here"
        rows, whole_s = self.arrivals(t["left_s"], getattr(self, "left_km", 0)), t["whole_s"]
        if rows and rows[-1][1] is not None:                    # the whole trip goes on after this stop
            whole_s += rows[-1][1] - t["left_s"]
            whole = voicenav.show_dist((t["whole_km"] + rows[-1][2] - rows[0][2]) * 1000)
        self.cm_times.show((short(t["left_s"]), left), (there[-5:], under), (short(whole_s), whole))
        room = (self.win.get_height() or 744) - 63 - 63 - 64 - sum(w.compute_bounds(w)[1].get_height() for w in self.cm_above_stops)        # above, below, the keys
        self.cm_stops.show([(name, "" if s is None else voicenav.show_dist(km * 1000), "" if s is None else clock(time.time() + s, self.zone)[-5:]) for name, s, km in rows],
                           max(1, int((room - 5) // Arrivals.HIGH)))

    def show_way(self):
        """Guidance: turns on a road or trail, legs on the water and in a straight line."""
        legs = self.guide is None and bool(self.route and self.route.get("legs"))
        self.cm_way.set_visible_child_name("legs" if legs else "road")
        self.cm_anchor_key.set_visible(bool(legs and self.route.get("marine") and not self.sim))
        lost = self.gps_lost and not (self.estimating and self.guide)
        self.cm_gps_word.set_text("GPS lost. The directions go on when it is back." if lost and legs else "")
        if legs and not lost:
            self.cm_sail.update(self)
        if self.cm_turn.get_visible():
            self.cm_turn_pic.set_from_icon_name(self.arrow.get_icon_name())
            self.cm_turn_far.set_text(self.gdist_lbl.get_text().replace("°T · ", "°   ").replace("nmi", "nm"))
            self.cm_turn_text.set_text("" if legs else self.gtext_lbl.get_text())

    def no_maps(self):
        """Is our own drawing shown, and nothing on this device to draw it from? (Charts, sheets and pictures come by themselves where there is internet.)"""
        base = self.state.get("base", "street")
        return (base == "street" or base == "topo" and not self.state.get("topo_sheets")) and not self.map.renderer.vector.ok()

    def cm_tick(self):
        """Once a second: what the open panel shows and nobody else writes."""
        try:
            if self.guiding:
                self.show_way()
            self.show_speeds()
            self.show_line()
            if self.cm_now == "anchor":
                self.show_anchor()
            if self.nav.mob:
                self.show_mob()
            self.cm_sim.set_visible(bool(self.sim))
            self.cm_none.set_visible(self.no_maps())
            self.he_tick()
            self.sim_btn.set_visible(bool(self.sim))
            kids(self.cm_rec_row.get_child())[1].set_text("Stop recording" if self.nav.recording else "Record a track")
        except Exception:
            import sys
            sys.excepthook(*sys.exc_info())
        return True

    # ------------------------------------------------------------------ the compass, from the tape
    def show_compass_menu(self, _widget):
        """The menu of page_map.py is a panel here."""
        self.go_page("map")
        box = self.compass_menu(lambda: self.cm_want("compass", False))
        for m in ("start", "end", "top", "bottom"):
            getattr(box, f"set_margin_{m}")(14)
        self.cm_panels["compass"].get_last_child().set_child(box)
        self.cm_want("compass", False)
        self.cm_want("compass", True)

    # ------------------------------------------------------------------ keeping things in the free part of the map
    def place_facts(self):
        """The text of the card of page_map.py, taken apart: distance and direction large, one fact a line, coordinates last."""
        lat, lon = self.selected
        facts, where = [], fmt_latlon(lat, lon)
        for line in self.info_body.get_label().split("\n"):
            if line.startswith("From you "):
                continue
            if where in line:
                height = re.search(r"elevation ([^<]+)", line)
                if height:
                    facts.append("Elevation " + height[1])
                continue
            plain = re.sub(r"<[^>]*>", "", line)
            facts += re.split(r"\s+·\s+", line) if len(plain) > 36 and line.count("<span") == 0 else [line]
        facts = first_things_first(facts)
        rows = []                                       # short facts share a line
        for x in facts:
            plain = len(re.sub(r"<[^>]*>", "", x))
            if rows and "<span" not in x + rows[-1][0] and rows[-1][1] + plain < 34:
                rows[-1] = (f"{rows[-1][0]}, {x}", rows[-1][1] + plain + 2)
            else:
                rows.append((x, plain))
        if self.sel_kind == "chart":                    # what it is comes first; the keys can wait
            facts = []
        self.info_body.set_markup("\n".join(x for x, _ in rows))
        self.info_body.set_visible(bool(facts))
        self.cm_coords.set_text(f"{where}\n{fmt_dm(lat, lon)}\n{to_grid(lat, lon, 8)}")
        self.cm_far_box.set_visible(bool(self.me))
        if self.me:
            d, b = dist_bearing(*self.me, lat, lon)
            self.cm_far.set_text(units.far(d * 1000))
            self.cm_far_more.set_text(f"{compass_point(b)}, {b:03.0f}° true, {(b - self.declination()) % 360:03.0f}° magnetic"
                                      + ("" if self.state.get("base", "street") in ("street", "topo") else f"\n{d * 0.539957:,.2f} nautical miles"))

    def update_info(self):
        super().update_info()
        self.chart_sign()
        self.show_photo()
        if self.selected:
            self.place_facts()
        if self.selected != getattr(self, "cm_seen", None):
            self.cm_way_to = None               # another place: again as the open map says
        mine = self.route if self.route and self.route_shown else None
        on = None if not mine else "marine" if mine.get("marine") else "direct" if mine.get("direct") else "trail" if mine.get("mode") == "trail" else "road"
        for k, b in self.cm_ways.items():
            (b.add_css_class if k == on else b.remove_css_class)("main")
        self.cm_ways_box.set_visible(self.sel_kind != "gpx" and not self.guiding)
        trip = bool(self.selected and self.guiding and not self.sim and self.route and self.route_kind(self.route) == "road")
        f = self.fuel_leg() or {}
        ends = trip and (f.get("dest") or (None if f else self.route["dest"]))
        self.cm_goal_keys.set_visible(trip and not (ends and dist_bearing(*self.selected, *ends)[0] < 0.05))
        self.cm_add_stop.set_visible(trip and not any(dist_bearing(*self.selected, *at[:2])[0] < 0.05 for at in [*([ends] if ends else []), *self.stops_left()]))
        self.cm_coords.set_visible(not mine)        # the way there needs the room
        can = places.SELLS.get(self.sel_obj.get("type"), "") if self.sel_kind == "place" and isinstance(self.sel_obj, dict) else ""
        self.cm_sells_box.set_visible(bool(can) and not mine and not self.guiding)
        sign = self.sel_kind == "chart"
        self.aim_btn.set_visible(not can and not sign)  # room for the address
        for k in ("road", "trail"):
            self.cm_ways[k].set_visible(not sign)
        if can or sign:
            self.los_btn.set_visible(False)
        for c, b in self.cm_sells.items():
            b.set_visible(c in can)
            (b.add_css_class if c in (self.sel_obj.get("has") or "" if can else "") else b.remove_css_class)("main")
        self.cm_show_ruler()
        if self.selected and self.cm_now == "place" and self.selected != getattr(self, "cm_seen", None):
            self.map.bring_into_view(*self.selected)
        self.cm_seen = self.selected

    def lift_cards(self):
        """Nothing lies above the ruler here."""

    def show_sheet(self, name):
        super().show_sheet(name)
        self.cm_list_or_track()


__all__ = ["ChartMap", "take", "kids", "css", "dropdown"]
