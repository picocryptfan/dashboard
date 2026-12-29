"""Weather page: ECCC alerts, current conditions, hourly chart, forecast, marine, tides, sun & moon."""
import math
import os
import threading
import time
from datetime import datetime, timezone

from gi.repository import GLib, Gtk
import cairo

import feeds
import radio
import search
import units
import wx_world
from geo import compass_point, dist_bearing, km_apart
from icons import FONT, sym
from ui import L, IconLabel, card, clear, esc, hbox, keyboard_on_focus, page_grid, scrolled, spawn, tile, vbox


def moon_phase(ts=None):
    """Return (age_days, illumination 0-1, name)."""
    syn = 29.530588853
    ref = datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc).timestamp()
    age = (((ts or time.time()) - ref) / 86400) % syn
    illum = (1 - math.cos(2 * math.pi * age / syn)) / 2
    names = ["New moon", "Waxing crescent", "First quarter", "Waxing gibbous", "Full moon", "Waning gibbous",
             "Last quarter", "Waning crescent"]
    return age, illum, names[int((age / syn * 8) + 0.5) % 8]


def iso_local(s, fmt="%H:%M"):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone().strftime(fmt)
    except (ValueError, AttributeError):
        return ""


class HourlyChart(Gtk.DrawingArea):
    """24 h: temperature line, precip-chance bars, wind labels."""

    def __init__(self):
        super().__init__(content_height=206, hexpand=True)
        self.hours = []
        self.set_draw_func(self.draw)

    def draw(self, area, cr, w, h):
        hrs = [x for x in self.hours if x.get("temp") is not None]
        if len(hrs) < 2:
            cr.set_source_rgba(1, 1, 1, 0.5)
            cr.select_font_face(FONT)
            cr.set_font_size(15)
            cr.move_to(10, h / 2)
            cr.show_text("No hourly forecast yet (needs internet once).")
            return
        top, bot, left, right = 28, 68, 14, 14
        temps = [x["temp"] for x in hrs]
        lo, hi = min(temps) - 1, max(temps) + 1
        n = len(hrs)
        step = (w - left - right) / (n - 1)
        X = lambda i: left + i * step  # noqa: E731
        Y = lambda t: top + (hi - t) / (hi - lo) * (h - top - bot)  # noqa: E731
        # precip bars
        for i, x in enumerate(hrs):
            p = x.get("pop") or 0
            if p:
                bh = (h - top - bot) * p / 100
                cr.set_source_rgba(0.38, 0.65, 0.98, 0.28)
                cr.rectangle(X(i) - step * 0.35, h - bot - bh, step * 0.7, bh)
                cr.fill()
        # 0 °C line
        if lo < 0 < hi:
            cr.set_source_rgba(0.4, 0.75, 1, 0.35)
            cr.set_dash([4, 4])
            cr.set_line_width(1)
            cr.move_to(left, Y(0)); cr.line_to(w - right, Y(0)); cr.stroke()
            cr.set_dash([])
        # temp line
        grad = cairo.LinearGradient(0, top, 0, h - bot)
        grad.add_color_stop_rgba(0, 1, 0.67, 0.25, 0.35)
        grad.add_color_stop_rgba(1, 1, 0.67, 0.25, 0.0)
        cr.move_to(X(0), Y(temps[0]))
        for i, t in enumerate(temps):
            cr.line_to(X(i), Y(t))
        cr.line_to(X(n - 1), h - bot); cr.line_to(X(0), h - bot); cr.close_path()
        cr.set_source(grad)
        cr.fill()
        cr.set_source_rgb(1, 0.67, 0.25)
        cr.set_line_width(3)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        for i, t in enumerate(temps):
            (cr.move_to if i == 0 else cr.line_to)(X(i), Y(t))
        cr.stroke()
        cr.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        every = max(1, int(round(n / 8)))
        for i, x in enumerate(hrs):
            if i % every:
                continue
            cr.set_source_rgb(1, 1, 1)
            cr.set_font_size(14)
            s = f"{x['temp']:.0f}°"
            e = cr.text_extents(s)
            cr.move_to(X(i) - e.width / 2, Y(x["temp"]) - 8)
            cr.show_text(s)
            cr.set_source_rgba(1, 1, 1, 0.55)
            cr.set_font_size(12.5)
            s = iso_local(x["time"], "%H")
            e = cr.text_extents(s)
            cr.move_to(X(i) - e.width / 2, h - bot + 16)
            cr.show_text(s + "h")
            if x.get("wind") is not None:
                cr.set_source_rgba(0.6, 0.85, 1, 0.8)
                for s, dy in ((f"{x.get('dir') or ''} {x['wind']}".strip(), 33), (f"g {x['gust']}" if x.get("gust") else "", 48)):
                    e = cr.text_extents(s)
                    cr.move_to(min(max(0, X(i) - e.width / 2), w - e.width - 2), h - bot + dy)
                    cr.show_text(s)
        cr.set_source_rgba(1, 1, 1, 0.45)
        cr.set_font_size(12)
        cr.move_to(left, h - 4)
        cr.show_text("Wind and gusts (g) in km/h · blue bars: chance of precipitation")


