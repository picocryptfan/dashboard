"""Weather > Coast radio: NAVTEX texts and weather fax charts, received on longwave and shortwave without internet. sea_decode.py reads them from the sound, of a
receiver plugged in here or of a connected radio; this page starts it, says what goes on, and shows what came. Receive only."""
import base64
import json
import os
import re
import shlex
import subprocess
import threading
import time

from gi.repository import Gdk, GLib, Gtk

import coast
import nav
import navtex
import radios
import sdr_jobs
import sea_decode
import store
from cm_radio import block, column, fitted, sheet
from connectors import number
from page_sdr import ago
from ui import L, button, clear, dropdown, hbox, steady, toggle_group, vbox
from upright import Columns

HERE = os.path.dirname(os.path.abspath(__file__))
NAVTEX_HZ = [(518_000, "518"), (490_000, "490"), (4_209_500, "4209.5")]
BELOW = {"navtex": 1000, "fax": 1900}       # the radio is tuned so far below, in USB
RATE = 24000
PLACE = re.compile(r"\b(\d{1,2})[- ](\d{1,2}(?:\.\d+)?)\s?([NS])[ ,]*(\d{1,3})[- ](\d{1,2}(?:\.\d+)?)\s?([EW])\b")


def places(text):
    """[(lat, lon)] of the positions in a text, as "43-39.2N 079-23.0W"."""
    out = []
    for m in PLACE.finditer(text):
        la, lo = int(m[1]) + float(m[2]) / 60, int(m[4]) + float(m[5]) / 60
        if la <= 90 and lo <= 180:
            out.append((-la if m[3] == "S" else la, -lo if m[6] == "W" else lo))
    return out


def command(dev, kind, hz, folder):
    """The pipeline for a receiver plugged in here: sideband sound into the reader. Nothing is played."""
    dial = int(hz - BELOW[kind])
    if dev == "malachite":
        rx = f"{sdr_jobs.MALACHITE} sound {dial} usb --rate {RATE}"
    else:
        rx = f"rx_fm -d driver={dev} -f {dial} -M usb -s {RATE} -"
    return f"{rx} 2>/dev/null | python3 -I {shlex.quote(os.path.join(HERE, 'sea_decode.py'))} {kind} {int(hz)} {RATE} {shlex.quote(folder)}"


URGENT = "ABDL"                     # navigational and weather warnings, search and rescue


