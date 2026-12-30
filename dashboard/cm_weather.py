"""The weather section: Forecast, Marine, Tides and light, Warnings. The map of the weather is a layer of the map.

page_weather.py and page_vhf.py fetch and fill in; here are the pages, and the drawings in this layout's colours.
"""
import math
import re
import time
from datetime import datetime

import cairo
from gi.repository import Gtk

import feeds
import hazards
import look
import radio
import units
import upright
from cm_map import css, kids, take
from cm_coast import CoastPage
from cm_radio import block, column, fitted, sheet
from icons import sym
from look import write
from page_weather import HourlyChart, TideChart, iso_local, moon_phase
from ui import L, clear, hbox, typing_popover, vbox
from upright import Columns, not_on_phones, see, widths

WINDS = {p: i * 22.5 for i, p in enumerate("N NNE NE ENE E ESE SE SSE S SSW SW WSW W WNW NW NNW".split())}
NAMES = dict(zip(("N", "NE", "E", "SE", "S", "SW", "W", "NW"), ("North", "Northeast", "East", "Southeast", "South", "Southwest", "West", "Northwest")))
SIGNS = (("thunder", "thunderstorm"), ("flurr", "weather_snowy"), ("snow", "weather_snowy"), ("ice", "weather_snowy"), ("freezing", "weather_snowy"), ("rain", "rainy"), ("shower", "rainy"),
         ("drizzle", "rainy"), ("fog", "foggy"), ("mist", "foggy"), ("clearing", "partly_cloudy_day"), ("mix", "partly_cloudy_day"), ("partly", "partly_cloudy_day"),
         ("few clouds", "partly_cloudy_day"), ("mainly sunny", "partly_cloudy_day"), ("cloud", "cloud"), ("sun", "sunny"), ("clear", "sunny"))
STRONG = 60             # km/h: gusts from here on in the colour of caution


def sign(words, night=False):
    s = next((i for k, i in SIGNS if k in (words or "").lower()), "cloud")
    return "bedtime" if night and s in ("sunny", "partly_cloudy_day") else s


def nights(pos, t0, t1):
    """[(sunset, sunrise)] between two times, for the darker ground."""
    out, day, last = [], t0 - 86400, None
    while day < t1 + 86400:
        ev = radio.sun_events(*pos, day)
        if last and ev["sunrise"]:
            out.append((last, ev["sunrise"]))
        last = ev["sunset"]
        day += 86400
    return [(max(a, t0), min(b, t1)) for a, b in out if b > t0 and a < t1]


def falls(words):
    """What the bars stand for, from the words of the hours that have one."""
    words = [re.sub(r"snow showers?", "snow", (w or "").lower()) for w in words]
    snow, rain = (any(re.search(p, w) for w in words) for p in (r"snow|flurr|blizzard|ice pellets", r"rain|shower|drizzle|storm"))
    return "Chance" if snow == rain else "Snow" if snow else "Rain"


