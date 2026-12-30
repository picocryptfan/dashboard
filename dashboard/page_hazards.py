"""Hazards on the map: marking one with two taps, warnings on the way, and the reports of the authorities.
The logic is in hazards.py."""
import collections
import math
import os
import sys
import threading
import time

from gi.repository import GLib, Gtk

import blackbox
import datalayers
import feeds
import hazards
import icons
import marine
import nav
import overhead
import reports
import departure
import rocks
import sealanes
import store
import units
import voicenav
from geo import dist_bearing
from icons import sym
from ui import L, ago, button, dropdown, esc, hbox, icon_button, keyboard_on_focus, two_taps, typing_popover, vbox, warn
from upright import widths

SIZES = [("One spot", 0), ("100 m around", 100), ("500 m around", 500), ("2 km around", 2000), ("5 km around", 5000), ("20 km around", 20000)]
WARN = [("Warn as usual", None), ("Warn from 500 m", 0.5), ("Warn from 1 km", 1), ("Warn from 5 km", 5), ("Warn from 15 km", 15), ("Warn from 50 km", 50)]


def metres(m):
    return "here" if m < 30 else f"{m:,.0f} m" if m < 1000 else f"{m / 1000:,.1f} km"


class Reports(threading.Thread):
    """Looks for new reports, which a program of its own fetches (reports.py)."""

    def __init__(self, app):
        super().__init__(daemon=True)
        self.app, self.seen = app, {}

    def run(self):
        while True:
            for s in reports.SOURCES:
                try:
                    at = os.stat(reports.path(s)).st_mtime
                except OSError:
                    continue
                if at != self.seen.get(s):
                    self.seen[s] = at
                    GLib.idle_add(self.app.on_reports, s, store.read_json(reports.path(s), {}))
            time.sleep(10)