class CoastPage:
    co_watching, co_told, co_quiet = None, set(), 0
    co_folder, co_now, co_feed, co_shown, co_seen, co_since, co_timer = os.environ.get("TD_COAST") or sea_decode.FOLDER, {}, None, None, None, -1e9, 0      # TD_COAST: for tests

    def coast_page(self):
        s = self.settings.get("coast") or {}
        self.co_kind, self.co_khz = s.get("kind", "navtex"), dict(s.get("khz") or {})
        self.co_pick = toggle_group([("navtex", "NAVTEX"), ("fax", "Weather fax")], self.co_kind, self.co_choose)
        self.co_what, self.co_choice = L("", "sm"), vbox(spacing=8)
        self.co_key = button("Receive", self.co_turn, "key main")
        self.co_begin = button("Take the chart from here", self.co_take, "key")
        self.co_begin.set_visible(False)
        self.co_title, self.co_say, self.co_next = L("", "head"), L("", "sm"), vbox(spacing=0)
        left = block("Receive", self.co_pick, self.co_what, self.co_choice, hbox(self.co_key, self.co_begin, spacing=8), self.co_title, self.co_say, Gtk.Box(vexpand=True), self.co_next, spacing=8)
        self.co_list = vbox(spacing=0)
        self.co_name, self.co_more, self.co_text = L("", "title"), L("", "sm"), L("", "body", valign=Gtk.Align.START)
        self.co_picture = Gtk.Picture(vexpand=True, hexpand=True, content_fit=Gtk.ContentFit.CONTAIN)
        self.co_map = button("Show on the map", self.co_on_map, "key small")
        words = fitted(self.co_text)
        self.co_stack = Gtk.Stack(vexpand=True)
        for n, w in (("text", words), ("chart", self.co_picture), ("none", L("NAVTEX is the Coast Guard's written warnings and forecasts, sent every four hours by each station. Weather fax brings the charts of the "
                                                                              "weather services. Both work far from any internet, with a radio that hears longwave or shortwave in sideband.", "body", valign=Gtk.Align.START))):
            self.co_stack.add_named(w, n)
        right = vbox(hbox(vbox(self.co_name, self.co_more, spacing=0, hexpand=True), self.co_map, spacing=12), self.co_stack, spacing=8, hexpand=True)
        self.co_fill_choice()
        self.co_fill()
        page = sheet(Columns(column(330, left), column(270, block("Received", fitted(self.co_list))), right, spacing=26, vexpand=True))
        page.connect("map", lambda *_: self.co_run(True))
        page.connect("unmap", lambda *_: self.co_run(False))
        return page

    def co_run(self, on):
        if self.co_timer:
            GLib.source_remove(self.co_timer)
            self.co_timer = 0
        if on:
            self.co_tick()
            self.co_timer = GLib.timeout_add(1000, lambda: self.co_tick() or True)

    # ---------------------------------------------------------------- what to receive
    def co_choose(self, kind):
        if kind and kind != self.co_kind:
            self.co_kind = kind
            self.co_keep()
            self.co_fill_choice()

    def co_keep(self):
        self.settings["coast"] = {"kind": self.co_kind, "khz": self.co_khz}
        self.save_settings()

    def co_hz(self):
        if self.co_kind == "navtex":
            return self.co_khz.get("navtex", 518_000)
        f = self.co_station()
        k = self.co_khz.get("fax")
        return int((k if k in f[4] else coast.fax_best(f[4], time.localtime().tm_hour)) * 1000)

    def co_rest(self, dev, done):
        """For the rounds: NAVTEX with this receiver until something else is wanted. A new warning is told on whatever page is open."""
        self.co_since = time.monotonic()
        self.co_listen()
        self.sdr_start_unit(command(dev, "navtex", coast.navtex_hz(self.settings), self.co_folder), f"coast {dev}", done, restart=False)

    def co_listen(self):
        os.makedirs(self.co_folder, exist_ok=True)
        self.co_told = {f for f in os.listdir(self.co_folder) if f.endswith(".json")}
        if not self.co_watching:
            self.co_watching = GLib.timeout_add_seconds(10, steady(self.co_watch))

    def co_watch(self):
        """While the rounds rest there. Ends by itself soon after they don't."""
        for f in sorted(x for x in os.listdir(self.co_folder) if x[:1].isdigit() and x.endswith(".json") and x not in self.co_told):
            self.co_told.add(f)
            m = store.read_json(f"{self.co_folder}/{f}")
            if isinstance(m, dict) and m.get("kind") == "navtex" and not m.get("again"):
                name = coast.navtex_name(m["station"], m["hz"] / 1000, self.me) if m.get("station") else ""
                self.toast(f"NAVTEX: {navtex.subject(m)}{' from ' + name if name else ''}. It is under Weather, Coast radio.")
                if m.get("subject") in URGENT and not self.testing:
                    nav.play(nav.WARN_SOUND)
        if self.co_on():
            self.co_quiet = 0
            return True
        self.co_quiet += 1
        if self.co_quiet < 6:                   # a hop to something else, or a message written at the very end
            return True
        self.co_watching = None
        return False

    def co_station(self):
        near = coast.fax_near(self.me)
        return next((f for f in near if f[1] == self.co_khz.get("station")), near[0])

    def co_fill_choice(self):
        clear(self.co_choice)
        if self.co_kind == "navtex":
            self.co_what.set_text("Written warnings and forecasts. 518 kHz is in English everywhere, 490 kHz in the language of the country.")
            self.co_choice.append(hbox(toggle_group([(str(h), w) for h, w in NAVTEX_HZ], str(self.co_hz()), lambda k: k and self.co_set("navtex", int(k))), L("kHz", "unit", wrap=False), spacing=8))
        else:
            near = coast.fax_near(self.me)
            f = self.co_station()
            self.co_what.set_text("Weather charts, about ten minutes each. " + coast.FAX_NOTE.get(f[1], ""))
            self.co_choice.append(dropdown([f"{n}, {c}" for n, c, *_ in near], near.index(f), lambda i: self.co_set("station", near[i][1])))
            self.co_choice.append(hbox(dropdown([f"{k:g}" for k in f[4]], list(f[4]).index(self.co_hz() / 1000), lambda i: self.co_set("fax", f[4][i])), L("kHz. Low by night, high by day.", "sm", wrap=False), spacing=8))
        self.co_show()

    def co_set(self, what, value):
        self.co_khz[what] = value
        if what == "station":
            self.co_khz.pop("fax", None)
        self.co_keep()
        if what != "navtex":
            GLib.idle_add(lambda: self.co_fill_choice() and False)

    # ---------------------------------------------------------------- start and stop
    def co_on(self):
        """A file read, not a program: this is asked once a second."""
        if self.co_feed:
            return True
        return sdr_jobs.current_job(check=False).startswith("coast") and (time.time() - self.co_now.get("at", 0) < 8 or time.monotonic() - self.co_since < 15)

    def co_turn(self):
        if self.co_on():
            self.co_stop()
            return
        hz = self.co_hz()
        dial = hz - BELOW[self.co_kind]
        dev = self.sdr_dev("coast", dial)
        if not dev:
            self.sdr_no_dev(self.co_say)
            return
        os.makedirs(self.co_folder, exist_ok=True)
        if dev in radios.connected:
            self.co_from_radio(dev, hz, dial)
            return
        self.co_since = time.monotonic()
        self.sdr_start_unit(command(dev, self.co_kind, hz, self.co_folder), f"coast {dev}", self.co_started, restart=False)
        self.co_show()

    def co_started(self, ok, msg):
        if not ok:
            self.co_say.set_text(f"Couldn't start: {msg}")
        self.co_show()

    def co_from_radio(self, dev, hz, dial):
        """A connected radio is tuned, and its sound goes into the reader. The key on the radio stays free."""
        r = self.cx_radio(dev)
        if not r or "sound" not in r.can:
            self.toast(f"{radios.The(dev)} doesn't give its sound to this device.")
            return
        self.cx_tune(dev, dial, "usb")
        self.co_feed = Feed(self.co_kind, hz, self.co_folder, r)
        r.want("coast", ["sound"])
        self.co_show()

    def co_stop(self):
        if self.co_feed:
            f, self.co_feed = self.co_feed, None
            f.radio.want("coast", [])
            f.end()
        else:
            self.sdr_change(lambda: subprocess.run([sdr_jobs.SDR_MODE, "off"], capture_output=True, timeout=20), lambda _r: self.co_show())
        self.co_show()

    def co_take(self):
        open(os.path.join(self.co_folder, "begin"), "w").close()

    # ---------------------------------------------------------------- what goes on, once a second while the page is open
    def co_tick(self):
        try:
            with open(f"{self.co_folder}/now.json", encoding="utf8") as f:
                self.co_now = json.load(f)
        except (OSError, ValueError):
            self.co_now = {}
        if self.co_feed and self.co_feed.over():
            self.co_stop()
        self.co_show()
        if self.co_kind == "fax" and self.co_now.get("state") == "chart" and self.co_on() and self.co_shown in (None, "now"):
            self.co_live()
        seen = tuple(sorted(x for x in os.listdir(self.co_folder) if x[:1].isdigit() and x.endswith(".json"))) if os.path.isdir(self.co_folder) else ()
        if seen != self.co_seen:
            self.co_seen = seen
            self.co_fill()

    def co_words(self):
        """(what is received, what goes on there)"""
        n, on = self.co_now, self.co_on()
        if not on or time.time() - n.get("at", 0) > 8:
            return ("Starting" if on else ""), ""
        at = f"{n['hz'] / 1000:g} kHz"
        if n["level"] < -75:
            return f"No sound from the radio on {at}", "Is it switched on, and is its sound sent here?"
        if n["kind"] == "navtex":
            name = coast.navtex_name(n.get("station") or "", n["hz"] / 1000, self.me)
            if n["state"] == "message":
                return f"{navtex.subject(n)}{' from ' + name if name else ''}", f"{n['station']}{n['subject']}{n['number']} on {at}, being received"
            return ("A station sends", f"On {at}. Its next message is taken from its beginning.") if n["state"] == "signal" else (f"Listening on {at}", "Nobody sends that can be heard here.")
        if n["state"] == "chart":
            return f"A chart, {n['lines'] / 120:.0f} minutes so far", f"On {at}. It ends by itself."
        return ("A chart begins", f"On {at}.") if n["state"] == "beginning" else (f"Listening on {at}", "A chart is taken from its start tone on. If one is running already, take it from here.")

    def co_show(self):
        on = self.co_on()
        title, say = self.co_words()
        self.co_title.set_text(title)
        self.co_title.set_visible(bool(title))
        self.co_say.set_text(say)
        self.co_key.set_label("Stop" if on else "Receive")
        self.co_pick.set_sensitive(not on)
        self.co_choice.set_sensitive(not on)
        self.co_begin.set_visible(on and self.co_now.get("kind") == "fax" and self.co_now.get("state") == "waiting")
        clear(self.co_next)
        if self.co_kind == "navtex":
            near = [x for x in coast.navtex_near(self.me) if (x[2] == 490) == (self.co_hz() == 490_000)][:3]
            if near and self.co_hz() != 4_209_500:
                self.co_next.append(L("In range, and when they begin", "lb"))
                for km, letter, _khz, name, _lang, t in sorted(near, key=lambda x: x[5]):
                    self.co_next.append(hbox(L(letter, "num s", wrap=False, width_chars=2), L(name, "body", wrap=False, ellipsize=3, hexpand=True), L(time.strftime("%H:%M", time.localtime(t)), "num s", wrap=False), spacing=8))

    def co_live(self):
        """The chart that is coming in, as far as it is."""
        try:
            self.co_picture.set_paintable(Gdk.Texture.new_from_filename(f"{self.co_folder}/now.png"))
        except GLib.Error:
            return
        self.co_name.set_text("Weather chart")
        self.co_more.set_text("being received")
        self.co_stack.set_visible_child_name("chart")
        self.co_shown = "now"

    # ---------------------------------------------------------------- what came
    def co_fill(self):
        clear(self.co_list)
        self.co_all = sea_decode.listing(self.co_folder)[:60]
        for m in self.co_all:
            b = Gtk.Button(child=vbox(L(self.co_head(m), "head", wrap=False, ellipsize=3), L(self.co_sub(m), "sm", wrap=False, ellipsize=3), spacing=0), css_classes=["near-row", "connect-row"])
            b.connect("clicked", lambda _b, m=m: self.co_open(m["path"]))
            b.path = m["path"]
            self.co_list.append(b)
        if not self.co_all:
            self.co_list.append(L("Nothing yet.", "sm"))
        if self.co_shown not in [m["path"] for m in self.co_all]:
            self.co_open(self.co_all[0]["path"] if self.co_all else None)
        else:
            self.co_open(self.co_shown)

    def co_head(self, m):
        return navtex.subject(m) if m["kind"] == "navtex" else "Weather chart"

    def co_sub(self, m):
        name = coast.navtex_name(m["station"], m["hz"] / 1000, self.me) if m["kind"] == "navtex" and m["station"] else next((f[0] for f in coast.FAX if m["hz"] / 1000 in f[4]), "") if m["kind"] == "fax" else ""
        return ", ".join(x for x in (name or f"{m['hz'] / 1000:g} kHz", ago(m.get("again") or m["at"])) if x)

    def co_open(self, path):
        self.co_shown = path
        m = next((m for m in self.co_all if m["path"] == path), None)
        for b in list_of(self.co_list):
            (b.add_css_class if getattr(b, "path", 0) == path else b.remove_css_class)("on")
        self.co_spots = places(m["text"]) if m and m["kind"] == "navtex" else []
        self.co_map.set_visible(bool(self.co_spots))
        if not m:
            self.co_name.set_text("Coast radio")
            self.co_more.set_text("")
            self.co_stack.set_visible_child_name("none")
            return
        self.co_name.set_text(self.co_head(m))
        more = [self.co_sub(m), time.strftime("%A %H:%M", time.localtime(m["at"]))]
        if m["kind"] == "navtex":
            more += [f"number {m['station']}{m['subject']}{m['number']}" if m["station"] else "", "" if m["whole"] else "not complete", f"{m['unclear'] * 100:.0f} % unclear" if m["unclear"] >= 0.005 else ""]
            self.co_text.set_text(m["text"])
        else:
            more += ["" if m["whole"] else "not complete"]
            self.co_picture.set_filename(path + ".png")
        self.co_more.set_text(", ".join(x for x in more if x))
        self.co_stack.set_visible_child_name("text" if m["kind"] == "navtex" else "chart")

    def co_on_map(self):
        if self.co_spots:
            self.go_page("map")
            self.map.set_center(*self.co_spots[0], max(self.map.zoom, 10))


