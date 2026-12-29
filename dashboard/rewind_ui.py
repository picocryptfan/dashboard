"""The keys for hearing the last ten minutes of the receiver again, on the pages Listen and Scan. The sound itself: sdr_rewind.py."""
import os
import time

from gi.repository import Gdk, GLib, Gtk

import sdr_dsp
import sdr_jobs
import sdr_rewind
import sdr_scan
import store
from ui import L, button, hbox, steady, vbox

SAVE_S = 300


def long(s):
    """45 s, 2 min 05 s"""
    s = int(round(s))
    return f"{s} s" if s < 60 else f"{s // 60} min {s % 60:02d} s"


class Timeline(Gtk.DrawingArea):
    """Ten minutes from left to right, now at the right end: what is kept, and where one listens. Touch or draw it to go there."""

    def __init__(self, go):
        super().__init__(content_height=44, hexpand=True)
        self.go, self.kept, self.behind, self.finger = go, 0, 0, None
        self.set_draw_func(self.draw)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", lambda _g, x, _y: self.touch(x))
        drag.connect("drag-update", lambda g, dx, _y: self.touch(g.get_start_point()[1] + dx))
        drag.connect("drag-end", self.let_go)
        self.add_controller(drag)

    def show(self, kept, behind):
        if (kept, behind) != (self.kept, self.behind):
            self.kept, self.behind = kept, behind
            if self.finger is None:
                self.queue_draw()

    def touch(self, x):
        if self.kept:
            self.finger = max(0.0, min(self.kept, (1 - x / max(1, self.get_width())) * sdr_rewind.KEEP_S))
            self.queue_draw()

    def let_go(self, *_):
        if self.finger is not None:
            self.behind, self.finger = self.finger, None
            self.go(self.behind)
            self.queue_draw()

    def draw(self, _area, cr, w, h):
        ink = self.get_color()

        def part(x0, x1, top, bottom, alpha):
            c = Gdk.RGBA()
            c.red, c.green, c.blue, c.alpha = ink.red, ink.green, ink.blue, ink.alpha * alpha
            Gdk.cairo_set_source_rgba(cr, c)
            cr.rectangle(x0, top, max(0, x1 - x0), bottom - top)
            cr.fill()
        x = lambda behind: w * (1 - behind / sdr_rewind.KEEP_S)         # noqa: E731
        mid = h / 2
        part(0, w, mid - 3, mid + 3, 0.18)
        part(x(self.kept), w, mid - 3, mid + 3, 0.55)
        for minute in range(1, 10):
            part(x(minute * 60) - 0.5, x(minute * 60) + 0.5, mid + 7, mid + (15 if minute == 5 else 11), 0.45)
        at = x(self.behind if self.finger is None else self.finger)
        at = max(2.5, min(w - 2.5, at))
        part(at, w, mid - 3, mid + 3, 0.45)
        part(at - 2.5, at + 2.5, mid - 14, mid + 14, 1 if self.kept else 0.3)


class RewindKeys:
    REWIND_KEY, REWIND_SUB = "pill", "row-sub"

    def rewind_row(self):
        """One row of keys. There may be several: all show the same."""
        if not hasattr(self, "rewind_rows"):
            self.rewind_rows, self.rewind_n = [], int(time.time() * 1000)
            GLib.timeout_add(400, steady(self.rewind_tick))
        line = Timeline(lambda s: self.rewind_ask("to", s=s))
        text = L("", self.REWIND_SUB, wrap=False, ellipsize=3, xalign=0)
        keys = [button(word, do, self.REWIND_KEY) for word, do in (("Back 15 s", lambda: self.rewind_ask("back", s=15)), ("Back 1 min", lambda: self.rewind_ask("back", s=60)),
                                                                  ("Pause", lambda: self.rewind_ask("pause")), ("Live", lambda: self.rewind_ask("live")), ("Save 5 min", self.on_rewind_save))]
        self.rewind_rows.append((line, text, keys))
        return self.rewind_shape(line, text, keys)

    def rewind_shape(self, line, text, keys):
        return vbox(hbox(L("Hear again", "row-title", hexpand=True), keys[4]), hbox(*keys[:4], spacing=6, homogeneous=True), line, text, spacing=6)

    def rewind_ask(self, do, **more):
        if store.READONLY:              # a test must not touch what the real dashboard is playing
            return
        self.rewind_n += 1
        sdr_dsp.write_json(sdr_rewind.CTL, {"n": self.rewind_n, "do": do, **more})

    def on_rewind_save(self):
        now = self.rewind_state()
        if not now:
            return
        c = self.ls_cur if self.ls_on and self.ls_cur else None
        name = sdr_scan.audio_name(c["hz"], c["mode"], c["name"] or "last minutes") if c else time.strftime("%Y%m%d-%H%M%S") + "_scanner_last-minutes.wav"
        os.makedirs(sdr_jobs.REC_DIR, exist_ok=True)
        self.rewind_ask("keep", s=SAVE_S, path=os.path.join(sdr_jobs.REC_DIR, name))
        self.toast(f"Saved the last {long(min(SAVE_S, now['kept_s']))} in Recordings")
        self._rec_sig = "init"

    def rewind_state(self):
        """What the receiver's sound program says, or None if none runs."""
        if store.READONLY:
            return getattr(self, "rewind_made_up", None)
        d = store.read_json(sdr_rewind.STATUS) or {}
        return d if time.time() - d.get("ts", 0) < 1.5 and d.get("kept_s") else None

    def rewind_tick(self):
        if self.stack.get_visible_child_name() not in ("sdr", "scan"):
            return True
        d = self.rewind_state()
        for line, text, keys in self.rewind_rows:
            line.show(d["kept_s"] if d else 0, d["behind_s"] if d else 0)
            text.set_text(self.rewind_words(d))
            for b, on in zip(keys, (d, d, d, d and d["back"], d)):
                b.set_sensitive(bool(on))
            word = "Go on" if d and d["paused"] else "Pause"
            lbl = keys[2].get_child()
            lbl = lbl if isinstance(lbl, Gtk.Label) else lbl.get_last_child()
            if lbl.get_text() != word:
                lbl.set_text(word)
        return True

    @staticmethod
    def rewind_words(d):
        if not d:
            return "While you listen or scan, the last 10 minutes are kept."
        if not d["back"]:
            return f"Live, {long(d['kept_s'])} kept"
        what = f"{d['heard']}, " if d.get("heard") else ""
        return f"{what}{time.strftime('%H:%M:%S', time.localtime(d['heard_at']))}, {long(d['behind_s'])} behind" + (", paused" if d["paused"] else "")
