"""The marine forecast heard on VHF radio: listening for it, the words and the sound, and its areas on the map.

marine_listen.py does the listening and writing, marine_radio.py reads the forecast from the words. An area is only
drawn on the map when its name and its numbers were clear; everything else stays in the list, with its recording.
"""
import glob
import json
import math
import os
import shlex
import subprocess
import time
from datetime import datetime

import numpy as np
from gi.repository import Gtk

import marine_listen
import radios
import marine_radio
import navtex_wx
import sdr_jobs
import store
from geo import compass_point
from ui import L, IconLabel, ago, button, card, clear, esc, hbox, icon_button, vbox, warn

HERE = os.path.dirname(os.path.abspath(__file__))
FOLDER = os.environ.get("TD_VHF") or marine_radio.FOLDER          # TD_VHF: recordings for tests
SIDES = {"north": (1, 0), "south": (-1, 0), "east": (0, 1), "west": (0, -1), "northeast": (1, 1),
         "northwest": (1, -1), "southeast": (-1, 1), "southwest": (-1, -1)}


# ---------------------------------------------------------------- shapes
def half(ring, side, box):
    """The part of a ring [(lat, lon)] on that side of the middle of box (south, west, north, east)."""
    s, w, n, e = box
    a, b = SIDES[side]

    def f(p):
        return a * (p[0] - (s + n) / 2) / (n - s) + b * (p[1] - (w + e) / 2) / (e - w)
    out = []
    for p, q in zip(ring, ring[1:] + ring[:1]):
        fp, fq = f(p), f(q)
        if fp >= 0:
            out.append(p)
        if (fp >= 0) != (fq >= 0):
            t = fp / (fp - fq)
            out.append((p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])))
    return out if len(out) > 2 else None


def inside(ring, lat, lon):
    hit = False
    for (a, b), (c, d) in zip(ring, ring[1:] + ring[:1]):
        if (a > lat) != (c > lat) and lon < (d - b) * (lat - a) / (c - a) + b:
            hit = not hit
    return hit


def label_spot(rings):
    """A place well inside the largest ring."""
    def size(r):
        return abs(sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(r, r[1:] + r[:1])))
    r = max(rings, key=size)
    las, los = [p[0] for p in r], [p[1] for p in r]
    mid = (min(las) + max(las)) / 2, (min(los) + max(los)) / 2
    best = (-99, *mid)
    k = math.cos(math.radians(mid[0]))                 # a degree of longitude is that much shorter
    a = np.array([(la, lo * k) for la, lo in r])
    d = np.roll(a, -1, axis=0) - a
    long2 = np.maximum((d ** 2).sum(axis=1), 1e-12)
    for i in range(1, 20):
        for j in range(1, 20):
            la, lo = min(las) + (max(las) - min(las)) * i / 20, min(los) + (max(los) - min(los)) * j / 20
            if inside(r, la, lo):
                p = np.array((la, lo * k)) - a          # how far it is from the nearest border
                t = np.clip((p * d).sum(axis=1) / long2, 0, 1)
                room = math.sqrt(((p - d * t[:, None]) ** 2).sum(axis=1).min())
                best = max(best, (room - 0.2 * math.hypot(la - mid[0], (lo - mid[1]) * k), la, lo))     # near the middle
    return best[1:]


class Zones:
    """The shapes of the official forecast zones, and of the halves the forecast splits them into."""

    def __init__(self, shapes=marine_radio.SHAPES):
        self.shapes, self.made = shapes, {}

    def get(self, zone, part):
        """(rings, (lat, lon) for the label) of a zone or half of it, or None if there is no shape for it."""
        key = zone, part
        if key not in self.made:
            shapes = self.shapes.get(zone, {})
            rings = shapes.get(part)                                # some have an official shape for each half
            if not rings:
                rings = [[tuple(p) for p in r] for s in shapes.values() for r in s]
                side = part.split()[0].removesuffix("ern") if part else None
                if rings and side in SIDES:
                    las, los = [p[0] for r in rings for p in r], [p[1] for r in rings for p in r]
                    rings = [h for r in rings if (h := half(r, side, (min(las), min(los), max(las), max(los))))]
                elif side:
                    rings = None
            self.made[key] = (rings, label_spot(rings)) if rings else None
        return self.made[key]


