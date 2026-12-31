"""SDR page: RTL-SDR / HackRF / Malachite receiver jobs, listening, waterfall, sensors, transmit, PortaPack remote."""
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time

import cairo
import numpy as np
from gi.repository import GLib, Gtk

import malachite
import radios
import portapack
import sdr_jobs
import sigmarks
import soundfeed
import sdrtx
import upright
from icons import FONT
from radio import wait_for_port
from sdr_banks import MODES, guess_mode
from sdr_jobs import SDR_MODE
from sdr_ui import SdrTools
from ui import (L, ago, button, card, channel_button, clear, dropdown, esc, hbox, keyboard_on_focus, let_go_with_window, page_grid,
                row, scrolled, spawn, steady, toggle_group, vbox)

JOBS = [("off", "Off"), ("aircraft", "Aircraft"), ("ships", "Ships"), ("aprs", "APRS"), ("sensors", "Sensors")]
LISTEN_PRESETS = [  # label, Hz, mode
    ("Marine 16", 156_800_000, "fm"), ("Marine 9", 156_450_000, "fm"), ("Marine 68", 156_425_000, "fm"),
    ("Marine wx 21B", 161_650_000, "fm"), ("Marine wx 83B", 161_775_000, "fm"), ("2 m call", 146_520_000, "fm"),
    ("70 cm call", 446_000_000, "fm"), ("Air guard", 121_500_000, "am"), ("FM radio", 98_100_000, "wbfm"),
    ("FRS/GMRS 1", 462_562_500, "fm"), ("CB 19", 27_185_000, "am"), ("20 m SSB", 14_230_000, "usb")]
AROUND = {"hackrf": (10, 20000), "rtlsdr": (1.0, 4000), "malachite": (0.074, 400)}        # MHz to each side, bin Hz
SPECTRUM = [  # label, lo MHz, hi MHz, bin Hz (HackRF sweeps in 20 MHz steps; RTL in ~2 MHz; Malachite in 0.15 MHz)
    ("2 m", 144, 148, 5000), ("Marine VHF", 155, 163, 10000), ("70 cm", 420, 450, 10000),
    ("FM broadcast", 88, 108, 50000), ("Air band", 118, 137, 10000), ("ISM 433", 432, 436, 5000),
    ("Whole HackRF 1–6000", 1, 6000, 1_000_000), ("Around the frequency", None, None, None)]
DECODER_APPS = [  # label, desktop id / command, what to use it for
    ("fldigi", "fldigi", "HF NAVTEX, weather fax, RTTY, PSK31, Olivia"),
    ("JS8Call", "js8call", "JS8 from the SDR"),
    ("QSSTV", "qsstv", "Slow-scan TV pictures (ISS events, 14.230)"),
    ("SatDump", "satdump-ui", "Meteor weather-satellite pictures (record a pass)")]
TX_PRESETS = [("APRS", 144_390_000), ("2 m call", 146_520_000), ("70 cm call", 446_000_000)]
PTT_HOLD_MS = 300       # a touch must last this long to transmit, so scrolling past the button can't


def _make_lut():
    stops = [(0.0, (8, 10, 22)), (0.18, (14, 30, 80)), (0.38, (20, 90, 170)), (0.55, (30, 190, 200)),
             (0.70, (250, 220, 80)), (0.86, (255, 120, 30)), (1.0, (255, 245, 235))]
    lut = np.zeros((256, 4), dtype=np.uint8)
    xs = np.linspace(0, 1, 256)
    for c in range(3):
        lut[:, 2 - c] = np.interp(xs, [p for p, _ in stops], [col[c] for _, col in stops])  # BGRA
    lut[:, 3] = 255
    return lut


LUT = _make_lut()


