"""The key "Legend" on the map and its panel: what the signs mean. It lies beside the map only as long as somebody wants to look something up.
And the finger on a sign of a sea chart: the card says what it is and what the chart knows about it (seamarks.py)."""
import math
import threading

import numpy as np
from gi.repository import GLib, Gtk

import feeds
import maplegend
import marine
import seamarks
from ui import L, clear, esc, hbox, toggle_group, vbox


class Sample(Gtk.DrawingArea):
    def __init__(self, draw):
        super().__init__(content_width=maplegend.WIDE, content_height=maplegend.HIGH - 4, valign=Gtk.Align.CENTER, overflow=Gtk.Overflow.HIDDEN)
        self.draw = draw
        self.set_draw_func(self.paint)

    def paint(self, _area, cr, w, h):
        cr.translate(w / 2, h / 2)
        self.draw(cr)


CLOSE_ZOOM = 9.5                                # further out a finger covers whole bays
WAIT_MS = 350                                   # the chart server is asked for a place somebody stays at, not for every stray touch


class LegendMaps:
    # ------------------------------------------------------------------ the finger on a sign of the sea chart
    def chart_offline(self, lat, lon):
        """In a thread: [(title, lines, kind, its place)] from what is saved."""
        px = self.chart_px(lat)
        out = seamarks.offline(lat, lon, px)
        _cls, least, _rough = marine._water(self.map.renderer, np.array([lat, lat]), np.array([lon, lon]))
        if least[0] == least[0] and not any(e[2] == "DEPARE" for e in out):         # known
            m = float(least[0])
            out.append(("Dry at low water here" if m < 0 else f"At least {m:g} m deep here" if m else "Very shallow here", ["At the lowest normal tide, from the saved chart"], "DEPARE", None))
        return out

    def chart_px(self, lat):
        return 40_075_017 * math.cos(math.radians(lat)) / self.map.view().size

    def chart_touched(self, here, found):
        """Show what is saved about it, and ask the chart itself when there is internet."""
        if found:
            self.chart_card(here, found)
        if self.map.zoom < CLOSE_ZOOM or self.testing or not feeds.Online.ok():
            return
        px = self.chart_px(here[0])

        def ask():
            try:
                got = seamarks.ask(*here, px)
            except OSError:
                return
            GLib.idle_add(done, got)

        def done(got):
            if got and self.chart_still(here):
                self.chart_card(here, got)
            return False

        def later():
            if self.chart_still(here):
                threading.Thread(target=ask, daemon=True).start()
            return False
        GLib.timeout_add(WAIT_MS, later)

    def chart_still(self, here):
        """Whether this touch is still what the card is about."""
        return self.info_rev.get_reveal_child() and (self.selected == here if self.sel_kind == "point" else self.sel_kind == "chart" and self.sel_obj["here"] == here)

    def chart_card(self, here, found):
        lat, lon = found[0][3] or here
        self.select_object("chart", {"lat": lat, "lon": lon, "here": here, "found": found})

    def chart_sign(self):
        """The sign itself in front of the card's title, as the legend draws it."""
        clear(self.cm_sign)
        draw = self.selected and self.sel_kind == "chart" and maplegend.of_kind(self.sel_obj["found"][0][2], self.sel_obj["found"][0][0])
        if draw:
            self.cm_sign.append(Sample(draw))
            self.info_title.set_icon(None)
        self.cm_sign.set_visible(bool(draw))
        told = self.selected and self.sel_kind == "chart"
        self.cm_sign_says.set_visible(bool(told))
        if told:
            self.cm_sign_says.set_markup("\n".join(self.chart_words(self.sel_obj)[1]))

    @staticmethod
    def chart_words(o):
        """Title and lines of its card."""
        (title, lines), rest = o["found"][0][:2], o["found"][1:5]
        out = [esc(x) for x in lines]
        out += [f"<span weight='600'>{esc(t)}</span>" + (f"  {esc(', '.join(x[:1].lower() + x[1:] for x in more[:2]))}" if more else "") for t, more, _k, _p in rest]
        return esc(title), out

    # ------------------------------------------------------------------ the panel
    lg_tab = lg_shown = None                    # the tab looked at last; for which map and layers the panel was filled

    def make_legend_key(self):
        self.lg_key = Gtk.Button(css_classes=["here-key"], halign=Gtk.Align.END, valign=Gtk.Align.FILL, tooltip_text="What the signs on the map mean",
                                 child=L("Legend", "num s", wrap=False, valign=Gtk.Align.CENTER))
        self.lg_key.connect("clicked", lambda *_: self.lg_open())
        return self.lg_key

    def make_legend(self):
        """The panel."""
        from cm_map import Panel
        self.lg_tabs, self.lg_list = vbox(spacing=4, margin_start=12, margin_end=12, margin_top=8), vbox(spacing=5, margin_start=12, margin_end=8, margin_top=8, margin_bottom=8)
        self.lg_head = L("Legend", "head", wrap=False, ellipsize=3)
        body = vbox(self.lg_tabs, Gtk.ScrolledWindow(child=self.lg_list, hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True), spacing=0)
        return Panel(self.lg_head, body, close=lambda: self.cm_want("legend", False), scroll=False)

    def lg_open(self):
        self.lg_fill()
        self.cm_want("legend", True)

    def lg_fill(self):
        """Again when another map is shown or a layer was switched while it is open."""
        base = self.state.get("base", "street")
        now = base, self.map_dark(), tuple(k for k, on in sorted(self.layers.items()) if on)
        if now == self.lg_shown:
            return
        self.lg_shown = now
        self.lg_what = what = maplegend.tabs(self.layers, base, now[1])
        if self.lg_tab not in what:
            self.lg_tab = next(iter(what))
        clear(self.lg_tabs)
        self.lg_groups = []
        names = list(what)
        half = 3 if len(names) > 4 else 2        # more words side by side would be too narrow for a finger
        for part in (names[:half], names[half:]) if len(names) > 3 else (names,) if len(names) > 1 else ():
            g = toggle_group([(n, n) for n in part], self.lg_tab if self.lg_tab in part else None, self.lg_pick)
            g.set_homogeneous(True)
            self.lg_groups.append(g)
            self.lg_tabs.append(g)
        self.lg_tabs.set_visible(len(names) > 1)
        self.lg_rows()

    def lg_pick(self, name):
        if not name or name == self.lg_tab:
            return
        self.lg_tab = name
        for g in self.lg_groups:                # they are one choice
            if g.get_active_name() != name:
                g.set_active_name(name if g.get_toggle_by_name(name) else None)
        self.lg_rows()

    def lg_rows(self):
        clear(self.lg_list)
        for draw, name, more in self.lg_what[self.lg_tab]:
            self.lg_list.append(hbox(Sample(draw), vbox(L(name, "body", wrap=False, ellipsize=3), *([L(more, "sm", wrap=False, ellipsize=3)] if more else []), spacing=0, valign=Gtk.Align.CENTER, hexpand=True), spacing=10))
