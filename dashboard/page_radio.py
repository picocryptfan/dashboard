"""Radio page: rig control, decodes, PSK Reporter search, APRS, propagation, app launchers."""
import json
import threading
import time

from gi.repository import Gio, GLib, Gtk

import feeds
import mesh
import meshport
import radio
import radios
import store
import units
from geo import dist_bearing, km_apart, to_grid
from mapview import grid_centre
from page_map import BAND_NAMES
from ui import (L, ago, button, card, channel_button, clear, dropdown, esc, hbox, keyboard_on_focus, page_grid, row, scrolled,
                snr_chip, tile, toggle_group, vbox)

BAND_RANGE = {b[0]: (b[1], b[2]) for b in radio.BANDS}
MODES = ["All modes", "FT8", "FT4", "JS8", "WSPR", "CW", "PSK31", "RTTY", "FST4", "Q65", "MSK144"]
FT8_FREQ = {"160m": 1840000, "80m": 3573000, "60m": 5357000, "40m": 7074000, "30m": 10136000,
            "20m": 14074000, "17m": 18100000, "15m": 21074000, "12m": 24915000, "10m": 28074000,
            "6m": 50313000, "2m": 144174000}
LAUNCHERS = [("JS8Call", "JS8Call.desktop"), ("FreeDV", "freedv.desktop"),
             ("GridTracker", "gridtracker2.desktop"), ("CHIRP", "chirp.desktop"), ("SDR++", "sdrpp.desktop"),
             ("YAAC", "yaac.desktop"), ("fldigi", "fldigi.desktop"), ("QSSTV", "qsstv.desktop"), ("SatDump", "satdump.desktop")]
PSK_WINDOWS = [("15 min", 900), ("1 hour", 3600), ("6 hours", 21600), ("24 hours", 86400)]
CACHE = feeds.CACHE


def launchers():
    """[(name, desktop file, icon)] of the radio programs that are installed."""
    out = []
    for name, did in LAUNCHERS:
        try:
            info = Gio.DesktopAppInfo.new(did)
        except TypeError:
            continue
        if info:
            out.append((name, did, info.get_icon()))
    return out