# ---------------------------------------------------------------- texts
def value_text(v, waves):
    if "unclear" in v:
        return f"not clear (“{v['unclear']}”)"
    if waves:
        a, b = f"{v['m']:g}", f"{v['to']:g}"
        return (a if a == b else f"{a}–{b}") + " m"
    if v["dir"] is None:
        return "light"
    return f"{compass_point(v['dir'])} {v['kn']}" + (f"–{v['to']}" if v["to"] > v["kn"] else "") + " kn"


def steps_text(steps, waves=False):
    """'SE 25–30 kn → S 40 kn from Fri 04:00'"""
    return " → ".join(value_text(v, waves) + (t.strftime(" from %a %H:%M") if t else "") for t, v in steps)


def trust_text(r):
    unclear = any("unclear" in v for k in ("wind", "seas") for _t, v in r[k])
    if not r["zone"]:
        return "The area's name wasn't clear, so it is not on the map"
    if "?" in r["part"]:
        return "Which part of the area wasn't clear, so it is not on the map"
    if r.get("sure"):
        return f"Heard {r['heard']} times, twice exactly the same"
    return ("Partly unclear: only the clear times are on the map" if unclear else "Clear, but not confirmed by hearing "
            "it twice the same") + (f" · heard {r['heard']} times" if r.get("heard", 1) > 1 else "")


