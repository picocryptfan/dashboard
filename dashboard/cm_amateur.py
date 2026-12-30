"""The amateur radio section: Station, Reports, APRS and mesh, Propagation, Log.

page_radio.py, page_prop.py and page_log.py do the work; here each part has a page of its own, with its lists as tables.
"""
import re
import sqlite3
import threading
import time

from gi.repository import Gio, GLib, GObject, Gtk

import hf
import logbook
import look
import radio
import smallwin
import unworked
from callsigns import country
from cm_map import css, kids, take
from cm_radio import block, column, fitted, mhz_text, sheet
from geo import dist_bearing
from look import write
from mapview import grid_centre
from page_radio import BAND_RANGE, launchers
from ui import L, button, clear, hbox, toggle_group, two_taps, vbox
from upright import Columns, Flow, SideList, not_on_phones, see, widths

CYCLES = {"FT8": 15, "FT4": 7.5, "JS8": 15, "WSPR": 120, "Q65": 60}


def km_text(km):
    return "" if km is None else f"{km:,.0f} km" if km >= 10 else f"{km:.1f} km"


def way_text(deg):
    return "" if deg is None else f"{deg:03.0f}°"


def db_text(snr):
    return "" if snr is None else f"{snr:+03d}".replace("-", "−")


def band_text(b):
    return re.sub(r"(\d)(c?m)$", r"\1 \2", b or "")


class Item(GObject.Object):
    def __init__(self, data):
        super().__init__()
        self.data = data


