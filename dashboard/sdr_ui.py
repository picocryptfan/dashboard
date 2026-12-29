"""SDR page tools (mixed into SdrPage): memory banks, noise filters, recordings, scanner, scan-hit log.

Everything is touch-sized; text entry is only needed for names/frequencies (the on-screen keyboard pops up).
Receive only.
"""
import json
import os
import subprocess
import sys
import threading
import time

from gi.repository import Adw, Gio, GLib, Gtk

import freqdb
import malachite
import portapack
import sdr_banks
import sdr_dsp
import radios
import sdr_jobs
import sdr_scan
import smallwin
import store
from rewind_ui import RewindKeys
from ui import (L, ago, button, card, clear, dropdown, esc, face, hbox, icon_button, keyboard_on_focus, spawn,
                steady, toggle_group, vbox)

TOOLS_CSS = """
scale.sdr-scale { min-height: 46px; }
scale.sdr-scale slider { min-width: 30px; min-height: 30px; }
scale.sdr-scale value { font-feature-settings: "tnum"; min-width: 70px; }
.sdr-status { font-size: 19px; font-weight: 600; font-feature-settings: "tnum"; }
button.rec-on { background-color: #c93338; color: white; }
button.lock-on { background-color: #7f1d1d; color: #fecaca; }
button.ibtn { min-width: 58px; min-height: 52px; border-radius: 10px; padding: 0 8px; font-weight: 600; }
.memrow { padding: 4px 2px; }
"""
MODE_LABELS = ["FM", "AM", "WFM", "USB", "LSB"]          # same order as sdr_banks.MODES
SCAN_STEPS = [5_000, 6_250, 8_330, 10_000, 12_500, 15_000, 25_000, 50_000, 100_000]
RANGE_PRESETS = [  # label, start MHz, stop MHz, step Hz, mode
    ("2 m", 144.0, 148.0, 15_000, "fm"), ("70 cm", 430.0, 450.0, 25_000, "fm"),
    ("Marine VHF", 156.0, 162.025, 25_000, "fm"), ("Air band", 118.0, 137.0, 25_000, "am"),
    ("FRS/GMRS", 462.55, 467.725, 12_500, "fm"), ("VHF business", 150.0, 174.0, 12_500, "fm"),
    ("Mil air", 225.0, 400.0, 25_000, "am"), ("CB", 26.965, 27.405, 10_000, "am")]
IQ_SECS = [(30, "30 s"), (60, "1 min"), (300, "5 min"), (900, "15 min")]
BW_LABELS = [f"{b / 1000:g} kHz" for b in sdr_banks.BW_CHOICES]
TONE_MODES = [("", "No tone"), ("Tone", "Tone (TX only)"), ("TSQL", "Tone squelch"), ("DTCS", "DCS")]


def scale(lo, hi, step, value, fmt=None, digits=0):
    s = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, step)
    s.set_value(value)
    s.set_hexpand(True)
    s.set_digits(digits)
    s.set_draw_value(True)
    s.set_value_pos(Gtk.PositionType.RIGHT)
    s.add_css_class("sdr-scale")
    if fmt:
        s.words = fmt
        s.set_format_value_func(lambda _s, v: fmt(v))
    return s


def switch(active):
    return Gtk.Switch(active=bool(active), valign=Gtk.Align.CENTER)


def labelled(text, widget, width=110):
    return hbox(L(text, "body", wrap=False, width_request=width), widget)


def boxed_list(height):
    lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
    lb.add_css_class("rows")
    sw = Gtk.ScrolledWindow(child=lb, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True,
                            max_content_height=height, vexpand=False)
    return lb, sw


def ibtn(label, cb, cls="", tip=None, icon=None):
    b = button(label, cb, f"ibtn {cls}".strip(), icon)
    b.set_valign(Gtk.Align.CENTER)
    if tip:
        b.set_tooltip_text(tip)
    return b