class TideChart(Gtk.DrawingArea):
    """Tide curve from high/low predictions (cosine interpolation), now-line."""

    def __init__(self):
        super().__init__(content_height=150, hexpand=True)
        self.events = []
        self.set_draw_func(self.draw)

    def draw(self, area, cr, w, h):
        ev = self.events
        if len(ev) < 2:
            return
        now = time.time()
        t0, t1 = now - 3 * 3600, now + 33 * 3600
        pts = [(e[0].timestamp(), e[1], e[2]) for e in ev]
        lo = min(p[1] for p in pts) - 0.1
        hi = max(p[1] for p in pts) + 0.1
        top, bot = 22, 22
        X = lambda t: (t - t0) / (t1 - t0) * w  # noqa: E731
        Y = lambda v: top + (hi - v) / (hi - lo) * (h - top - bot)  # noqa: E731

        def level(t):
            for a, b in zip(pts, pts[1:]):
                if a[0] <= t <= b[0]:
                    f = (t - a[0]) / (b[0] - a[0])
                    return a[1] + (b[1] - a[1]) * (1 - math.cos(math.pi * f)) / 2
            return None
        path = []
        t = t0
        while t <= t1:
            v = level(t)
            if v is not None:
                path.append((X(t), Y(v)))
            t += 900
        if len(path) < 2:
            return
        cr.move_to(path[0][0], h)
        for x, y in path:
            cr.line_to(x, y)
        cr.line_to(path[-1][0], h); cr.close_path()
        cr.set_source_rgba(0.2, 0.55, 0.95, 0.3)
        cr.fill()
        cr.set_source_rgb(0.4, 0.75, 1)
        cr.set_line_width(2.5)
        for i, (x, y) in enumerate(path):
            (cr.move_to if i == 0 else cr.line_to)(x, y)
        cr.stroke()
        cr.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(13)
        for t, v, kind in pts:
            if t0 <= t <= t1:
                x, y = X(t), Y(v)
                cr.set_source_rgb(1, 1, 1)
                s = f"{time.strftime('%H:%M', time.localtime(t))} {v:.1f}m"
                e = cr.text_extents(s)
                cr.move_to(min(max(2, x - e.width / 2), w - e.width - 2), y - 7 if kind.upper().startswith("H") else y + 16)
                cr.show_text(s)
        x = X(now)
        cr.set_source_rgb(1, 0.67, 0.25)
        cr.set_line_width(2)
        cr.move_to(x, 0); cr.line_to(x, h); cr.stroke()
        cr.set_font_size(12)
        cr.move_to(x - cr.text_extents("now").width - 5, h - 6)
        cr.show_text("now")
        # midnight markers
        cr.set_source_rgba(1, 1, 1, 0.35)
        lt = time.localtime(now)
        mid = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + 1, 0, 0, 0, 0, 0, -1))
        if t0 < mid < t1:
            cr.set_dash([3, 4]); cr.set_line_width(1)
            cr.move_to(X(mid), 0); cr.line_to(X(mid), h); cr.stroke(); cr.set_dash([])
            cr.move_to(X(mid) + 4, h - 6)
            cr.show_text(time.strftime("%a", time.localtime(mid + 60)))


