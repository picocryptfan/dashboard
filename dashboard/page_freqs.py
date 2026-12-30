"""Frequency reference page: every useful frequency in order, filterable by category and search, with a button to listen."""

from gi.repository import Gtk

import sdrtx
import upright
from sdr_banks import MODES
from ui import L, keyboard_on_focus, typing_popover, vbox


class FreqPage:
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
