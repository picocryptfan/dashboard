"""Track recording on the map, and the sheet to look at a track and change it: its legs can be cut, joined, named, given notes,
deleted, or kept on the map for good as an own trail or road (see tracks.py)."""
import math
import threading
import time

from gi.repository import GLib, Gtk
import cairo

import datalayers
import icons
import nav
import search
import store
import tracks
import units
from icons import FONT
from ui import L, IconLabel, button, clear, hbox, icon_button, scrolled, toggle_group, two_taps, vbox

COLOURS = [(0.86, 0.15, 0.50), (0.05, 0.45, 0.85), (0.85, 0.42, 0.05), (0.10, 0.55, 0.30), (0.50, 0.25, 0.80), (0.60, 0.40, 0.15)]


class SpeedChart(Gtk.DrawingArea):
    """Speed over the distance; a finger on it chooses a place on the track."""
    SIDES = 6, 6                # free at the left and right of the curve

    def __init__(self, chosen):
        super().__init__(content_height=112, hexpand=True)
        self.km, self.speed, self.at, self.chosen = [0], None, None, chosen
        self.set_draw_func(self.draw)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", lambda g, x, _y: self.touch(g, x))
        drag.connect("drag-update", lambda g, dx, _dy: self.touch(None, g.get_start_point()[1] + dx))
        self.add_controller(drag)

    def show(self, pts):
        self.km, self.speed, _t = tracks.curve(pts) if pts else ([0], None, None)
        self.at = None
        self.queue_draw()

    def touch(self, g, x):
        if g:
            g.set_state(Gtk.EventSequenceState.CLAIMED)         # the sheet must not scroll meanwhile
        if len(self.km) > 1:
            left, right = self.SIDES
            want = min(1, max(0, (x - left) / max(1, self.get_width() - left - right))) * self.km[-1]
            self.at = min(range(len(self.km)), key=lambda i: abs(self.km[i] - want))
            self.queue_draw()
            self.chosen(self.at)

    def draw(self, _area, cr, w, h):
        cr.set_source_rgba(1, 1, 1, 0.05)
        cr.rectangle(0, 0, w, h)
        cr.fill()
        if len(self.km) < 2 or not self.km[-1]:
            return
        X = lambda km: 6 + km / self.km[-1] * (w - 12)                      # noqa: E731
        cr.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(12)
        if self.speed:
            top = max(max(self.speed), 1)
            Y = lambda v: h - 18 - v / top * (h - 36)                       # noqa: E731
            cr.move_to(X(0), h - 18)
            step = max(1, len(self.km) // 800)
            for k, v in list(zip(self.km, self.speed))[::step]:
                cr.line_to(X(k), Y(v))
            cr.line_to(X(self.km[-1]), h - 18)
            cr.close_path()
            cr.set_source_rgba(1, 0.67, 0.25, 0.30)
            cr.fill_preserve()
            cr.set_source_rgb(1, 0.67, 0.25)
            cr.set_line_width(1.5)
            cr.stroke()
        cr.set_source_rgba(1, 1, 1, 0.75)
        cr.move_to(8, 14)
        cr.show_text(f"{units.speed_unit()}, up to {units.land(max(self.speed)):.0f}" if self.speed else "This track has no times: no speeds")
        end = units.far((self.km[-1]) * 1000)
        cr.move_to(w - 6 - cr.text_extents(end).width, h - 4)
        cr.show_text(end)
        if self.at is not None:
            cr.set_source_rgb(1, 1, 1)
            cr.set_line_width(2)
            cr.move_to(X(self.km[self.at]), 0)
            cr.line_to(X(self.km[self.at]), h - 16)
            cr.stroke()


class TrackPage:
    SPEEDS = SpeedChart

    # ------------------------------------------------------------------ while recording
    def build_rec_bar(self):
        self.tk = self.tk_leg = self.tk_at = None       # the open track, the chosen leg, the chosen point of what the chart shows
        self.tk_undo, self.tk_saver = [], None
        self.kept_at = 0                                # changes with the trails kept on the map
        self.rec_km = L("", "value-m", wrap=False)
        self.rec_sub = L("", "row-sub", wrap=False)
        self.rec_pause = button("Pause", self.on_rec_pause, "pill")
        self.rec_bar = hbox(vbox(self.rec_km, self.rec_sub, spacing=0, valign=Gtk.Align.CENTER), button("Note", self.on_rec_note, "pill"),
                            button("New leg", self.on_rec_leg, "pill"), self.rec_pause, button("Stop", lambda: self.rec_btn.set_active(False), "pill"),
                            spacing=8, cls="banner-info", halign=Gtk.Align.CENTER, valign=Gtk.Align.START, margin_top=80, visible=False)
        threading.Thread(target=self.gather_kept, daemon=True).start()
        return self.rec_bar

    def tick_rec(self):
        n = self.nav
        self.rec_bar.set_visible(n.recording and not n.mob)
        if n.recording:
            s = time.time() - n.rec_since
            self.rec_km.set_text(f"{units.far(n.track_km() * 1000)} · {tracks.lasted(s)}")
            kmh = (self.speed or 0) * 3.6
            self.rec_sub.set_text("Can't save! Is the disk full?" if n.track_error else "Paused" if n.paused else
                                  "Waiting for a GPS position" if not n.track else f"Leg {n.leg_n} · {units.fast(kmh)} now")
            (self.rec_bar.add_css_class if n.track_error else self.rec_bar.remove_css_class)("alarm")
        return True

    def on_rec_pause(self):
        self.nav.pause(not self.nav.paused)
        self.rec_pause.get_child().set_text("Go on" if self.nav.paused else "Pause")
        self.tick_rec()

    def on_rec_leg(self):
        self.toast(f"Leg {self.nav.leg_n} begins here" if self.nav.new_leg() else "The leg has only just begun.")
        self.tick_rec()

    def on_rec_note(self):
        if not self.me:
            self.toast("No GPS position yet for a note.")
            return
        here = self.me
        self.sdr_ask_text("Note at this place", None, "", "Save", lambda t: t and self.nav.add_note(*here, t) and self.toast("Note saved with the track"))

    def rec_stopped(self, path):
        """The recording has ended: open it, divided into legs at the stops."""
        def work():
            doc = tracks.finish(path)
            if doc and not store.READONLY:
                tracks.save(doc)
            GLib.idle_add(lambda: self.open_track(doc) if doc else self.toast("Nothing was recorded: there was no movement."))
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ the sheet
    def build_track_sheet(self):
        v = vbox(spacing=8, margin_top=14, margin_bottom=8, margin_start=12, margin_end=12)
        self.tk_name = L("", "sheet-title", wrap=False, hexpand=True, ellipsize=3)
        v.append(hbox(icon_button("arrow_back", "Close the track", "pill"), self.tk_name, button("Rename", self.on_tk_rename, "pill"), spacing=8))
        v.get_first_child().get_first_child().connect("clicked", lambda *_: self.close_track())
        self.tk_sum = L("", "row-sub")
        v.append(self.tk_sum)
        self.tk_chart = self.SPEEDS(self.on_tk_point)
        v.append(self.tk_chart)
        self.tk_here = L("", "row-sub", hexpand=True)
        self.tk_cut = button("Cut here", self.on_tk_cut, "pill")
        self.tk_note = button("Note here", self.on_tk_note, "pill")
        v.append(hbox(self.tk_here, self.tk_cut, self.tk_note, spacing=8))
        self.tk_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.tk_list.add_css_class("rows")
        self.tk_list.connect("row-activated", lambda _l, r: self.pick_leg(None if r.leg == self.tk_leg else r.leg))
        v.append(scrolled(self.tk_list))
        self.tk_undo_btn = button("Undo", self.on_tk_undo, "pill")
        gone = button("Delete track", None, "pill")
        two_taps(gone, "Tap again", self.on_tk_delete)
        v.append(hbox(self.tk_undo_btn, button("Follow", self.on_tk_follow, "pill"), gone, spacing=8, homogeneous=True))
        return v

    def open_track(self, doc):
        """doc: a track, or the path of a GPX file."""
        if isinstance(doc, str):
            path = doc

            def work():
                d = tracks.load(path)
                GLib.idle_add(lambda: self.open_track(tracks.name_legs(d)) if d else self.toast("Couldn't read that track."))
            threading.Thread(target=work, daemon=True).start()
            return False
        self.tk, self.tk_undo = doc, []
        self.go_page("map")
        self.on_clear()
        if not self.list_btn.get_active():
            self.list_btn.set_active(True)
        self.sheet_stack.set_visible_child_name("track")
        self.pick_leg(None)
        self.fit_points([p for leg in doc["legs"] for p in (leg["pts"][:: max(1, len(leg["pts"]) // 200)] + leg["pts"][-1:])])
        return False

    def close_track(self):
        self.tk = self.tk_leg = self.tk_at = None
        self.map.queue_draw()
        if self.sheet_stack.get_visible_child_name() == "track":
            self.sheet_stack.set_visible_child_name("list")
            self.open_list("gpx")

    def fit_points(self, pts):
        s, n = min(p[0] for p in pts), max(p[0] for p in pts)
        w, e = min(p[1] for p in pts), max(p[1] for p in pts)
        zoom = math.log2(360 / max(e - w, (n - s) * 1.7, 2e-4) * (self.map.get_width() * 0.75) / 256)
        self.map.set_center((s + n) / 2, (w + e) / 2, max(3, min(17, zoom)))

    def tk_points(self):
        """The points the chart shows: those of the chosen leg, or of the whole track."""
        legs = self.tk["legs"] if self.tk_leg is None else [self.tk["legs"][self.tk_leg]]
        return [p for leg in legs for p in leg["pts"]]

    def pick_leg(self, i):
        self.tk_leg, self.tk_at = i, None
        if i is not None and not self.testing:
            pts = self.tk["legs"][i]["pts"]
            x = [self.map.view().to_px(p[0], p[1]) for p in (pts[0], pts[len(pts) // 2], pts[-1])]
            if not all(0 < a < self.map.get_width() and 0 < b < self.map.get_height() for a, b in x):
                self.fit_points(pts)
        self.show_track()

    def show_track(self):
        doc = self.tk
        self.tk_name.set_text(doc["name"])
        total = {"km": 0.0, "s": 0.0, "moving_s": 0.0, "climb": 0.0, "top": 0.0}
        legs = [tracks.figures(leg["pts"]) for leg in doc["legs"]]
        timed = bool(legs) and all(f["s"] is not None for f in legs)
        for f in legs:
            for k in total:
                total[k] = max(total[k], f[k] or 0) if k == "top" else total[k] + (f[k] or 0)
        total["avg"] = total["km"] / total["moving_s"] * 3600 if total["moving_s"] > 5 else 0.0
        total["s"] = total["s"] if timed else None
        start = doc["legs"][0]["pts"][0][3] if legs else None
        self.tk_sum.set_text((time.strftime("%a %d %b %Y, %H:%M", time.localtime(start)) + "\n" if start else "") + (tracks.told(total) if legs else "Nothing left of it"))
        self.tk_chart.show(self.tk_points() if legs else [])
        self.tk_cut.set_visible(self.tk_leg is not None)
        self.on_tk_point(None)
        clear(self.tk_list)
        for i, (leg, f) in enumerate(zip(doc["legs"], legs)):
            if i and timed:
                stop = leg["pts"][0][3] - doc["legs"][i - 1]["pts"][-1][3]
                if stop >= 90:
                    self.tk_list.append(self.tk_row(None, L(f"Stop, {tracks.lasted(stop)}", "row-sub", margin_start=26)))
            self.tk_list.append(self.leg_row(i, leg, f))
        for n in doc["notes"]:
            r = hbox(IconLabel("edit_note", n["text"], "body", wrap=True), spacing=8)
            r.get_first_child().set_hexpand(True)
            b = button("Delete", None, "pill")
            two_taps(b, "Tap again", lambda n=n: self.tk_change(lambda d, n=n: d["notes"].remove(n)))
            r.append(b)
            self.tk_list.append(self.tk_row(None, r))
        self.tk_undo_btn.set_sensitive(bool(self.tk_undo))
        self.map.queue_draw()

    @staticmethod
    def tk_row(leg, child):
        r = Gtk.ListBoxRow(child=child, activatable=leg is not None)
        r.leg = leg
        return r

    def leg_row(self, i, leg, f):
        dot = Gtk.DrawingArea(content_width=14, content_height=14, valign=Gtk.Align.CENTER)

        def draw(_a, cr, w, h, rgb=COLOURS[i % len(COLOURS)]):
            cr.arc(w / 2, h / 2, 6, 0, 2 * math.pi)
            cr.set_source_rgb(*rgb)
            cr.fill()
        dot.set_draw_func(draw)
        on = {"trail": " · trail on the map", "road": " · road on the map"}.get(leg["keep"], "")
        v = vbox(hbox(dot, vbox(L(leg["name"], "row-title"), L(tracks.told(f) + on, "row-sub"), spacing=1, hexpand=True), spacing=10), spacing=8)
        if leg["note"]:
            v.append(L(leg["note"], "body", margin_start=26))
        if i == self.tk_leg:
            ours = tracks.ours(self.tk["path"])
            keep = toggle_group([("no", "Not on the map"), ("trail", "Trail"), ("road", "Road")], leg["keep"] or "no", lambda k: self.on_leg_keep(i, k))
            gone = button("Delete", None, "pill")
            two_taps(gone, "Tap again", lambda: self.on_leg_delete(i))
            row = hbox(gone, button("Name", lambda: self.on_leg_text(i, "name"), "pill"), button("Note", lambda: self.on_leg_text(i, "note"), "pill"),
                       spacing=6, homogeneous=True)
            if i + 1 < len(self.tk["legs"]):
                row.append(button("Join next", lambda: self.on_leg_join(i), "pill"))
            v.append(keep)
            v.append(row)
            for w in (keep, row):
                w.set_sensitive(ours)
        return self.tk_row(i, v)

    # ------------------------------------------------------------------ changing it
    def tk_change(self, change):
        """Do something to the open track, so that it can be undone, and save it."""
        old = tracks.snapshot(self.tk)
        if change(self.tk) is False:
            return False
        self.tk_undo = (self.tk_undo + [old])[-30:]
        self.tk_save()
        if self.tk_leg is not None and self.tk_leg >= len(self.tk["legs"]):
            self.tk_leg = None
        self.show_track()
        return True

    def tk_save(self):
        if self.testing:
            return
        if self.tk_saver is None:
            self.tk_saver = search.Newest(self.tk_write)
        self.tk_saver.ask(tracks.snapshot(self.tk))

    def tk_write(self, doc):
        """In the background: only the newest state matters."""
        if not tracks.save(doc):
            GLib.idle_add(self.toast, "The track can't be saved. Is the disk full?")
        self.gather_kept()

    def gather_kept(self):
        tracks.gather()

        def done():
            self.kept_at = time.time()
            self.map.request_render()
            return False
        GLib.idle_add(done)

    def on_tk_undo(self):
        if self.tk_undo:
            self.tk = self.tk_undo.pop()
            self.tk_leg = None
            self.tk_save()
            self.show_track()

    def on_tk_point(self, k):
        """A place on the chart was touched (None: none)."""
        pts = self.tk_points() if self.tk and self.tk["legs"] else []
        self.tk_at = pts[k] if k is not None and k < len(pts) else None
        p = self.tk_at
        say = "Slide a finger over the speed chart to choose a place on the track." if p is None else " · ".join(x for x in (
            time.strftime("%H:%M:%S", time.localtime(p[3])) if p[3] else "", units.fast(self.tk_chart.speed[k]) if self.tk_chart.speed else "",
            f"{units.height(p[2])} high" if p[2] is not None else "") if x)
        self.tk_here.set_text(say)
        ours = bool(self.tk) and tracks.ours(self.tk["path"])
        self.tk_cut.set_sensitive(p is not None and ours)
        self.tk_note.set_sensitive(p is not None and ours)
        self.map.queue_draw()

    def on_tk_cut(self):
        i, k = self.tk_leg, self.tk_chart.at
        if i is None or k is None:
            return
        if not self.tk_change(lambda d: tracks.cut(d, i, k)):
            self.toast("That is the very end of the leg.")

    def on_tk_note(self):
        p = self.tk_at
        self.sdr_ask_text("Note at this place", None, "", "Save", lambda t: t and self.tk_change(
            lambda d: d["notes"].append({"lat": p[0], "lon": p[1], "text": t, "ts": p[3]})))

    def on_leg_delete(self, i):
        def change(d):
            del d["legs"][i]
            tracks.name_legs(d)
        self.tk_leg = None
        self.tk_change(change)
        self.toast("Leg deleted. Undo brings it back.")

    def on_leg_join(self, i):
        self.tk_change(lambda d: tracks.join(d, i))

    def on_leg_keep(self, i, k):
        keep = None if k == "no" else k
        if self.tk["legs"][i]["keep"] == keep:
            return
        self.tk_change(lambda d: d["legs"][i].update(keep=keep))
        if keep and self.tk["legs"][i]["name"].startswith("Leg "):
            self.on_leg_text(i, "name")                 # a trail on the map wants a name

    def on_leg_text(self, i, what):
        leg = self.tk["legs"][i]
        old = "" if what == "name" and leg["name"].startswith("Leg ") else leg[what]
        self.sdr_ask_text("Name of this leg" if what == "name" else "Note for this leg", "It is written along the trail on the map." if what == "name" and leg["keep"] else None,
                          old, "Save", lambda t: (t or what == "note") and self.tk_change(lambda d: d["legs"][i].update({what: t})))

    def on_tk_rename(self):
        self.sdr_ask_text("Name of the track", None, self.tk["name"], "Save", lambda t: t and self.tk_change(lambda d: d.update(name=t)))

    def on_tk_delete(self):
        if not self.testing and tracks.ours(self.tk["path"]):
            tracks.remove(self.tk["path"])
            threading.Thread(target=self.gather_kept, daemon=True).start()
            self.toast("Track deleted. The recording is still in ~/Tracks/.originals")
        self.close_track()

    def on_tk_follow(self):
        """The card with "Follow" and "Backwards"."""
        if self.tk["legs"]:
            pts, name = [p[:3] for p in self.tk_points()], self.tk["name"]
            if self.tk_leg is not None:
                name = self.tk["legs"][self.tk_leg]["name"]
            self.select_object("gpx", {"name": name, "pts": pts, "path": self.tk["path"]})

    def track_of_today(self):
        """Where we went since the last long stop, as a track of its own."""
        t = self.trace.trip()
        if not t:
            self.toast("Nothing yet: the dashboard hasn't seen you move.")
            return
        path = f"{nav.TRACKS}/track-{time.strftime('%Y%m%d-%H%M%S')}.gpx"
        doc = {"name": time.strftime("%a %d %b %Y, %H:%M", time.localtime(t["pts"][0][3])), "path": path, "notes": [],
               "legs": tracks.divide({"name": "", "note": "", "keep": None, "pts": [tuple(p) for p in t["pts"]]})}
        self.open_track(tracks.name_legs(doc))
        self.tk_save()

    # ------------------------------------------------------------------ on the map
    def draw_open_track(self, cr, v, hits):
        """The open track: every leg in its colour, the chosen one stronger, the chosen place, the notes."""
        if not self.tk:
            return
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        order = sorted(range(len(self.tk["legs"])), key=lambda i: i == self.tk_leg)
        for i in order:
            pts = self.tk["legs"][i]["pts"]
            wide = 6 if i == self.tk_leg else 4
            faint = 0.45 if self.tk_leg is not None and i != self.tk_leg else 0.95
            datalayers.line(cr, v, pts)
            cr.set_source_rgba(1, 1, 1, faint)
            cr.set_line_width(wide + 3)
            cr.stroke_preserve()
            cr.set_source_rgba(*COLOURS[i % len(COLOURS)], faint)
            cr.set_line_width(wide)
            cr.stroke()
            for p in pts[len(pts) // 40:: max(1, len(pts) // 20)]:
                hits.append((*v.to_px(p[0], p[1]), "leg", i))
        for n in self.tk["notes"]:
            icons.sign(cr, "edit_note", *v.to_px(n["lat"], n["lon"]), 11, (0.35, 0.30, 0.10))
        if self.tk_at:
            x, y = v.to_px(*self.tk_at[:2])
            cr.arc(x, y, 9, 0, 2 * math.pi)
            cr.set_source_rgb(1, 1, 1)
            cr.fill_preserve()
            cr.set_source_rgb(0.1, 0.1, 0.1)
            cr.set_line_width(3)
            cr.stroke()
