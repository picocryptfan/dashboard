"""Everything about the GPS: the satellite page, the trust sign, the driving modes, exact marking, the path behind us,
area alerts and sharing the position over Wi-Fi."""
import math
import sys
import threading
import time
from datetime import datetime

import cairo
from gi.repository import GLib, Gtk

import areas
import blackbox
import datalayers
import dem
import feeds
import gpschip
import gpsshare
import phonegps
import gpstrust
import marine
import motion
import nav
import pathlog
import roadsnap
import store
import units
from geo import dist_bearing, fmt_dm, to_grid
from icons import FONT
from ui import L, button, card, face, hbox, icon_button, keyboard_on_focus, scrolled, toggle_group, two_taps, vbox

SYSTEMS = {0: ("GPS", (0.38, 0.65, 0.98)), 1: ("WAAS", (0.98, 0.75, 0.14)), 2: ("Galileo", (0.65, 0.55, 0.98)),
           3: ("BeiDou", (0.95, 0.45, 0.45)), 5: ("QZSS", (0.6, 0.6, 0.65)), 6: ("GLONASS", (0.29, 0.83, 0.6))}
LEVELS = {"good": ("GPS", "good"), "weak": ("GPS weak", "warn"), "doubtful": ("GPS doubtful", "bad"), "none": ("No GPS", "bad")}
MODE_WORDS = {"car": "Car: expects road speeds and turns", "boat": "Boat: assumes sea level", "foot": "On foot: smooths slow movement",
              "general": "General: works everywhere"}
PARKED_M = 60


def prn(s):
    """The number printed on the satellite picture."""
    return s["PRN"] if s.get("gnssid") == 1 else s.get("svid") or s["PRN"]


