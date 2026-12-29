"""The propagation page: which band reaches where in the next 24 hours, the space weather, and a map of where a band
reaches now. The predictions are worked out on the tablet (hf.py) and need no internet; online they follow what
ionosondes measure at that moment."""
import threading
import time
from bisect import bisect_right

import cairo
import numpy as np
from gi.repository import GLib, Gtk

import hf
import radio
import units
from engine import View, inv_merc_y
from geo import compass_point, destination, dist_bearing, km_apart
from icons import FONT
from mapview import grid_centre
from picture import Picture, covers
from ui import L, button, card, dropdown, face, hbox, icon_button, keyboard_on_focus, scrolled, steady, tile, toggle_group, vbox

PLACES = [("Nearby (to 400 km)", None), ("Europe", (50.5, 4.0)), ("Eastern USA", (39.0, -77.0)), ("Western USA", (37.5, -120.0)),
          ("Western Canada", (51.0, -114.0)), ("Caribbean", (17.0, -65.0)), ("South America", (-23.0, -47.0)),
          ("Africa (south)", (-26.0, 28.0)), ("Middle East", (25.0, 51.0)), ("Japan", (35.7, 139.7)),
          ("Australia", (-33.9, 151.0)), ("Grid square…", "grid")]
WATTS = [5, 10, 20, 50, 100]
FRESH = 3 * 3600                        # s: how long a measurement of the ionosphere counts as "now"
# chance in % -> colour; the same on the page and on the map
COLOURS = [(0, (28, 31, 38)), (20, (58, 44, 92)), (40, (132, 52, 104)), (60, (214, 92, 70)), (80, (245, 167, 66)), (100, (250, 226, 120))]


def colour(p):
    """(r, g, b) 0-1 for a chance in %."""
    p = min(100, max(0, p))
    i = min(len(COLOURS) - 2, bisect_right([c[0] for c in COLOURS], p) - 1)
    (a, ca), (b, cb) = COLOURS[i], COLOURS[i + 1]
    k = (p - a) / (b - a)
    return tuple((x + (y - x) * k) / 255 for x, y in zip(ca, cb))


def hhmm(t):
    return time.strftime("%H:%M", time.localtime(t))


class ReachLayer:
    """Where one band reaches now, as colours on the map."""
    STEP = 12                           # px between the points the colours are worked out for; stretched in between

    def __init__(self):
        self.data = None                # chance in % on hf.LATS x hf.LONS
        self.colours = None
        self.table = np.array([(*(c * a for c in colour(p)[::-1]), a) for p in range(101)
                               for a in (0.62 * min(1, max(0, p - 8) / 25),)])        # b g r a, already multiplied
        self.table = (self.table * 255).astype(np.uint8)

    def set(self, data):
        self.data, self.colours = data, None

    def at(self, lats, lons):
        """The chance at rows of latitudes and columns of longitudes."""
        d = np.concatenate([self.data, self.data[:, :1]], axis=1)              # around the world
        y = np.clip((lats - hf.LATS[0]) / hf.STEP, 0, len(hf.LATS) - 1.001)
        x = ((lons + 180) % 360) / hf.STEP
        i, j = y.astype(int), np.minimum(x.astype(int), d.shape[1] - 2)
        fy, fx = (y - i)[:, None], (x - j)[None, :]
        return ((d[np.ix_(i, j)] * (1 - fx) + d[np.ix_(i, j + 1)] * fx) * (1 - fy)
                + (d[np.ix_(i + 1, j)] * (1 - fx) + d[np.ix_(i + 1, j + 1)] * fx) * fy)

    def draw(self, snap, v, place):
        """place(picture): puts it on the map."""
        if self.data is None:
            return
        if not self.colours or not covers(self.colours.view, v):
            n = self.STEP
            cols, rows = int(v.w) // n + 22, int(v.h) // n + 22
            area = View(v.lat, v.lon, v.zoom, cols * n, rows * n)
            lons = ((np.arange(cols) + 0.5) * n + area.ox) / v.size * 360 - 180
            lats = np.array([inv_merc_y(((y + 0.5) * n + area.oy) / v.size) for y in range(rows)])
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, cols, rows)
            px = np.ndarray((rows, cols, 4), np.uint8, surf.get_data(), strides=(surf.get_stride(), 4, 1))
            px[:] = self.table[np.clip(self.at(lats, lons), 0, 100).astype(int)]
            surf.mark_dirty()
            self.colours = Picture(surf, area)
        place(self.colours)


