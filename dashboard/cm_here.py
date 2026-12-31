"""The key on the map that names the province, state or country under it and says which of its maps are on this device. Pressed, it opens the list of all
its maps with their state: what one ticks there is downloaded. In Canada either for what the map shows, or for the whole province."""
import subprocess
import threading
import time

from gi.repository import GLib, Gtk

import borders
import mapareas
import mapstate
import packs
import regions
from cm_legend import LegendMaps
from icons import sym
from page_downloads import gb
from ui import L, clear, hbox, toggle_group, vbox

FAR_OUT = 5.5                               # from so far out the middle of the map says little about what one looks at
OFTEN, SELDOM = 10, 300                     # s between two looks: while something is on its way, and otherwise
SCOUT = "io.github.rinigus.OSMScoutServer"


class HereMaps(LegendMaps):
    def make_here_key(self):
        self.he_name, self.he_rows, self.he_at, self.he_seen, self.he_busy = None, [], None, None, False
        self.he_picked, self.he_whole, self.he_next, self.he_phone = set(), False, 0, False
        self.he_icon, self.he_title, self.he_words = Gtk.Image(pixel_size=24), L("", "num s", wrap=False, ellipsize=3, xalign=0), L("", "sm", wrap=False, ellipsize=3, xalign=0)
        for w in (self.he_title, self.he_words):
            w.set_max_width_chars(44)
        self.he_key = Gtk.Button(css_classes=["here-key"], halign=Gtk.Align.END, valign=Gtk.Align.END, visible=False, tooltip_text="Maps of this region",
                                 child=hbox(self.he_icon, vbox(self.he_title, self.he_words, spacing=0, valign=Gtk.Align.CENTER), spacing=10))
        self.he_key.connect("clicked", lambda *_: self.he_open())
        self.he_row = hbox(self.make_legend_key(), self.he_key, spacing=0, halign=Gtk.Align.END, valign=Gtk.Align.END)      # the bottom right corner of the map
        return self.he_row

    def make_here(self):
        """The panel."""
        from cm_map import Panel, inset, key
        self.he_list, self.he_say = vbox(spacing=0), L("", "sm")
        self.he_part = toggle_group([("view", "What the map shows"), ("all", "All of it")], "view", lambda k: k and self.he_set_whole(k == "all"))
        self.he_part.set_homogeneous(False)
        self.he_get = key("Download", self.he_start, "download", "main")
        self.he_head = L("Maps", "head", wrap=False, ellipsize=3)
        return Panel(self.he_head, inset(self.he_part, self.he_list, self.he_say, spacing=6), (key("All downloads", lambda: self.go_page("downloads"), None, ""), self.he_get), close=lambda: self.cm_want("here", False))

    # ------------------------------------------------------------------ which region, and what is there
    def he_tick(self):
        """Once a second. The map has to rest first; then the border is looked up here and the disk in a thread."""
        m = self.map
        at = (round(m.lat, 3), round(m.lon, 3), round(m.zoom, 1), self.state.get("base", "street"))
        rests, self.he_at = at == self.he_at, at
        if rests and at != self.he_seen:
            self.he_seen = at
            name = borders.region_at(*self.he_middle()) if m.zoom >= FAR_OUT else None
            if name != self.he_name:
                self.he_name, self.he_rows, self.he_whole = name, [], False
                self.he_picked.clear()
                self.he_part.set_active_name("view")
                self.he_fill()
            self.he_next = 0
        if self.he_name and time.monotonic() > self.he_next and not self.he_busy and self.stack.get_visible_child_name() == "map":
            self.he_look()
        self.he_show_key()

    def he_middle(self):
        """The middle of the part of the map that no panel covers."""
        m = self.map
        v = m.view()
        dx, dy = m.delta_to_view(*m.beside())
        return v.to_ll(v.w / 2 + dx, v.h / 2 + dy)

    def he_view(self):
        """What the map shows, S W N E, as long as that isn't more than can be had at a time."""
        b = self.map.bounds_now
        return tuple(b) if b and len(mapareas.squares(b)) <= mapareas.MOST else None

    def he_look(self):
        name, view = self.he_name, None if self.he_whole else self.he_view()
        self.he_busy = True

        def work():
            try:
                phone = mapstate.on_a_phone()
                rows = mapstate.rows(name, view)
            except Exception as e:              # a disk that is gone, a list half written: the next look may do better
                rows, phone = e, False
            GLib.idle_add(show, rows, phone)

        def show(rows, phone):
            self.he_busy = False
            if phone != self.he_phone:
                self.he_phone = phone
                self.he_sum()
            busy = not isinstance(rows, Exception) and any(r["state"] in ("coming", "waiting") for r in rows)
            self.he_next = time.monotonic() + (OFTEN if busy else SELDOM)
            if isinstance(rows, Exception):
                print(f"maps here: {rows!r}", flush=True)
            elif name == self.he_name and rows != self.he_rows:
                self.he_rows = rows
                self.he_picked &= {r["kind"] for r in rows if r["state"] in ("missing", "part")}
                self.he_show_key()
                self.he_fill()
            return False
        threading.Thread(target=work, daemon=True).start()

    def he_show_key(self):
        """Not while directions are given or somebody is overboard, or beside another panel on a phone: no room, and other worries."""
        on = bool(self.he_name and self.he_rows and self.cm_now != "here" and not self.guiding and not self.nav.mob and not (self.ph_on and self.cm_now))
        if on:
            base = self.state.get("base", "street")
            words, mine = mapstate.words(self.he_rows, base), mapstate.that_matter(self.he_rows, base)
            coming, done = any(r["state"] in ("coming", "waiting") for r in mine), all(r["state"] == "saved" for r in mine)
            icon = "incomplete_circle" if coming else "check" if done else "download"
            if (self.he_name, words, icon) != getattr(self, "he_said", None):
                self.he_said = self.he_name, words, icon
                self.he_title.set_text(self.he_name)
                self.he_words.set_text(words)
                self.he_icon.set_from_icon_name(sym(icon))
        self.he_key.set_visible(on)
        room = not self.nav.mob and not (self.ph_on and self.cm_now) and (not self.guiding or self.state.get("base") == "marine")
        self.lg_key.set_visible(room and self.cm_now != "legend")
        hours = self.cm_ruler.measure(Gtk.Orientation.VERTICAL, -1)[1] if self.cm_ruler.get_visible() else 0         # the hours of the weather map lie below them
        self.he_row.set_margin_bottom(self.ph_under + hours + (30 if self.layers.get("ruler", True) else 10))
        if self.cm_now == "legend":
            self.lg_fill()
        if on:
            self.cm_none.set_visible(False)

    # ------------------------------------------------------------------ the list
    def he_open(self):
        self.he_picked.clear()
        self.he_fill()
        self.cm_want("here", True)
        self.he_next = 0

    def he_set_whole(self, whole):
        if whole != self.he_whole:
            self.he_whole, self.he_next = whole, 0
            self.he_look()

    def he_fill(self):
        from cm_map import Tick
        clear(self.he_list)
        r = regions.region(self.he_name) if self.he_name else None
        self.he_head.set_text(self.he_name or "Maps")
        if not r:
            self.he_part.set_visible(False)
            self.he_get.set_sensitive(False)
            self.he_say.set_text("Move the map over a province, a state or a country of Europe." if self.map.zoom >= FAR_OUT else "Zoom in to one region.")
            self.he_say.set_visible(True)
            return
        canada = r["group"] == "Canada"
        self.he_part.set_visible(canada)
        for x in (x for x in self.he_rows if x["state"] != "none"):
            size, pct = x["size"], f"{x['share'] * 100:.0f} %"
            more = f"about {gb(size)}" if size else ""
            word = {"saved": "Saved", "coming": f"Coming, {pct}" if x["share"] > 0.005 else "Coming", "waiting": "Waiting", "part": f"{pct} saved", "missing": more or "Missing"}[x["state"]]
            end = L(word, "sm" + (" caution-ink" if x["state"] == "part" else ""), wrap=False)
            if x["state"] in ("missing", "part") and x["can"]:
                t = Tick(packs.KINDS[x["kind"]], x["about"], x["kind"] in self.he_picked, lambda on, k=x["kind"]: self.he_pick(k, on))
                t.get_child().get_last_child().set_hexpand(True)
                t.get_child().append(end)
                self.he_list.append(t)
            elif x["kind"] == "streets" and x["state"] == "missing":        # another program has these
                b = Gtk.Button(css_classes=["tick-row"], tooltip_text="Opens OSM Scout Server: the street map is added there", child=hbox(
                    Gtk.Image(icon_name=sym("chevron_right"), pixel_size=18, width_request=22), L(packs.KINDS["streets"], wrap=False, ellipsize=3, hexpand=True), L("In OSM Scout", "sm", wrap=False), spacing=10))
                b.connect("clicked", lambda *_: self.testing or subprocess.Popen(["gtk-launch", SCOUT]))
                self.he_list.append(b)
            else:
                pic = {"saved": "check", "coming": "incomplete_circle", "waiting": "schedule"}.get(x["state"], "remove")
                self.he_list.append(hbox(Gtk.Image(icon_name=sym(pic), pixel_size=18, width_request=22), L(packs.KINDS[x["kind"]], wrap=False, ellipsize=3, hexpand=True), end if x["state"] != "missing" else L("Not to be had", "sm", wrap=False), spacing=10, cls="here-row"))
        self.he_sum()

    def he_pick(self, kind, on):
        (self.he_picked.add if on else self.he_picked.discard)(kind)
        self.he_sum()

    def he_sum(self):
        """What the key at the bottom would do."""
        some = [x for x in self.he_rows if x["kind"] in self.he_picked]
        size = sum(x["size"] or 0 for x in some)
        self.he_get.set_sensitive(bool(some))
        left = [x for x in self.he_rows if x["state"] in ("missing", "part") and x["can"]]
        text = "Tick what you want" if left and not some else "" if not some else (f"About {gb(size)}. " if size else "") + ("The charts are asked for slowly, that takes hours. " if "charts" in self.he_picked and any(x["area"] for x in self.he_rows) else "")
        wide = [packs.KINDS[x["kind"]] for x in some if not x["area"]]
        if wide and any(x["area"] for x in self.he_rows):
            text += f"{wide[0] if len(wide) == 1 else 'Some'}: for all of {'Canada' if all(x['kind'] in regions.OPEN for x in some if not x['area']) else self.he_name}. "
        if some and (any(not x["area"] and (x["size"] or 0) > 1e9 for x in some)):
            text += "Big ones wait for the charger."
        if not self.he_whole and self.he_rows and not any(x["area"] for x in self.he_rows) and self.he_part.get_visible():
            text = "Zoom in to choose only what the map shows. " + text
        if some and self.he_phone:
            text = "You are on a phone's hotspot: this uses the phone's data. " + text
        self.he_say.set_text(text.strip())
        self.he_say.set_visible(bool(text))

    def he_start(self):
        name, kinds, view = self.he_name, sorted(self.he_picked), None if self.he_whole else self.he_view()
        if not kinds:
            return
        self.he_picked.clear()
        if self.testing:
            self.toast(f"Test: {name}, {kinds}, {'this part' if view else 'all of it'}")
            self.he_fill()
            return

        def work():
            try:
                said = mapstate.get(name, kinds, view)
            except (OSError, subprocess.SubprocessError, ValueError) as e:
                said = f"That didn't work: {e}"
            GLib.idle_add(done, said)

        def done(said):
            self.toast(said)
            self.he_next = 0
            return False
        threading.Thread(target=work, daemon=True).start()