class GpsPage:
    # ------------------------------------------------------------------ start (before the pages are built)
    def init_gps(self):
        self.chip = gpschip.Chip()
        self.picker = gpschip.Picker()
        self.trust = gpstrust.Trust()
        self.trust_now = ("none", ["no position yet"])
        self.areas = areas.Areas()
        self.grid_watch = areas.GridWatch(to_grid, self.state.get("grid_alert") or 6)
        self.trace = pathlog.Trace()
        self.box = blackbox.BOX = blackbox.Recorder(on=self.state.get("record_trips", True) and not store.READONLY)
        self.share = gpsshare.Share()
        self.phone = phonegps.Phone(lambda p: GLib.idle_add(self.on_phone, p))
        self.average = None             # (gpstrust.Average, waypoint) while marking exactly
        self.surround = {}              # what the map data says about here: water, ground (m), clock (s off)
        self.surround_busy = False
        self.surround_at = self.clock_at = 0
        self.motion = motion.Motion()
        self.bridge = motion.Bridge()
        self.still = motion.Still()
        self.matcher = roadsnap.RoadMatcher()
        saved = self.state.get("deviation") or {}
        self.deviation = {k: motion.Deviation(saved.get(k)) for k in ("car", "boat")}
        self.mount = None               # the vehicle whose compass table applies now
        self.steady = []                # the last courses, to see whether we drive straight
        self.shown = None               # where the map draws us: (lat, lon, "gps"/"road"/"still"/"estimated"/"lost", ± m, course)
        self.estimating = False
        self.area_event = None
        self.area_ring_at = 0
        self.draft_kind, self.draft_pts = "circle", []

    def start_gps(self):
        GLib.timeout_add(int(blackbox.FREEZE_S * 1000), self.box.watch, priority=GLib.PRIORITY_HIGH)
        self.chip.start()
        self.matcher.start()
        if not self.testing:
            self.motion.start()
        if self.state.get("share_gps") and not self.testing:
            self.share.start()
        if self.state.get("phone_gps") and not self.testing:
            threading.Thread(target=self.phone.start, daemon=True).start()

    def stop_gps(self):
        self.chip.close()
        self.trace.flush()
        self.share.stop()
        self.phone.stop()
        if t := self.box.stop():
            t.join(5)

    # ------------------------------------------------------------------ every real position
    def on_real_fix(self, m):
        now, lat, lon, speed = time.monotonic(), m["lat"], m["lon"], m.get("speed")
        acc = m.get("eph")
        sea = m.get("altMSL", m.get("alt"))
        off = None
        if self.surround.get("clock_ok") and m.get("time"):
            try:
                off = datetime.fromisoformat(m["time"].replace("Z", "+00:00")).timestamp() - time.time()
            except ValueError:
                pass
        self.trust.fix(now, lat, lon, speed, acc, m.get("time"), off, sea if m["mode"] == 3 else None, self.surround.get("ground"))
        if m.get("other"):
            self.trust.compare(now, (lat, lon), acc, m["other"])
        self.trust.hardware(self.chip.hw)
        self.trust_now = self.trust.verdict(now)
        self.chip.fix(lat, lon, m.get("altHAE", sea), acc)
        if (acc or 0) > gpstrust.ROUGH or self.trust.doubts.keys() & {"jump", "drift", "frozen"}:         # wait until it has settled
            return
        if self.picker.mode == "car":
            self.bridge.fix(now, lat, lon, speed, m.get("track"), acc, self.motion.yaw)
        else:
            self.bridge.last = None
        if self.state.get("keep_path", True):
            self.trace.add(lat, lon, sea, acc, time.time())
        for a, what in self.areas.update(now, lat, lon, acc):
            self.on_area(a, what)
        self.check_hazards(time.time(), lat, lon, speed, m.get("track"))
        if self.state.get("grid_alert"):
            g = self.grid_watch.update(lat, lon)
            if g:
                self.toast(f"New grid square: {g}")
                self.speaker.say(f"New grid square: {' '.join(g)}")
                if not self.testing:
                    nav.notify("New grid square", g)
        if self.average:
            self.feed_average(now, lat, lon, speed, acc)

    # ------------------------------------------------------------------ what the map shows (alarms and tracks never use this)
    def show_fix(self, m):
        """After every position, real or simulated: decide where to draw us."""
        now, (lat, lon) = time.monotonic(), self.me
        acc, speed, course = m.get("eph"), self.speed or 0, self.course
        self.shown = (lat, lon, "gps", acc, course)
        if self.estimating:
            self.estimating = False
        if self.state.get("follow_roads", True) and (self.picker.mode == "car" or self.sim) and speed > 2.5:
            self.matcher.add(now, lat, lon, acc, course)
            p = self.matcher.place(now, lat, lon, speed, course)
            if p:
                self.shown = (p[0], p[1], "road", acc, course)
        elif self.sim or self.nav.anchor or self.picker.mode == "boat" or self.surround.get("water"):
            pass                                        # a boat is never really still
        else:
            p = self.still.place(lat, lon, acc, speed, self.motion.quiet_s if self.motion.works else 0)
            if p:
                self.shown = (p[0], p[1], "still", acc, course)

    def step_estimate(self):
        """Four times a second while the GPS is silent in the car: where we probably are."""
        if self.sim or not self.fix_at:
            self.estimating = False
            return False
        now = time.monotonic()
        if now - self.fix_at < 2.5:                     # it's back
            self.estimating = False
            return False
        road = self.matcher.road
        e = self.bridge.estimate(now, self.motion.yaw, bool(road and road["tunnel"])) if self.picker.mode == "car" else None
        if not e:
            self.estimating = False
            self.shown = (*self.me, "lost", None, None)
        else:
            lat, lon, course, err = e
            speed = self.bridge.last[3]
            if self.state.get("follow_roads", True):
                self.matcher.add(now, lat, lon, err, course)
                p = self.matcher.place(now, lat, lon, speed, course)
                if p:
                    self.bridge.settle(*p)
                    lat, lon = p[:2]
            self.shown = (lat, lon, "estimated", err, course)
            if self.follow:
                self.map.follow_to(lat, lon)
        self.map.position_moved()
        return self.estimating

    def show_road(self):
        """The name and speed limit of the road, at the bottom of the map."""
        r = self.matcher.road
        busy = self.info_rev.get_reveal_child() or self.map_tool or self.trail or self.wx_bar.get_visible() or self.reach_bar.get_visible()
        on = bool(r and self.shown and self.shown[2] in ("road", "estimated") and not busy and (r["name"] or r["limit"]))
        self.road_box.set_visible(on)
        if on:
            self.road_lbl.set_text(r["name"])
            self.road_lbl.set_visible(bool(r["name"]))
            self.limit_lbl.set_visible(bool(r["limit"]))
            if r["limit"]:
                self.limit_lbl.set_text(f"{r['limit']:.0f}")
                fast = (self.speed or 0) * 3.6 > r["limit"] * 1.05 + 2
                (self.limit_lbl.add_css_class if fast else self.limit_lbl.remove_css_class)("fast")

    def build_road_box(self):
        self.road_lbl = L("", "road-name", wrap=False, ellipsize=3, max_width_chars=28, valign=Gtk.Align.CENTER)
        self.limit_lbl = L("", "limit", wrap=False, xalign=0.5)
        self.limit_lbl.set_tooltip_text("Speed limit from OpenStreetMap. The sign at the road counts.")
        self.road_box = hbox(self.road_lbl, self.limit_lbl, spacing=12, cls="infocard road", halign=Gtk.Align.CENTER,
                             valign=Gtk.Align.END, margin_bottom=14, visible=False)
        return self.road_box

    # ------------------------------------------------------------------ the compass
    def compass_error(self, heading):
        """Degrees to add to the compass: what was learned in this vehicle, or else the correction set by hand."""
        d = self.deviation.get(self.mount)
        learned = d.correction(heading) if d and self.state.get("auto_compass", True) else None
        return self.state.get("compass_offset", 0.0) if learned is None else learned

    def learn_compass(self, mode, fresh):
        """Once a second: driving straight and fast enough, the GPS course is the true heading."""
        if mode in self.deviation:
            self.mount = mode
        elif mode == "foot":
            self.mount = None
        ok = fresh and mode in self.deviation and self.course is not None and self.trust_now[0] in ("good", "weak") \
            and (self.speed or 0) > (6 if mode == "car" else 2.5) and self.compass.mag is not None
        self.steady = (self.steady + [self.course])[-6:] if ok else []
        if len(self.steady) < 6 or any(abs(roadsnap.turn(self.course, c)) > 4 for c in self.steady):
            return
        if self.deviation[mode].learn((self.compass.mag + self.declination()) % 360, self.course):
            self.state["deviation"] = {k: d.bins for k, d in self.deviation.items()}
            self.save_state()

    def forget_compass(self):
        self.deviation = {k: motion.Deviation() for k in self.deviation}
        self.state.pop("deviation", None)
        self.save_state()

    def note_shaking(self, fresh):
        """Counts how much the tablet shakes standing and driving: tells later where the limit for "still" should be."""
        v = self.speed
        kind = None if not fresh or v is None or self.sim else "stand" if v < 0.2 else "drive" if v > 8 else None
        if kind and self.motion.works:
            h = self.state.setdefault("shaking", {}).setdefault(kind, [0] * 16)
            h[min(15, int(self.motion.shake * 10))] += 1

    def tick_gps(self):
        """Once a second: pick the mode, show the trust sign, keep an area alert ringing."""
        now = time.monotonic()
        kmh = (self.speed or 0) * 3.6 if self.fix_at and now - self.fix_at < 5 else None
        kind = self.route_kind(self.route) if self.guiding and self.route else None
        if self.guiding and self.sim:
            kind = None
        mode = self.picker.update(now, kmh, self.surround.get("water"), kind == "road", kind == "trail" or bool(self.trail),
                                  self.state.get("gps_mode", "auto"))
        self.chip.want(mode, 1 if self.saver else self.picker.hz(now, kmh))
        self.motion.turning = mode == "car"
        self.learn_compass(mode, kmh is not None and not self.sim)
        self.note_shaking(kmh is not None)
        if self.fix_at and now - self.fix_at >= 2.5 and not self.estimating and not self.sim:
            self.estimating = True
            if self.step_estimate():
                GLib.timeout_add(250, self.step_estimate)
        self.show_road()
        if not self.sim:
            self.trust_now = self.trust.verdict(now)
        level, why = self.trust_now
        text, cls = LEVELS[level]
        if (text, cls) != getattr(self, "trust_shown", None):
            self.trust_shown = (text, cls)
            face(self.chip_gps, text, "satellite_alt")
            for c in ("good", "warn", "bad"):
                (self.chip_gps.add_css_class if c == cls else self.chip_gps.remove_css_class)(c)
        self.chip_gps.set_tooltip_text(", ".join(why) or "The position can be trusted")
        self.look_around(now)
        if self.area_event and self.area_event[0].get("loud") and now - self.area_ring_at > 8:
            self.area_ring_at = now
            if not self.testing:
                nav.play(nav.ALARM_SOUND, 2)
        if self.stack.get_visible_child_name() == "gps":
            self.show_gps()
        return True

    def look_around(self, now):
        """Water or land here, the height of the ground, and whether the tablet's clock is a fair judge. In the background."""
        if self.surround_busy or not self.me or self.sim or now - self.surround_at < 5:
            return
        self.surround_busy, self.surround_at = True, now
        lat, lon = self.me
        clock = now - self.clock_at > 60
        if clock:
            self.clock_at = now

        def work():
            got = {}
            try:
                got["water"] = marine.on_water(self.map.renderer, lat, lon)
                got["ground"] = dem.elevation(lat, lon) if dem.available() else None
                got["lane"] = datalayers.lane_at(lat, lon) if got["water"] else None
                if clock:           # right only if it was set by the internet, not by this same GPS
                    got["clock_ok"] = feeds.clock_by_net()
            except Exception:
                sys.excepthook(*sys.exc_info())

            def done():
                self.surround.update(got)
                if self.picker.mode == "boat" and "lane" in got:
                    self.check_lane(time.monotonic(), got["lane"])
                self.surround_busy = False
                return False
            GLib.idle_add(done)
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ the page
    def build_gps_page(self):
        back = icon_button("arrow_back", "Back", "fab")
        back.connect("clicked", lambda *_: self.go_page("map"))
        self.g_level = L("", "value-l", wrap=False)
        self.g_why = L("", "body dim", hexpand=True)
        head = hbox(back, self.g_level, self.g_why, spacing=14)
        self.g_sky = Gtk.DrawingArea(content_height=262, hexpand=True)
        self.g_sky.set_draw_func(self.draw_sky)
        self.g_bars = Gtk.DrawingArea(content_height=164, hexpand=True)
        self.g_bars.set_draw_func(self.draw_bars)
        self.g_noise = Gtk.DrawingArea(content_height=30, hexpand=True)
        self.g_noise.set_draw_func(self.draw_noise)
        self.g_noise_lbl = L("", "body")
        self.g_pos = L("", "body")
        self.g_more = L("", "row-sub")
        self.g_mode = toggle_group([("auto", "Auto"), ("car", "Car"), ("boat", "Boat"), ("foot", "Foot")],
                                   self.state.get("gps_mode", "auto"), self.on_gps_mode)
        self.g_mode_lbl = L("", "row-sub")

        def switch(on, cb):
            s = Gtk.Switch(active=bool(on), valign=Gtk.Align.CENTER)
            s.connect("notify::active", lambda s, _p: cb(s.get_active()))
            return s
        self.g_path_lbl = L("", "row-sub")
        erase = self.g_erase = two_taps(button("Erase", None, "pill"), "Sure?", self.on_erase_path)
        sw = self.g_sw = {"path": switch(self.state.get("keep_path", True), lambda on: self.set_state("keep_path", on)),
                          "record": switch(self.state.get("record_trips", True), self.on_record_trips), "share": switch(self.state.get("share_gps"), self.on_share), "phone": switch(self.state.get("phone_gps"), self.on_phone_switch),
                          "roads": switch(self.state.get("follow_roads", True), lambda on: (self.set_state("follow_roads", on), self.matcher.forget()))}
        path = card("My path", hbox(L("Remember where I went (30 days, only on this device)", "body", hexpand=True),
                                    sw["path"]),
                    self.g_path_lbl,
                    hbox(L("Record trips, to find faults in the dashboard (only on this device)", "body", hexpand=True),
                         sw["record"]),
                    hbox(button("Go back the way I came", self.on_way_back, "pill accent-btn", "undo"), erase), icon="hiking")
        self.g_park = Gtk.Switch(active=bool(self.parked()), valign=Gtk.Align.CENTER)
        self.g_park.connect("notify::active", self.on_park)
        gr = self.state.get("grid_alert") or 0
        self.g_grids = toggle_group([("0", "Off"), ("4", "FN25"), ("6", "FN25dk")], str(gr), self.on_grid_alert)
        alerts = card("Alerts", hbox(L(f"Parked: alarm if it moves more than {PARKED_M} m (only while the device is awake)", "body",
                                       hexpand=True), self.g_park),
                      hbox(L("New grid square", "body", hexpand=True, width_chars=8),
                           self.g_grids),
                      button("Draw an area or line on the map", lambda: self.start_area(), "pill", "edit"), icon="notifications_active")
        self.g_share_lbl = L("", "row-sub")
        share = card("Share my position", hbox(L("For a phone, laptop or chart plotter on the same Wi-Fi. Anyone on that Wi-Fi can see it.",
                                                 "body", hexpand=True), sw["share"]),
                     self.g_share_lbl, icon="wifi")
        roads = hbox(L("Keep me on the road when driving", "body", hexpand=True), sw["roads"])
        g = Gtk.Grid(column_spacing=12, row_spacing=12, column_homogeneous=True)
        g.attach(card("Satellites overhead", self.g_sky, icon="public"), 0, 0, 1, 1)
        g.attach(card("Signal strength", self.g_bars, self.g_noise, self.g_noise_lbl, icon="equalizer"), 1, 0, 1, 1)
        g.attach(card("Position", self.g_pos, self.g_more, self.g_mode, self.g_mode_lbl, roads, icon="my_location"), 2, 0, 1, 1)
        for i, c in enumerate((path, alerts, share)):
            g.attach(c, i, 1, 1, 1)
        return scrolled(vbox(head, g, spacing=10, margin_top=8, margin_bottom=8, margin_start=14, margin_end=14))

    def open_gps(self):
        for b in self.nav_btns.values():        # it isn't in the page list, so none of those is the open one
            if b.get_active():
                b.set_active(False)
        self.on_nav("gps")
        self.show_gps()

    def set_state(self, key, value):
        self.state[key] = value
        self.save_state()

    def on_gps_mode(self, k):
        if k:
            self.set_state("gps_mode", k)

    def on_grid_alert(self, k):
        self.set_state("grid_alert", int(k or 0))
        self.grid_watch = areas.GridWatch(to_grid, int(k or 0) or 6)

    def on_share(self, on):
        self.set_state("share_gps", on)
        if not self.testing:
            threading.Thread(target=self.share.start if on else self.share.stop, daemon=True).start()

    def on_phone_switch(self, on):
        self.set_state("phone_gps", on)
        if not self.testing:
            threading.Thread(target=self.phone.start if on else self.phone.stop, daemon=True).start()

    def on_phone(self, p):
        """The phone's position: whether it counts, and whether it agrees with ours, is decided in cx_position."""
        return hasattr(self, "cx_position") and self.cx_position(p, phone=True)

    def show_gps(self):
        level, why = self.trust_now
        self.g_level.set_text({"good": "Position good", "weak": "Position weak", "doubtful": "Don't trust this position",
                               "none": "No position"}[level])
        for c in ("good", "warn", "bad"):
            self.g_level.remove_css_class(c)
        self.g_level.add_css_class(LEVELS[level][1])
        self.g_why.set_text(", ".join(why).capitalize() if why else "Enough satellites, clear signals, and it moves the way it should.")
        for a in (self.g_sky, self.g_bars, self.g_noise):
            a.queue_draw()
        hw, sky, st = self.chip.hw, self.trust.sky, self.chip.status
        if hw:
            state = {0: "", 1: " · no problem found", 2: " · disturbs the signal", 3: " · blocks the signal"}[hw["monitor"]]
            self.g_noise_lbl.set_text(f"Interference {hw['jam'] / 2.55:.0f}%{state}" + (" · antenna fault" if hw["antenna"] in (3, 4) else "")
                                     + "\nWhite mark: the usual value for this device")
        else:
            self.g_noise_lbl.set_text("Interference: waiting for the receiver")
        acc = self.trust.acc
        kn = (self.speed or 0) * 1.943844
        self.g_pos.set_text("\n".join(x for x in (
            fmt_dm(*self.me) if self.me else "Waiting for a position",
            f"Accurate to about {acc:.0f} m" if acc and self.me else "",
            f"{(self.speed or 0) * 3.6:.0f} km/h ({kn:.1f} kn)" + (f" · {units.height(self.alt)} above sea level" if self.alt is not None else "")
            if self.me else "") if x))
        self.g_more.set_text(" · ".join(x for x in (
            f"{sky['used']} satellites used, {sky['seen']} heard" if sky else "",
            "WAAS corrections on" if st.get("waas") else "no WAAS signal" if "waas" in st else "",
            f"first position took {st['ttff_s'] / 60:.1f} min" if st.get("ttff_s", 0) > 90 else
            f"first position took {st['ttff_s']:.0f} s" if st.get("ttff_s") else "") if x))
        self.g_mode_lbl.set_text(f"{MODE_WORDS[self.picker.mode]} · {self.chip.set.hz} update{'s' if self.chip.set.hz > 1 else ''} a second"
                                 + (f"\n{self.chip.note}" if self.chip.note else ""))
        pts = self.trace.recent
        self.g_path_lbl.set_text("The path can't be saved. Is the disk full?" if self.trace.failed else
                                 f"{units.far((sum(dist_bearing(*a[:2], *b[:2])[0] for p in self.trace.lines() for a, b in zip(p, p[1:]))) * 1000)} in the last 24 hours"
                                 if len(pts) > 1 else "Nothing yet: it starts when you move")
        sh = self.share
        self.g_share_lbl.set_text(sh.error or "Off" if not sh.server else
                                  (" or ".join(f"{a} port {gpsshare.PORT}" for a, _ in sh.nets) or "Not on a private network yet")
                                  + f" (TCP, NMEA) · {len(sh.clients)} connected")

    # ---------------- drawings
    def draw_sky(self, area, cr, w, h):
        r = min(w, h) / 2 - 16
        cx, cy = w / 2, h / 2
        cr.select_font_face(FONT)
        cr.set_line_width(1)
        for el in (0, 30, 60):
            cr.set_source_rgba(1, 1, 1, 0.22 if el == 0 else 0.12)
            cr.arc(cx, cy, r * (90 - el) / 90, 0, 2 * math.pi)
            cr.stroke()
        cr.set_source_rgba(1, 1, 1, 0.12)
        cr.move_to(cx - r, cy); cr.line_to(cx + r, cy); cr.move_to(cx, cy - r); cr.line_to(cx, cy + r); cr.stroke()
        cr.set_font_size(13)
        cr.set_source_rgba(1, 1, 1, 0.65)
        for t, x, y in (("N", 0, -r - 4), ("E", r + 9, 5), ("S", 0, r + 14), ("W", -r - 9, 5)):
            cr.move_to(cx + x - cr.text_extents(t).width / 2, cy + y)
            cr.show_text(t)
        sats = [s for s in self.trust.sky.get("list", []) if (s.get("el") or -1) >= 0 and s.get("az") is not None]
        for s in sorted(sats, key=lambda s: s.get("ss") or 0):
            a, d = math.radians(s["az"]), r * (90 - s["el"]) / 90
            x, y = cx + d * math.sin(a), cy - d * math.cos(a)
            _, col = SYSTEMS.get(s.get("gnssid"), ("", (0.6, 0.6, 0.65)))
            heard = (s.get("ss") or 0) > 0
            cr.new_path()                       # the text before left the pen where it ended
            cr.arc(x, y, 12, 0, 2 * math.pi)
            if s.get("used"):
                cr.set_source_rgb(*col)
                cr.fill()
            else:
                cr.set_source_rgba(0.07, 0.09, 0.13, 0.9)
                cr.fill_preserve()
                cr.set_source_rgba(*col, 0.9 if heard else 0.35)
                cr.set_line_width(1.6)
                cr.stroke()
            cr.set_source_rgba(*((0.03, 0.05, 0.09) if s.get("used") else (1, 1, 1)), 1 if s.get("used") or heard else 0.45)
            t = str(prn(s))
            cr.set_font_size(12 if len(t) < 3 else 10)
            e = cr.text_extents(t)
            cr.move_to(x - e.x_advance / 2, y + e.height / 2)
            cr.show_text(t)

    def draw_bars(self, area, cr, w, h):
        sats = sorted((s for s in self.trust.sky.get("list", []) if (s.get("ss") or 0) > 0), key=lambda s: -s["ss"])
        cr.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(12)
        base, top = h - 40, 14
        for v in (20, 40):
            y = base - (base - top) * v / 50
            cr.set_source_rgba(1, 1, 1, 0.12)
            cr.move_to(22, y); cr.line_to(w, y); cr.stroke()
            cr.set_source_rgba(1, 1, 1, 0.5)
            cr.move_to(0, y + 4); cr.show_text(str(v))
        if not sats:
            cr.set_source_rgba(1, 1, 1, 0.6)
            cr.set_font_size(14)
            cr.move_to(28, h / 2 - 10)
            cr.show_text("No satellite heard. It needs a view of the sky.")
        n = max(len(sats), 12)
        step = (w - 26) / n
        for i, s in enumerate(sats):
            _, col = SYSTEMS.get(s.get("gnssid"), ("", (0.6, 0.6, 0.65)))
            x, bh = 26 + i * step, (base - top) * min(s["ss"], 50) / 50
            cr.rectangle(x + 1, base - bh, step - 3, bh)
            cr.set_source_rgba(*col, 1 if s.get("used") else 0.35)
            cr.fill()
            if step >= 15:
                cr.set_source_rgba(1, 1, 1, 0.7)
                cr.set_font_size(11)
                t = str(prn(s))
                cr.move_to(x + step / 2 - 1 - cr.text_extents(t).x_advance / 2, base + 13)
                cr.show_text(t)
        x = 0
        cr.set_font_size(12.5)
        for k in (0, 6, 1):
            name, col = SYSTEMS[k]
            cr.set_source_rgb(*col)
            cr.new_path()
            cr.arc(x + 5, h - 8, 5, 0, 2 * math.pi); cr.fill()
            cr.set_source_rgba(1, 1, 1, 0.75)
            cr.move_to(x + 14, h - 4); cr.show_text(name)
            x += 26 + cr.text_extents(name).x_advance
        cr.set_source_rgba(1, 1, 1, 0.55)
        cr.move_to(x, h - 4); cr.show_text("· pale: heard, not used")

    def draw_noise(self, area, cr, w, h):
        jam = self.chip.hw.get("jam", 0) / 255
        y, bh = 12, 10
        cr.rectangle(0, y, w, bh)
        cr.set_source_rgba(1, 1, 1, 0.10)
        cr.fill()
        g = cairo.LinearGradient(0, 0, w, 0)
        for p, c in ((0, (0.29, 0.83, 0.6)), (0.6, (0.98, 0.75, 0.14)), (1, (0.95, 0.4, 0.4))):
            g.add_color_stop_rgb(p, *c)
        cr.rectangle(0, y, w * jam, bh)
        cr.set_source(g)
        cr.fill()
        if self.trust.jam_usual is not None:            # this tablet's usual value
            x = w * self.trust.jam_usual / 255
            cr.set_source_rgba(1, 1, 1, 0.9)
            cr.rectangle(min(x, w - 2), y - 4, 2, bh + 8)
            cr.fill()

    # ------------------------------------------------------------------ the path behind us
    def on_way_back(self):
        t = self.trace.trip()
        if not t:
            self.toast("There is no path to go back along yet.")
            return
        self.go_page("map")
        self.on_clear()
        self.trail = nav.TrailFollow(t, reverse=True)
        self.trail_chip.set_visible(True)
        km = self.trail.km
        self.toast(f"Follow the line back: {units.far(km * 1000)} to where you set off")
        self.map.queue_draw()

    def on_erase_path(self):
        self.trace.erase()
        self.box.erase()
        self.toast("The path and the recorded trips are erased.")
        self.map.queue_draw()

    # ------------------------------------------------------------------ marking a place exactly
    def on_mark_exactly(self):
        w = self.sel_obj if self.sel_kind == "wpt" else None
        if self.average:
            self.average = None
        elif not w or not self.me or self.gps_lost or self.sim:
            self.toast("That needs a real GPS position.")
        elif dist_bearing(*self.me, w["lat"], w["lon"])[0] > 0.1:
            self.toast("You are too far from that waypoint. Stand where it should be.")
        else:
            self.average = (gpstrust.Average(90), w)
            self.toast("Stay still for a minute and a half.")
        self.update_info()

    def feed_average(self, now, lat, lon, speed, acc):
        avg, w = self.average
        first = avg.points[0] if avg.points else None
        gone = first and dist_bearing(first[1], first[2], lat, lon)[0] * 1000 > 40
        if (speed or 0) > 2 or gone or w not in self.nav.waypoints:
            self.average = None
            if w in self.nav.waypoints:
                self.toast("Stopped: you moved. The waypoint stays where it was.")
        elif self.trust_now[0] in ("good", "weak"):
            avg.add(now, lat, lon, acc)
            if avg.progress(now) >= 1:
                la, lo, spread = avg.result()
                moved = dist_bearing(w["lat"], w["lon"], la, lo)[0] * 1000
                w.update(lat=la, lon=lo, grid=to_grid(la, lo, 6), avg_s=avg.seconds, spread_m=round(spread, 1))
                self.nav.save_waypoints()
                self.average = None
                self.toast(f"{w['name']} is exact now (moved {moved:.1f} m).")
                if self.sel_obj is w:
                    self.selected = (la, lo)
        if self.sel_kind == "wpt" and self.sel_obj is w and (not self.average or len(avg.points) % 5 == 0):
            self.update_info()

    def average_line(self, w):
        if self.average and self.average[1] is w:
            avg = self.average[0]
            r = avg.result()
            pct = avg.progress(time.monotonic()) * 100
            return f"<b>Marking exactly: {pct:.0f}%</b>" + (f" · the GPS wanders ±{r[2]:.1f} m" if r else "") + " · stay still"
        if w.get("avg_s"):
            return f"Marked exactly: average of {w['avg_s']} s, the GPS wandered ±{w['spread_m']:.1f} m"
        return ""

    # ------------------------------------------------------------------ area alerts
    def build_area_bar(self):
        """Along the bottom of the map while an area is drawn."""
        self.area_kind = toggle_group([("circle", "Circle"), ("shape", "Shape"), ("line", "Line")], "circle", self.on_area_kind)
        self.area_when = toggle_group(list(areas.WHEN.items()), "enter")
        self.area_name = keyboard_on_focus(Gtk.Entry(placeholder_text="Name (if you like)", width_chars=16, hexpand=True), self)
        self.area_lbl = L("", "body", wrap=False)
        self.area_bar = vbox(hbox(self.area_kind, self.area_when, self.area_name, spacing=10),
                             hbox(self.area_lbl, Gtk.Box(hexpand=True), button("Here", self.on_area_here, "pill"),
                                  button("Undo", self.on_area_undo, "pill"), button("Save", self.on_area_save, "pill accent-btn"),
                                  button("Cancel", lambda: self.area_btn.set_active(False), "pill"), spacing=10),
                             spacing=10, cls="infocard", halign=Gtk.Align.CENTER, valign=Gtk.Align.END, margin_bottom=14, visible=False)
        return self.area_bar

    def build_area_banner(self):
        """On every page when an area alert goes off, until OK is tapped."""
        self.area_msg = L("", "row-title", hexpand=True, valign=Gtk.Align.CENTER)
        self.area_banner = hbox(self.area_msg, button("OK", self.on_area_ok, "pill"), spacing=10, cls="banner-mob", visible=False,
                                margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
        return self.area_banner

    def start_area(self):
        self.go_page("map")
        self.area_btn.set_active(True)

    def on_area_kind(self, k):
        self.draft_kind, self.draft_pts = k or "circle", []
        self.area_when.set_visible(k != "line")
        self.show_draft()

    def draft_radius(self):
        p = self.draft_pts
        return dist_bearing(*p[0], *p[1])[0] * 1000 if len(p) > 1 else None

    def add_draft(self, lat, lon):
        if self.draft_kind == "circle" and len(self.draft_pts) == 2:
            self.draft_pts.pop()                    # another tap moves the edge
        self.draft_pts.append((lat, lon))
        self.show_draft()

    def show_draft(self):
        n, k = len(self.draft_pts), self.draft_kind
        if k == "circle":
            r = self.draft_radius()
            t = "Tap the middle" if n == 0 else "Now tap the edge" if n == 1 else f"Radius {r:,.0f} m" if r < 1000 else f"Radius {r / 1000:,.1f} km"
        elif k == "shape":
            t = f"Tap around the area: {n} corner{'s' if n != 1 else ''}" if n else "Tap the corners of the area, one after the other"
        else:
            t = f"Line with {n} point{'s' if n != 1 else ''}" if n else "Tap along the line"
        self.area_lbl.set_text(t)
        self.map.queue_draw()

    def on_area_here(self):
        if self.me:
            self.add_draft(*self.me)
        else:
            self.toast("No GPS position yet")

    def on_area_undo(self):
        if self.draft_pts:
            self.draft_pts.pop()
            self.show_draft()

    def on_area_save(self):
        k, pts = self.draft_kind, self.draft_pts
        need = {"circle": 2, "shape": 3, "line": 2}[k]
        if len(pts) < need:
            self.toast({"circle": "Tap the middle, then the edge", "shape": "A shape needs at least 3 corners",
                        "line": "A line needs at least 2 points"}[k])
            return
        r = self.draft_radius() if k == "circle" else None
        if r is not None and r < 20:
            self.toast("That is too small for GPS: at least 20 m")
            return
        a = self.areas.add(k, pts[:1] if k == "circle" else pts, self.area_name.get_text(), r,
                           "both" if k == "line" else self.area_when.get_active_name() or "enter")
        self.area_name.set_text("")
        self.area_btn.set_active(False)
        self.toast(f"{a['name']} is on: {areas.describe(a).split(' · ')[1]}")

    def on_area(self, a, what):
        """An alert goes off."""
        text = f"{areas.WORDS[what]} {a['name']}" if not a.get("parked") else "The parked vehicle is moving"
        blackbox.note("area", text=text)
        self.area_event = (a, what)
        self.area_msg.set_text(f"{text} · {time.strftime('%H:%M')}")
        self.area_banner.set_visible(True)
        self.area_ring_at = time.monotonic()
        if self.testing:
            return
        nav.play(nav.ALARM_SOUND if a.get("loud") else nav.WARN_SOUND, 2)
        nav.notify("Area alert", text, True)
        self.speaker.say(text)

    def on_record_trips(self, on):
        self.set_state("record_trips", on)
        if not on:
            self.box.stop()
        self.box.on = on

    def on_area_ok(self):
        self.area_event = None
        self.area_banner.set_visible(False)

    def on_area_switch(self):
        a = self.sel_obj
        self.areas.turn(a, not a.get("on", True))
        self.update_info()
        self.map.queue_draw()

    def parked(self):
        return next((a for a in self.areas.items if a.get("parked")), None)

    def on_park(self, sw, _p):
        old = self.parked()
        if sw.get_active() and not old:
            if not self.me or self.gps_lost or self.sim:
                self.toast("No GPS position right now")
                sw.set_active(False)
                return
            self.areas.add("circle", [self.me], "Parked here", PARKED_M, "leave", parked=True, loud=True, inside=True)
            self.toast("Watching. The device must stay awake for this.")
        elif not sw.get_active() and old:
            self.areas.remove(old)
            if self.area_event and self.area_event[0].get("parked"):
                self.on_area_ok()
        self.map.queue_draw()

    def draw_areas(self, cr, v):
        """Areas, the one being drawn, and the path of the last day. Called by the map."""
        if self.layers.get("path"):
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            lines = self.trace.lines()
            self.map.tails["path"] = (lines[-1], len(lines[-1])) if lines else None     # mapview.place_tail goes on from there
            for line in lines:
                cr.new_path()
                datalayers.line(cr, v, line)
                cr.set_source_rgba(1, 1, 1, 0.7)
                cr.set_line_width(5)
                cr.stroke_preserve()
                cr.set_source_rgba(0.1, 0.45, 0.85, 0.85)
                cr.set_line_width(2.5)
                cr.stroke()
        shown = [(a, False) for a in self.areas.items] if self.layers.get("areas") else []
        if self.map_tool == "area" and self.draft_pts:
            shown.append(({"kind": self.draft_kind, "pts": self.draft_pts, "radius_m": self.draft_radius(), "name": ""}, True))
        for a, draft in shown:
            on = a.get("on", True)
            col = (0.85, 0.35, 0.05) if on else (0.4, 0.4, 0.45)
            pts = [v.to_px(*p) for p in a["pts"]]
            if a["kind"] == "circle":
                if a["radius_m"]:
                    r = max(a["radius_m"] / self.map.m_per_px(v, a["pts"][0][0]), 5)
                    cr.new_sub_path()
                    cr.arc(*pts[0], r, 0, 2 * math.pi)
            else:
                for i, p in enumerate(pts):
                    (cr.move_to if i == 0 else cr.line_to)(*p)
                if a["kind"] == "shape" and len(pts) > 2:
                    cr.close_path()
            if a["kind"] != "line":
                cr.set_source_rgba(*col, 0.14)
                cr.fill_preserve()
            cr.set_source_rgba(1, 1, 1, 0.8)
            cr.set_line_width(5)
            cr.stroke_preserve()
            cr.set_source_rgba(*col, 0.95)
            cr.set_line_width(2.5)
            cr.set_dash([] if on else [6, 5])
            cr.stroke()
            cr.set_dash([])
            if draft:
                for p in pts[:1] if a["kind"] == "circle" else pts:
                    self.map.dot(cr, *p, col, 6)
            else:
                x, y = v.to_px(*areas.label_at(a))
                self.map.hits.append((x, y, "area", a))
                self.map.text(cr, x + 4, y - 6, a["name"], (0.5, 0.2, 0.0) if on else (0.3, 0.3, 0.33), 13)
