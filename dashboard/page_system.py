"""System page: tablet power, heater, GPS/clock, trip computer, SDR, services, settings, actions."""
import socket
import subprocess
import sys
import threading
import time

from gi.repository import Adw, GLib, Gtk

import backup
import feeds
import portapack
import sdr_jobs
import smallwin
import store
import units
import upright
from credits import CREDITS
from geo import fmt_dm
from icons import sym
from ui import (HOME, L, ago, button, card, clear, hbox, heater, keyboard_on_focus, page_grid, plasma, scrolled, spawn, tabkeys, tile,
                toggle_group, two_taps, vbox)

SERVICES = [("gpsd", "GPS (gpsd)", "system", "gpsd.service"),
            ("rigctld", "Radio control (rigctld)", "port", 4532),
            ("direwolf", "APRS modem (Direwolf)", "port", 8001),
            ("kiwix", "Offline docs (kiwix-serve)", "port", 8090),
            ("osmscout", "Offline search & routing", "port", 8553)]


def port_open(p):
    try:
        socket.create_connection(("127.0.0.1", p), timeout=0.3).close()
        return True
    except OSError:
        return False


SDR_JOBS = {"off": "Receivers idle.", "aprs": "Receiving APRS on 144.390",
            "sensors": "Decoding 433/315 MHz sensors", "listen": "Listening"}


def read_status():
    """What the System page shows. Takes a second or so, so it runs in the background."""
    st = feeds.tablet_status()
    st["services"] = {key: port_open(arg) if kind == "port" else
                      subprocess.run(["systemctl", "is-active", "-q", arg]).returncode == 0
                      for key, _, kind, arg in SERVICES}
    try:
        st["sdr"] = subprocess.run([f"{HOME}/.local/bin/sdr-mode", "status"], capture_output=True, text=True,
                                   timeout=5).stdout.split() or ["off"]
    except (OSError, subprocess.SubprocessError):
        st["sdr"] = ["off"]
    try:
        st["devs"] = portapack.usb_state()
        st["stick"] = next((s["name"] for s in backup.sticks()), "")
    except (OSError, ValueError, subprocess.SubprocessError):
        st["devs"], st["stick"] = set(), ""
    return st


