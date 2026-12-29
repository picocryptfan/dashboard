"""What signal is this? The offline signal library with its pictures and recordings, and "Identify": from the receiver, a recording or
the microphone (see sigid.py). Opened from the SDR and the Freqs page."""
import contextlib
import json
import os
import subprocess
import sys
import threading
import time

from gi.repository import GdkPixbuf, GLib, Gdk, Gtk

import freqdb
import sdr_jobs
import sdr_scan
import search
import sigid
import sigmarks
from sigid import chance
from ui import L, button, card, clear, dropdown, hbox, icon_button, keyboard_on_focus, scrolled, two_taps, vbox

HERE = os.path.dirname(os.path.abspath(__file__))
SECONDS = 8
CATS = ["All", "Mine", "Amateur Radio", "Analogue", "Aviation", "Commercial", "Digital", "Interfering", "Marine", "Military", "Navigation", "Numbers Stations", "Radar",
        "Satellite", "Time", "Trunked Radio", "Utility"]


GLOSSARY = "https://sigint-systems.de/glossary/"


class SignalPage:
    def build_signal_page(self):
        self.sig_now, self.sig_proc, self.sig_job, self.sig_from = None, None, None, "sdr"
        self.sig_look = search.Newest(self.sig_searched)
        back = icon_button("arrow_back", "Back", "fab")
        back.connect("clicked", lambda *_: self.leave_signals())
        self.sig_said = L("Identify a signal, or look through the library.", "body", hexpand=True)
        self.sig_rx = button("From the receiver", self.on_sig_receiver, "big accent-btn", "settings_input_antenna")
        self.sig_mic = button("With the microphone", self.on_sig_mic, "big", "mic")
        self.sig_file = button("From my recordings", self.on_sig_files, "big", "graphic_eq")
        head = hbox(back, vbox(L("What signal is this?", "value-m", wrap=False), self.sig_said, spacing=0, hexpand=True, valign=Gtk.Align.CENTER),
                    self.sig_rx, self.sig_mic, self.sig_file, spacing=10)
        # on the left the results or the library
        self.sig_entry = keyboard_on_focus(Gtk.SearchEntry(placeholder_text="Name, kind, use, or frequency in MHz", hexpand=True), self)
        self.sig_entry.connect("search-changed", lambda *_: self.sig_search())
        self.sig_cat = dropdown(CATS, 0, lambda *_: self.sig_search())
        self.sig_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.sig_list.add_css_class("rows")
        self.sig_list.connect("row-activated", lambda _l, r: getattr(r, "do", None) and r.do())
        self.sig_head = L("", "card-title")
        left = card(None, hbox(self.sig_entry, self.sig_cat), self.sig_head, scrolled(self.sig_list), vexpand=True)
        # on the right one signal
        self.sig_name = L("", "sheet-title", hexpand=True)
        self.sig_play = button("Play", self.on_sig_play, "big accent-btn", "play_arrow-fill")
        self.sig_ask = button("Explain", self.on_sig_explain, "big", "forum")
        self.sig_forget = button("Delete", lambda: None, "big")
        two_taps(self.sig_forget, "Tap again to delete", self.on_sig_forget)
        self.sig_pic, self.sig_mine = (Gtk.Picture(content_fit=Gtk.ContentFit.FILL, height_request=190, hexpand=True) for _ in range(2))
        self.sig_mine_box = vbox(L("What was received", "caption"), self.sig_mine, spacing=4, hexpand=True, visible=False)
        self.sig_facts = Gtk.Grid(column_spacing=14, row_spacing=3)
        self.sig_text = L("", "body", selectable=False)
        self.sig_detail = card(None, hbox(self.sig_name, self.sig_forget, self.sig_ask, self.sig_play),
                               hbox(vbox(L("In the library", "caption"), self.sig_pic, spacing=4, hexpand=True), self.sig_mine_box, homogeneous=False),
                               scrolled(vbox(self.sig_facts, self.sig_text, L("Signal Identification Wiki (sigidwiki.com), packed by the Artemis project", "row-sub"), spacing=10)),
                               hbox(L("What a word means: 4,500 terms, modes and codes, online", "row-sub", hexpand=True), button("Radio glossary", self.on_sig_glossary, "big", "menu_book")),
                               vexpand=True)
        body = hbox(left, self.sig_detail, spacing=14, homogeneous=True, vexpand=True)
        return scrolled(vbox(head, body, spacing=12, margin_top=12, margin_bottom=12, margin_start=14, margin_end=14))

    def open_signals(self, came="sdr", name=None):
        self.sig_from = came
        self.on_nav("signals")
        if name:
            self.sig_now = None                         # the first one found is opened
            self.sig_entry.set_text(name)
        self.sig_search()

    def leave_signals(self):
        self.sig_stop_sound()
        self.go_page(self.sig_from)

    # ------------------------------------------------------------------ the library
    def sig_search(self):
        self.sig_look.ask((self.sig_entry.get_text(), CATS[self.sig_cat.get_selected()]))

    def sig_searched(self, q):
        """In the background."""
        text, cat = q
        found = sigid.search(text, None if cat == "All" else cat, 120) if sigid.library() else None
        GLib.idle_add(self.sig_show_list, q, found)

    def sig_show_list(self, q, found):
        clear(self.sig_list)
        self.sig_head.set_text(f"{len(sigid.library())} signals" if found and not q[0] and q[1] == "All" else f"{len(found or ())} found")
        if found is None:
            self.sig_list.append(self.sig_row("The library isn't on this device yet", "Touch here to fetch it under Downloads (300 MB)", lambda: self.on_nav("downloads")))
            return False
        for s in found:
            self.sig_list.append(self.sig_row(s["name"], " · ".join(x for x in (", ".join(s["kinds"][:2]), sigid.hertz(max(s["widths"])) if s["widths"] else "", ", ".join(s["cats"][:2])) if x),
                                              lambda s=s: self.sig_open(s)))
        if not found:
            self.sig_list.append(self.sig_row("Nothing in the library matches", "", None))
        elif self.sig_now is None:
            self.sig_open(found[0])
        return False

    @staticmethod
    def sig_row(title, sub, do, right=None):
        r = Gtk.ListBoxRow(activatable=bool(do), child=hbox(vbox(L(title, "row-title"), L(sub, "row-sub"), spacing=1, hexpand=True), *([right] if right else [])))
        r.do = do
        return r

    def sig_open(self, s):
        self.sig_stop_sound()
        self.sig_now = s
        self.sig_name.set_text(s["name"])
        self.sig_ask.set_visible(True)
        self.sig_play.set_visible(True)
        self.sig_forget.set_visible("path" in s)
        self.sig_play.set_sensitive(bool(s["sound"]))
        clear(self.sig_facts)
        for i, (k, v) in enumerate(sigid.about(s)):
            self.sig_facts.attach(L(k, "row-sub", wrap=False, valign=Gtk.Align.START), 0, i, 1, 1)
            self.sig_facts.attach(L(v, "body", hexpand=True), 1, i, 1, 1)
        self.sig_text.set_text(s["text"])
        self.sig_load(s["picture"], self.sig_pic, lambda: self.sig_now is s)

    def sig_load(self, path, into, wanted):
        """A picture, made small in the background: some of the wiki's are huge."""
        into.set_paintable(None)

        def work():
            try:
                pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 840, 420, False) if path else None
            except GLib.Error:
                pb = None

            def show():
                if pb and wanted():
                    into.set_paintable(Gdk.MemoryTexture.new(pb.get_width(), pb.get_height(), Gdk.MemoryFormat.R8G8B8A8 if pb.get_has_alpha() else Gdk.MemoryFormat.R8G8B8,
                                                             pb.read_pixel_bytes(), pb.get_rowstride()))
                return False
            GLib.idle_add(show)
        threading.Thread(target=work, daemon=True).start()

    def on_sig_glossary(self):
        """The radio glossary of SIGINT-SYSTEMS, in the browser: its author keeps all rights, so nothing of it is copied here."""
        if self.testing:
            self.toast("Test: " + GLOSSARY)
        else:
            Gtk.UriLauncher.new(GLOSSARY).launch(self.win, None, None, None)

    def on_sig_play(self):
        if self.sig_proc and self.sig_proc.poll() is None:
            self.sig_stop_sound()
            return
        if self.sig_now and self.sig_now["sound"] and not self.testing:
            self.sig_proc = subprocess.Popen(["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", self.sig_now["sound"]], stdin=subprocess.DEVNULL)
            self.sig_play.get_child().get_last_child().set_text("Stop")
            GLib.timeout_add(300, self.sig_playing)

    def sig_playing(self):
        if self.sig_proc and self.sig_proc.poll() is None:
            return True
        self.sig_play.get_child().get_last_child().set_text("Play")
        return False

    def sig_stop_sound(self):
        if self.sig_proc and self.sig_proc.poll() is None:
            self.sig_proc.terminate()
        self.sig_proc = None

    def on_sig_explain(self):
        """The onboard assistant explains it from the library's text."""
        if self.sig_now:
            self.go_page("ask")
            self.ask_question(f"What is the radio signal “{self.sig_now['name']}”, who uses it, and how can I receive it?")

    # ------------------------------------------------------------------ identify
    def on_sig_receiver(self):
        """Some seconds of raw samples around the frequency that is being listened to; then listening goes on."""
        now = self.ls_cur if self.ls_cur and self.listening() else None
        try:
            hz = now["hz"] if now else int(round(float(self.ls_freq.get_text().replace(",", ".")) * 1e6))
        except ValueError:
            self.sig_said.set_text("Choose a frequency first: listen to it, or tap it in the waterfall on the SDR page.")
            return
        dev = self.sdr_dev()
        if not dev:
            self.sdr_no_dev(self.sig_said)
            return
        path = f"{sdr_jobs.RUN}/signal-to-identify.iq"
        rate, beside = sdr_jobs.iq_rate(dev), sdr_jobs.iq_offset(dev)
        self.sig_busy(f"Listening to {hz / 1e6:.4f} MHz for {SECONDS} seconds…")

        def started(ok, msg):
            if not ok:
                self.sig_failed(f"The receiver didn't start: {msg}")
                return
            GLib.timeout_add(500, wait, time.monotonic() + SECONDS + 12)

        def wait(until):
            if sdr_jobs.unit_active() and time.monotonic() < until:
                return True
            if now:
                self.sdr_listen(now["hz"], now["mode"], now["bw"], now["squelch"], now["name"], now.get("dev"))        # as before
            job = {"path": path, "fmt": sdr_scan.IQ_FORMAT[dev], "rate": rate, "offset": -beside, "hz": hz, "secs": SECONDS}
            self.sig_identify(job, throw_away=True)
            return False
        self.sdr_start_unit(sdr_jobs.iq_cmd(dev, hz + beside, SECONDS, path), f"iqrec {dev} {hz}", started, restart=False)

    def on_sig_mic(self):
        """What another radio plays: ten seconds through the tablet's microphone. The sound is deleted afterwards."""
        path = f"{sdr_jobs.RUN}/signal-to-identify.wav"
        self.sig_busy("Listening through the microphone for 10 seconds. Hold the device near the radio's speaker.")

        def work():
            try:
                subprocess.run(["timeout", "-s", "INT", "10", "pw-record", "--rate", "48000", "--channels", "1", path], timeout=15,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError):
                pass
            GLib.idle_add(lambda: self.sig_identify({"path": path, "hz": None}, throw_away=True) if os.path.exists(path) else self.sig_failed("The microphone gave nothing."))
        if not self.testing:
            threading.Thread(target=work, daemon=True).start()

    def on_sig_files(self):
        clear(self.sig_list)
        self.sig_head.set_text("Choose a recording")
        recs = sdr_jobs.list_recordings()
        for d in recs[:60]:
            self.sig_list.append(self.sig_row(d["name"], " · ".join(x for x in (sigid.hertz(d["target"] if d.get("target") else d["centre"]) if d.get("centre") else "", d.get("mode") or "") if x),
                                              lambda d=d: self.sig_recording(d)))
        if not recs:
            self.sig_list.append(self.sig_row("No recordings yet", "The SDR page can record what you hear, or raw samples.", None))

    def sig_recording(self, d):
        hz = d.get("target") or d.get("centre")
        raw = os.path.splitext(d["path"])[1][1:]
        self.sig_busy(f"Looking at {d['name']}…")
        if raw in ("cu8", "cs8", "cs16") and d.get("rate"):
            self.sig_identify({"path": d["path"], "fmt": raw, "rate": d["rate"], "offset": (hz or 0) - (d.get("centre") or hz or 0), "hz": hz, "secs": SECONDS})
        else:
            self.sig_identify({"path": d["path"], "hz": hz})

    def sig_busy(self, text):
        self.sig_said.set_text(text)
        for b in (self.sig_rx, self.sig_mic, self.sig_file):
            b.set_sensitive(False)

    def sig_failed(self, text):
        self.sig_said.set_text(text)
        for b in (self.sig_rx, self.sig_mic, self.sig_file):
            b.set_sensitive(True)
        return False

    def sig_identify(self, job, throw_away=False):
        """In a program of its own: some seconds of arithmetic."""
        self.sig_said.set_text("Measuring, and comparing with the recordings…")
        job["picture"] = f"{self.sig_dir()}/signal-received.png"

        def work():
            out = None
            try:
                r = subprocess.run(["nice", sys.executable, "-I", f"{HERE}/sigid.py", "identify", json.dumps(job)], capture_output=True, text=True, timeout=90)
                out = json.loads(r.stdout.strip().rsplit("\n", 1)[-1])
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
            if throw_away:
                with contextlib.suppress(OSError):
                    os.unlink(job["path"])
            GLib.idle_add(self.sig_result, job, out)
        threading.Thread(target=work, daemon=True).start()
        return False

    def sig_dir(self):
        return os.environ["TD_TOUR"] if self.testing else sdr_jobs.RUN

    def sig_result(self, job, out):
        self.sig_failed(out["said"] if out else "That didn't work: the recording can't be read.")
        if not out or not out.get("rank"):
            return False
        lib = {s["id"]: s for s in sigid.everything()}
        clear(self.sig_list)
        self.sig_head.set_text("The most likely first. Compare the pictures, and play the recording.")
        hz = job.get("hz")
        for e in self.sig_known(hz) if hz else ():
            self.sig_list.append(self.sig_row(f"{e[1]} · {e[2]:g} MHz", f"In the frequency list · {e[3]} · {e[5]}", None))
        for r in out["rank"]:
            s = lib.get(r["id"])
            if s:
                sure = chance(r["sure"])
                self.sig_list.append(self.sig_row(s["name"], ", ".join(r["why"]) or "little agrees", lambda s=s: self.sig_open(s), L(sure, "body dim", wrap=False)))
        if out["rank"][0]["id"] in lib:
            self.sig_open(lib[out["rank"][0]["id"]])
        self.sig_mine_box.set_visible(True)
        self.sig_load(job["picture"], self.sig_mine, lambda: True)
        return False

    def on_sig_forget(self):
        if self.sig_now and "path" in self.sig_now and not self.testing:
            sigmarks.forget(self.sig_now)
            self.toast(f"{self.sig_now['name']} is deleted.")
            self.sig_now = None
            self.sig_search()

    @staticmethod
    def sig_known(hz):
        """What the frequency list says about this very frequency."""
        return [e for e in freqdb.F if abs(e[2] * 1e6 - hz) < max(1500, hz * 1e-5)][:3]
