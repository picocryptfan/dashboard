"""Log page: QSO logbook with quick entry, POTA activation and ADIF export."""
import time

from gi.repository import GLib, Gtk

import logbook
import radio
from icons import sym
from ui import (L, button, card, clear, dropdown, esc, hbox, keyboard_on_focus, page_grid, row, scrolled, tile,
                two_taps)

LOG_MODES = ["SSB", "FM", "CW", "FT8", "FT4", "JS8", "AM", "RTTY", "PSK31", "FreeDV", "Other"]
LOG_BANDS = [b[0] for b in radio.BANDS]


def entry(placeholder, app, width=None, caps=True):
    e = Gtk.Entry(placeholder_text=placeholder, hexpand=True)
    if width:
        e.set_width_chars(width)
    if caps:
        def upper(w):
            t, at = w.get_text(), w.get_position()
            if t != t.upper():
                w.set_text(t.upper())
                w.set_position(at)
        e.connect("changed", upper)
    return keyboard_on_focus(e, app)


class LogPage:
    park_due = None

    def build_log_page(self):
        g = page_grid()
        # stats
        t1, self.l_today, _ = tile("Today (UTC)", "0", "QSOs", "value-l")
        t2, self.l_total, _ = tile("Total", "0", "QSOs", "value-l")
        t3, self.l_grids, _ = tile("Grids", "0", "", "value-l")
        t4, self.l_park, self.l_park_u = tile("Park today", "—", "", "value-l")
        g.attach(hbox(t1, t2, t3, t4, homogeneous=True), 0, 0, 2, 1)
        # quick log
        self.q_call = entry("Callsign", self)
        self.q_call.connect("changed", self.on_call_typed)
        self.q_worked = L("", "row-sub")
        self.q_sent = entry("Sent (59)", self, 6)
        self.q_rcvd = entry("Rcvd (59)", self, 6)
        self.q_park = entry("Their park (POTA)", self)
        self.q_name = entry("Name / notes", self, caps=False)
        self.q_band = dropdown(LOG_BANDS, LOG_BANDS.index("20m"))
        self.q_mode = dropdown(LOG_MODES, 0)
        self.q_freq = L("", "row-sub")
        log = button("Log QSO", self.on_log_qso, "big accent-btn", "save")
        g.attach(card("Log a contact", self.q_call, self.q_worked, hbox(self.q_sent, self.q_rcvd, homogeneous=True),
                      hbox(self.q_band, self.q_mode, homogeneous=True), self.q_freq, self.q_park, self.q_name, log,
                      L("FT8/FT4 (WSJT-X) and JS8Call contacts are logged automatically. Every contact is "
                        "stamped with your GPS grid.", "row-sub"), icon="edit_note"), 0, 1, 1, 1)
        # activation
        self.a_park = entry("My park, e.g. CA-0123 (blank = not activating)", self)
        self.a_park.set_text(self.settings.get("my_park", ""))
        self.a_park.connect("changed", self.on_my_park)
        self.a_info = L("", "row-sub")
        exp_park = button("Export latest activation", self.on_export_park, "big")
        exp_all = button("Export whole log", self.on_export_all, "big")
        g.attach(card("POTA activation", self.a_park, self.a_info, hbox(exp_park, exp_all, homogeneous=True),
                      L("Exports are ADIF files in ~/Documents/Logs, ready to upload to POTA, LoTW or QRZ.", "row-sub"),
                      icon="park"), 0, 2, 1, 1)
        # log list
        self.log_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.log_list.add_css_class("rows")
        g.attach(card("Recent contacts", self.log_list, icon="history", vexpand=True), 1, 1, 1, 2)
        self._log_seen = None
        return scrolled(g)

    def on_call_typed(self, e):
        c = e.get_text().strip()
        if len(c) >= 3:
            n = self.logbook.worked(c)
            sp = next((s for s in self.stations if s["call"] == c), None)
            hint = f"Worked {n}× before" if n else "New station"
            if sp:
                hint += f" · heard {sp['snr']:+d} dB in {sp['grid']}"
            st = self.aprs.stations.get(c)
            if st:
                hint += " · on APRS"
            self.q_worked.set_text(hint)
        else:
            self.q_worked.set_text("")

    def on_my_park(self, _entry):
        if self.park_due:
            GLib.source_remove(self.park_due)
        self.park_due = GLib.timeout_add(1500, self.set_park)       # once the typing stops

    def set_park(self):
        if self.park_due:
            GLib.source_remove(self.park_due)
            self.park_due = None
        park = self.a_park.get_text().strip().upper()
        if park != self.settings.get("my_park", ""):
            self.settings["my_park"] = park
            self.save_settings()
            self.refresh_log(force=True)
        return False

    def on_log_qso(self):
        call = self.q_call.get_text().strip()
        if not call:
            self.toast("Enter a callsign first.")
            return
        self.set_park()
        f = self.rig.freq
        band = logbook.band_for(f) if f else LOG_BANDS[self.q_band.get_selected()]
        mode = LOG_MODES[self.q_mode.get_selected()]
        ok = self.logbook.add(call=call, freq=f, band=band, mode=mode,
                              rst_sent=self.q_sent.get_text().strip() or ("59" if mode in ("SSB", "FM", "AM") else "599"),
                              rst_rcvd=self.q_rcvd.get_text().strip() or ("59" if mode in ("SSB", "FM", "AM") else "599"),
                              their_park=self.q_park.get_text().strip() or None,
                              comment=self.q_name.get_text().strip() or None, source="manual")
        if ok:
            for w in (self.q_call, self.q_sent, self.q_rcvd, self.q_park, self.q_name):
                w.set_text("")
            self.q_call.grab_focus()
        else:
            self.toast("Already logged in the last 2 minutes.")

    def on_qso_logged(self, rec):
        GLib.idle_add(lambda: (self.toast(f"Logged {rec['call']} {rec.get('band') or ''} {rec.get('mode') or ''}"),
                               self.refresh_log(force=True), False)[-1])

    def on_log_change(self):
        self.refresh_log()
        return False

    def on_export_park(self):
        self.set_park()
        park = self.settings.get("my_park")
        if not park:
            self.toast("Set your park first.")
            return
        p, n = self.logbook.export(park=park)
        self.toast(f"Saved {n} QSOs to {p}")

    def on_export_all(self):
        p, n = self.logbook.export()
        self.toast(f"Saved {n} QSOs to {p}")

    def refresh_log(self, force=False):
        f = self.rig.freq
        if f:
            b = radio.band_of(f)
            self.q_freq.set_text(f"From radio: {f / 1e6:.4f} MHz ({b}) {self.rig.mode or ''}")
            if b in LOG_BANDS:
                self.q_band.set_selected(LOG_BANDS.index(b))
        else:
            self.q_freq.set_text("Radio not connected — choose band and mode.")
        if not force and self._log_seen == self.logbook.version:
            return
        self._log_seen = self.logbook.version
        st = self.logbook.stats()
        self.l_today.set_text(str(st["today"]))
        self.l_total.set_text(str(st["total"]))
        self.l_grids.set_text(str(st["grids"]))
        park = self.settings.get("my_park", "")
        n = dict(st["parks_today"]).get(park, 0) if park else 0
        self.l_park.set_text(str(n) if park else "—")
        self.l_park_u.set_text(park)
        if park:
            self.a_info.set_text(f"Activating {park}: {n} QSOs today (UTC) — "
                                 + ("valid activation (10+)" if n >= 10 else f"{10 - n} more for a valid activation"))
        else:
            self.a_info.set_text("Not activating. Contacts are logged without a park.")
        clear(self.log_list)
        rows = self.logbook.recent(60)
        for q in rows:
            t = time.gmtime(q["ts"])
            dl = Gtk.Button(icon_name=sym("delete"), valign=Gtk.Align.CENTER)
            dl.add_css_class("flat")
            two_taps(dl, "Tap again to delete", lambda i=q["id"]: (self.logbook.delete(i), self.refresh_log(True)))
            sub = f"{time.strftime('%b %d %H:%MZ', t)} · {q['band'] or ''} {esc(q['mode'] or '')} · " \
                  f"{esc(q['rst_sent'] or '-')}/{esc(q['rst_rcvd'] or '-')}"
            if q["gridsquare"]:
                sub += f" · {esc(q['gridsquare'])}"
            if q["their_park"]:
                sub += f" · P2P {esc(q['their_park'])}"
            if q["my_park"]:
                sub += f" · at {esc(q['my_park'])}"
            self.log_list.append(row(f"{esc(q['call'])}", sub + (f"\n{esc(q['comment'])}" if q["comment"] else ""),
                                     right=dl))
        if not rows:
            self.log_list.append(row("<span alpha='60%'>No contacts yet</span>", None))