class WeatherPage:
    WEATHER_PAGES = ("weather",)            # the second layout has more (cm_weather.py)

    def build_weather_page(self):
        g = page_grid()
        self.w_alerts = vbox(spacing=10)
        g.attach(vbox(self.build_wx_place(), self.w_alerts, spacing=10), 0, 0, 2, 1)
        # current
        self.w_temp = L("—", "value-xl", wrap=False)
        self.w_cond = L("", "value-m")
        self.w_feel = L("", "body dim")
        t1, self.w_wind, _ = tile("Wind", "—", "km/h")
        t2, self.w_hum, _ = tile("Humidity", "—", "%")
        t3, self.w_pres, self.w_tend = tile("Pressure", "—", "kPa")
        self.w_station = L("", "row-sub")
        g.attach(card("Now", hbox(self.w_temp, vbox(self.w_cond, self.w_feel, spacing=2, valign=Gtk.Align.CENTER), spacing=18),
                      hbox(t1, t2, t3), self.w_station, icon="device_thermostat"),
                 0, 1, 1, 1)
        self.w_chart = HourlyChart()
        g.attach(card("Next 24 hours", self.w_chart, icon="schedule"), 1, 1, 1, 1)
        self.w_fc = vbox(spacing=10)
        g.attach(card("Forecast", self.w_fc, icon="partly_cloudy_day"), 0, 2, 1, 2)
        self.w_marine = vbox(spacing=8)
        g.attach(card("Marine forecast", self.w_marine, icon="sailing"), 1, 2, 1, 1)
        self.w_tide_chart = TideChart()
        self.w_tide = L("", "body")
        g.attach(card("Tides", self.w_tide_chart, self.w_tide, icon="water"), 1, 3, 1, 1)
        g.attach(self.build_vhf_card(), 0, 4, 2, 1)
        self.w_sun = L("", "body")
        g.attach(card("Sun & moon", self.w_sun, icon="wb_twilight"), 0, 5, 1, 1)
        self.w_status = L("", "row-sub")
        g.attach(card("Source", self.w_status, icon="cloud"), 1, 5, 1, 1)
        self._wx_seen = None
        return scrolled(g)

    # ------------------------------------------------------------------ for which place
    def build_wx_place(self):
        """The line on top: which place the weather is for, the way back to the GPS position, and the search for others."""
        self.w_place = L("", "value-m", ellipsize=3)
        self.w_place_sub = L("", "row-sub", ellipsize=3)
        self.w_gps = Gtk.ToggleButton(child=IconLabel("my_location", "My GPS position"), active=not self.state.get("wx_place"))
        self.w_gps.add_css_class("pill")
        self.w_gps.connect("clicked", lambda *_: self.set_wx_place(None))
        self.w_entry = keyboard_on_focus(Gtk.SearchEntry(placeholder_text="Weather somewhere else…", width_request=300), self)
        self.w_entry.set_search_delay(150)
        self.w_entry.connect("search-changed", self.on_wx_typed)
        self.w_entry.connect("activate", lambda *_: self.w_hints.get_row_at_index(0) and self.pick_wx_place(self.w_hints.get_row_at_index(0)))
        self.w_entry.connect("stop-search", lambda *_: self.leave_wx_search())
        focus = Gtk.EventControllerFocus()
        focus.connect("enter", lambda *_: self.on_wx_typed())
        self.w_entry.add_controller(focus)
        self.w_hints = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, visible=False, can_focus=False)
        self.w_hints.add_css_class("rows")
        self.w_hints.connect("row-activated", lambda _l, r: self.pick_wx_place(r))
        self.w_finder, self.w_typed, self.w_town = None, 0, (None, "", "")
        top = hbox(Gtk.Image(icon_name=sym("location_on"), pixel_size=24), vbox(self.w_place, self.w_place_sub, spacing=1, hexpand=True, valign=Gtk.Align.CENTER),
                   self.w_gps, self.w_entry, spacing=12)
        return vbox(top, self.w_hints, spacing=4, cls="card")

    def on_wx_typed(self, *_):
        text = self.w_entry.get_text().strip()
        self.w_typed += 1
        if len(text) < 2:
            self.show_wx_hints(self.w_typed, [] if text or not (self.w_entry.has_focus() or self.w_entry.get_focus_child())
                               else self.state.get("wx_places", [])[:5])
            return
        if self.w_finder is None:
            self.w_finder = search.Newest(self.find_wx_place)
        self.w_finder.ask((self.w_typed, text, self.home()))

    def find_wx_place(self, job):
        """First what the offline maps know, at once; then the towns of the whole world, when there is internet."""
        n, text, here = job
        near = search.regions(text, here)
        GLib.idle_add(self.show_wx_hints, n, near)
        if len(text) < 3 or n != self.w_typed or not feeds.Online.ok():
            return
        try:
            far = [p for p in wx_world.places(text) if not any(abs(p["lat"] - r["lat"]) < 0.1 and abs(p["lon"] - r["lon"]) < 0.1 for r in near)]
        except (OSError, ValueError, KeyError):
            return
        GLib.idle_add(self.show_wx_hints, n, near[:3] + far[:5])

    def show_wx_hints(self, n, found):
        if n == self.w_typed:
            clear(self.w_hints)
            for r in found:
                self.w_hints.append(self.hint_row("place", r))
            self.w_hints.set_visible(bool(found))
        return False

    def pick_wx_place(self, r):
        o = r.item[1]
        self.set_wx_place({k: o.get(k) for k in ("title", "region", "lat", "lon", "type", "icon", "cc")})

    def leave_wx_search(self):
        self.w_typed += 1
        self.w_hints.set_visible(False)
        if self.w_entry.has_focus() or self.w_entry.get_focus_child():
            self.w_gps.grab_focus()
            if self.settings.get("auto_keyboard", True) and not self.testing:
                spawn([os.path.expanduser("~/.local/bin/tabkeys-hide")])

    def set_wx_place(self, place):
        """place: a search result, or None for where the GPS says we are."""
        self.state["wx_place"] = place
        if place:
            old = [p for p in self.state.get("wx_places", []) if (p["lat"], p["lon"]) != (place["lat"], place["lon"])]
            self.state["wx_places"] = [place, *old][:5]
        self.save_state()
        self.w_entry.set_text("")
        self.leave_wx_search()
        self.w_gps.set_active(not place)
        self.refresh_weather()

    def name_wx_place(self, place, pos):
        """Title and small print of the line on top."""
        at = f"{abs(pos[0]):.3f}°{'N' if pos[0] >= 0 else 'S'} {abs(pos[1]):.3f}°{'W' if pos[1] < 0 else 'E'}"
        if place:
            d, b = dist_bearing(*self.home(), *pos)
            name, sub = place["title"], " · ".join(x for x in (place.get("region"), f"{units.far(d * 1000)} {compass_point(b)} of you" if self.me or self.state.get("last_me") else "", at) if x)
        else:
            where = "Where you are now, by GPS" if self.me and not self.gps_lost else "Your last known position, no GPS at the moment" if self.state.get("last_me") else "No GPS yet. Choose your place"
            if self.w_town[0] is None or km_apart(*self.w_town[0], *pos) > 0.5:         # looked up again only after moving
                before, self.w_town = self.w_town, (pos, *(self.w_town[1:] if self.w_town[1] else (at, "")))

                def look():                 # up to half a second while the disk is busy: not on the screen's thread
                    try:
                        t = search.town_at(*pos)
                    except Exception:
                        t = None
                    GLib.idle_add(lambda: found(t) and False)

                def found(t):
                    if self.w_town[0] == pos:
                        self.w_town = pos, t[0] if t else at, f"{units.far(t[1] * 1000)} from the centre" if t and t[1] >= 2 else ""
                        if not self.state.get("wx_place"):
                            self.name_wx_place(None, pos)
                if before[0] is None and self.testing:
                    found(search.town_at(*pos))
                    return
                threading.Thread(target=look, daemon=True).start()
            name = self.w_town[1]
            sub = " · ".join(x for x in (where, self.w_town[2], at if name != at else "") if x)
            if self.stack.get_visible_child_name() != "tides":           # those are worked out for where we are
                name, sub = self.wx_from_afar(pos) or (name, sub)
        self.w_place.set_text(f"Weather for {name}")
        self.w_place_sub.set_text(sub)

    def wx_from_afar(self, pos):
        """(name, small print) of the place the saved forecast is for, as long as that is not where we are."""
        if not self.weather.away(*pos):
            return None
        d = self.weather.data
        km, b = dist_bearing(*pos, d["lat"], d["lon"])
        return ((d.get("city") or {}).get("name") or "Another place",
                f"{units.far(km * 1000)} {compass_point(b)} of you, saved {time.strftime('%H:%M' if self.weather.age_h() < 12 else '%A %H:%M', time.localtime(d['fetched']))}. The forecast for here comes with internet.")

    def refresh_weather(self):
        place = self.state.get("wx_place")
        pos = (place["lat"], place["lon"]) if place else self.home()
        self.name_wx_place(place, pos)
        self.w_gps.set_active(not place)
        d, status = self.weather.data, self.weather.status
        if place:
            k = self.weather.key(*pos)
            if self.wx_home()[:2] == pos and d.get("fetched") and self.weather.key(d["lat"], d["lon"]) == k:
                problem = None                      # without GPS it is our own weather, kept up to date anyway
            else:
                self.weather.look(*pos, place.get("cc") or "", ", ".join(x for x in (place["title"], place.get("region")) if x))
                d = self.weather.elsewhere.get(k) or {}
                problem = self.weather.looking.get(k)
            status = "fetching" if problem == "" else problem or time.strftime("updated %H:%M", time.localtime(d.get("fetched", 0)))
        alerts = self.weather.alerts(d)
        seen = d.get("fetched"), len(alerts), pos if place else bool(self.weather.away(*pos)), self.weather.age_h(d) >= 3
        if seen != self._wx_seen:
            self._wx_seen = seen
            self.fill_weather(d, alerts)
        self.fill_tides_sun(pos)
        self.refresh_vhf()
        age = self.weather.age_h(d)
        self.w_status.set_text(
            f"{d.get('source') or 'Environment Canada'} · {status}"
            + (f" · last update {age:.0f} h ago" if d and age >= 1 else "")
            + ("\nOffline: this is the saved forecast." if d and age >= 1 and not feeds.Online.ok() else "")
            + ("" if d else "\nNo forecast saved yet — it downloads automatically when online.")
            + "\nTides: Canadian Hydrographic Service and NOAA, saved 7 days ahead.")

    @staticmethod
    def alert_where(a):
        return f"{a['area']} · until {iso_local(a['expires'], '%a %H:%M')}" + ("" if a["here"] else " · nearby, not your exact spot")

    @staticmethod
    def alert_card(kind, title, sub, inside):
        cls = kind if kind in ("warning", "watch", "statement", "advisory") else "statement"
        exp = Gtk.Expander(child=inside)
        exp.set_label_widget(vbox(IconLabel("warning" if cls in ("warning", "watch") else "info", title, "alert-name"), L(sub, "row-sub"), spacing=2))
        return vbox(exp, cls=f"alertcard {cls}")

    @staticmethod
    def marine_rows(m):
        """The forecast for one marine area."""
        out = []
        out.append(L(esc(m["zone"] or ""), "value-m", markup=True))
        for w in dict.fromkeys(m.get("warnings", [])):      # each once
            out.append(IconLabel("warning", w, "alert-name poor", wrap=True))
        for r in m.get("regular", []):
            parts = [r.get(k) for k in ("wind", "weather", "air", "freezing") if r.get(k)]
            where = f" ({r['part']})" if r.get("part") else ""
            out.append(L(f"<b>{esc((r.get('period') or '').rstrip('.') + where)}</b> {esc(' '.join(parts))}",
                                   "body", markup=True))
        for wv in m.get("waves", [])[:2]:
            where = f" <span alpha='60%'>({esc(wv['name'])})</span>" if wv.get("name") else ""
            out.append(L(f"<b>Waves</b> {esc(wv['text'] or '')}{where}", "body", markup=True))
        later = {}                  # part of the zone -> its days; parts with the same forecast together
        for e in m.get("extended", []):
            later.setdefault(e.get("part") or "", []).append(f"<b>{esc(e['name'])}</b> {esc(e['text'])}")
        same = {}
        for where, days in later.items():
            same.setdefault(" · ".join(days), []).append(where)
        for days, where in same.items():
            head = f"<b>{esc(', '.join(where).capitalize())}:</b> " if len(same) > 1 else ""
            out.append(L(head + days, "body dim", markup=True))
        return out

    def fill_weather(self, d, alerts):
        clear(self.w_alerts)
        clear(self.w_fc)
        if not d.get("city"):           # nothing (yet) for this place: not the numbers of another one
            for lb in (self.w_temp, self.w_wind, self.w_hum, self.w_pres):
                lb.set_text("—")
            self.w_cond.set_text("No weather report" if d else "")
            self.w_feel.set_text("")
            self.w_station.set_text("The weather service has no station or forecast near there." if d else "")
            self.w_chart.hours = []
            self.w_chart.queue_draw()
        far = [a for a in alerts if not a["here"]]
        for a in alerts:
            if a["here"] or len(far) == 1:
                self.w_alerts.append(self.alert_card(a["type"], (a["name"] or "").title(), self.alert_where(a), L(a["text"], "body", margin_top=6)))
        if len(far) > 1:                # the neighbours' alerts share one card, so the weather itself stays in view
            inside = vbox(spacing=12, margin_top=8)
            for a in far:
                inside.append(vbox(L((a["name"] or "").title(), "row-title"), L(self.alert_where(a), "row-sub"), L(a["text"], "body"),
                                   spacing=3))
            kinds = ", ".join(dict.fromkeys((a["name"] or "").title() for a in far))
            worst = next((k for k in ("warning", "watch", "advisory") if any(a["type"] == k for a in far)), "statement")
            self.w_alerts.append(self.alert_card(worst, f"{len(far)} alerts nearby", kinds, inside))
        city = d.get("city")
        if city:
            n = city["now"]
            self.w_temp.set_text(f"{n['temp']:.0f}°" if n.get("temp") is not None else "—")
            self.w_cond.set_text(n.get("cond") or "")
            feel = n.get("chill") if n.get("chill") is not None else n.get("humidex")
            self.w_feel.set_text(" · ".join(t for t in (f"Feels like {feel}°" if feel is not None else "",
                                                        f"Dew point {n['dew'] + 0.0:.0f}°".replace(" -0°", " 0°") if n.get("dew") is not None else "") if t))
            self.w_wind.set_text(f"{n.get('dir') or ''} {n['wind']}" + (f" g{n['gust']}" if n.get("gust") else "")
                                 if n.get("wind") is not None else "—")
            self.w_hum.set_text(str(n.get("hum") if n.get("hum") is not None else "—"))
            self.w_pres.set_text(f"{n['kpa']:.1f}" if n.get("kpa") else "—")
            self.w_tend.set_text(f"kPa {({'rising': '↑', 'falling': '↓', 'steady': '→'}).get(n.get('tend'), '')}")
            self.w_station.set_text(f"{n.get('station') or city['name']} · observed {iso_local(n.get('time'))}"
                                    f" · forecast for {city['name']}"
                                    + (f" ({units.far(city['km'] * 1000)})" if city.get("km") else ""))
            self.w_chart.hours = city.get("hourly", [])
            self.w_chart.queue_draw()
            for p in city.get("periods", [])[:10]:
                t = p.get("temp")
                head = hbox(L(esc(p["name"]), "value-m", markup=True, hexpand=True),
                            L(f"{'↑' if p.get('cls') == 'high' else '↓'} {t}°" if t is not None else "",
                              "value-m accent" if p.get("cls") == "high" else "value-m cyan", wrap=False))
                self.w_fc.append(vbox(head, L(esc(p.get("text") or ""), "body dim", markup=True), spacing=2))
        clear(self.w_marine)
        for m in d.get("marine", []):
            for w in self.marine_rows(m):
                self.w_marine.append(w)
        if not d.get("marine"):
            self.w_marine.append(L("No marine forecast area nearby." if d else "", "body dim"))

    def fill_tides_sun(self, pos):
        t = self.tides.summary(*pos)
        if t and t[1] > 150:            # inland, or not fetched yet: a tide far away is of no use
            self.w_tide_chart.events = []
            self.w_tide_chart.queue_draw()
            self.w_tide.set_text("No tide station within 150 km has saved predictions.")
            t = None
        now = datetime.now(timezone.utc)
        fut = [e for e in t[2] if e[0] > now][:4] if t else []
        self.w_tide_chart.events = t[2] if fut else []
        self.w_tide_chart.queue_draw()
        if fut:
            stn, dist, _ = t
            self.w_tide.set_markup(f"<b>{esc(stn['name'])}</b> · {units.far(dist * 1000)} away\n" + "   ".join(
                f"{e[2].title()} <b>{time.strftime('%a %H:%M', time.localtime(e[0].timestamp()))}</b> {e[1]:.1f} m"
                for e in fut))
        elif t or not self.tides.preds:
            self.w_tide.set_text("The saved tide predictions have run out. New ones download when online." if t
                                 else "Downloading tide predictions (needs internet once).")
        ev = radio.sun_events(*pos)
        hm = lambda x: time.strftime("%H:%M", time.localtime(x)) if x else "--:--"  # noqa: E731
        dec, sub = radio.sun_position()
        el = radio.sun_elevation(*pos, dec, sub)
        dl = (ev["sunset"] - ev["sunrise"]) / 3600 if ev["sunset"] and ev["sunrise"] else 0
        age, ill, name = moon_phase()
        self.w_sun.set_markup(
            f"Sun <b>{hm(ev['sunrise'])}</b> – <b>{hm(ev['sunset'])}</b>  ·  daylight {int(dl)} h {int(dl % 1 * 60):02d} min\n"
            f"First light {hm(ev['dawn'])} · last light {hm(ev['dusk'])} · sun now {el:+.0f}°\n"
            f"{name} · {ill * 100:.0f}% lit · {age:.0f} days old")