class VhfWeather:
    VHF_COLUMNS = 2

    def build_vhf_card(self):
        self.vhf_zones = Zones()
        self.vhf_casts, self.vhf_seen, self.vhf_shown = [], None, None     # newest first; what was read; file shown
        self.vhf_issues = []
        self.vhf_proc, self.vhf_playing = [], None
        self.vhf_feed = None                                               # marine_feed.Listener: a connected radio does it
        self.vhf_btn = button("Listen", self.on_vhf_listen, "pill")
        self.vhf_lbl = L("", "body", hexpand=True)
        older = icon_button("arrow_back", "An earlier broadcast", "pill")
        newer = icon_button("arrow_forward", "A later broadcast", "pill")
        older.connect("clicked", lambda *_: self.vhf_step(1))
        newer.connect("clicked", lambda *_: self.vhf_step(-1))
        self.vhf_when = L("", "row-title", hexpand=True)
        self.vhf_nav = hbox(older, self.vhf_when, newer, spacing=10)
        self.vhf_arrows = older, newer
        self.vhf_list = Gtk.Grid(column_spacing=28, row_spacing=16, column_homogeneous=True)
        return card("Marine forecast heard on VHF", hbox(self.vhf_lbl, self.vhf_btn, spacing=12), self.vhf_nav,
                    self.vhf_list, icon="radio")

    # ---------------- reading what the listener saved
    def vhf_load(self):
        """Look for news from the listener. True if something changed."""
        found = {}
        for p in glob.glob(f"{FOLDER}/2*.json") + self.vhf_written():
            try:
                found[p] = os.stat(p).st_mtime_ns
            except OSError:
                pass
        if found == self.vhf_seen:
            return False
        self.vhf_seen, casts, written = found, [], []
        for p in sorted(found, reverse=True):
            try:
                with open(p) as f:
                    d = json.load(f)
                if d.get("kind") == "navtex":
                    got = navtex_wx.read(d["text"], d["at"])
                    if got:
                        c = {"path": p[:-5], "ts": d["at"], "channel": "NAVTEX", "mhz": d["hz"] / 1e6, "written": True}
                        written.append((got[0], got[1], [dict(r, cast=c) for r in got[2]]))
                    continue
                d["reports"] = [marine_radio.unpack(r) for r in d["reports"]]
                casts.append(dict(d, path=p[:-5]))
            except (OSError, ValueError, KeyError, TypeError):
                continue
        if not self.vhf_casts and not store.READONLY:       # the first look since the start
            for c in casts:
                if not c.get("done") and os.path.exists(c["path"] + ".raw"):        # cut off: have it finished
                    subprocess.Popen(marine_listen.writer_command(c["path"]), stderr=subprocess.DEVNULL)
        self.vhf_casts, self.vhf_issues = casts, sorted(issues(casts) + written, key=lambda x: -x[0])       # a new list each time: the map looks at that
        return True

    def vhf_written(self):
        """The forecasts among the NAVTEX messages of the last days (cm_coast.py)."""
        folder, first = getattr(self, "co_folder", None), time.strftime("%Y%m%d", time.gmtime(time.time() - 4 * 86400))
        return [p for p in glob.glob(f"{folder}/2*-navtex*.json") if os.path.basename(p) >= first] if folder else []

    def refresh_vhf(self):
        """Called every few seconds while the Weather page is open."""
        changed = self.vhf_load()
        s = store.read_json(f"{FOLDER}/status.json", {})
        live = s.get("state") in ("searching", "listening")
        if self.vhf_feed and self.vhf_feed.over():
            self.vhf_feed = None
        busy = live and (bool(self.vhf_feed) or sdr_jobs.current_job().startswith("marine"))        # it may have been stopped or have crashed
        age = time.time() - s.get("ts", 0)
        if s.get("text") and busy == live and age < (600 if s["state"] == "writing" else 86400):
            text = s["text"]
        else:
            text = ("Plug in the RTL-SDR, HackRF or Malachite, or connect a radio, and tap Listen. The device finds the Coast Guard's weather broadcast, "
                    "records it for about 12 minutes and writes down the forecast, all without internet.")
        self.vhf_lbl.set_text(text)
        self.vhf_btn.set_label("Stop" if busy else "Listen")
        playing = any(p.poll() is None for p in self.vhf_proc)
        if self.vhf_playing and not playing:
            self.vhf_playing, changed = None, True
        if changed or self.vhf_shown is None:
            self.fill_vhf()

    def vhf_step(self, n):
        paths = [c["path"] for c in self.vhf_casts]
        i = paths.index(self.vhf_shown) if self.vhf_shown in paths else 0
        if 0 <= i + n < len(paths):
            self.vhf_shown = paths[i + n]
            self.fill_vhf(keep=True)

    def fill_vhf(self, keep=False):
        clear(self.vhf_list)
        self.vhf_nav.set_visible(bool(self.vhf_casts))
        if not self.vhf_casts:
            self.vhf_shown = ""
            return
        i = next((i for i, c in enumerate(self.vhf_casts) if c["path"] == self.vhf_shown), 0) if keep else 0
        c = self.vhf_casts[i]
        self.vhf_shown = c["path"]
        self.vhf_arrows[0].set_sensitive(i + 1 < len(self.vhf_casts))
        self.vhf_arrows[1].set_sensitive(i > 0)
        self.vhf_when.set_text(time.strftime("%a %d %b %H:%M", time.localtime(c["ts"]))
                               + f" · {c['channel']} ({c['mhz']:.3f} MHz)" + (f" · {c['site']}" if c.get("site") else ""))
        for i, r in enumerate(c["reports"]):
            self.vhf_list.attach(self.vhf_row(c, r), i % self.VHF_COLUMNS, i // self.VHF_COLUMNS, 1, 1)
        if not c["reports"]:
            text = " ".join(p["text"] for p in c.get("pieces", []))
            self.vhf_list.attach(L("No forecast found in these words: " + text[:1500] if text else
                                   "Nothing written down yet.", "body dim"), 0, 0, self.VHF_COLUMNS, 1)

    def vhf_row(self, c, r):
        name = esc(r["zone"] or "Area not clear") + (f" · {esc(r['part'].replace('?', 'part not clear'))}" if r["part"] else "")
        on = self.vhf_playing == (c["path"], r["start"])
        play = icon_button("stop-fill" if on else "play_arrow-fill",
                           "Stop" if on else "Hear this part of the recording", "pill")
        play.connect("clicked", lambda *_: self.on_vhf_play(c, r))
        play.set_valign(Gtk.Align.START)
        rows = [L(name, "value-m", markup=True)]
        for w in r["warnings"]:
            rows.append(IconLabel("warning", w.capitalize(), "alert-name poor", wrap=True))
        if r["wind"]:
            rows.append(L(f"<b>Wind</b> {esc(steps_text(r['wind']))}"
                          + (f" · gusts {r['gust']} kn" if r.get("gust") else ""), "body", markup=True))
        if r["seas"]:
            rows.append(L(f"<b>Seas</b> {esc(steps_text(r['seas'], True))}", "body", markup=True))
        rows += [L(esc(trust_text(r)), "row-sub", markup=True), L(f"“{esc(r['text'])}”", "body dim", markup=True)]
        return hbox(vbox(*rows, spacing=3, hexpand=True), play, spacing=10)

    # ---------------- buttons
    def on_vhf_listen(self):
        if self.vhf_btn.get_label() == "Stop" and self.vhf_feed:
            self.vhf_feed.stop()
            return
        if self.vhf_btn.get_label() == "Stop":
            self.sdr_change(lambda: subprocess.run([sdr_jobs.SDR_MODE, "off"], capture_output=True, timeout=20))
            return
        dev = self.sdr_dev("marine", radios.MARINE_HZ)
        if not dev:
            self.sdr_no_dev(self.vhf_lbl)
            return
        if dev in radios.connected:
            self.vhf_from_radio(dev)
            return
        self.marine_start(dev, lambda ok, msg: self.vhf_lbl.set_text("Starting the receiver…" if ok else f"Couldn't start: {msg}"))

    def vhf_from_radio(self, dev):
        """A connected radio is tuned, and its sound is written down. It goes back afterwards; its own key stays free."""
        r = self.cx_radio(dev)
        mode = r and next((m for m in r.about["modes"] if m.upper() in ("FM", "NFM", "FMN")), None)
        if not r or "sound" not in r.can or not mode:
            why = f"{radios.The(dev)} doesn't give its sound to this device." if r and mode else f"{radios.The(dev)} can't receive FM." if r else f"{radios.The(dev)} isn't connected."
            self.toast(why)
            self.vhf_lbl.set_text(why)
            return
        import marine_feed
        self.vhf_feed = marine_feed.Listener(r, mode, folder=FOLDER)
        self.vhf_feed.start()
        self.vhf_lbl.set_text(f"{radios.The(dev)} is looking for the broadcast…")
        self.vhf_btn.set_label("Stop")

    def marine_start(self, dev, done, minutes=None):
        script = shlex.quote(os.path.join(HERE, "marine_listen.py"))
        self.sdr_start_unit(f"exec python3 -I {script} record {dev} {minutes or ''}".rstrip(), f"marine {dev}", done, restart=False)

    def on_vhf_play(self, c, r):
        key = c["path"], r["start"]
        again = self.vhf_playing == key
        self.vhf_stop()
        if not again:
            try:
                cut = subprocess.Popen(clip_argv(c["path"], r["start"], r["end"]), stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL)
                self.vhf_proc = [cut, subprocess.Popen(["aplay", "-q"], stdin=cut.stdout, stderr=subprocess.DEVNULL)]
                cut.stdout.close()
                self.vhf_playing = key
            except OSError as e:
                self.toast(f"Can't play: {e}")
        self.fill_vhf(keep=True)

    def vhf_stop(self):
        for p in self.vhf_proc:
            if p.poll() is None:
                p.terminate()
        self.vhf_proc, self.vhf_playing = [], None

    # ---------------- on the map
    def vhf_on_map(self, kind, ts):
        """The areas to draw at time ts: [{zone, part, rings, lat, lon, value, sure, report, cast}], the newest
        forecast of each. Only what was clearly heard, and only as long as the forecast lasts. Rain and snow: only NAVTEX says from when to when."""
        waves, falls = kind == "waves", kind in ("rain", "snow")
        if not falls and kind not in ("wind", "gust", "waves"):
            return []
        what = "sky" if falls else "seas" if waves else "wind"
        out, had = [], set()
        for issued, until, reports in self.vhf_issues:
            if not issued - 3600 <= ts < until:
                continue
            for r in reports:
                key = r["zone"], r["part"]
                if not r["zone"] or key in had or not r.get(what) and not (falls and r.get("sky") is not None and r["wind"]):
                    continue
                had.add(key)                    # a newer forecast that isn't clear must not leave the older one there
                when = datetime.fromtimestamp(ts)
                value = navtex_wx.falls(r["sky"], when) if falls else marine_radio.at(r[what], when)
                if falls and value and kind == "snow" and not value["snow"]:
                    value = None
                shape = self.vhf_zones.get(*key)
                if value and shape:
                    out.append({"zone": r["zone"], "part": r["part"], "rings": shape[0], "lat": shape[1][0],
                                "lon": shape[1][1], "value": value, "sure": r.get("sure"), "report": r, "cast": r["cast"]})
        return out


def issues(casts):
    """[(issued, until, reports)], newest first: broadcasts of the same forecast (heard later, or on another channel)
    count as hearing it again. Each report has its broadcast in "cast"."""
    groups = {}
    for c in casts:
        if c.get("issued") and c.get("until"):
            groups.setdefault(round(c["issued"] / 1800), []).append(c)
    out = []
    for _when, same in sorted(groups.items(), reverse=True):
        heard = [dict(r, cast=c) for c in same for r in c["reports"] for _twice in range(2 if r.get("sure") else 1)]
        out.append((min(c["issued"] for c in same), max(c["until"] for c in same), marine_radio.settle(heard)))
    return out


def clip_argv(base, start, end):
    """ffmpeg command for the sound from start to end (seconds), a second more at both sides, as WAV."""
    kept = os.path.exists(base + ".opus")
    source = ["-i", base + ".opus"] if kept else ["-f", "s16le", "-ar", "16000", "-ac", "1", "-i", base + ".raw"]
    voice = [] if kept else ["-af", "highpass=f=250,lowpass=f=3300,lowpass=f=300:p=1,volume=4"]     # see Voice
    a = max(0.0, start - 1)
    return ["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", f"{a:.2f}", *source, "-t", f"{end + 1 - a:.2f}", *voice,
            "-f", "wav", "-"]


def card_lines(a):
    """(title, lines) for the card of a tapped area."""
    r, c = a["report"], a["cast"]
    lines = [f"Now shown: <b>{esc(a['value']['text'] if 'text' in a['value'] else value_text(a['value'], 'm' in a['value']))}</b>"
             + (f" · gusts {r['gust']} kn" if r.get("gust") else "")]
    lines += [warn(f"<b>{esc(w.capitalize())}</b>") for w in r["warnings"]]
    if r["wind"]:
        lines.append("Wind " + esc(steps_text(r["wind"])))
    if r["seas"]:
        lines.append("Seas " + esc(steps_text(r["seas"], True)))
    if r.get("sky"):
        lines.append("Visibility and weather: " + esc("; ".join(f"{t0:%a %H:%M} to {t1:%a %H:%M} {v['text']}" for t0, t1, v in r["sky"])))
    if c.get("written"):
        lines.append(f"{'Received whole' if r['sure'] else 'Some letters are missing'} · NAVTEX ({c['mhz'] * 1000:g} kHz), {ago(c['ts'])}. The message is under Weather, Coast radio.")
        return f"{esc(a['zone'])}" + (f"  <span alpha='55%'>{esc(a['part'])}</span>" if a["part"] else ""), lines
    lines.append(f"{esc(trust_text(r))} · {c['channel']} ({c['mhz']:.3f} MHz), {ago(c['ts'])}. "
                 "The words and the recording are on the Weather page.")
    return f"{esc(a['zone'])}" + (f"  <span alpha='55%'>{esc(a['part'])}</span>" if a["part"] else ""), lines
