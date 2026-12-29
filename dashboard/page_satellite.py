"""The satellite map's controls: names on or off, the frame that says which area to save for offline use, and the saved areas.
Where the pictures come from: satellite.py. They are drawn by engine.py."""
import threading

from gi.repository import GLib, Graphene, Gsk, Gtk

import feeds
import regional
import satellite
import search
from page_downloads import gb
from page_measure import LINE, rgba, words
from ui import L, button, clear, hbox, icon_button, toggle_group, two_taps, vbox

DARK = (0.04, 0.05, 0.06, 0.5)
SAYS = {14: "fields, woods and shores", 16: "houses and lanes", 17: "cars and boats", 18: "the smallest boats and paths"}


class SatellitePage:
    SAT_ROOM = 60, 96, 232, 96          # what the frame leaves free at the top, right, bottom and left: here the bar lies below it

    def build_satellite_bar(self):
        """The widgets, and the bar of the first layout."""
        self.sat_areas = satellite.Areas(lambda: GLib.idle_add(self.sat_changed), feeds.Online.ok)
        self.sat_lists, self.sat_due, self.sat_box, self.sat_seen = [], 0, None, None
        self.sat_size = L("", "value-m", wrap=False)
        self.sat_about = L("", "row-sub", wrap=False)
        self.sat_note = L("", "row-sub", wrap=False)
        self.sat_detail = toggle_group([(str(z), word) for z, word in satellite.DETAIL], str(self.state.get("sat_detail", 16)), self.on_sat_detail)
        self.sat_save = button("Save this area", self.on_sat_save, "pill accent-btn", "download")
        self.sat_shut = icon_button("close", "Close", "pill")
        self.sat_shut.connect("clicked", lambda *_: self.sat_btn.set_active(False))
        self.sat_btn = Gtk.ToggleButton()               # not shown: whether the frame is on the map
        self.sat_btn.connect("toggled", lambda b: self.set_map_tool("frame" if b.get_active() else None))
        self.sat_bar = vbox(hbox(self.sat_size, self.sat_about, spacing=12), self.sat_note, hbox(self.sat_detail, self.sat_save, self.sat_shut, spacing=8), spacing=8,
                            cls="infocard", halign=Gtk.Align.CENTER, valign=Gtk.Align.END, margin_bottom=14, visible=False)
        if not self.testing:
            GLib.timeout_add_seconds(45, self.sat_go_on)
        return self.sat_bar

    def sat_go_on(self):
        """What wasn't finished when the dashboard was closed."""
        self.sat_areas.go()
        threading.Thread(target=satellite.prune, daemon=True).start()
        return False

    def build_satellite_options(self):
        """What the layers list shows while the satellite map is on."""
        self.sat_names = Gtk.Switch(active=self.state.get("sat_names", True), valign=Gtk.Align.CENTER)
        self.sat_names.connect("notify::active", lambda s, _p: self.set_look("sat_names", s.get_active()))
        self.sat_open = button("Save an area for offline use", lambda: self.sat_btn.set_active(True), "pill", "download")
        self.sat_part = vbox(hbox(L("Names and roads on the pictures", "row-title", hexpand=True), self.sat_names, spacing=10),
                             self.sat_open, self.sat_new_list(), spacing=10, visible=self.state.get("base") == "satellite")
        return self.sat_part

    def on_sat_detail(self, k):
        if k:
            self.state["sat_detail"] = int(k)
            self.save_state()
            self.sat_seen = None
            self.map.queue_draw()

    # ---------------- the frame
    def start_frame(self, on):
        """From set_map_tool()."""
        if on:
            self.follow_btn.set_active(False)           # or the next GPS position would move the map away
            self.info_rev.set_reveal_child(False)
            self.layers_btn.set_active(False)
            if self.state.get("base") != "satellite":
                self.set_base("satellite")
        self.sat_seen = None
        self.sat_bar.set_visible(on)
        self.map.show_again()

    def sat_frame(self):
        """On the screen: left, top, right, bottom."""
        m = self.map
        top, right, bottom, left = self.SAT_ROOM
        return m.covered[0] + left, top, m.get_width() - right, max(top + 80, m.get_height() - bottom)

    def sat_inside(self):
        """The area in the frame: south, west, north, east. With a turned map, the upright area around it."""
        m, v = self.map, self.map.view()
        x0, y0, x1, y1 = self.sat_frame()
        at = [v.to_ll(*m.to_view(x, y)) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
        return min(a for a, _ in at), min(o for _, o in at), max(a for a, _ in at), max(o for _, o in at)

    def draw_frame(self, snap, m, v, w, h):
        """With every picture of the map: the frame, everything outside it darker, and the areas that are saved already."""
        x0, y0, x1, y1 = self.sat_frame()

        def path(corners):
            b = Gsk.PathBuilder.new()
            b.move_to(*corners[0])
            for p in corners[1:]:
                b.line_to(*p)
            b.close()
            return b.to_path()

        def stroke(shape, wide, colour):
            snap.append_stroke(shape, Gsk.Stroke.new(wide), rgba(colour))
        for r in ((0, 0, w, y0), (0, y1, w, h - y1), (0, y0, x0, y1 - y0), (x1, y0, w - x1, y1 - y0)):
            if r[2] > 0 and r[3] > 0:
                snap.append_color(rgba(DARK), Graphene.Rect().init(*r))
        for a in self.sat_areas.list:
            s, west, n, e = a["box"]
            at = [m.to_screen(*v.to_px(*p)) for p in ((n, west), (n, e), (s, e), (s, west))]
            if max(x for x, _ in at) > 0 and min(x for x, _ in at) < w and max(y for _, y in at) > 0 and min(y for _, y in at) < h:
                stroke(path(at), 4, (0, 0, 0, 0.5))
                stroke(path(at), 1.8, (*LINE[:3], 1))
                if at[1][0] - at[0][0] > 120:
                    words(snap, m, a["name"], (at[0][0] + at[1][0]) / 2, at[0][1] + 14, 11.5, (1, 1, 1, 1), (0, 0, 0, 0.55))
        shape = path(((x0, y0), (x1, y0), (x1, y1), (x0, y1)))
        stroke(shape, 5, (0, 0, 0, 0.55))
        stroke(shape, 2.4, (1, 1, 1, 1))
        box = self.sat_inside()
        if box != self.sat_box or self.sat_seen is None:
            self.sat_box = box
            if not self.sat_due:                        # counting takes a moment: a few times a second is enough
                self.sat_due = GLib.timeout_add(180, self.sat_count)

    def sat_count(self):
        self.sat_due = 0
        box, detail = self.sat_box, self.state.get("sat_detail", 16)
        self.sat_seen = box, detail
        wide, high = satellite.extent(box)
        n, size, _ = satellite.amount(box, detail)
        sharp = satellite.is_sharp(box)
        z = detail if sharp else min(detail, satellite.SOURCES["satworld"]["maxz"])
        dot = satellite.metres(z, (box[0] + box[2]) / 2)
        km = f"{wide:,.1f} × {high:,.1f} km" if wide < 100 else f"{wide:,.0f} × {high:,.0f} km"
        too_much = n > satellite.MOST
        self.sat_size.set_text(km)
        self.sat_about.set_text("Too large: bring the map closer, or take less detail" if too_much else f"about {gb(max(size, 1e6))}, {n:,} map tiles")
        self.sat_note.set_text((f"One dot is {dot:.1f} m: {SAYS[z]}." if dot < 10 else f"One dot is {dot:.0f} m.")
                               + ("" if sharp or detail <= 14 else self.SAT_BETWEEN + regional.get("SHARP_WHERE", "There are no sharper pictures that may be kept.")))
        self.sat_save.set_sensitive(not too_much)
        self.sat_detail.set_sensitive(sharp)
        return False

    SAT_BETWEEN = " "

    def on_sat_save(self):
        box, detail = self.sat_inside(), self.state.get("sat_detail", 16)
        if satellite.amount(box, detail)[0] > satellite.MOST:
            return
        if not satellite.is_sharp(box):
            detail = min(detail, satellite.SOURCES["satworld"]["maxz"])
        middle = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        town = search.town_at(*middle)
        name = town[0].split(",")[0] if town else f"{middle[0]:.2f}, {middle[1]:.2f}"
        if self.testing:
            self.toast(f"Test: {name} isn't saved")
            return
        self.sat_areas.add(name, box, detail)
        self.sat_btn.set_active(False)
        self.toast(f"Saving {name}. It goes on by itself, also after a break in the connection." if feeds.Online.ok() else f"{name} will be saved as soon as there is internet.")
        self.sat_changed()

    # ---------------- the saved areas
    def sat_new_list(self, **kw):
        """A list of the saved areas; there may be several, all are kept up to date."""
        box = vbox(spacing=0, **kw)
        self.sat_lists.append(box)
        self.sat_fill(box)
        return box

    SAT_KEY, SAT_NAME, SAT_SUB = "pill", "row-title", "row-sub"

    def sat_changed(self):
        for box in self.sat_lists:
            self.sat_fill(box)
        return False

    def sat_words(self, a):
        """What has become of an area."""
        dot = f"{satellite.metres(a['z'], a['box'][0]):.1f} m a dot"
        if a["have"] >= a["n"]:
            return f"{gb(a['bytes'])}, {dot}"
        part = f"{100 * a['have'] / max(1, a['n']):.0f}%"
        if not a["on"]:
            return f"Stopped at {part}" + (f". {self.sat_areas.trouble}" if self.sat_areas.trouble else "")
        return self.sat_areas.trouble or (f"{part} of about {gb(max(1e6, satellite.amount(a['box'], a['z'])[1]))}" if self.sat_areas.now is a else "Waiting for its turn")

    def sat_fill(self, box):
        """Bring one list up to date. Its rows are made anew only when areas come or go: a key being pressed must stay."""
        areas = list(self.sat_areas.list)
        state = [(a["id"], a["on"], a["have"] < a["n"]) for a in areas]
        if getattr(box, "state", None) != state:
            box.state, box.words = state, {}
            clear(box)
            for a in areas:
                text = L("", self.SAT_SUB)
                box.words[a["id"]] = text
                show = button("Show", lambda a=a: self.sat_show(a), self.SAT_KEY)
                keys = [show]
                if a["have"] < a["n"]:
                    keys = [button("Stop" if a["on"] else "Continue", lambda a=a: self.sat_areas.pause(a, not a["on"]), self.SAT_KEY)]
                drop = button("Delete", None, self.SAT_KEY)
                two_taps(drop, "Really?", lambda a=a: self.sat_remove(a))
                box.append(hbox(vbox(L(a["name"], self.SAT_NAME, wrap=False, ellipsize=3), text, spacing=0, hexpand=True), *keys, drop, spacing=8, margin_top=6, margin_bottom=6))
        for a in areas:
            box.words[a["id"]].set_text(self.sat_words(a))
        box.set_visible(bool(areas))

    def sat_remove(self, a):
        self.sat_areas.remove(a)
        self.sat_changed()

    def sat_show(self, a):
        s, w, n, e = a["box"]
        if self.state.get("base") != "satellite":
            self.set_base("satellite")
        self.go_page("map")
        self.follow_btn.set_active(False)
        self.fit_map([(s, w), (n, e)])


