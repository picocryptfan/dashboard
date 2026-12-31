"""The page of a radio that a connector brings, made from what the radio says it can do and never from its name or make: what it can't do
isn't there. The held key, the red Stop in the strip, and the list from which connectors are connected. The runner is connectors.py."""
import base64
import collections
import fcntl
import functools
import json
import os
import queue
import subprocess
import threading
import time

import numpy as np
from gi.repository import Gio, GLib, Graphene, Gtk

import anchor_watch
import blackbox
import conn_help
import connectors
import desk
import gpstrust
import heard
import loglist
import nav
import posfrom
import radios
import screen
import smallwin
import units
import upright
from cm_map import kids
from cm_radio import MODES, Falls, Head, Meter, channel, fitted, known, mark_word, mhz_text, slider, use
from cm_ownpage import SPACE_OFFERED, OwnPage, web
from cm_sheet import Sheet
from connectors import number, words
from geo import km_apart
from icons import sym
from sleepguard import Awake, SleepGuard
from ui import L, button, clear, dropdown, hbox, keyboard_on_focus, let_go_with_window, steady, toggle_group, vbox
from upright import Columns, Flow, widths

SAME = {"fm": ("FM", "NFM", "FMN", "FM-N"), "wbfm": ("WFM", "WBFM", "FM-W", "FM"), "am": ("AM",), "usb": ("USB",), "lsb": ("LSB",),
        "data": ("PKTUSB", "USB-D", "DATA-U", "DIGU", "DIGI-U", "DATA", "USB")}              # our word: theirs, the best first
STATUS = {"off": "Off", "starting": "Starting", "running": "Waiting for the radio", "waiting": "Trying again", "ended": "Ended", "given up": "Not working"}


def mode_for(ours, theirs):
    """The radio's own word for one of our modes, or None."""
    there = {m.upper(): m for m in theirs}
    return next((there[w] for w in SAME.get(ours, ()) if w in there), None)


def strength(m, hz):
    """(blocks of 30, "S7") of a meter message; S9 is -73 dBm on shortwave and -93 dBm above 30 MHz, and an S is 6 dB."""
    over, dbm = number(m.get("over_s9_db")), number(m.get("dbm"))
    if over is None and dbm is not None:
        over = dbm + (73 if (hz or 0) < 30e6 else 93)
    if over is None:
        return None, ""
    s = 9 + over / 6
    return max(0, min(30, round(2 * s if over < 0 else 18 + over / 5))), f"S{max(0, round(s))}" if over < 3 else f"S9 +{round(over / 5) * 5} dB"


def power_words(m):
    """"4.8 W, SWR 1.3" while it sends."""
    w, swr = number(m.get("watts"), 0), number(m.get("swr"), 1)
    return ", ".join(([f"{w:.1f} W" if w < 10 else f"{w:.0f} W"] if w is not None else []) + ([f"SWR {swr:.1f}"] if swr else []))


def supply_words(m):
    v, p = number(m.get("volts"), 0), number(m.get("percent"), 0, 100)
    return ", ".join(([f"{v:.1f} V"] if v is not None else []) + ([f"{p:.0f} %"] if p is not None else []) + (["charging"] if m.get("charging") is True else []))


def heard_words(m):
    """(who, what) of a message that was heard, or None."""
    who = words(m.get("name"), 40) or words(m.get("from"), 40) or words(m.get("key"), 40)
    text = words(m.get("text"), 120)
    if not who and not text:
        return None
    sure = {"partly": "Partly certain. ", "no": "Not certain. "}.get(m.get("certain"), "")
    return who or "Unknown", sure + text


FAST = 540                      # rows of the past when they come fast


def depth(dt, now):
    """How many rows the picture of the past holds when one comes every dt seconds: about half a minute. now: how many it holds; near the edge it stays as it is."""
    if dt <= (0.12 if now == FAST else 0.09):
        return FAST
    want = max(40, min(200, round(30 / dt / 20) * 20))
    return now if now != FAST and abs(30 / dt - now) < 16 else want
WATER = {"calm": (6, 100), "smooth": (18, 66), "fine": (30, 40)}       # the waterfall: lines a second, and milliseconds between two looks at what is new


class Stream(Falls):
    """Spectrum and waterfall from a radio's own messages. The past moves along when the radio's middle moves."""

    def __init__(self, app):
        super().__init__(app)
        self.fresh, self.empty = False, ("Waiting for the radio's spectrum.", "Touch a signal in it to tune the radio there.")

    def add(self, m):
        """In the connector's thread."""
        hz, span, low, step = (number(m.get(k)) for k in ("hz", "span", "low", "step"))
        row = np.frombuffer(base64.b64decode(m["points"]), np.uint8)
        if None in (hz, span, low, step) or span <= 0 or not 8 <= len(row) <= 8192:
            return
        row, lo, n = low + step * row.astype(np.float32), hz - span / 2, len(row)
        with self.lock:
            if self.rows and (len(self.rows[-1]) != n or abs(self.hi - self.lo - span) > 1):
                self.rows = []
            by = round((lo - self.lo) / span * n) if self.rows else 0
            if abs(by) >= n:
                self.rows = []
            elif by:
                old = np.array(self.rows)
                moved = np.full_like(old, old.min())
                moved[:, max(0, -by):n - max(0, by)] = old[:, max(0, by):n - max(0, -by)]
                self.rows, self.pic = list(moved), None
            if by or not self.rows:
                self.lo, self.hi = lo, lo + span
            self.rows = [*self.rows[-FAST - 9:], row]
            self.clock.came()
            self.deep = depth(self.clock.dt, self.deep)
        self.fresh = True


