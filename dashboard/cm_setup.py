"""Set up: the regions somebody wants, and which maps of them, within the space they want to give. Opens by itself at the first start,
later from Downloads. regions.py and packs.py know what there is; this only chooses, and puts it in the queue."""
import os
import shutil
import subprocess

from gi.repository import Gtk

import packs
import programs
import regions
from cm_devices import Devices
from cm_radio import sheet
from cm_regions import SCOUT
from page_downloads import gb
from ui import L, button, clear, hbox, toggle_group, vbox
from upright import across

ORDER = ("streets", "addresses", "businesses", "elevation", "charts", "depths", "sites", "land", "licences", "topo")         # what matters most first, when not everything fits
GUESS = {"streets": 6e8, "addresses": 8e7, "businesses": 3e7, "charts": 1e9}            # for one region, where nobody tells the size beforehand
KEEP = 5e9                      # stays free on the disk
MOST_REGIONS = 8
WHAT = {"streets": "Roads, search and directions without internet", "addresses": "To find a house by its number", "businesses": "Gas, food, shops, services", "elevation": "Hills, contours and profiles",
        "charts": "For the water", "depths": "Figures on the water, where there are no charts", "topo": "Official sheets, for walking and trails",
        "land": "Public land, and trails for quads and snowmobiles",
        "sites": "Marinas and boat launches too", "licences": "Radio towers and their frequencies"}


def bundle(names):
    """[(kind, bytes, some size unknown, can be fetched here, regions that still need it)] for all these regions together."""
    all_ = [(r, {o[0]: o for o in packs.offers(r)}) for r in map(regions.region, names) if r]
    out = []
    for kind in ORDER:
        want = [(r, o[kind]) for r, o in all_ if kind in o and (o[kind][4] or kind == "streets") and not packs.have(r, kind)]
        if want:
            out.append((kind, sum(o[3] or GUESS.get(kind, 5e8) for _r, o in (want[:1] if kind in regions.OPEN else want)), any(o[3] is None for _r, o in want), want[0][1][4], [r["name"] for r, _o in want]))
    return out


def fitting(rows, limit):
    """The kinds that fit in the space together, the most important first."""
    out, left = set(), limit
    for kind, size, *_ in rows:
        if size <= left:
            out.add(kind)
            left -= size
    return out