class HazardPage:
    def init_hazards(self):
        self.hazards = hazards.Hazards()
        self.reports = Reports(self)
        self.hz_at = None               # where the next mark goes
        self.hz_checked, self.lookout, self.rocks_asked, self.low_ahead = 0.0, rocks.Lookout(), 0.0, overhead.Ahead()
        self.lane_seen, self.lane_told = 0.0, None

    # ------------------------------------------------------------------ marking
    def build_hazard_bar(self):
        """Bottom of the map: what is it? One tap marks it."""
        self.hz_where = L("", "body", hexpand=True)
        grid = Gtk.Grid(column_spacing=8, row_spacing=8, column_homogeneous=True)
        for i, (k, (name, icon, *_)) in enumerate((k, hazards.KINDS[k]) for k in hazards.OWN):
            b = Gtk.Button(width_request=104, height_request=74)
            b.add_css_class("pill")
            pic = Gtk.Image(icon_name=sym(icon), pixel_size=26)
            b.set_child(vbox(pic, L(name, "small", wrap=True, justify=Gtk.Justification.CENTER, xalign=0.5, lines=2, max_width_chars=13),
                             spacing=3, valign=Gtk.Align.CENTER))
            b.connect("clicked", lambda *_, k=k: self.mark_hazard(k))
            grid.attach(b, i % 7, i // 7, 1, 1)
        close = icon_button("close", "Cancel", "pill")
        close.connect("clicked", lambda *_: self.hazard_btn.set_active(False))
        self.hz_bar = vbox(hbox(self.hz_where, button("Near me", lambda: self.open_list("hazards"), "pill", "list"),
                                button("App problem", self.on_app_problem, "pill", "edit_note"), self.build_hazard_sources(), close, spacing=8), grid, spacing=8, cls="infocard",
                           halign=Gtk.Align.CENTER, valign=Gtk.Align.END, margin_bottom=14, visible=False)
        return self.hz_bar

    def on_app_problem(self):
        """Something in the dashboard isn't right: note when, where and what the screen looked like (kept with the recorded trips)."""
        self.hazard_btn.set_active(False)
        if not self.box.on:
            self.toast("Turn on Record trips first (System, Satellites and GPS settings)")
            return
        now = time.time()
        self.box.start(now)
        path = f"{self.box.path[:-6]} problem {time.strftime('%H.%M.%S', time.localtime(now))}.png"
        self.box.note("problem", now, picture=os.path.basename(path), page=self.state.get("page"), base=self.state.get("base"),
                      at=self.me, view=[round(self.map.lat, 5), round(self.map.lon, 5), round(self.map.zoom, 2)],
                      on=[k for k, v in self.layers.items() if v], guiding=self.guiding, trust=self.trust_now)

        def take():
            snap = Gtk.Snapshot()
            Gtk.WidgetPaintable.new(self.win).snapshot(snap, self.win.get_width(), self.win.get_height())
            node = snap.to_node()
            if node:
                tex = self.win.get_native().get_renderer().render_texture(node, None)
                threading.Thread(target=tex.save_to_png, args=(path,), daemon=True).start()
            self.toast("Noted, with a picture of the screen. It stays on this device.")
            return False
        GLib.timeout_add(500, take)         # when the bar is gone

    def build_hazard_sources(self):
        """Which reports come in, the keys of the provinces, and the boat's draft."""
        self.hz_status = L("", "row-sub")
        keys = self.settings.get("road_keys", {})
        self.hz_keys = {}
        rows = []
        for p, (name, url) in reports.PROVINCES.items():
            e = keyboard_on_focus(Gtk.Entry(placeholder_text="Key", text=keys.get(p, ""), width_chars=16), self)
            self.hz_keys[p] = e
            rows.append(hbox(L(name, "body", hexpand=True), e, spacing=8))
        self.hz_draft, self.hz_keel, self.hz_air, self.hz_kn = (keyboard_on_focus(Gtk.Entry(width_chars=5), self) for _ in range(4))
        self.fill_draft()
        box = vbox(L("Reports", "card-title"), self.hz_status,
                   L("Quebec and British Columbia come by themselves. Road closures of these provinces need a free key: make an account on their 511 website, then Developers.", "row-sub"),
                   *rows, hbox(L("Draft of the boat", "body", hexpand=True), self.hz_draft, spacing=8), hbox(L("Water under the keel", "body", hexpand=True), self.hz_keel, spacing=8),
                   hbox(L("Height above the water", "body", hexpand=True), self.hz_air, spacing=8), hbox(L("Usual speed", "body", hexpand=True), self.hz_kn, spacing=8),
                   button("Save", self.on_hazard_settings, "big accent-btn"), spacing=8,
                   margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        widths(box, 430, 330)
        pop = typing_popover(box)
        pop.connect("show", lambda *_: self.show_report_sources())
        b = Gtk.MenuButton(popover=pop, tooltip_text="Reports and settings", icon_name=sym("settings"))
        b.add_css_class("pill")
        self.hz_pop = pop
        return b

    def fill_draft(self):
        """Again whenever the unit changes: a number typed in feet must never be read as metres."""
        draft, keel = self.settings.get("draft_m"), self.settings.get("keel_m")
        for e, v in ((self.hz_draft, draft), (self.hz_keel, hazards.KEEL_M if keel is None else keel), (self.hz_air, self.settings.get("air_m"))):
            e.set_placeholder_text(units.HEIGHT)
            e.set_text("" if v is None else units.depth_number(v))
        self.hz_kn.set_placeholder_text("kn")
        self.hz_kn.set_text(f"{self.settings['cruise_kn']:g}" if self.settings.get("cruise_kn") else "")

    def show_report_sources(self):
        out = []
        for s, name in reports.SOURCES.items():
            if s in reports.PROVINCES and not self.settings.get("road_keys", {}).get(s):
                continue
            r = self.hazards.reports.get(s, {})
            t = f"{len(r['items']):,} reports, {ago(r['at'])}" if r.get("at") else "nothing yet"
            out.append(f"{name}: {t}" + (f" (last try failed: {r['trouble']})" if r.get("trouble") else ""))
        self.hz_status.set_text("\n".join(out))

    def on_hazard_settings(self):
        self.settings["road_keys"] = {p: e.get_text().strip() for p, e in self.hz_keys.items() if e.get_text().strip()}
        try:
            self.settings["draft_m"], self.settings["keel_m"], self.settings["air_m"] = [units.read_depth(e.get_text(), most) for e, most in ((self.hz_draft, 40), (self.hz_keel, 40), (self.hz_air, 100))]
            kn = float(self.hz_kn.get_text().lower().replace("kn", "").strip().replace(",", ".") or 0)
            if not 0 <= kn <= 80:
                raise ValueError("not a speed of a boat")
            self.settings["cruise_kn"] = kn or None
        except ValueError:
            self.toast(f"The boat's figures must be numbers, such as {units.depth(1.2)}")
            return
        self.save_settings()
        if self.settings["road_keys"] and not self.testing:
            self.spawn(["systemctl", "--user", "start", "--no-block", "reports.service"])
        self.hz_pop.popdown()
        self.toast("Saved")

    def on_hazard_tool(self, on):
        """The warning button on the map."""
        self.set_map_tool("hazard" if on else None)
        self.hz_bar.set_visible(on)
        if on:
            self.hz_at = self.selected or self.me
            self.info_rev.set_reveal_child(False)
            self.show_hazard_place("the selected place" if self.selected else "where you are")

    def show_hazard_place(self, what):
        self.hz_where.set_markup(f"<b>What is it?</b>  It will be marked {what}. Tap the map for another place." if self.hz_at else
                                 "<b>Tap the map</b> where it is, then what it is.")
        self.map.queue_draw()

    def hazard_tap(self, lat, lon):
        self.hz_at = (lat, lon)
        self.show_hazard_place("where you tapped")

    def mark_hazard(self, kind):
        if not self.hz_at:
            self.toast("Tap the map where it is")
            return
        h = self.hazards.add(kind, *self.hz_at)
        self.hazard_btn.set_active(False)
        self.hazards_changed()
        self.set_layer("hazards", True)
        self.select_object("hazard", h)

    # ------------------------------------------------------------------ warnings
    def on_reports(self, source, got):
        self.hazards.set_reports(source, got)
        self.hazards_changed()
        return False

    def hazards_changed(self):
        """Marks or reports changed: look again at what lies on the planned route."""
        if self.route and self.route.pop("hazards", None) is not None and self.route_shown:
            self.update_info()
        self.map.queue_draw()

    def check_hazards(self, now, lat, lon, speed, course):
        """At every GPS position, but no more than once a second."""
        if 0 <= now - self.hz_checked < 0.9:
            return
        self.hz_checked = now
        self.hazards.need = self.water_need()
        for h, d in self.hazards.update(now, lat, lon, speed * 3.6 if speed is not None else None, course, self.picker.mode)[:3]:
            self.warn_hazard(h, d)
        if self.picker.mode == "boat" and self.settings.get("rocks_ahead", True):
            if now - self.rocks_asked > 600 and not self.testing:
                self.rocks_asked = now
                threading.Thread(target=self.rocks_around, args=(lat, lon), daemon=True).start()
            found = self.lookout.ahead(now, lat, lon, speed * 3.6 if speed is not None else None, course, self.water_need() or marine.ANY_BOAT_M)
            if found:
                self.warn_rocks(found)
            for r, d in self.low_ahead.look(now, lat, lon, speed * 3.6 if speed is not None else None, course, self.settings.get("air_m"))[:2]:
                self.warn_low(r, d)

    def rocks_around(self, lat, lon):
        """The rocks, wrecks and low bridges for the next few miles, if they aren't saved yet: also without a route."""
        try:
            if feeds.Online.ok():
                keys = rocks.tiles(lat - 0.1, lon - 0.15, lat + 0.1, lon + 0.15)
                if rocks.get(keys):
                    self.lookout.at = None              # look again
                if self.settings.get("air_m"):
                    overhead.get(keys, marine.bridges_near(lat, lon))
        except Exception:
            sys.excepthook(*sys.exc_info())

    def warn_rocks(self, found):
        """Rocks or wrecks of the chart ahead, the nearest first."""
        r, d = found[0]
        name, deep = rocks.title(r), r["depth"]
        water = "depth not known" if deep is None else "awash" if deep == 0 else "above the water at low tide" if deep < 0 else f"{units.depth(deep)} of water over it"
        more = f" and {len(found) - 1} more" if len(found) > 1 else ""
        text = f"{name}{more} ahead · {metres(d) + ' away' if d >= 30 else 'here'} · {water} · {time.strftime('%H:%M')}"
        blackbox.note("rocks", name=name, m=round(d), n=len(found), depth=deep)
        if self.area_event:
            self.toast(text)
        else:
            self.area_msg.set_text(text)
            self.area_banner.set_visible(True)
        if not self.testing:
            nav.play(nav.WARN_SOUND, 2)
            nav.notify(f"{name}{more} ahead", f"{metres(d)} · {water}", True)
            said = f"{units.say_depth(deep)} of water over it" if deep and deep > 0 else water
            self.speaker.say(f"Warning. {name}{more} ahead, {voicenav.say_dist(d)}, {said}", urgent=True)

    def warn_low(self, r, d):
        """A bridge or a power line ahead that this boat may not pass."""
        name, opens = overhead.title(r), overhead.fits(r, self.settings["air_m"]) == "opens"
        high = f"{units.depth(r['clear'])} at high water" + (" when closed" if opens else "")
        text = f"{name} ahead · {metres(d)} away · {'has to open for you' if opens else 'may be too low'}, {high} · {time.strftime('%H:%M')}"
        blackbox.note("low", name=name, m=round(d), clear=r["clear"])
        if self.area_event:
            self.toast(text)
        else:
            self.area_msg.set_text(text)
            self.area_banner.set_visible(True)
        if not self.testing:
            nav.play(nav.WARN_SOUND, 2)
            nav.notify(f"{name} ahead", f"{metres(d)} · {high}", True)
            self.speaker.say(f"Warning. {name} ahead, {voicenav.say_dist(d)}. {'It has to open for you' if opens else 'It may be too low for your boat'}: {units.say_depth(r['clear'])}.", urgent=True)

    def warn_hazard(self, h, d):
        name = hazards.title(h)
        blackbox.note("warning", name=name, m=round(d), id=h["id"])
        text = f"{name} · {'here' if d < 30 else metres(d) + ' away'} · {time.strftime('%H:%M')}"
        if self.area_event:             # an area alert is ringing: it keeps its banner until someone taps OK
            self.toast(text)
        else:
            self.area_msg.set_text(text)
            self.area_banner.set_visible(True)
        if self.testing:
            return
        nav.play(nav.WARN_SOUND, 2)
        nav.notify(name, f"{metres(d)} · {h.get('note') or ''}".strip(" ·"), True)
        self.speaker.say(f"Warning. {name}" + (", here" if d < 30 else f", {voicenav.say_dist(d)}"), urgent=True)

    def check_lane(self, now, lane):
        """Say it once when the boat comes into a shipping lane or the zone between two; again after 10 minutes outside."""
        kind, deg = lane if lane and lane[0] in ("lane", "zone", "crossing") else (None, None)
        if kind is None:
            if now - self.lane_seen > 600:
                self.lane_told = None
            return
        self.lane_seen = now
        if (kind, deg) == self.lane_told or (kind != "lane" and self.lane_told):
            return
        self.lane_told = kind, deg
        text = {"lane": "Shipping lane" + (f": ships go {datalayers.compass(deg)}" if deg is not None else ""),
                "zone": "Separation zone between shipping lanes", "crossing": "Crossing of shipping lanes"}[kind]
        self.toast(text)
        if not self.testing:
            nav.play(nav.WARN_SOUND)
            self.speaker.say(text)

    # ------------------------------------------------------------------ routes
    def around_closed(self, r, a, b, opts, heading=None):
        """The route, or another one if it goes along a closed road and there is a way around (in the router's thread)."""
        now, heavy = time.time(), opts.get("vehicle") == "truck"
        shut = [h for h, _km in self.hazards.on_route(r["shape"], now) if hazards.closes(h, heavy)]
        if not shut:
            return r
        others = [h for h in self.hazards.closed_places(a, b, now, heavy) if h not in shut]
        places = ([p for h in shut for p in hazards.along(h)] + [hazards.middle(h) for h in others])[:45]      # the router takes 50
        other, _err = feeds.route([a, b], opts={**opts, "avoid": places}, heading=heading)
        if other and not any(h in shut for h, _km in self.hazards.on_route(other["shape"], now)):
            other["around"] = shut
            return other
        r["only_way"] = True
        return r

    def water_need(self):
        """The depth this boat wants (m): its draft and the water under the keel. None while no draft is set."""
        draft, keel = self.settings.get("draft_m"), self.settings.get("keel_m")
        return draft + (hazards.KEEL_M if keel is None else keel) if draft else None

    def water_route(self, a, b, decl):
        """A boat's route that keeps off the dangers known here, as far as there is another way (in the router's thread)."""
        now, need, air = time.time(), self.water_need(), self.settings.get("air_m")
        chart, online = self.map.renderer, not self.testing and feeds.Online.ok()        # offline: with the depths that are saved
        until = time.monotonic() + 40               # for all questions together: a route with what is saved is better than none
        if online:
            marine.get_depths(chart.fetcher, a, b, min(20, until - time.monotonic()))
            marine.get_rocks(a, b, min(20, until - time.monotonic()))
            sealanes.get(*marine._box(a, b), min(20, until - time.monotonic()))
        r, err = marine.route(chart, a, b, decl, need, air=air)
        if r and online:
            more = (marine.get_depths_along(chart.fetcher, r["shape"], until - time.monotonic()), marine.get_rocks_along(r["shape"], until - time.monotonic()),
                    marine.get_overhead(r["shape"], max(5, min(15, until - time.monotonic()))))
            if any(more):
                r, err = marine.route(chart, a, b, decl, need, air=air, again=r)
                if r and more[2] and marine.get_overhead(r["shape"], max(0, until - time.monotonic())):         # it may go another way now, under other bridges
                    r["over"] = overhead.crossed(r["shape"], r["bridges"], air, 2.2 * r["cell_m"])
        if not r:
            return r, err
        lat, lon = [p[0] for p in r["shape"]], [p[1] for p in r["shape"]]
        pad = max(0.1, (max(lat) - min(lat)) * 0.4, (max(lon) - min(lon)) * 0.3)
        dangers = self.hazards.in_the_way((min(lat) - pad, min(lon) - 1.5 * pad, max(lat) + pad, max(lon) + 1.5 * pad), now, need)

        def met(r):
            return [h for h, _km in self.hazards.on_route(r["shape"], now, "boat", marine.KEEP_OFF_M * 0.9, dangers)]
        first = met(r)
        if first:
            other, _err = marine.route(self.map.renderer, a, b, decl, need, dangers, air, r)
            if other:
                still = {id(h) for h in met(other)}
                r = other
                r["around"] = [h for h in first if id(h) not in still]
                r["no_way"] = [h for h in dangers if id(h) in still]
        return r, err

    def route_hazards(self, r):
        """Lines for the route's card about what lies on it."""
        if "hazards" not in r:
            need = self.water_need() if r.get("marine") else None
            found = self.hazards.on_route(r["shape"], time.time(), "boat" if r.get("marine") else "car") if len(r.get("shape", ())) > 1 else []
            r["hazards"] = [x for x in found if not hazards.deep_enough(x[0], need) and x[0] not in r.get("no_way", ())]
        out = []
        if r.get("marine") and not self.settings.get("draft_m"):
            out.append("Set your boat's draft (System, Settings, Boat and hazards) to judge shallow places for it")
        if r.get("no_way"):
            out.append("On this route, with no way around: " + ", ".join(dict.fromkeys(f"<b>{esc(hazards.title(h))}</b>" for h in r["no_way"][:3])))
        if r["hazards"]:
            out.append("On this route: " + ", ".join(f"<b>{esc(hazards.title(h))}</b> at {units.far(km * 1000)}" for h, km in r["hazards"][:4])
                       + (". No way around was found" if r.get("only_way") else ""))
        if r.get("around"):
            out.append("Goes around: " + esc(", ".join(dict.fromkeys(hazards.title(h) for h in r["around"][:3]))))
        return out

    @staticmethod
    def over_words(r):
        """What the route's card says about bridges and power lines: what is too low as a warning, the rest in one line."""
        over, air = r.get("over") or [], r.get("air")
        if not over:
            return []

        def one(x, clear=True):
            return f"{esc(overhead.title(x))} at {x['km'] / marine.NM:.1f} nmi" + (f", {units.chart_depth(x['clear'])}" if clear and x["clear"] is not None else "")

        def more(what, shown):
            return f" and {len(what) - shown} more" if len(what) > shown else ""
        out, how = [], [overhead.fits(x, air) if air else None for x in over]
        low = [x for x, f in zip(over, how) if f is False]
        if low:
            out.append(warn(f"<b>Too low for your {units.depth(air)}</b>: {'; '.join(map(one, low[:2]))}{more(low, 2)}. No way around found"))
        tight = [x for x, f in zip(over, how) if f == "tight"]
        if tight:
            out.append(warn(f"<b>Very little room</b>: {'; '.join(map(one, tight[:2]))}{more(tight, 2)}"))
        opens = [x for x, f in zip(over, how) if f == "opens"]
        if opens:
            out.append(warn(f"<b>Has to open</b>: {'; '.join(map(one, opens[:2]))} closed{more(opens, 2)}"))
        unknown = [x for x, f in zip(over, how) if f == "unknown" or not air and x["clear"] is None]
        if unknown:
            text = f"<b>Height not on the chart</b>: {'; '.join(one(x, False) for x in unknown[:2])}{more(unknown, 2)}"
            out.append(warn(text) if air else text)
        known = [x for x in over if x["clear"] is not None]
        if known and not low and not tight:
            x = min(known, key=lambda x: x["clear"])
            count = [(n, k) for k, n in collections.Counter(x["kind"] for x in over).items()]
            out.append("Goes under " + " and ".join(f"{n} {k.lower()}{'s' * (n > 1)}" if n > 1 else f"a {k.lower()}" for n, k in count) + f", {'the lowest: ' if len(over) > 1 else ''}{one(x)}")
        if not air:
            out.append("Your boat's height isn't set yet (System, Settings, Boat and hazards)")
        elif known:
            out.append("Heights count from high water")
        return out

    def boat_kn(self):
        """The boat's speed for plans: how fast it goes now, or what was set, or 5 kn."""
        now = (self.speed or 0) * 1.943844
        return now if now >= 3 else self.settings.get("cruise_kn") or 5.0

    def sea_words(self, r):
        """What the route's card says about wind and waves on the way, and a better time to leave. Worked out again every 10 minutes, or for another speed."""
        kn = self.boat_kn()
        want = id(r["shape"]), round(kn), int(time.time() // 600), max((a.fetched for a in self.forecast.areas), default=0), self.forecast.model
        if getattr(self, "sea_was", (None,))[0] != want:
            self.sea_was = want, departure.advise(self.forecast, r["shape"], kn)
        got = self.sea_was[1]
        if not got:
            return []

        def one(t):
            return f"wind up to {t['wind']:.0f} kn" + (f", gusts {t['gust']:.0f}" if t["gust"] and t["gust"] > t["wind"] + 4 else "") + (
                f", waves {units.depth(t['waves'])}" if t["waves"] is not None else "")
        t = got["now"]
        text = f"{'Leaving now' if not self.speed or self.speed < 1.5 else 'On the way'}: {one(t)}" + (f", forecast for {t['known']:.0%} of the way" if t["known"] < 0.95 else "")
        text = warn(text) if t["wind"] >= departure.STRONG_KN or (t["waves"] or 0) >= departure.HIGH_M else text
        c = got["calmer"]           # in the same line: the card puts warnings first, and this belongs to it
        return [text + (f". <b>Calmer from {time.strftime('%A %H:%M', time.localtime(c['leave']))}</b>: {one(c)}" if c else "")]

    @staticmethod
    def lane_words(r):
        """What the route's card says about shipping lanes."""
        out, lanes = [], r.get("lanes") or []

        def at(x):
            return f"{x['km'] / marine.NM:.1f}"
        for x in lanes:
            if x["what"] == "against":
                out.append(warn(f"<b>Against the ships</b> in a shipping lane for {x['long'] / marine.NM:.1f} nmi, from {at(x)} nmi. No way around found"))
            elif x["what"] in ("zone", "along"):
                out.append(f"{'In the zone between shipping lanes' if x['what'] == 'zone' else 'Along a shipping lane, with the ships,'} for {x['long'] / marine.NM:.1f} nmi, from {at(x)} nmi")
        over = [x for x in lanes if x["what"] == "across"]
        if over:
            out.append(f"Crosses {'shipping lanes' if len(over) > 1 else 'a shipping lane'} at {' and '.join(', '.join(map(at, over)).rsplit(', ', 1))} nmi, "
                       + ("at a right angle" if max(x["off"] for x in over) < 25 else "at a right angle if you can"))
        return out

    @staticmethod
    def rock_words(found):
        """A warning about the rocks and wrecks of the chart that a boat's route passes closer than it should. found: from rocks.close()."""
        r, m, km = found[0]
        d = r["depth"]
        deep = "depth not known" if d is None else "awash at lowest tide" if d == 0 else f"stands {units.chart_depth(-d)} out of the water at lowest tide" if d < 0 else \
            f"{units.chart_depth(d)} deep at lowest tide"
        what = f"<b>Close to {len(found)} rocks or wrecks</b>, the nearest" if len(found) > 1 else f"<b>Close to a danger on the chart</b>: {esc(rocks.title(r))},"
        return warn(f"{what} {units.height(m)} from the route at {km / marine.NM:.1f} nmi, {deep}")

    def shoal_words(self, shoal, need):
        """A warning about the shallowest place of a boat's route, and when the tide makes up for it."""
        out = warn(f"<b>{max(0.1, shoal['km'] / marine.NM):.1f} nmi may be too shallow</b>: {units.chart_depth(shoal['least'])} or more on the chart at lowest tide, "
                   f"your boat needs {units.depth(need)}")
        t = self.tides.summary(*shoal["at"])
        now, ev = time.time(), [(e[0].timestamp(), e[1]) for e in t[2]] if t and t[1] <= 60 else []
        if hazards.tide_at(ev, now) is None:
            return out
        return f"{out}\nWith the tide at {esc(t[0]['name'])}: " + self.water_times(hazards.enough_water(ev, shoal["least"], need, now), now)

    @staticmethod
    def water_times(when, now):
        def clock(s):
            return time.strftime("%H:%M", time.localtime(s))
        if not when:
            return "<b>not enough water</b> in the next 24 hours"
        if when[0][1] - when[0][0] > 86000:
            return "enough water for the next 24 hours"
        return "enough water " + ", ".join(f"{'now' if a - now < 300 else clock(a)}–{clock(b)}" for a, b in when[:3])

    # ------------------------------------------------------------------ its card
    def build_hazard_buttons(self):
        """Shown on the card of an own mark."""
        self.hz_note = keyboard_on_focus(Gtk.Entry(placeholder_text="What to know about it", width_chars=30), self)
        self.hz_depth = keyboard_on_focus(Gtk.Entry(placeholder_text="Depth on the chart, at lowest tide (m)", width_chars=20), self)
        self.hz_size = dropdown([s[0] for s in SIZES], 0)
        self.hz_warn = dropdown([w[0] for w in WARN], 0)
        box = vbox(self.hz_note, self.hz_depth, hbox(self.hz_size, self.hz_warn, spacing=8), button("Save", self.on_hazard_edit, "big accent-btn"),
                   spacing=8, margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        self.hz_edit_pop = typing_popover(box)
        self.hz_edit_pop.connect("show", lambda *_: self.fill_hazard_edit())
        edit = Gtk.MenuButton(popover=self.hz_edit_pop)
        edit.set_child(hbox(Gtk.Image(icon_name=sym("edit")), Gtk.Label(label="Details"), spacing=8))
        edit.add_css_class("pill")
        self.hz_still = button("Still there", self.on_still_there, "pill", "check")
        gone = two_taps(button("Gone", None, "pill destructive-action", "delete"), "Tap again to delete", self.on_hazard_gone)
        self.hz_buttons = hbox(edit, self.hz_still, gone, spacing=8, visible=False)
        return self.hz_buttons

    def fill_hazard_edit(self):
        h = self.sel_obj
        self.hz_note.set_text(h.get("note") or "")
        self.hz_depth.set_visible(h["kind"] == "shallow")
        self.hz_depth.set_text(f"{h['depth_m']:g}" if h.get("depth_m") is not None else "")
        self.hz_size.set_selected(next((i for i, s in enumerate(SIZES) if s[1] == h.get("radius_m", 0)), 0))
        self.hz_warn.set_selected(next((i for i, w in enumerate(WARN) if w[1] == h.get("warn_km")), 0))

    def on_hazard_edit(self):
        h, more = self.sel_obj, {}
        if h["kind"] == "shallow" and self.hz_depth.get_text().strip():
            try:
                more["depth_m"] = float(self.hz_depth.get_text().replace(",", "."))
            except ValueError:
                self.toast("The depth must be a number, such as 1.4")
                return
        self.hazards.change(h, note=self.hz_note.get_text().strip(), radius_m=SIZES[self.hz_size.get_selected()][1],
                            warn_km=WARN[self.hz_warn.get_selected()][1], **more)
        self.hz_edit_pop.popdown()
        self.update_info()
        self.hazards_changed()

    def on_still_there(self):
        self.hazards.still_there(self.sel_obj)
        self.update_info()
        self.hazards_changed()

    def on_hazard_gone(self):
        self.hazards.remove(self.sel_obj)
        self.on_clear()
        self.hazards_changed()

    def hazard_card(self, h):
        """Title and lines of its card."""
        now, lines = time.time(), []
        own = "source" not in h
        kind = hazards.KINDS[h["kind"]][0]
        if own and hazards.title(h) != kind:
            lines.append(esc(kind))
        if h.get("note"):
            lines.append(esc(h["note"]))
        if h.get("end"):
            lines.append(f"Until {time.strftime('%b %d %Y, %H:%M', time.localtime(h['end']))}")
        if h.get("radius_m"):
            lines.append(f"About {metres(h['radius_m'])} around")
        if h["kind"] == "shallow":
            lines += self.water_lines(h)
        if own:
            t = f"Marked {ago(h['ts'])}"
            if hazards.to_check(h, now):
                t += " · <b>is it still there?</b> No warnings until you confirm it"
            else:
                t += f" · warns from {metres(hazards.warn_m(h))}"
        else:
            t = reports.SOURCES[h["source"]] + (f" · since {time.strftime('%b %d %H:%M', time.localtime(h['ts']))}" if h.get("ts") else "")
            t += f" · asked {ago(self.hazards.fetched(h))}"
            if not self.hazards.live(h, now):
                t += " · <b>too old to warn</b>"
        lines.append(f"<span alpha='70%'>{t}</span>")
        return esc(hazards.title(h)), lines

    def water_lines(self, h):
        """Depth now and when there's enough water, from the tide predictions saved on the tablet."""
        if h.get("depth_m") is None:
            return ["Add the depth at lowest tide (as on the chart) under Details to see when there's enough water"]
        out = f"Depth {units.chart_depth(h['depth_m'])} at lowest tide"
        lat, lon = hazards.middle(h)
        t = self.tides.summary(lat, lon)
        if not t or t[1] > 60:
            return [out + " · no saved tides near it"]
        now, ev = time.time(), [(e[0].timestamp(), e[1]) for e in t[2]]
        tide = hazards.tide_at(ev, now)
        if tide is None:
            return [out + " · the saved tides are out of date"]
        lines = [f"{out} · now about <b>{units.depth(h['depth_m'] + tide)}</b> (tide at {esc(t[0]['name'])}, {t[1]:.0f} km)"]
        need = self.water_need()
        if need:
            lines.append(f"For the {units.depth(need)} your boat needs, {units.depth(need - self.settings['draft_m'])} of it under the keel: "
                         + self.water_times(hazards.enough_water(ev, h["depth_m"], need, now), now))
        else:
            lines.append("Set your boat's draft (System, Settings, Boat and hazards) to see when there's enough water")
        return lines

    # ------------------------------------------------------------------ on the map
    def draw_hazards(self, cr, v):
        now, taken, shown = time.time(), set(), []
        s, w, n, e = v.bounds()
        spare = 25 * (n - s) / v.h
        for h in sorted(self.hazards_here(), key=lambda h: ("source" in h, h.get("quiet", False), h["kind"] in ("aid", "notice"))):
            quiet, own = h.get("quiet"), "source" not in h
            if not own and h is not self.sel_obj and (h.get("wide") or v.zoom < ((10 if quiet else 7) if h["source"] == "coastguard" else 7 if quiet else 5)):
                continue
            a, b, c, d = h.get("box") or hazards.box(h)
            if c < s - spare or a > n + spare or d < w - 2 * spare or b > e + 2 * spare:
                continue
            pts = [v.to_px(*p) for p in h["pts"]]
            x, y = pts[len(pts) // 2]
            if h.get("area"):
                x, y = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
            if not own:                     # those that would lie on each other wait until you zoom in
                cell = round(x / 11), round(y / 11)
                if any((cell[0] + i, cell[1] + j) in taken for i in (-1, 0, 1) for j in (-1, 0, 1)):
                    continue
                taken.add(cell)
            shown.append((h, pts, x, y))
        for h, pts, x, y in reversed(shown):            # the important ones last, on top
            quiet = h.get("quiet")
            shut = h.get("blocks", hazards.KINDS[h["kind"]][5])
            col = (0.45, 0.45, 0.50) if not self.hazards.live(h, now) else (0.80, 0.10, 0.10) if shut or h["kind"] == "fire" else (0.90, 0.47, 0.05)
            if len(pts) > 1:
                cr.new_path()
                for i, p in enumerate(pts):
                    (cr.move_to if i == 0 else cr.line_to)(*p)
                if h.get("area"):
                    cr.close_path()
                    cr.set_source_rgba(*col, 0.15)
                    cr.fill_preserve()
                thin = 2 if quiet or h.get("area") else 4
                cr.set_source_rgba(1, 1, 1, 0.85)
                cr.set_line_width(thin + 3)
                cr.stroke_preserve()
                cr.set_source_rgba(*col, 0.95)
                cr.set_line_width(thin)
                cr.stroke()
            r = h.get("radius_m", 0) / max(self.map.m_per_px(v, h["pts"][0][0]), 1e-9)
            if r > 14:
                cr.new_path()
                cr.arc(x, y, r, 0, 2 * math.pi)
                cr.set_source_rgba(*col, 0.15)
                cr.fill_preserve()
                cr.set_source_rgba(*col, 0.8)
                cr.set_line_width(2)
                cr.stroke()
            icons.sign(cr, hazards.KINDS[h["kind"]][1], x, y, 10 if quiet else 14, col)
            self.map.hits.append((x, y, "hazard", h))
        if self.map_tool == "hazard" and self.hz_at:
            x, y = v.to_px(*self.hz_at)
            cr.set_source_rgba(1, 1, 1, 0.9)
            cr.set_line_width(5)
            for w, c in ((6, (1, 1, 1, 0.9)), (3, (0.80, 0.10, 0.10, 1))):
                cr.set_source_rgba(*c)
                cr.set_line_width(w)
                cr.new_path()
                cr.arc(x, y, 14, 0, 2 * math.pi)
                cr.stroke()

    def hazards_here(self):
        """What belongs on this map: own marks, and reports about the roads or, on Marine, about the water."""
        mode = "boat" if self.state.get("base") == "marine" else "car"
        return [h for h in self.hazards.all() if "source" not in h or hazards.matters(h, mode)]

    def hazard_rows(self, dist):
        """For the list: the nearest first."""
        ref = self.home()
        now = time.time()
        out = []
        for h in sorted(self.hazards_here(), key=lambda h: self.hazards_km(h, ref))[:60]:
            p = hazards.middle(h)
            state = "" if self.hazards.live(h, now) else "check it · " if "source" not in h else "old · "
            out.append((esc(hazards.title(h)), f"{state}{dist(*p)}{' · ' + esc(h['note'][:90]) if h.get('note') else ''}", None, "hazard", h))
        return out

    @staticmethod
    def hazards_km(h, ref):
        return dist_bearing(*ref, *hazards.middle(h))[0]