class Hours(HourlyChart):
    """The hours ahead: temperature, chance of rain or snow, wind and gusts, the nights darker."""

    def __init__(self):
        super().__init__()
        self.set_content_height(250)
        self.set_vexpand(True)
        self.pos = None

    def draw(self, area, cr, w, h):
        hours = [dict(x, t=datetime.fromisoformat(x["time"].replace("Z", "+00:00")).timestamp()) for x in self.hours if x.get("temp") is not None]
        ink, ink2, info, caution = (look.rgb(k) for k in ("ink", "ink2", "info", "caution"))
        if len(hours) < 3:
            write(cr, "The hourly forecast comes with the next update.", w / 2, h / 2, ink2, 17 if w > 350 else 15)
            return
        left, right = 52, 10
        t0, t1 = hours[0]["t"], hours[-1]["t"]

        def X(t):
            return left + (t - t0) / (t1 - t0) * (w - left - right)
        foot = h - 74                       # below it the wind
        base = foot - 6                     # the bars stand on it
        top, low = 56, base - (78 if max(x.get("pop") or 0 for x in hours) > 70 else 62)       # the figure above the highest bar needs its place
        if self.pos:
            for a, b in nights(self.pos, t0, t1):
                cr.set_source_rgba(*ink2, 0.13)
                cr.rectangle(X(a), 26, X(b) - X(a), h - 26)
                cr.fill()
        temps = [x["temp"] for x in hours]
        lo, hi = min(temps), max(temps)
        lo, hi = (lo - 1, hi + 1) if hi - lo < 4 else (lo, hi)

        def Y(v):
            return top + (hi - v) / (hi - lo) * (low - top)
        step = next((s for s in ((5, 10) if hi - lo > 6 else (2, 5)) if s / (hi - lo) * (low - top) >= 16), 20)         # the lines stand far enough apart for their figures
        v = math.ceil(lo / step) * step
        while v <= hi:
            cr.set_source_rgba(*ink, 0.5 if v == 0 else 0.22)
            cr.set_dash([6, 5] if v == 0 else [])
            cr.set_line_width(1)
            cr.move_to(left, Y(v))
            cr.line_to(w - right, Y(v))
            cr.stroke()
            write(cr, f"{v:.0f}°".replace("-", "−"), left - 8, Y(v) + 5, ink2, 15, True, 1)
            v += step
        cr.set_dash([])
        each = (w - left - right) / (len(hours) - 1)
        for x in hours:
            if x.get("pop"):
                cr.set_source_rgb(*info)
                a, b = max(left, X(x["t"]) - each * 0.42), min(w - right, X(x["t"]) + each * 0.42)
                cr.rectangle(a, base - 54 * x["pop"] / 100, b - a, 54 * x["pop"] / 100)
                cr.fill()
        if any(x.get("pop") for x in hours):
            most, cold = max(x.get("pop") or 0 for x in hours), min(hours, key=lambda x: x["temp"])
            x, y = max(left + 12, min(w - 20, X(cold["t"]))), base - 54 * most / 100 - 6
            there = [max(left + 16, min(w - 24, X(x["t"]))) for x in hours if x.get("pop") == most]
            at = there[0]
            if abs(y - Y(cold["temp"]) - 22) < 18 and abs(at - x) < 40:         # the lowest temperature is written there: another hour with the same chance, or beside it
                at = next((a for a in there if abs(a - x) >= 40), x + 40 if x + 64 < w else x - 40)
            write(cr, f"{most}%", at, y, info, 15)
            write(cr, falls(x.get("cond") for x in hours if x.get("pop")), left - 8, base - 18, info, 14, True, 1)
        cr.set_source_rgba(*ink, 0.45)
        cr.rectangle(left, base, w - left - right, 1)
        cr.fill()
        for x in hours:                     # midnight
            if time.localtime(x["t"]).tm_hour == 0:
                cr.rectangle(X(x["t"]), 0, 2, h)
                cr.fill()
        cr.set_source_rgb(*ink)
        cr.set_line_width(3)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        for i, x in enumerate(hours):
            (cr.line_to if i else cr.move_to)(X(x["t"]), Y(x["temp"]))
        cr.stroke()
        for want in (max(hours, key=lambda x: x["temp"]), *([min(hours, key=lambda x: x["temp"])] if max(temps) > min(temps) else [])):
            x, y = X(want["t"]), Y(want["temp"])
            cr.set_source_rgb(*ink)
            cr.arc(x, y, 4, 0, 2 * math.pi)
            cr.fill()
            write(cr, f"{want['temp']:.0f}°".replace("-", "−"), max(left + 12, min(w - 20, x)), y - 11 if want["temp"] == max(temps) else y + 22, ink, 18)
        write(cr, "Wind", left - 8, h - 24, ink2, 14, True, 1)
        write(cr, "Gusts", left - 8, h - 6, ink2, 14, True, 1)
        for i in range(0, len(hours), 3):
            x = hours[i]
            at = max(left + 14, min(w - right - 14, X(x["t"])))
            if i == 3 and at - left - 14 <= 34:     # on a phone "Now" and its wind need the room of the next one
                continue
            write(cr, "Now" if i == 0 and abs(x["t"] - time.time()) < 5400 else time.strftime("%H", time.localtime(x["t"])), at, 17, ink if i == 0 else ink2, 15)
            if x.get("wind") is None:
                continue
            if x.get("dir") in WINDS:       # an arrow with the wind
                cr.save()
                cr.translate(at, foot + 17)
                cr.rotate(math.radians(WINDS[x["dir"]] + 180))
                cr.new_path()
                for a, b in ((0, -10), (6.5, 8), (0, 4), (-6.5, 8)):
                    cr.line_to(a, b)
                cr.close_path()
                cr.set_source_rgb(*ink)
                cr.fill()
                cr.restore()
            write(cr, f"{x['wind']}", at, h - 23, ink, 17)
            if x.get("gust"):
                write(cr, f"{x['gust']}", at, h - 6, caution if x["gust"] >= STRONG else ink2, 14)