class SystemPage:
    system_busy = False

    def build_system_page(self):
        g = page_grid()
        g.set_column_homogeneous(True)
        # tablet battery
        self.s_bat = L("—", "value-xl", wrap=False)
        self.s_bat_sub = L("", "body dim")
        g.attach(card("Battery", self.s_bat, self.s_bat_sub, icon="tablet"), 0, 0, 1, 1)
        # temperature / heater
        self.s_temp = L("—", "value-xl", wrap=False)
        self.s_temp_sub = L("", "body dim")
        self.s_heat = L("", "body")
        warmer = hbox(button("Warm up 30 min", lambda: self.spawn(["fzg1-warmup", "boost", "30"]), "big"),
                      button("Stop", lambda: self.spawn(["fzg1-warmup", "stop"]), "big"), homogeneous=True)
        warmer.set_visible(heater())
        g.attach(card("Temperature", self.s_temp, self.s_temp_sub, self.s_heat, warmer,
                      icon="device_thermostat"), 1, 0, 1, 1)
        # GPS & clock
        self.s_gps = L("—", "value-l", wrap=False)
        self.s_gps_sub = L("", "body dim")
        self.s_clock = L("", "body")
        g.attach(card("GPS & clock", self.s_gps, self.s_gps_sub, self.s_clock,
                      button("Satellites and GPS settings", self.open_gps, "big tight"), icon="satellite_alt"), 0, 1, 1, 1)
        # trip computer
        t1, self.s_trip, _ = tile("Trip", "0", "km")
        t2, self.s_avg, _ = tile("Avg moving", "0", "km/h")
        t3, self.s_max, _ = tile("Max", "0", "km/h")
        t4, self.s_mov, _ = tile("Moving time", "0:00")
        self.s_odo = L("", "row-sub")
        g.attach(card("Trip computer", hbox(t1, t2, homogeneous=True), hbox(t3, t4, homogeneous=True), self.s_odo,
                      button("Reset trip", lambda: (self.nav.reset_trip(), self.refresh_system()), "big"),
                      icon="speed"), 1, 1, 1, 1)
        # SDR
        self.s_sdr = L("", "body dim")
        radios = card("Radio receivers", self.s_sdr,
                      button("Open SDR page", lambda: self.go_page("sdr"), "big accent-btn", "graphic_eq"),
                      icon="settings_input_antenna")
        g.attach(vbox(radios, self.build_backup_card(), spacing=g.get_row_spacing()), 2, 1, 1, 1)
        # services
        self.s_svcs = vbox(spacing=4)
        g.attach(card("Services", self.s_svcs, icon="dns"), 0, 2, 1, 1)
        # power profile + network
        self.prof_group = toggle_group([("power-saver", "Saver"), ("balanced", "Balanced"),
                                        ("performance", "Fast")], None,
                                       lambda p: p and not self._prof_updating and
                                       self.spawn(["powerprofilesctl", "set", p]))
        self._prof_updating = False
        self.s_net = L("", "body")
        g.attach(card("Power & network", self.prof_group, self.s_net, icon="bolt"), 2, 0, 1, 1)
        # quick actions
        qa = Gtk.FlowBox(max_children_per_line=2, min_children_per_line=2, selection_mode=Gtk.SelectionMode.NONE,
                         homogeneous=True, column_spacing=8, row_spacing=8)
        for lbl, icon, cmd in (*((("Keyboard", "keyboard", [f"{HOME}/.local/bin/tabkeys"]),) if tabkeys() else ()),
                               ("Night mode", "dark_mode", [f"{HOME}/.local/bin/night-mode"]),
                               ("Lock", "lock", ["loginctl", "lock-session"]),
                               ("Suspend", "mode_standby", ["systemctl", "suspend"]),
                               *((("Taskbar apps", "apps", [f"{HOME}/.local/bin/taskbar-settings", "tasks"]),
                                  ("Edit taskbar", "dock_to_bottom", [f"{HOME}/.local/bin/taskbar-settings", "edit"])) if plasma() else ())):
            qa.append(button(lbl, lambda c=cmd: self.spawn(c), "big tight", icon))
        g.attach(card("Quick actions", qa, icon="tune"), 1, 2, 1, 1)
        # settings
        self.set_call = keyboard_on_focus(Gtk.Entry(placeholder_text="Your callsign", hexpand=True), self)
        self.set_call.set_text(self.settings.get("callsign") or "N0CALL")
        self.set_contact = keyboard_on_focus(Gtk.Entry(placeholder_text="Your email or website (sent to Open Waters AIS)",
                                                       hexpand=True), self)
        self.set_contact.set_text(self.settings.get("contact", ""))
        self.set_kb = Gtk.Switch(active=self.settings.get("auto_keyboard", True), valign=Gtk.Align.CENTER)
        save = button("Save settings", self.on_save_settings, "big accent-btn", "save")
        look_rows = [] if self.layout == "chart" else [hbox(L("Safe start", "body", wrap=False, width_chars=12), button("Start as usual", self.start_as_usual))]
        if self.layout == "chart":
            colours = toggle_group([("light", "Day"), ("dark", "Night"), ("auto", "By the sun")], self.state.get("map_colours", "auto"),
                                   lambda k: self.set_look("map_colours", k))
            look_rows.append(hbox(L("Colours", "body", wrap=False, width_chars=12), colours))
        g.attach(card("Settings", *look_rows,
                      hbox(L("Callsign", "body", wrap=False, width_chars=12), self.set_call),
                      hbox(L("Contact", "body", wrap=False, width_chars=12), self.set_contact),
                      hbox(L("Pop up the keyboard when I tap a text box", "body", hexpand=True), self.set_kb),
                      save, button("Sources and licences", self.show_credits, "big", "info"),
                      L("Callsign is used for APRS, CW and HackRF transmit, log exports and PSK Reporter. Contact is sent "
                        "only to Open Waters AIS, whose free ship feed requires it. Settings stay on this device.", "row-sub"), icon="settings"), 2, 2, 1, 1)
        return scrolled(g)

    def show_credits(self):
        """Whose maps, data and programs these are."""
        rows = vbox(spacing=6, margin_start=18, margin_end=18, margin_bottom=18)
        for part, entries in CREDITS:
            rows.append(L(part, "card-title", margin_top=12))
            for what, who, terms in entries:
                rows.append(L(what, "row-title"))
                rows.append(L(f"{who}. {terms}" if terms else who, "row-sub"))
        bar = Adw.ToolbarView(content=scrolled(rows))
        bar.add_top_bar(Adw.HeaderBar(title_widget=Adw.WindowTitle(title="Sources and licences")))
        Adw.Dialog(child=bar, content_width=720, content_height=600).present(self.win)

    # ------------------------------------------------------------------ backup
    def build_backup_card(self):
        self.s_backup = L("", "body dim")
        self.s_save_btn = button("Back up", self.on_backup, "big tight", "hard_drive")
        self.s_back_btn = button("Restore", self.on_restore, "big tight", "history")
        self.show_backup()
        return card("Backup", self.s_backup, hbox(self.s_save_btn, self.s_back_btn, homogeneous=True), icon="hard_drive", vexpand=True)

    def show_backup(self, text=None, busy=False):
        last = self.state.get("backup")
        self.s_backup.set_text(text or (f"Last one {ago(last['at'])}, on {last['on']}" if last else
                                        "None yet. Put in a USB stick, then tap Back up."))
        self.s_save_btn.set_sensitive(not busy)
        self.s_back_btn.set_sensitive(not busy)
        return False

    def in_background(self, work, done):
        """work() off the screen's thread, then done(what it returned); what went wrong is shown on the card."""
        def run():
            try:
                got = work()
            except backup.Trouble as e:
                GLib.idle_add(self.show_backup, f"{e}.")
            except Exception:
                sys.excepthook(*sys.exc_info())
                GLib.idle_add(self.show_backup, "That didn't work. The reason is in the error log.")
            else:
                GLib.idle_add(lambda: done(got) and False)
        threading.Thread(target=run, daemon=True).start()

    def pick_from(self, btn, title, rows):
        """A short list to choose from, beside a button: [(widget)]."""
        pop = smallwin.new(child=vbox(L(title, "card-title"), *rows, spacing=8, margin_top=12, margin_bottom=12, margin_start=12,
                                      margin_end=12, width_request=316 if upright.phone else 380))
        pop.set_parent(btn)
        pop.connect("closed", lambda p: GLib.idle_add(lambda: p.unparent() and False))
        pop.popup()
        return pop

    def on_backup(self):
        self.show_backup("Looking for a stick…", busy=True)

        def found(sticks):
            if not sticks:
                self.show_backup("There is no USB stick or memory card in the device.")
            elif len(sticks) == 1:
                self.write_backup(sticks[0])
            else:
                self.show_backup()
                pops = []
                pops.append(self.pick_from(self.s_save_btn, "Which one?", [
                    button(f"{s['name']} ({s['size'] / 1e9:.0f} GB)", lambda s=s: (pops[0].popdown(), self.write_backup(s)), "big")
                    for s in sticks]))
        self.in_background(backup.sticks, found)

    def write_backup(self, stick):
        self.show_backup(f"Writing to {stick['name']}. Leave it in…", busy=True)
        self.save_state()

        def work():
            m = backup.Mounted(stick)
            with m as at:
                backup.make(f"{at}/{backup.FOLDER}")
            return m.free

        def done(free):
            self.set_state("backup", {"at": time.time(), "on": stick["name"]})
            self.show_backup(f"Saved on {stick['name']} and checked. " + ("You can take it out." if free else "Eject it before you take it out."))
        self.in_background(work, done)

    def on_restore(self):
        self.show_backup("Looking for backups…", busy=True)

        def work():
            out = []
            for s in backup.sticks():
                with backup.Mounted(s) as at:
                    out += [{**b, "stick": s} for d in backup.FOLDERS for b in backup.found(f"{at}/{d}")]
            return sorted(out + [{**b, "stick": None} for b in backup.found(backup.BEFORE)], key=lambda b: b["made"], reverse=True)[:5]

        def done(got):
            self.show_backup(None if got else "No backups found. Put in the stick they are on.")
            if not got:
                return
            rows = []
            for b in got:
                n = b["holds"]
                what = ", ".join(f"{n.get(k, 0):,} {k}" for k in ("waypoints", "marks", "contacts"))
                btn = button(f"{b['made'][:16].replace('T', '  ')}\n{what}\n{'on ' + b['stick']['name'] if b['stick'] else 'from before the last restore'}", None, "big")
                rows.append(two_taps(btn, "Tap again to replace\nwhat is on the device now", lambda b=b: (pops[0].popdown(), self.put_back(b))))
            pops = [self.pick_from(self.s_back_btn, "Which backup?", rows)]
        self.in_background(work, done)

    def put_back(self, b):
        if self.guiding or self.nav.anchor:
            self.show_backup("Not while guiding or on anchor watch.")
            return
        getattr(self, "cx_unless_busy", lambda then, _w: then())(lambda: self.put_back_now(b), "Go on")          # the safe start has no connected radios

    def put_back_now(self, b):
        self.show_backup("Restoring…", busy=True)
        self.write_state()
        self.nav.save_trip()

        def work():
            if not b["stick"]:
                return backup.restore(b["path"], keep=backup.BEFORE)
            with backup.Mounted(next((s for s in backup.sticks() if s["dev"] == b["stick"]["dev"]), b["stick"])) as at:
                return backup.restore("/".join([at, *b["path"].rsplit("/", 2)[1:]]), keep=backup.BEFORE)

        def done(_n):
            """Start again with the restored files; nothing this program still remembers may overwrite them."""
            self.stop_gps()
            store.READONLY = True
            self.start_again("Restored. The dashboard starts again.")
        self.in_background(work, done)

    def start_again(self, words):
        self.toast(words)
        if not self.testing:
            spawn(["systemd-run", "--user", "--collect", "--quiet", "--slice=app.slice", "sh", "-c",
                   'sleep 4; exec python3 "$0"', f"{HOME}/.local/share/gridsquare/gridsquare.py"])
            GLib.timeout_add(1500, lambda: self.quit() and False)

    def on_save_settings(self):
        self.settings["callsign"] = self.set_call.get_text().strip().upper() or "N0CALL"
        self.settings["contact"] = self.set_contact.get_text().strip()
        self.settings["auto_keyboard"] = self.set_kb.get_active()
        self.save_settings()
        if not self.psk_entry.get_text().strip() and self.settings["callsign"] != "N0CALL":
            self.psk_entry.set_text(self.settings["callsign"])
        self.toast("Settings saved.")

    def show_sdr(self, job, dev=""):
        txt = {"aircraft": f"Decoding aircraft · {len(self.aircraft.planes)} on the map",
               "ships": f"Decoding ships · {len(self.ships.ships)} known", **SDR_JOBS}.get(job, job)
        self.s_sdr.set_text(txt + (f" ({sdr_jobs.DEVICES.get(dev, dev)})" if dev else ""))

    def spawn(self, cmd):
        if not spawn(cmd):
            self.toast(f"Couldn't run {cmd[0]}")
        GLib.timeout_add(1500, lambda: (self.refresh_system(), False)[1])

    def show_battery(self, st):
        """Every few seconds, from the top bar."""
        self.bat_hours = h = self.time_left.feed(time.monotonic(), bool(st.get("ac")), st.get("watts"), st.get("held"), st.get("full"))
        if not st.get("ac") and self.time_left.watts:
            self.state["bat_watts"] = round(self.time_left.watts, 2)
        if st.get("ac"):
            self.bat_told = False
        elif h is not None and h < 0.25 and not self.bat_told:
            self.bat_told = True
            text = f"About {max(1, round(h * 60))} minutes of battery left."
            self.toast(text)
            if self.guiding:
                self.speaker.say(text + " Switch the device off before you change the battery. The directions go on afterwards.")

    def refresh_system(self):
        if self.system_busy:
            return
        self.system_busy = True

        def work():
            try:
                st = read_status()
            except Exception:
                sys.excepthook(*sys.exc_info())
                st = None
            GLib.idle_add(self.show_system, st)
        threading.Thread(target=work, daemon=True).start()

    def show_system(self, st):
        self.system_busy = False
        if st is None:
            return False
        self.s_bat.set_text(f"{st.get('bat_pct', '?')}%")
        w = st.get("watts")
        self.s_bat_sub.set_text(f"{'Plugged in' if st['ac'] else 'On battery'} · {st.get('bat_status', '')} · "
                                f"{st.get('bat_v') or 0:.2f} V" + (f" · {w:.1f} W" if w else "")
                                + f"\nHealth {st.get('bat_health', '?')}% of new")
        tp = st["temps"]
        skin = [tp[k] for k in ("TSK1", "TSK2") if k in tp]
        cpu = st.get("cpu")
        self.s_temp.set_text(f"{max(skin):.0f}°C" if skin else "—")
        self.s_temp_sub.set_text((f"Case {min(skin):.0f}–{max(skin):.0f} °C" if skin else "")
                                 + (f" · CPU {cpu:.0f} °C" if cpu else ""))
        h = st.get("heater")
        self.s_heat.set_text(("Heating · " if h and h.get("heating") else "Heater idle · ")
                             + (h.get("reason", "") if h else "on below 5 °C, off at 12 °C"))
        self.s_gps.set_text(self.fix)
        sp = f" · {units.fast(self.speed * 3.6)}" if self.speed is not None else ""
        self.s_gps_sub.set_text((fmt_dm(*self.me) if self.me else "No position") + sp
                                + (f" · alt {units.height(self.alt)}" if self.alt is not None else ""))
        ref = st.get("clock_ref", "?")
        off = st.get("clock_off", "")
        try:
            secs = float(off.split()[0]) * (-1 if "slow" in off else 1)
            off = f"{secs * 1000:+.1f} ms"
        except (ValueError, IndexError):
            pass
        self.s_clock.set_text(f"Clock synced to {'GPS' if ref == 'GPS' else 'internet time'} · offset {off}"
                              if st.get("clock_leap") == "Normal" else
                              "Clock not synced: no GPS time or internet yet")
        t = self.nav.trip
        self.s_trip.set_text(f"{units.land(t['km']):,.1f}")
        self.s_avg.set_text(f"{units.land(self.nav.avg_kmh()):.0f}")
        self.s_max.set_text(f"{units.land(t['max_kmh']):.0f}")
        ms = int(t["moving_s"])
        self.s_mov.set_text(f"{ms // 3600}:{ms // 60 % 60:02d}")
        self.s_odo.set_text(f"Since {time.strftime('%b %d %H:%M', time.localtime(t['start']))} · "
                            f"odometer {units.far(t['odo'] * 1000)}")
        self._prof_updating = True
        if st.get("profile"):
            self.prof_group.set_active_name(st["profile"])
        self._prof_updating = False
        self.s_net.set_text(f"Wi-Fi: {st.get('wifi') or 'not connected'} · internet "
                            f"{'yes' if feeds.Online.ok() else 'no (offline mode)'}\n"
                            f"Free disk {st['disk_free_gb']:.0f} GB · up {st['uptime_h']:.1f} h")
        clear(self.s_svcs)
        for key, name, _, _ in SERVICES:
            ok = st["services"][key]
            self.s_svcs.append(hbox(Gtk.Image(icon_name=sym("circle-fill"), css_classes=["dot", "good" if ok else "dim"]), L(name, "body", hexpand=True),
                                    L("running" if ok else "off", "row-sub", wrap=False)))
        self.show_sdr(*st["sdr"][:2])
        return False
