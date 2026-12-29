"""Frequency reference page: every useful frequency in order, filterable by category and search, with a button to listen."""
import contextlib

from gi.repository import Gtk

import datalayers
import freqdb
import sdrtx
import units
import upright
from sdr_banks import MODES
from icons import sym
from ui import L, button, clear, hbox, icon_button, keyboard_on_focus, typing_popover, vbox

CAT_COLOURS = {"emergency": "#ff5252", "marine": "#40c4ff", "air": "#b388ff", "ham": "#ffab40",
               "personal": "#69f0ae", "weather": "#ffd740", "data": "#18ffff", "military": "#a1887f",
               "space": "#ea80fc", "broadcast": "#90a4ae", "devices": "#c6ff00"}
CAT_LABEL = dict(freqdb.CATS)
COLS = [("Channel / name", 190), ("Frequency", 130), ("Mode", 110), ("Bandwidth", 95)]

FREQ_CSS = """
.freqtab { border-radius: 10px; padding: 6px 14px; min-height: 32px; font-weight: 500; font-size: 15.5px; }
.freqtab:checked { background: #f5a742; color: #1a1000; font-weight: 600; }
.freqhead { color: alpha(white, 0.6); font-size: 14px; font-weight: 500; }
.freqrow { padding: 10px 14px; border-bottom: 1px solid alpha(white, 0.05); }
.freqval { font-feature-settings: "tnum"; font-weight: 600; font-size: 17px; }
.star, .star-on { -gtk-icon-size: 24px; min-width: 44px; min-height: 44px; padding: 0; }
.star { color: alpha(white, 0.35); }
.star-on { color: #f5a742; }
.catdot { border-radius: 6px; padding: 1px 7px; font-size: 12.5px; font-weight: 600; }
"""