class Waterfall(Gtk.DrawingArea):
    """Live spectrum (top) + waterfall (below) from hackrf_sweep / rtl_power / malachite.py CSV."""

    def __init__(self):
        super().__init__(content_height=430, hexpand=True)
        self.rows = []      # list of np arrays (dB)
        self.lo = self.hi = 0
        self.proc = None
        self.ending = None      # the thread that waits for the last sweep to let go of the SDR
        self.status = "stopped"
        self.lock = threading.Lock()
        self.peak = None
        self.hold = None
        self.tuned = None
        self.on_tune = None
        self.finder = sigmarks.Finder()
        self.set_draw_func(self.draw)
        g = Gtk.GestureClick()
        g.connect("released", self.on_click)
        self.add_controller(g)

    def start(self, device, lo_mhz, hi_mhz, bin_hz):
        self.stop()
        self.lo, self.hi = lo_mhz * 1e6, hi_mhz * 1e6
        self.asked = device, lo_mhz, hi_mhz, bin_hz
        self.finder = sigmarks.Finder()
        self.rows = []
        self.hold = None
        self.peak = None
        if device == "hackrf":
            cmd = ["hackrf_sweep", "-f", f"{lo_mhz}:{max(hi_mhz, lo_mhz + 20)}", "-w", str(bin_hz), "-l", "32",
                   "-g", "24"]
        elif device == "malachite":
            cmd = ["python3", "-I", malachite.__file__, "sweep", str(self.lo), str(self.hi), str(bin_hz)]
        else:
            cmd = ["rtl_power", "-f", f"{lo_mhz}M:{hi_mhz}M:{bin_hz}", "-i", "1", "-g", "40", "-"]
        try:
            self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        except OSError as e:
            self.status = f"can't start: {e}"
            return
        self.status = f"sweeping {lo_mhz:g}–{hi_mhz:g} MHz"
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()

    def stop(self):
        """Ends the sweep. Returns at once; ended() waits until the SDR is free."""
        proc, self.proc = self.proc, None
        self.status = "stopped"
        if proc:
            proc.terminate()

            def wait():
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            self.ending = threading.Thread(target=wait, daemon=True)
            self.ending.start()

    def ended(self):
        if self.ending:
            self.ending.join()

    def _read(self, proc):
        seg = {}
        last_lo = None
        shown = 0
        for line in proc.stdout:
            parts = line.strip().split(",")
            if len(parts) < 7:
                continue
            try:
                hz_lo = float(parts[2])
                step = float(parts[4])
                vals = [float(x) for x in parts[6:] if x.strip() not in ("", "nan", "-nan")]
            except ValueError:
                continue
            # a new sweep started: show the last ones (the strongest of each), 10 times a second at most
            if last_lo is not None and hz_lo <= last_lo and seg and time.monotonic() - shown > 0.1:
                shown = time.monotonic()
                self._emit(seg)
                seg = {}
            last_lo = hz_lo
            for i, v in enumerate(vals):
                hz = hz_lo + i * step
                seg[hz] = max(v, seg.get(hz, v))
        if self.proc is proc:
            self.status = "device busy or not found"
        GLib.idle_add(self.queue_draw)

    def came(self):
        """A row has come; the lock is held."""

    def _emit(self, seg):
        n = 600
        f = np.array([k for k in sorted(seg) if self.lo <= k < self.hi])
        if len(f) < 2:
            return
        d = np.array([seg[k] for k in f])
        edges = np.linspace(self.lo, self.hi, n + 1)
        idx = np.clip(np.searchsorted(edges, f) - 1, 0, n - 1)
        out = np.full(n, np.nan)
        for i, v in zip(idx, d):
            if np.isnan(out[i]) or v > out[i]:
                out[i] = v
        # fill gaps
        good = ~np.isnan(out)
        if good.sum() < 2:
            return
        out = np.interp(np.arange(n), np.flatnonzero(good), out[good])
        with self.lock:
            self.rows.append(out)
            self.rows = self.rows[-210:]
            self.came()
            self.hold = out.copy() if self.hold is None or len(self.hold) != n else np.maximum(self.hold - 0.4, out)
            recent = np.max(np.array(self.rows[-20:]), axis=0)
            k = int(np.argmax(recent))
            if recent[k] - np.median(recent) > 10:
                self.peak = (edges[k] + (edges[1] - edges[0]) / 2, recent[k])
            else:
                self.peak = None
        self.finder.add(out, self.lo, self.hi)
        GLib.idle_add(self.queue_draw)

    def draw(self, area, cr, w, h):
        # card-like background
        cr.set_source_rgb(0.035, 0.045, 0.06)
        cr.paint()
        with self.lock:
            rows = list(self.rows)
            hold = None if self.hold is None else self.hold.copy()
        cr.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        if not rows:
            cr.set_source_rgba(1, 1, 1, 0.45)
            cr.set_font_size(16)
            for i, t in enumerate(("Pick a range and press Start.",
                                   "Tap the waterfall to listen to that frequency.")):
                e = cr.text_extents(t)
                cr.move_to((w - e.width) / 2, h / 2 - 8 + i * 24)
                cr.show_text(t)
            return
        recent = np.concatenate(rows[-60:])
        floor = float(np.percentile(recent, 20))
        top = max(float(np.percentile(recent, 99.8)) + 4, floor + 25)
        axis_h = 22
        spec_h = int(h * 0.36)
        n = len(rows[-1])
        # --- spectrum panel
        y0, y1 = axis_h, spec_h
        def ypos(v):
            return y1 - (np.clip(v, floor - 5, top) - (floor - 5)) / (top - floor + 5) * (y1 - y0 - 6)
        cr.set_line_width(1)
        cr.set_font_size(11.5)
        step = 10 if top - floor < 60 else 20
        db = (int(floor) // step) * step
        while db <= top:
            if db >= floor - 5:
                y = float(ypos(db))
                cr.set_source_rgba(1, 1, 1, 0.07)
                cr.move_to(0, y)
                cr.line_to(w, y)
                cr.stroke()
                cr.set_source_rgba(1, 1, 1, 0.35)
                cr.move_to(4, y - 3)
                cr.show_text(f"{db}")
            db += step
        sm = np.convolve(np.pad(rows[-1], 1, mode="edge"), np.ones(3) / 3, mode="valid")
        xs = np.linspace(0, w, n)
        ys = ypos(sm)
        grad = cairo.LinearGradient(0, y0, 0, y1)
        grad.add_color_stop_rgba(0, 1, 0.67, 0.25, 0.45)
        grad.add_color_stop_rgba(1, 1, 0.67, 0.25, 0.02)
        cr.move_to(0, y1)
        for x, y in zip(xs, ys):
            cr.line_to(x, y)
        cr.line_to(w, y1)
        cr.close_path()
        cr.set_source(grad)
        cr.fill()
        if hold is not None:
            cr.set_source_rgba(1, 1, 1, 0.28)
            cr.set_line_width(1)
            for i, (x, y) in enumerate(zip(xs, ypos(hold))):
                (cr.move_to if i == 0 else cr.line_to)(x, y)
            cr.stroke()
        cr.set_source_rgb(1, 0.72, 0.32)
        cr.set_line_width(1.6)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        for i, (x, y) in enumerate(zip(xs, ys)):
            (cr.move_to if i == 0 else cr.line_to)(x, y)
        cr.stroke()
        # --- waterfall image (newest at top), colour-mapped through LUT
        wf_top = spec_h + 2
        wf_h = h - wf_top
        nrows = min(len(rows), 200)
        arr = np.array(rows[-nrows:][::-1])
        t = np.clip((arr - floor - 2) / (top - floor - 2), 0, 1) ** 0.85
        img = LUT[(t * 255).astype(np.uint8)]
        img = np.ascontiguousarray(img)
        surf = cairo.ImageSurface.create_for_data(memoryview(img), cairo.FORMAT_ARGB32, n, nrows, n * 4)
        cr.save()
        cr.rectangle(0, wf_top, w, wf_h)
        cr.clip()
        cr.translate(0, wf_top)
        cr.scale(w / n, wf_h / 200)
        cr.set_source_surface(surf, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_BILINEAR)
        cr.get_source().set_extend(cairo.EXTEND_PAD)
        cr.rectangle(0, 0, n, nrows)
        cr.fill()
        cr.restore()
        # divider + frequency ticks across both panels
        span = self.hi - self.lo
        cr.set_font_size(12)
        for k in range(1, 10):
            x = w * k / 10
            cr.set_source_rgba(1, 1, 1, 0.06)
            cr.move_to(x, axis_h)
            cr.line_to(x, h)
            cr.stroke()
        cr.set_source_rgba(0.035, 0.045, 0.06, 0.92)
        cr.rectangle(0, 0, w, axis_h)
        cr.fill()
        for k in range(0, 11, 2):
            f = self.lo + span * k / 10
            x = w * k / 10
            s_ = f"{f / 1e6:.3f}" if span < 20e6 else f"{f / 1e6:.1f}" if span < 200e6 else f"{f / 1e6:.0f}"
            e = cr.text_extents(s_)
            cr.set_source_rgba(1, 1, 1, 0.7)
            cr.move_to(min(max(3, x - e.width / 2), w - e.width - 3), 15)
            cr.show_text(s_)
        # peak marker
        if self.peak:
            pf, pv = self.peak
            px = (pf - self.lo) / span * w
            cr.set_source_rgba(1, 1, 1, 0.6)
            cr.set_dash([3, 3])
            cr.move_to(px, axis_h)
            cr.line_to(px, spec_h)
            cr.stroke()
            cr.set_dash([])
            lbl = f"{pf / 1e6:.4f} MHz  {pv:.0f} dB"
            cr.set_font_size(13)
            e = cr.text_extents(lbl)
            bx = min(max(4, px - e.width / 2 - 8), w - e.width - 20)
            cr.set_source_rgba(0, 0, 0, 0.65)
            cr.rectangle(bx, axis_h + 4, e.width + 16, 22)
            cr.fill()
            cr.set_source_rgb(1, 0.8, 0.45)
            cr.move_to(bx + 8, axis_h + 20)
            cr.show_text(lbl)
        # tuned marker
        if self.tuned and self.lo <= self.tuned <= self.hi:
            tx = (self.tuned - self.lo) / span * w
            cr.set_source_rgba(0.4, 0.85, 1, 0.9)
            cr.set_line_width(2)
            cr.move_to(tx, axis_h)
            cr.line_to(tx, h)
            cr.stroke()

    def on_click(self, g, n, x, y):
        if not self.rows or not self.on_tune:
            return
        f = self.lo + (self.hi - self.lo) * x / max(1, self.get_width())
        span = self.hi - self.lo
        step = 500 if span < 1e6 else 12_500 if span < 50e6 else 100_000
        self.tuned = round(f / step) * step
        self.queue_draw()
        self.on_tune(self.tuned)


class PortaMirror(Gtk.DrawingArea):
    """Mirror of the PortaPack screen; taps are forwarded as touches."""

    def __init__(self, app):
        super().__init__(content_width=360, content_height=480, hexpand=True)
        self.set_size_request(240, 320)
        self.app = app
        self.surface = None
        self.dims = (240, 320)
        self.set_draw_func(self.draw)
        g = Gtk.GestureClick()
        g.connect("released", self.on_tap)
        self.add_controller(g)

    def set_frame(self, rgb):
        h, w, _ = rgb.shape
        argb = np.zeros((h, w, 4), dtype=np.uint8)
        argb[..., 0] = rgb[..., 2]
        argb[..., 1] = rgb[..., 1]
        argb[..., 2] = rgb[..., 0]
        argb[..., 3] = 255
        self._buf = np.ascontiguousarray(argb)
        self.surface = cairo.ImageSurface.create_for_data(memoryview(self._buf), cairo.FORMAT_ARGB32, w, h, w * 4)
        self.dims = (w, h)
        self.queue_draw()

    def geom(self):
        w, h = self.get_width(), self.get_height()
        sw, sh = self.dims
        s = min(w / sw, h / sh)
        return s, (w - sw * s) / 2, (h - sh * s) / 2

    def draw(self, area, cr, w, h):
        cr.set_source_rgb(0.03, 0.03, 0.04)
        cr.paint()
        s, ox, oy = self.geom()
        if self.surface:
            cr.save()
            cr.translate(ox, oy)
            cr.scale(s, s)
            cr.set_source_surface(self.surface, 0, 0)
            cr.get_source().set_filter(cairo.FILTER_NEAREST)
            cr.paint()
            cr.restore()
        else:
            cr.set_source_rgba(1, 1, 1, 0.5)
            cr.select_font_face(FONT)
            cr.set_font_size(15)
            for i, t in enumerate(("PortaPack screen appears here when it's", "plugged in and running Mayhem.",
                                   "Tap the picture to tap the PortaPack.")):
                cr.move_to((w - cr.text_extents(t).width) / 2, h / 2 - 20 + i * 22)
                cr.show_text(t)
            return
        cr.set_source_rgba(1, 1, 1, 0.25)
        cr.set_line_width(2)
        cr.rectangle(ox, oy, self.dims[0] * s, self.dims[1] * s)
        cr.stroke()

    def on_tap(self, g, n, x, y):
        s, ox, oy = self.geom()
        px, py = (x - ox) / s, (y - oy) / s
        if 0 <= px < self.dims[0] and 0 <= py < self.dims[1]:
            self.app.pp_async(lambda: self.app.pp.touch(px, py), refresh=True)


class SdrPage(SdrTools):
    # cm_radio.py makes a page for each part.
    SDR_PAGES, TX_PAGE, DECODE_PAGE, PORTAPACK_PAGE = ("sdr",), "sdr", "sdr", "sdr"

    def build_sdr_page(self):
        self.sdr_tools_init()
        self.pp = portapack.PortaPack()
        self.tx = None              # the transmission that is on the air
        self.ptt_timer = None
        self.ptt_on = False         # talking, by holding the button
        self.sensors = {}
        g = page_grid()
        # ---------------- devices & receiver job
        self.sdr_devs = L("", "body")
        self.radio_box = self.radio_choices()
        self.sdr_job = toggle_group([JOBS[0], ("rounds", "Scheduled"), *JOBS[1:]], None, self.on_job_pick)
        self.rounds_box = self.rounds_choices()
        GLib.timeout_add_seconds(10, steady(self.rounds_tick))
        GLib.timeout_add_seconds(10, steady(self.tips_tick))
        self._sdr_job_updating = False
        self.sdr_asking = False
        self.mal_mirror = Gtk.Switch(active=bool(self.settings.get("malachite_mirrored")), valign=Gtk.Align.CENTER)
        self.mal_mirror.connect("notify::active", lambda s, _p: (self.settings.__setitem__("malachite_mirrored", s.get_active()), self.save_settings()))
        self.mal_row = hbox(L("Malachite: spectrum is mirrored", "body"), self.mal_mirror)
        self.mal_row.set_visible(False)
        self.sdr_job_lbl = L("", "row-sub")
        g.attach(card("Receivers", self.sdr_devs, L("Which radio does what", "caption"), self.radio_box, self.mal_row,
                      L("Background job", "caption"), self.sdr_job, self.sdr_job_lbl, self.rounds_box,
                      L("Aircraft and ships show on the Map; APRS feeds the APRS layer; Sensors decodes "
                        "433/315 MHz weather stations and tire-pressure sensors.", "row-sub"),
                      icon="settings_input_antenna"), 0, 0, 1, 1)
        # ---------------- listen
        self.ls_freq = keyboard_on_focus(Gtk.Entry(placeholder_text="Frequency MHz", hexpand=True), self)
        self.ls_mod = dropdown([m.upper() for m in MODES])
        fb = Gtk.FlowBox(max_children_per_line=4, min_children_per_line=3, selection_mode=Gtk.SelectionMode.NONE,
                         homogeneous=True, column_spacing=6, row_spacing=6)
        for lbl, f, m in LISTEN_PRESETS:
            fb.append(channel_button(lbl, f, lambda f=f, m=m: self.on_listen(f, m)))
        self.ls_lbl = L("", "row-sub")
        self.audio_route = toggle_group([("speaker", "Speaker"), ("apps", "Decoder apps"), ("both", "Both")],
                                        self.settings.get("sdr_audio", "speaker"),
                                        lambda a: a and (self.settings.__setitem__("sdr_audio", a),
                                                         self.save_settings()))
        g.attach(card("Listen", hbox(self.ls_freq, self.ls_mod,
                                     button("Play", lambda: self.on_listen(None, None), "big accent-btn",
                                            "play_arrow-fill"),
                                     button("Stop", lambda: self.on_sdr_job("off"), "big",
                                            "stop-fill")),
                      fb, self.sdr_listen_extras(), self.rewind_row(), hbox(L("Audio to", "body", wrap=False), self.audio_route),
                      button("What signal is this?", self.open_signals, "big", "help"),
                      self.ls_lbl, icon="volume_up"), 0, 1, 1, 1)
        # ---------------- spectrum
        self.wf = self.make_waterfall()
        self.wf.on_tune = self.on_wf_tune
        self.wf_range = dropdown([s[0] for s in SPECTRUM], 0)
        self.wf_lbl = L("", "row-sub")
        g.attach(card("Spectrum & waterfall", hbox(self.wf_range,
                                                   button("Start", self.on_wf_start, "big accent-btn"),
                                                   button("Stop", self.on_wf_stop, "big"),
                                                   button("Save", self.on_wf_save, "big", "star")),
                      self.wf, self.wf_lbl, icon="graphic_eq"), 1, 0, 1, 2)
        # ---------------- filters, memory banks, recordings, scanner (sdr_ui.SdrTools)
        g.attach(self.sdr_filter_card(), 0, 2, 1, 1)
        g.attach(self.sdr_bank_card(), 1, 2, 1, 2)
        g.attach(self.sdr_rec_card(), 0, 3, 1, 1)
        g.attach(self.sdr_scan_card(), 0, 4, 1, 1)
        g.attach(self.sdr_hits_card(), 1, 4, 1, 1)
        # ---------------- transmit (HackRF)
        self.tx_freq = keyboard_on_focus(Gtk.Entry(placeholder_text="TX frequency MHz", hexpand=True), self)
        self.tx_freq.set_text(f"{self.settings.get('tx_freq', 144_390_000) / 1e6:.4f}")
        txp = Gtk.FlowBox(max_children_per_line=3, selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                          column_spacing=6, row_spacing=6)
        for lbl, f in TX_PRESETS:
            txp.append(channel_button(lbl, f, lambda f=f: self.tx_freq.set_text(f"{f / 1e6:.4f}")))
        self.tx_gain = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 47, 1)
        self.tx_gain.set_value(self.settings.get("tx_gain", 20))
        self.tx_gain.set_hexpand(True)
        self.tx_amp = Gtk.Switch(active=False, valign=Gtk.Align.CENTER)
        self.tx_cw = keyboard_on_focus(Gtk.Entry(placeholder_text="CW text (your call is added)", hexpand=True), self)
        self.tx_cw.set_text("CQ CQ")
        self.ptt_btn = self.ptt_key()
        self.tx_lbl = L("", "row-sub")
        self.tx_stop_btn = button("STOP TX", self.tx_stop, "big danger-btn", "stop-fill")
        self.tx_stop_btn.set_sensitive(False)
        tone_secs = Gtk.SpinButton.new_with_range(1, 120, 1)
        tone_secs.set_value(5)
        self.tone_secs = tone_secs
        self.tx_test_row = hbox(button("Carrier", lambda: self.on_tx_tone(True), "big"),
                                button("1 kHz tone (FM)", lambda: self.on_tx_tone(False), "big"),
                                tone_secs, L("s", "dim", wrap=False), spacing=8)
        g.attach(card("Transmit — HackRF",
                      self.tx_test_row,
                      hbox(self.tx_freq, L("MHz", "dim", wrap=False)), txp,
                      hbox(L("Power", "body", wrap=False), self.tx_gain, L("Amp", "body", wrap=False), self.tx_amp),
                      hbox(button("Send APRS position", self.on_tx_aprs, "big", "location_on"),
                           button("Send CW", self.on_tx_cw, "big"), homogeneous=True),
                      self.tx_cw, hbox(self.ptt_btn, self.tx_stop_btn, homogeneous=True), self.tx_lbl,
                      L("Any frequency 1 MHz–6 GHz. Off the ham bands, use a dummy load. The HackRF has strong "
                        "harmonics: band-pass filter before any antenna.", "row-sub"),
                      icon="mic"), 0, 5, 1, 1)
        # ---------------- PortaPack remote
        self.pp_mirror = self.make_mirror()
        self.pp_live = True
        pp_live = self.pp_live_switch = Gtk.Switch(active=True, valign=Gtk.Align.CENTER)
        pp_live.connect("notify::active", lambda s, _p: setattr(self, "pp_live", s.get_active()))
        self.pp_lbl = L("", "row-sub")
        nav = self.pp_keys = Gtk.Grid(column_spacing=6, row_spacing=6, column_homogeneous=True)
        for (lbl, name, c, r_) in (("keyboard_arrow_up", "up", 1, 0), ("keyboard_arrow_left", "left", 0, 1), ("OK", "select", 1, 1),
                                   ("keyboard_arrow_right", "right", 2, 1), ("keyboard_arrow_down", "down", 1, 2),
                                   ("rotate_left", "ccw", 0, 2), ("rotate_right", "cw", 2, 2)):
            nav.attach(button(*(lbl, None) if lbl == "OK" else (None, None), "big", None if lbl == "OK" else lbl),
                       c, r_, 1, 1)
        self.pp_apps = Gtk.DropDown.new_from_strings(["(apps load when connected)"])
        self.pp_apps.set_hexpand(True)
        self.pp_text = keyboard_on_focus(Gtk.Entry(placeholder_text="Type into PortaPack", hexpand=True), self)
        self.pp_text.connect("activate", lambda e: (self.pp_async(lambda t=e.get_text(): self.pp.type_text(t),
                                                                  refresh=True), e.set_text("")))
        side = vbox(nav,
                    hbox(self.pp_apps, button("Open", self.on_pp_app, "big")),
                    self.pp_text,
                    button("Send GPS & time to PortaPack", self.on_pp_sync, "big", "satellite_alt"),
                    button("Switch to HackRF mode", self.on_pp_hackrf, "big"),
                    hbox(L("Live screen", "body", hexpand=True), pp_live),
                    self.pp_lbl, spacing=8, hexpand=True)
        g.attach(card("PortaPack (Mayhem) remote", hbox(self.pp_mirror, side, spacing=14),
                      icon="smartphone"), 0, 6, 2, 1)
        # ---------------- sensors
        self.sens_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.sens_list.add_css_class("rows")
        g.attach(card("Sensors heard (433 / 315 MHz)", self.sens_list, icon="sensors"),
                 1, 5, 1, 1)
        # ---------------- decoders
        self.dec_freq = keyboard_on_focus(Gtk.Entry(placeholder_text="MHz (radiosonde / digital / FM)",
                                                    hexpand=True), self)
        self.dec_freq.set_text("403.000")
        dgrid = Gtk.FlowBox(max_children_per_line=3, min_children_per_line=2, selection_mode=Gtk.SelectionMode.NONE,
                            homogeneous=True, column_spacing=6, row_spacing=6)
        for lbl, job, needs in (("ACARS (aircraft text)", "acars", False), ("VDL2 (aircraft data)", "vdl2", False),
                                ("Weather balloon", "sonde", True), ("Digital voice", "digital", True),
                                ("FM + station info", "rds", True)):
            dgrid.append(button(lbl, lambda j=job, n=needs: self.on_decoder(j, n), "pill"))
        apps = Gtk.FlowBox(max_children_per_line=3, min_children_per_line=2, selection_mode=Gtk.SelectionMode.NONE,
                           homogeneous=True, column_spacing=6, row_spacing=6)
        for lbl, cmd, why in DECODER_APPS:
            b = button(lbl, lambda c=cmd: self.on_decoder_app(c), "big")
            b.set_tooltip_text(why)
            apps.append(b)
        g.attach(card("Decoders", dgrid, hbox(L("Frequency", "body", wrap=False), self.dec_freq), apps,
                      L("Weather balloon = Vaisala RS41 sondes on 400–406 MHz (find the signal on the waterfall). "
                        "Digital voice = unencrypted DMR, P25, NXDN, dPMR, D-STAR, YSF. "
                        "The app buttons open decoder programs: set their sound input "
                        "to “Monitor of SDR Audio” and choose Audio to → Decoder apps when listening.", "row-sub"),
                      icon="memory"), 0, 7, 1, 1)
        self.decoded = []
        self.rds_ps = self.rds_rt = ""      # FM station name and text
        self.sdr_dec_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.sdr_dec_list.add_css_class("rows")
        g.attach(card("Decoded messages", self.sdr_dec_list, icon="sms"), 1, 7, 1, 1)
        # ---------------- satellites
        self.sat_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.sat_list.add_css_class("rows")
        self.sat_lbl = L("", "row-sub")
        g.attach(card("Satellite passes (next 24 h)", self.sat_list, self.sat_lbl,
                      button("Show satellites on map", lambda: (self.set_layer("sats", True), self.go_page("map")),
                             "big"), icon="satellite_alt"), 0, 8, 2, 1)
        threading.Thread(target=self.udp_loop, args=(1434, self.on_decoded), daemon=True).start()
        threading.Thread(target=self.udp_loop, args=(1433, self.on_sensor), daemon=True).start()
        threading.Thread(target=self.pp_loop, daemon=True).start()
        return scrolled(g)

    # ------------------------------------------------------------------ which radio does what
    def radio_choices(self):
        """A line for every task: its name, who would do it now, and the choice."""
        self.radio_now = {}
        box = vbox(spacing=6)
        for task, (name, _who) in radios.TASKS.items():
            now = self.radio_now[task] = L("", "sm", wrap=False)
            keys = self.radio_choice(task)
            box.append(upright.Columns(vbox(L(name, "body", wrap=False), now, spacing=0, hexpand=True),
                                       keys if isinstance(keys, Gtk.DropDown) else upright.SideList(keys), spacing=14, phone_only=True, narrow=6))
        sw = Gtk.Switch(active=self.settings.get("radio_others", True), valign=Gtk.Align.CENTER)
        sw.connect("notify::active", lambda s, _p: (self.settings.__setitem__("radio_others", s.get_active()), self.save_settings(), self.show_radio_choices(self.radios_there())))
        box.append(hbox(L("Another one takes over when it isn't there", "body", hexpand=True), sw, spacing=10))
        return box

    def radio_choice(self, task):
        """Keys, or a list when there are too many radios for keys."""
        o, now = radios.options(task), radios.choice(self.settings, task)
        if len(o) <= 8:
            return toggle_group([(r, n if len(n) <= 16 else n[:15] + "…") for r, n in o], now, lambda r: r and self.on_radio_choice(task, r))
        return dropdown([n for _r, n in o], list(dict(o)).index(now), lambda i: self.on_radio_choice(task, o[i][0]))

    def on_radio_choice(self, task, r):
        self.settings.setdefault("radios", {})[task] = r
        self.save_settings()
        self.show_radio_choices(self.radios_there())

    def show_radio_choices(self, there):
        for task, l in self.radio_now.items():
            want = radios.choice(self.settings, task)
            r, _why = radios.pick(task, want, there, others=self.settings.get("radio_others", True))
            l.set_text("asks you" if want == "ask" and len(radios.able(task, there)) > 1 else f"now {radios.named(r)}" if r else "nothing there for it")

    # ------------------------------------------------------------------ receiver jobs
    def run_sdr(self, args, done=None):
        def work():
            env = dict(os.environ, SDR_AUDIO=self.settings.get("sdr_audio", "speaker"))
            return subprocess.run([SDR_MODE] + args, capture_output=True, text=True, env=env)
        self.sdr_change(work, done)

    def on_job_pick(self, job):
        """The key for what the receiver does in the background."""
        if not job or self._sdr_job_updating:
            return
        if job == "rounds":
            self.rounds_set(True)
            return
        if self.rounds_on():
            self.rounds_set(False)
        self.on_sdr_job(job)

    def on_sdr_job(self, job):
        if job == "off" and self.rounds_making():           # Stop, while the user wasn't using the receiver: that means the rounds
            self.rounds_set(False)
            self.toast("The receiver doesn't follow the schedule any more.")
        dev = "auto" if job == "off" else self.radio_for("follow", job=job)
        if not dev:
            self.sdr_no_dev(self.sdr_job_lbl)
            self.refresh_sdr_page()             # the key goes back to what is running
            return
        self.flat_end()
        if dev in radios.connected:
            self.flat_begin(job, dev)
            return
        self.sdr_job_lbl.set_text("Switching…")

        def done(r):
            if r.returncode == 2:
                self.toast(r.stdout.strip())
            elif job in ("aircraft", "ships", "aprs"):
                self.set_layer(job, True)
        self.run_sdr([job, dev], done)

    flat_feed = flat_job = None

    def flat_begin(self, job, dev):
        """Ships or APRS out of a connected radio's own sound. The receivers here stay free."""
        r, gone = self.cx_radio(dev), soundfeed.missing(job)
        if not r or gone:
            self.toast(f"{gone} isn't installed. Run Dashboard's install.sh again, it offers it." if gone else f"{radios.The(dev)} isn't connected.")
            self.refresh_sdr_page()
            return
        self.cx_tune(dev, soundfeed.FLAT[job][0], "fm")
        self.flat_feed, self.flat_job = soundfeed.SoundFeed(lambda rate: soundfeed.flat_command(job, rate), r, flat=True), job
        r.want("flat", [{"stream": "sound", "flat": True}])
        self.set_layer(job, True)
        self.refresh_sdr_page()

    def flat_end(self):
        if self.flat_feed:
            f, self.flat_feed = self.flat_feed, None
            f.radio.want("flat", [])
            f.end()

    def on_listen(self, f, m, dev=None):
        """Listen through rx_fm + the live noise filters (sdr_ui.sdr_listen). f=None: use the typed frequency."""
        if f is None:
            try:
                f = int(round(float(self.ls_freq.get_text().replace(",", ".")) * 1e6))
            except ValueError:
                self.toast("Type a frequency in MHz, e.g. 156.800")
                return
            m = MODES[self.ls_mod.get_selected()]
        self.sdr_listen(int(f), m, dev=dev)

    # ------------------------------------------------------------------ decoders
    def on_decoder(self, job, needs_freq):
        f = None
        if needs_freq:
            try:
                f = int(round(float(self.dec_freq.get_text().replace(",", ".")) * 1e6))
            except ValueError:
                self.toast("Type the frequency in MHz first.")
                return
        dev = self.radio_for("follow", f, job)
        if not dev:
            self.sdr_no_dev()
            return
        args = [job, dev] + ([str(f)] if f else [])

        def done(r):
            if r.returncode == 2:
                self.toast(r.stdout.strip())
            else:
                self.toast({"acars": "Decoding ACARS on 130.025–131.550 MHz",
                            "vdl2": "Decoding VDL2 around 136.9 MHz",
                            "sonde": "Listening for RS41 weather balloons — they show on the map",
                            "digital": "Digital voice decoder running",
                            "rds": "FM with station info (RDS)"}.get(job, job))
                if job == "sonde":
                    self.set_layer("sondes", True)
        self.run_sdr(args, done)

    def on_decoder_app(self, cmd):
        if not shutil.which(cmd):
            self.toast(f"{cmd} isn't installed yet.")
            return
        spawn([cmd])
        self.toast("Set its audio input to “Monitor of SDR Audio”, then Listen with Audio to → Decoder apps.")

    def udp_loop(self, port, handle):
        """Give every message that a decoder sends to this port to handle(text)."""
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        wait_for_port(s, "127.0.0.1", port, lambda _msg: None)
        while True:
            data, _ = s.recvfrom(65535)
            try:
                handle(data.decode("utf-8", "replace"))
            except Exception:           # damaged on the air: one bad message must not end reception
                continue

    def on_decoded(self, text):
        m = json.loads(text)
        src = m.get("_src") or ("vdl2" if "vdl2" in m else "acars" if ("app" in m or "label" in m) else "?")
        now = time.time()
        if src == "sonde" and m.get("lat") is not None:
            sid = str(m.get("id", "?"))
            sd = self.sondes.get(sid, {"id": sid, "track": []})
            sd.update({"lat": m["lat"], "lon": m["lon"], "alt": m.get("alt", 0), "vel_v": m.get("vel_v", 0),
                       "type": m.get("type", "RS41"), "freq": m.get("_freq", 0), "ts": now,
                       "temp": m.get("temp"), "humidity": m.get("humidity")})
            sd["track"] = (sd["track"] + [(m["lat"], m["lon"])])[-600:]
            self.sondes[sid] = sd
            text = f"{sid} {m.get('alt', 0):,.0f} m {m.get('vel_v', 0):+.1f} m/s"
            if m.get("temp") is not None:
                text += f" · {m['temp']:.1f} °C"
        elif src == "acars":
            text = " ".join(str(x) for x in (m.get("flight") or m.get("tail") or "", m.get("label", ""),
                                             (m.get("text") or "")[:120]) if x)
        elif src == "vdl2":
            av = m.get("vdl2", {}).get("avlc", {})
            acars = av.get("acars", {})
            text = " ".join(str(x) for x in (av.get("src", {}).get("addr", ""), acars.get("flight", ""),
                                             acars.get("msg_text", "")[:120]) if x) or "VDL2 frame"
        elif src == "rds":
            self.rds_ps = m.get("ps") or self.rds_ps
            self.rds_rt = m.get("radiotext") or self.rds_rt
            return
        else:
            text = m.get("text") or json.dumps(m)[:160]
        self.decoded = (self.decoded + [(now, src, text)])[-200:]

    def fill_decoded(self):
        sig = (len(self.decoded), self.decoded[-1][0] if self.decoded else 0)
        if sig == getattr(self, "_decoded_seen", None):
            return
        self._decoded_seen = sig
        clear(self.sdr_dec_list)
        for ts, src, text in reversed(self.decoded[-30:]):
            self.sdr_dec_list.append(row(f"<b>{esc(src.upper())}</b>  <span alpha='55%'>{ago(ts)}</span>",
                                     esc(text)))
        if not self.decoded:
            self.sdr_dec_list.append(row("<span alpha='60%'>Nothing decoded yet</span>",
                                     "Start a decoder on the left. ACARS and VDL2 need aircraft within range "
                                     "(best near airports and under air routes)."))

    # ------------------------------------------------------------------ satellites
    # ------------------------------------------------------------------ spectrum
    def on_wf_start(self):
        lbl, lo, hi, b = SPECTRUM[self.wf_range.get_selected()]
        dev = self.sdr_dev()
        if not dev:
            self.sdr_no_dev(self.wf_lbl)
            return
        if lo is None:
            try:
                mid = float(self.ls_freq.get_text().replace(",", "."))
            except ValueError:
                self.toast("Set a frequency under Listen first.")
                return
            side, b = AROUND[dev]
            lo, hi = (max(1, int(mid - side)), int(mid + side)) if dev == "hackrf" else (mid - side, mid + side)
        why = sdr_jobs.can_receive(dev, lo * 1e6) or sdr_jobs.can_receive(dev, hi * 1e6)
        if why:
            self.toast(why)
            return
        if dev == "malachite" and hi - lo > 12:
            secs = len(malachite.sweep_plan(lo * 1e6, hi * 1e6, malachite.RATE)[0]) * 0.45
            self.toast(f"The Malachite sees 0.15 MHz at a time: one sweep of that range would take {secs:.0f} s. Choose a smaller one.")
            return
        if dev == "rtlsdr" and hi - lo > 300:
            self.toast("That range is for the HackRF; the RTL-SDR would take minutes per sweep.")
            return

        def go(_r=None):
            self.wf.start(dev, lo, hi, b)
            self.wf_lbl.set_text(f"{lbl}: {self.wf.status} on the {sdr_jobs.DEVICES[dev]}")
        self.run_sdr(["off"], go)

    def wf_again(self):
        """The sweep that was interrupted goes on, with what it showed."""
        def go(_r=None):
            rows, finder = self.wf.rows, self.wf.finder
            self.wf.start(*self.wf.asked)
            self.wf.rows, self.wf.finder = rows, finder
        self.run_sdr(["off"], go)

    def on_wf_tune(self, f):
        m = guess_mode(f)
        self.toast(f"Listening on {f / 1e6:.4f} MHz {m.upper()} (sweep paused — press Start to resume)")
        self.on_listen(int(f), m)

    def on_wf_stop(self):
        self.wf.stop()
        self.wf_lbl.set_text("Stopped.")

    # ------------------------------------------------------------------ transmit
    def tx_params(self):
        try:
            f = int(round(float(self.tx_freq.get_text().replace(",", ".")) * 1e6))
        except ValueError:
            raise sdrtx.TxRefused("Type the TX frequency in MHz.")
        self.settings["tx_freq"] = f
        self.settings["tx_gain"] = int(self.tx_gain.get_value())
        if "hackrf" not in portapack.usb_state():
            raise sdrtx.TxRefused("HackRF not in SDR mode — plug it in and choose HackRF mode on the PortaPack.")
        call = self.settings.get("callsign") or ""
        if sdrtx.is_placeholder(call):
            call = "N0CALL"
        return f, int(self.tx_gain.get_value()), self.tx_amp.get_active(), call

    def tx_async(self, fn, label):
        """Transmit in the background: fn(transmission, callsign) -> (ok, message)."""
        if self.tx:
            self.toast("Already transmitting. Tap STOP TX first.")
            return
        try:
            f, gain, amp, call = self.tx_params()
            tx = sdrtx.Transmission(f, gain, amp)
        except sdrtx.TxRefused as e:
            self.toast(str(e))
            self.tx_lbl.set_text(str(e))
            return
        self.tx = tx
        self.tx_stop_btn.set_sensitive(True)
        self.tx_lbl.set_text(f"Transmitting {label} on {f / 1e6:.4f} MHz…")
        free = self.sdr_change(lambda: subprocess.run([SDR_MODE, "off"], capture_output=True), for_tx=True)

        def work():
            free.join()                 # the receiver has let go of the HackRF
            try:
                ok, msg = fn(tx, call)
            except Exception as e:
                ok, msg = False, str(e) or type(e).__name__
            GLib.idle_add(self.tx_done, ok, msg)
        threading.Thread(target=work, daemon=True).start()

    def tx_done(self, ok, msg):
        self.tx = None
        self.tx_stop_btn.set_sensitive(False)
        self.ptt_btn.set_label("HOLD TO TALK (FM)")
        self.tx_lbl.set_text(msg if ok else f"TX failed: {msg}")
        self.toast((msg if ok else f"TX failed: {msg}")[:90])
        return False

    def tx_stop(self):
        if self.tx:
            self.tx.stop()

    def on_tx_tone(self, carrier):
        secs = self.tone_secs.get_value()
        self.tx_async(lambda tx, _call: sdrtx.send_tone(tx, secs, 1000, carrier),
                      f"{'a carrier' if carrier else 'a 1 kHz tone'} for {secs:.0f} s")

    def on_tx_aprs(self):
        if not self.me:
            self.toast("No GPS position to send.")
            return
        lat, lon = self.me
        self.tx_async(lambda tx, call: sdrtx.send_aprs(tx, call, lat, lon, "Dashboard"), "APRS position")

    def on_tx_cw(self):
        text = self.tx_cw.get_text().strip() or "CQ"
        self.tx_async(lambda tx, call: sdrtx.send_cw(tx, call, text), "CW")

    def ptt_key(self):
        b = Gtk.Button(label="HOLD TO TALK (FM)", css_classes=["big", "danger-btn"])
        g = Gtk.GestureClick()
        g.connect("pressed", self.on_ptt_down)
        g.connect("end", lambda *a: self.on_ptt_up())           # however the touch ends
        g.connect("cancel", lambda *a: self.on_ptt_up())
        b.add_controller(g)
        b.connect("unmap", lambda *_: self.on_ptt_up())         # and when another page or another window comes in between
        let_go_with_window(b, self.on_ptt_up)
        return b

    def on_ptt_down(self, gesture, *_):
        def talk():
            self.ptt_timer = None
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)       # moving the finger no longer scrolls
            self.tx_async(lambda tx, _call: sdrtx.send_voice(tx), "voice (give your callsign)")
            if self.tx:
                self.ptt_btn.set_label("ON AIR — release to stop")
                self.ptt_on = True
            return False
        if not self.tx and not self.ptt_timer:
            self.ptt_timer = GLib.timeout_add(PTT_HOLD_MS, talk)

    def on_ptt_up(self):
        if self.ptt_timer:
            GLib.source_remove(self.ptt_timer)
            self.ptt_timer = None
        elif self.ptt_on:
            self.ptt_on = False
            self.tx_stop()

    def sdr_shutdown(self):
        """The dashboard is closing: off the air first, then whatever else we started."""
        if self.tx:
            self.tx.stop().join(4)
        self.wf.stop()
        self.sdr_tools_shutdown()
        self.pp.close()

    # ------------------------------------------------------------------ PortaPack
    def pp_async(self, fn, refresh=False):
        def work():
            try:
                fn()
                if refresh:
                    self.pp_show()
            except Exception:
                sys.excepthook(*sys.exc_info())
        threading.Thread(target=work, daemon=True).start()

    def pp_loop(self):
        last_apps = last_gps = 0
        while True:
            wait = 1.5
            try:
                if "portapack" not in portapack.usb_state():
                    if self.pp.connected():
                        self.pp.close()
                        self.pp.status = "unplugged"
                elif self.pp.connect():
                    now = time.time()
                    if now - last_apps > 120 or not self.pp.apps:
                        last_apps = now
                        GLib.idle_add(self.pp_fill_apps, self.pp.list_apps())
                    if self.settings.get("pp_gps", True) and self.me and now - last_gps > 5:
                        last_gps = now
                        self.pp_send_gps()
                    if self.pp_live and self.state.get("page") == self.PORTAPACK_PAGE:
                        self.pp_show()
                        wait = 0.3
            except Exception:           # unplugged halfway, most likely
                sys.excepthook(*sys.exc_info())
                self.pp.close()
                wait = 10
            time.sleep(wait)

    def pp_send_gps(self):
        self.pp.send_gps(*self.me, self.alt or 0, (self.speed or 0) * 3.6, self.sats or 0)

    def pp_show(self):
        f = self.pp.frame()
        if f is not None:
            GLib.idle_add(lambda: (self.pp_mirror.set_frame(f), False)[-1])

    def pp_fill_apps(self, apps):
        self.pp_app_calls = [a[0] for a in apps]
        names = [f"{a[1]}  ({a[2]})" for a in apps] or ["(no apps reported)"]
        self.pp_apps.set_model(Gtk.StringList.new(names))
        return False

    def on_pp_app(self):
        calls = getattr(self, "pp_app_calls", [])
        i = self.pp_apps.get_selected()
        if i < len(calls):
            self.pp_async(lambda c=calls[i]: self.pp.start_app(c), refresh=True)

    def on_pp_sync(self):
        def fn():
            self.pp.set_clock_utc()
            if self.me:
                self.pp_send_gps()
        self.pp_async(fn)
        self.toast("Sent GPS position and UTC time to the PortaPack.")

    def on_pp_hackrf(self):
        if not self.pp.connected():
            self.toast("PortaPack not connected.")
            return
        self.pp_async(self.pp.hackrf_mode)
        self.toast("PortaPack switching to HackRF mode — press its reset button to return to Mayhem.")

    # ------------------------------------------------------------------ sensors (rtl_433 → syslog UDP 1433)
    def on_sensor(self, text):
        m = json.loads(text[text.index("{"):])
        m["_ts"] = time.time()
        self.sensors = {**self.sensors, f"{m.get('model', '?')} {m.get('id', '')}{m.get('channel', '')}": m}

    def fill_sensors(self):
        sig = tuple(sorted((k, int(v["_ts"])) for k, v in self.sensors.items()))
        if sig == getattr(self, "_sens_seen", None):
            return
        self._sens_seen = sig
        clear(self.sens_list)
        for k, m in sorted(self.sensors.items(), key=lambda kv: -kv[1]["_ts"])[:40]:
            vals = []
            for f, u in (("temperature_C", "°C"), ("humidity", "%"), ("pressure_kPa", "kPa"),
                         ("wind_avg_km_h", "km/h"), ("rain_mm", "mm"), ("battery_ok", "")):
                if f in m:
                    v = m[f]
                    vals.append(("battery OK" if v else "BATTERY LOW") if f == "battery_ok" else
                                f"{v:.1f} {u}" if isinstance(v, float) else f"{v} {u}")
            if "pressure_PSI" in m:
                vals.append(f"{m['pressure_PSI']:.1f} psi")
            self.sens_list.append(row(f"{esc(m.get('model', '?'))}  <span alpha='55%'>id {esc(m.get('id', ''))}</span>",
                                      esc(" · ".join(vals) or "heard") +
                                      f" · {int(time.time() - m['_ts'])} s ago"))
        if not self.sensors:
            self.sens_list.append(row("<span alpha='60%'>Nothing yet</span>",
                                      "Choose Sensors above to decode weather stations, tire-pressure (TPMS) and "
                                      "other 433/315 MHz devices nearby."))

    # ------------------------------------------------------------------ refresh
    def refresh_sdr_page(self):
        """Ask in the background what is plugged in and running, then show it."""
        if self.sdr_asking:
            return
        self.sdr_asking = True

        def work():
            devs, st, passes = set(), ["off"], []
            try:
                if self.me:
                    passes = self.sattrack.next_passes(*self.me, 24, 10)[:10]       # not on the screen's thread: it takes a while
                devs = portapack.usb_state()
                st = subprocess.run([SDR_MODE, "status"], capture_output=True, text=True,
                                    timeout=5).stdout.split() or ["off"]
            except (OSError, subprocess.SubprocessError):
                pass
            GLib.idle_add(self.show_sdr_page, devs, st, passes)
        threading.Thread(target=work, daemon=True).start()

    def show_sdr_page(self, devs, st, passes):
        self.sdr_asking = False
        if "hackrf" in devs:
            hackrf = "plugged in, SDR mode"
        elif "portapack" in devs:
            hackrf = "PortaPack/Mayhem mode (remote below; tap 'Switch to HackRF mode' to use it as an SDR)"
        else:
            hackrf = "not plugged in"
        self.sdr_devs.set_text(f"RTL-SDR: {'plugged in' if 'rtlsdr' in devs else 'not plugged in'}\nHackRF: {hackrf}\n"
                              f"Malachite: {'plugged in' if 'malachite' in devs else 'not plugged in'}\n"
                              f"Transceiver: {'connected, ' + format(self.rig.freq / 1e6, '.3f') + ' MHz' if self.rig.freq else 'not connected'}")
        self.show_radio_choices(self.radios_there(devs))
        self.mal_row.set_visible("malachite" in devs)
        if self.flat_feed and self.flat_feed.over():
            if self.flat_feed.broke:
                self.toast(f"The program that decodes {'ships' if self.flat_job == 'ships' else 'APRS'} stopped by itself. It may not work on this computer.")
            self.flat_end()
        if self.flat_feed and st[0] in ("off", "idle") and not self.sdr_changing:
            self._sdr_job_updating = True
            self.sdr_job.set_active_name(self.flat_job)
            self._sdr_job_updating = False
            self.sdr_job_lbl.set_text(f"{'Ships' if self.flat_job == 'ships' else 'APRS'} from {self.flat_feed.radio.about.get('name') or 'the connected radio'}, {soundfeed.FLAT[self.flat_job][1]}.")
        elif not self.sdr_changing:
            job = st[0]
            self._sdr_job_updating = True
            self.sdr_job.set_active_name("rounds" if self.rounds_on() else job if job in dict(JOBS) else "off")
            self._sdr_job_updating = False
            self.sdr_job_lbl.set_text(self.rd_says if self.rounds_on() else {"off": "Receiver idle.", "listen": "Listening (see below).",
                                     "marine": "Writing down the marine forecast (see the Weather page).",
                                     "coast": "Reading NAVTEX or weather fax (Weather, Coast radio)."}.get(
                job, f"Running: {' '.join(st)}"))
            if job == "rds" and self.rds_ps:
                self.ls_lbl.set_text(f"{self.rds_ps}  {self.rds_rt}")
        self.wf_lbl.set_text(self.wf.status if self.wf.proc else self.wf_lbl.get_text() or "Stopped.")
        self.pp_lbl.set_text(f"PortaPack: {self.pp.status}")
        self.fill_sensors()
        self.fill_decoded()
        self.fill_sats(passes)
        return False