class SdrTools(RewindKeys):
    # ================================================================== setup
    def sdr_tools_init(self):
        if self.layout == "cards":
            prov = Gtk.CssProvider()
            prov.load_from_string(TOOLS_CSS)
            Gtk.StyleContext.add_provider_for_display(self.win.get_display(), prov, 810)
        self.banks = sdr_banks.Banks()
        self.bank_sel = self.settings.get("bank_sel") if self.settings.get("bank_sel") in self.banks.names() \
            else (self.banks.names() or ["Starter"])[0]
        self.sdr_lock = threading.Lock()    # held while the receiver is being switched
        self.sdr_gen = 0                    # counts the requests: only the last one matters
        self.sdr_changing = False
        self.scan_cmd_id = 0
        self.ls_cur = None
        self.ls_on = False                  # listening, as far as we know
        self.ls_rec_path = None
        self._ls_rec_updating = False
        self._dd_updating = False
        self._save_pending = False
        self._restart_pending = None
        self.rec_proc = None
        self.rec_playing = None
        self._rec_sig = "init"
        self._hits_sig = None
        self.iq_rec = None
        self.filters = dict(sdr_dsp.FILTER_DEFAULTS)
        self.filters.update({k: v for k, v in self.settings.get("sdr_filters", {}).items()
                             if k in sdr_dsp.FILTER_DEFAULTS and k not in ("record", "nr_learn")})
        self.filters["record"] = None
        self.filters["nr_learn"] = 0
        self.scan_cfg = {"squelch_db": 10, "hang_s": 2.0, "dwell_s": 15, "prio_every_s": 2.0, "record": False,
                         "kind": "bank", "start": 144.0, "stop": 148.0, "step": 15_000, "mode": "fm"}
        self.scan_cfg.update(self.settings.get("sdr_scan", {}))
        self.sdr_write_audio_ctl()          # an unfinished recording from last time must not go on unseen
        GLib.timeout_add(700, steady(self.sdr_tools_tick))

    def _save_later(self):
        if not self._save_pending:
            self._save_pending = True

            def go():
                self._save_pending = False
                self.settings["sdr_filters"] = {k: v for k, v in self.filters.items()
                                                if k not in ("record", "nr_learn")}
                self.settings["sdr_scan"] = self.scan_cfg
                self.settings["bank_sel"] = self.bank_sel
                self.save_settings()
                return False
            GLib.timeout_add(1200, go)

    def radios_there(self, usb=None):
        """{radio: what it hears} of those that are connected now"""
        rig = getattr(self, "rig", None)
        got = [r for r in radios.SDR if r in (portapack.usb_state() if usb is None else usb)] + (["rig"] if rig and rig.freq else [])
        return {**{r: radios.reach(self.settings, r, rig.ranges if r == "rig" else None) for r in got}, **(self.cx_there() if hasattr(self, "conn") else {})}

    def radio_for(self, task, hz=None, job=None):
        """The radio that does this now, or None; then radio_why says why."""
        r, self.radio_why = radios.pick(task, radios.choice(self.settings, task), self.radios_there(), hz, job, self.settings.get("radio_others", True))
        if r and self.radio_why:
            self.toast(self.radio_why)
        return r

    def radio_ask(self, task, hz, go, at=None):
        """True if the user wants to be asked and there is something to choose: go(radio) comes with their tap."""
        can = radios.able(task, self.radios_there(), hz) if radios.choice(self.settings, task) == "ask" else []
        if len(can) < 2:
            return False
        pops = [self.pick_from(at or self.radio_ask_at(), "Which radio?", [button(radios.named(r), lambda r=r: (pops[0].popdown(), go(r)), "big") for r in can])]
        return True

    def radio_ask_at(self):
        """Where the question shows: at the key for listening, or in the middle of another page."""
        w = getattr(self, "cm_play", self.ls_lbl)
        return w if w.get_mapped() else self.win.get_content()

    def sdr_dev(self, task="look", hz=None, job=None):
        return self.radio_for(task, hz, job)

    def sdr_no_dev(self, where=None):
        msg = self.radio_why
        self.toast(msg)
        if where is not None:
            where.set_text(msg)

    def sdr_change(self, work, done=None, for_tx=False):
        """Switch the receiver to something else: work() runs in the background, then done(its result) here.
        One switch at a time, and if several are waiting only the last is done. Returns the thread."""
        if self.tx and not for_tx:
            self.toast("Transmitting. Tap STOP TX first.")
            return None
        self.sdr_gen += 1
        gen = self.sdr_gen
        self.sdr_changing = True
        self.ls_on = False
        self.wf.stop()

        def run():
            res = None
            with self.sdr_lock:
                if gen == self.sdr_gen:
                    self.wf.ended()
                    try:
                        res = work()
                    except Exception:
                        sys.excepthook(*sys.exc_info())
            GLib.idle_add(finish, res)

        def finish(res):
            if gen == self.sdr_gen:
                self.sdr_changing = False
                if self.ls_lbl.get_text().startswith("Playing"):
                    self.ls_lbl.set_text("Stopped.")
                if done and res is not None:
                    done(res)
                self.refresh_sdr_page()
            return False
        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t

    def sdr_start_unit(self, cmd, state, done=None, restart=True):
        """done(ok, message)"""
        def work():
            try:
                return sdr_jobs.run_unit(cmd, state, restart)
            except (OSError, subprocess.SubprocessError) as e:
                return False, str(e)
        self.sdr_change(work, lambda r: done(*r))

    def sdr_tools_shutdown(self):
        if self.ls_rec_path:
            self.ls_rec_path = None
            self.sdr_write_audio_ctl()
        if self.rec_proc:
            self.rec_proc.terminate()

    # ================================================================== listening (rx_fm + live filters)
    def rig_listen(self, hz, mode, name=None):
        """A channel on the transceiver: it is tuned, and heard on the radio itself."""
        if self.ls_on:                      # a receiver was playing something else
            self.ls_on = False
            self.run_sdr(["off"])
        self.ls_cur = None
        self.rig.set_freq(hz, *radios.MODES[mode])
        self.ls_lbl.set_text(f"The transceiver goes to {hz / 1e6:.4f} MHz {radios.MODES[mode][0]}" + (f" · {name}" if name else "") + ". You hear it on the radio itself.")

    def sdr_listen(self, hz, mode, bw=None, squelch=None, name=None, dev=None):
        mode = mode if mode in sdr_banks.MODES else "fm"
        if dev is None and self.ls_on and self.ls_cur and self.ls_cur["hz"] == int(hz):
            dev = self.ls_cur.get("dev")            # only the mode or a filter changes: the same radio goes on
        if dev is None:
            if self.radio_ask("listen", hz, lambda r: self.sdr_listen(hz, mode, bw, squelch, name, r)):
                return
            dev = self.radio_for("listen", hz)
        self.ls_freq.set_text(f"{hz / 1e6:.4f}")
        self.ls_mod.set_selected(sdr_banks.MODES.index(mode))
        if not dev:
            self.sdr_no_dev(self.ls_lbl)
            return
        if dev == "rig":
            self.rig_listen(hz, mode, name)
            return
        if dev in radios.connected:
            self.cx_listen(dev, hz, mode, name)
            return
        bw = bw or sdr_banks.DEFAULT_BW[mode]
        self.ls_cur = {"hz": int(hz), "mode": mode, "bw": bw, "squelch": squelch or 0, "name": name or "", "dev": dev}
        if self.ls_rec_btn.get_active():
            self.ls_rec_path = os.path.join(sdr_jobs.REC_DIR, sdr_scan.audio_name(hz, mode, name))
        else:
            self.ls_rec_path = None
        self.sdr_write_audio_ctl()
        sq = squelch or int(self.settings.get("ls_squelch", 60))
        cmd = sdr_jobs.listen_cmd(dev, hz, mode, bw, sq, self.rx_opts(), self.settings.get("sdr_audio", "speaker"))
        what = f"{hz / 1e6:.4f} MHz {mode.upper()}" + (f" · {name}" if name else "")
        self.ls_lbl.set_text(f"Tuning {what}…")

        def done(ok, msg):
            self.ls_on = ok
            self.ls_lbl.set_text(f"Playing {what} on the {sdr_jobs.DEVICES[dev]}" if ok else f"Couldn't start: {msg}")
            if ok and dev == "malachite":
                GLib.timeout_add(1500, self.malachite_says, self.sdr_gen, time.time())
            if not ok:
                self.toast(f"Couldn't start listening: {msg}")
        self.sdr_start_unit(cmd, f"listen {dev} {int(hz)} {mode} {self.settings.get('sdr_audio', 'speaker')}", done)

    def malachite_says(self, gen, since):
        """While listening with it: what went wrong, or where someone turned the knob on the radio to."""
        if gen != self.sdr_gen or not self.ls_on:
            return False
        d = store.read_json(malachite.STATUS) or {}
        if d.get("ts", 0) > since:
            if d.get("problem"):
                self.ls_on = False
                self.ls_lbl.set_text(d["problem"])
                self.toast(d["problem"])
                return False
            hz = d.get("hz")
            if hz and self.ls_cur and abs(hz - self.ls_cur["hz"]) >= 10:
                self.ls_cur.update(hz=hz, name="")
                self.ls_freq.set_text(f"{hz / 1e6:.4f}")
                self.ls_lbl.set_text(f"Playing {hz / 1e6:.4f} MHz on the Malachite (tuned on the radio)")
        return True

    def rx_opts(self):
        return [k for k in ("rdc", "agc", "fir") if self.settings.get(f"rx_{k}", False)]

    def effective_filters(self):
        f = dict(self.filters)
        mode = (self.ls_cur or {}).get("mode")
        if not f["lp"] and mode in ("usb", "lsb"):
            f["lp"] = 2800
        elif not f["lp"] and mode == "am":
            f["lp"] = 4500
        f["record"] = self.ls_rec_path
        c = self.ls_cur or {}
        f["label"] = c.get("name") or (f"{c['hz'] / 1e6:.4f} MHz" if c else "")        # for the rewind
        return f

    def sdr_write_audio_ctl(self):
        if store.READONLY:          # a test must not touch what the real dashboard is playing
            return
        sdr_dsp.write_json(sdr_dsp.AUDIO_CTL, self.effective_filters())

    def listening(self):
        return sdr_jobs.current_job().startswith("listen")

    def on_ls_record(self, btn):
        if self._ls_rec_updating:
            return
        if btn.get_active():
            if not self.listening() or not self.ls_cur:
                self._set_rec_btn(False)
                self.toast("Start listening first, then tap Record.")
                return
            c = self.ls_cur
            self.ls_rec_path = os.path.join(sdr_jobs.REC_DIR, sdr_scan.audio_name(c["hz"], c["mode"], c["name"]))
            os.makedirs(sdr_jobs.REC_DIR, exist_ok=True)
            btn.add_css_class("rec-on")
            self.toast("Recording what you hear (squelched gaps are skipped).")
        else:
            btn.remove_css_class("rec-on")
            if self.ls_rec_path:
                self.toast(f"Saved {os.path.basename(self.ls_rec_path)} in Recordings")
            self.ls_rec_path = None
        self.sdr_write_audio_ctl()
        self._rec_sig = "init"

    def _set_rec_btn(self, on):
        self._ls_rec_updating = True
        self.ls_rec_btn.set_active(on)
        (self.ls_rec_btn.add_css_class if on else self.ls_rec_btn.remove_css_class)("rec-on")
        self._ls_rec_updating = False

    def sdr_listen_extras(self):
        self.ls_rec_btn = icon_button("fiber_manual_record-fill", cls="big", toggle=True, label="Record")
        self.ls_rec_btn.connect("toggled", self.on_ls_record)
        return hbox(button("Save to bank", self.on_ls_save, "big", "star"),
                    self.ls_rec_btn, homogeneous=True)

    def on_ls_save(self):
        if self.ls_cur and self.listening():
            c = self.ls_cur
            self.sdr_quick_save(c["hz"], c["mode"], c["name"] or None, bw=c["bw"])
            return
        try:
            hz = int(round(float(self.ls_freq.get_text().replace(",", ".")) * 1e6))
        except ValueError:
            self.toast("Type a frequency in MHz (or tap a preset) first.")
            return
        self.sdr_quick_save(hz, sdr_banks.MODES[self.ls_mod.get_selected()])

    def on_wf_save(self):
        f = self.wf.tuned or (self.wf.peak[0] if self.wf.peak else None)
        if not f:
            self.toast("Tap a signal on the waterfall first (or wait for a peak to be marked).")
            return
        f = int(round(f / 12_500) * 12_500) if not self.wf.tuned else int(f)
        self.sdr_quick_save(f, sdr_banks.guess_mode(f))

    # ================================================================== memory banks
    def sdr_quick_save(self, hz, mode=None, name=None, notes="", bw=None):
        """One tap: add to the selected bank, with a toast offering Edit."""
        bank = self.bank_sel if self.banks.get(self.bank_sel) else self.banks.add_bank("Saved")["name"]
        self.bank_sel = bank
        i = self.banks.find(bank, hz)
        if i >= 0:
            self._toast_edit(f"{hz / 1e6:.4f} MHz is already in “{bank}”", bank, i)
            return
        mode = mode or sdr_banks.guess_mode(hz)
        name = name or sdr_banks.lookup_name(hz) or f"{hz / 1e6:.4f}"
        i = self.banks.add_memory(bank, sdr_banks.memory(name, hz, mode, bw, notes=notes))
        self.sdr_banks_changed()
        self._toast_edit(f"Saved {name} to “{bank}”", bank, i)

    def _toast_edit(self, text, bank, idx):
        t = Adw.Toast(title=GLib.markup_escape_text(text), timeout=5)
        t.set_button_label("Edit")
        t.connect("button-clicked", lambda *_: self.sdr_edit_memory(bank, idx))
        self.toasts.add_toast(t)

    def sdr_bank_card(self):
        self.bank_dd = dropdown(self.banks.names() or ["(none)"])
        self.bank_dd.set_hexpand(True)
        self.bank_dd.connect("notify::selected", self.on_bank_pick)
        self.bank_list, sw = boxed_list(560)
        self.bank_list.connect("row-activated", self.on_bank_row)
        self.bank_lbl = L("", "row-sub")
        top = hbox(self.bank_dd, button("+ Memory", lambda: self.sdr_edit_memory(self.bank_sel, None), "big accent-btn"))
        tools = Gtk.FlowBox(max_children_per_line=5, min_children_per_line=3, selection_mode=Gtk.SelectionMode.NONE,
                            homogeneous=True, column_spacing=6, row_spacing=6)
        for lbl, cb in (("New bank", self.on_bank_new), ("Rename", self.on_bank_rename),
                        ("Delete bank", self.on_bank_delete), ("Import CSV", self.on_bank_import),
                        ("Export CSV", self.on_bank_export)):
            tools.append(button(lbl, cb, "pill"))
        self.sdr_banks_changed()
        return card("Memory banks", top, tools, sw, self.bank_lbl,
                    L("Tap a memory to listen. The Save buttons (Listen, waterfall, scan hits, Freqs page) add to "
                      "the bank shown here. CSV files use the CHIRP layout; exports go to ~/Documents.", "row-sub"),
                    icon="star")

    def sdr_banks_changed(self):
        names = self.banks.names()
        if self.bank_sel not in names:
            self.bank_sel = names[0] if names else None
        self._dd_updating = True
        self.bank_dd.set_model(Gtk.StringList.new(names or ["(no banks)"]))
        if self.bank_sel in names:
            self.bank_dd.set_selected(names.index(self.bank_sel))
        if hasattr(self, "scan_bank_dd"):
            keep = self.scan_bank_dd.get_selected()
            self.scan_bank_dd.set_model(Gtk.StringList.new(names + ["Favourites (Freqs page)"]))
            self.scan_bank_dd.set_selected(min(keep, len(names)))
            self._fill_prio()
        self._dd_updating = False
        self.fill_bank_list()
        self._save_later()

    def on_bank_pick(self, dd, *_):
        if self._dd_updating:
            return
        names = self.banks.names()
        i = dd.get_selected()
        if 0 <= i < len(names):
            self.bank_sel = names[i]
            self.fill_bank_list()
            self._save_later()

    def fill_bank_list(self):
        clear(self.bank_list)
        b = self.banks.get(self.bank_sel) if self.bank_sel else None
        mems = b["memories"] if b else []
        for i, m in enumerate(mems):
            locked = m.get("skip") or self.banks.locked(m["hz"])
            sub = esc(sdr_banks.describe(m)) + (f"  <span alpha='60%'>{esc(m['notes'][:80])}</span>"
                                                 if m.get("notes") else "")
            title = f"<b>{esc(m['name'])}</b>" + ("  <span foreground='#f87171'>skip</span>" if locked else "")
            play = ibtn(None, lambda m=m: self.sdr_listen_memory(m), "accent-btn", "Listen", "play_arrow-fill")
            edit = ibtn("Edit", lambda i=i: self.sdr_edit_memory(self.bank_sel, i))
            t = L(title, "row-title", markup=True)
            v = vbox(t, L(sub, "row-sub", markup=True), spacing=1, hexpand=True, valign=Gtk.Align.CENTER)
            r = Gtk.ListBoxRow(child=hbox(play, v, edit, spacing=10, cls="memrow"), activatable=True)
            r.mem_index = i
            self.bank_list.append(r)
        if not mems:
            self.bank_list.append(Gtk.ListBoxRow(child=L(
                "This bank is empty. Tap + Memory, or Save while listening, on the waterfall or on a scan hit.",
                "row-sub"), activatable=False))
        self.bank_lbl.set_text(f"{len(mems)} memories · {len(self.banks.data['lockouts'])} frequencies locked out "
                               "of scanning")

    def on_bank_row(self, lb, row):
        b = self.banks.get(self.bank_sel)
        i = getattr(row, "mem_index", None)
        if b and i is not None and i < len(b["memories"]):
            self.sdr_listen_memory(b["memories"][i])

    def sdr_listen_memory(self, m):
        self.sdr_listen(m["hz"], m["mode"], m.get("bw"), m.get("squelch") or None, m["name"])

    def on_bank_new(self):
        self.sdr_ask_text("New bank", "Name for the new bank", "", "Create", lambda t: (
            setattr(self, "bank_sel", self.banks.add_bank(t or "Bank")["name"]), self.sdr_banks_changed()))

    def on_bank_rename(self):
        if not self.bank_sel:
            return
        old = self.bank_sel

        def do(t):
            new = self.banks.rename_bank(old, t)
            if new:
                self.bank_sel = new
                self.sdr_banks_changed()
        self.sdr_ask_text("Rename bank", None, old, "Rename", do)

    def on_bank_delete(self):
        b = self.banks.get(self.bank_sel)
        if not b:
            return
        name = b["name"]
        self.sdr_confirm(f"Delete bank “{name}”?", f"Its {len(b['memories'])} memories will be removed. "
                         "Tip: Export CSV first to keep a copy.", "Delete",
                         lambda: (self.banks.delete_bank(name), self.sdr_banks_changed(),
                                  self.toast(f"Deleted bank {name}")))

    def on_bank_export(self):
        if not self.banks.get(self.bank_sel):
            return
        try:
            p = self.banks.export_chirp(self.bank_sel)
            self.toast(f"Exported to {p.replace(os.path.expanduser('~'), '~')}")
        except OSError as e:
            self.toast(f"Export failed: {e}")

    def on_bank_import(self):
        fd = Gtk.FileDialog(title="Import CHIRP CSV", modal=True)
        flt = Gtk.FileFilter()
        flt.set_name("CHIRP CSV (*.csv)")
        flt.add_pattern("*.csv")
        flt.add_pattern("*.CSV")
        kinds = Gio.ListStore.new(Gtk.FileFilter)
        kinds.append(flt)
        fd.set_filters(kinds)
        for d in ("~/Documents", "~/Downloads", "~"):
            if os.path.isdir(os.path.expanduser(d)):
                fd.set_initial_folder(Gio.File.new_for_path(os.path.expanduser(d)))
                break

        def done(dlg, res):
            try:
                f = dlg.open_finish(res)
            except GLib.Error:
                return
            path = f.get_path() if f else None
            if not path:
                return
            try:
                name, n, skipped = self.banks.import_chirp(path)
            except (OSError, UnicodeDecodeError, ValueError) as e:
                self.toast(f"Couldn't read that file: {e}")
                return
            self.bank_sel = name
            self.sdr_banks_changed()
            self.toast(f"Imported {n} memories into “{name}”" + (f" ({skipped} empty rows skipped)" if skipped else ""))
        fd.open(self.win, smallwin.asking(), done)

    # -- dialogs
    def sdr_confirm(self, heading, body, action, cb):
        d = Adw.AlertDialog(heading=heading, body=body or "")
        d.add_response("cancel", "Cancel")
        d.add_response("ok", action)
        d.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE)
        d.set_default_response("cancel")
        d.set_close_response("cancel")
        d.connect("response", lambda _d, r: cb() if r == "ok" else None)
        d.present(self.win)
        return d

    def sdr_ask_text(self, heading, body, initial, action, cb):
        d = Adw.AlertDialog(heading=heading, body=body or "")
        e = keyboard_on_focus(Gtk.Entry(text=initial or "", hexpand=True, activates_default=True), self)
        d.set_extra_child(e)
        d.add_response("cancel", "Cancel")
        d.add_response("ok", action)
        d.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        d.set_default_response("ok")
        d.set_close_response("cancel")
        d.connect("response", lambda _d, r: cb(e.get_text().strip()) if r == "ok" else None)
        d.present(self.win)
        return d

    def sdr_edit_memory(self, bank, idx):
        b = self.banks.get(bank)
        if not b:
            return
        new = idx is None or idx >= len(b["memories"])
        if new:
            try:
                hz = float(self.ls_freq.get_text().replace(",", ".")) * 1e6
            except ValueError:
                hz = 146_520_000
            m = sdr_banks.memory(sdr_banks.lookup_name(hz) or "", hz,
                                            sdr_banks.MODES[self.ls_mod.get_selected()])
        else:
            m = dict(b["memories"][idx])
        name = keyboard_on_focus(Gtk.Entry(text=m["name"], hexpand=True), self)
        freq = keyboard_on_focus(Gtk.Entry(text=f"{m['hz'] / 1e6:.5f}".rstrip("0"), hexpand=True,
                                           input_purpose=Gtk.InputPurpose.NUMBER), self)
        mode = toggle_group([(k, lb) for k, lb in zip(sdr_banks.MODES, MODE_LABELS)], m["mode"])
        bwi = min(range(len(sdr_banks.BW_CHOICES)), key=lambda i: abs(sdr_banks.BW_CHOICES[i] - m["bw"]))
        bw = dropdown(BW_LABELS, bwi)
        sq = Gtk.SpinButton.new_with_range(0, 300, 5)
        sq.set_value(m.get("squelch", 0))
        tone = dropdown([t[1] for t in TONE_MODES], [t[0] for t in TONE_MODES].index(m.get("tone_mode", ""))
                        if m.get("tone_mode", "") in [t[0] for t in TONE_MODES] else 0)
        ct_list = [f"{x:.1f} Hz" for x in sdr_banks.CTCSS]
        tval = m["ctone"] if m.get("tone_mode") == "TSQL" else m.get("rtone", 88.5)
        ctcss = dropdown(ct_list, min(range(len(sdr_banks.CTCSS)), key=lambda i: abs(sdr_banks.CTCSS[i] - tval)))
        dcs = Gtk.SpinButton.new_with_range(0, 777, 1)
        dcs.set_value(int(m.get("dtcs", 23)))
        dup = dropdown(["Simplex", "+ offset", "− offset"], {"+": 1, "-": 2}.get(m.get("duplex", ""), 0))
        off = keyboard_on_focus(Gtk.Entry(text=f"{m.get('offset', 0) / 1e6:g}", hexpand=True,
                                          input_purpose=Gtk.InputPurpose.NUMBER), self)
        notes = keyboard_on_focus(Gtk.Entry(text=m.get("notes", ""), hexpand=True), self)
        skip = switch(m.get("skip"))
        g = Gtk.Grid(column_spacing=10, row_spacing=8)
        rows = [("Name", name, "MHz", freq), ("Mode", mode, None, None), ("Bandwidth", bw, "Squelch", sq),
                ("Tone", tone, "CTCSS", ctcss), ("Duplex", dup, "Offset MHz", off), ("DCS code", dcs, None, None),
                ("Notes", notes, None, None), ("Skip in scans", skip, None, None)]
        for r, (a, wa, c, wc) in enumerate(rows):
            g.attach(L(a, "body", wrap=False), 0, r, 1, 1)
            if wc is None:
                g.attach(wa, 1, r, 3, 1)
                wa.set_halign(Gtk.Align.START if isinstance(wa, Gtk.Switch) else Gtk.Align.FILL)
            else:
                g.attach(wa, 1, r, 1, 1)
                g.attach(L(c, "body", wrap=False), 2, r, 1, 1)
                g.attach(wc, 3, r, 1, 1)
        g.set_size_request(620, -1)
        sw = Gtk.ScrolledWindow(child=g, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True,
                                max_content_height=560)
        d = Adw.AlertDialog(heading="New memory" if new else "Edit memory", body=f"Bank: {bank}")
        d.set_prefer_wide_layout(True)
        d.set_extra_child(sw)
        d.add_response("cancel", "Cancel")
        if not new:
            d.add_response("delete", "Delete")
            d.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        d.add_response("listen", "Save & listen")
        d.add_response("save", "Save")
        d.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        d.set_default_response("save")
        d.set_close_response("cancel")

        def collect():
            try:
                hz = float(freq.get_text().replace(",", ".")) * 1e6
                offset = float(off.get_text().replace(",", ".") or 0) * 1e6
            except ValueError:
                self.toast("Frequency and offset are in MHz, e.g. 146.94 and 0.6")
                return None
            if not 0.1e6 <= hz <= 6000e6:
                self.toast("Frequency must be between 0.1 and 6000 MHz")
                return None
            tm = TONE_MODES[tone.get_selected()][0]
            tf = sdr_banks.CTCSS[ctcss.get_selected()]
            out = dict(m)
            out.update(name=name.get_text().strip() or f"{hz / 1e6:.4f}", hz=int(round(hz)),
                       mode=mode.get_active_name() or "fm", bw=sdr_banks.BW_CHOICES[bw.get_selected()],
                       squelch=int(sq.get_value()), tone_mode=tm, dtcs=int(dcs.get_value()),
                       duplex=["", "+", "-"][dup.get_selected()], offset=int(round(abs(offset))),
                       notes=notes.get_text().strip(), skip=skip.get_active())
            if tm == "TSQL":
                out["ctone"] = out["rtone"] = tf
            elif tm == "Tone":
                out["rtone"] = tf
            return out

        def resp(_d, r):
            if r in ("save", "listen"):
                out = collect()
                if not out:
                    return
                if new:
                    self.banks.add_memory(bank, out)
                else:
                    self.banks.update_memory(bank, idx, out)
                self.bank_sel = bank
                self.sdr_banks_changed()
                if r == "listen":
                    self.sdr_listen_memory(out)
            elif r == "delete":
                self.sdr_confirm(f"Delete “{m['name']}”?", f"{m['hz'] / 1e6:.4f} MHz will be removed from {bank}.",
                                 "Delete", lambda: (self.banks.delete_memory(bank, idx), self.sdr_banks_changed()))
        d.connect("response", resp)
        d.present(self.win)
        return d

    # ================================================================== noise filters
    def sdr_filter_card(self):
        f = self.filters
        self.flt_sq = scale(0, 300, 5, self.settings.get("ls_squelch", 60),
                            lambda v: "open" if v < 1 else f"{v:.0f}")
        self.flt_sq.connect("value-changed", lambda s: self._on_sq(s.get_value()))
        self.flt_hp = scale(0, 1000, 50, f["hp"], lambda v: "off" if v < 20 else f"{v:.0f} Hz")
        self.flt_lp = scale(1000, 12000, 250, f["lp"] or 12000, lambda v: "off" if v >= 12000 else f"{v / 1000:.2f} kHz")
        self.flt_notch = switch(f["notch"])
        self.flt_notch_hz = scale(200, 3000, 10, f["notch_hz"], lambda v: f"{v:.0f} Hz")
        self.flt_notch_auto = switch(f["notch_auto"])
        self.flt_nr = switch(f["nr"])
        self.flt_nr_amt = scale(0.2, 1.0, 0.05, f["nr_amount"], lambda v: f"{v * 100:.0f} %", 2)
        self.flt_nb = switch(f["nb"])
        self.flt_dc = switch(f["dc"])
        for w in (self.flt_hp, self.flt_lp, self.flt_notch_hz, self.flt_nr_amt):
            w.connect("value-changed", lambda *_: self.on_filter_change())
        for w in (self.flt_notch, self.flt_notch_auto, self.flt_nr, self.flt_nb, self.flt_dc):
            w.connect("notify::active", lambda *_: self.on_filter_change())
        opts, self.flt_opts = [], []
        for k, lbl in (("rdc", "IQ DC block"), ("agc", "RTL digital AGC"), ("fir", "Sharper channel filter")):
            s = switch(self.settings.get(f"rx_{k}", False))
            s.connect("notify::active", lambda w, _p, k=k: self.on_rx_opt(k, w.get_active()))
            opts.append(hbox(L(lbl, "body", hexpand=True), s))
            self.flt_opts.append((lbl, s))
        self.flt_lbl = L("", "row-sub")
        learn = button("Learn noise", self.on_learn_noise, "big")
        learn.set_tooltip_text("Tap while only noise is heard: the next 1.5 s becomes the noise profile")
        return card("Noise filters",
                    labelled("Squelch", self.flt_sq),
                    labelled("Low cut", self.flt_hp), labelled("High cut", self.flt_lp),
                    hbox(L("Notch", "body", wrap=False, width_request=110), self.flt_notch, self.flt_notch_hz),
                    hbox(L("Auto notch (find the whine)", "body", hexpand=True), self.flt_notch_auto),
                    hbox(L("Noise reduction", "body", wrap=False, width_request=110), self.flt_nr, self.flt_nr_amt),
                    hbox(learn, button("Adaptive", self.on_adaptive_noise, "big"),
                         button("Reset all", self.on_filter_reset, "big"), homogeneous=True),
                    hbox(L("Noise blanker (clicks, ignition)", "body", hexpand=True), self.flt_nb),
                    hbox(L("DC / hum removal", "body", hexpand=True), self.flt_dc),
                    L("Receiver options (re-tune to apply)", "caption"), *opts, self.flt_lbl,
                    L("Filters act live on what you hear, record and scan. Squelch (FM/AM) mutes until a signal "
                      "is there; 0 = open. Noise reduction learns the hiss by itself, or tap Learn noise while "
                      "nothing is transmitting.", "row-sub"),
                    icon="tune")

    def on_filter_change(self):
        lp = self.flt_lp.get_value()
        self.filters.update(hp=int(self.flt_hp.get_value()), lp=0 if lp >= 12000 else int(lp),
                            notch=self.flt_notch.get_active(), notch_hz=int(self.flt_notch_hz.get_value()),
                            notch_auto=self.flt_notch_auto.get_active(), nr=self.flt_nr.get_active(),
                            nr_amount=round(self.flt_nr_amt.get_value(), 2), nb=self.flt_nb.get_active(),
                            dc=self.flt_dc.get_active())
        self.sdr_write_audio_ctl()
        self._save_later()

    def on_learn_noise(self):
        self.filters["nr_learn"] = int(time.time())
        if not self.flt_nr.get_active():
            self.flt_nr.set_active(True)      # also writes the ctl via on_filter_change
        self.sdr_write_audio_ctl()
        self.toast("Learning the noise for 1.5 s — keep it quiet (no signal)…")

    def on_adaptive_noise(self):
        self.filters["nr_learn"] = 0
        self.sdr_write_audio_ctl()
        self.toast("Noise reduction tracks the noise by itself again.")

    def on_filter_reset(self):
        d = sdr_dsp.FILTER_DEFAULTS
        self.flt_hp.set_value(d["hp"])
        self.flt_lp.set_value(12000)
        self.flt_notch.set_active(d["notch"])
        self.flt_notch_hz.set_value(d["notch_hz"])
        self.flt_notch_auto.set_active(d["notch_auto"])
        self.flt_nr.set_active(d["nr"])
        self.flt_nr_amt.set_value(d["nr_amount"])
        self.flt_nb.set_active(d["nb"])
        self.flt_dc.set_active(d["dc"])
        self.filters["nr_learn"] = 0
        self.on_filter_change()

    def _on_sq(self, v):
        self.settings["ls_squelch"] = int(v)
        self._save_later()
        self._retune_later()

    def on_rx_opt(self, k, on):
        self.settings[f"rx_{k}"] = on
        self._save_later()
        self._retune_later()

    def _retune_later(self):
        """Re-start listening with new rx_fm options ~0.8 s after the last change (sliders send many)."""
        if self._restart_pending:
            GLib.source_remove(self._restart_pending)

        def go():
            self._restart_pending = None
            if self.ls_cur and self.listening():
                c = self.ls_cur
                self.sdr_listen(c["hz"], c["mode"], c["bw"], c["squelch"] or None, c["name"] or None)
            return False
        self._restart_pending = GLib.timeout_add(800, go)

    # ================================================================== recordings
    def sdr_rec_card(self):
        self.iq_secs = dropdown([t[1] for t in IQ_SECS], 1)
        self.iq_btn = button("Record IQ", self.on_iq_record, "big")
        self.rec_list, sw = boxed_list(460)
        self.rec_lbl = L("", "row-sub")
        return card("Recordings", hbox(L("Raw IQ", "body", wrap=False), self.iq_secs, self.iq_btn,
                                       button("Stop", self.on_iq_stop, "big")),
                    sw, hbox(self.rec_lbl, button("Open folder", self.on_rec_folder, "pill")),
                    L("Audio: Record under Listen, or Auto-record in the Scanner. Raw IQ records the whole "
                      "band around the Listen frequency (about 4 MB/s); tap Demod to listen to any signal in it "
                      "later. Files are in ~/Recordings/SDR.", "row-sub"),
                    icon="history")

    def on_rec_folder(self):
        os.makedirs(sdr_jobs.REC_DIR, exist_ok=True)
        spawn(["xdg-open", sdr_jobs.REC_DIR])

    def on_iq_record(self):
        try:
            hz = int(round(float(self.ls_freq.get_text().replace(",", ".")) * 1e6))
        except ValueError:
            self.toast("Set a frequency under Listen first.")
            return
        dev = self.sdr_dev()
        if not dev:
            self.sdr_no_dev(self.rec_lbl)
            return
        secs = IQ_SECS[self.iq_secs.get_selected()][0]
        why = sdr_jobs.can_receive(dev, hz)
        if why:
            self.toast(why)
            return
        rate = sdr_jobs.iq_rate(dev)
        need = rate * (4 if dev == "malachite" else 2) * secs
        free = sdr_jobs.free_bytes()
        if free is not None and free < need * 1.2:
            self.toast(f"Not enough disk space ({sdr_jobs.fmt_size(free)} free, needs {sdr_jobs.fmt_size(need)}).")
            return
        centre = hz + sdr_jobs.iq_offset(dev)
        os.makedirs(sdr_jobs.REC_DIR, exist_ok=True)
        path = os.path.join(sdr_jobs.REC_DIR, sdr_scan.iq_name(centre, rate, dev, hz))

        def done(ok, msg):
            if ok:
                self.iq_rec = path
                self.toast(f"Recording IQ around {hz / 1e6:.4f} MHz for {secs // 60} min" if secs >= 60 else
                           f"Recording IQ around {hz / 1e6:.4f} MHz for {secs} s")
            else:
                self.toast(f"IQ recording failed: {msg}")
        self.sdr_start_unit(sdr_jobs.iq_cmd(dev, centre, secs, path), f"iqrec {dev} {hz}", done, restart=False)

    def on_iq_stop(self):
        self.on_sdr_job("off")

    def fill_recordings(self, force=False, recording=False):
        """recording: the newest file is still growing, so don't rebuild the list for its size."""
        try:
            sig = (os.stat(sdr_jobs.REC_DIR).st_mtime_ns, self.rec_playing, None if recording else sum(
                os.path.getsize(os.path.join(sdr_jobs.REC_DIR, n)) for n in os.listdir(sdr_jobs.REC_DIR)))
        except OSError:
            sig = None
        if sig == self._rec_sig and not force:
            return
        self._rec_sig = sig
        recs = sdr_jobs.list_recordings()
        clear(self.rec_list)
        for d in recs[:60]:
            playing = self.rec_playing == d["path"]
            when = time.strftime("%b %d %H:%M", time.localtime(d["ts"]))
            sub = f"{when} · {sdr_jobs.fmt_size(d['size'])} · {sdr_jobs.fmt_dur(d.get('secs'))}"
            if d["kind"] == "iq":
                play = ibtn(None if playing else "Demod", (lambda d=d: self.on_rec_stop()) if playing else
                            (lambda d=d: self.on_iq_demod(d)), "rec-on" if playing else "accent-btn",
                            "Demodulate and play part of this IQ recording", "stop-fill" if playing else None)
            else:
                play = ibtn(None, (lambda: self.on_rec_stop()) if playing else (lambda d=d: self.on_rec_play(d)),
                            "rec-on" if playing else "accent-btn", icon="stop-fill" if playing else "play_arrow-fill")
            extra = None
            if d.get("hz"):
                extra = ibtn(None, lambda d=d: self.sdr_quick_save(int(d["hz"]), d.get("mode")),
                             tip="Save this frequency to the bank", icon="star")
            dele = ibtn(None, lambda d=d: self.on_rec_delete(d), tip="Delete", icon="delete")
            v = vbox(L(f"<b>{esc(d['title'])}</b>", "row-title", markup=True), L(esc(sub), "row-sub", markup=True),
                     spacing=1, hexpand=True, valign=Gtk.Align.CENTER)
            self.rec_list.append(Gtk.ListBoxRow(child=hbox(play, v, extra, dele, spacing=10), activatable=False))
        if not recs:
            self.rec_list.append(Gtk.ListBoxRow(child=L("No recordings yet.", "row-sub"), activatable=False))
        free = sdr_jobs.free_bytes()
        self.rec_lbl.set_text(f"{len(recs)} recordings" + (f" · {sdr_jobs.fmt_size(free)} free" if free else ""))
        self.rec_lbl.set_hexpand(True)

    def on_rec_play(self, d):
        self.on_rec_stop()
        try:
            self.rec_proc = subprocess.Popen(["aplay", "-q", d["path"]], stdout=subprocess.DEVNULL,
                                             stderr=subprocess.DEVNULL)
            self.rec_playing = d["path"]
        except OSError as e:
            self.toast(f"Can't play: {e}")
        self.fill_recordings(True)

    def on_rec_stop(self):
        if self.rec_proc and self.rec_proc.poll() is None:
            self.rec_proc.terminate()
        self.rec_proc = None
        self.rec_playing = None
        self.fill_recordings(True)

    def on_rec_delete(self, d):
        def go():
            if self.rec_playing == d["path"]:
                self.on_rec_stop()
            try:
                if os.path.dirname(os.path.abspath(d["path"])) == os.path.abspath(sdr_jobs.REC_DIR):
                    os.remove(d["path"])
            except OSError as e:
                self.toast(f"Couldn't delete: {e}")
            self.fill_recordings(True)
        self.sdr_confirm("Delete recording?", f"{d['name']} ({sdr_jobs.fmt_size(d['size'])}) will be deleted.",
                         "Delete", go)

    def on_iq_demod(self, d):
        rate, centre = d.get("rate"), d.get("centre")
        if not rate:
            self.toast("Can't tell this file's sample rate from its name.")
            return
        tgt = d.get("target") or centre
        off = Gtk.SpinButton.new_with_range(-rate / 2000 * 0.9, rate / 2000 * 0.9, 12.5)
        off.set_digits(1)
        off.set_value(((tgt or centre) - centre) / 1000 if centre else 0)
        lbl = L("", "row-sub")

        def upd(*_):
            lbl.set_text(f"Plays {(centre + off.get_value() * 1000) / 1e6:.4f} MHz" if centre else "")
        off.connect("value-changed", upd)
        upd()
        mode = toggle_group([(k, lb) for k, lb in zip(sdr_banks.MODES, MODE_LABELS)],
                            sdr_banks.guess_mode(tgt) if tgt else "fm")
        box_ = vbox(labelled("Offset kHz", off), mode, lbl, spacing=10)
        dlg = Adw.AlertDialog(heading="Demodulate IQ recording",
                              body="Pick the signal's offset from the recording's centre and the mode. "
                                   "The listened frequency is pre-set.")
        dlg.set_extra_child(box_)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("play", "Play")
        dlg.set_response_appearance("play", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("play")
        dlg.set_close_response("cancel")

        def resp(_d, r):
            if r != "play":
                return
            self.on_rec_stop()
            argv = sdr_jobs.replay_argv(d["path"], off.get_value() * 1000, mode.get_active_name() or "fm",
                                        self.settings.get("sdr_audio", "speaker"))
            try:
                self.rec_proc = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.rec_playing = d["path"]
            except OSError as e:
                self.toast(f"Can't play: {e}")
            self.fill_recordings(True)
        dlg.connect("response", resp)
        dlg.present(self.win)

    # ================================================================== scanner
    def sdr_scan_card(self):
        c = self.scan_cfg
        self.scan_kind = toggle_group([("bank", "Bank"), ("range", "Band range"), ("cat", "Freqs list")],
                                      c.get("kind", "bank"), self.on_scan_kind)
        self.scan_stack = Gtk.Stack(vhomogeneous=False)
        names = self.banks.names()
        self.scan_bank_dd = dropdown(names + ["Favourites (Freqs page)"],
                                     names.index(c["bank"]) if c.get("bank") in names else 0)
        self.scan_bank_dd.set_hexpand(True)
        self.scan_stack.add_named(hbox(L("Bank", "body", wrap=False), self.scan_bank_dd), "bank")
        self.scan_start = keyboard_on_focus(Gtk.Entry(text=f"{c['start']:g}", width_chars=8, hexpand=True,
                                                      input_purpose=Gtk.InputPurpose.NUMBER), self)
        self.scan_stop = keyboard_on_focus(Gtk.Entry(text=f"{c['stop']:g}", width_chars=8, hexpand=True,
                                                     input_purpose=Gtk.InputPurpose.NUMBER), self)
        self.scan_step = dropdown([f"{s / 1000:g} kHz" for s in SCAN_STEPS],
                                  SCAN_STEPS.index(c["step"]) if c["step"] in SCAN_STEPS else 4)
        self.scan_mode = dropdown(MODE_LABELS, sdr_banks.MODES.index(c.get("mode", "fm")))
        pres = Gtk.FlowBox(max_children_per_line=4, min_children_per_line=3, selection_mode=Gtk.SelectionMode.NONE,
                           homogeneous=True, column_spacing=6, row_spacing=6)
        for p in RANGE_PRESETS:
            pres.append(button(p[0], lambda p=p: self.on_range_preset(p), "pill"))
        self.scan_stack.add_named(vbox(hbox(self.scan_start, L("to", "body", wrap=False), self.scan_stop,
                                            L("MHz", "dim", wrap=False)),
                                       hbox(L("Step", "body", wrap=False), self.scan_step,
                                            L("Mode", "body", wrap=False), self.scan_mode), pres), "range")
        cats = [x for x in freqdb.CATS if x[0] not in ("all", "fav")]
        self.scan_cat_dd = dropdown([x[1] for x in cats])
        self.scan_cat_dd.set_hexpand(True)
        self.scan_cats = cats
        self.scan_stack.add_named(hbox(L("Category", "body", wrap=False), self.scan_cat_dd), "cat")
        self.scan_stack.set_visible_child_name(c.get("kind", "bank"))
        self.sc_sq = scale(3, 30, 1, c["squelch_db"], lambda v: f"{v:.0f} dB")
        self.sc_hang = scale(0, 10, 0.5, c["hang_s"], lambda v: f"{v:.1f} s", 1)
        self.sc_dwell = scale(0, 60, 5, c["dwell_s"], lambda v: "no limit" if v < 1 else f"{v:.0f} s")
        self.sc_prio_every = scale(1, 10, 1, c["prio_every_s"], lambda v: f"every {v:.0f} s")
        self.sc_rec = switch(c["record"])
        for w in (self.sc_sq, self.sc_hang, self.sc_dwell, self.sc_prio_every):
            w.connect("value-changed", lambda *_: self.on_scan_live())
        self.sc_rec.connect("notify::active", lambda *_: self.on_scan_live())
        self.sc_prio = dropdown(["Off"])
        self.sc_prio.set_hexpand(True)
        self._fill_prio()
        self.sc_status = L("Scanner idle", "sdr-status")
        self.sc_sub = L("", "row-sub")
        self.sc_hold_btn = button("Hold", lambda: self.scan_cmd("hold"), "big")
        ctl = hbox(button("Scan", self.on_scan2, "big accent-btn", "play_arrow-fill"),
                   button("Stop", lambda: self.on_sdr_job("off"), "big", "stop-fill"),
                   button("Skip", lambda: self.scan_cmd("skip"), "big"), self.sc_hold_btn,
                   button("Lock out", self.on_scan_lock_current, "big"), homogeneous=True)
        self.sc_lock_lbl = L("", "row-sub", hexpand=True)
        return card("Scanner", self.scan_kind, self.scan_stack, ctl, self.sc_status, self.sc_sub, self.rewind_row(),
                    labelled("Squelch", self.sc_sq), labelled("Hang", self.sc_hang),
                    labelled("Dwell max", self.sc_dwell),
                    hbox(L("Priority", "body", wrap=False, width_request=110), self.sc_prio),
                    labelled("", self.sc_prio_every),
                    hbox(L("Auto-record each hit (WAV)", "body", hexpand=True), self.sc_rec),
                    hbox(self.sc_lock_lbl, button("Clear lockouts", self.on_clear_lockouts, "pill")),
                    L("Squelch is how far above the noise a signal must be. Hang = how long to wait after a "
                      "signal stops; Dwell max moves on from a channel that never stops. Lock out skips a "
                      "frequency (tap again in the hit list to undo). Filters above apply to the audio.",
                      "row-sub"),
                    icon="sync")

    def _fill_prio(self):
        self.prio_items = [None]
        labels = ["Off"]
        for b in self.banks.banks:
            for m in b["memories"]:
                self.prio_items.append(m)
                labels.append(f"{m['name']} · {m['hz'] / 1e6:.4f}  ({b['name']})")
        old = self.scan_cfg.get("prio_hz")
        was = self._dd_updating
        self._dd_updating = True
        self.sc_prio.set_model(Gtk.StringList.new(labels))
        sel = next((i for i, m in enumerate(self.prio_items) if m and old and m["hz"] == old), 0)
        self.sc_prio.set_selected(sel)
        self._dd_updating = was

    def on_scan_kind(self, k):
        if k:
            self.scan_stack.set_visible_child_name(k)
            self.scan_cfg["kind"] = k
            self._save_later()

    def on_range_preset(self, p):
        _, a, b, step, mode = p
        self.scan_start.set_text(f"{a:g}")
        self.scan_stop.set_text(f"{b:g}")
        self.scan_step.set_selected(SCAN_STEPS.index(step))
        self.scan_mode.set_selected(sdr_banks.MODES.index(mode))

    def scan_live_cfg(self):
        return {"squelch_db": self.sc_sq.get_value(), "hang_s": self.sc_hang.get_value(),
                "dwell_s": self.sc_dwell.get_value(), "prio_every_s": self.sc_prio_every.get_value(),
                "record": self.sc_rec.get_active(), "lockouts": list(self.banks.data["lockouts"])}

    def on_scan_live(self):
        live = self.scan_live_cfg()
        self.scan_cfg.update({k: v for k, v in live.items() if k != "lockouts"})
        self.write_scan_ctl()
        self._save_later()

    def write_scan_ctl(self, cmd=None):
        if store.READONLY:
            return
        if cmd:
            self.scan_cmd_id = time.time()
        sdr_dsp.write_json(sdr_scan.SCAN_CTL, {**self.scan_live_cfg(), "cmd": cmd, "cmd_id": self.scan_cmd_id})

    def scan_cmd(self, cmd):
        if not sdr_jobs.current_job().startswith("scan"):
            self.toast("The scanner isn't running.")
            return
        self.write_scan_ctl(cmd)

    def scan_channels(self):
        """(channels, label) for the chosen source, or (None, error)."""
        k = self.scan_kind.get_active_name() or "bank"
        if k == "bank":
            i = self.scan_bank_dd.get_selected()
            names = self.banks.names()
            if i < len(names):
                b = self.banks.get(names[i])
                chans = [{"hz": m["hz"], "mode": m["mode"], "bw": m["bw"], "name": m["name"], "skip": m.get("skip")}
                         for m in b["memories"]]
                self.scan_cfg["bank"] = names[i]
                label = f"bank {names[i]}"
            else:
                chans = [{"hz": int(round(f["mhz"] * 1e6)), "mode": f["mode"] if f["mode"] in sdr_banks.MODES else "fm",
                          "name": f["name"], "bw": None} for f in self.settings.get("fav_freqs", [])]
                label = "favourites"
        elif k == "range":
            try:
                a = float(self.scan_start.get_text().replace(",", "."))
                b = float(self.scan_stop.get_text().replace(",", "."))
            except ValueError:
                return None, "Type the start and stop in MHz (or tap a preset)."
            a, b = min(a, b), max(a, b)
            step = SCAN_STEPS[self.scan_step.get_selected()]
            mode = sdr_banks.MODES[self.scan_mode.get_selected()]
            hzs = sdr_banks.range_channels(a * 1e6, b * 1e6, step)
            if len(hzs) >= 20000:
                return None, "That range has too many channels — use a bigger step or a narrower range."
            bw = min(step, sdr_banks.DEFAULT_BW[mode]) if mode in ("fm", "am") else None
            chans = [{"hz": h, "mode": mode, "bw": bw, "name": ""} for h in hzs]
            self.scan_cfg.update(start=a, stop=b, step=step, mode=mode)
            label = f"{a:g}–{b:g} MHz"
        else:
            key, label = self.scan_cats[self.scan_cat_dd.get_selected()]
            chans = [{"hz": int(round(e[2] * 1e6)), "mode": e[6], "name": e[1], "bw": None}
                     for e in freqdb.entries(key) if e[6] in sdr_banks.MODES]
        dev = self.sdr_dev()
        chans = [c for c in chans if not sdr_jobs.can_receive(dev, c["hz"])]
        if not chans:
            return None, "Nothing to scan there with this receiver (below 24 MHz it takes the HackRF or the Malachite)."
        return chans, label

    def on_scan2(self):
        dev = self.sdr_dev()
        if not dev:
            self.sdr_no_dev(self.sc_sub)
            return
        chans, label = self.scan_channels()
        if chans is None:
            self.toast(label)
            return
        live = self.scan_live_cfg()
        pi = self.sc_prio.get_selected()
        prio = self.prio_items[pi] if 0 < pi < len(self.prio_items) else None
        self.scan_cfg["prio_hz"] = prio["hz"] if prio else None
        self._save_later()
        cfg = dict(live, driver=dev, route=self.settings.get("sdr_audio", "speaker"), channels=chans, label=label,
                   prio={"hz": prio["hz"], "mode": prio["mode"], "bw": prio["bw"], "name": prio["name"]}
                   if prio else None)
        self.write_scan_ctl()
        sdr_dsp.write_json(sdr_scan.SCAN_STATUS, {"ts": time.time(), "state": "starting", "label": label})
        sdr_dsp.write_json(sdr_jobs.SCAN_CFG, cfg)
        self.sc_status.set_text(f"Starting: {len(chans)} channels ({label})…")

        def done(ok, msg):
            if not ok:
                self.sc_status.set_text("Scanner didn't start")
                self.toast(f"Scanner didn't start: {msg}")
        self.sdr_start_unit(sdr_jobs.scan_cmd(), f"scan {dev} {label}", done, restart=False)

    def on_scan_lock_current(self):
        st = self.read_scan_status()
        if not st or st.get("state") != "receiving" or not st.get("hz"):
            self.toast("Lock out works while the scanner is stopped on a signal (or use the hit list).")
            return
        self.sdr_toggle_lockout(st["hz"])

    def sdr_toggle_lockout(self, hz):
        on = self.banks.toggle_lockout(hz)
        self.write_scan_ctl()
        self._hits_sig = None
        self.fill_bank_list()
        self.toast(f"{hz / 1e6:.4f} MHz " + ("locked out — the scanner skips it" if on else "unlocked"))

    def on_clear_lockouts(self):
        n = len(self.banks.data["lockouts"])
        if not n:
            self.toast("No lockouts.")
            return
        self.sdr_confirm("Clear all lockouts?", f"{n} frequencies will be scanned again.", "Clear",
                         lambda: (self.banks.clear_lockouts(), self.write_scan_ctl(), self.fill_bank_list(),
                                  setattr(self, "_hits_sig", None)))

    def read_scan_status(self):
        try:
            with open(sdr_scan.SCAN_STATUS) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    # ================================================================== scan hits
    def sdr_hits_card(self):
        self.hits_list, sw = boxed_list(640)
        self.hits_lbl = L("", "row-sub", hexpand=True)
        return card("Scan hits", sw, hbox(self.hits_lbl, button("Clear log", self.on_hits_clear, "pill")),
                    icon="list")

    def read_hits(self, n=40):
        try:
            with open(sdr_scan.HITS, "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - 200_000))
                lines = f.read().decode("utf-8", "replace").splitlines()
        except OSError:
            return []
        out = []
        for ln in lines[-n:]:
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
        return out

    def fill_hits(self, force=False):
        try:
            st = os.stat(sdr_scan.HITS)
            sig = (st.st_size, st.st_mtime_ns, len(self.banks.data["lockouts"]), int(time.time() // 30))
        except OSError:
            sig = (0, 0, len(self.banks.data["lockouts"]), 0)
        if sig == self._hits_sig and not force:
            return
        self._hits_sig = sig
        hits = self.read_hits()
        clear(self.hits_list)
        for h in reversed(hits):
            hz = h.get("hz") or 0
            locked = self.banks.locked(hz)
            name = h.get("name") or sdr_banks.lookup_name(hz)
            title = (f"<b>{hz / 1e6:.4f}</b> MHz {esc((h.get('mode') or '').upper())}"
                     + (f"  {esc(name)}" if name else "") + ("  <span foreground='#fbbf24'>PRIORITY</span>"
                                                            if h.get("prio") else ""))
            sub = (f"{time.strftime('%H:%M:%S', time.localtime(h.get('t', 0)))} ({ago(h.get('t'))}) · "
                   f"+{h.get('snr', 0):.0f} dB · {sdr_jobs.fmt_dur(h.get('dur', 0))}"
                   + (" · recorded" if h.get("wav") and os.path.exists(h["wav"]) else ""))
            btns = [ibtn(None, lambda h=h: self.sdr_listen(h["hz"], h.get("mode") or "fm", None, None, h.get("name") or None),
                         "accent-btn", "Listen here", "play_arrow-fill"),
                    ibtn(None, lambda h=h: self.sdr_quick_save(h["hz"], h.get("mode"), h.get("name") or None),
                         tip="Save to the selected bank", icon="star"),
                    ibtn("Locked" if locked else "Lock", lambda hz=hz: self.sdr_toggle_lockout(hz),
                         "lock-on" if locked else "", "Skip this frequency when scanning")]
            if h.get("wav") and os.path.exists(h["wav"]):
                btns.insert(1, ibtn(None, lambda h=h: self.on_rec_play({"path": h["wav"]}), tip="Play the recording", icon="volume_up"))
            v = vbox(L(title, "row-title", markup=True), L(esc(sub), "row-sub", markup=True), spacing=1,
                     hexpand=True, valign=Gtk.Align.CENTER)
            self.hits_list.append(Gtk.ListBoxRow(child=hbox(v, *btns, spacing=8), activatable=False))
        if not hits:
            self.hits_list.append(Gtk.ListBoxRow(child=L("Nothing heard yet.", "row-sub"),
                                                 activatable=False))
        self.hits_lbl.set_text(f"Last {len(hits)} hits" if hits else "")
        self.sc_lock_lbl.set_text(f"{len(self.banks.data['lockouts'])} locked out")

    def on_hits_clear(self):
        self.sdr_confirm("Clear the hit log?", "The list of scanner hits is emptied (recordings are kept).", "Clear",
                         self._hits_clear)

    def _hits_clear(self):
        try:
            open(sdr_scan.HITS, "w").close()
        except OSError:
            pass
        self.fill_hits(True)

    # ================================================================== periodic
    def sdr_tools_tick(self):
        if getattr(self, "stack", None) is None or self.stack.get_visible_child_name() not in self.SDR_PAGES:
            return True
        self._tick()
        return True

    def _tick(self):
        job = sdr_jobs.current_job()
        # scanner status
        if job.startswith("scan"):
            st = self.read_scan_status() or {}
            s = st.get("state")
            if s == "receiving" and st.get("hz"):
                self.sc_status.set_text(f"{st['hz'] / 1e6:.4f} MHz {(st.get('mode') or '').upper()}  "
                                        f"{st.get('name') or ''}  +{st.get('snr') or 0:.0f} dB"
                                        + ("  · HOLD" if st.get("hold") else ""))
            elif s == "scanning":
                self.sc_status.set_text(f"Scanning {st.get('label', '')}" + ("  · HOLD" if st.get("hold") else ""))
            elif s == "error":
                self.sc_status.set_text("Scanner stopped")
            elif s:
                self.sc_status.set_text(st.get("msg") or s.capitalize())
            self.sc_sub.set_text(st.get("msg") if s == "error" else
                                 f"{st.get('channels', 0)} channels in {st.get('blocks', 0)} tunings · "
                                 f"one sweep {st.get('sweep_s', 0):.2f} s" if st.get("blocks") else "")
            self.sc_hold_btn.set_label("Release" if st.get("hold") else "Hold")
        else:
            st = self.read_scan_status() or {}
            if st.get("state") == "error" and time.time() - st.get("ts", 0) < 120:
                self.sc_status.set_text("Scanner stopped")
                self.sc_sub.set_text(st.get("msg", ""))
            else:
                self.sc_status.set_text("Scanner idle")
                self.sc_sub.set_text("")
        self.fill_hits()
        if self.sdr_changing:           # between two jobs: nothing below has stopped
            return
        if self.ls_on and not job.startswith("listen"):
            self.ls_on = False
            self.ls_lbl.set_text("Stopped: the receiver is busy, or was unplugged.")
        # listen recording
        if self.ls_rec_btn.get_active():
            if not job.startswith("listen"):
                self._set_rec_btn(False)
                self.ls_rec_path = None
                self.sdr_write_audio_ctl()
            else:
                try:
                    with open(sdr_dsp.AUDIO_STATUS) as f:
                        a = json.load(f)
                    face(self.ls_rec_btn, sdr_jobs.fmt_dur(a.get("rec_s", 0)) if a.get("rec") else "Not recording: disk full?",
                         "fiber_manual_record-fill")
                except (OSError, ValueError):
                    pass
        else:
            face(self.ls_rec_btn, "Record", "fiber_manual_record-fill")
        # IQ recording progress
        if self.iq_rec:
            if job.startswith("iqrec"):
                size = os.path.getsize(self.iq_rec) if os.path.exists(self.iq_rec) else 0
                face(self.iq_btn, sdr_jobs.fmt_size(size), "fiber_manual_record-fill")
            else:
                self.iq_rec = None
                self.iq_btn.set_label("Record IQ")
        # playback finished?
        if self.rec_proc and self.rec_proc.poll() is not None:
            self.rec_proc = None
            self.rec_playing = None
        self.fill_recordings(recording=bool(self.ls_rec_path or self.iq_rec or job.startswith("scan")))