class PropPage:
    def init_prop(self):
        self.reach = ReachLayer()
        self.pr_day = None              # (times, chances, muf, there, near) of the last forecast
        self.pr_busy = False
        self.pr_again = False
        self.pr_done = None             # what the last forecast was made for
        self.pr_ssn = (hf.predicted_sunspots(), None)       # sunspot number, how many ionosondes say so
        self.pr_ssn_for = None
        self.reach_done = None          # what the colours on the map are for: (here, how, hour, measurements, band)
        self.reach_kept = {}            # the same -> the chances, to switch back quickly

    # ------------------------------------------------------------------ the page
    def build_prop_page(self):
        s = self.state
        back = icon_button("arrow_back", "Back", "fab")
        back.connect("clicked", lambda *_: self.go_page("radio"))
        self.pr_note = L("", "body dim", hexpand=True)
        head = hbox(back, L("Propagation", "value-l", wrap=False), self.pr_note, spacing=14)

        names = [p[0] for p in PLACES]
        self.pr_place = dropdown(names, names.index(s["prop_to"]) if s.get("prop_to") in names else 1,
                                 lambda i: self.pr_set("prop_to", names[i]))
        self.pr_grid = keyboard_on_focus(Gtk.Entry(placeholder_text="Grid, e.g. JO21", max_length=6, width_chars=12,
                                                   text=s.get("prop_grid", "")), self)
        self.pr_grid.connect("changed", lambda e: grid_centre(e.get_text().strip()) and self.pr_set("prop_grid", e.get_text().strip()))
        mode = toggle_group([(m, m) for m in hf.MODES], self.pr_get("mode"), lambda m: self.pr_set("prop_mode", m))
        watts = dropdown([f"{w} W" for w in WATTS], WATTS.index(self.pr_get("watts")), lambda i: self.pr_set("prop_watts", WATTS[i]))
        ants, noises = list(hf.ANTENNAS), list(hf.NOISE)
        ant = dropdown(ants, ants.index(self.pr_get("antenna")), lambda i: self.pr_set("prop_antenna", ants[i]))
        noise = dropdown([f"{n} noise" if n != "Quiet" else "Quiet place" for n in noises], noises.index(self.pr_get("noise")),
                         lambda i: self.pr_set("prop_noise", noises[i]))
        self.pr_chart = Gtk.DrawingArea(content_height=290, hexpand=True)
        self.pr_chart.set_draw_func(self.draw_prop_chart)
        tap = Gtk.GestureClick()
        tap.connect("released", self.on_prop_tap)
        self.pr_chart.add_controller(tap)
        self.pr_words = L("", "body")
        self.pr_map = button("", self.on_reach, "pill accent-btn", "public")
        self.pr_map_off = button("Clear map", lambda: self.set_layer("reach", False), "pill")
        left = card("Which band, and when", hbox(self.pr_place, self.pr_grid, mode, spacing=8), hbox(watts, ant, noise, spacing=8),
                    self.pr_chart, self.pr_words, hbox(self.pr_map, self.pr_map_off, spacing=8), icon="query_stats", spacing=8)

        t = [tile(n, "—", u) for n, u in (("Solar flux", ""), ("Sunspots", ""), ("K index", ""), ("X-rays", ""))]
        self.pr_sfi, self.pr_spots, self.pr_k, self.pr_xray = (x[1] for x in t)
        self.pr_kp = Gtk.DrawingArea(content_height=128, hexpand=True)
        self.pr_kp.set_draw_func(self.draw_prop_kp)
        self.pr_space = L("", "body")
        sun = card("Sun and magnetic field", hbox(*(x[0] for x in t), homogeneous=True), self.pr_kp, self.pr_space, icon="sunny", spacing=8)
        self.pr_near = L("", "body")
        self.pr_vhf = L("", "body")
        near = card("Here", self.pr_near, self.pr_vhf, icon="my_location", spacing=8)
        g = Gtk.Grid(column_spacing=12, row_spacing=12, column_homogeneous=True)
        g.attach(left, 0, 0, 3, 2)
        g.attach(sun, 3, 0, 2, 1)
        g.attach(near, 3, 1, 2, 1)
        GLib.timeout_add_seconds(20, steady(self.prop_tick))
        return scrolled(vbox(head, g, spacing=10, margin_top=8, margin_bottom=8, margin_start=14, margin_end=14))

    def pr_get(self, what):
        """A setting of this page, if it is still one of the choices."""
        v = self.state.get("prop_" + what)
        choices, usual = {"mode": (hf.MODES, "FT8"), "watts": (WATTS, 100), "antenna": (hf.ANTENNAS, "Dipole"),
                          "noise": (hf.NOISE, "Country"), "band": ([b for b, _ in hf.BANDS], "20 m")}[what]
        return v if v in choices else usual

    def pr_set(self, key, value):
        if self.state.get(key) != value:
            self.state[key] = value
            self.save_state()
            self.refresh_prop()

    def open_prop(self):
        for b in self.nav_btns.values():        # it isn't in the page list, so none of those is the open one
            if b.get_active():
                b.set_active(False)
        self.on_nav("prop")
        self.refresh_prop()

    def pr_there(self, here):
        """(name, place) of the other side."""
        name, place = next((p for p in PLACES if p[0] == self.state.get("prop_to")), PLACES[1])
        if place == "grid":
            grid = self.state.get("prop_grid", "")
            place = grid_centre(grid) if grid else None
            return (grid.upper(), place) if place else ("Europe", PLACES[1][1])
        return ("nearby", destination(*here, 270, hf.NEAR)[:2]) if place is None else (name, place)

    # ------------------------------------------------------------------ the bar on the map
    def build_reach_bar(self):
        """Bottom of the map while it shows where a band reaches: which band, and when."""
        self.reach_bands = toggle_group([(b, b[:-2]) for b, _ in hf.BANDS], self.pr_get("band"), lambda b: self.pr_set("prop_band", b))
        self.reach_when = toggle_group([(str(h), f"+{h} h" if h else "Now") for h in (0, 3, 6, 12)], "0", lambda _: self.refresh_prop())
        close = icon_button("close", "Close", "pill")
        close.connect("clicked", lambda *_: self.set_layer("reach", False))
        legend = Gtk.DrawingArea(content_height=26, hexpand=True)
        legend.set_draw_func(self.draw_reach_legend)
        self.reach_note = L("", "row-sub", wrap=False, ellipsize=3)
        self.reach_bar = vbox(hbox(self.reach_bands, L("m", "body", wrap=False), Gtk.Box(hexpand=True), close, spacing=8),
                              hbox(self.reach_when, legend, spacing=14), self.reach_note, spacing=6, cls="infocard",
                              halign=Gtk.Align.CENTER, valign=Gtk.Align.END, margin_bottom=14, width_request=640, visible=False)
        return self.reach_bar

    def show_reach(self, on):
        """The layer was switched on or off."""
        self.reach_bar.set_visible(on)
        if on:
            self.info_rev.set_reveal_child(False)
            if self.layers.get("wxmap"):
                self.set_layer("wxmap", False)          # two sets of colours can't be told apart
            self.refresh_prop()
        self.lift_cards()

    @staticmethod
    def draw_reach_legend(_area, cr, w, h):
        grad = cairo.LinearGradient(0, 0, w, 0)
        for p, c in COLOURS:
            grad.add_color_stop_rgb(p / 100, *(v / 255 for v in c))
        cr.set_source(grad)
        cr.rectangle(0, 0, w, h - 14)
        cr.fill()
        cr.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(12)
        cr.set_source_rgba(1, 1, 1, 0.75)
        for p in range(0, 101, 20):
            t = f"{p}%"
            e = cr.text_extents(t)
            cr.move_to(min(max(p / 100 * w - e.width / 2, 0), w - e.width - 2), h - 1)
            cr.show_text(t)

    # ------------------------------------------------------------------ working it out
    def prop_tick(self):
        if self.stack.get_visible_child_name() == "prop" or self.layers.get("reach"):
            self.refresh_prop()
        return True

    def refresh_prop(self):
        """Work out again what is out of date: something was chosen, we moved, a new hour or new measurements."""
        here = self.home()
        here = round(here[0], 1), round(here[1], 1)
        name, there = self.pr_there(here)
        how = self.pr_get("watts"), hf.ANTENNAS[self.pr_get("antenna")], self.pr_get("mode"), hf.NOISE[self.pr_get("noise")]
        hour = int(time.time() // 3600)
        muf_at = self.prop.get("muf_fetched")
        self.pr_grid.set_visible(self.state.get("prop_to") == "Grid square…")
        self.show_prop()
        want = here, there, how, hour, muf_at
        ahead = int(self.reach_when.get_active_name() or 0)
        what = here, how, hour + ahead, muf_at, self.pr_get("band")
        need_reach = bool(self.layers.get("reach")) and what != self.reach_done
        if need_reach and what in self.reach_kept:              # worked out before
            self.show_reach_data(what, self.reach_kept[what])
            need_reach = False
        if self.reach_bands.get_active_name() != what[4]:
            self.reach_bands.set_active_name(what[4])
        if not hf.available() or (want == self.pr_done and not need_reach):
            return
        if self.pr_busy:
            self.pr_again = True
            return
        self.pr_busy, self.pr_again = True, False
        if need_reach:
            self.reach_note.set_text(f"Working out where {what[4]} reaches…")

        def work():
            res = {}
            try:
                if self.pr_ssn_for != (here, muf_at):
                    live = hf.live_sunspots(self.prop.get("muf", []), here)
                    res["ssn"] = live or (hf.predicted_sunspots(), None)
                ssn = res.get("ssn", self.pr_ssn)[0]
                if want != self.pr_done:
                    res["day"] = *hf.day(here, there, ssn, *how), name, there
                    near = destination(*here, 270, hf.NEAR)[:2]
                    res["near"] = hf.day(here, near, ssn, how[0], how[1], "Voice", how[3])
                    res["up"] = hf.overhead(here, ssn)
                GLib.idle_add(self.prop_ready, want, (here, muf_at), res, None, None)
                if need_reach:
                    data = hf.reach(here, dict(hf.BANDS)[what[4]], ssn, *how, when=(hour + ahead) * 3600)
                    GLib.idle_add(self.prop_ready, want, (here, muf_at), {}, what, data)
            except (OSError, ValueError, hf.subprocess.SubprocessError) as e:
                res["error"] = f"The prediction didn't work: {e}"
                GLib.idle_add(self.prop_ready, want, (here, muf_at), res, None, None)
            GLib.idle_add(self.prop_idle)
        threading.Thread(target=work, daemon=True).start()

    def show_reach_data(self, what, data):
        self.reach_done = what
        self.reach_kept[what] = data
        while len(self.reach_kept) > 40:
            self.reach_kept.pop(next(iter(self.reach_kept)))
        self.reach.set(data)
        _here, how, hour, _, band = what
        self.reach_note.set_text(f"Chance of a contact on {band} from {hhmm(hour * 3600)} to {hhmm(hour * 3600 + 3600)}: {how[2]}, "
                                 f"{how[0]} W, {self.pr_get('antenna').lower()} (set on the Propagation page)")
        self.map.show_again()

    def prop_ready(self, want, ssn_for, res, what, data):
        if "ssn" in res:
            self.pr_ssn, self.pr_ssn_for = res["ssn"], ssn_for
        if "day" in res:
            self.pr_day, self.pr_nvis, self.pr_up, self.pr_done = res["day"], res["near"], res["up"], want
        self.pr_error = res.get("error")
        if what:
            self.show_reach_data(what, data)
        self.show_prop()
        return False

    def prop_idle(self):
        self.pr_busy = False
        if self.pr_again:
            self.refresh_prop()
        return False

    def on_reach(self):
        """Show on the map where the chosen band reaches now."""
        self.set_layer("reach", True)
        here = self.home()
        self.go_page("map")
        self.map.set_center(max(20, min(50, here[0])), here[1], 2.6)

    def on_prop_tap(self, _g, _n, _x, y):
        i = int((y - 26) / self.pr_row_h) if getattr(self, "pr_row_h", 0) else -1
        if 0 <= i < len(hf.BANDS):
            self.pr_set("prop_band", hf.BANDS[len(hf.BANDS) - 1 - i][0])

    # ------------------------------------------------------------------ showing it
    def show_prop(self):
        band = self.pr_get("band")
        if band != getattr(self, "pr_map_for", None):
            self.pr_map_for = band
            face(self.pr_map, f"Show on the map where {band} reaches now", "public")
        self.pr_map_off.set_visible(bool(self.layers.get("reach")))
        ssn, n = self.pr_ssn
        if not hf.available():
            note = "The prediction program isn't installed. hfpredict/install.sh in the project's folder does it."
        elif getattr(self, "pr_error", None):
            note = self.pr_error
        elif n:
            note = (f"Follows the ionosphere as measured now by {n} ionosondes: like a sunspot number of {ssn:.0f} "
                    f"(this month's average should be {hf.predicted_sunspots():.0f}).")
        else:
            note = f"Offline: usual conditions for this month (sunspot number {ssn:.0f}). Online it follows live measurements."
        self.pr_note.set_text(note)
        if self.pr_day:
            times, grid, _muf, name, there = self.pr_day
            now, later = hf.say(grid, times)
            here = self.home()
            km, course = dist_bearing(*here, *there)[:2]
            text = "Now: " + (", ".join(f"<b>{b}</b> {p:.0f}%" for b, p in now[:4]) if now else "no band is likely")
            if later:
                text += "   ·   Opens: " + ", ".join(f"<b>{b}</b> at {hhmm(t)}" for b, t in later[:4])
            if name != "nearby":
                text += f"   ·   {units.far(km * 1000)}, aim {course:.0f}° {compass_point(course)}"
            self.pr_words.set_markup(text)
        self.pr_chart.queue_draw()
        self.show_space()
        self.show_here()

    def show_space(self):
        s, sp = self.prop.get("solar") or {}, self.prop.get("space") or {}
        for lb, k in ((self.pr_sfi, "solarflux"), (self.pr_spots, "sunspots"), (self.pr_xray, "xray")):
            lb.set_text(sp.get("flare_now") or s.get(k) or "—" if k == "xray" else s.get(k) or "—")
        k = radio.k_index(self.prop)
        self.pr_k.set_text(f"{k:.0f}" if k is not None else "—")
        for c in ("good", "fair", "poor"):
            self.pr_k.remove_css_class(c)
        if k is not None:
            self.pr_k.add_css_class("good" if k <= 2 else "fair" if k <= 4 else "poor")
        self.pr_kp.queue_draw()
        out = []
        if sp:
            scale = sp.get("scales", {})
            r, g = int(scale.get("R") or 0), int(scale.get("G") or 0)
            out.append(f"Radio blackout: <b>{'none' if not r else f'R{r}'}</b>   Magnetic storm: <b>{'none' if not g else f'G{g}'}</b>")
            if sp.get("flare_max"):
                out.append(f"Last flare: {sp['flare_max']} at {hhmm(sp['flare_at'])}")
            if sp.get("wind"):
                bz = sp.get("bz")
                out.append(f"Solar wind {sp['wind']:.0f} km/s" + (
                    f", field {bz:+.0f} nT" + (" (southward: storms can start)" if bz <= -5 else "") if bz is not None else ""))
            age = time.time() - self.prop.get("space_fetched", 0)
            if age > 2 * 3600:
                out.append(f"<span alpha='60%'>These values are {age / 3600:.0f} h old.</span>")
        else:
            out.append("No space weather yet: it needs internet once, then the last values stay.")
        self.pr_space.set_markup("\n".join(out))

    def show_here(self):
        here = self.home()
        out = []
        if self.pr_day:
            times, grid, _ = self.pr_nvis
            now, _later = hf.say(grid, times)
            f = self.pr_up[0]
            out.append(f"Straight up, signals come back below <b>{f:.1f} MHz</b> now"
                       + (f"; to 400 km by voice: <b>{now[0][0]}</b> ({now[0][1]:.0f}%)" if now else "") + ".")
        st = [m for m in self.prop.get("muf", []) if m.get("fof2")]
        fresh = time.time() - self.prop.get("muf_fetched", 0) < FRESH
        if st and fresh:
            m = min(st, key=lambda m: km_apart(*here, m["lat"], m["lon"]))
            out.append(f"Measured at {m['name'].split(',')[0]} ({units.far((km_apart(*here, m['lat'], m['lon'])) * 1000)}): {m['fof2']:.1f} MHz.")
        lost = self.absorption(here)
        if lost and lost > 3:
            out.append(f"<b>Signals below {lost:.0f} MHz are weakened</b> here by a solar flare or storm.")
        ev = radio.sun_events(*here)
        out.append(f"Greyline {hhmm(ev['dawn'])}–{hhmm(ev['sunrise'])} and {hhmm(ev['sunset'])}–{hhmm(ev['dusk'])}."
                   if all(ev.values()) else "No greyline today.")
        self.pr_near.set_markup("\n".join(out))
        vhf = {(p["name"], p["loc"]): p["cond"] for p in (self.prop.get("solar") or {}).get("vhf", [])}
        if vhf:
            es, au = vhf.get(("E-Skip", "north_america"), "?"), vhf.get(("vhf-aurora", "northern_hemi"), "?")
            say = lambda c: "closed" if c == "Band Closed" else c                       # noqa: E731
            self.pr_vhf.set_markup(f"6 m and 2 m: sporadic E {say(es)}, aurora {say(au)}.")

    def absorption(self, here):
        """The highest frequency (MHz) that loses 1 dB or more in the lower ionosphere above us now, or None."""
        d = (self.prop.get("space") or {}).get("drap")
        if not d or time.time() - self.prop.get("space_fetched", 0) > FRESH:
            return None
        i = min(range(len(d["lat"])), key=lambda i: abs(d["lat"][i] - here[0]))
        j = min(range(len(d["lon"])), key=lambda j: abs(d["lon"][j] - here[1]))
        return d["mhz"][i][j]

    def draw_prop_chart(self, _area, cr, w, h):
        """Bands from top (10 m) to bottom, the next 24 hours from left to right."""
        cr.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(14)
        if not self.pr_day:
            cr.set_source_rgba(1, 1, 1, 0.6)
            cr.move_to(8, h / 2)
            cr.show_text("Working it out…" if hf.available() else "No prediction program.")
            return
        times, grid, _muf, *_ = self.pr_day
        n, left, top, bottom = len(hf.BANDS), 54, 26, 6
        self.pr_row_h = row = (h - top - bottom) / n
        col = (w - left) / 24
        chosen = self.pr_get("band")
        here = self.home()
        for i, t in enumerate(times):                   # night at our place along the top
            dec, sub = radio.sun_position(t + 1800)
            up = radio.sun_elevation(*here, dec, sub)
            cr.set_source_rgb(*((0.96, 0.72, 0.32) if up > 0 else (0.45, 0.42, 0.62) if up > -12 else (0.17, 0.19, 0.30)))
            cr.rectangle(left + i * col, 19, col + 0.5, 4)
            cr.fill()
            if i % 3 == 0:
                cr.set_source_rgba(1, 1, 1, 0.95 if i == 0 else 0.65)
                cr.move_to(left + i * col + 1, 13)
                cr.show_text("now" if i == 0 else hhmm(t))
        for j, (name, _f) in enumerate(hf.BANDS):
            y = top + (n - 1 - j) * row
            cr.set_font_size(15)
            cr.set_source_rgba(*((0.96, 0.65, 0.26, 1) if name == chosen else (1, 1, 1, 0.8)))
            cr.move_to(2, y + row / 2 + 5)
            cr.show_text(name)
            cr.set_font_size(12.5)
            for i in range(24):
                p = grid[i, j]
                cr.set_source_rgb(*colour(p))
                cr.rectangle(left + i * col + 1, y + 1, col - 2, row - 2)
                cr.fill()
                if p >= 30:
                    s = f"{p:.0f}"
                    e = cr.text_extents(s)
                    cr.set_source_rgba(*((0, 0, 0, 0.8) if p >= 62 else (1, 1, 1, 0.9)))
                    cr.move_to(left + (i + 0.5) * col - e.x_advance / 2, y + row / 2 + 4.5)
                    cr.show_text(s)
            if name == chosen:
                cr.set_source_rgb(0.96, 0.65, 0.26)
                cr.set_line_width(2)
                cr.rectangle(left, y, w - left - 1, row)
                cr.stroke()

    def draw_prop_kp(self, _area, cr, w, h):
        """K index: the last day and the forecast for the next three."""
        cr.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(13)
        now = time.time()
        kp = [b for b in (self.prop.get("space") or {}).get("kp") or [] if now - 86400 < b[0] < now + 3 * 86400]
        if not kp:
            cr.set_source_rgba(1, 1, 1, 0.5)
            cr.move_to(4, h / 2)
            cr.show_text("No forecast of the K index yet.")
            return
        top, base = 18, h - 20
        step = w / len(kp)
        cr.set_source_rgba(1, 1, 1, 0.75)
        cr.move_to(0, 12)
        cr.show_text("K index, 3 hours each; storm from 5")
        y5 = base - (base - top) * 5 / 9
        cr.set_source_rgba(1, 1, 1, 0.25)
        cr.rectangle(0, y5, w, 1)
        cr.fill()
        day = None
        for i, (t, k, seen) in enumerate(kp):
            bar = max(2, (base - top) * k / 9)
            a = 1 if seen == "observed" else 0.6
            cr.set_source_rgba(*((0.29, 0.83, 0.6) if k < 4 else (0.98, 0.75, 0.14) if k < 5 else (0.95, 0.4, 0.4)), a)
            cr.rectangle(i * step + 1, base - bar, step - 2, bar)
            cr.fill()
            if t <= now < t + 3 * 3600:
                cr.set_source_rgba(1, 1, 1, 0.9)
                cr.rectangle(i * step + step * (now - t) / 10800, top, 1.5, base - top)
                cr.fill()
            d = time.strftime("%a", time.localtime(t))
            if d != day and (day is not None or time.localtime(t).tm_hour < 3 or i == 0) and i < len(kp) - 3:
                cr.set_source_rgba(1, 1, 1, 0.65)
                cr.move_to(i * step + 1, h - 5)
                cr.show_text(d)
            day = d
