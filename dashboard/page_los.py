"""Line-of-sight button on the map info card: will a radio signal get from me to the selected point?"""
import threading

from gi.repository import GLib, Gtk

import look
import los
import smallwin
import units
from icons import FONT
from ui import L, button, dropdown, hbox, vbox

FREQS = [("2 m (146 MHz)", 146.0), ("70 cm (446 MHz)", 446.0), ("Marine VHF (157 MHz)", 157.0),
         ("GMRS / FRS (462 MHz)", 462.0), ("CB (27 MHz)", 27.0), ("6 m (50 MHz)", 50.1),
         ("33 cm (915 MHz)", 915.0), ("Wi-Fi 2.4 GHz", 2440.0), ("5.8 GHz", 5800.0)]


class LosPage:
    def build_los_button(self):
        self.los_result = None
        self.los_btn = button("Line of sight", self.on_los, "pill", "cell_tower")
        self.los_btn.set_tooltip_text("Can a radio reach this point from you? (terrain, earth curve, Fresnel zone)")
        return self.los_btn

    def on_los(self):
        if not self.selected:
            return
        st = self.state.setdefault("los", {"h_a": 2.0, "h_b": 10.0, "freq": 0})
        pop = smallwin.new()
        pop.set_parent(self.los_btn)
        v = vbox(spacing=10, margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        v.append(L("Radio line of sight from " + ("your position" if self.me else "the map centre")
                   + " to the selected point", "card-title"))
        spins = {}
        for key, label in (("h_a", "My antenna height"), ("h_b", "Their antenna height")):
            sp = Gtk.SpinButton.new_with_range(0.5, 300, 0.5)
            sp.set_value(float(st.get(key, 2.0)))
            spins[key] = sp
            v.append(hbox(L(label, "body", hexpand=True), sp, L("m", "body"), spacing=8))
        dd = dropdown([f[0] for f in FREQS], int(st.get("freq", 0)))
        v.append(hbox(L("Frequency", "body", hexpand=True), dd, spacing=8))

        def go():
            st["h_a"], st["h_b"] = spins["h_a"].get_value(), spins["h_b"].get_value()
            st["freq"] = dd.get_selected()
            self.save_state()
            pop.popdown()
            a = self.me or (self.map.lat, self.map.lon)
            b = self.selected
            f = FREQS[st["freq"]][1]

            def work():
                try:
                    r = los.check(a, b, st["h_a"], st["h_b"], f)
                except Exception:
                    r = None
                GLib.idle_add(self.los_done, r)
            threading.Thread(target=work, daemon=True).start()
        v.append(button("Check", go, "pill accent-btn"))
        pop.set_child(v)
        pop.popup()

    def los_done(self, r):
        if not r:
            self.toast("No elevation data along that path yet (still downloading?).")
            return False
        self.los_result = r
        self.update_info()
        self.map.queue_draw()
        return False

    def los_lines(self):
        r = self.los_result
        if not r or r["b"] != tuple(self.selected or ()):
            return []
        col = {0: "#f87171", 1: "#fbbf24", 2: "#4ade80"}[r["ok"]]
        extra = ""
        if r["ok"] < 2:
            extra = (f" · worst at {r['worst_km']:.1f} km: " +
                     (f"terrain {-r['worst_clear_m']:.0f} m above the line" if r["worst_clear_m"] < 0 else
                      f"{r['worst_clear_m']:.0f} m clearance, {max(0, r['worst_ratio']) * 100:.0f}% of the Fresnel zone"))
        return [f"<span foreground='{col}'><b>{r['verdict']}</b></span> over {units.far(r['km'] * 1000)} at "
                f"{r['freq']:g} MHz{extra}",
                f"<span alpha='70%'>Antennas {r['h_a']:g} m / {r['h_b']:g} m · radio horizon {r['horizon_km']:.0f} km "
                "· trees and buildings aren't in the elevation data</span>"]

    def draw_los_profile(self, cr, w, h):
        """Draw the LOS chart into the profile area. Returns True if drawn."""
        r = self.los_result
        if not r or r["b"] != tuple(self.selected or ()):
            return False
        d, g, line, fr = r["d"], r["ground"], r["los"], r["fresnel"]
        lo = min(min(g), min(line)) - 5
        hi = max(max(g), max(L_ + f for L_, f in zip(line, fr))) + 5
        pad_l, pad_b = 46, 16
        W, H = w - pad_l - 4, h - pad_b - 4
        km = max(d[-1], 1e-6)

        def X(v): return pad_l + v / km * W

        def Y(v): return 4 + H - (v - lo) / (hi - lo) * H
        cr.set_source_rgba(*look.rgb("ink"), 0.08)
        cr.rectangle(pad_l, 4, W, H)
        cr.fill()
        # Fresnel zone (60 %) band
        cr.set_source_rgba(0.4, 0.75, 1.0, 0.18)
        for i, (dv, L_, f) in enumerate(zip(d, line, fr)):
            (cr.move_to if i == 0 else cr.line_to)(X(dv), Y(L_ + f * 0.6))
        for dv, L_, f in reversed(list(zip(d, line, fr))):
            cr.line_to(X(dv), Y(L_ - f * 0.6))
        cr.close_path()
        cr.fill()
        # ground (with earth bulge)
        cr.move_to(X(d[0]), Y(lo))
        for dv, ev in zip(d, g):
            cr.line_to(X(dv), Y(ev))
        cr.line_to(X(d[-1]), Y(lo))
        cr.close_path()
        cr.set_source_rgba(0.55, 0.45, 0.3, 0.8)
        cr.fill()
        # the radio path
        col = {0: (0.97, 0.44, 0.44), 1: (0.98, 0.75, 0.14), 2: (0.29, 0.87, 0.5)}[r["ok"]]
        cr.set_source_rgb(*col)
        cr.set_line_width(2)
        cr.move_to(X(d[0]), Y(line[0]))
        cr.line_to(X(d[-1]), Y(line[-1]))
        cr.stroke()
        if r["ok"] < 2:
            cr.arc(X(r["worst_km"]), Y(g[d.index(r["worst_km"])]), 4, 0, 6.3)
            cr.fill()
        cr.set_source_rgb(*look.rgb("ink2"))
        cr.select_font_face(FONT)
        cr.set_font_size(12)
        for v in (lo, hi):
            cr.move_to(2, Y(v) + 4)
            cr.show_text(units.height(v))
        cr.move_to(pad_l, h - 2)
        cr.show_text("me")
        lab = units.far(km * 1000)
        cr.move_to(w - 4 - cr.text_extents(lab).width, h - 2)
        cr.show_text(lab)
        return True

    def draw_los_map(self, cr, v):
        r = self.los_result
        if not r or r["b"] != tuple(self.selected or ()):
            return
        col = {0: (0.9, 0.2, 0.2), 1: (0.95, 0.65, 0.05), 2: (0.1, 0.75, 0.35)}[r["ok"]]
        x0, y0 = v.to_px(*r["a"])
        x1, y1 = v.to_px(*r["b"])
        cr.set_source_rgba(*col, 0.95)
        cr.set_line_width(3)
        cr.set_dash([4, 4])
        cr.move_to(x0, y0)
        cr.line_to(x1, y1)
        cr.stroke()
        cr.set_dash([])
        if r["ok"] < 2:
            x, y = v.to_px(*r["worst_pt"])
            cr.arc(x, y, 7, 0, 6.3)
            cr.fill()