def list_of(box):
    w = box.get_first_child()
    while w:
        yield w
        w = w.get_next_sibling()


class Feed:
    """The sound of a connected radio, on its way into the reader. A thread writes, so that a slow reader holds nothing up."""
    def __init__(self, kind, hz, folder, radio):
        self.kind, self.hz, self.folder, self.radio = kind, hz, folder, radio
        self.parts, self.came, self.proc, self.rate, self.done = [], threading.Condition(), None, 0, False
        threading.Thread(target=self.run, daemon=True).start()

    def put(self, m):
        rate, data = number(m.get("rate"), 8000, 192000), base64.b64decode(m["data"])
        if rate and len(data) % 2 == 0:
            with self.came:
                self.parts.append((int(rate), data))
                del self.parts[:-200]
                self.came.notify()

    def run(self):
        while True:
            with self.came:
                while not self.parts and not self.done:
                    self.came.wait()
                if self.done:
                    break
                rate, data = self.parts.pop(0)
            try:
                if rate != self.rate or self.proc is None:
                    self.close()
                    self.rate = rate
                    self.proc = subprocess.Popen(["python3", "-I", os.path.join(HERE, "sea_decode.py"), self.kind, str(self.hz), str(rate), self.folder], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
            except OSError:
                self.done = True
        self.close()

    def close(self):
        if self.proc:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            self.proc = None

    def over(self):
        return self.done or self.radio.status not in ("running", "starting", "waiting")

    def end(self):
        with self.came:
            self.done = True
            self.came.notify()