class FreqPage:
    def build_freqs_page(self):
        if self.layout == "cards":              # the second layout has all its styles in chart.css
            prov = Gtk.CssProvider()
            prov.load_from_string(FREQ_CSS + "".join(
                f".cat-{k} {{ color: {c}; background: alpha({c}, 0.14); }}\n" for k, c in CAT_COLOURS.items()))
            Gtk.StyleContext.add_provider_for_display(self.win.get_display(), prov, 800)
        self.freq_cat = self.state.get("freq_cat", "all")
        # tabs
        tabs = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=8, row_spacing=8,
                           max_children_per_line=12, hexpand=True)
        first = None
        self.freq_tabs = {}
        for key, label in freqdb.CATS:
            b = Gtk.ToggleButton(label=label)
            b.add_css_class("freqtab")
            if first:
                b.set_group(first)
            else:
                first = b
            b.set_active(key == self.freq_cat)
            b.connect("toggled", lambda btn, k=key: btn.get_active() and self.on_freq_cat(k))
            tabs.append(b)
            self.freq_tabs[key] = b
        self.freq_search = keyboard_on_focus(Gtk.SearchEntry(placeholder_text="Search: channel, MHz, use…",
                                                             width_request=300, valign=Gtk.Align.CENTER), self)
        self.freq_search.connect("search-changed", lambda *_: self.fill_freqs())
        add_btn = self.freq_adder()
        self.freq_note = L("", "row-sub")
        self.freq_count = L("", "dim", wrap=False)
        head = Gtk.Box(spacing=12)
        head.append(L("", width_request=44))
        for t, wdt in COLS:
            head.append(L(t, "freqhead", wrap=False, width_request=wdt))
        head.append(L("Use / notes", "freqhead", hexpand=True))
        head.add_css_class("freqrow")
        self.freq_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.freq_list.add_css_class("rows")
        sc = Gtk.ScrolledWindow(child=self.freq_list, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        page = vbox(tabs, hbox(self.freq_note, self.freq_count, self.freq_search,
                          button("Signals", lambda: self.open_signals(came="freqs"), "big", "graphic_eq"), add_btn, spacing=12),
                    head, sc, spacing=10)
        page.set_margin_start(18)
        page.set_margin_end(18)
        page.set_margin_top(14)
        page.set_margin_bottom(10)
        self.fill_freqs()
        return page

    def freq_adder(self):
        """The key that opens the form for a frequency of one's own."""
        add_btn = Gtk.MenuButton(label="Add", valign=Gtk.Align.CENTER)
        add_btn.add_css_class("big")
        self.fav_name = keyboard_on_focus(Gtk.Entry(placeholder_text="Name (e.g. Local repeater)"), self)
        self.fav_mhz = keyboard_on_focus(Gtk.Entry(placeholder_text="Frequency MHz"), self)
        self.fav_mode = Gtk.DropDown.new_from_strings(["FM", "AM", "WFM", "USB", "LSB"])
        self.fav_notes = keyboard_on_focus(Gtk.Entry(placeholder_text="Notes (offset, tone, who…)"), self)
        save = Gtk.Button(label="Save to favourites")
        save.add_css_class("big")
        save.add_css_class("accent-btn")
        save.connect("clicked", lambda *_: self.on_fav_add(add_btn))
        form = vbox(L("Add a frequency", "card-title"), self.fav_name, self.fav_mhz, self.fav_mode, self.fav_notes,
                    save, spacing=8)
        form.set_size_request(316 if upright.phone else 340, -1)
        for m in ("start", "end", "top", "bottom"):
            getattr(form, f"set_margin_{m}")(12)
        add_btn.set_popover(typing_popover(form))
        return add_btn

    def on_freq_cat(self, key):
        self.freq_cat = key
        self.state["freq_cat"] = key
        self.fill_freqs()

    def fill_freqs(self):
        q = self.freq_search.get_text()
        favs = self.settings.get("fav_freqs", [])
        fav_keys = {(f["name"], round(f["mhz"], 6)) for f in favs}
        rows = freqdb.entries(self.freq_cat, q, favs)
        self.freq_note.set_text(freqdb.CAT_NOTES.get(self.freq_cat, ""))
        self.freq_note.set_hexpand(True)
        self.freq_count.set_text(f"{len(rows)} listed")
        clear(self.freq_list)
        for cats, ch, mhz, mode, bw, notes, action in rows:
            r = Gtk.Box(spacing=12)
            r.add_css_class("freqrow")
            starred = (ch, round(mhz, 6)) in fav_keys
            st = Gtk.Button(icon_name=sym("star-fill" if starred else "star"), valign=Gtk.Align.CENTER,
                            tooltip_text="Remove from favourites" if starred else "Add to favourites")
            st.add_css_class("flat")
            st.add_css_class("star-on" if starred else "star")
            st.connect("clicked", lambda *_, e=(cats, ch, mhz, mode, bw, notes, action): self.on_fav_toggle(e))
            r.append(st)
            r.append(L(ch, "row-title", wrap=True, width_request=COLS[0][1]))
            r.append(L(freqdb.fmt(mhz), "freqval", wrap=False, width_request=COLS[1][1]))
            r.append(L(mode, "body", wrap=True, width_request=COLS[2][1]))
            r.append(L(bw, "body dim", wrap=False, width_request=COLS[3][1]))
            chips = Gtk.Box(spacing=4)
            for c in cats.split():
                if c in CAT_COLOURS and (self.freq_cat == "all" or c != self.freq_cat):
                    chip = L(CAT_LABEL.get(c, c).split(" ")[0], ["catdot", f"cat-{c}"], wrap=False)
                    chips.append(chip)
            r.append(vbox(chips, L(notes, "row-sub"), spacing=4, hexpand=True))
            tune = freqdb.dial(mhz, mode)
            if action in MODES:
                sv = Gtk.Button(label="Bank", tooltip_text="Save to the selected SDR memory bank",
                                valign=Gtk.Align.CENTER)
                sv.add_css_class("big")
                sv.connect("clicked", lambda *_, f=tune, a=action, n=ch, t=notes: self.sdr_quick_save(
                    int(round(f * 1e6)), a, n, t))
                sv.set_size_request(92, -1)
                r.append(sv)
            else:
                r.append(L("", width_request=92))
            if action:
                tip = {"job:ships": "Start AIS decoding (ships on map)", "job:aircraft": "Start ADS-B (aircraft on map)",
                       "job:aprs": "Start APRS receive", "job:sensors": "Start sensor decoding",
                       "job:acars": "Decode ACARS messages", "job:vdl2": "Decode VDL2 messages",
                       "dec:sonde": "Decode weather balloons here", "dec:rds": "Play with station name (RDS)"}.get(
                    action, f"Listen ({action.upper()})")
                b = Gtk.Button(icon_name=sym("play_arrow-fill"), tooltip_text=tip,
                               valign=Gtk.Align.CENTER)
                b.set_size_request(72, -1)
                b.add_css_class("big")
                b.add_css_class("accent-btn" if ":" not in action else "pill")
                b.connect("clicked", lambda *_, a=action, f=tune: self.on_freq_play(f, a))
                r.append(b)
            else:
                r.append(L("", width_request=72))
            if "ham" in cats.split() and action and not action.startswith("job:") and mhz >= 1.8:
                t = Gtk.Button(label="TX", tooltip_text="Use as transmit frequency on the SDR page",
                               valign=Gtk.Align.CENTER)
                t.set_size_request(72, -1)
                t.add_css_class("big")
                t.connect("clicked", lambda *_, f=mhz: self.on_freq_tx(f))
                r.append(t)
            else:
                r.append(L("", width_request=72))
            self.freq_list.append(r)
        if not rows:
            self.freq_list.append(L(f"Nothing matches “{q}”.", "row-sub"))
        with contextlib.suppress(ValueError):       # a frequency: also who has a licence for it near us
            mhz = float(q.strip().replace(",", "."))
            if 0.1 < mhz < 6000 and len(q.strip()) >= 5:
                self.licences(mhz, lambda found: self.add_licences(q, mhz, found))

    def add_licences(self, q, mhz, found):
        if q != self.freq_search.get_text():
            return False
        head = f"Licensed on {mhz:.4f} MHz" if found else f"No licensed station on {mhz:.4f} MHz in the saved lists (amateurs aren't listed)."
        self.freq_list.append(L(head + (", the nearest first (government list, August 2026)" if found else ""), "card-title", margin_top=8))
        for f in found:
            c = f["match"][0]
            mode, listen = datalayers.emission(c.get("emission") or "")
            sides = " and ".join(t for t in ("transmits", "receives") if any(m.get("fn", "").upper() == t[0].upper() + "X" for m in f["match"]))
            r = Gtk.Box(spacing=12)
            r.add_css_class("freqrow")
            r.append(L("", width_request=44))
            r.append(L(f["name"].strip(), "row-title", wrap=True, width_request=COLS[0][1]))
            r.append(L(freqdb.fmt(c["mhz"]), "freqval", wrap=False, width_request=COLS[1][1]))
            r.append(L(mode, "body", wrap=True, width_request=COLS[2][1]))
            r.append(L(f"{c['bw_khz']:g} kHz" if c.get("bw_khz") else "", "body dim", wrap=False, width_request=COLS[3][1]))
            p = f["props"]
            r.append(L(" · ".join(x for x in (units.far(f['dist_km'] * 1000), p.get("location"), p.get("licensee") if p.get("licensee") != f["name"]
                                              else "", sides) if x), "row-sub", hexpand=True))
            show = button("Map", lambda f=f: self.licence_on_map(f), "big")
            show.set_size_request(92, -1)
            r.append(show)
            if listen:
                b = icon_button("play_arrow-fill", f"Listen ({listen.upper()})", "big accent-btn")
                b.connect("clicked", lambda *_, m=c["mhz"], a=listen: self.on_freq_play(m, a))
            else:
                b = L("")
            b.set_size_request(72, -1)
            r.append(b)
            r.append(L("", width_request=72))
            self.freq_list.append(r)
        return False

    def licence_on_map(self, f):
        self.go_page("map")
        self.map.set_center(*f["geom"], max(self.map.zoom, 11))
        self.show_data([f])

    def on_fav_toggle(self, e):
        cats, ch, mhz, mode, bw, notes, action = e
        favs = self.settings.setdefault("fav_freqs", [])
        hit = [f for f in favs if f["name"] == ch and abs(f["mhz"] - mhz) < 1e-6]
        if hit:
            for f in hit:
                favs.remove(f)
            self.toast(f"Removed {ch} from favourites")
        else:
            favs.append({"name": ch, "mhz": mhz, "mode": action or "fm", "mode_txt": mode, "bw": bw, "notes": notes,
                         "cats": " ".join(c for c in cats.split() if c != "fav")})
            self.toast(f"{ch} added to favourites")
        self.save_settings()
        self.fill_freqs()

    def on_fav_add(self, menu_btn):
        name = self.fav_name.get_text().strip()
        try:
            mhz = float(self.fav_mhz.get_text().replace(",", "."))
        except ValueError:
            self.toast("Type the frequency in MHz, e.g. 147.060")
            return
        if not name:
            name = f"{mhz:.4f}"
        mode = MODES[self.fav_mode.get_selected()]
        self.settings.setdefault("fav_freqs", []).append(
            {"name": name, "mhz": mhz, "mode": mode, "notes": self.fav_notes.get_text().strip(),
             "bw": {"fm": "12.5–16 kHz", "am": "8 kHz", "wbfm": "200 kHz"}.get(mode, "2.8 kHz"),
             "cats": "ham" if any(a <= mhz * 1e6 <= b for a, b in sdrtx.HAM_BANDS) else ""})
        self.save_settings()
        for w in (self.fav_name, self.fav_mhz, self.fav_notes):
            w.set_text("")
        menu_btn.popdown()
        self.freq_tabs["fav"].set_active(True)
        self.fill_freqs()
        self.toast(f"{name} saved")

    def on_freq_play(self, mhz, action):
        if action.startswith("dec:"):
            self.go_page(self.DECODE_PAGE)
            self.dec_freq.set_text(f"{mhz:.4f}")
            self.on_decoder(action[4:], True)
            return
        if action.startswith("job:"):
            self.on_sdr_job(action[4:])
            self.toast(f"Starting {action[4:]} receiver — results show on the Map.")
            return
        self.go_page("sdr")
        self.on_listen(int(round(mhz * 1e6)), action)

    def on_freq_tx(self, mhz):
        self.tx_freq.set_text(f"{mhz:.4f}")
        self.go_page(self.TX_PAGE)
        self.toast(f"TX frequency set to {mhz:.4f} MHz" + (" — scroll to Transmit on the SDR page." if self.TX_PAGE == "sdr" else ""))