class Dial(Gtk.DrawingArea):
    """Where the wind comes from, on a compass card with its speed in the middle."""

    def __init__(self):
        super().__init__(content_height=172, content_width=172)
        self.wind = None                    # direction, speed, gusts
        self.set_draw_func(self.draw)

    def show(self, wind):
        if wind != self.wind:
            self.wind = wind
            self.queue_draw()

    def draw(self, area, cr, w, h):
        ink, ink2 = look.rgb("ink"), look.rgb("ink2")
        r, cx, cy = min(w, h) / 2 - 3, w / 2, h / 2
        cr.set_source_rgba(*ink, 0.55)
        cr.set_line_width(1.5)
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.stroke()
        for d in range(0, 360, 15):
            s, c = math.sin(math.radians(d)), math.cos(math.radians(d))
            cr.move_to(cx + r * s, cy - r * c)
            n = r - (9 if d % 45 == 0 else 5)
            cr.line_to(cx + n * s, cy - n * c)
        cr.stroke()
        for d, t in ((0, "N"), (90, "E"), (180, "S"), (270, "W")):
            write(cr, t, cx + (r - 19) * math.sin(math.radians(d)), cy - (r - 19) * math.cos(math.radians(d)) + 5, ink2, 15)
        if not self.wind:
            return
        way, speed, gust = self.wind
        cr.select_font_face("Barlow Condensed", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(52)
        t = str(speed)
        cr.set_source_rgb(*ink)
        cr.move_to(cx - cr.text_extents(t).x_advance / 2, cy + (12 if gust else 18))
        cr.show_text(t)
        if gust:
            write(cr, f"gusts {gust}", cx, cy + 34, look.rgb("caution") if gust >= STRONG else ink2, 16)
        if way in WINDS:
            cr.translate(cx, cy)
            cr.rotate(math.radians(WINDS[way]))
            cr.new_path()
            cr.move_to(0, -r + 15)
            cr.line_to(10, -r)
            cr.line_to(-10, -r)
            cr.close_path()
            cr.set_source_rgb(*ink)
            cr.fill()


class Tides(TideChart):
    """Two days of tide: the curve with its highs and lows, the nights darker, and where it stands now."""
    HOURS = 48

    def __init__(self):
        super().__init__()
        self.set_content_height(250)
        self.set_vexpand(True)
        self.pos = None

    def draw(self, area, cr, w, h):
        ink, ink2, info = look.rgb("ink"), look.rgb("ink2"), look.rgb("info")
        now = time.time()
        t0, t1 = now - 3 * 3600, now + (self.HOURS - 3) * 3600
        pts = [(e[0].timestamp(), e[1], e[2]) for e in self.events]
        near = [p for p in pts if t0 - 40000 <= p[0] <= t1 + 40000]
        if len(near) < 2:
            write(cr, "No tide predictions are saved for this place.", w / 2, h / 2, ink2, 17)
            return
        lo, hi = min(0, *(p[1] for p in near)), max(p[1] for p in near)
        left, top, foot, narrow = 44, 40, h - 34, w < 500

        def X(t):
            return left + (t - t0) / (t1 - t0) * (w - left - 8)

        def Y(v):
            return top + (hi - v) / (hi - lo or 1) * (foot - top - 24)
        if self.pos:
            for a, b in nights(self.pos, t0, t1):
                cr.set_source_rgba(*ink2, 0.13)
                cr.rectangle(X(a), 0, X(b) - X(a), foot)
                cr.fill()
        step = 1 if hi - lo < 6 else 2
        v = math.ceil(lo)
        while v <= hi:
            cr.set_source_rgba(*ink, 0.22)
            cr.rectangle(left, round(Y(v)), w - left - 8, 1)
            cr.fill()
            write(cr, f"{v} m", left - 6, Y(v) + 5, ink2, 14, True, 1)
            v += step
        path, curve = [], [p[:2] for p in near]
        t = t0
        while t <= t1:
            v = hazards.tide_at(curve, t)
            if v is not None:
                path.append((X(t), Y(v)))
            t += 600
        if len(path) < 2:
            return
        cr.move_to(path[0][0], foot)
        for p in path:
            cr.line_to(*p)
        cr.line_to(path[-1][0], foot)
        cr.close_path()
        cr.set_source_rgba(*info, 0.16)
        cr.fill()
        for i, p in enumerate(path):
            (cr.line_to if i else cr.move_to)(*p)
        cr.set_source_rgb(*info)
        cr.set_line_width(3)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.stroke()
        for t, v, kind in near:
            if t0 < t < t1:
                x, up, line = X(t), kind == "High", X(now)
                if abs(x - line) < 24:          # not under the line that says now
                    if x <= line < left + 44:   # no room before it on a phone, and that tide is over
                        continue
                    x = line + (24 if x > line else -24)
                x = max(left + 20, min(w - 38, x))
                write(cr, time.strftime("%H:%M", time.localtime(t)), x, Y(v) - 10 if up else Y(v) + 20, ink, 16)
        t = math.ceil(t0 / 10800) * 10800
        while t < t1:                       # every three hours of local time
            lt = time.localtime(t)
            if lt.tm_hour % 6 == 0:
                new = lt.tm_hour == 0
                cr.set_source_rgba(*ink, 0.5 if new else 0.3)
                cr.rectangle(X(t), foot, 1 if not new else 2, 6)
                cr.fill()
                if left + 16 < X(t) < w - 24 and (new or not narrow or lt.tm_hour == 12):
                    write(cr, time.strftime("%A" if new else "%H", lt), X(t), h - 10, ink if new else ink2, 15, True, 0.5)
            t += 3600
        x, v = X(now), hazards.tide_at(curve, now)
        cr.set_source_rgb(*ink)
        cr.rectangle(x - 1, 0, 2, foot)
        cr.fill()
        write(cr, "Now", x + 7, 12, ink, 15, True, 0)           # above the highest tide's time; at the foot it would cover a low one's
        if v is not None:
            cr.arc(x, Y(v), 6, 0, 2 * math.pi)
            cr.fill()


class Moon(Gtk.DrawingArea):
    """The moon as it looks tonight from the north: the lit side at the right while it grows."""

    def __init__(self):
        super().__init__(content_width=74, content_height=74, valign=Gtk.Align.START)
        self.set_draw_func(self.draw)

    def draw(self, area, cr, w, h):
        age, _lit, _name = moon_phase()
        r, phase = min(w, h) / 2 - 2, age / 29.530588853
        cr.translate(w / 2, h / 2)
        cr.arc(0, 0, r, 0, 2 * math.pi)
        day = look.now == "day"
        cr.set_source_rgba(*look.rgb("ink"), 0.75 if day else 0.16)
        cr.fill()
        if phase > 0.5:
            cr.scale(-1, 1)
            phase = 1 - phase
        cr.arc(0, 0, r, -math.pi / 2, math.pi / 2)          # the lit half, then its inner edge back up
        k = math.cos(2 * math.pi * phase)
        for i in range(21):
            a = math.pi / 2 - math.pi * i / 20
            cr.line_to(r * k * math.cos(a), r * math.sin(a))
        cr.close_path()
        cr.set_source_rgb(*((1, 1, 1) if day else look.rgb("ink")))
        cr.fill()
        cr.arc(0, 0, r, 0, 2 * math.pi)
        cr.set_source_rgba(*look.rgb("ink"), 0.75)
        cr.set_line_width(1.5)
        cr.stroke()


class ChartWeather(CoastPage):
    WEATHER_PAGES = ("weather", "marine", "tides", "warnings")
    VHF_COLUMNS = 1

    def build_weather_page(self):
        first = super().build_weather_page()
        self.cm_day, self.cm_zone, self.cm_alert = 0, 0, 0
        self.cm_days = []
        self.cm_ends["weather"] = self.wx_place_key()
        self.cm_pages.update(marine=self.marine_page(), tides=self.tides_page(), warnings=self.warnings_page(), coast=self.coast_page())
        for name in ("marine", "tides", "warnings"):
            self.cm_ends[name] = self.cm_ends["weather"]
        page = self.forecast_page()
        del first
        return page

    # ------------------------------------------------------------------ at the end of the tabs: which place it is for
    def wx_place_key(self):
        for w in (self.w_place, self.w_place_sub, self.w_gps, self.w_entry, self.w_hints):
            take(w)
        css(self.w_place, "head")
        css(self.w_place_sub, "sm")
        self.w_place.set_wrap(False)
        self.w_place_sub.set_wrap(False)
        css(self.w_gps, "key")
        self.w_gps.connect("clicked", lambda *_: pop.popdown())
        box = widths(vbox(self.w_entry, self.w_hints, self.w_gps, spacing=8, margin_top=10, margin_bottom=10, margin_start=10, margin_end=10), 400, 330)
        pop = self.cm_place_pop = typing_popover(box)
        b = Gtk.MenuButton(popover=pop, css_classes=["tab-key"])
        b.set_child(hbox(Gtk.Image(icon_name=sym("search")), not_on_phones(L("Other place", wrap=False)), spacing=10))
        return hbox(vbox(self.w_place, self.w_place_sub, spacing=0, valign=Gtk.Align.CENTER), b, spacing=14)

    def set_wx_place(self, place):
        super().set_wx_place(place)
        self.cm_place_pop.popdown()

    def name_wx_place(self, place, pos):
        super().name_wx_place(place, pos)
        self.w_place.set_text(self.w_place.get_text().removeprefix("Weather for "))

    def refresh_weather(self):
        super().refresh_weather()
        self.w_status.set_text(self.w_status.get_text().split("\nTides")[0].replace(" · ", ", "))

    # ------------------------------------------------------------------ Forecast
    def forecast_page(self):
        self.cm_warn_title, self.cm_warn_text, self.cm_warn_more = L("", "title", wrap=False), L("", wrap=False, ellipsize=3, hexpand=True), L("", "title", wrap=False)
        self.cm_warn = Gtk.Button(css_classes=["wx-warning"], visible=False)
        self.cm_warn.set_child(hbox(Gtk.Image(icon_name=sym("warning")), self.cm_warn_title, self.cm_warn_text, self.cm_warn_more, spacing=14))
        self.cm_warn.connect("clicked", lambda *_: self.go_page("warnings"))
        css(take(self.w_temp), "big xl")
        css(take(self.w_cond), "name")
        css(take(self.w_feel), "sm")
        css(take(self.w_station), "sm")
        css(take(self.w_status), "sm")
        self.w_feel.set_wrap(True)
        self.cm_dial, self.cm_wind_from, self.cm_facts = Dial(), L("", "name", wrap=False), vbox(spacing=0)
        now = block("Now", hbox(self.w_temp, vbox(self.w_cond, self.w_feel, spacing=0, valign=Gtk.Align.CENTER, hexpand=True), spacing=14),
                    hbox(self.cm_dial, vbox(L("Wind", "lb"), self.cm_wind_from, L("km/h", "sm"), spacing=0, valign=Gtk.Align.CENTER), spacing=12),
                    self.cm_facts, self.w_station, Gtk.Box(vexpand=True), self.w_status, spacing=6)
        self.w_chart = self.cm_hours = Hours()
        self.cm_day_row = Gtk.Box(homogeneous=True, css_classes=["days"])
        self.cm_day_text = L("", "body", valign=Gtk.Align.START, height_request=72)
        ahead = block("Next 24 hours", self.cm_hours, right=L("°C, chance of rain or snow, wind in km/h", "sm", wrap=False), hexpand=True, vexpand=True)
        return vbox(self.cm_warn, sheet(Columns(column(290, now), vbox(ahead, self.cm_day_row, self.cm_day_text, spacing=10, hexpand=True), spacing=28, vexpand=True)), spacing=0)

    def fill_weather(self, d, alerts):
        self.cm_shown = d
        super().fill_weather(d, alerts)
        pos = (d.get("lat"), d.get("lon")) if d.get("lat") is not None else self.home()
        self.cm_hours.pos = self.cm_tide.pos = pos
        city = d.get("city") or {}
        n = city.get("now") or {}
        self.cm_dial.show((n.get("dir"), n["wind"], n.get("gust")) if n.get("wind") is not None else None)
        self.cm_wind_from.set_text(NAMES.get(n.get("dir")) or n.get("dir") or "")
        feel = n.get("chill") if n.get("chill") is not None else n.get("humidex")
        self.w_feel.set_text(f"feels like {feel}°".replace("-", "−") if feel is not None else "")
        if n and not n.get("cond"):         # the small stations measure, but nobody looks at the sky
            soon = (city.get("hourly") or [{}])[0].get("cond")
            self.w_cond.set_text(soon or "")
        css(self.w_cond, "head" if len(self.w_cond.get_text()) > 18 else "name")           # "Light Snow and Blowing Snow" beside minus 24
        if n.get("temp") is not None:
            self.w_temp.set_text(f"{n['temp']:.0f}°".replace("-0°", "0°").replace("-", "−"))
        clear(self.cm_facts)
        for k, v, unit in (("Pressure", f"{n['kpa']:.1f}" if n.get("kpa") else None, "kPa" + (f", {n['tend']}" if n.get("tend") else "")), ("Humidity", n.get("hum"), "%"),
                           ("Dew point", f"{n['dew'] + 0.0:.0f}".replace("-0", "0").replace("-", "−") if n.get("dew") is not None else None, "°C")):
            if v is not None:
                self.cm_facts.append(hbox(L(k, "lb", wrap=False, hexpand=True), L(str(v), "num", wrap=False), L(unit, "unit", wrap=False), spacing=5, cls="fact"))
        self.w_station.set_text(f"Measured {iso_local(n.get('time'))} at {n.get('station') or city.get('name')}" if n else self.w_station.get_text())
        # the days: a day with its night in one key
        days = []
        for p in city.get("periods", []):
            if p["name"].endswith(" night") and days and p["name"].startswith(days[-1][0]["name"]):
                days[-1].append(p)
            else:
                days.append([p])
        self.cm_days = days[:7]
        clear(self.cm_day_row)
        self.cm_day_row.set_orientation(Gtk.Orientation.VERTICAL if upright.phone else Gtk.Orientation.HORIZONTAL)      # one below the other on a phone
        first = None
        # seven days side by side: with minus 24 and minus 31 in one of them, all get a smaller sign and a smaller second figure
        tight = not upright.phone and max((sum(len(str(q["temp"])) for q in day if q.get("temp") is not None) for day in self.cm_days), default=0) > 4
        for i, day in enumerate(self.cm_days):
            p = day[0]
            temps = hbox(*(L(f"{q['temp']}°".replace("-", "−"), "num l" if q is p else "num s late" if tight else "num m late", wrap=False) for q in day if q.get("temp") is not None), spacing=3 if tight else 4)
            b = Gtk.ToggleButton(child=hbox(L(p["name"], "num s", wrap=False, ellipsize=3, width_chars=10), Gtk.Image(icon_name=sym(sign(p.get("short") or p.get("text"), p.get("cls") == "low")), pixel_size=28),
                                            temps, L(p.get("short") or "", "sm", wrap=False, ellipsize=3, hexpand=True, xalign=1), spacing=10) if upright.phone else
                                 vbox(L(p["name"], "num s", wrap=False, ellipsize=3), hbox(Gtk.Image(icon_name=sym(sign(p.get("short") or p.get("text"), p.get("cls") == "low")), pixel_size=22 if tight else 28), temps, spacing=5 if tight else 8),
                                            L(p.get("short") or "", "sm", wrap=False, ellipsize=3), spacing=3))
            if first:
                b.set_group(first)
            first = first or b
            b.connect("toggled", lambda b, i=i: b.get_active() and self.show_day(i))
            self.cm_day_row.append(b)
        if first:
            kids(self.cm_day_row)[min(self.cm_day, len(self.cm_days) - 1)].set_active(True)
        else:
            self.cm_day_text.set_text("")
        self.fill_warnings(alerts)
        self.fill_marine(d)

    def show_day(self, i):
        self.cm_day = i
        self.cm_day_text.set_text("  ".join(f"{p['name']}. {p.get('text') or ''}" for p in self.cm_days[i]))

    # ------------------------------------------------------------------ Warnings
    def warnings_page(self):
        self.cm_alert_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["rows"])
        self.cm_alert_list.connect("row-activated", lambda _l, r: (self.show_alert(r.get_index()), see(self.cm_alert_text)))
        self.cm_alert_title, self.cm_alert_where, self.cm_alert_text = L("", "name"), L("", "sm"), L("", "say", selectable=False)
        self.cm_alerts = []
        left = self.cm_alert_left = column(430, block("In force", fitted(self.cm_alert_list)))
        right = vbox(self.cm_alert_title, self.cm_alert_where, fitted(self.cm_alert_text), spacing=6, cls="block", hexpand=True)
        return sheet(Columns(left, right, spacing=32, vexpand=True))

    def fill_warnings(self, alerts):
        self.cm_alerts = alerts
        self.cm_no_warning = self.none_known(getattr(self, "cm_shown", {}))
        count = getattr(self, "cm_warn_count", None)
        if count:
            count.set_visible(bool(alerts))
            count.set_text(str(len(alerts)))
        self.cm_warn.set_visible(bool(alerts))
        self.cm_alert_left.set_visible(bool(alerts) or not upright.phone)           # a phone has no room for an empty list
        clear(self.cm_alert_list)
        for a in alerts:
            strong = a["type"] in ("warning", "watch")
            pic = Gtk.Image(icon_name=sym("warning" if strong else "info"), css_classes=["sign-caution" if strong else "row-icon"], valign=Gtk.Align.START, margin_top=3)
            self.cm_alert_list.append(Gtk.ListBoxRow(activatable=True, child=hbox(pic, vbox(L((a["name"] or "").capitalize(), "row-title"), L(a["area"] or "", "sm"), L(self.alert_until(a), "sm"),
                                                                                          spacing=0, hexpand=True), spacing=12)))
        if alerts:
            a = alerts[0]
            self.cm_warn_title.set_text((a["name"] or "").capitalize())
            self.cm_warn_text.set_text(f"{a['area']}, {self.alert_until(a)}")
            self.cm_warn_more.set_text(f"All {len(alerts)}" if len(alerts) > 1 else "Read it")
            (self.cm_warn.remove_css_class if a["type"] in ("warning", "watch") else self.cm_warn.add_css_class)("mild")
        self.show_alert(min(self.cm_alert, max(0, len(alerts) - 1)))

    def none_known(self, d):
        """(title, text) when there is no warning: only what is really known, for the place and the time it was asked for."""
        if not d.get("fetched"):
            return "Not known yet", "Warnings come with internet."
        at = time.strftime("%H:%M" if self.weather.age_h(d) < 12 else "%A %H:%M", time.localtime(d["fetched"]))
        afar = None if self.state.get("wx_place") else self.wx_from_afar(self.home())
        if afar:
            return "Not known here", f"The last look was at {at} for {afar[0]}, and there were none. What is in force where you are comes with internet."
        if self.weather.age_h(d) >= 1:              # it is asked every 20 minutes
            why = "The weather service hasn't answered since then." if feeds.Online.ok() else "There was no internet since then."
            return f"No warnings at {at}", why + " A newer one would not be shown here."
        return "No warnings here", self.none_in_force(d.get("source") or "Environment Canada")

    @staticmethod
    def none_in_force(source):
        if "MeteoAlarm" in source:
            return "MeteoAlarm has none in force for this country."
        if source.startswith("Open-Meteo"):
            return source.split(". ", 1)[-1].replace("Open-Meteo, the", "The") + ("" if "by its name" in source else ". Look at the country's own weather service.")
        return f"{source or 'The weather service'} has none in force for this place or its neighbours. New ones sound by themselves."

    @staticmethod
    def alert_until(a):
        until = iso_local(a["expires"], "%A %H:%M")
        return (f"until {until}" if until else "no end given") + ("" if a["here"] else ", near there, not at the place itself" if "MeteoAlarm" not in (a.get("id") or "") else "")

    def show_alert(self, i):
        self.cm_alert = i
        a = self.cm_alerts[i] if i < len(self.cm_alerts) else None
        self.cm_alert_title.set_text((a["name"] or "").capitalize() if a else self.cm_no_warning[0])
        self.cm_alert_where.set_text(f"{a['area']}, {self.alert_until(a)}" if a else self.cm_no_warning[1])
        self.cm_alert_text.set_text(a["text"] if a else "")
        for r in kids(self.cm_alert_list):
            (r.add_css_class if r.get_index() == i else r.remove_css_class)("on")

    # ------------------------------------------------------------------ Marine
    def marine_page(self):
        self.cm_zones = vbox(spacing=0, cls="side")
        self.cm_zone_text = vbox(spacing=8, margin_top=12, margin_bottom=12, margin_start=20, margin_end=20)
        for w in (self.vhf_lbl, self.vhf_btn, self.vhf_nav, self.vhf_list):
            take(w)
        css(self.vhf_lbl, "sm")
        css(self.vhf_btn, "key main")
        for b in self.vhf_arrows:
            css(b, "key small")
        css(self.vhf_when, "num s")
        self.vhf_when.set_wrap(True)
        self.vhf_list.set_column_homogeneous(True)
        heard = block("Heard on the radio", self.vhf_lbl, self.vhf_btn, self.vhf_nav, fitted(self.vhf_list), spacing=10, margin_top=12, margin_bottom=12, margin_end=20, margin_start=20)
        left = Gtk.ScrolledWindow(child=self.cm_zones, hscrollbar_policy=Gtk.PolicyType.NEVER, width_request=212)
        return Columns(Columns(left, vbox(fitted(self.cm_zone_text), cls="middle", hexpand=True, vexpand=True), spacing=0, phone_only=True), column(420, heard), spacing=0)

    def fill_marine(self, d):
        self.cm_marine = d.get("marine", [])
        clear(self.cm_zones)
        first = None
        for i, m in enumerate(self.cm_marine):
            warned = bool(m.get("warnings"))
            word = vbox(L(m["zone"] or "", "num s"), *([L(m["warnings"][0], "sm caution-ink")] if warned else []), spacing=0, margin_top=10, margin_bottom=10)
            b = Gtk.ToggleButton(child=word)
            if first:
                b.set_group(first)
            first = first or b
            b.connect("toggled", lambda b, i=i: b.get_active() and self.show_zone(i))
            self.cm_zones.append(b)
        if first:
            kids(self.cm_zones)[min(self.cm_zone, len(self.cm_marine) - 1)].set_active(True)
        else:
            self.cm_zone = 0
            clear(self.cm_zone_text)
            self.cm_zone_text.append(L("There is no marine forecast area near this place." if d else "The marine forecast comes when the device is online.", "body"))

    def show_zone(self, i):
        self.cm_zone = i
        m = self.cm_marine[i]
        clear(self.cm_zone_text)
        for w in self.marine_rows(m):
            if isinstance(w, Gtk.Label) and "value-m" in w.get_css_classes():
                css(w, "name")
            elif isinstance(w, Gtk.Label):
                css(w, "say")
            self.cm_zone_text.append(w)
        when = iso_local(m.get("issued") or m.get("updated") or "", "%A %H:%M")
        if m.get("source") or m.get("said"):
            self.cm_zone_text.append(L(m.get("source") or f"National Weather Service, issued {m['said']}", "sm"))
        elif when:
            self.cm_zone_text.append(L(f"Environment Canada, issued {when}", "sm"))

    # ------------------------------------------------------------------ Tides and light
    def tides_page(self):
        self.w_tide_chart = self.cm_tide = Tides()
        self.cm_tide_now, self.cm_tide_way, self.cm_tide_where = L("", "big xl", wrap=False), L("", "name"), L("", "sm")
        self.cm_tide_rows, self.cm_sun_rows, self.cm_moon, self.cm_moon_text = vbox(spacing=0), vbox(spacing=0), Moon(), L("", "body")
        now = block("Tide now", hbox(self.cm_tide_now, L("m", "unit", wrap=False, valign=Gtk.Align.END, margin_bottom=12), spacing=6), self.cm_tide_way, self.cm_tide_where, spacing=4)
        two = block("Two days", self.cm_tide, right=L("Metres above chart datum: add it to the depth on the chart", "sm", wrap=False), hexpand=True, vexpand=True)
        below = Columns(block("Highs and lows", self.cm_tide_rows), block("Sun", self.cm_sun_rows), block("Moon", hbox(self.cm_moon, self.cm_moon_text, spacing=16)), spacing=32,
                        homogeneous=True, phone_only=True)
        return sheet(Columns(column(268, now), two, spacing=32, vexpand=True), below, spacing=14)

    def fill_tides_sun(self, pos):
        super().fill_tides_sun(pos)
        t = self.tides.summary(*pos)
        now = time.time()
        ev = [(e[0].timestamp(), e[1], e[2]) for e in t[2]] if t and t[1] <= 150 else []
        ahead = [e for e in ev if e[0] > now]
        high = hazards.tide_at([e[:2] for e in ev], now)
        self.cm_tide_now.set_text(f"{high:.1f}" if high is not None else "–")
        self.cm_tide_way.set_text((f"Rising until {time.strftime('%H:%M', time.localtime(ahead[0][0]))}" if ahead[0][2] == "High" else
                                   f"Falling until {time.strftime('%H:%M', time.localtime(ahead[0][0]))}") if ahead and high is not None else "")
        self.cm_tide_where.set_text(f"{t[0]['name']}, {units.far(t[1] * 1000)} away. Predictions of {'NOAA' if t[0]['id'].startswith('noaa:') else 'the Canadian Hydrographic Service'}, without the effect of wind." if ev else self.w_tide.get_text())

        def fill(box, rows):
            clear(box)
            for k, v in rows:
                box.append(hbox(L(k, "lb", wrap=False, hexpand=True), L(v, "num s", wrap=False), spacing=8, cls="fact"))

        def clock(x):
            return time.strftime("%H:%M", time.localtime(x)) if x else "–"
        fill(self.cm_tide_rows, [(f"{e[2]}, {time.strftime('%A', time.localtime(e[0]))}", f"{clock(e[0])},  {e[1]:.1f} m") for e in ahead[:5]])
        s = radio.sun_events(*pos)
        light = round((s["sunset"] - s["sunrise"]) / 60) if s["sunset"] and s["sunrise"] else 0
        left = round((s["sunset"] - now) / 60) if s["sunset"] and s["sunrise"] and s["sunrise"] < now < s["sunset"] else None
        fill(self.cm_sun_rows, [("First light", clock(s["dawn"])), ("Sunrise", clock(s["sunrise"])), ("Sunset", clock(s["sunset"])), ("Last light", clock(s["dusk"])),
                                ("Daylight left", f"{left // 60} h {left % 60:02d} min") if left else ("Daylight", f"{light // 60} h {light % 60:02d} min")])
        age, lit, name = moon_phase()
        self.cm_moon_text.set_text(f"{name}\n{lit * 100:.0f}% lit\n{age:.0f} days since new moon")