class RadioSound:
    """The radio's sound on this device. It is held a little before it is heard, so that a busy moment (the colours change for the night,
    a page is drawn) makes no gap. What comes in too fast after a pause is dropped: it has to stay live."""
    AHEAD = 400                                 # ms held

    def __init__(self):
        self.volume, self.parts, self.rate, self.proc = 0.7, queue.Queue(40), 0, None

    def play(self, m):
        rate, data = number(m.get("rate"), 8000, 192000), base64.b64decode(m["data"])
        if rate is None or len(data) % 2:
            return
        if self.parts.full():
            try:
                self.parts.get_nowait()
            except queue.Empty:
                pass
        self.parts.put((int(rate), data))
        if self.proc is None:
            self.proc = threading.Thread(target=self.run, args=(self.parts,), daemon=True)
            self.proc.start()

    def player(self, rate):
        """A program of its own: it goes on by itself while this one is busy."""
        out = subprocess.Popen(["pacat", "--playback", "--raw", "--format=s16le", "--channels=1", f"--rate={rate}", f"--latency-msec={self.AHEAD}", "--client-name=Dashboard"],
                               stdin=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        try:
            fcntl.fcntl(out.stdin, fcntl.F_SETPIPE_SZ, max(4096, rate // 4))     # an eighth of a second more at the most: a longer pipe would only make it late
        except OSError:
            pass
        return out

    def run(self, parts):
        out, rate = None, 0
        while (part := parts.get()) is not None:
            try:
                if part[0] != rate or out is None:
                    self.shut(out)
                    rate = part[0]
                    out = self.player(rate)
                out.stdin.write((np.frombuffer(part[1], "<i2") * self.volume).astype("<i2").tobytes())
            except OSError:
                self.shut(out)
                out = None
        self.shut(out)

    @staticmethod
    def shut(out):
        """At once: what is still held isn't played to the end."""
        if out:
            out.kill()
            out.wait()
            out.stdin.close()

    def end(self):
        if self.proc:
            self.proc, old, self.parts = None, self.parts, queue.Queue(40)
            with old.mutex:                     # what waits isn't played any more
                old.queue.clear()
            old.put(None)


def no_sound(seconds):
    """What the page says when it listens and nothing comes: otherwise a line that stands still sounds like an empty band."""
    return "" if seconds < 2 else f"No sound for {seconds:.0f} s" if seconds < 60 else f"No sound for {seconds // 60:.0f} min"


def sends_elsewhere(state):
    """What the key says while the radio would send on another frequency than the one shown: split, or a repeater's shift."""
    hz = state.get("sends_on")
    return f"Sends on {hz / 1e6:.4f} MHz" if hz and hz != state.get("hz") else ""


class HoldKey(Gtk.Box):
    """Sends while a finger is on it. It says so four times a second out of the drawing loop: a screen that stands still ends the sending by itself."""

    def __init__(self, app, radio):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, css_classes=["hold-key"], valign=Gtk.Align.CENTER, width_request=250, vexpand=False)
        self.app, self.radio, self.press, self.beat, self.said, self.told = app, radio, None, 0, 0, ""
        self.word, self.why = L("Hold to talk", "word", wrap=False, xalign=0.5, vexpand=True, valign=Gtk.Align.END), L("", "sm", wrap=False, xalign=0.5, vexpand=True, valign=Gtk.Align.START)
        self.append(self.word)
        self.append(self.why)
        g = self.finger = Gtk.GestureDrag()
        g.connect("begin", lambda *_: self.down())
        g.connect("end", lambda *_: self.up())
        g.connect("cancel", lambda *_: self.up())
        self.add_controller(g)
        self.connect("unmap", lambda *_: self.up())
        let_go_with_window(self, self.up)
        self.show_state()

    def down(self):
        if self.press is not None:
            return
        self.press = self.app.conn.hold(self.radio, lambda ok, why: GLib.idle_add(self.answered, ok, why))
        if self.press is None:
            self.say("Another key is being held")
            return
        self.said = connectors.now()
        self.beat = self.add_tick_callback(self.still)
        self.show_state()

    def still(self, *_):
        t = connectors.now()
        if t - self.said >= connectors.REPEAT_MS / 1000:
            self.said = t
            if not self.radio.still(self.press):
                self.beat = 0
                return False
        return True

    def up(self):
        if self.beat:
            self.remove_tick_callback(self.beat)
        n, self.press, self.beat = self.press, None, 0
        if n is not None:
            self.radio.release(n)
        self.say("")
        self.show_state()

    def answered(self, ok, why):
        if not ok:
            self.say(why or "The radio refused")
        return False

    def ended(self):
        """The sending ended while the finger is still there."""
        if self.press is not None:
            self.say("Sending stopped. Let go and press again.")

    def say(self, text):
        self.told = text
        text = text or sends_elsewhere(self.radio.state)
        self.why.set_text(text)
        self.why.set_visible(bool(text))
        self.word.set_valign(Gtk.Align.END if text else Gtk.Align.CENTER)

    def show_state(self):
        mine = self.radio.sending and self.press is not None
        self.word.set_text("Sending" if mine else "Hold to talk")
        self.say(self.told)
        (self.add_css_class if mine else self.remove_css_class)("on")


class RadioPage(Gtk.Stack):
    """key: its number in the list of connected radios."""

    def __init__(self, app, key, radio):
        super().__init__(vexpand=True, hexpand=True)
        self.app, self.key, self.radio, self.shape, self.timer = app, key, radio, None, 0
        self.falls = self.head = self.meter = self.hold_key = self.heard_list = self.freqs = self.supply = self.sheet = None
        self.now, self.setters, self.mode_pick = {}, {}, None                  # now: the newest message of each stream
        self.listening, self.filling = False, False
        self.sound_at = 0                       # when sound came last, or was asked for
        self.name, self.why = L("", "big-word", wrap=False), L("", "body")
        self.notes = L("", "sm", selectable=False)
        self.again = button("Try again", radio.try_again, "key main")
        self.add_named(vbox(self.name, self.why, hbox(self.again, button("Settings of this radio", lambda: app.cx_open(key), "key"), spacing=8), self.notes, spacing=14,
                            margin_start=20, margin_end=20, margin_top=24), "wait")
        self.connect("map", lambda *_: self.shown(True))
        self.connect("unmap", lambda *_: self.shown(False))
        self.fill()

    # ------------------------------------------------------------------ what it shows
    def fill(self):
        """After every change of what the radio is, or of how its connector is doing."""
        r = self.radio
        if r.status == "running" and r.about.get("name"):
            shape = (sorted(r.can), r.about["modes"], [dict(c) for c in r.about["controls"]], r.about["hears"])
            if shape != self.shape:
                self.shape = shape
                old = self.get_child_by_name("page")
                if old:
                    self.remove(old)
                self.add_named(self.build(), "page")
                if self.get_mapped():
                    self.ask_streams(True)
            self.set_visible_child_name("page")
            self.show_state()
            return
        self.name.set_text(r.about.get("name") or r.found.name)
        self.why.set_text(r.about.get("why") or r.why or {"starting": "Starting. This takes a moment.", "off": "It is switched off."}.get(r.status, "Waiting for the radio."))
        self.again.set_visible(r.status in ("waiting", "ended", "given up", "off"))
        self.notes.set_text("\n".join(list(r.notes)[-6:]) if r.status in ("waiting", "given up") else "")
        self.set_visible_child_name("wait")

    def build(self):
        r, can = self.radio, self.radio.can
        self.falls = self.meter = self.hold_key = self.heard_list = self.freqs = self.mode_pick = self.sheet = None
        self.setters, self.now = {}, {}
        # on top: the frequency, how strong it is, what the radio is fed with
        self.entry = Gtk.Entry()
        self.head = Head(self.entry, "Tune", self.tune, lambda: self.radio.about.get("hears"))
        self.head.press.set_can_target("tune" in can)
        self.said, self.supply = L("", "sm", wrap=False, ellipsize=3, xalign=1), L("", "num s", wrap=False, xalign=1)
        top = Flow(self.head, Gtk.Box(hexpand=True), spacing=14, cls="console-head")
        if "meter" in can:
            self.meter, self.meter_name, self.meter_says = Meter(), L("Signal", "lb", wrap=False), L("", "num s", wrap=False, xalign=1, hexpand=True)
            top.append(vbox(hbox(self.meter_name, self.meter_says), self.meter, spacing=6, width_request=300, valign=Gtk.Align.CENTER))
        top.append(vbox(self.supply, self.said, spacing=2, width_request=200, valign=Gtk.Align.CENTER))
        # the largest part of the page, and what stands beside it
        parts = {}
        if "spectrum" in can:
            self.falls = Stream(self.app)
            if "tune" in can:
                self.falls.on_tune = self.tune
            if r.about["controls"] and not upright.phone:       # on a phone the picture is too low for it: they stand among the lists
                self.sheet, settings = Sheet(self.falls), self.controls()
            parts["falls"] = (None, self.sheet or self.falls)
        if "tune" in can:
            parts["freqs"] = ("Frequencies", self.freq_list())
        if r.about["controls"] and not self.sheet:
            parts["set"] = ("Settings", self.controls())
        if "heard" in can:
            self.heard_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
            parts["heard"] = ("Heard", fitted(self.heard_list))
        names = list(parts)
        middle, thumb, lists = hbox(spacing=0, vexpand=True), vbox(), vbox()        # on a phone: spectrum, keys, the held key, and the lists where the page is pushed up
        if names:
            middle.append(parts[names[0]][1])
            parts[names[0]][1].set_hexpand(True)
            widths(parts[names[0]][1], -1, -1, 150 if upright.phone else -1)
        if len(names) > 1:
            stack = Gtk.Stack(vexpand=True)
            for n in names[1:]:
                stack.add_named(parts[n][1], n)
            beside = vbox(stack, spacing=0, cls="beside", hexpand=False)
            if len(names) > 2:
                pick = toggle_group([(n, parts[n][0]) for n in names[1:]], names[1], lambda n: n and stack.set_visible_child_name(n))
                pick.set_hexpand(True)
                beside.prepend(hbox(pick, cls="beside-pick"))
            upright.moves(beside, middle, lists, ((400, -1), (-1, 340)))
        # along the bottom: how it receives, what is heard here, and the held key under the right thumb
        low = Flow(spacing=12, cls="console-keys", vexpand=False)
        modes = r.about["modes"] if "tune" in can else []
        if len(modes) > 1:
            if len(modes) <= 7:
                self.mode_pick = toggle_group([(m, m) for m in modes], None, lambda m: m and self.set_mode(m))
            else:
                self.mode_pick = dropdown(modes, 0, lambda i: self.set_mode(modes[i]))
            self.mode_pick.set_valign(Gtk.Align.CENTER)
            low.append(self.mode_pick)
        if "sound" in can:
            self.play = button("Listen here", self.listen, "key", "volume_up")
            self.play.set_valign(Gtk.Align.CENTER)
            vol = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
            vol.set_value(self.app.cx_sound.volume * 100)
            vol.connect("value-changed", lambda s: setattr(self.app.cx_sound, "volume", s.get_value() / 100))
            v = widths(slider("Volume", vol), 200, 170)
            v.set_hexpand(False)
            low.append(self.play)
            low.append(v)
        if self.sheet:
            b = button("Settings", None, "key", "tune")
            b.connect("clicked", lambda b: self.sheet.show("Settings", settings, b))
            b.set_valign(Gtk.Align.CENTER)
            low.append(b)
        low.append(Gtk.Box(hexpand=True))
        if "send" in can and not (r.found.page and web()):          # with a page of its own, that is where one talks: this one is for listening
            self.hold_key = HoldKey(self.app, r)
            upright.moves(self.hold_key, low, thumb)
        page = vbox(top, middle, spacing=0)
        if len(modes) > 1 or can & {"sound", "send"} or self.sheet:
            page.append(low)
        page.append(thumb)
        page.append(lists)
        self.fill_heard()
        return page

    def show_state(self):
        r, s = self.radio, self.radio.state
        if not s or not self.shape:
            return
        self.filling = True
        text = mhz_text(s["hz"]) if s["hz"] is not None else ""
        if self.entry.get_text() != text:
            self.entry.set_text(text)
        if self.mode_pick and s["mode"] in r.about["modes"]:
            if isinstance(self.mode_pick, Gtk.DropDown):
                self.mode_pick.set_selected(r.about["modes"].index(s["mode"]))
            else:
                self.mode_pick.set_active_name(s["mode"])
        for k, set_ in self.setters.items():
            if k in s["controls"]:
                set_(s["controls"][k])
        self.filling = False
        if self.falls and self.falls.tuned != s["hz"]:
            self.falls.tuned = s["hz"]
            self.falls.queue_draw()
        self.say()
        if self.freqs:
            for row in self.freqs.rows:
                (row.add_css_class if row.hz == s["hz"] else row.remove_css_class)("on")
        if self.hold_key:
            self.hold_key.show_state()

    def say(self):
        """The line at the top right: who sends, that no sound comes, or the mode where it stands nowhere else."""
        r, s = self.radio, self.radio.state
        if r.sending:                           # it hears nothing meanwhile
            self.sound_at = connectors.now()
        visit = self.app.vs_words(self.key)
        text = ((f"Sending, by {s['by']}" if s["by"] else "Sending") if r.sending else visit or self.listening and no_sound(connectors.now() - self.sound_at)
                or ("" if self.mode_pick else s["mode"]))
        if self.said.get_text() != text:
            self.said.set_text(text)

    # ------------------------------------------------------------------ what a finger does
    def tune(self, hz, mode=None):
        if not hz:
            return
        self.radio.tune(int(hz), mode, self.answer)

    def set_mode(self, mode):
        hz = self.radio.state.get("hz")
        if hz and not self.filling and mode != self.radio.state.get("mode"):
            self.radio.tune(hz, mode, self.answer)

    def answer(self, ok, why):
        """In the connector's thread. A refusal is shown as it is, and the page goes back to what the radio says."""
        if not ok:
            GLib.idle_add(lambda: self.app.toast(why) and False)
        GLib.idle_add(lambda: self.show_state() and False)

    def listen(self):
        self.listening, self.sound_at = not self.listening, connectors.now()
        (self.play.add_css_class if self.listening else self.play.remove_css_class)("main")
        self.play.get_child().get_last_child().set_text("Stop" if self.listening else "Listen here")
        self.radio.want("sound", ["sound"] if self.listening else [])
        if not self.listening:
            self.app.cx_sound.end()
        self.show_state()

    # ------------------------------------------------------------------ its parts
    def freq_list(self):
        """The banks of the first page; a touch tunes the radio, mode and all. Without those it can't hear."""
        self.freqs = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.freqs.rows = []
        names = self.app.banks.names()
        say = self.freqs.say = L("", "sm", wrap=False, ellipsize=3, margin_start=14, margin_top=4, margin_bottom=4)
        pick = dropdown(names or ["No banks"], names.index(self.app.bank_sel) if self.app.bank_sel in names else 0, lambda i: self.fill_freqs(names[i]) if names else None)
        pick.set_hexpand(True)
        self.freqs.connect("row-activated", lambda _l, row: self.tune(row.hz, row.mode))
        if names:
            self.fill_freqs(names[pick.get_selected()])
        return vbox(hbox(pick, spacing=0, cls="bank-head"), fitted(self.freqs), say, spacing=0)

    def fill_freqs(self, bank):
        clear(self.freqs)
        self.freqs.rows, deaf, marks = [], 0, []
        hears = self.radio.about["hears"]
        for m in (self.app.banks.get(bank) or {}).get("memories", []):
            if hears and not any(lo <= m["hz"] <= hi for lo, hi in hears):
                deaf += 1
                continue
            no, _service, short = channel(m["name"])
            e = known(m["hz"])
            marks.append((m["hz"], short or mark_word(m)))
            line = hbox(L(short, "num", wrap=False, width_request=54), L(mhz_text(m["hz"]), "num", wrap=False, xalign=1, width_request=84),
                        L(use(m.get("notes") or (e[5] if no and e else m["name"])), "sm", wrap=False, ellipsize=3, hexpand=True), spacing=10)
            row = Gtk.ListBoxRow(child=line, css_classes=["mem"])
            row.hz, row.mode = m["hz"], mode_for(m.get("mode"), self.radio.about["modes"])
            self.freqs.append(row)
            self.freqs.rows.append(row)
        self.freqs.say.set_text(f"{len(marks)} memories" + (f", {deaf} more that this radio can't hear" if deaf else ""))
        if self.falls:
            self.falls.marks = marks
            self.falls.front = None

    def controls(self):
        """Each control as it was described: a slider, a switch or a choice."""
        box = vbox(spacing=8, margin_start=16, margin_end=16, margin_top=6, margin_bottom=6)
        for c in self.radio.about["controls"]:
            make = {"number": self.number_control, "switch": self.switch_control, "choice": self.choice_control}[c["kind"]]
            w = make(c, c["id"], words(c.get("name"), 30) or words(c["id"], 30))
            if w:
                box.append(w)
        return fitted(box)

    def send_control(self, cid, value):
        if not self.filling:
            self.radio.ask("set", self.answer, control=cid, value=value)

    def number_control(self, c, cid, name):
        low, high, step = number(c.get("low")), number(c.get("high")), number(c.get("step"), 1e-9) or 1
        if low is None or high is None or low >= high:
            return None
        s = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, low, high, step)
        s.set_round_digits(max(0, min(4, len(f"{step:.4f}".rstrip("0").split(".")[1]))))
        unit = words(c.get("unit"), 8)
        s.words = lambda v: f"{v:g}" + (f" {unit}" if unit else "")
        s.touched, s.due = 0.0, 0

        def go():
            s.due = 0
            self.send_control(cid, s.get_value())
            return False

        def moved(_s):
            if not self.filling:                # the radio is told a few times a second while the finger moves
                s.touched = time.monotonic()
                s.due = s.due or GLib.timeout_add(150, go)
        s.connect("value-changed", moved)

        def shown(v):
            if number(v) is not None and time.monotonic() - s.touched > 1 and s.get_value() != v:
                s.set_value(v)
        self.setters[cid] = shown
        return slider(name, s)

    def switch_control(self, _c, cid, name):
        sw = Gtk.Switch(valign=Gtk.Align.CENTER)
        sw.connect("notify::active", lambda w, _p: self.send_control(cid, w.get_active()))
        self.setters[cid] = lambda v: sw.set_active(v is True)
        return hbox(L(name, "body", wrap=False, hexpand=True, ellipsize=3), sw, spacing=8)

    def choice_control(self, c, cid, name):
        choices = [x for x in c.get("choices") or [] if words(x, 24)][:60]
        if not choices:
            return None
        if len(choices) <= 4 and sum(map(len, choices)) <= 26:
            w = toggle_group([(x, x) for x in choices], None, lambda x: x and self.send_control(cid, x))
            self.setters[cid] = lambda v: v in choices and w.set_active_name(v)
        else:
            w = dropdown(choices, 0, lambda i: self.send_control(cid, choices[i]))
            self.setters[cid] = lambda v: v in choices and w.set_selected(choices.index(v))
        return vbox(L(name, "lb", wrap=False), w, spacing=4)

    def fill_heard(self):
        if not self.heard_list:
            return
        clear(self.heard_list)
        for m in list(self.app.cx_heard.get(self.key, ()))[:40]:
            who, text = heard_words(m)
            line = hbox(L(time.strftime("%H:%M", time.localtime(m["at"])), "num s", wrap=False, width_request=48), L(words(m.get("by"), 8), "sm", wrap=False, width_request=48),
                        L(who, "num s", wrap=False), L(text, "sm", wrap=False, ellipsize=3, hexpand=True), spacing=10)
            self.heard_list.append(Gtk.ListBoxRow(child=line, activatable=False, css_classes=["mem"]))
        if not self.heard_list.get_first_child():
            self.heard_list.append(Gtk.ListBoxRow(activatable=False, child=L("Nothing was heard yet.", "sm", margin_start=8, margin_top=10)))

    # ------------------------------------------------------------------ while it is seen
    def shown(self, on):
        self.ask_streams(on)
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(WATER[self.water][1], steady(self.tick)) if on else 0

    def ask_streams(self, on):
        self.water = self.app.cx_water()        # tick() asks again when that changes: another choice in the settings, or the charger came or went
        width = max(400, min(1280, self.falls.get_width() or 860)) if self.falls else 0
        if self.falls and (native := self.falls.get_native()):          # a point for every pixel of the screen: with fewer it looks out of focus
            width = min(2000, round(width * native.get_surface().get_scale()))
        self.radio.want("page", ["meter", "supply", {"stream": "spectrum", "points": width, "per_second": WATER[self.water][0]}] if on else [])

    def tick(self):
        if self.app.cx_water() != self.water:
            self.shown(True)
            return False
        if self.falls and self.falls.fresh:
            self.falls.fresh = False
            self.falls.moved()
        m = self.now.pop("meter", None)
        if m and self.meter:
            sends = self.radio.sending
            blocks, text = (None, power_words(m)) if sends else strength(m, self.radio.state.get("hz"))
            self.meter_name.set_text("Power" if sends else "Signal")
            self.meter_says.set_text(text)
            self.meter.show(None if blocks is None else blocks * 2 - 60)
        m = self.now.pop("supply", None)
        if m and self.supply:
            self.supply.set_text(supply_words(m))
        if self.listening and self.radio.state:
            self.say()
        return True


class Connected:
    """The radios of connectors, for the whole app."""
    cx_lent = cx_given = -1e9                   # when another's position was used, and when ours was given to a radio
    cx_now = None                               # whose position counted last

    @functools.cached_property
    def cx_from(self):
        return posfrom.Chooser(self.state.get("position_from", "auto"))

    cx_log_lock = threading.Lock()

    @functools.cached_property
    def cx_logs(self):
        return {}                               # the radio's number -> what its program was told of the log (loglist.py)

    @functools.cached_property
    def cx_timed(self):
        return {}                               # the radio's number -> (its program, when it was told the time)

    @functools.cached_property
    def cx_far(self):
        return {}                               # "phone", "radio" -> the km it is away from ours, once that has lasted

    def cx_water(self):
        """How fine the waterfalls are: the person's choice, or by itself, smooth on battery and finest on outside power. Long trip mode saves here too.
        (Measured while it gave directions, 28 December 2026: calm 18 % of a core, smooth 24 %, finest 33 %; positions and voice came in time with each.)"""
        how = self.state.get("waterfall")
        return "calm" if self.saver else how if how in WATER else "smooth" if self.on_battery else "fine"

    def cx_begin(self, folders=None):
        """Once the pages are there. Starts those that the person connected."""
        self.cx_sound, self.cx_heard, self.cx_pages, self.cx_own, self.cx_tabs, self.cx_due = RadioSound(), {}, {}, {}, {}, set()
        self.conn = connectors.Connectors(self.settings, self.cx_tell, folders, units=units.words())
        self.cx_guard, self.cx_awake = SleepGuard(self.conn.quiet), Awake()
        self.vs_begin()
        self.win.connect("close-request", lambda _w: self.cx_asks_busy(self.quit, "Close the dashboard"))
        self.cx_watch_touch(self.win)
        self.win.connect("notify::visible-dialog", lambda w, _p: self.cx_watch_touch(w.get_visible_dialog()))
        self.nav_btns["sdr"].connect("clicked", self.cx_radio_tab)
        self.cx_ask = []
        if not self.testing or folders:
            self.cx_start()

    def cx_start(self):
        self.cx_ask = [k for k, _f in self.conn.start()]
        self.cx_fill()
        self.cx_lists()

    # ------------------------------------------------------------------ the same as any other radio: who does what, and every list of frequencies
    def cx_radio(self, r):
        """The running radio "cx1", if it is there and can be tuned."""
        x = self.conn.radios.get(int(r[2:]))
        return x if x and x.status == "running" and x.about.get("name") and "tune" in x.can else None

    def cx_ranges(self, r):
        x = self.cx_radio(r)
        return [(lo / 1e6, hi / 1e6) for lo, hi in x.about["hears"]] or None if x else None

    def cx_there(self):
        here = {r: x for r in radios.connected if (x := self.cx_radio(r))}
        radios.silent.clear()
        radios.silent.update(r for r, x in here.items() if "sound" not in x.can)
        return {r: radios.reach(self.settings, r, self.cx_ranges(r)) for r in here}

    def cx_lists(self):
        """After a radio came to the list or left it, or said its name: "Antennas" and "Who does what" are made anew."""
        for k, r in self.conn.radios.items():
            e, name = self.conn.entry(k), r.about.get("name")
            is_flat = "flat" in r.can and "sound" in r.can
            if name and (e.get("name"), e.get("sends"), e.get("flat", False)) != (name, "send" in r.can, is_flat):
                e.update(name=name, sends="send" in r.can, flat=is_flat)              # kept, so its place in the lists stays while it is away
                self.save_settings()
        now = {f"cx{e['key']}": (e.get("name") or e["folder"], e.get("sends", False), e.get("flat", False)) for e in self.conn.kept()}
        if now == getattr(self, "cx_listed", None):
            return
        self.cx_listed = now
        radios.connected.clear()
        radios.connected.update({r: n for r, (n, _s, _f) in now.items()})
        radios.senders.clear()
        radios.senders.update(r for r, (_n, s, _f) in now.items() if s)
        radios.flat.clear()
        radios.flat.update(r for r, (_n, _s, f) in now.items() if f)
        clear(self.ra_have_box)
        self.ra_have_box.append(self.ra_have())
        new = self.radio_choices()
        clear(self.radio_box)
        for w in kids(new):
            new.remove(w)
            self.radio_box.append(w)
        self.show_radio_choices(self.radios_there())
        self.ra_fill()

    def cx_tune(self, r, hz, mode):
        """Tunes the radio "cx1". What it refuses is shown in its own words."""
        x = self.cx_radio(r)
        if not x:
            self.toast(f"{radios.The(r)} isn't connected.")
            return
        theirs = mode_for(mode, x.about["modes"])

        def answer(ok, why):
            seen = self.stack.get_visible_child_name() == "sdr" and self.cm_radio_stack.get_visible_child_name() == r[2:]
            if not ok or not seen:              # its own page shows it anyway
                self.toast(why or f"{radios.The(r)} is on {hz / 1e6:.4f} MHz" + (f", {theirs}." if theirs else "."))
            return False
        x.tune(int(hz), theirs, lambda ok, why: GLib.idle_add(answer, ok, why))

    def cx_listen(self, r, hz, mode, name=None):
        """A channel on this radio: it is tuned, and heard on the radio itself."""
        if self.ls_on:                          # a receiver was playing something else
            self.ls_on = False
            self.run_sdr(["off"])
        self.ls_cur = None
        self.ls_lbl.set_text(f"{radios.The(r)} plays it. You hear it on the radio itself.")
        self.cx_tune(r, hz, mode)
        if self.stack.get_visible_child_name() == "sdr":
            self.cx_show(r[2:], keep=False)

    def do_shutdown(self):
        """The radios first: nothing may go on sending."""
        if hasattr(self, "conn"):
            if self.vhf_feed:                   # the radio goes back to where it was
                self.vhf_feed.stop()
                self.vhf_feed.thread.join(1)
            elif self.vs_trip:
                steady(self.vs_end_now)()
            steady(self.cx_sound.end)()
            steady(self.conn.end)()
        super().do_shutdown()

    def set_unit(self, what, k):
        super().set_unit(what, k)
        self.conn.behave(units=units.words())
        for p, _b in self.cx_own.values():
            p.dress()

    # ------------------------------------------------------------------ what connectors say, in their threads
    def cx_tell(self, what, radio, m):
        page = next((p for p in list(self.cx_pages.values()) if p.radio is radio), None)
        if what == "spectrum":
            if page and page.falls:
                page.falls.add(m)
        elif what == "sound":
            if self.flat_feed and self.flat_feed.radio is radio:
                self.flat_feed.put(m)
            if self.co_feed and self.co_feed.radio is radio:
                self.co_feed.put(m)
            if self.vhf_feed and self.vhf_feed.radio is radio:
                self.vhf_feed.put(m)
            if page and page.listening:
                page.sound_at = connectors.now()
                if not self.testing:
                    self.cx_sound.play(m)
        elif what == "busy":
            GLib.idle_add(self.cx_busy)
        elif what in ("meter", "supply"):
            if page:
                page.now[what] = m
        elif what == "heard":
            d = heard.clean(m, time.time())
            if page and d:
                if heard_words(m) or d["what"] == "distress":
                    self.cx_heard.setdefault(page.key, collections.deque(maxlen=200)).appendleft({**m, "at": d["at"]})
                    GLib.idle_add(lambda: page.fill_heard() and False)
                self.cx_place(d, radio.about.get("name") or radio.found.name)
        elif what == "position":
            p = heard.place(m, time.time())
            if p:
                GLib.idle_add(self.cx_position, p)
        elif what == "ended":
            GLib.idle_add(self.cx_ended, radio, m)
        elif what == "page":
            GLib.idle_add(self.cx_to_page, radio, m.get("data"))
        elif what == "note":
            GLib.idle_add(lambda: self.toast(m["text"]) and False)
        elif what in ("radio", "status", "state") and (radio, what == "state") not in self.cx_due:       # many in a row are shown once
            self.cx_due.add((radio, what == "state"))
            GLib.idle_add(self.cx_changed, radio, what == "state")

    def cx_place(self, d, radio):
        """What was heard goes where it belongs. In the connector's thread."""
        if heard.is_distress(d):
            GLib.idle_add(self.cx_distress, d, radio)
        elif d["nmea"]:
            for line in d["nmea"]:
                try:
                    self.ships.nmea(line.strip(), radio, d["at"])
                except (ValueError, IndexError, KeyError):              # garbled on the air
                    pass
        elif d["what"] == "ship":
            s = heard.ship(d, radio)
            if s:
                self.ships.upd(s[0], **s[1])
        elif d["what"] == "aircraft":
            a = heard.aircraft(d, radio)
            if a and a[1]["ts"] >= self.aircraft.planes.get(a[0], {}).get("ts", 0):
                self.aircraft.planes[a[0]] = a[1]
                self.feed_updated()
        elif d["what"] in ("station", "object"):
            st = heard.station(d) if d["by"].upper() == "APRS" or d["what"] == "object" else None
            sp = heard.spot(d) if not st and d["by"].upper() != "APRS" else None
            if st:
                self.aprs.put(st, "RF")
            elif sp:
                self.db.add(sp[0], sp[1], None, d["hz"], d["by"], radio, d["text"], d["at"])

    # ------------------------------------------------------------------ positions, both ways, each only when it was switched on
    def cx_position(self, p, phone=False):
        """From a radio's own GPS, or the phone's. Whose counts is chosen on the GPS page; by itself the others stand in while this device's own has had no good position for five seconds."""
        now, who = time.monotonic(), "phone" if phone else "radio"
        self.cx_from.heard(who, p["lat"], p["lon"], p.get("eph") or 15, now)
        self.cx_tell_anchor()
        far = None if self.sim else self.cx_from.far(who, km_apart, now)
        if far and not self.cx_far.get(who):
            self.toast(f"The {who}'s position is {units.far(far * 1000)} away from this device's. One of them is wrong, or the {who} is somewhere else.")
        self.cx_far[who] = far
        if not self.sim and self.cx_from.who(now) == who:
            self.cx_lent = now
            self.cx_counts(who)
            super().on_gps(p)
            self.fix = f"from {p['device']}"
        return False

    def cx_counts(self, who):
        """Says it when the chosen one falls silent, and when it is back."""
        was, self.cx_now, how = self.cx_now, who, self.cx_from.how
        if was and was != who and how not in ("auto", "device") and how in (was, who):
            name = posfrom.NAMES[how]
            self.toast(f"{name.capitalize()} is back: its position counts again." if who == how else f"Nothing more from {name}. The position of {posfrom.NAMES[who]} counts for now.")

    def cx_choose_from(self, how):
        self.cx_from.how, self.cx_now = how, None
        self.set_state("position_from", how)

    def anchor_place(self):
        """Where the anchor lies, and whose GPS says so: this device's own if it has a position, whoever else was chosen for the map."""
        now = time.monotonic()
        if own := self.cx_from.place("device", now):
            return (*own, "device")
        return (*self.me, self.cx_now if now - self.cx_lent < 5 and self.cx_now else "device")

    def cx_tell_anchor(self):
        """The anchor watch is a program of its own: it is told what the phone and the radio say, and decides itself whether to believe it."""
        if self.nav.anchor and not self.testing:
            try:
                anchor_watch.write(anchor_watch.OTHERS, json.dumps({w: v for w, v in self.cx_from.seen.items() if w != "device"}))
            except OSError:
                pass

    def on_gps(self, m):
        now = time.monotonic()
        if not m.get("sim"):
            if m["class"] == "TPV" and m.get("mode", 0) >= 2 and "lat" in m and "lon" in m:
                if now - self.cx_given > 10 and (m.get("eph") or 0) < 100:
                    self.cx_given = now
                    self.cx_give(m)
                if (m.get("eph") or 0) <= gpstrust.ROUGH:
                    self.cx_from.heard("device", m["lat"], m["lon"], m.get("eph") or 15, now)
                    if self.cx_from.who(now) != "device":
                        return False            # another one was chosen, and it is there
                    self.cx_lent = -1e9
                    self.cx_counts("device")
                elif now - self.cx_lent < 5:
                    return False                # ours is only a rough guess, and a better one stands in
            elif m["class"] != "SKY" and now - self.cx_lent < 5:
                return False                    # another's position stands in: this isn't "no position"
        return super().on_gps(m)

    def cx_give(self, m):
        for k, r in self.conn.radios.items() if hasattr(self, "conn") else ():
            if r.status == "running" and "takes-position" in r.can and self.conn.entry(k).get("gives"):
                r.put({"type": "position", "lat": m["lat"], "lon": m["lon"], "at": time.time(), "accuracy_m": m.get("eph") or 15, "origin": heard.OURS})

    def cx_rest(self):
        """While the screen is off a radio needn't send its waterfall and meters."""
        radios = [r for r in self.conn.radios.values() if r.status == "running"]
        off = bool(radios) and screen.dark()
        for r in radios:
            if r.resting != off:
                r.rest(off)
        return True

    def cx_tell_time(self):
        """The right time for the radios that want it: when they connect and once an hour, and only while this clock is known to follow the internet."""
        now = time.monotonic()
        for k, r in self.conn.radios.items() if hasattr(self, "conn") and self.surround.get("clock_ok") else ():
            if r.status == "running" and "takes-time" in r.can and self.conn.entry(k).get("clock") and now - self.cx_timed.get(k, (None, -1e9))[1] > 3600 * (self.cx_timed.get(k, (None,))[0] is r.proc):
                self.cx_timed[k] = (r.proc, now)
                r.put({"type": "time", "at": time.time(), "accuracy_s": 0.1, "origin": heard.OURS})
        return True

    def on_log_change(self):
        self.cx_tell_log()
        return super().on_log_change()

    def cx_tell_log(self):
        """The marks beside the call signs on a radio's own page: it gets the stations of the log, and only where the owner switched it on."""
        some = [(k, r) for k, r in self.conn.radios.items() if r.status == "running" and "takes-log" in r.can] if hasattr(self, "conn") else []
        if not some:
            return

        def work():
            with self.cx_log_lock:
                marks = None
                for k, r in some:
                    on = bool((self.conn.entry(k) or {}).get("log"))
                    marks = self.logbook.marks() if on and marks is None else marks
                    for m in self.cx_logs.setdefault(k, loglist.Teller()).update(r.proc, on, marks, connectors.LONGEST):
                        r.put(m)
        threading.Thread(target=work, daemon=True).start()

    def cx_ask_position(self, key):
        r, e = self.conn.radios.get(key), self.conn.entry(key)
        if r and e:
            r.want("position", ["position"] if e.get("lends") else [])

    def cx_place_switch(self, e, what, word):
        sw = Gtk.Switch(active=bool(e.get(what)), valign=Gtk.Align.CENTER)

        def turned(w, _p):
            e[what] = w.get_active()
            self.save_settings()
            self.cx_ask_position(e["key"])
            self.cx_tell_log()
        sw.connect("notify::active", turned)
        return hbox(L(word, "body", hexpand=True, max_width_chars=18), sw, spacing=12)

    # ------------------------------------------------------------------ a distress call
    def cx_distress_band(self):
        """Red, under the strip on every page, until OK."""
        self.cx_calls, self.cx_sos_rings = heard.Distress(), 0
        self.cx_sos_text = L("", "title", wrap=False, ellipsize=3, hexpand=True)
        self.cx_sos_map = button("Show on the map", self.cx_sos_show, "")
        self.cx_sos = hbox(Gtk.Image(icon_name=sym("warning"), pixel_size=30, margin_start=20), self.cx_sos_text, hbox(self.cx_sos_map, button("OK", self.cx_sos_ok, "ok"), spacing=0), spacing=14, cls="warning loud")
        self.cx_sos.set_visible(False)
        self.cx_sos.connect("notify::visible", lambda *_: self.place_bands())
        return self.cx_sos

    def lay_out(self):
        root = super().lay_out()
        self.cm_bands.append(self.cx_distress_band())
        GLib.timeout_add_seconds(60, steady(self.cx_tell_time))
        if not self.testing:
            GLib.timeout_add_seconds(3, steady(self.cx_rest))
        return root

    def place_bands(self):
        super().place_bands()
        if hasattr(self, "cx_sos") and self.cx_sos.get_visible():
            self.cm_work.set_margin_top(self.cm_work.get_margin_top() + 64)

    def cx_distress(self, d, radio):
        blackbox.note("distress", who=heard.who(d), certain=d["certain"], radio=radio)
        if not self.cx_calls.add(d, time.time()):
            return False
        text, spoken = heard.distress_words(d)
        n = len(self.cx_calls.calls)
        self.cx_sos_text.set_text((f"{n} calls, the last: " if n > 1 else "") + f"{text} · {time.strftime('%H:%M', time.localtime(d['at']))} · {d['by']}")
        self.cx_sos_map.set_visible(d["lat"] is not None)
        self.cx_sos.set_visible(True)
        new = not self.cx_sos_rings
        self.cx_sos_rings = 30                  # every ten seconds, for five minutes at most; the band stays
        if self.testing:
            return False
        if new:
            GLib.timeout_add_seconds(10, steady(self.cx_sos_ring))
        nav.play(nav.ALARM_SOUND, 2)
        nav.notify("Distress call", text, True)
        threading.Thread(target=desk.screen, args=(True,), daemon=True).start()
        self.speaker.say(spoken, urgent=True)
        return False

    def cx_sos_ring(self):
        self.cx_sos_rings = max(0, self.cx_sos_rings - 1)
        if self.cx_sos_rings:
            nav.play(nav.ALARM_SOUND, 1)
        return bool(self.cx_sos_rings)

    def cx_sos_show(self):
        d = self.cx_calls.calls[-1]
        self.go_page("map")
        self.map.set_center(d["lat"], d["lon"], max(self.map.zoom, 10))
        self.select(d["lat"], d["lon"], label=f"Distress: {heard.who(d) or 'sender unknown'}")

    def cx_sos_ok(self):
        self.cx_calls.ok(time.time())
        self.cx_sos_rings = 0
        self.cx_sos.set_visible(False)

    # ------------------------------------------------------------------ and on the screen
    def cx_changed(self, radio, only_state):
        self.cx_due.discard((radio, only_state))
        for p in self.cx_pages.values():
            if p.radio is radio:
                p.show_state() if only_state else p.fill()
        if not only_state and radio.status == "running":
            for p, _b in self.cx_own.values():
                if p.radio is radio and p.get_mapped():         # it was started again while its page is open
                    p.tell(shown=True)
        self.cx_show_stop()
        if not only_state:
            self.cx_tell_log()
            self.cx_guard.needed(any("send" in r.can for r in self.conn.radios.values()))
            self.cx_name_keys()
            self.cx_lists()
            self.ra_fill_connect()
        return False

    cx_busy_tick = 0
    cx_own, cx_tabs = {}, {}               # its own page and tab for each radio that brings one; the tab of each other one that can send
    cx_names, cx_names_pick, cx_following = None, None, False      # the list of receivers at the end of the tabs

    def cx_busy(self):
        """A radio is busy with something that shouldn't be cut off, or isn't any more: no sleep meanwhile, and the list says it. Looked at every second: one that hangs says nothing."""
        if self.conn.busy() and not self.cx_busy_tick:
            self.cx_busy_tick = GLib.timeout_add(1000, steady(self.cx_busy_look))
            self.cx_busy_look()
        return False

    def cx_busy_look(self):
        some = self.conn.busy()
        if not self.testing:
            self.cx_awake.needed(some[0][1]["why"] if some else "")
        self.ra_fill_connect()
        if not some:
            self.cx_busy_tick = 0
        return bool(some)

    def cx_unless_busy(self, then, word, keys=None):
        """Does it, or asks first when a radio (of these) is busy."""
        if not self.cx_asks_busy(then, word, keys):
            then()

    def cx_asks_busy(self, then, word, keys=None):
        """Whoever cuts off a radio that is busy should know what that means. False: none is, and nothing was asked."""
        some = self.conn.busy(keys)
        if not some:
            return False
        r, w = some[0]
        finishes = "" if w["interrupt"] else " It is finished even if you go on now."
        self.sdr_confirm(r.about.get("name") or r.found.name, w["why"] + finishes, word, then)
        return True

    def cx_ended(self, radio, m):
        for p in self.cx_pages.values():
            if p.radio is radio and p.hold_key:
                p.hold_key.show_state()
                if m["held"]:
                    p.hold_key.ended()
        self.cx_show_stop()
        return False

    def cx_fill(self):
        """Pages for the radios that came, none for those that went."""
        for k in [k for k, p in self.cx_pages.items() if self.conn.radios.get(k) is not p.radio]:
            p = self.cx_pages.pop(k)
            if p.listening:
                self.cx_sound.end()
            self.cm_radio_stack.remove(p)
        for k, r in self.conn.radios.items():
            if k not in self.cx_pages:
                p = self.cx_pages[k] = RadioPage(self, k, r)
                self.cm_radio_stack.add_named(p, str(k))
                r.want("list", ["heard"])
                self.cx_ask_position(k)
        self.cx_own_pages()
        self.cx_name_keys()
        self.ra_fill_connect()

    def cx_own_pages(self):
        """A tab for each radio that brings a page of its own. The page is loaded when it is first opened."""
        want = {f"cxown{k}": r for k, r in self.conn.radios.items() if r.found.page}
        for name in [n for n, (p, _b) in self.cx_own.items() if want.get(n) is not p.radio]:
            p, b = self.cx_own.pop(name)
            if self.stack.get_visible_child_name() == name:
                self.go_page("sdr")
            self.stack.remove(p)
            self.cm_tabs.remove(b)
            del self.nav_btns[name], self.cm_tab_of[b], self.cm_section_of[name]
        for name, r in want.items():
            if name not in self.cx_own:
                key = next(k for k, x in self.conn.radios.items() if x is r)
                p = OwnPage(self, r, lambda k=key: SPACE_OFFERED and bool((self.conn.entry(k) or {}).get("space")))
                b = Gtk.ToggleButton(child=L(r.found.page["name"], wrap=False, ellipsize=3, width_chars=6, max_width_chars=16))
                b.connect("clicked", lambda _b, n=name: self.go_page(n))
                self.cx_own[name] = p, b
                self.stack.add_named(p, name)
                self.cm_tabs.insert_child_after(b, self.nav_btns["radios"])
                self.nav_btns[name], self.cm_tab_of[b], self.cm_section_of[name] = b, "receiver", "receiver"

    # ------------------------------------------------------------------ the tabs of what can send: only while it is there
    def cx_alone(self, k):
        """Whether this radio's page in the Radio tab is the place to send with it: it can, and brings no page of its own."""
        r = self.conn.radios.get(k)
        return bool(r) and "send" in r.can and f"cxown{k}" not in self.cx_own

    def cx_radio_tab(self, _b):
        """The tab "Radio" is for listening: not the page of a radio that has a tab of its own."""
        now = self.cm_radio_stack.get_visible_child_name()
        if now != "own" and self.cx_alone(int(now)):
            self.cx_show("own", keep=False)

    def cx_radio_tabs(self):
        """A tab for each radio that can send and brings no page of its own. It opens this program's page for it, under its name."""
        want = {k: r.about.get("name") or r.found.name for k, r in self.conn.radios.items() if self.cx_alone(k)}
        for k in [k for k, (_b, word) in self.cx_tabs.items() if want.get(k) != word]:
            b, _word = self.cx_tabs.pop(k)
            self.cm_tabs.remove(b)
            del self.cm_tab_of[b]
        for k, word in want.items():
            if k not in self.cx_tabs:
                b = Gtk.ToggleButton(child=L(word, wrap=False, ellipsize=3, width_chars=6, max_width_chars=16))
                b.connect("clicked", lambda _b, k=k: (self.cx_show(str(k), keep=False), self.go_page("sdr")))
                self.cx_tabs[k], self.cm_tab_of[b] = (b, word), "receiver"
                self.cm_tabs.insert_child_after(b, self.nav_btns["sats"])

    def cm_tab_now(self, page):
        """The tab of what is seen."""
        if page == "sdr":
            now = self.cm_radio_stack.get_visible_child_name()
            for k, (b, _word) in self.cx_tabs.items():
                if str(k) == now:
                    return b
        return self.nav_btns.get(page)

    def cm_tab_there(self, b, page):
        """What sends has a tab only while it is connected; and the one that is open stays."""
        if b is self.cm_tab_now(page):
            return True
        for name, dev in (("tx", "hackrf"), ("portapack", "portapack")):
            if b is self.nav_btns[name]:
                return dev in self.cm_devs
        mine = [own for _p, own in self.cx_own.values()] + [tab for tab, _word in self.cx_tabs.values()]
        if b in mine and len(mine) > 2:                     # no room for all: the one of the radio that is picked
            now = self.cm_radio_stack.get_visible_child_name()
            return b is self.cx_own.get(f"cxown{now}", (0, 0))[1] or any(str(k) == now and b is tab for k, (tab, _word) in self.cx_tabs.items())
        return True

    def cx_to_page(self, radio, data):
        for p, _b in self.cx_own.values():
            if p.radio is radio:
                p.to_page(data)
        return False

    def theme(self):
        super().theme()
        for p, _b in getattr(self, "cx_own", {}).values():
            p.dress()

    def cx_receivers(self):
        """What the Radio page can listen with: ("own:hackrf", its name) for what is plugged in, ("3", its name) for a connected radio."""
        own = [(f"own:{d}", radios.NAMES[d]) for d in radios.SDR if d in self.cm_devs]
        if len(own) > 1:
            own.insert(0, ("own:auto", "By itself"))
        return (own or [("own:", "No receiver plugged in")]) + [(str(k), r.about.get("name") or r.found.name) for k, r in self.conn.radios.items()]

    def cx_receiver_now(self):
        names = dict(self.cx_receivers())
        now = self.cm_radio_stack.get_visible_child_name()
        if now == "own":
            now = f"own:{radios.choice(self.settings, 'listen')}"
            return now if now in names else next(iter(names))
        return now if now in names else next(iter(names))

    def cx_name_keys(self):
        """The list at the end of the tabs that says with which receiver the Radio page listens."""
        if not hasattr(self, "conn"):
            return
        self.cx_radio_tabs()
        names = self.cx_receivers()
        shown = self.cm_radio_stack.get_visible_child_name()
        if names != self.cx_names:
            radio_names = [n for n, _w in names if not n.startswith("own")]
            if shown not in ("own", *radio_names):
                self.cm_radio_stack.set_visible_child_name("own")
            kept = self.settings.get("radio_shown", radio_names[0] if radio_names else "own")
            came = {n for n, _w in names} - {n for n, _w in self.cx_names or ()}
            self.cx_names = names
            clear(self.cm_radio_names)
            self.cx_names_pick = dropdown([w for _n, w in names], 0, self.cx_picked)
            self.cx_names_pick.set_valign(Gtk.Align.CENTER)
            self.cm_radio_names.append(L("Receiver", "sm", wrap=False, valign=Gtk.Align.CENTER))
            self.cm_radio_names.append(self.cx_names_pick)
            if kept in came and shown == "own" and not self.cx_alone(int(kept)):       # the radio that was listened with last is there again
                self.cx_show(kept, keep=False)
        self.cx_follow()
        self.show_where()

    def cx_follow(self):
        """The list shows what is used, whoever chose it."""
        if self.cx_names_pick:
            self.cx_following = True
            self.cx_names_pick.set_selected([n for n, _w in self.cx_names].index(self.cx_receiver_now()))
            self.cx_following = False

    def cx_picked(self, i):
        """A finger on the list. A receiver of this device plays the channels and shows the spectrum from now on, as in "Who does what"."""
        if self.cx_following or not 0 <= i < len(self.cx_names):
            return
        name = self.cx_names[i][0]
        if not name.startswith("own"):
            self.cx_show(name)
            return
        self.cx_show("own")
        if name[4:]:
            for task in ("listen", "look"):
                self.on_radio_choice(task, name[4:])

    def cx_show(self, name, keep=True):
        if name:
            self.cm_radio_stack.set_visible_child_name(name)
            self.cx_follow()
            self.show_where()
            if keep:
                self.settings["radio_shown"] = name
                self.save_settings()

    def show_where(self):
        super().show_where()
        if hasattr(self, "cm_radio_names"):
            here = self.stack.get_visible_child_name() == "sdr" and self.cx_names_pick is not None
            self.cm_radio_names.set_visible(here)
            self.cm_rx_says.set_visible(not here)

    # ------------------------------------------------------------------ Stop
    def cx_stop_key(self):
        """Over the weather, satellites, battery and Wi-Fi of the strip, only while a radio sends. It works as soon as the finger is down."""
        self.cm_stop_who = L("", "sm", wrap=False, ellipsize=3, xalign=0.5)
        b = self.cm_stop = Gtk.Button(child=vbox(L("Stop", "word", wrap=False, xalign=0.5), self.cm_stop_who, spacing=0, valign=Gtk.Align.CENTER), css_classes=["strip-stop"], visible=False)
        g = Gtk.GestureClick(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        g.connect("pressed", lambda *_: self.stop_sending())
        b.add_controller(g)
        b.connect("clicked", lambda *_: self.stop_sending())
        return b

    def cx_watch_touch(self, w):
        """A question over everything keeps the touches from the window, so it is watched as well."""
        if w and not hasattr(w, "cx_watched"):
            w.cx_watched = True
            g = Gtk.GestureClick(propagation_phase=Gtk.PropagationPhase.CAPTURE)
            g.connect("pressed", self.cx_first_touch)
            w.add_controller(g)

    def cx_first_touch(self, g, _n, x, y):
        """While a radio sends: a touch where Stop is stops, whatever lies over it."""
        ev = g.get_current_event()
        if not smallwin.sending or not ev or ev.get_surface() is not self.win.get_surface():
            return
        ok, at = self.cm_stop.compute_bounds(self.win)
        here, p = g.get_widget().compute_point(self.win, Graphene.Point().init(x, y))
        if ok and here and at.contains_point(p):
            self.stop_sending()
        smallwin.touched(self.win)

    def stop_sending(self):
        """Everything that sends, whoever started it: the radios of connectors, and the HackRF of the Transmit page."""
        self.conn.stop()
        self.tx_stop()

    def tx_async(self, fn, label):
        super().tx_async(fn, label)
        self.cx_show_stop()

    def tx_done(self, ok, msg):
        super().tx_done(ok, msg)
        self.cx_show_stop()
        return False

    def cx_show_stop(self):
        on = [*self.conn.sending(), *([None] if self.tx else [])]
        if on and on[0] is None:
            self.cm_stop_who.set_text("The HackRF is sending")
        elif on:
            r = on[0]
            name, by = r.about.get("name") or r.found.name, r.state.get("by")
            self.cm_stop_who.set_text(f"{len(on)} radios are sending" if len(on) > 1 else f"{name} is sending" + (f", by {by}" if by and by not in ("this device", "Dashboard") else ""))
        if self.cm_stop.get_visible() != bool(on):
            self.cm_stop.set_visible(bool(on))
            smallwin.send(bool(on), self.win)

    # ------------------------------------------------------------------ connecting: a step of the Radios page
    def ra_connect(self):
        self.cx_left, self.cx_right = vbox(spacing=0), vbox(spacing=9, hexpand=True)
        self.cx_open_now = None
        widths(self.cx_left, 560, -1)
        return Columns(fitted(self.cx_left), self.cx_right, spacing=40, homogeneous=True, vexpand=True)

    def cx_open(self, key):
        """The settings of one radio, from its own page."""
        self.go_page("radios")
        self.ra_pick.set_active_name("connect")
        self.cx_detail(key)

    def ra_fill_connect(self):
        if not hasattr(self, "conn") or self.ra_steps.get_visible_child_name() != "connect":
            return
        clear(self.cx_left)
        found = {f.key: f for f in connectors.find(self.conn.folders)}

        def line(name, sub, what, mark="sm"):
            b = Gtk.Button(child=vbox(L(name, "head", wrap=False, ellipsize=3), L(sub, mark, wrap=False, ellipsize=3), spacing=0), css_classes=["near-row", "connect-row"])
            b.connect("clicked", lambda *_: self.cx_detail(what))
            (b.add_css_class if what == self.cx_open_now else b.remove_css_class)("on")
            self.cx_left.append(b)
        if self.conn.kept():
            self.cx_left.append(L("Your radios", "title", margin_bottom=4))
        for e in self.conn.kept():
            r, f = self.conn.radios.get(e["key"]), found.get(e["folder"])
            if r:
                there = r.status == "running" and bool(r.about.get("name"))
                why, work = "" if there else r.about.get("why") or r.why, r.busy()
                if work:
                    there, why = False, (f"{work['part']:.0%}. " if work["part"] is not None else "") + work["why"]
                line(r.about.get("name") or r.found.name, "Connected" if there else why or STATUS[r.status], e["key"], "live" if there else "sm")
            else:
                line(f.name if f else e["folder"], "Its program is gone" if not f else f.wrong or ("It was changed. Look at it, then connect it again." if e["key"] in self.cx_ask else "Off"), e["key"])
        self.cx_left.append(L("Programs for radios", "title", margin_top=14 if self.conn.kept() else 0, margin_bottom=4))
        for f in found.values():
            line(f.name, f.wrong or f.about, f.key)
        self.cx_left.append(hbox(button("Add from a zip file", self.cx_add, "key small"), button("Add from a folder", lambda: self.cx_add(True), "key small"), spacing=8, margin_top=10))
        if not found:
            self.cx_left.append(L("None is installed. A program for a radio is a folder that you put into " + connectors.FOLDERS[0].replace(os.path.expanduser("~"), "your home folder, ").replace(", /", ", ") + ".", "body"))
        if self.cx_open_now is None or self.cx_open_now not in found and not self.conn.entry(self.cx_open_now):
            self.cx_detail(next((e["key"] for e in self.conn.kept()), next(iter(found), None)), again=False)

    def cx_detail(self, what, again=True):
        """what: the key of a radio in the list, or the folder of a program that isn't connected yet."""
        self.cx_open_now = what
        clear(self.cx_right)
        e = self.conn.entry(what)
        f = next((f for f in connectors.find(self.conn.folders) if f.key == (e["folder"] if e else what)), None)
        if f:
            values = {**f.defaults(), **((e or {}).get("settings") or {})}
            form = [self.cx_setting(s, values, f.name) for s in f.settings]
            on = e and e["key"] in self.conn.radios
            reach = "On the internet it uses " + ", ".join(f.internet) + "." if f.internet else "It says that it doesn't use the internet."
            self.cx_right.append(L(f.name, "title"))
            self.cx_right.append(L(f.about, "body"))
            form = [w for w in form if w]
            for w in form:
                self.cx_right.append(w)
            if len(form) > 3:                               # the first two are what everybody needs; the page has no room for all at once
                def turn(*_):
                    rest = not form[2].get_visible()
                    for w in kids(self.cx_right)[2:]:       # and what stands below has to wait too
                        w.set_visible(w is more or (w in form[2:]) is rest)
                    more.set_child(L("Back" if rest else "More settings", wrap=False))
                more = Gtk.Button(child=L("More settings", wrap=False), css_classes=["key", "small"], halign=Gtk.Align.START)
                more.connect("clicked", turn)
                self.cx_right.append(more)
                for w in form[2:]:
                    w.set_visible(False)
            only = {"listen": self.conn.only_listens(e, f)}
            if f.listen:
                sw = Gtk.Switch(active=only["listen"], valign=Gtk.Align.CENTER)
                sw.connect("notify::active", lambda w, _p: only.update(listen=w.get_active()))
                self.cx_right.append(hbox(L("Only listen: it can't send. Leave this on the first time", "body", wrap=False, hexpand=True), sw, spacing=12))
            can = self.conn.radios[e["key"]].can if on else ()
            gives = Gtk.Grid(column_homogeneous=True, column_spacing=24, row_spacing=10)
            some = [w for need, w in (("send" if f.page and SPACE_OFFERED else None, ("space", "On its page, holding the space bar talks")), ("position", ("lends", "Its position when ours is missing")), ("takes-position", ("gives", "Tell it our position")),
                                      ("takes-log", ("log", "Tell it who is in the log")), ("takes-time", ("clock", "Set its clock, while ours is right"))) if need in can]
            for n, (what, word) in enumerate(some):
                gives.attach(self.cx_place_switch(e, what, word), n % 2, n // 2, 1, 1)
            if some:
                self.cx_right.append(gives)
            if not on:
                self.cx_right.append(L(("This program comes with the dashboard. It was tried with made-up radios only, never with a real one. " if f.ours else
                                        "This program was made by somebody else and runs with your rights. ") + reach + (f" Licence: {f.licence}." if f.licence else "") +
                                       " Some radios start to send when a program opens their cable: connect the antenna or a dummy load first.", "sm"))
            keys = hbox(spacing=8)
            if f.wrong:
                self.cx_right.append(L(f.wrong, "body"))
            elif on:
                if form or f.listen:
                    keys.append(button("Use these settings", lambda: self.cx_connect(f, e, values, only["listen"]), "key main"))
                keys.append(button("Disconnect", lambda: self.cx_off(e), "key"))
            else:
                keys.append(button("Connect", lambda: self.cx_connect(f, e, values, only["listen"]), "key main"))
            if e:
                keys.append(button("Take off the list", lambda: self.cx_forget(e), "key"))
            self.cx_right.append(keys)
        elif e:
            self.cx_right.append(L("The program of this radio is not on this device any more.", "body"))
            self.cx_right.append(hbox(button("Take off the list", lambda: self.cx_forget(e), "key")))
        if again:
            self.ra_fill_connect()

    def cx_add(self, folder=False):
        """A program for a radio from somewhere else. It is only put in place; it runs after the yes on its page."""
        d = Gtk.FileDialog(title="The folder of a radio program" if folder else "The zip file of a radio program", modal=True)
        start = next((x for x in (os.path.expanduser("~/Downloads"), os.path.expanduser("~")) if os.path.isdir(x)), "/")
        d.set_initial_folder(Gio.File.new_for_path(start))

        def done(dlg, res):
            try:
                f = (dlg.select_folder_finish if folder else dlg.open_finish)(res)
            except GLib.Error:                          # closed without choosing
                return
            if f and f.get_path():
                self.cx_added(f.get_path())
        (d.select_folder if folder else d.open)(self.win, smallwin.asking(), done)

    def cx_added(self, path):
        try:
            key = conn_help.add(path, self.conn.folders[0] if self.conn.folders else None)
        except (ValueError, OSError) as e:
            self.toast(str(e))
            return
        for e in self.conn.kept():
            if e["folder"] == key:                      # another program under the same name: the yes was for the one before
                self.conn.drop(e["key"])
                e["yes"] = ""
        self.save_settings()
        self.cx_fill()
        self.toast("Added. Look at what it is, then touch Connect.")
        self.cx_open_now = key
        self.ra_fill_connect()
        self.cx_detail(key, again=False)

    def cx_pick(self, what, entry):
        """The key that opens a list for a text field, and the list itself below it."""
        ask, title, none = conn_help.LISTS[what]
        rows, some, away = [], vbox(spacing=0), []
        find = keyboard_on_focus(Gtk.SearchEntry(placeholder_text="Type a part of the name", hexpand=True), self)
        box = vbox(find, Gtk.ScrolledWindow(child=some, min_content_height=300, hscrollbar_policy=Gtk.PolicyType.NEVER), spacing=6, visible=False)

        def fill(*_):
            clear(some)
            for value, name in conn_help.matching(rows, find.get_text()):
                b = Gtk.Button(child=hbox(L(name, "body", wrap=False, ellipsize=3, hexpand=True), L(value if len(value) < 8 else "", "sm", wrap=False), spacing=8), css_classes=["near-row", "connect-row"])
                b.connect("clicked", lambda _b, v=value: (entry.set_text(v), box.set_visible(False), alone()))
                some.append(b)
            if not some.get_first_child():
                some.append(L(none if not rows else "Nothing with these words.", "sm"))

        def alone(*_):
            """There is room for the open list when the other settings go for so long."""
            if box.get_visible():
                away[:] = [w for w in kids(self.cx_right)[2:] if w.get_visible() and not box.is_ancestor(w)]
            for w in away:
                w.set_visible(not box.get_visible())

        def came(got):
            rows[:] = got
            find.set_visible(len(rows) > 6)
            fill()

        def turn():
            box.set_visible(not box.get_visible())
            alone()
            if box.get_visible():
                threading.Thread(target=lambda: GLib.idle_add(came, ask()), daemon=True).start()
        find.connect("search-changed", fill)
        return button(title, turn, "key small"), box

    def cx_setting(self, s, values, program=""):
        cid, name, kind = s["id"], words(s.get("name"), 160) or s["id"], s.get("kind")
        if kind == "switch":
            sw = Gtk.Switch(active=values.get(cid) is True, valign=Gtk.Align.CENTER)
            sw.connect("notify::active", lambda w, _p: values.__setitem__(cid, w.get_active()))
            return hbox(L(name, "body", wrap=False, hexpand=True), sw, spacing=12)
        if kind == "choice" and s.get("choices"):
            c = [x for x in s["choices"] if isinstance(x, str)]
            w = dropdown(c, c.index(values.get(cid)) if values.get(cid) in c else 0, lambda i: values.__setitem__(cid, c[i]))
            w.set_enable_search(len(c) > 12)
            w.set_expression(Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))
            return vbox(L(name, "lb"), w, spacing=4)
        if kind in ("text", "number"):
            v = values.get(cid)
            entry = keyboard_on_focus(Gtk.Entry(text="" if v is None else f"{v:g}" if isinstance(v, float) else str(v), hexpand=True,
                                                input_purpose=Gtk.InputPurpose.NUMBER if kind == "number" else Gtk.InputPurpose.FREE_FORM), self)

            def typed(w):
                t = w.get_text().strip()
                if kind == "number":
                    try:
                        t = float(t.replace(",", "."))
                        t = int(t) if t == int(t) else t
                    except (ValueError, OverflowError):
                        return
                values[cid] = t
            entry.connect("changed", typed)
            what = conn_help.list_for(s, program)
            if what:
                key, box = self.cx_pick(what, entry)
                return vbox(L(name, "lb"), hbox(entry, key, spacing=8), box, spacing=4)
            return vbox(L(name, "lb"), entry, spacing=4)
        return None

    def cx_connect(self, found, entry, values, listen=True):
        """The person's yes to this program, with these settings. listen: it is started so that it can't send, if it knows how."""
        self.cx_unless_busy(lambda: self.cx_connect_now(found, entry, values, listen), "Start it again", [entry["key"]] if entry else [])

    def cx_connect_now(self, found, entry, values, listen):
        if entry:
            self.conn.drop(entry["key"])
            entry.update(yes=found.sign(), on=True, settings=values, **({"listen": listen} if found.listen else {}))
            self.cx_open_now = entry["key"]
        else:
            self.cx_open_now = self.conn.add(found, values, listen)
        self.save_settings()
        self.cx_start()
        self.cx_detail(self.cx_open_now)

    def cx_off(self, entry):
        self.cx_unless_busy(lambda: self.cx_off_now(entry), "Disconnect", [entry["key"]])

    def cx_off_now(self, entry):
        entry["on"] = False
        self.conn.drop(entry["key"])
        self.save_settings()
        self.cx_fill()
        self.cx_detail(entry["key"])

    def cx_forget(self, entry):
        self.cx_unless_busy(lambda: self.cx_forget_now(entry), "Take it off the list", [entry["key"]])

    def cx_forget_now(self, entry):
        self.conn.forget(entry["key"])
        self.cx_heard.pop(entry["key"], None)
        self.cx_open_now = None
        self.save_settings()
        self.cx_fill()
        self.cx_lists()


assert set(SAME) == {m for m, _ in MODES} | {"data"}, "every mode of the frequency list needs its words"