class RadioPage:
    RADIO_PAGES = ("radio",)
    APRS_ROWS = 6

    def build_radio_page(self):
        g = page_grid()
        # ---- rig
        self.freq_lbl = L("--.---.---", "freq dim", wrap=False)
        self.rig_lbl = L("", "body dim")
        self.band_btns = {}
        fb = Gtk.FlowBox(max_children_per_line=6, min_children_per_line=4, selection_mode=Gtk.SelectionMode.NONE,
                         homogeneous=True, column_spacing=8, row_spacing=8)
        for b, f in FT8_FREQ.items():
            btn = channel_button(b, f, lambda b=b, f=f: self.on_band(f, at=self.band_btns[b]),
                                 "band")
            self.band_btns[b] = btn
            fb.append(btn)
        g.attach(card("Radio", self.freq_lbl, self.rig_lbl, L("FT8 calling frequencies (MHz) — tap to tune", "row-sub"),
                      fb, icon="radio"), 0, 0, 1, 1)
        # ---- PSK reporter
        self.psk_entry = keyboard_on_focus(Gtk.SearchEntry(placeholder_text="Callsign or grid (blank = near me)",
                                                           hexpand=True), self)
        if self.settings.get("callsign", "N0CALL") != "N0CALL":
            self.psk_entry.set_text(self.settings.get("callsign", ""))
        self.psk_entry.connect("activate", self.on_psk)
        self.psk_role = toggle_group([("tx", "Who heard it"), ("rx", "What it heard"), ("both", "Both")], "tx")
        self.psk_band = dropdown(BAND_NAMES)
        self.psk_mode = dropdown(MODES)
        self.psk_win = dropdown([w[0] for w in PSK_WINDOWS], 1)
        go = button("Search", self.on_psk, "big accent-btn", "search")
        self.psk_lbl = L("Results show on the map. Internet needed; PSK Reporter allows one search per 5 minutes.",
                         "row-sub")
        g.attach(card("PSK Reporter", self.psk_entry, self.psk_role,
                      hbox(self.psk_band, self.psk_mode, self.psk_win, go, homogeneous=False),
                      self.psk_lbl, icon="cell_tower"), 0, 1, 1, 1)
        # ---- APRS
        self.aprs_status = L("", "row-sub")
        self.aprs_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.aprs_list.add_css_class("rows")
        self.aprs_list.connect("row-activated", self.on_radio_row)
        show = button("Show on map", lambda: (self.set_layer("aprs", True), self.go_page("map"),
                                              self.open_list("aprs")), "pill")
        self.aprs_sw = Gtk.Switch(active=self.layers.get("aprs", False), valign=Gtk.Align.CENTER)
        self.aprs_sw.connect("notify::active", lambda s, _p: self.set_layer("aprs", s.get_active()))
        g.attach(card("APRS (receive)", self.aprs_status, self.aprs_list, show, icon="location_on",
                      extra=self.aprs_sw), 0, 2, 1, 1)
        # ---- decodes
        self.digi_lbl = L("", "row-sub")
        self.dec_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.dec_list.add_css_class("rows")
        self.dec_list.connect("row-activated", self.on_radio_row)
        g.attach(card("Decodes (WSJT-X / JS8Call)", self.digi_lbl, self.dec_list, icon="list"),
                 1, 0, 1, 2)
        # ---- propagation
        t1, self.p_sfi, _ = tile("Solar flux", "—")
        t2, self.p_k, _ = tile("K index", "—")
        t3, self.p_a, _ = tile("A index", "—")
        t4, self.p_muf, _ = tile("MUF nearby", "—", "MHz")
        self.p_bands = Gtk.Grid(column_spacing=8, row_spacing=6, column_homogeneous=True)
        self.p_sub = L("", "row-sub")
        more = hbox(button("Which band reaches where", self.open_prop, "pill accent-btn", "query_stats"), button("Azimuth map", self.open_azimuth, "pill", "explore"), spacing=8)
        g.attach(card("Propagation", hbox(t1, t2, t3, t4, homogeneous=True), self.p_bands, self.p_sub, more,
                      icon="public"), 1, 2, 1, 1)
        # ---- launchers
        lf = Gtk.FlowBox(max_children_per_line=10, min_children_per_line=5, selection_mode=Gtk.SelectionMode.NONE,
                         homogeneous=True, column_spacing=10, row_spacing=10)
        for name, did, icon in launchers():
            b = Gtk.Button()
            b.add_css_class("launch")
            img = Gtk.Image.new_from_gicon(icon) if icon else Gtk.Image(icon_name="application-x-executable")
            b.set_child(vbox(img, Gtk.Label(label=name), spacing=6, valign=Gtk.Align.CENTER))
            b.connect("clicked", lambda _b, d=did: self.launch(d))
            lf.append(b)
        g.attach(card("Apps", lf, icon="apps"), 0, 4, 2, 1)
        # ---- Meshtastic
        self.mesh_sw = Gtk.Switch(active=self.settings.get("mesh_on", False), valign=Gtk.Align.CENTER)
        self.mesh_sw.connect("notify::active", lambda *_: self.on_mesh_toggle())
        self.mesh_port = keyboard_on_focus(Gtk.Entry(placeholder_text="auto, /dev/ttyACM0 or tcp:192.168.1.50",
                                                     hexpand=True), self)
        self.mesh_port.set_text(self.settings.get("mesh_port", "auto"))
        self.mesh_port.connect("activate", lambda *_: self.on_mesh_toggle())
        self.mesh_status = L("", "body dim")
        self.core_sw = Gtk.Switch(active=self.settings.get("meshcore_on", False), valign=Gtk.Align.CENTER)
        self.core_sw.connect("notify::active", lambda *_: self.on_mesh_toggle())
        self.core_port = keyboard_on_focus(Gtk.Entry(placeholder_text="auto, bluetooth 123456 or tcp:192.168.1.51", hexpand=True), self)
        self.core_port.set_text(self.settings.get("meshcore_port", "auto"))
        self.core_port.connect("activate", lambda *_: self.on_mesh_toggle())
        self.core_status = L("", "body dim")
        self.core_advert = button("Announce this radio", self.on_mesh_advert, "key")
        self.core_advert.set_visible(False)
        self.mesh_nodes = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.mesh_nodes.add_css_class("rows")
        self.mesh_msgs = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.mesh_msgs.add_css_class("rows")
        self.mesh_to = Gtk.DropDown.new_from_strings(["Everyone"])
        self.mesh_to_ids = ["^all"]
        self.mesh_text = keyboard_on_focus(Gtk.Entry(placeholder_text="Message",
                                                     hexpand=True, max_length=200), self)
        self.mesh_text.connect("activate", lambda *_: self.on_mesh_send())
        g.attach(card("Mesh radios (LoRa text)",
                      hbox(L("Meshtastic", "body", wrap=False), self.mesh_port), self.mesh_status,
                      hbox(self.core_sw, L("MeshCore", "body", wrap=False), self.core_port, self.core_advert), self.core_status,
                      hbox(vbox(L("Messages", "card-title"), self.mesh_msgs, hexpand=True),
                           vbox(L("Nodes", "card-title"), self.mesh_nodes, hexpand=True), homogeneous=True,
                           spacing=16),
                      hbox(self.mesh_to, self.mesh_text,
                           button("Send", self.on_mesh_send, "big accent-btn", "send")),
                      L("Off-grid text messaging and positions through a Meshtastic or MeshCore radio (USB cable or Wi-Fi). "
                        "Nodes with positions show on the map.", "row-sub"),
                      icon="hub", extra=self.mesh_sw), 0, 3, 2, 1)
        return scrolled(g)

    def on_radio_row(self, lb, r):
        if hasattr(r, "item"):
            self.go_page("map")
            self.select_object(*r.item, centre=True)

    # ------------------------------------------------------------------ PSK
    def on_psk(self, *_):
        target = self.psk_entry.get_text().strip().upper()
        if not target:
            if not self.me:
                self.psk_lbl.set_text("No GPS position — type a callsign or grid.")
                return
            target = to_grid(*self.me, 4)
        role = self.psk_role.get_active_name() or "tx"
        band = BAND_NAMES[self.psk_band.get_selected()]
        rng = BAND_RANGE.get(band)
        mode = MODES[self.psk_mode.get_selected()]
        mode = "All" if mode == "All modes" else mode
        secs = PSK_WINDOWS[self.psk_win.get_selected()][1]
        self.psk_lbl.set_text(f"Searching PSK Reporter for {target}…")

        def work():
            reps, msg = self.psk.query(target, role, rng, mode, secs)
            GLib.idle_add(self.psk_done, target, reps, msg)
        threading.Thread(target=work, daemon=True).start()

    def psk_done(self, target, reps, msg):
        if reps is None:            # no answer: keep showing the last results
            self.psk_lbl.set_text(msg)
            return False
        self.psk_reports = reps
        self.psk_target = target if not (len(target) in (2, 4) and target[2:].isdigit()) else None
        last = store.read_json(f"{CACHE}/psk_last.json")
        if last:
            store.write_json(f"{CACHE}/psk_last.json", {**last, "target": self.psk_target})
        far = None
        for r in reps:
            a, b = grid_centre(r["tx_loc"][:6]), grid_centre(r["rx_loc"][:6])
            if a and b:
                d = dist_bearing(*a, *b)[0]
                if far is None or d > far[0]:
                    far = (d, r)
        extra = f" · farthest {units.far(far[0] * 1000)} ({far[1]['tx']} → {far[1]['rx']})" if far else ""
        self.psk_lbl.set_text(msg + extra)
        self.toast(f"PSK Reporter {target}: {msg}")
        if reps:
            self.show_psk()
        self.map.queue_draw()
        return False

    def show_psk(self):
        """The reports on the map."""
        self.set_layer("psk", True)
        self.go_page("map")
        self.map.set_center(self.map.lat, self.map.lon, min(self.map.zoom, 3.5))
        self.open_list("psk")

    # ------------------------------------------------------------------ refresh
    def on_band(self, f, dev=None, at=None):
        """A band key: the transceiver goes there, or a receiver listens there if that is what is plugged in or chosen."""
        if dev is None:
            if self.radio_ask("bands", f, lambda r: self.on_band(f, r), at):
                return
            dev = self.radio_for("bands", f)
        if dev == "rig":
            self.rig.set_freq(f, "PKTUSB", "USB")
        elif dev in radios.connected:
            self.cx_tune(dev, f, "data")
        elif dev:
            self.go_page("sdr")
            self.sdr_listen(f, "usb", name="FT8", dev=dev)
        else:
            self.toast(self.radio_why)

    # ---------------------------------------------------------------- mesh radios: Meshtastic and MeshCore
    def on_mesh_toggle(self):
        self.settings["mesh_on"] = self.mesh_sw.get_active()
        self.settings["mesh_port"] = self.mesh_port.get_text().strip() or "auto"
        self.settings["meshcore_on"] = self.core_sw.get_active()
        self.settings["meshcore_port"] = self.core_port.get_text().strip() or "auto"
        self.save_settings()
        self.mesh.look_again()
        if self.mesh_sw.get_active() or self.core_sw.get_active():
            self.set_layer("mesh", True)

    def on_mesh_send(self):
        t = self.mesh_text.get_text().strip()
        if not t:
            return
        i = self.mesh_to.get_selected()
        to = self.mesh_to_ids[i] if i < len(self.mesh_to_ids) else "^all"
        long = self.mesh.too_long(t, to)
        if long:
            self.toast(long)
        elif self.mesh.send(t, to):
            self.mesh_text.set_text("")
        else:
            self.toast(f"{self.mesh.net_of(to).title} radio not connected.")

    def on_mesh_advert(self):
        """MeshCore: only who has heard this radio's call can write to it. It is sent by hand."""
        if not self.mesh.advert():
            self.toast("MeshCore radio not connected.")

    def on_mesh_paired(self, setting):
        """The radio's PIN is needed only once."""
        entry = self.core_port if setting == "meshcore" else self.mesh_port
        self.settings[f"{setting}_port"] = meshport.bare(self.settings.get(f"{setting}_port", "auto"))
        entry.set_text(self.settings[f"{setting}_port"])
        self.save_settings()

    def on_mesh_failed(self, why):
        self.toast(f"The mesh message wasn't sent: {why}")
        return False

    def on_mesh_text(self, m):
        self.toast(f"Mesh {self.mesh.name(m.get('frm'))}: {m.get('text', '')[:80]}")
        return False

    def refresh_mesh(self):
        ms = self.mesh
        for net, label in ((ms.nets["meshtastic"], self.mesh_status), (ms.nets["meshcore"], self.core_status)):
            label.set_text(", ".join(x for x in (net.status[:1].upper() + net.status[1:], f"this radio: {net.me}" if net.me and net.status == "connected" else "",
                                                 f"{len(net.nodes)} nodes" if net.nodes else "") if x))
        self.core_advert.set_visible(ms.nets["meshcore"].status == "connected")
        nodes, both = ms.nodes, sum(n.on() for n in ms.nets.values()) > 1
        sig = (len(ms.messages), [m.get("ok") for m in ms.messages[-8:]], sorted(nodes), both, len(ms.nets["meshcore"].channels), int(time.time() // 30))
        if sig == getattr(self, "_mesh_sig", None):
            return
        self._mesh_sig = sig
        clear(self.mesh_msgs)
        for m in reversed(ms.messages[-8:]):
            who = "You" if m.get("dir") == "out" else ms.named(m, "frm")
            to = "" if m.get("to") in (None, "^all") else f" → {ms.named(m, 'to')}"
            end = [ago(m.get("ts", 0)), mesh.NAMES.get(m.get("net", "meshtastic")) if both else "", f"SNR {m['snr']:.1f}" if m.get("snr") is not None else ""]
            if m.get("dir") == "out" and "ok" in m:
                end.append("arrived" if m["ok"] else "on its way" if m["ok"] is None and time.time() - m.get("ts", 0) < 180 else "no answer")
            self.mesh_msgs.append(row(f"<b>{esc(who)}</b>{esc(to)}  <span alpha='55%'>{', '.join(x for x in end if x)}</span>",
                                      esc(m.get("text", ""))))
        if not ms.messages:
            self.mesh_msgs.append(row("<span alpha='60%'>No messages yet</span>"))
        clear(self.mesh_nodes)
        nodes = sorted(nodes.values(), key=lambda n: -(n.get("heard") or 0))
        for n in nodes[:8]:
            bits = [x for x in (mesh.NAMES[n["net"]] if both else "", n.get("kind")) if x]
            if self.me and n.get("lat") is not None:
                bits.append(units.far((dist_bearing(*self.me, n['lat'], n['lon'])[0]) * 1000))
            if n.get("snr") is not None:
                bits.append(f"SNR {n['snr']:.1f}")
            if n.get("batt") is not None:
                bits.append(f"battery {n['batt']}%")
            if n.get("heard"):
                bits.append(ago(n["heard"]))
            self.mesh_nodes.append(row(f"<b>{esc(n.get('long') or n['id'])}</b>  <span alpha='55%'>{esc(n.get('short', ''))}</span>",
                                       esc(", ".join(bits))))
        if not nodes:
            self.mesh_nodes.append(row("<span alpha='60%'>No nodes heard</span>"))
        to = ms.everyone()
        if to != getattr(self, "_mesh_to", None):
            i, self._mesh_to = self.mesh_to.get_selected(), to
            was = self.mesh_to_ids[i] if i < len(self.mesh_to_ids) else None
            self.mesh_to_ids = [i for i, _ in to]
            self.mesh_to.set_model(Gtk.StringList.new([name for _, name in to]))
            if was in self.mesh_to_ids:                 # the list changes while someone writes: the message still goes to the same person
                self.mesh_to.set_selected(self.mesh_to_ids.index(was))

    def refresh_radio(self):
        self.refresh_mesh()
        f = self.rig.freq
        band = radio.band_of(f) if f else None
        if f:
            self.freq_lbl.set_text(f"{f // 1000000}.{f // 1000 % 1000:03d}.{f % 1000:03d}")
            self.freq_lbl.remove_css_class("dim")
            vd = f" · supply {self.rig.vd:.1f} V" if self.rig.vd else ""
            self.rig_lbl.set_text(f"{self.rig.mode or ''} · {band}{vd}")
        else:
            self.freq_lbl.set_text("--.---.---")
            self.freq_lbl.add_css_class("dim")
            self.rig_lbl.set_text(f"Radio not connected: {self.rig.status}.")
        for b, btn in self.band_btns.items():
            (btn.add_css_class if b == band else btn.remove_css_class)("on")
        self.digi_lbl.set_text(f"{self.listen_status['wsjtx']}  ·  {self.listen_status['js8']}")
        if self.db.version != getattr(self, "_dec_seen", None):
            self._dec_seen = self.db.version
            self.fill_decodes(self.db.recent(3600, 40))
        # APRS
        self.aprs_status.set_text(self.aprs.status)
        with self.aprs.lock:
            sts = sorted(self.aprs.stations.values(), key=lambda s: -s["ts"])[:self.APRS_ROWS]
        sig = tuple((s["call"], int(s["ts"])) for s in sts)
        if sig != getattr(self, "_aprs_seen", None):
            self._aprs_seen = sig
            clear(self.aprs_list)
            for s in sts:
                d = f"{units.far((dist_bearing(*self.me, s['lat'], s['lon'])[0]) * 1000)} · " if self.me else ""
                r = row(f"{esc(s['call'])}  <span alpha='55%'>{esc(s['sym'])}</span>",
                        f"{d}{esc(s['via'])} · {time.strftime('%H:%M', time.localtime(s['ts']))}")
                r.item = ("aprs", s)
                self.aprs_list.append(r)
            if not sts:
                self.aprs_list.append(row("<span alpha='60%'>No stations yet</span>",
                                          "Turn APRS on (switch above). Online it fills in within a minute."))
        self.refresh_propagation()

    def fill_decodes(self, rows):
        clear(self.dec_list)
        for ts, call, grid, snr, freq, bnd, mode, src in rows:
            r = row(f"{esc(call)}  <span alpha='55%'>{esc(grid or '')}</span>",
                    f"{time.strftime('%H:%M', time.localtime(ts))} · {bnd} {esc(mode or '')}"
                    + (f" · {units.far((dist_bearing(*self.me, *grid_centre(grid))[0]) * 1000)}"
                       if self.me and grid and grid_centre(grid) else ""),
                    right=snr_chip(snr))
            sp = next((s for s in self.stations if s["call"] == call), None)
            if sp:
                r.item = ("spot", sp)
            self.dec_list.append(r)
        if not rows:
            self.dec_list.append(row("<span alpha='60%'>No decodes in the last hour</span>",
                                     "Start WSJT-X or JS8Call with the radio connected."))

    def refresh_propagation(self):
        s = self.prop.get("solar")
        pos = self.me or (self.map.lat, self.map.lon)
        if s:
            self.p_sfi.set_text(s["solarflux"] or "—")
            k = radio.k_index(self.prop)
            self.p_k.set_text(f"{k:.0f}" if k is not None else "—")
            self.p_a.set_text(s["aindex"] or "—")
            for c in ("good", "fair", "poor"):
                self.p_k.remove_css_class(c)
            if k is not None:
                self.p_k.add_css_class("good" if k <= 2 else "fair" if k <= 4 else "poor")
            sig = json.dumps(s.get("bands"))
            if sig != getattr(self, "_bands_seen", None):
                self._bands_seen = sig
                clear(self.p_bands)
                rows = {}
                for b in s.get("bands", []):
                    rows.setdefault(b["band"], {})[b["time"]] = b["cond"]
                self.p_bands.attach(L("", "card-title"), 0, 0, 1, 1)
                for i, band in enumerate(rows, 1):
                    self.p_bands.attach(L(band, "card-title", xalign=0.5), i, 0, 1, 1)
                for j, tod in enumerate(("day", "night"), 1):
                    self.p_bands.attach(L(tod.title(), "row-sub"), 0, j, 1, 1)
                    for i, band in enumerate(rows, 1):
                        c = rows[band].get(tod, "?")
                        lb = L(c, ["chip", {"Good": "good", "Fair": "warn", "Poor": "bad"}.get(c, "")], xalign=0.5)
                        self.p_bands.attach(lb, i, j, 1, 1)
            age = (time.time() - self.prop.get("solar_fetched", 0)) / 3600
            sub = f"HamQSL {s['updated']}" + (f" ({age:.0f} h old)" if age >= 1.5 else "") + \
                  f" · geomag {s['geomagfield']} · noise {s['signalnoise']}"
        else:
            sub = "No propagation data yet — needs internet once, then shows the last values offline."
        mufs = self.prop.get("muf", [])
        if mufs:
            m = min(mufs, key=lambda m: km_apart(*pos, m["lat"], m["lon"]))
            self.p_muf.set_text(f"{m['mufd']:.1f}")
            sub += f"\nMUF from {m['name']} ({units.far((km_apart(*pos, m['lat'], m['lon'])) * 1000)}) · " \
                   f"foF2 {m.get('fof2') or '?'} MHz = NVIS ceiling"
        ev = radio.sun_events(*pos)
        hm = lambda t: time.strftime("%H:%M", time.localtime(t)) if t else "--:--"  # noqa: E731
        sub += f"\nGreyline {hm(ev['dawn'])}–{hm(ev['sunrise'])} and {hm(ev['sunset'])}–{hm(ev['dusk'])}"
        self.p_sub.set_text(sub)
