"""The tablet section: Status, GPS, Downloads, Settings, Backup.

page_system.py, page_gps.py and page_downloads.py do the work; here each part has a page of its own that fits the screen.
"""
import math
import os
import time
from collections import deque

import cairo
from gi.repository import Adw, GLib, GObject, Gtk

import battery
import doors
import feeds
import gpsshare
import lastheard
import look
import mapareas
import posfrom
import regions
import units
from cm_map import css, kids, take
from cm_radio import block, column, fitted, sheet
from cm_regions import RegionsPage
from cm_setup import SetUp
from cm_update import UpdatePage
from credits import CREDITS
from geo import fmt_dm, km_apart, to_grid
from icons import sym
from look import write
from page_downloads import gb
from page_gps import PARKED_M, SYSTEMS, prn
from page_system import SERVICES
from ui import HOME, L, button, clear, hbox, heater, keyboard_on_focus, plasma, steady, tabkeys, toggle_group, two_taps, vbox
import upright
from upright import Columns, SideList, across, regrid, soft, widths

HOT = 90                # °C: from here on the processor slows itself down
SHAPES = {0: "round", 1: "diamond", 6: "square"}        # GPS, WAAS, GLONASS
BEHIND = {"gpsd": ("GPS", "satellite_alt"), "rigctld": ("Radio control", "radio"), "direwolf": ("APRS modem", "cell_tower"), "kiwix": ("Offline library", "menu_book"),
          "osmscout": ("Search, routes", "map")}
HERE = os.path.dirname(os.path.abspath(__file__))


def fact(name, value, width=112, extra=None):
    return hbox(L(name, "lb", wrap=False, width_request=width), value, *([extra] if extra else []), spacing=8, cls="fact")


def setting(title, sub, control, last=False):
    """One row of the settings: what it is, one line about it, and the control at the right."""
    control.set_valign(Gtk.Align.CENTER)
    words = vbox(soft(L(title, "head", wrap=False)), *([L(sub, "sm")] if sub else []), spacing=0, valign=Gtk.Align.CENTER, hexpand=True)
    if isinstance(control, Gtk.Switch):
        return hbox(words, control, spacing=20, cls="setting")
    return Columns(words, control, spacing=20, narrow=6, phone_only=True, css_classes=["setting"])


class Heat(Gtk.DrawingArea):
    """The processor's temperature over the last half hour, below the line where it slows itself down."""

    def __init__(self):
        super().__init__(content_height=96, hexpand=True)
        self.past = deque(maxlen=31)            # one value a minute
        self.path = feeds.cpu_file()
        self.set_draw_func(self.draw)

    def take(self):
        v = feeds.read(self.path) if self.path else None
        if v and v.isdigit():
            self.past.append(int(v) / 1000)
            self.queue_draw()
        return True

    def draw(self, _area, cr, w, h):
        ink, caution = look.rgb("ink"), look.rgb("caution")

        def Y(v):
            return h - 2 - (max(20, min(100, v)) - 20) / 80 * (h - 4)
        cr.set_source_rgb(*caution)
        cr.set_line_width(1.5)
        cr.set_dash([6, 5])
        cr.move_to(0, Y(HOT))
        cr.line_to(w, Y(HOT))
        cr.stroke()
        cr.set_dash([])
        write(cr, f"{HOT}° it slows itself down", w, Y(HOT) + 17, caution, 14, True, 1)
        cr.set_source_rgba(*ink, 0.4)
        cr.rectangle(0, h - 1, w, 1)
        cr.fill()
        n = len(self.past)
        cr.set_source_rgb(*ink)
        cr.set_line_width(2.5)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        for i, v in enumerate(self.past):
            (cr.line_to if i else cr.move_to)(w - (n - 1 - i) / 30 * w, Y(v))
        if n == 1:
            cr.rel_line_to(-2, 0)
        cr.stroke()