class Table(Gtk.Box):
    """A list in columns, one line of it chosen. columns: (title, width or 0 for the rest, "l"/"r", css, text of a row).
    key: what tells one row from the others, so the chosen one stays chosen when new rows come. phone: the columns a phone has room for."""

    def __init__(self, columns, key, chosen, empty, phone=()):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, vexpand=True, hexpand=True)
        self.columns, self.key, self.chosen, self.empty, self.phone = columns, key, chosen, empty, phone
        self.rows, self.quiet = [], False
        self.items = Gio.ListStore.new(Item)
        self.pick = Gtk.SingleSelection(model=self.items, autoselect=True)
        self.pick.connect("notify::selected-item", lambda *_: self.quiet or self.chosen(self.now()))
        make = Gtk.SignalListItemFactory()
        make.connect("setup", lambda _f, it: it.set_child(self.line()))
        make.connect("bind", self.bind)
        self.view = Gtk.ListView(model=self.pick, factory=make, css_classes=["freq-table"])
        head = self.line([c[0] for c in columns], "lb")
        head.set_size_request(-1, 32)
        self.none = L("", "body", xalign=0.5, justify=Gtk.Justification.CENTER, valign=Gtk.Align.CENTER, vexpand=True, margin_start=40, margin_end=40)
        self.scroll = fitted(self.view)
        self.below = None                       # what a tap on a line fills: on a phone it stands under the table
        tap = Gtk.GestureClick(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        tap.connect("released", lambda *_: self.below and see(self.below))
        self.view.add_controller(tap)
        for w in (head, self.scroll, self.none):
            self.append(w)
        self.fill([])

    def line(self, words=None, style=None):
        out = hbox(spacing=14, height_request=45, margin_start=14, margin_end=14)
        for i, (_t, width, side, classes, _f) in enumerate(self.columns):
            w = L(words[i] if words else "", style or classes, wrap=False, xalign=1 if side == "r" else 0, ellipsize=3, hexpand=not width)
            w.set_size_request(width or -1, -1)
            if width:
                w.set_max_width_chars(1)        # as wide as the column, whatever is written in it
            if self.phone and i not in self.phone:
                not_on_phones(w)
            out.append(w)
        return out

    def bind(self, _f, it):
        for w, c in zip(kids(it.get_child()), self.columns):
            w.set_text(c[4](it.get_item().data) or "")

    def now(self):
        it = self.pick.get_selected_item()
        return it.data if it else None

    def fill(self, rows):
        if rows == self.rows and rows:
            return
        was = self.now()
        was = self.key(was) if was is not None else None
        self.rows, self.quiet = rows, True
        self.items.splice(0, self.items.get_n_items(), [Item(r) for r in rows])
        at = next((i for i, r in enumerate(rows) if self.key(r) == was), 0)
        if rows:
            self.pick.set_selected(at)
        self.quiet = False
        self.scroll.set_visible(bool(rows))
        self.none.set_visible(not rows)
        self.none.set_text("" if rows else self.empty)
        self.chosen(self.now())


class BandHours(Gtk.DrawingArea):
    """How likely each band works in the next 24 hours: the more ink, the better."""

    def __init__(self, height, bands):
        super().__init__(hexpand=True)
        self.set_content_height(height)
        self.bands, self.day = bands, None      # the bands from top to bottom; (times, chances)
        self.set_draw_func(self.draw)

    def show(self, day):
        self.day = day
        self.queue_draw()

    def draw(self, _area, cr, w, h):
        paint_hours(cr, w, h, self.day, self.bands, 0, None)


def paint_hours(cr, w, h, day, bands, top, chosen, numbers=False):
    """Draws it; the height of one row is returned. top: room for the hours above; without it they are below."""
    ink, ink2, on, course = (look.rgb(k) for k in ("ink", "ink2", "on", "course"))
    names = [b for b, _ in hf.BANDS]
    left, foot = 52, 4 if top else 24
    row = (h - top - foot) / len(bands)
    if day is None:
        write(cr, "Working it out" if hf.available() else "The prediction program is not installed.", w / 2, h / 2, ink2, 16)
        return row
    times, grid = day[:2]
    col = (w - left) / 24
    for j, name in enumerate(bands):
        y, b = top + j * row, names.index(name)
        write(cr, name, left - 8, y + row / 2 + 6, ink if name == chosen or not chosen else ink2, 16, True, 1)
        for i in range(24):
            p = float(grid[i, b])
            a = 0.07 + 0.93 * max(0, min(100, p)) / 100
            cr.set_source_rgba(*ink, a)
            cr.rectangle(left + i * col + 0.5, y + 1, col - 1, row - 2)
            cr.fill()
            if numbers and p >= 30 and col >= 20:             # on a phone the ink alone
                write(cr, f"{p:.0f}", left + (i + 0.5) * col, y + row / 2 + 5, on if a > 0.55 else ink, 14)
        if name == chosen:
            cr.set_source_rgb(*course)
            cr.set_line_width(3)
            cr.rectangle(left + 1, y, w - left - 2, row)
            cr.stroke()
    for i in range(0, 24, 3):
        write(cr, "Now" if i == 0 else time.strftime("%H", time.localtime(times[i])), left + i * col + (0 if i == 0 else col / 2), 15 if top else h - 5, ink if i == 0 else ink2, 15, True, 0 if i == 0 else 0.5)
    return row


class ChartAmateur:
    RADIO_PAGES = ("radio", "aprsmesh")
    APRS_ROWS = 40

    # ------------------------------------------------------------------ Station
    def build_radio_page(self):
        first = super().build_radio_page()
        self.cm_to, self.cm_path = None, {}
        self.cm_pages.update(reports=self.reports_page(), aprsmesh=self.aprs_page())
        page = self.station_page()
        del first
        return page

    def station_page(self):
        self.cm_rig_band, self.cm_rig_hz, self.cm_rig_sub = L("Radio", "lb", wrap=False), L("", "big", wrap=False), L("", "unit", wrap=False, valign=Gtk.Align.END, margin_bottom=8)
        self.cm_ham_mode, self.cm_ham_side = L("", "name", wrap=False), L("", "sm", wrap=False, ellipsize=3)
        self.cm_cycle, self.cm_cycle_sub = L("", "name", wrap=False), L("", "sm", wrap=False)

        def cell(width, *parts):
            return widths(vbox(*parts, spacing=0, valign=Gtk.Align.CENTER, cls="cell"), width, -1)
        keys = hbox(spacing=10, halign=Gtk.Align.END, valign=Gtk.Align.CENTER)
        head = Columns(Flow(cell(330, self.cm_rig_band, hbox(self.cm_rig_hz, self.cm_rig_sub, spacing=8)), cell(170, L("Mode", "lb"), self.cm_ham_mode, self.cm_ham_side),
                            cell(170, L("Next cycle", "lb"), self.cm_cycle, self.cm_cycle_sub), Gtk.Box(hexpand=True), spacing=0, cls="console-cells"), keys, spacing=0, css_classes=["console-head"])
        apps = launchers()
        for name, did, _icon in apps[:2]:
            b = button(name, lambda d=did: self.launch(d), "key")
            b.set_valign(Gtk.Align.CENTER)
            keys.append(b)
        grid = Gtk.Grid(column_spacing=8, row_spacing=8, column_homogeneous=True, margin_top=8, margin_bottom=8, margin_start=8, margin_end=8)
        pop = Gtk.Popover(child=grid)
        for i, (name, did, icon) in enumerate(apps):
            b = Gtk.Button(css_classes=["key", "tall"], width_request=170)
            b.set_child(hbox(Gtk.Image(gicon=icon, pixel_size=32) if icon else Gtk.Image(), L(name, wrap=False), spacing=10))
            b.connect("clicked", lambda _b, d=did: (pop.popdown(), self.launch(d)))
            grid.attach(b, i % 3, i // 3, 1, 1)
        self.cm_apps = Gtk.MenuButton(popover=pop, label=f"All {len(apps)} programs", css_classes=["key-menu"], valign=Gtk.Align.CENTER, visible=bool(apps))
        keys.append(self.cm_apps)
        bands = Gtk.Box(homogeneous=True, css_classes=["bands"])
        for name, b in self.band_btns.items():
            css(take(b), "")
            big, small = b.get_child().get_text().split("\n")
            b.set_child(vbox(hbox(L(big.rstrip("m"), "num l", wrap=False), L("m", "unit", wrap=False, valign=Gtk.Align.END, margin_bottom=2), spacing=3, halign=Gtk.Align.CENTER),
                             L(small.rstrip("0") if len(small.split(".")[1].rstrip("0")) >= 3 else small[:small.index(".") + 4], "sm", wrap=False, xalign=0.5), spacing=0, valign=Gtk.Align.CENTER))
            bands.append(b)
        self.cm_decoded = Table([("Time", 48, "l", "body", lambda s: time.strftime("%H:%M", time.localtime(s["ts"]))), ("dB", 36, "r", "num s", lambda s: db_text(s["snr"])),
                               ("Station", 104, "l", "num s", lambda s: s["call"]), ("From", 0, "l", "body", lambda s: country(s["call"])), ("Band", 46, "l", "body", lambda s: band_text(s["band"])),
                               ("Grid", 58, "l", "num s", lambda s: s["grid"]), ("Distance", 82, "r", "num s", lambda s: km_text(self.cm_reach(s)[0])), ("Bearing", 56, "r", "num s", lambda s: way_text(self.cm_reach(s)[1]))],
                              lambda s: s["call"], self.cm_show_station, "No station decoded in the last hour.\nStart WSJT-X or JS8Call with the radio connected; what they decode is listed here and drawn on the map.", phone=(0, 2, 3, 6))
        self.cm_heard_sum, self.cm_heard_sub = L("", "num s", wrap=False), L("", "sm", wrap=False, ellipsize=3, hexpand=True)
        foot = Flow(self.cm_heard_sum, self.cm_heard_sub, button("Show on the map", self.cm_spots_map, "key small", "map"), spacing=12, cls="console-bar")
        self.cm_station = self.cm_decoded.below = vbox(spacing=10, margin_start=20, margin_end=20, margin_top=12, margin_bottom=12)
        self.cm_to_chart = BandHours(172, ["40 m", "30 m", "20 m", "17 m", "15 m", "10 m"])
        return vbox(head, SideList(bands), Columns(vbox(self.cm_decoded, foot, spacing=0, hexpand=True, cls="middle"), column(500, fitted(self.cm_station)), spacing=0, vexpand=True), spacing=0)

    def cm_reach(self, s):
        """(km, bearing) from here to a station."""
        at = grid_centre(s["grid"][:6]) if s.get("grid") else None
        return dist_bearing(*self.home(), *at)[:2] if at else (None, None)

    def cm_spots_map(self):
        self.set_layer("spots", True)
        self.go_page("map")
        self.open_list("spots")

    def fill_decodes(self, rows):
        seen = {}
        for r in rows:                          # the newest of each station
            seen.setdefault(r[1], dict(zip(("ts", "call", "grid", "snr", "freq", "band", "mode", "src"), r)))
        heard = list(seen.values())
        self.cm_decoded.fill(heard)
        if self.cm_which.get_active_name() == "needed" and self.cm_rep_stack.get_mapped():
            self.cm_fill_reports()
        far = max((self.cm_reach(s)[0] or 0 for s in heard), default=0)
        self.cm_heard_sum.set_text(f"{len(heard)} station{'s' if len(heard) != 1 else ''} in the last hour" if heard else "No stations yet")
        self.cm_heard_sub.set_text(f"furthest {km_text(far)}" if far else self.digi_lbl.get_text().replace("  ·  ", ",  "))

    def cm_show_station(self, s):
        if not hasattr(self, "cm_station"):
            return
        clear(self.cm_station)
        if not s:
            self.cm_station.append(block("Stations heard", L("Choose a station to see where it is, how far, which way to turn the antenna, and on which band and at what hour it can be reached.", "body")))
            return
        km, way = self.cm_reach(s)
        where = ", ".join(x for x in (s["grid"], km_text(km), f"turn to {way:03.0f}°" if way is not None else "") if x)
        self.cm_station.append(hbox(L(s["call"], "big", wrap=False), vbox(L(country(s["call"]), "head", wrap=False, ellipsize=3), L(where, "sm", wrap=False, ellipsize=3), spacing=0, valign=Gtk.Align.CENTER), spacing=16))
        self.cm_station.append(hbox(button("Log contact", lambda: self.cm_log_this(s), "key main"), button("On the map", lambda: self.cm_on_map(s), "key"),
                                    button("Who hears it", lambda: self.cm_who_hears(s["call"]), "key"), spacing=8, homogeneous=True))
        take(self.cm_to_chart) if self.cm_to_chart.get_parent() else None
        self.cm_station.append(block("To there in the next 24 hours", self.cm_to_chart, right=L("more ink, better chance", "sm", wrap=False)))
        n = self.logbook.worked(s["call"])
        self.cm_station.append(L(f"Worked {n} time{'s' if n != 1 else ''} before." if n else "Not in the log yet.", "sm"))
        self.cm_predict(s)

    def cm_predict(self, s):
        """The bands to this station by the hour. It takes a moment, so it is worked out beside, once for each square."""
        at = grid_centre(s["grid"][:4]) if s.get("grid") else None
        if not at or not hf.available():
            return self.cm_to_chart.show(None)
        here = tuple(round(x, 1) for x in self.home())
        what = here, s["grid"][:4], int(time.time() // 3600), self.pr_get("watts"), self.pr_get("antenna"), self.pr_get("mode"), self.pr_get("noise")
        self.cm_to = what
        if what in self.cm_path:
            return self.cm_to_chart.show(self.cm_path[what])
        self.cm_to_chart.show(None)

        def done(day):
            if len(self.cm_path) > 60:
                self.cm_path.clear()
            self.cm_path[what] = day
            if self.cm_to == what:
                self.cm_to_chart.show(day)
            return False

        def work():
            try:
                day = hf.day(here, at, self.pr_ssn[0], what[3], hf.ANTENNAS[what[4]], what[5], hf.NOISE[what[6]])
            except (OSError, ValueError, hf.subprocess.SubprocessError):
                return
            GLib.idle_add(done, day)

        def begin():                            # not for every row a finger passes
            if self.cm_to == what:
                threading.Thread(target=work, daemon=True).start()
            return False
        GLib.timeout_add(250, begin)

    def cm_log_this(self, s):
        self.go_page("log")
        self.q_call.set_text(s["call"])
        self.cm_choose(self.q_band, s.get("band"))
        self.cm_choose(self.q_mode, s.get("mode"))
        if s.get("snr") is not None:
            self.q_sent.set_text(f"{s['snr']:+03d}")

    @staticmethod
    def cm_choose(dd, word):
        m = dd.get_model()
        i = next((i for i in range(m.get_n_items()) if m.get_string(i) == word), None)
        if i is not None:
            dd.set_selected(i)

    def cm_on_map(self, s):
        sp = next((x for x in self.stations if x["call"] == s["call"]), None)
        at = grid_centre(s["grid"][:6]) if s.get("grid") else None
        self.set_layer("spots", True)
        self.go_page("map")
        if sp:
            self.select_object("spot", sp, centre=True)
        elif at:
            self.map.set_center(*at, max(self.map.zoom, 5))

    def cm_who_hears(self, call):
        self.go_page("reports")
        self.psk_entry.set_text(call)
        self.psk_role.set_active_name("tx")
        self.on_psk()

    def refresh_radio(self):
        super().refresh_radio()
        f = self.rig.freq
        band = radio.band_of(f) if f else None
        self.cm_rig_band.set_text(f"Radio, {band_text(band)}" if band else "Radio, not answering" if "isn't answering" in self.rig.status else "Radio")
        self.cm_rig_hz.set_text(mhz_text(f) if f else "No radio")
        self.cm_rig_sub.set_text("MHz" if f else "")
        last = self.cm_decoded.rows[0] if self.cm_decoded.rows else None
        self.cm_ham_mode.set_text(last["mode"] if last else self.rig.mode or "–")
        self.cm_ham_side.set_text(f"{self.rig.mode or ''}" + (f", supply {self.rig.vd:.1f} V" if self.rig.vd else "") if f else "decoded last" if last else "")
        self.cm_show_cycle()

    def cm_show_cycle(self):
        long = CYCLES.get(self.cm_ham_mode.get_text(), 15)
        self.cm_cycle.set_text(f"{long - time.time() % long:.0f} s")
        self.cm_cycle_sub.set_text(f"of {long:g}, by the system clock")

    # ------------------------------------------------------------------ Reports
    def reports_page(self):
        for w in (self.psk_entry, self.psk_role, self.psk_band, self.psk_mode, self.psk_win, self.psk_lbl):
            take(w)
        css(self.psk_lbl, "sm")
        self.psk_lbl.set_text("PSK Reporter needs internet and allows one search every 5 minutes. The last result stays.")
        self.psk_entry.set_placeholder_text("Callsign or grid, empty: near me")
        self.psk_entry.set_size_request(250, -1)
        bar = Columns(Columns(self.psk_entry, self.psk_role, spacing=8, phone_only=True), Flow(self.psk_band, self.psk_mode, self.psk_win, button("Search", self.on_psk, "key main"), spacing=8), spacing=8,
                      css_classes=["console-bar", "low"])
        self.cm_reports = Table([("Time", 48, "l", "body", lambda r: time.strftime("%H:%M", time.localtime(r["ts"]))), ("dB", 36, "r", "num s", lambda r: db_text(r["snr"])), ("Sent by", 104, "l", "num s", lambda r: r["tx"]),
                                 ("Heard by", 104, "l", "num s", lambda r: r["rx"]), ("In", 0, "l", "body", lambda r: country(r["rx"])), ("Band", 46, "l", "body", lambda r: band_text(radio.band_of(r["freq"]))),
                                 ("Mode", 48, "l", "body", lambda r: r["mode"]), ("Distance", 82, "r", "num s", lambda r: km_text(self.cm_hop(r)[0]))],
                                lambda r: (r["tx"], r["rx"], r["ts"]), self.cm_show_report, "No reports yet.\nSearch for your callsign to see who hears you, or leave the field empty for what is heard near you.", phone=(0, 3, 4, 7))
        self.cm_report = self.cm_reports.below = vbox(spacing=10, margin_start=20, margin_end=20, margin_top=12, margin_bottom=12)
        self.cm_needed = Table([("Station", 104, "l", "num s", lambda r: r["call"]), ("From", 0, "l", "body", lambda r: country(r["call"]) + (", new" if r["new"] else "")), ("Band", 46, "l", "body", lambda r: band_text(radio.band_of(r["freq"]))),
                                ("Mode", 48, "l", "body", lambda r: r["mode"]), ("Heard by", 104, "l", "num s", lambda r: r["rx"]), ("To listener", 82, "r", "num s", lambda r: "here" if r["away"] == 0 else km_text(r["away"])),
                                ("Ago", 60, "r", "num s", lambda r: unworked.ago(r["ts"]))],
                               lambda r: r["call"], self.cm_show_needed, "No station that isn't in your log.\nLeave the field at the top empty and search: that asks what is heard near you.", phone=(0, 1, 5))
        self.cm_needed.below = self.cm_report
        self.cm_rep_stack = Gtk.Stack(vexpand=True, hexpand=True, hhomogeneous=False, vhomogeneous=False)
        self.cm_rep_stack.add_named(self.cm_reports, "all")
        self.cm_rep_stack.add_named(self.cm_needed, "needed")
        self.cm_which = toggle_group([("all", "All"), ("needed", "Not in the log")], "all", self.cm_reports_kind)
        foot = Flow(self.cm_which, self.psk_lbl, button("Show on the map", super().show_psk, "key small", "map"), spacing=12, cls="console-bar")
        self.psk_lbl.set_hexpand(True)
        self.cm_fill_reports()
        return vbox(bar, Columns(vbox(self.cm_rep_stack, foot, spacing=0, hexpand=True, cls="middle"), column(400, fitted(self.cm_report)), spacing=0, vexpand=True), spacing=0)

    def cm_reports_kind(self, kind):
        self.cm_rep_stack.set_visible_child_name(kind)
        self.cm_fill_reports()
        self.cm_show_needed(self.cm_needed.now()) if kind == "needed" else self.cm_show_report(self.cm_reports.now())

    @staticmethod
    def cm_hop(r):
        a, b = grid_centre(r["tx_loc"][:6]), grid_centre(r["rx_loc"][:6])
        return dist_bearing(*a, *b)[:2] if a and b else (None, None)

    def cm_fill_reports(self):
        self.cm_reports.fill(sorted(self.psk_reports, key=lambda r: -r["ts"])[:500])
        if self.cm_which.get_active_name() == "needed":
            self.cm_needed.fill(unworked.rows(self.psk_reports, self.cm_decoded.rows if hasattr(self, "cm_decoded") else (), self.logbook.calls(), self.settings.get("callsign", ""), self.home())[:500])

    def show_psk(self):
        """In this layout the answer stays here, as a table; the map is one touch away."""
        self.set_layer("psk", True)
        self.cm_fill_reports()

    def cm_show_needed(self, r):
        """Who heard a station that isn't in the log, and the way to it from here."""
        if not hasattr(self, "cm_which") or self.cm_which.get_active_name() != "needed":
            return
        clear(self.cm_report)
        if not r:
            return
        at = grid_centre(r["tx_loc"][:6]) if r["tx_loc"] else None
        km, way = dist_bearing(*self.home(), *at)[:2] if at else (None, None)
        rows = [("From", country(r["call"])), ("Distance", f"{km_text(km)}, turn to {way_text(way)}" if at else ""), ("Frequency", f"{mhz_text(r['freq'])} MHz, {r['mode']}"), ("Heard by", ", ".join(x for x in (r["rx"], country(r["rx"])) if x)),
                ("Listener", "" if r["away"] is None else "here" if r["away"] == 0 else f"{km_text(r['away'])} from here"), ("Strength", f"{db_text(r['snr'])} dB" if r["snr"] is not None else ""), ("Heard", time.strftime("%A %H:%M", time.localtime(r["ts"])))]
        self.cm_report.append(block("Not in the log", L(r["call"], "big", wrap=False), *(hbox(L(k, "lb", wrap=False, width_request=90), L(v, "num s", wrap=False, ellipsize=3), spacing=8, cls="fact") for k, v in rows if v), spacing=4))
        s = {"call": r["call"], "band": radio.band_of(r["freq"]), "mode": r["mode"], "snr": r["snr"] if r["away"] == 0 else None, "grid": r["tx_loc"]}
        self.cm_report.append(hbox(button("Log contact", lambda: self.cm_log_this(s), "key"), button("On the map", lambda: self.cm_on_map(s), "key"), spacing=8, homogeneous=True))
        words = [f"{r['by']} stations heard it." if r["by"] > 1 else "", "It would be the first from there in your log." if r["new"] else ""]
        if any(words):
            self.cm_report.append(L(" ".join(w for w in words if w), "sm"))

    def cm_show_report(self, r):
        if not hasattr(self, "cm_report") or hasattr(self, "cm_which") and self.cm_which.get_active_name() != "all":
            return
        clear(self.cm_report)
        if not r:
            return
        km, way = self.cm_hop(r)
        rows = [("Sent by", f"{r['tx']}, {r['tx_loc'][:6]}"), ("From", country(r["tx"])), ("Heard by", f"{r['rx']}, {r['rx_loc'][:6]}"), ("In", country(r["rx"])), ("Distance", km_text(km)), ("Direction", way_text(way)),
                ("Frequency", f"{mhz_text(r['freq'])} MHz"), ("Mode", r["mode"]), ("Time", time.strftime("%A %H:%M", time.localtime(r["ts"])))]
        say = hbox(L(db_text(r["snr"]) or "–", "big", wrap=False), L("dB", "unit", wrap=False, valign=Gtk.Align.END, margin_bottom=8), spacing=6)
        self.cm_report.append(block("Report", say, *(hbox(L(k, "lb", wrap=False, width_request=90), L(v, "num s", wrap=False, ellipsize=3), spacing=8, cls="fact") for k, v in rows if v), spacing=4))
        best = max((x for x in self.cm_reports.rows if self.cm_hop(x)[0]), key=lambda x: self.cm_hop(x)[0], default=None)
        bands = {}
        for x in self.cm_reports.rows:
            b = radio.band_of(x["freq"])
            if b in BAND_RANGE:
                bands[b] = bands.get(b, 0) + 1
        self.cm_report.append(block("All together", L(f"{len(self.cm_reports.rows)} reports: " + ", ".join(f"{n} on {band_text(b)}" for b, n in sorted(bands.items(), key=lambda x: -x[1])), "body"),
                                    *([L(f"Furthest: {best['tx']} to {best['rx']}, {km_text(self.cm_hop(best)[0])}", "body")] if best else [])))

    # ------------------------------------------------------------------ APRS and mesh
    def aprs_page(self):
        for w in (self.aprs_sw, self.mesh_sw, self.aprs_status, self.aprs_list, self.mesh_status, self.mesh_nodes, self.mesh_msgs, self.mesh_port, self.mesh_to, self.mesh_text, self.core_sw, self.core_port, self.core_status, self.core_advert):
            take(w)
        css(self.aprs_status, "sm")
        css(self.mesh_status, "sm")
        css(self.core_status, "sm")
        aprs = block("APRS stations", self.aprs_status, fitted(self.aprs_list), button("Show on the map", lambda: (self.set_layer("aprs", True), self.go_page("map"), self.open_list("aprs")), "key", "map"),
                     right=self.aprs_sw, spacing=8, hexpand=True)
        nodes = block("Mesh radios", *(hbox(L(name, "num s", wrap=False, width_request=92), port, sw, spacing=10) if name else say for name, port, sw, say in (
            ("Meshtastic", self.mesh_port, self.mesh_sw, None), ("", None, None, self.mesh_status), ("MeshCore", self.core_port, self.core_sw, None), ("", None, None, self.core_status))),
                      self.core_advert, fitted(self.mesh_nodes), spacing=8, hexpand=True)
        talk = block("Mesh messages", fitted(self.mesh_msgs), self.mesh_to, self.mesh_text, button("Send", self.on_mesh_send, "key main"),
                     L("Text without network, through a Meshtastic or MeshCore radio on USB or Wi-Fi, or one of each. MeshCore over Bluetooth: write bluetooth and the radio's PIN, like bluetooth 123456.", "sm"), spacing=8, hexpand=True)
        return sheet(Columns(aprs, nodes, talk, spacing=32, homogeneous=True, vexpand=True))

    # ------------------------------------------------------------------ Propagation
    def build_prop_page(self):
        first = super().build_prop_page()
        choices = [kids(row) for row in (self.pr_place.get_parent(), self.pr_place.get_parent().get_next_sibling())]
        for w in (*choices[0], *choices[1], self.pr_chart, self.pr_words, self.pr_map, self.pr_map_off, self.pr_note, self.pr_kp, self.pr_space, self.pr_near, self.pr_vhf, self.pr_sfi, self.pr_spots, self.pr_k, self.pr_xray):
            take(w)
        del first
        css(self.pr_note, "sm")
        css(self.pr_map, "key main")
        css(self.pr_map_off, "key")
        self.pr_words.set_size_request(-1, 48)
        self.pr_chart.set_vexpand(True)
        self.pr_kp.set_content_height(96)
        bar = Flow(L("To", "lb", wrap=False), *choices[0], Gtk.Box(hexpand=True), *choices[1], spacing=8, cls="console-bar low")
        left = block("Chance of a contact, in percent", self.pr_chart, self.pr_words, hbox(self.pr_map, self.pr_map_off, spacing=8, homogeneous=False), self.pr_note, hexpand=True, vexpand=True)
        facts = Gtk.Box(homogeneous=True, spacing=8)
        for word, w in (("Solar flux", self.pr_sfi), ("Sunspots", self.pr_spots), ("K index", self.pr_k), ("X-rays", self.pr_xray)):
            css(w, "name")
            facts.append(vbox(L(word, "lb", wrap=False), w, spacing=0))
        right = vbox(block("Sun and magnetic field", facts, self.pr_kp, self.pr_space), block("Here", self.pr_near, self.pr_vhf, spacing=4), spacing=14)
        return vbox(bar, sheet(Columns(left, column(392, fitted(right)), spacing=32, vexpand=True), vexpand=True), spacing=0)

    def draw_prop_chart(self, _area, cr, w, h):
        self.pr_row_h = paint_hours(cr, w, h, self.pr_day, [b for b, _ in reversed(hf.BANDS)], 26, self.pr_get("band"), numbers=True)

    def draw_prop_kp(self, _area, cr, w, h):
        """The K index of the last day and the forecast for three more; a storm from 5 on."""
        ink, ink2, caution, alarm = (look.rgb(k) for k in ("ink", "ink2", "caution", "alarm"))
        now = time.time()
        kp = [b for b in (self.prop.get("space") or {}).get("kp") or [] if now - 86400 < b[0] < now + 3 * 86400]
        if not kp:
            write(cr, "No forecast of the K index yet.", 0, h / 2, ink2, 16, False, 0)
            return
        top, base, left = 6, h - 22, 20
        step, unit = (w - left) / len(kp), (base - top) / 9
        cr.set_source_rgba(*ink, 0.35)
        cr.rectangle(left, round(base - 5 * unit), w - left, 1)
        cr.fill()
        write(cr, "5", left - 7, base - 5 * unit + 5, ink2, 14, True, 1)
        for i, (t, k, seen) in enumerate(kp):
            cr.set_source_rgba(*(ink if k < 5 else caution if k < 6 else alarm), 1 if seen == "observed" else 0.45 if k < 5 else 0.8)
            cr.rectangle(left + i * step + 1, base - max(2, unit * k), step - 2, max(2, unit * k))
            cr.fill()
            lt = time.localtime(t)
            if lt.tm_hour < 3 or i == 0:
                cr.set_source_rgba(*ink, 0.5)
                cr.rectangle(left + i * step, base, 1, 6)
                cr.fill()
                if left + i * step < w - 34 and (i or time.localtime(kp[min(3, len(kp) - 1)][0]).tm_wday == lt.tm_wday):
                    write(cr, time.strftime("%a", lt), left + i * step + 4, h - 5, ink2, 14, True, 0)
            if t <= now < t + 10800:
                cr.set_source_rgb(*look.rgb("course"))
                cr.rectangle(left + i * step + step * (now - t) / 10800, top, 2, base - top)
                cr.fill()

    def show_prop(self):
        super().show_prop()
        self.pr_words.set_markup(self.pr_words.get_label().replace("   ·   ", ".   "))

    def on_nav(self, name):
        super().on_nav(name)
        if name == "prop":
            self.refresh_prop()
        elif name == "azimuth":
            self.az_show_all()
        elif name == "log":
            self.refresh_log()
        elif name == "reports":
            self.cm_fill_reports()              # the log may have grown

    # ------------------------------------------------------------------ Azimuth map
    def az_page(self):
        css(self.az_name, "head")
        for w in (self.az_where, self.az_from_lbl, self.az_nm, self.az_mag):
            css(w, "sm")
        css(self.az_deg, "big")
        css(self.az_km, "num xl")
        for w in (self.az_back, self.az_long, self.az_turn):
            css(w, "num s")
        for b in (self.az_keep, self.az_centre, self.az_show, self.az_night, self.az_heard):
            css(b, "key")
        self.az_reach_pick.set_hexpand(True)
        way = hbox(vbox(self.az_deg, self.az_mag, spacing=2), vbox(self.az_km, self.az_nm, spacing=2, valign=Gtk.Align.END), spacing=20)
        there = block("Direction and distance", self.az_from_lbl, way, self.az_name, self.az_where, self.az_back, self.az_long, self.az_turn, spacing=6)
        left = vbox(there, Gtk.Box(vexpand=True), self.az_centre, hbox(self.az_keep, self.az_show, spacing=8, homogeneous=True), spacing=8, vexpand=True)
        places = block("Places", self.az_entry, fitted(self.az_list), vexpand=True)
        bar = Flow(self.az_reach_pick, self.az_night, self.az_heard, spacing=8)
        right = widths(vbox(Columns(column(292, left), vbox(places, hexpand=True), spacing=24, vexpand=True, phone_only=True), bar, spacing=12), 640, -1)
        widths(self.az_map, 560, -1)
        return Columns(self.az_map, right, spacing=20, heights={0: 620}, margin_start=12, margin_end=20, margin_top=12, margin_bottom=12)

    # ------------------------------------------------------------------ Log
    def build_log_page(self):
        first = super().build_log_page()
        for w in (self.q_call, self.q_worked, self.q_sent, self.q_rcvd, self.q_band, self.q_mode, self.q_freq, self.q_park, self.q_name, self.a_park, self.a_info):
            take(w)
        del first
        for w in (self.q_worked, self.q_freq, self.a_info):
            css(w, "sm")
        self.cm_log = Table([("Date", 58, "l", "body", lambda q: time.strftime("%d %b", time.gmtime(q["ts"]))), ("UTC", 48, "l", "body", lambda q: time.strftime("%H:%M", time.gmtime(q["ts"]))),
                             ("Station", 110, "l", "num s", lambda q: q["call"]), ("From", 0, "l", "body", lambda q: country(q["call"])), ("Band", 46, "l", "body", lambda q: band_text(q["band"])), ("Mode", 48, "l", "body", lambda q: q["mode"]),
                             ("Sent", 40, "r", "num s", lambda q: q["rst_sent"]), ("Received", 62, "r", "num s", lambda q: q["rst_rcvd"]), ("Grid", 62, "l", "num s", lambda q: q["gridsquare"]), ("Their park", 80, "l", "body", lambda q: q["their_park"])],
                            lambda q: q["id"], self.cm_show_contact, "No contacts yet.\nWhat WSJT-X and JS8Call log comes here by itself; the others you write in yourself.", phone=(0, 2, 3, 4))
        self.cm_log_none = self.cm_log.empty
        self.cm_log_about = L("", "sm", wrap=False, ellipsize=3, hexpand=True)
        self.cm_log_delete = button("Delete contact", None, "key small")
        two_taps(self.cm_log_delete, "Tap again to delete", self.cm_delete_contact)
        self.cm_log_back = button("Put it back", self.cm_put_back, "key small main")
        self.cm_log_past = Gtk.ToggleButton(label="Deleted, earlier", css_classes=["key", "small"])
        self.cm_log_past.connect("toggled", lambda *_: self.refresh_log(True))
        foot = Flow(self.cm_log_about, self.cm_log_delete, self.cm_log_back, self.cm_log_past, button("Read a log file", self.cm_read_log, "key small"), spacing=12, cls="console-bar")
        self.cm_ask_words = L("", "body", hexpand=True)
        self.cm_ask = hbox(self.cm_ask_words, button("Keep mine", lambda: self.cm_answer(False), "key main"), button("Delete them", lambda: self.cm_answer(True), "key danger"), spacing=12, cls="console-bar", visible=False)
        self.cm_log_sum = L("", "sm", wrap=False)
        self.cm_ends["log"] = hbox(self.cm_log_sum, margin_end=20)
        form = block("New contact", self.q_call, self.q_worked, hbox(self.q_sent, self.q_rcvd, homogeneous=True, spacing=8), hbox(self.q_band, self.q_mode, homogeneous=True, spacing=8), self.q_freq,
                     hbox(self.q_park, self.q_name, homogeneous=True, spacing=8), button("Log contact", self.on_log_qso, "key main"), spacing=6)
        self.q_park.set_placeholder_text("Their park")
        self.q_name.set_placeholder_text("Name, notes")
        self.a_park.set_placeholder_text("My park, for example CA-0123")
        pota = block("Parks on the air", self.a_park, self.a_info, hbox(button("Save this park", self.on_export_park, "key"), button("Save whole log", self.on_export_all, "key"), homogeneous=True, spacing=8), spacing=6)
        side = vbox(form, pota, spacing=10, margin_start=20, margin_end=20, margin_top=10, margin_bottom=8)
        return Columns(vbox(self.cm_log, self.cm_ask, foot, spacing=0, hexpand=True, cls="middle"), column(420, side), spacing=0)

    def cm_show_contact(self, q):
        if hasattr(self, "cm_ask"):
            past = self.cm_log_past.get_active()
            self.cm_log_delete.set_visible(not past)
            self.cm_log_back.set_visible(past)
            self.cm_log_delete.set_sensitive(bool(q))
            self.cm_log_back.set_sensitive(bool(q))
            self.cm_log_about.set_text((f"{q['past']} {time.strftime('%d %b %H:%M', time.localtime(q['at']))}. " if q and q.get("past") else "") + ", ".join(x for x in (q["call"], q.get("name"), q.get("comment"), f"at {q['my_park']}" if q.get("my_park") else "", f"from {q['my_grid']}" if q.get("my_grid") else "") if x) if q else "")

    def cm_delete_contact(self):
        q = self.cm_log.now()
        if q:
            self.logbook.delete(q["id"])
            self.refresh_log(True)

    def cm_put_back(self):
        q = self.cm_log.now()
        if q and q.get("past") and self.logbook.put_back(q["id"]):
            self.toast(f"{q['call']} is back in the log.")
            if not self.logbook.past(1):
                self.cm_log_past.set_active(False)
            self.refresh_log(True)

    # ---- contacts from a file, or from another copy of the log
    def cm_read_log(self):
        d = Gtk.FileDialog(title="A log as an ADIF file (.adi)", modal=True)
        kind = Gtk.FileFilter(name="ADIF logs")
        for p in ("*.adi", "*.adif", "*.ADI", "*.ADIF"):
            kind.add_pattern(p)
        d.set_default_filter(kind)

        def done(dlg, res):
            try:
                f = dlg.open_finish(res)
            except GLib.Error:                          # closed without choosing
                return
            if f and f.get_path():
                self.cm_load_log(f.get_path())
        d.open(self.win, smallwin.asking(), done)

    def cm_load_log(self, path):
        def work():
            try:
                with open(path, "rb") as f:
                    text = f.read(200_000_000)
                try:
                    text = text.decode("utf8")
                except UnicodeDecodeError:
                    text = text.decode("latin1")        # older programs
                n, new = self.logbook.load(text)
                say = f"{n} contacts read. {new} are new or fuller now." if new else f"{n} contacts read. All of them were here already." if n else "There are no contacts in this file."
            except OSError as e:
                say = f"The file can't be read: {e.strerror}."
            except sqlite3.Error:
                say = "The log can't be written. Nothing was changed."
            GLib.idle_add(lambda: self.toast(say) and False)
        threading.Thread(target=work, daemon=True).start()

    def cm_take_log(self, records, who):
        """The contacts of another copy of the log (who: "The radio at home"). In a thread of its own. Many deletions wait for a person."""
        try:
            return self.logbook.merge(records)
        except logbook.TooMany as e:
            n = e.args[0]

            def ask():
                self.cm_waiting = records
                self.cm_ask_words.set_text(f"{who} would delete {n} contacts here. Were they deleted on purpose?")
                self.cm_ask.set_visible(True)
                self.toast(f"{who} would delete {n} contacts here. The log page asks what to do.")
                return False
            GLib.idle_add(ask)
            return 0

    def cm_answer(self, yes):
        """Yes: also delete them here. No: they go back to the other copy as the newer version."""
        records, self.cm_waiting = self.cm_waiting, None
        self.cm_ask.set_visible(False)

        def work():
            if yes:
                self.logbook.merge(records, yes=True)
            else:
                self.logbook.insist(records)
        threading.Thread(target=work, daemon=True).start()

    def refresh_log(self, force=False):
        new = force or self._log_seen != self.logbook.version
        super().refresh_log(force)
        if new:
            past = self.cm_log_past.get_active()
            self.cm_log.empty = "Nothing was deleted or changed." if past else self.cm_log_none
            self.cm_log.fill(self.logbook.past() if past else self.logbook.recent(300))
            st = self.logbook.stats()
            self.cm_log_sum.set_text(f"{st['today']} today (UTC),  {st['total']} in all,  {st['grids']} grid squares")
        self.q_freq.set_text(self.q_freq.get_text().replace(" — ", ": "))
        self.a_info.set_text(self.a_info.get_text().replace("QSOs", "contacts").replace(" — ", ": "))