class SetUp(Devices):
    def setup_page(self, back):
        self.su_names, self.su_keep, self.su_rows = [], {}, []
        self.su_steps = Gtk.Stack(vexpand=True, hexpand=True, vhomogeneous=False)
        # 1: where
        self.su_groups = Gtk.Stack(vexpand=True, vhomogeneous=False)
        self.su_chosen = L("Choose one or more", "body", wrap=False, ellipsize=3, hexpand=True)
        self.su_buttons = {}
        for group, all_ in regions.groups().items():
            grid = Gtk.Grid(column_spacing=6, row_spacing=5, column_homogeneous=True, valign=Gtk.Align.START)
            down = -(-len(all_) // 6)
            for i, name in enumerate(all_):
                b = Gtk.ToggleButton(label=name, css_classes=["key", "small"])
                b.set_size_request(-1, 42)
                b.connect("toggled", lambda b, n=name: self.su_pick(n, b))
                self.su_buttons[name] = b
                grid.attach(b, i // down, i % down, 1, 1)
            self.su_groups.add_named(grid, group)
        which = toggle_group([(g, g) for g in regions.groups()], "Canada", lambda g: g and self.su_groups.set_visible_child_name(g))
        self.su_on = button("Next: the maps", lambda: self.su_go("maps"), "key main")
        self.su_on.set_sensitive(False)
        self.su_steps.add_named(vbox(hbox(L("Where will you use it?", "title", wrap=False, hexpand=True), which, spacing=12), self.su_groups,
                                     hbox(self.su_chosen, button("GPS and camera", lambda: self.su_go("devices"), "key"), button("Later", back, "key"), self.su_on, spacing=10), spacing=12), "where")
        # 2: which maps, in how much space
        free = max(2e9, shutil.disk_usage(packs.HOME).free - KEEP)
        self.su_most = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1, max(2, int(free / 1e9)), 1)
        self.su_most.set_hexpand(True)
        self.su_most.set_value(min(20, free / 1e9))
        self.su_most.connect("value-changed", lambda *_: self.su_fit())
        self.su_most_say, self.su_sum = L("", "num s", wrap=False, width_request=150, xalign=1), L("", "num s", wrap=False, ellipsize=3, hexpand=True)
        self.su_list = Gtk.Grid(column_spacing=32, column_homogeneous=True, vexpand=True, valign=Gtk.Align.START)
        self.su_get = button("Get these", self.su_start, "key main")
        self.su_title = L("", "title", wrap=False, ellipsize=3, hexpand=True)
        self.su_steps.add_named(vbox(self.su_title, hbox(L("Space for them", "num s", wrap=False), self.su_most, self.su_most_say, spacing=14), self.su_list,
                                     hbox(self.su_sum, button("Back", lambda: self.su_go("where"), "key", "arrow_back"), self.su_get, spacing=10), spacing=12), "maps")
        # 3: the GPS and the camera
        self.su_steps.add_named(self.devices_page(lambda: self.su_go("more")), "devices")
        # 4: what else
        self.su_more = vbox(spacing=0, vexpand=True)
        self.su_steps.add_named(vbox(L("What else you may want", "title", wrap=False), self.su_more, hbox(Gtk.Box(hexpand=True), button("Done", back, "key main"), spacing=10), spacing=12), "more")
        return sheet(self.su_steps, spacing=8, vexpand=True)

    def su_go(self, step):
        if step == "maps":
            self.su_rows, self.su_keep = bundle(self.su_names), {}
            self.su_title.set_text("Maps of " + ", ".join(self.su_names))
            self.su_fit()
        elif step == "more":
            self.su_rest()
        self.su_steps.set_visible_child_name(step)
        if step == "devices":
            self.dv_look()

    def su_pick(self, name, b):
        if b.get_active() and name not in self.su_names:
            if len(self.su_names) >= MOST_REGIONS:
                b.set_active(False)
                self.toast(f"{MOST_REGIONS} at a time. You can add more later")
                return
            self.su_names.append(name)
        elif not b.get_active() and name in self.su_names:
            self.su_names.remove(name)
        self.su_chosen.set_text(", ".join(self.su_names) or "Choose one or more")
        self.su_on.set_sensitive(bool(self.su_names))

    def su_fit(self):
        """What fits in the space is ticked; what the person ticked or unticked stays that way."""
        limit = self.su_most.get_value() * 1e9
        self.su_most_say.set_text(f"up to {self.su_most.get_value():.0f} GB")
        fits = fitting([r for r in self.su_rows if self.su_keep.get(r[0], True)], limit)
        self.su_on_now = {r[0] for r in self.su_rows if self.su_keep.get(r[0], r[0] in fits)}
        clear(self.su_list)
        if not self.su_rows:
            self.su_list.attach(L("Everything there is for this is on the device already.", "body"), 0, 0, 2, 1)
        for i, (kind, size, unknown, _here, names) in enumerate(self.su_rows):
            tick = Gtk.CheckButton(active=kind in self.su_on_now, valign=Gtk.Align.CENTER)
            tick.connect("toggled", lambda t, k=kind: self.su_tick(k, t.get_active()))
            line = WHAT[kind] + (f". Still missing for {', '.join(names)}" if len(names) < len(self.su_names) else "") + (". Size estimated" if unknown else "")
            self.su_list.attach(hbox(tick, vbox(L(packs.KINDS[kind], "num s", wrap=False), L(line, "sm", wrap=False, ellipsize=3), spacing=0, hexpand=True), L(("about " if unknown else "") + gb(size), "num s", wrap=False), spacing=14, cls="setting low"), i % across(2, 1), i // across(2, 1), 1, 1)
        self.su_count()

    def su_tick(self, kind, on):
        self.su_keep[kind] = on
        (self.su_on_now.add if on else self.su_on_now.discard)(kind)
        self.su_count()

    def su_count(self):
        total, limit = sum(r[1] for r in self.su_rows if r[0] in self.su_on_now), self.su_most.get_value() * 1e9
        self.su_sum.set_text(f"Together {gb(total)}" + (f", {gb(total - limit)} more than you wanted to give" if total > limit else ""))
        (self.su_sum.add_css_class if total > limit else self.su_sum.remove_css_class)("caution-ink")
        self.su_get.set_label("Get these" if self.su_on_now else "Without maps")

    def su_start(self):
        jobs = [["get", n, r[0]] for r in self.su_rows if r[0] in self.su_on_now and r[3] for n in r[4]]
        self.su_streets = next((r[4] for r in self.su_rows if r[0] == "streets" and "streets" in self.su_on_now), [])
        if not self.testing:
            for j in jobs:
                packs.add(j)
        self.su_place()
        self.toast(f"{len(jobs)} downloads added" if jobs else "Nothing to download")
        self.su_go("devices")

    def su_place(self):
        """Without a GPS position yet, the map and the weather start in the first region that was chosen."""
        r = regions.region(self.su_names[0]) if self.su_names else None
        if not r or self.me or self.state.get("last_me"):
            return
        s, w, n, e = r["box"]
        lat, lon = (s + n) / 2, (w + e) / 2
        self.map.set_center(lat, lon, 6)
        if not self.state.get("wx_place"):
            self.set_wx_place({"title": r["name"], "region": r["group"], "lat": lat, "lon": lon, "type": "area", "icon": "location_on", "cc": r["country"]})

    # ------------------------------------------------------------------ what else
    def su_rest(self):
        clear(self.su_more)
        talk, keys = shutil.which("talk") or os.path.exists(f"{packs.HOME}/.local/share/talk/talk"), os.path.exists(f"{packs.HOME}/.local/share/tabkeys/tabkeys.py")
        rows = [("Books without internet", "Wikipedia, medicine, repair and more, in your language", "Choose", lambda: self.go_page("add"))]
        if getattr(self, "su_streets", None):
            scout = programs.here(next(p for p in programs.ALL if "Scout" in p[0]))
            rows.insert(0, ("Street maps", f"In OSM Scout Server, under Map Manager, tick: {', '.join(self.su_streets)}" if scout else "They need the program OSM Scout Server. Install it first",
                            "Open" if scout else "Install", (lambda: subprocess.Popen(["gtk-launch", SCOUT])) if scout else self.su_programs))
        if not self.me:
            rows.append(("Weather, tides and warnings", "Without GPS they are for the place you choose. Type the name of your town", "Choose", lambda: self.go_page("weather")))
        rows += [("Programs it works with", "Radio decoders, a chart plotter and others, only if you want them", "Look", self.su_programs),
                 ("Talk", "Speak to the dashboard with one key, and hear the answers" + ("" if talk else ". A program of its own, not installed yet"), "Here" if talk else "", None),
                 ("TabKeys, the touch keyboard", "Comes up when you touch a text field" + ("" if keys else ". A program of its own, not installed yet"), "Here" if keys else "", None)]
        for title, line, word, do in rows:
            end = button(word, do, "key small") if do else L(word, "num s", wrap=False, xalign=0.5)
            end.set_size_request(104, -1)
            end.set_valign(Gtk.Align.CENTER)
            self.su_more.append(hbox(vbox(L(title, "num s", wrap=False), L(line, "sm", wrap=False, ellipsize=3), spacing=0, hexpand=True), end, spacing=12, cls="setting low"))

    def su_programs(self):
        self.go_page("add")
        self.ad_what.set_active_name("programs")