class ChartTablet(RegionsPage, SetUp, UpdatePage):
    # ------------------------------------------------------------------ Status
    def build_system_page(self):
        first = super().build_system_page()
        self.cm_heat = Heat()
        self.cm_heat.take()
        GLib.timeout_add_seconds(60, steady(self.cm_heat.take))
        self.cm_pages.update(settings=self.settings_page(), backup=self.backup_page(), cam=self.cam_page())
        page = self.status_page()
        del first
        return page

    def status_page(self):
        take(self.prof_group)
        self.cm_bat, self.cm_bat_state, self.cm_bat_left, self.cm_bat_w, self.cm_bat_more = L("", "big xl", wrap=False), L("", "sm", wrap=False), L("", "num s", wrap=False), L("", "num s", wrap=False), L("", "num s")
        battery = block("Battery", hbox(self.cm_bat, vbox(L("%", "unit", wrap=False), self.cm_bat_more, spacing=0, valign=Gtk.Align.END, margin_bottom=10), spacing=6),
                        fact("Time left", self.cm_bat_left), fact("Using", self.cm_bat_w),
                        Gtk.Box(vexpand=True), self.saver_row(), self.prof_group, right=self.cm_bat_state, spacing=2)
        self.cm_cpu, self.cm_case, self.cm_warm = L("", "big xl", wrap=False), L("", "num s", wrap=False), L("", "sm", wrap=False, ellipsize=3)
        warm = button("Warm up 30 min", lambda: self.spawn(["fzg1-warmup", "boost", "30"]), "key")
        stop = button("Stop", lambda: self.spawn(["fzg1-warmup", "stop"]), "key")
        warm.set_hexpand(True)
        warmer = hbox(warm, stop, spacing=8)
        warmer.set_visible(heater())
        heat = block("Temperature", hbox(self.cm_cpu, vbox(L("°C processor", "unit", wrap=False), self.cm_case, spacing=0, valign=Gtk.Align.END, margin_bottom=10), spacing=6), self.cm_heat, self.cm_warm,
                     Gtk.Box(vexpand=True), warmer, right=L("last 30 minutes", "sm", wrap=False), spacing=2)
        self.cm_plugged = vbox(spacing=0)
        plugged = block("Connected", self.cm_plugged, spacing=2)
        cells = Gtk.Grid(column_homogeneous=True, css_classes=["cells", "four"])
        self.cm_trip_units = []
        for i, (word, w) in enumerate((("Distance", self.s_trip), ("Moving", self.s_mov), ("Average", self.s_avg), ("Fastest", self.s_max))):
            css(take(w), "num l")
            u = L("", "unit", wrap=False, valign=Gtk.Align.END, margin_bottom=2)
            self.cm_trip_units.append(u)
            cells.attach(vbox(L(word, "lb", wrap=False), hbox(w, u, spacing=4), spacing=0), i % 2, i // 2, 1, 1)
        reset = two_taps(button("Reset", None, "key small"), "Sure?", lambda: (self.nav.reset_trip(), self.refresh_system()))
        self.cm_since, self.cm_odo = L("", "sm", wrap=False), L("", "sm", wrap=False, hexpand=True, valign=Gtk.Align.CENTER)
        trip = block("Trip", cells, Gtk.Box(vexpand=True), hbox(self.cm_odo, reset, spacing=8), right=self.cm_since, spacing=2)
        self.cm_behind = vbox(spacing=0)
        behind = block("Programs behind the dashboard", self.cm_behind, spacing=2)
        keys = Gtk.Grid(column_spacing=8, row_spacing=8, column_homogeneous=True, row_homogeneous=True, vexpand=True)
        bar = (("Taskbar apps", "apps", lambda: self.spawn([f"{HOME}/.local/bin/taskbar-settings", "tasks"])),
               ("Edit taskbar", "dock_to_bottom", lambda: self.spawn([f"{HOME}/.local/bin/taskbar-settings", "edit"]))) if plasma() else ()
        for i, (word, icon, do) in enumerate((("Lock", "lock", lambda: self.spawn(["loginctl", "lock-session"])), ("Sleep", "mode_standby", lambda: self.spawn(["systemctl", "suspend"])),
                                              ("Put away", "remove", lambda: self.win.minimize()), ("Close", "close", None),
                                              *bar)):
            b = button(word, do, "key", icon)
            if do is None:
                two_taps(b, "Sure?", self.win_close)
            keys.attach(b, i % 2, i // 2, 1, 1)
        tablet = block("This device", keys, spacing=6)
        return sheet(Columns(battery, heat, plugged, homogeneous=True, spacing=32, phone_only=True), Columns(trip, behind, tablet, homogeneous=True, spacing=32, vexpand=True), spacing=10)

    def win_close(self):
        self.win.close()

    def show_system(self, st):
        super().show_system(st)
        if st is None:
            return False
        self.cm_bat.set_text(str(st.get("bat_pct") or "–"))
        self.cm_bat_state.set_text("none in this device" if not st.get("bat") else {"Charging": "charging", "Full": "full, plugged in", "Not charging": "plugged in, not charging"}.get(st.get("bat_status"), "plugged in" if st["ac"] else "on battery"))
        h = self.bat_hours
        self.cm_bat_left.set_text("–" if h is None or st["ac"] and h < 1 / 60 else battery.words(h) + (" until full" if st["ac"] else ""))
        w = st.get("watts")
        self.cm_bat_w.set_text(f"{w:.1f} W" if w and not st["ac"] else "From the charger" if st["ac"] else "–")
        self.cm_bat_more.set_text(", ".join(x for x in (f"condition {st['bat_health']}%" if st.get("bat_health") else "", f"{st['bat_v']:.1f} V" if st.get("bat_v") else "") if x))
        tp = st["temps"]
        skin, cpu = [tp[k] for k in ("TSK1", "TSK2") if k in tp], st.get("cpu")
        self.cm_cpu.set_text(f"{cpu:.0f}" if cpu else "–")
        self.cm_case.set_text(f"{max(skin):.0f} °C case" if skin else "")
        self.cm_warm.set_text(self.s_heat.get_text().replace(" · ", ", "))
        clear(self.cm_plugged)
        job, dev = (st["sdr"] + ["", ""])[:2]
        busy = {"listen": "Listening", "aircraft": "Aircraft", "ships": "Ships", "aprs": "APRS", "sensors": "Sensors"}.get(job, job.capitalize()) if job != "off" else ""
        devs = st.get("devs", set())

        def radio(name, *ids):
            return (busy, "live") if busy and dev in ids else ("Plugged in", "") if devs & set(ids) else ("Not plugged in", "off")
        mesh = self.mesh.status
        acc = self.trust.acc
        rows = [("satellite_alt", "GPS", *((f"{self.chip.name or 'Running'}, " + (f"{acc:.0f} m" if acc and self.me else "no position"), "") if st["services"].get("gpsd") else ("Not running", "caution"))),
                ("graphic_eq", "RTL-SDR", *radio("RTL-SDR", "rtlsdr")), ("cell_tower", "HackRF", *(("PortaPack mode", "") if "portapack" in devs else radio("HackRF", "hackrf"))), ("radio", "Malachite", *radio("Malachite", "malachite")),
                ("hub", "Mesh radios", *((mesh.capitalize(), "live") if mesh.endswith("connected") and "not" not in mesh else ("Off", "off") if mesh == "off" else (mesh, ""))),
                ("wifi", "Wi-Fi", *((st["wifi"] + ("" if feeds.Online.ok() else ", no internet"), "") if st.get("wifi") else ("Not connected", "off"))),
                ("hard_drive", "USB stick", *((st["stick"], "") if st.get("stick") else ("Not plugged in", "off")))]
        for icon, name, words, style in rows:
            self.cm_plugged.append(hbox(Gtk.Image(icon_name=sym(icon), css_classes=["row-icon"]), L(name, "num s", wrap=False, width_request=116), L(words, f"body {style}", wrap=False, ellipsize=3, hexpand=True), spacing=12, cls="fact tall"))
        clear(self.cm_behind)
        for key, *_ in SERVICES:
            name, icon = BEHIND[key]
            on = st["services"][key]
            self.cm_behind.append(hbox(Gtk.Image(icon_name=sym(icon), css_classes=["row-icon"]), L(name, "num s", wrap=False, width_request=150), L(("Running, open to any program" if key == "rigctld" else "Running") if on else "Off", "body" if on else "body off", wrap=False), spacing=12, cls="fact tall"))
        self.cm_behind.append(L(f"{st['disk_free_gb']:.0f} GB free on the disk, on for {st['uptime_h']:.0f} h", "sm", wrap=False, ellipsize=3, margin_top=6))
        for u, word in zip(self.cm_trip_units, (units.FAR, "", units.speed_unit(), units.speed_unit())):
            u.set_text(word)
        t = self.nav.trip
        self.cm_since.set_text(f"since {time.strftime('%A %d %b %H:%M', time.localtime(t['start']))}")
        self.cm_odo.set_text(f"All trips together {units.far(t['odo'] * 1000)}")
        self.show_boat_words()
        return False

    # ------------------------------------------------------------------ GPS
    def build_gps_page(self):
        first = super().build_gps_page()
        for w in (self.g_level, self.g_why, self.g_sky, self.g_bars, self.g_noise, self.g_noise_lbl, self.g_mode, self.g_mode_lbl, self.g_path_lbl, self.g_share_lbl, self.g_erase, *self.g_sw.values(), self.g_park, self.g_grids):
            take(w)
        del first
        css(self.g_why, "body")
        for w in (self.g_noise_lbl, self.g_mode_lbl, self.g_path_lbl, self.g_share_lbl):
            css(w, "sm")
        self.g_sky.set_content_height(216)
        self.g_bars.set_content_height(166)
        self.g_noise.set_content_height(22)
        self.cm_gps_facts = {k: (L("", "num s", wrap=False), L("", "sm", wrap=False, ellipsize=3, hexpand=True)) for k in ("Position", "Grid", "Height", "Speed", "Clock", "Heading", "Declination", "Receiver")}
        grid = Gtk.Grid(column_spacing=20, column_homogeneous=True)
        for i, (k, (v, more)) in enumerate(self.cm_gps_facts.items()):
            grid.attach(fact(k, v, 84, more), i // 4, i % 4, 1, 1)
        regrid(grid, 2, 1)
        self.g_from = toggle_group([(k, w) for k, w in posfrom.WORDS.items()], self.cx_from.how, self.cx_choose_from)
        self.g_from_lbl = L("", "sm", wrap=False, ellipsize=3)
        sky = block("Sky", self.g_sky)
        bars = block("Signal strength", self.g_bars, vbox(self.g_noise, self.g_noise_lbl, spacing=2), right=L("dB-Hz", "sm", wrap=False), hexpand=True)
        left = vbox(Columns(column(316, sky), bars, spacing=24, phone_only=True), block("Position from", grid, self.g_from_lbl, right=self.g_from), spacing=10, hexpand=True)
        rows = vbox(*(setting(t, s, w) for t, s, w in (("Keep me on the road", "While driving", self.g_sw["roads"]), ("Remember where I went", "30 days, only on this device", self.g_sw["path"]),
                                                      ("Record trips", "To find faults in the dashboard", self.g_sw["record"]), ("Share position on Wi-Fi", "Anyone on that Wi-Fi can see it", self.g_sw["share"]), ("Phone as backup GPS", "An app on the phone sends it over Wi-Fi", self.g_sw["phone"]))), spacing=0, cls="tight-rows")
        css(self.g_erase, "key danger")
        self.g_phone_lbl = L("", "sm")
        css(self.g_level, "name")
        for w in (self.g_phone_lbl, self.g_share_lbl, self.g_from_lbl):     # until they have something to say: or the page is drawn too small at first
            w.set_visible(False)
        back = button("Go back the way I came", self.on_way_back, "key", "undo")
        back.set_hexpand(True)
        right = vbox(block("Way of moving", self.g_mode, self.g_mode_lbl, spacing=6), rows, self.g_phone_lbl, self.g_share_lbl, self.g_path_lbl, Gtk.Box(vexpand=True), hbox(back, self.g_erase, spacing=8), spacing=8)
        return sheet(hbox(self.g_level, self.g_why, spacing=16), Columns(left, column(420, right), spacing=32, vexpand=True), spacing=8)

    def show_gps(self):
        super().show_gps()
        css(self.g_level, "name " + {"good": "", "weak": "caution-ink", "doubtful": "alarm-ink", "none": ""}[self.trust_now[0]])
        hw, st = self.chip.hw, self.chip.status
        if hw:
            self.g_noise_lbl.set_text("Interference " + {0: f"{hw['jam'] / 2.55:.0f}%", 1: "none found", 2: "disturbs the signal", 3: "blocks the signal"}[hw["monitor"]] + (", antenna fault" if hw["antenna"] in (3, 4) else "") + ". The mark is this device's usual value.")
        acc = self.trust.acc
        kmh = (self.speed or 0) * 3.6
        heading = self.compass.heading()
        decl = self.declination()
        tr = self.gps_clock_words()
        say = {"Position": (fmt_dm(*self.me) if self.me else "Not yet", ""), "Grid": (to_grid(*self.me, 8) if self.me else "–", f"accurate to about {acc:.0f} m" if acc and self.me else ""),
               "Height": (units.height(self.alt) if self.alt is not None and self.me else "–", "above the sea"), "Speed": ("{:.0f} {}".format(*units.speed(self.speed or 0)) if self.me else "–", f"{kmh / 1.852:.1f} knots"),
               "Clock": (time.strftime("%H:%M:%S"), tr), "Heading": (f"{heading:03.0f}°" if heading is not None else "–", "by the compass"),
               "Declination": (f"{abs(decl):.1f}° {'E' if decl >= 0 else 'W'}" if decl is not None else "–", "magnetic north from true"),
               "Receiver": (self.chip.name or "–", f"{self.chip.set.hz} a second" + (", WAAS on" if st.get("waas") else ""))}
        for k, (v, more) in say.items():
            a, b = self.cm_gps_facts[k]
            a.set_text(v)
            b.set_text(more)
        self.g_mode_lbl.set_text(self.g_mode_lbl.get_text().replace(" · ", ", "))
        self.g_path_lbl.set_text("Path: " + self.g_path_lbl.get_text())
        self.g_share_lbl.set_visible(bool(self.share.server or self.share.error))
        says = self.phone.says()
        self.g_phone_lbl.set_visible(bool(says))
        self.g_phone_lbl.set_text(says)
        apart = any(self.cx_far.values())
        self.g_from_lbl.set_text(("They don't agree. " if apart else "") + self.cx_from.says(km_apart, units.far, time.monotonic()))
        self.g_from_lbl.set_visible(bool(self.g_from_lbl.get_text()))
        (self.g_from_lbl.add_css_class if apart else self.g_from_lbl.remove_css_class)("caution-ink")
        self.g_share_lbl.set_text(self.g_share_lbl.get_text().replace(" · ", ", ").replace(f" port {gpsshare.PORT}", f", port {gpsshare.PORT}"))

    def gps_clock_words(self):
        ok = self.surround.get("clock_ok")
        return "set by the internet" if ok else "set by satellite" if self.me and self.trust_now[0] != "none" else ""

    def draw_sky(self, area, cr, w, h):
        ink, ink2 = look.rgb("ink"), look.rgb("ink2")
        r, cx, cy = min(w, h) / 2 - 18, w / 2, h / 2
        for el in (0, 30, 60):
            cr.set_source_rgba(*ink, 0.6 if el == 0 else 0.25)
            cr.set_line_width(1.5 if el == 0 else 1)
            cr.arc(cx, cy, r * (90 - el) / 90, 0, 2 * math.pi)
            cr.stroke()
        cr.set_source_rgba(*ink, 0.25)
        for a, b in (((-r, 0), (r, 0)), ((0, -r), (0, r))):
            cr.move_to(cx + a[0], cy + a[1])
            cr.line_to(cx + b[0], cy + b[1])
        cr.stroke()
        for t, x, y in (("N", 0, -r - 5), ("E", r + 10, 5), ("S", 0, r + 16), ("W", -r - 11, 5)):
            write(cr, t, cx + x, cy + y, ink2, 15)
        sats = [s for s in self.trust.sky.get("list", []) if (s.get("el") or -1) >= 0 and s.get("az") is not None]
        for s in sorted(sats, key=lambda s: (bool(s.get("used")), s.get("ss") or 0)):
            a, d = math.radians(s["az"]), r * (90 - s["el"]) / 90
            self.draw_sat(cr, cx + d * math.sin(a), cy - d * math.cos(a), s, 12)

    @staticmethod
    def draw_sat(cr, x, y, s, r):
        """Round: GPS, square: GLONASS, diamond: WAAS. Full: used; hollow: heard; faint: only known to be there."""
        ink, shape, used, heard = look.rgb("ink"), SHAPES.get(s.get("gnssid"), "round"), s.get("used"), (s.get("ss") or 0) > 0
        cr.new_path()
        if shape == "round":
            cr.arc(x, y, r, 0, 2 * math.pi)
        elif shape == "square":
            cr.rectangle(x - r * 0.92, y - r * 0.92, r * 1.84, r * 1.84)
        else:
            for p in ((0, -1.3), (1.3, 0), (0, 1.3), (-1.3, 0)):
                cr.line_to(x + p[0] * r, y + p[1] * r)
            cr.close_path()
        if used:
            cr.set_source_rgb(*ink)
            cr.fill()
        else:
            cr.set_source_rgb(*((1, 1, 1) if look.now == "day" else (0.08, 0.11, 0.12)))
            cr.fill_preserve()
            cr.set_source_rgba(*ink, 0.8 if heard else 0.3)
            cr.set_line_width(1.5)
            cr.stroke()
        t = str(prn(s))
        write(cr, t, x, y + 4.5, look.rgb("on") if used else look.rgb("ink2"), 13 if len(t) < 3 else 11)

    def draw_bars(self, area, cr, w, h):
        ink, ink2 = look.rgb("ink"), look.rgb("ink2")
        sats = sorted((s for s in self.trust.sky.get("list", []) if (s.get("ss") or 0) > 0), key=lambda s: -s["ss"])
        base, top, left = h - 44, 8, 26
        for v in (20, 40):
            y = base - (base - top) * v / 50
            cr.set_source_rgba(*ink, 0.25)
            cr.rectangle(left, round(y), w - left, 1)
            cr.fill()
            write(cr, str(v), left - 6, y + 5, ink2, 14, True, 1)
        cr.set_source_rgba(*ink, 0.5)
        cr.rectangle(left, base, w - left, 1)
        cr.fill()
        if not sats:
            write(cr, "No satellite heard. It needs a view of the sky.", left + 10, h / 2 - 14, ink2, 17, False, 0)
        step = min(44, (w - left) / max(1, len(sats)))
        for i, s in enumerate(sats):
            x, bh = left + i * step + 3, (base - top) * min(s["ss"], 50) / 50
            wide = step - 6
            cr.set_source_rgb(*ink)
            if s.get("used"):
                cr.rectangle(x, base - bh, wide, bh)
                cr.fill()
            else:
                cr.set_source_rgba(*ink, 0.7)
                cr.set_line_width(1.5)
                cr.rectangle(x + 0.75, base - bh + 0.75, wide - 1.5, bh - 0.75)
                cr.stroke()
            if wide >= 17:
                if bh > 24:
                    write(cr, f"{s['ss']:.0f}", x + wide / 2, base - bh + 16, look.rgb("on") if s.get("used") else ink2, 14)
                write(cr, str(prn(s)), x + wide / 2, base + 16, ink if s.get("used") else ink2, 14 if wide > 22 else 12)
        x = 8
        for k in (0, 6, 1):
            self.draw_sat(cr, x, h - 9, {"gnssid": k, "used": True, "PRN": "", "svid": ""}, 6)
            write(cr, SYSTEMS[k][0], x + 12, h - 4, ink2, 14, False, 0)
            cr.select_font_face("Barlow Semi Condensed", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
            cr.set_font_size(14)
            x += 32 + cr.text_extents(SYSTEMS[k][0]).x_advance
        write(cr, "hollow: heard, not used", x, h - 4, ink2, 14, False, 0)

    def draw_noise(self, area, cr, w, h):
        ink, jam = look.rgb("ink"), self.chip.hw.get("jam", 0) / 255
        cr.set_source_rgba(*ink, 0.2)
        cr.rectangle(0, 8, w, 12)
        cr.fill()
        cr.set_source_rgb(*(ink if self.chip.hw.get("monitor", 0) < 2 else look.rgb("alarm")))
        cr.rectangle(0, 8, w * jam, 12)
        cr.fill()
        if self.trust.jam_usual is not None:
            x = min(w - 6, max(6, w * self.trust.jam_usual / 255))
            for a, b in ((-6, 0), (6, 0), (0, 7)):
                cr.line_to(x + a, b)
            cr.close_path()
            cr.set_source_rgb(*look.rgb("ink2"))
            cr.fill()

    # ------------------------------------------------------------------ Downloads
    def build_downloads_page(self):
        first = super().build_downloads_page()
        rows = vbox(spacing=0)
        for (unit, r), title in zip(self.dl_rows.items(), ("Topographic sheets", "Topographic overview", "Elevation", "Nautical charts", "Businesses and addresses", "Signal library")):
            for w in (r["state"], r["msg"], r["bar"], r["btn"]):
                take(w)
            css(r["btn"], "key small")
            r["btn"].set_size_request(84, -1)
            r["btn"].set_valign(Gtk.Align.CENTER)
            css(r["msg"], "sm")
            r["msg"].set_wrap(False)
            r["msg"].set_ellipsize(3)
            r["state"].set_visible(False)
            rows.append(hbox(vbox(L(title, "num s", wrap=False), r["msg"], r["bar"], spacing=2, hexpand=True, valign=Gtk.Align.CENTER), r["btn"], spacing=12, cls="setting low"))
        auto = self.dl_auto.get_parent().get_parent()
        self.cm_auto = auto.get_last_child()
        for w in (self.dl_auto, self.cm_auto, self.dl_grid, self.dl_note, self.dl_sizes, self.dl_sat):
            take(w)
        del first
        for w in (self.dl_auto, self.dl_note, self.dl_sat):
            css(w, "sm")
        self.dl_auto.set_lines(2)
        self.dl_auto.set_ellipsize(3)
        self.dl_sat.set_wrap(False)
        self.dl_sat.set_ellipsize(3)
        opens = button("Open", self.dl_open_satellite, "key small")
        opens.set_size_request(84, -1)
        opens.set_valign(Gtk.Align.CENTER)
        rows.append(hbox(vbox(L("Satellite areas", "num s", wrap=False), self.dl_sat, spacing=2, hexpand=True, valign=Gtk.Align.CENTER),
                         opens, spacing=12, cls="setting low"))
        rows.append(hbox(vbox(L("Maps for where I am", "num s", wrap=False), self.dl_auto, spacing=0, hexpand=True), self.cm_auto, spacing=12, cls="setting low"))
        self.dl_grid.set_row_spacing(0)
        self.dl_grid.set_hexpand(True)
        self.cm_sizes = Gtk.Grid(column_spacing=24, column_homogeneous=True)
        check = button("Check again", self.dl_refresh, "key small", "refresh")
        saved = block("Saved on this device", self.dl_grid, Columns(self.dl_note, hbox(button("Set up", self.dl_setup, "key small"), check, spacing=12), spacing=12, phone_only=True, narrow=6), hexpand=True)
        self.dl_note.set_hexpand(True)
        get = Columns(vbox(L("Get maps", "num", wrap=False), L("See what is missing, tap to download", "sm", wrap=False, ellipsize=3), spacing=0, hexpand=True, valign=Gtk.Align.CENTER),
                      hbox(*(button(g, lambda g=g: self.dl_regions(g), "key small main") for g in regions.groups()), spacing=8), spacing=8, phone_only=True, css_classes=["block"])
        main = sheet(Columns(column(470, block("Fetching", fitted(rows), vexpand=True)), vbox(get, saved, block("Space used", self.cm_sizes, spacing=2), spacing=14), spacing=32, vexpand=True))
        self.dl_views = Gtk.Stack(hexpand=True, vexpand=True, vhomogeneous=False)
        self.dl_views.add_named(main, "here")
        return self.dl_views

    def dl_regions(self, group="Canada"):
        """All regions, made when they are opened for the first time."""
        if not self.dl_views.get_child_by_name("regions"):
            self.dl_views.add_named(self.regions_page(lambda: self.dl_views.set_visible_child_name("here")), "regions")
        self.rg_group_open(group)
        self.dl_views.set_visible_child_name("regions")

    def dl_setup(self):
        if not self.dl_views.get_child_by_name("setup"):
            self.dl_views.add_named(self.setup_page(lambda: self.dl_views.set_visible_child_name("here")), "setup")
        self.su_go("where")
        self.dl_views.set_visible_child_name("setup")

    def first_start(self):
        """Nothing here yet: no place, no chosen regions. Then Set up opens by itself, once."""
        if not self.testing and not self.state.get("set_up") and not self.me and not self.state.get("last_me") and not os.path.exists(mapareas.CHOSEN):
            self.go_page("downloads")
            self.dl_setup()
        self.state["set_up"] = True
        return False

    def dl_jobs_update(self):
        super().dl_jobs_update()
        for r in self.dl_rows.values():
            r["bar"].set_visible(0 < r["bar"].get_fraction() < 1)
            if not r["active"] and r["bar"].get_fraction() == 1:
                r["btn"].set_label("Check")
            (r["bar"].remove_css_class if r["active"] else r["bar"].add_css_class)("still")
        self.dl_auto.set_text({"off": "", "wifi": "By themselves on Wi-Fi. ", "all": "By themselves, over a phone's hotspot on the charger. "}[mapareas.auto(self.state)] + self.dl_auto.get_text().split("in Canada. ")[-1])

    def dl_show(self, res):
        super().dl_show(res)
        if isinstance(res, Exception):
            return False
        rows, sizes = res
        if not hasattr(self, "cm_dl_seen"):
            upright.by_shape(self.dl_grid, lambda _w: hasattr(self, "cm_dl_seen") and self.cm_dl_seen[1] != upright.phone and self.dl_show(self.cm_dl_seen[0]))
        self.cm_dl_seen, small = (res, upright.phone), upright.phone                        # a phone: the name on a line of its own
        self.dl_grid.set_column_spacing(8 if small else 18)
        clear(self.dl_grid)
        if not rows:
            self.dl_grid.attach(L("No provinces chosen yet: tap Set up", "body"), 0, 0, 1, 1)
        for i, h in enumerate(("", "Street", "Topographic", "Elevation", "Nautical") if rows else ()):
            self.dl_grid.attach(L(h, "lb", wrap=False, xalign=1 if i else 0, width_request=(70 if small else 100) if i else -1, height_request=26), i, 0, 1, 1)

        def cell(f):
            full = f is not None and f >= 0.995
            return L("–" if f is None else "Complete" if full else "Missing" if f <= 0.005 else f"{math.floor(f * 100)}%", "body" if full else "num s caution-ink" if f is not None and f <= 0.005 else "num s", wrap=False, xalign=1)
        for r, d in enumerate(rows, 1):
            line = [L(d["name"].replace("(", "").replace(")", ""), "num s", wrap=False, ellipsize=3, hexpand=True), cell(d["street"]), cell(d["topo"]), cell(d["dem"]), cell(d["charts"])]
            for i, w in enumerate(line):
                w.set_size_request((70 if small else 100) if i else -1, 38 if not small else 26)
                if i or not small:
                    w.add_css_class("line")
                self.dl_grid.attach(w, 1 if small and not i else i, 2 * r - (not i) if small else r, 4 if small and not i else 1, 1)
        self.dl_note.set_text(f"Checked at {time.strftime('%H:%M')}. More street maps: in OSM Scout Server.")
        clear(self.cm_sizes)
        for i, (k, v) in enumerate([*sizes.items(), ("All together", sum(sizes.values()))]):
            self.cm_sizes.attach(hbox(L({"Street maps, search, routing": "Street maps, routes", "Offline docs": "Library"}.get(k, k), "lb", wrap=False, hexpand=True), L(gb(v), "num s", wrap=False), spacing=8, cls="fact"), i % across(2, 1), i // across(2, 1), 1, 1)
        return False

    # ------------------------------------------------------------------ Settings
    def settings_page(self):
        self.cm_settings = Gtk.Stack(hexpand=True, vexpand=True)
        side, first = vbox(spacing=0, cls="side", width_request=240), None
        parts = (("Look and power", self.settings_look), ("You and your station", self.settings_you), ("Units", self.settings_units), ("Maps and routes", self.settings_maps), ("Sound and voice", self.settings_sound),
                 ("Warnings", self.settings_warnings), ("Boat and hazards", self.settings_hazards), ("Sources and licences", self.settings_credits), ("Version", self.settings_version))
        self.cm_set_keys = {}
        for word, make in parts:
            b = Gtk.ToggleButton(child=L(word, wrap=False))
            b.set_size_request(-1, 58)
            if first:
                b.set_group(first)
            first = first or b
            b.connect("toggled", lambda b, w=word, make=make: b.get_active() and self.open_settings(w, make))
            self.cm_set_keys[word] = b
            side.append(b)
        first.set_active(True)
        return Columns(SideList(side), self.cm_settings, spacing=0, phone_only=True, heights={1: 440})

    def open_settings(self, word, make):
        """Each part is made when it is opened for the first time: some take what pages made later hold."""
        if not self.cm_settings.get_child_by_name(word):
            self.cm_settings.add_named(fitted(sheet(vbox(*make(), spacing=0, cls="block"))), word)
        self.cm_settings.set_visible_child_name(word)
        if hasattr(self, "cm_others"):
            self.show_others()

    def settings_look(self):
        colours = toggle_group([("light", "Day"), ("dark", "Night"), ("auto", "By the sun")], self.state.get("map_colours", "auto"), lambda k: k and self.set_look("map_colours", k))
        topo = toggle_group([("drawn", "Drawn"), ("sheets", "Official sheets")], "sheets" if self.state.get("topo_sheets") else "drawn", lambda k: k and self.set_look("topo_sheets", k == "sheets"))
        self.cm_colours_set = colours
        no_wifi = toggle_group([("on", "Stays on"), ("off", "Off")], "off" if self.state.get("saver_wifi") else "on", lambda k: k and self.set_state("saver_wifi", k == "off"))
        glide = Gtk.Switch(active=self.state.get("smooth", True))
        glide.connect("notify::active", lambda s, _p: self.set_state("smooth", s.get_active()))
        falls = toggle_group([("auto", "By itself"), ("calm", "Calm"), ("smooth", "Smooth"), ("fine", "Finest")], self.state.get("waterfall", "auto"), lambda k: k and self.set_state("waterfall", k))
        kb = Gtk.Switch(active=self.settings.get("auto_keyboard", True))
        kb.connect("notify::active", lambda s, _p: self.keep_setting("auto_keyboard", s.get_active()))
        light = Gtk.Switch(active=self.settings.get("auto_light", True))
        light.connect("notify::active", lambda s, _p: self.keep_setting("auto_light", s.get_active()))
        return [L("Look and power", "title"), setting("Day and night", "For the map and for the dashboard. Night keeps it dark all day.", colours),
                setting("Wi-Fi in long trip mode", "Off saves power, but there is no internet until that mode ends", no_wifi),
                setting("Smooth movement", "The map glides along while it follows you; off saves a little power", glide),
                setting("Waterfall", "By itself: smooth on battery, finest on outside power. Long trip mode keeps it calm.", falls),
                setting("Topographic map", "Drawn on the device, or the official paper sheets", topo), *([setting("Keyboard", "Opens by itself when you touch a text field", kb)] if tabkeys() else []),
                *([setting("Brightness follows the light", "Set another one and it remembers that for such light", light)] if plasma() else [])]

    def settings_units(self):
        def pick(what, *ways):
            now = {"far": units.FAR, "height": units.HEIGHT, "sea": units.SEA}[what]
            return toggle_group(list(ways), now, lambda k: k and self.set_unit(what, k))
        return [L("Units", "title"), setting("Distance and speed", "On land, on the screen and spoken", pick("far", ("km", "Kilometres"), ("mi", "Miles"))),
                setting("Height", "Elevation above the sea", pick("height", ("ft", "Feet"), ("m", "Metres"))),
                setting("On the marine map", "Speed on the marine map and in a boat", pick("sea", ("nm", "Nautical"), ("same", "As on land")))]

    def set_unit(self, what, k):
        self.set_state("units", {"far": units.FAR, "height": units.HEIGHT, "sea": units.SEA, what: k})
        units.use(self.state)
        self.fill_draft()
        self.alt_shown = None
        self.show_speed(bool(self.me) and not self.gps_lost)
        self.map.queue_draw()

    def keep_setting(self, key, value):
        self.settings[key] = value
        self.save_settings()

    def settings_you(self):
        for w in (self.set_call, self.set_contact):
            take(w)
            w.set_hexpand(False)
            widths(w, 420, 260)
        self.cm_boat = {}
        for k, hint in (("boat_name", "Name of the boat"), ("boat_call", "Call sign, for example CFA1234"), ("boat_mmsi", "Nine digits")):
            e = keyboard_on_focus(Gtk.Entry(placeholder_text=hint, text=self.settings.get(k, "")), self)
            widths(e, 420, 260)
            self.cm_boat[k] = e
        save = button("Save", self.on_save_settings, "key main")
        save.set_halign(Gtk.Align.END)
        save.set_size_request(200, -1)
        others = Gtk.Switch(active=bool(self.settings.get("others_feed")))
        others.connect("notify::active", lambda s, _p: self.keep_setting("others_feed", s.get_active()))
        self.cm_others_say = L("", "sm")
        self.cm_others = setting("Ships and WSJT-X from other computers", "", others)
        self.cm_others.get_first_child().append(self.cm_others_say)
        self.show_others()
        return [L("You and your station", "title"), setting("Callsign", "For APRS, Morse, the log and PSK Reporter", self.set_call), setting("Contact", "Sent only to Open Waters AIS, whose free ship positions need an email address or website", self.set_contact),
                setting("Boat", "Read out in the words for a distress call", self.cm_boat["boat_name"]), setting("Marine call sign", "Of the boat's radio", self.cm_boat["boat_call"]),
                setting("MMSI", "Of the boat's radio, for digital calls", self.cm_boat["boat_mmsi"]),
                self.cm_others, vbox(save, margin_top=14)]

    def show_others(self):
        """The switch is there once another computer has sent something, or when it is on."""
        tried = doors.words()
        self.cm_others.set_visible(bool(tried or self.settings.get("others_feed")))
        self.cm_others_say.set_text(f"{tried + '. ' if tried else ''}Only for a network where you know everybody.")

    def on_save_settings(self):
        if getattr(self, "cm_boat", None):
            mmsi = self.cm_boat["boat_mmsi"].get_text().replace(" ", "")
            if mmsi and not (mmsi.isdigit() and len(mmsi) == 9):
                self.toast("The MMSI has nine digits.")
                return
            for k, e in self.cm_boat.items():
                self.settings[k] = e.get_text().strip()
        self.set_kb.set_active(self.settings.get("auto_keyboard", True))
        super().on_save_settings()
        self.show_boat_words()

    def settings_maps(self):
        vehicle, truck_box, switches = self.route_form()
        for g in (vehicle, *(sw for _, sw in switches), *(kids(r)[1] for r in kids(truck_box)[:-1])):
            g.connect("notify::active-name" if g is vehicle else "notify::active" if isinstance(g, Gtk.Switch) else "value-changed", lambda *_: self.save_state())
        size = Gtk.Grid(column_spacing=32, column_homogeneous=True, visible=truck_box.get_visible())
        for i, r in enumerate(kids(truck_box)[:-1]):
            truck_box.remove(r)
            r.add_css_class("setting")
            size.attach(r, i % 2, i // 2, 1, 1)
        regrid(size, 2, 1)
        truck_box.connect("notify::visible", lambda b, _p: size.set_visible(b.get_visible()))
        self.cm_truck = truck_box               # it says whether a truck was chosen
        avoid = Gtk.Grid(column_spacing=32, column_homogeneous=True)
        for i, (word, sw) in enumerate(switches):
            avoid.attach(setting(word if word.startswith("Shortest") else f"Avoid {word.lower()}", None, sw), i % 2, i // 2, 1, 1)
        regrid(avoid, 2, 1)
        auto = toggle_group([("off", "Off"), ("wifi", "On Wi-Fi"), ("all", "Phone data too")], mapareas.auto(self.state), lambda k: k and self.set_auto_maps(k))
        self.cm_auto.connect("notify::active", lambda s, _p: auto.get_active_name() != mapareas.auto(self.state) and auto.set_active_name(mapareas.auto(self.state)))
        self.auto_shown = lambda: self.cm_auto.get_active() != (mapareas.auto(self.state) != "off") and self.cm_auto.set_active(mapareas.auto(self.state) != "off")
        heard = toggle_group(lastheard.KEEP, self.state.get("last_heard", "always"), lambda k: k and self.set_state("last_heard", k))
        names = toggle_group([("auto", "By itself"), ("normal", "Normal"), ("large", "Large")], self.state.get("names_size", "auto"),
                             lambda k: k and (self.set_state("names_size", k), self.map.request_render()))
        return [L("Maps and routes", "title"), setting("Names on the map", "Streets, towns and businesses. By itself: large while directions are given", names), setting("Vehicle", "A truck is kept away from low bridges and weight limits, where they are mapped", vehicle), size, avoid,
                setting("Maps for where I am", "Off: the key on the map says what is missing, and you choose. On: they come for where the GPS or a route takes you; with a phone's data only on the charger", auto),
                setting("Ships, aircraft and stations no longer heard", "They stay on the map that long: estimated from course and speed, or where they were, with the age", heard)]

    def settings_sound(self):
        voice = Gtk.Switch(active=not self.speaker.muted)

        def say(s, _p):
            if s.get_active() == self.speaker.muted:
                self.speaker.muted = not s.get_active()
                self.state["voice_muted"] = self.speaker.muted
                self.save_state()
        voice.connect("notify::active", say)
        hear = button("Hear the voice", lambda: self.speaker.say("In 300 metres, turn left.", urgent=True), "key", "volume_up")
        loud = button("Test the alarm", self.on_test_alarm, "key", "volume_up")
        for b in (hear, loud):
            b.set_size_request(220, -1)
        return [L("Sound and voice", "title"), setting("Spoken directions", "Turns, courses and arrival", voice), setting("Voice", "Says one sentence", hear), setting("Alarm sound", "As loud as the anchor alarm. It plays for a few seconds.", loud)]

    def settings_warnings(self):
        draw = button("Draw on the map", lambda: self.start_area(), "key", "edit")
        draw.set_size_request(220, -1)
        return [L("Warnings", "title"), setting("Parked alarm", f"Sounds if the device moves more than {PARKED_M} m, while it is awake", take(self.g_park) if self.g_park.get_parent() else self.g_park),
                setting("New grid square", "A note when you cross into the next one", self.g_grids), setting("Area alert", "A circle, a line or any shape: it sounds when you enter or leave", draw)]

    def settings_hazards(self):
        """What page_hazards.py puts in a small window."""
        for w in (self.hz_status, self.hz_draft, self.hz_keel, self.hz_air, self.hz_kn, *self.hz_keys.values()):
            take(w)
        self.fill_draft()
        css(self.hz_status, "sm")
        import reports
        rows = self.hz_rows = Gtk.Grid(column_spacing=24, row_spacing=6, column_homogeneous=True, visible=False)
        rows.attach(L("Each key is free: make an account on the 511 website of the province, then Developers.", "sm", margin_top=8), 0, 0, across(3, 1), 1)
        for i, (p, e) in enumerate(self.hz_keys.items()):
            e.set_width_chars(8)
            rows.attach(hbox(L(reports.PROVINCES[p][0], "lb", hexpand=True, wrap=True), e, spacing=10), *across((i // 3, 1 + i % 3), (0, 1 + i)), 1, 1)
        have = sum(bool(e.get_text()) for e in self.hz_keys.values())
        more = button(f"{have} key{'s' * (have > 1)} entered" if have else "Enter a key", lambda: rows.set_visible(not rows.get_visible()), "key")
        more.set_size_request(220, -1)
        figures = Gtk.Grid(column_spacing=12, row_spacing=6, column_homogeneous=True)
        for i, (word, e) in enumerate((("Draft", self.hz_draft), ("Under the keel", self.hz_keel), ("Height", self.hz_air), ("Speed", self.hz_kn))):
            e.set_size_request(104, -1)
            figures.attach(vbox(L(word, "sm", wrap=False), e, spacing=2), i, 0, 1, 1)
        regrid(figures, 4, 2)
        ahead = Gtk.Switch(active=self.settings.get("rocks_ahead", True))
        ahead.connect("notify::active", lambda s, _p: self.keep_setting("rocks_ahead", s.get_active()))
        save = button("Save", self.on_hazard_settings, "key main")
        save.set_halign(Gtk.Align.END)
        save.set_size_request(200, -1)
        self.show_report_sources()
        missing = vbox(L("What is missing", "head", wrap=False), L("Outside Canada there are no closed roads, forest fires, notices for ships, trails or Crown land here. A map without marks doesn't mean a clear way.", "sm"), spacing=0, margin_top=10)
        boat = [setting(f"Your boat, in {'feet' if units.HEIGHT == 'ft' else 'metres'} and knots", "Under the keel: your safety margin on top of the draft, at lowest tide. Height: from the water to the top, for bridges", figures),
                setting("Warn of rocks, wrecks and low bridges ahead", "Those on the chart that this boat can't clear, about two minutes before", ahead)]
        for w in (self.hz_status, missing, *boat):          # the keys need all the room
            rows.bind_property("visible", w, "visible", GObject.BindingFlags.SYNC_CREATE | GObject.BindingFlags.INVERT_BOOLEAN)
        return [L("Boat and hazards", "title"), vbox(self.hz_status, margin_top=6, margin_bottom=10), *boat,
                setting("Roads of other provinces", "Quebec and British Columbia come by themselves, the others only with a key. Without it, a closed road there is not on the map", more), rows,
                missing, vbox(save, margin_top=14)]

    def settings_credits(self):
        """Whose maps, data and programs these are."""
        out = [L("Sources and licences", "title"), L("The dashboard is built on the work of others. Thank you.", "sm")]
        for part, rows in CREDITS:
            out.append(L(part, "head", wrap=False, margin_top=14))
            for what, who, terms in rows:
                out.append(Columns(widths(L(what, "lb"), 250, -1), vbox(L(who, "body"), *([L(terms, "sm")] if terms else []), spacing=0, hexpand=True), spacing=16, narrow=0, phone_only=True, css_classes=["fact"]))
        return out

    # ------------------------------------------------------------------ Backup
    def backup_page(self):
        for w in (self.s_backup, self.s_save_btn, self.s_back_btn):
            take(w)
        css(self.s_backup, "say")
        css(self.s_save_btn, "key main")
        css(self.s_back_btn, "key")
        left = block("Backup on a USB stick", self.s_backup, hbox(self.s_save_btn, self.s_back_btn, homogeneous=True, spacing=8), spacing=14)
        kept = vbox(*(L(t, "body") for t in ("Marks on the map, area alerts and marked dangers", "Tracks and trails, and the trip counter", "The amateur log, saved frequencies and signals, mesh messages", "The settings, and the dashboard program itself")), spacing=6)
        right = block("What is kept", kept, L("Maps, charts, books and sound recordings are not in it: they are large, and maps and books can be fetched again. The path of where the device has been stays on the device. Restoring keeps a copy of what was on the device before, so it can be undone.", "sm"), spacing=14, hexpand=True)
        return sheet(Columns(column(470, left), right, spacing=32))

    # ------------------------------------------------------------------ Long trip mode (page_saver.py)
    def saver_row(self):
        self.cm_saver = Gtk.Switch(active=bool(self.state.get("saver")), valign=Gtk.Align.CENTER)
        self.cm_saver.connect("notify::active", lambda s, _p: s.get_active() != self.saver and self.set_saver(s.get_active()))
        return hbox(L("Long trip mode", "head", wrap=False, hexpand=True), self.cm_saver, spacing=12)

    def set_saver(self, on, again=False):
        super().set_saver(on, again)
        self.cm_saver.set_active(on)

    # ------------------------------------------------------------------ Camera
    def cam_page(self):
        self.build_cam()
        for w in (self.cam_btn, self.cam_keep_btn, self.cam_photo_btn):
            w.set_hexpand(True)
        left = vbox(Adw.Clamp(child=self.cam_pic, orientation=Gtk.Orientation.VERTICAL, maximum_size=400, tightening_threshold=400), self.cam_lbl, hbox(self.cam_btn, self.cam_keep_btn, self.cam_photo_btn, spacing=8), spacing=10)
        right = vbox(block("Record while driving", self.cam_when, self.cam_which), block("Space for it, then the oldest goes", self.cam_gb),
                     block("Watch and save", self.cam_info, self.cam_last_btn), block("Kept", fitted(self.cam_files), vexpand=True), spacing=9, hexpand=True)
        left.append(block("At night, turned up", self.cam_dark))
        left.append(hbox(L("Keep a hard bump by itself", "body", hexpand=True), self.cam_bump, spacing=8))
        return sheet(Columns(column(640, left), right, spacing=32))

    # ------------------------------------------------------------------ the words for a distress call
    def show_boat_words(self):
        s, lb = self.settings, getattr(self, "cm_mayday_words", None)
        if lb:
            lb.set_text(self.mayday_words(s.get("boat_name", ""), s.get("boat_call", ""), s.get("boat_mmsi", "")))

    @staticmethod
    def mayday_words(name, call, mmsi):
        """The order the Coast Guard asks for; what isn't known is named instead."""
        who = f"{name}, {name}, {name}" if name else "the boat's name three times"
        more = "".join((f", call sign {call}" if call else "", f", MMSI {mmsi}" if mmsi else ""))
        return f"Mayday, Mayday, Mayday. This is, {who}{more}. Mayday, {name or "the boat's name"}. Position. Person overboard. Help needed. Number on board. Over."
