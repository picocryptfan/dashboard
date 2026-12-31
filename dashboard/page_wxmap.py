"""The weather on the map: its button, the bar with the time slider, and what the forecast says for a place."""
import time

from gi.repository import GLib, Gtk

import feeds
import wxgrid
import wxlayer
import wxreports
from geo import compass_point
from ui import L, ago, button, dropdown, face, hbox, icon_button, steady, toggle_group, vbox

PLAY_SPEED = 3.0            # forecast hours per second


class WeatherMap:
    def build_wx_button(self):
        self.wx_btn = icon_button("air", "Weather map: wind, gusts, rain, snow and waves", toggle=True)
        self.wx_btn.connect("toggled", lambda b: self.set_layer("wxmap", b.get_active()))
        return self.wx_btn

    def build_wx_bar(self):
        """Bottom of the map: what to show, and when. Call once the other cards at the bottom exist."""
        self.wx_playing, self.wx_waited = False, 0.0
        self.wx_kinds = toggle_group([(k, wxlayer.KINDS[k][0]) for k in wxlayer.ORDER], self.wx_kind(), self.on_wx_kind)
        whose = list(wxgrid.MODELS)
        source = dropdown([wxgrid.MODELS[m][0] for m in whose], whose.index(self.forecast.model),
                          lambda i: self.on_wx_model(whose[i]))
        source.set_tooltip_text("Whose forecast")
        close = icon_button("close", "Close the weather map", "pill")
        close.connect("clicked", lambda *_: self.wx_btn.set_active(False))
        self.wx_play = icon_button("play_arrow-fill", "Play the forecast", "pill")
        self.wx_play.connect("clicked", lambda *_: self.play_weather(not self.wx_playing))
        self.wx_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, self.forecast.days * 24, 0.25)
        self.wx_scale.set_draw_value(False)
        self.wx_scale.set_hexpand(True)
        self.wx_scale.set_size_request(-1, 44)
        self.wx_scale.connect("value-changed", self.on_wx_time)
        self.wx_scale.connect("change-value", self.on_wx_touch)
        self.wx_when = L("Now", "row-title", wrap=False, width_chars=15, xalign=0)
        self.wx_legend = Gtk.DrawingArea(content_height=26, hexpand=True)
        self.wx_legend.set_draw_func(lambda _a, cr, w, h: wxlayer.draw_legend(cr, w, h, self.wx_kind(), self.in_knots()))
        self.wx_note = L("", "row-sub", wrap=False, ellipsize=3)
        now = button("Now", lambda: self.wx_scale.set_value(0), "pill")
        self.wx_bar = vbox(hbox(self.wx_kinds, Gtk.Box(hexpand=True), source, close, spacing=8),
                           hbox(self.wx_play, self.wx_scale, self.wx_when, now, spacing=10),
                           self.wx_legend, self.wx_note, spacing=6, cls="infocard", halign=Gtk.Align.CENTER,
                           valign=Gtk.Align.END, margin_bottom=14, width_request=640, visible=False)
        GLib.timeout_add(1000, steady(self.tick_weather))
        return self.wx_bar

    def wx_kind(self):
        k = self.state.get("wx_kind")
        return k if k in wxlayer.KINDS else "wind"

    def in_knots(self):
        return self.state.get("base") == "marine"

    # ---------------- on / off
    def show_weather(self, on):
        """Switch the weather map on or off (from its button or the layers list)."""
        if self.wx_btn.get_active() != on:
            self.wx_btn.set_active(on)              # comes back here
            return
        self.map.weather.kind = self.wx_kind() if on else None
        self.map.weather.streaks = None
        self.map.animate(on)
        self.wx_bar.set_visible(on)
        if on:
            self.info_rev.set_reveal_child(False)
        else:
            self.play_weather(False)
            self.forecast.show(None)
        self.lift_cards()
        self.tick_weather()
        self.map.queue_draw()

    def on_wx_kind(self, kind):
        if not kind:
            return
        self.state["wx_kind"] = kind
        if self.map.weather.kind:
            self.map.weather.kind = kind
        self.map.weather.streaks = None
        self.wx_legend.queue_draw()
        self.tick_weather()
        self.map.queue_draw()
        self.save_state()

    def on_wx_model(self, model):
        self.state["wx_model"] = model
        self.save_state()
        self.forecast.retry.clear()
        self.forecast.wake.set()
        self.tick_weather()
        self.map.queue_draw()

    # ---------------- time
    def on_wx_touch(self, *_a):
        self.play_weather(False)
        return False

    def on_wx_time(self, scale):
        h = scale.get_value()
        self.map.weather.t = time.time() + h * 3600 if h > 0.12 else None
        self.show_wx_time()
        if self.wx_reports or self.vhf_on_map(self.wx_kind(), self.map.weather.shown_time()):
            self.map.queue_draw()           # those are for a certain time too
        else:
            self.map.show_again()

    def set_wx_days(self, days):
        """More or fewer days are saved ahead from now on; what is missing is fetched the next time there is internet."""
        self.settings["wx_days"] = days
        self.save_settings()
        self.wx_scale.set_range(0, days * 24)
        self.map.queue_draw()
        if hasattr(self, "cm_wx_hours"):
            self.cm_wx_hours.queue_draw()
        self.forecast.wake.set()

    def play_weather(self, on):
        if on and self.wx_scale.get_value() > self.forecast.days * 24 - 1:
            self.wx_scale.set_value(0)
        self.wx_playing = self.map.weather.playing = on
        face(self.wx_play, icon="pause-fill" if on else "play_arrow-fill")

    def step_weather(self, dt):
        """Called for every picture while the weather is on the map."""
        self.wx_waited += dt
        if self.wx_playing and self.wx_waited > 0.045:      # new colours 20 times a second
            h = self.wx_scale.get_value() + min(self.wx_waited, 0.3) * PLAY_SPEED
            self.wx_waited = 0.0
            self.wx_scale.set_value(min(h, self.forecast.days * 24))
            if h >= self.forecast.days * 24:
                self.play_weather(False)

    # ---------------- texts
    def show_wx_time(self):
        h, t = self.wx_scale.get_value(), self.map.weather.shown_time()
        self.wx_when.set_text(time.strftime("%a %H:%M", time.localtime(t)) + (f"  +{h:.0f} h" if h > 0.12 else "  now"))

    def tick_weather(self):
        if not self.map.weather.kind:
            return True
        self.wx_reports = wxreports.current(self)
        self.vhf_load()
        here = (self.map.lat, self.map.lon)
        self.forecast.show(here, self.map.zoom)
        self.wx_legend.queue_draw()         # knots on the marine map
        self.show_wx_time()
        t = self.map.weather.shown_time()
        area, want = self.forecast.area(*here), self.forecast.model
        if not area:
            note = self.forecast.status or ("No forecast saved for this place" + (
                "" if feeds.Online.ok() else ": it needs internet once"))
        elif t > area.times[-1]:
            note = f"The saved forecast ends {time.strftime('%a %H:%M', time.localtime(area.times[-1]))}"
        else:
            m = wxgrid.MODELS[area.model]
            note = f"{m[4] if self.wx_kind() == 'waves' else m[1]}, by Open-Meteo.com · updated {ago(area.fetched)}"
            if area.model != want:
                note = f"{wxgrid.MODELS[want][0]}: {self.forecast.status or 'not saved for this place'} · showing {m[0]}"
        heard = self.vhf_on_map(self.wx_kind(), t)
        if heard:
            when = ago(max(a["cast"]["ts"] for a in heard))
            if self.map.weather.forecast.used:              # beyond what is saved from the internet
                ended = f"saved forecast ends {time.strftime('%a %H:%M', time.localtime(area.times[-1]))}" if area else "none saved here"
                note = f"Heard by radio {when}" + (", amount not said" if self.wx_kind() in ("rain", "snow") else "") + f" · {ended}"
            else:
                note += f" · outlined: heard by radio {when}"
        if self.wx_note.get_text() != note:
            self.wx_note.set_text(note)
        return True

    def wx_text(self, lat, lon):
        """One line of forecast for a place, at the time shown on the map ("" if there is none)."""
        t = self.map.weather.shown_time()
        d = self.forecast.at(lat, lon, t)
        if "wind" not in d:
            return ""
        f, unit = (1 / 1.852, "kn") if self.in_knots() else (1, "km/h")
        parts = [f"wind {compass_point(d['dir'])} {d['wind'] * f:.0f}"
                 + (f", gusts {d['gust'] * f:.0f}" if d.get("gust", 0) > d["wind"] + 5 else "") + f" {unit}"]
        if d.get("rain", 0) >= 0.1:
            parts.append(f"rain {d['rain']:.1f} mm/h")
        if d.get("snow", 0) >= 0.05:
            parts.append(f"snow {d['snow']:.1f} cm/h")
        if "waves" in d:
            parts.append(f"waves {d['waves']:.1f} m" + (f" every {d['period']:.0f} s" if "period" in d else ""))
        when = "" if self.map.weather.t is None else time.strftime("%a %H:%M ", time.localtime(t))
        return (f"{when}forecast: " if when else "Forecast: ") + " · ".join(parts)
