"""Active guidance on the map: turn-by-turn voice for roads/trails, spoken legs for marine,
automatic re-routing, route options (truck size, avoid tolls/ferries/highways) and a trip simulator."""
import bisect
import sys
import threading
import time
import zoneinfo
from datetime import datetime

from gi.repository import GLib, Gtk

import blackbox
import feeds
import hazards
import marine
import search
import smallwin
import voicenav
from icons import sym
from ui import L, button, face, hbox, icon_button, toggle_group, vbox

SIM_SPEEDS = {"road": 60 / 3.6, "trail": 5 / 3.6, "marine": 7 * 0.514444, "direct": 5 / 3.6}


ZONES = {"AB": "America/Edmonton", "BC": "America/Vancouver", "MB": "America/Winnipeg", "NB": "America/Halifax", "NL": "America/St_Johns", "NS": "America/Halifax",
         "NT": "America/Edmonton", "ON": "America/Toronto", "PE": "America/Halifax", "QC": "America/Toronto", "SK": "America/Regina", "YT": "America/Whitehorse"}


def zone_there(lat, lon):
    """The name of the time zone of a place, or None if it isn't known. Reads the names on disk: not for the screen's thread."""
    town = search.town_at(lat, lon)
    prov = town[0].rsplit(", ", 1)[-1] if town else None
    if prov == "QC" and lon > -63.0 and (lat < 48.2 or lat > 49.5):     # Magdalen Islands, Lower North Shore
        return "America/Halifax"
    if prov == "ON" and lon < -90.0:                                     # Kenora, Rainy River
        return "America/Winnipeg"
    if prov == "BC" and (lat > 55.2 and lon > -123.5 or lat < 52.0 and lon > -117.3):       # Peace River; the Rockies: on their own times
        return None
    if prov == "NL" and lat > 51.8 and lon < -55.9:                      # most of Labrador
        return "America/Goose_Bay"
    return ZONES.get(prov)


def clock(ts, zone=None):
    """20:45, or Sun 07:10 if it isn't today."""
    t = datetime.fromtimestamp(ts, zone)
    return t.strftime("%H:%M" if t.date() == datetime.now(zone).date() else "%a %H:%M")


class GuidePage:
    # ------------------------------------------------------------------ build (called from build_map_page)
    def build_guide(self, ov):
        self.speaker = voicenav.Speaker()
        self.speaker.muted = bool(self.state.get("voice_muted"))
        self.guide = None
        self.guiding = False
        self.rerouting = False
        self.trip_now = self.zone = None        # what trip.step() returned last; the time zone where we go, if it isn't ours
        self.arrow = Gtk.Image(icon_name=sym("straight"), css_classes=["guide-arrow"])
        self.gdist_lbl = L("", "guide-dist", wrap=False)
        self.gtext_lbl = L("", "guide-text", wrap=True, max_width_chars=30)
        self.gsub_lbl = L("", "row-sub", wrap=False)
        self.gthen_lbl = L("", "row-sub", wrap=True, max_width_chars=40)
        self.mute_btn = icon_button("volume_off" if self.speaker.muted else "volume_up", "Voice on / off", toggle=True)
        self.mute_btn.set_active(self.speaker.muted)
        self.mute_btn.connect("toggled", self.on_mute)
        self.sim_btn = button("Sim 1×", self.on_sim_speed, "pill")
        self.sim_btn.set_tooltip_text("Simulation speed")
        end = button("End", self.stop_guide, "pill destructive-action")
        txt = vbox(self.gdist_lbl, self.gtext_lbl, self.gsub_lbl, self.gthen_lbl, spacing=2)
        self.guide_box = hbox(self.arrow, txt, vbox(self.mute_btn, spacing=6),
                              vbox(end, self.sim_btn, spacing=6), spacing=14, cls="infocard guidecard",
                              halign=Gtk.Align.START, valign=Gtk.Align.START, margin_top=12, margin_start=12,
                              visible=False)
        self.guide_box.set_size_request(440, -1)
        ov.add_overlay(self.guide_box)
        self.sim_chip = L("SIMULATION — not your real position", "banner-info", wrap=False, visible=False,
                          halign=Gtk.Align.CENTER, valign=Gtk.Align.END, margin_bottom=90)
        self.sim_chip.add_css_class("banner-mob")
        ov.add_overlay(self.sim_chip)
        # buttons added to the info card
        self.start_btn = button("Start", self.start_guide, "pill accent-btn", "play_arrow-fill")
        self.simulate_btn = button("Simulate", self.start_sim, "pill")
        self.simulate_btn.set_tooltip_text("Drive the route on screen to try the directions (no GPS needed)")
        self.ropts_btn = button("Options", self.on_route_options, "pill", "tune")
        return [self.start_btn, self.simulate_btn, self.ropts_btn]

    def update_guide_buttons(self):
        r = self.route if self.route_shown else None      # only on the card of the route's own destination
        self.start_btn.set_visible(bool(r) and not self.guiding)
        self.simulate_btn.set_visible(bool(r) and not self.guiding)
        self.ropts_btn.set_visible(bool(r) and not r.get("marine") and not r.get("direct") and
                                   r.get("mode") != "trail")

    # ------------------------------------------------------------------ route options
    def route_opts(self):
        return self.state.setdefault("route_opts", {"vehicle": "car", "truck": {"height": 4.15, "weight": 20,
                                                                                "length": 16, "width": 2.6}})

    def on_route_options(self):
        pop = smallwin.new()
        pop.set_parent(self.ropts_btn)
        vehicle, truck_box, switches = self.route_form()
        v = vbox(L("Vehicle", "card-title"), vehicle, truck_box, L("Avoid", "card-title"), *(hbox(L(label, "body", hexpand=True), sw, spacing=8) for label, sw in switches),
                 spacing=10, margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)

        def apply():
            pop.popdown()
            self.save_state()
            if self.route and self.me and self.selected and not self.route.get("marine"):
                self.on_route()
        v.append(button("Apply", apply, "pill accent-btn"))
        pop.set_child(v)
        pop.popup()

    def route_form(self):
        """What the route options are set with: the vehicle, the size of a truck, and [(what to avoid, switch)]."""
        o = self.route_opts()
        truck_box = vbox(spacing=6, visible=o.get("vehicle") == "truck")

        def set_vehicle(k):
            if k:
                o["vehicle"] = k
                truck_box.set_visible(k == "truck")
        vehicle = toggle_group([("car", "Car"), ("truck", "Truck"), ("motorcycle", "Motorcycle")], o.get("vehicle", "car"), set_vehicle)
        t = o.setdefault("truck", {})
        for key, label, lo, hi, step, unit in (("height", "Height", 2.0, 5.0, 0.05, "m"),
                                               ("width", "Width", 1.8, 4.0, 0.1, "m"),
                                               ("length", "Length", 4.0, 30.0, 0.5, "m"),
                                               ("weight", "Weight", 1.0, 60.0, 0.5, "t")):
            sp = Gtk.SpinButton.new_with_range(lo, hi, step)
            sp.set_value(float(t.get(key) or lo))
            sp.connect("value-changed", lambda s, k=key: t.__setitem__(k, round(s.get_value(), 2)))
            truck_box.append(hbox(L(label, "body", hexpand=True), sp, L(unit, "body"), spacing=8))
        truck_box.append(L("Avoids low bridges, weight limits and truck-restricted roads where mapped.", "row-sub"))
        switches = []
        for key, label in (("avoid_tolls", "Tolls"), ("avoid_ferries", "Ferries"),
                           ("avoid_highways", "Highways"), ("shortest", "Shortest instead of fastest")):
            sw = Gtk.Switch(active=bool(o.get(key)), valign=Gtk.Align.CENTER)
            sw.connect("notify::active", lambda s, _p, k=key: o.__setitem__(k, s.get_active()))
            switches.append((label, sw))
        return vehicle, truck_box, switches

    # ------------------------------------------------------------------ start / stop
    def route_kind(self, r):
        if r.get("marine"):
            return "marine"
        if r.get("direct"):
            return "direct"
        return "trail" if r.get("mode") == "trail" else "road"

    def start_guide(self, again=None):
        """again: what page_going.py kept of directions that a restart of the dashboard broke off."""
        r = self.route
        if not r:
            return
        if not self.me and not again:
            self.toast("No GPS position yet. Use Simulate to try the route.")
            return
        self.guiding = True
        blackbox.note("guide", what="again" if again else "start", sim=bool(self.sim))
        for k in ("at_leg", "leg_i", "arrived", "arrived_said"):     # left over from an earlier run
            r.pop(k, None)
        kind = self.route_kind(r)
        self.guide = voicenav.Guide(r, self.speaker) if kind in ("road", "trail") and r.get("steps") else None
        if self.guide:
            self.guide.arrived_note = lambda: "" if (self.fuel_leg() or {}).get("dest") else self.look_for(self.route["dest"])
        self.trip, self.trip_now = voicenav.Trip(kind, r["km"], (again or {}).get("trip")), None
        self.find_zone(r["dest"])
        self.leg_said = None
        self.cpa_said = {}
        self.highlight = None
        if again:
            if again.get("leg") is not None and r.get("legs"):
                r["at_leg"] = self.leg_said = min(again["leg"], len(r["legs"]) - 1)
            if self.guide and "far" in again:
                self.guide.go_on(again["far"], again["said"], again.get("reroutes", 0))
            if again["away"] < 600:                 # we drove on meanwhile
                self.trip.driven += again["away"]
            for lbl, text in ((self.gdist_lbl, ""), (self.gtext_lbl, "Waiting for the GPS position"), (self.gsub_lbl, ""), (self.gthen_lbl, "")):
                lbl.set_text(text)
            self.speaker.say("The directions go on.")
        elif kind == "marine" or (kind == "direct" and not self.guide):
            legs = r.get("legs") or []
            if legs:
                L0 = legs[0]
                unit = f"{L0['km'] / marine.NM:.1f} nautical miles" if kind == "marine" else f"{L0['km']:.1f} kilometres"
                self.speaker.say(f"Steer {self.say_deg(L0['brg'])} degrees true, {unit}.")
        self.follow_btn.set_active(True)
        self.list_btn.set_active(False)
        self.layers_btn.set_active(False)
        water = kind == "marine"            # marine: data bar stays top-left, directions at the bottom
        self.guide_box.set_valign(Gtk.Align.END if water else Gtk.Align.START)
        self.guide_box.set_halign(Gtk.Align.CENTER if water else Gtk.Align.START)
        self.guide_box.set_margin_bottom(14 if water else 0)
        self.guide_box.set_margin_top(0 if water else 12)
        self.sim_chip.set_valign(Gtk.Align.START if water else Gtk.Align.END)
        self.sim_chip.set_margin_top(100 if water else 0)
        self.guide_box.set_visible(True)
        self.sb_hide(True)
        self.info_rev.set_reveal_child(False)
        self.update_guide_buttons()
        self.tick_guide()

    def start_sim(self):
        r = self.route
        if not (r and r.get("shape")):
            return
        self.sim = voicenav.Sim(r["shape"], SIM_SPEEDS[self.route_kind(r)])
        self.sim_chip.set_visible(True)
        self.sim_btn.set_visible(True)
        self.sim_btn.set_label("Sim 1×")
        self.gps_lost = False
        self.on_gps(self.sim.step())
        self.start_guide()

    def stop_guide(self, *_):
        blackbox.note("guide", what="stop")
        self.guiding = False
        self.guide = self.trip = self.trip_now = None
        if self.sim:
            self.sim = None
            self.sim_chip.set_visible(False)
            self.me = None
            self.speed = self.course = None
            for k in ("at_leg", "leg_i", "arrived", "arrived_said"):
                (self.route or {}).pop(k, None)
            self.toast("Simulation ended. Waiting for the real GPS position.")
        self.guide_box.set_visible(False)
        self.sb_hide(False)
        self.update_guide_buttons()
        if self.route:
            self.show_goal()
        self.map.queue_draw()

    def find_zone(self, dest):
        """People ask when they will be there by the clock there."""
        self.zone = None

        def work():
            name = zone_there(*dest)
            zone = zoneinfo.ZoneInfo(name) if name else None
            now = time.time()
            if zone and datetime.fromtimestamp(now, zone).utcoffset() != datetime.fromtimestamp(now).astimezone().utcoffset():
                GLib.idle_add(lambda: self.route and tuple(self.route["dest"]) == tuple(dest) and setattr(self, "zone", zone) and False)
        threading.Thread(target=work, daemon=True).start()

    def show_times(self, t, left, whole):
        """t: from voicenav.Trip. left, whole: the distances as text."""
        self.trip_now = t
        at = time.time() + t["left_s"]
        there = f" there, {clock(at)} here" if self.zone else ""
        self.gsub_lbl.set_text(f"{voicenav.hours(t['left_s'])} left · arrive {clock(at, self.zone)}{there}\n{left} to go · whole trip {voicenav.hours(t['whole_s'])}, {whole}")

    def sb_hide(self, hide):
        sb = self.entry.get_parent()
        if sb:
            sb.set_visible(not hide)
        for b in (self.plan_btn, self.measure_btn):     # make room for the directions
            b.set_visible(not hide)
        self.mbar_bar.set_margin_top(12 if hide else 84)

    def on_mute(self, b):
        self.speaker.muted = b.get_active()
        face(b, icon="volume_off" if self.speaker.muted else "volume_up")
        self.state["voice_muted"] = self.speaker.muted
        self.save_state()

    def on_sim_speed(self):
        if self.sim:
            self.sim.mult = {1: 4, 4: 10, 10: 30, 30: 1}[self.sim.mult]
            self.sim_btn.set_label(f"Sim {self.sim.mult}×")

    @staticmethod
    def say_deg(d):
        return " ".join(f"{int(round(d)) % 360:03d}")

    # ------------------------------------------------------------------ every second
    def tick_guide(self):
        if self.sim:
            self.on_gps(self.sim.step())
        self.sim_btn.set_visible(bool(self.sim))
        if self.guiding and self.route and self.me:
            if self.gps_lost and not (self.estimating and self.guide):
                self.gsub_lbl.set_text("GPS lost: directions paused until it's back")
            else:
                self.update_guide()
        return True

    def update_guide(self):
        r = self.route
        if r.get("fuel") and self.fuel_reached():
            return
        kind = self.route_kind(r)
        sp = self.speed or 0
        if self.guide:
            me = self.me
            if self.estimating and self.shown[2] == "estimated":        # in a tunnel: go on with the estimate, but never re-route on it
                me, sp = self.shown[:2], self.bridge.last[3]
                if self.guide.locate(me)[1] > 40:
                    self.gsub_lbl.set_text("GPS lost: directions paused until it's back")
                    return
            o = self.guide.update(me, sp)
            self.arrow.set_from_icon_name(sym(o.get("arrow", "straight")))
            self.gdist_lbl.set_text(o.get("dist", ""))
            self.gtext_lbl.set_text(o.get("text", ""))
            self.gthen_lbl.set_text(("Then: " + o["then"]) if o.get("then") else "")
            left = o["left_m"]
            t = self.trip.step(time.time(), left / 1000, sp, o["left_s"], learn=not self.sim)
            if self.sim:                    # its clock isn't ours
                t["whole_s"] = r["s"]
            self.left_km = left / 1000
            self.show_times(t, voicenav.show_dist(left), voicenav.show_dist(t["whole_km"] * 1000))
            if o.get("need_reroute") and r.get("dest"):
                self.reroute()
            if self.guide.arrived and r.get("fuel"):
                self.fuel_reached()
            elif self.guide.arrived:
                self.toast("Arrived")
                GLib.timeout_add_seconds(4, lambda: self.guiding and self.route is r and self.stop_guide() and False)
                self.guide = None
            return
        # marine / straight-line legs: spoken bearings
        legs = r.get("legs") or []
        if not legs:
            return
        i, brg, dkm, rest = marine.progress(r, self.me)
        nm = kind == "marine"
        unit = (lambda km: f"{km / marine.NM:.2f} nmi") if nm else (lambda km: f"{km:.2f} km")
        say_unit = (lambda km: f"{km / marine.NM:.1f} nautical miles") if nm else (lambda km: f"{km:.1f} kilometres")
        self.arrow.set_from_icon_name(sym("directions_boat" if nm else "straight"))
        self.gdist_lbl.set_text(f"{brg:03.0f}°T · {unit(dkm)}")
        mag = (brg - self.declination()) % 360
        self.gtext_lbl.set_text(f"Leg {i + 1} of {len(legs)}: steer {brg:03.0f}° true ({mag:03.0f}° magnetic)")
        kn = sp * 1.943844
        t = self.trip.step(time.time(), rest, sp)
        self.show_times(t, unit(rest), unit(t["whole_km"]))
        x = marine.xte(self.me, legs[i]) / (marine.NM if nm else 1)
        self.gthen_lbl.set_text(f"Off track {abs(x):.2f} {'nmi' if nm else 'km'} {'right' if x > 0 else 'left'}"
                                if abs(x) > (0.05 if nm else 0.05) else "")
        if self.leg_said is None:
            self.leg_said = i
        elif i != self.leg_said:
            self.leg_said = i
            self.speaker.say(f"Next leg. Steer {self.say_deg(legs[i]['brg'])} degrees true, "
                             f"{say_unit(legs[i]['km'])}.", urgent=True)
        if rest < (0.05 if nm else 0.03) and not r.get("arrived_said"):
            r["arrived_said"] = True
            self.speaker.say("Arriving at destination.")
        # spoken collision warning (the marine bar shows it too)
        if nm and self.layers.get("ships"):
            cog = self.course if (self.course is not None and kn >= 0.5) else 0
            with self.ships.lock:
                ships = list(self.ships.ships.values())
            for sh in ships:
                c = marine.cpa(self.me, kn, cog, sh)
                if c and c[0] < 0.5 and 0 <= c[1] <= 15:
                    k = sh.get("id")
                    if time.time() - self.cpa_said.get(k, 0) > 180:
                        self.cpa_said[k] = time.time()
                        self.speaker.say(f"Traffic warning. {sh.get('name') or 'A vessel'} closes to "
                                         f"{c[0]:.1f} nautical miles in {c[1]:.0f} minutes.", urgent=True)

    AHEAD_M = 40000         # we go back to the old route no further on than this

    def reroute(self):
        """Off the route. First, at once, the way back to it further on; then, in the background, whether another one is better now."""
        if self.rerouting:
            return
        self.rerouting = True
        r, old, me = self.route, self.guide, self.me
        kind, opts = self.route_kind(r), dict(self.route_opts())
        heading = self.course if self.moving() and (self.speed or 0) > 4 else None

        def use(nr):
            if r.get("fuel"):               # still on the way to a gas station, and then on
                nr["fuel"] = r["fuel"]
            self.route = nr
            self.trip.replaced(getattr(self, "left_km", r["km"]), nr["km"])
            note = getattr(self.guide, "arrived_note", None)
            self.guide = voicenav.Guide(nr, self.speaker)
            self.guide.arrived_note = note
            self.guide.last_reroute, self.guide.reroutes = old.last_reroute, old.reroutes
            self.map.queue_draw()

        def quick():
            nr = None
            try:
                j = bisect.bisect_left(old.cum, old.far + self.AHEAD_M)
                if j < len(old.cum) - 1:                # otherwise it isn't far, and the whole route is quick enough
                    short, _err = feeds.route([me, r["shape"][j]], opts=opts, heading=heading)
                    nr = voicenav.joined(short, r, j) if short else None
                    if nr:
                        self.route_hazards(nr)
                        if any(hazards.closes(h, opts.get("vehicle") == "truck") for h, *_ in nr.get("hazards") or ()):
                            nr = None
            except Exception:
                sys.excepthook(*sys.exc_info())
                nr = None
            GLib.idle_add(lambda: rest(nr) and False)

        def rest(nr):
            if not (self.guiding and self.route is r):          # stopped, or going somewhere else by now
                self.rerouting = False
                return
            if nr:
                blackbox.note("reroute", how="back to the route", km=round(nr["km"], 1))
                use(nr)
            now = self.route
            self.find_route(kind, self.me, r["dest"], lambda full, err: done(full, err, now))

        def done(full, err, now):
            self.rerouting = False
            if not (self.guiding and self.route is now):
                return
            if now is r:                    # there was no quick way back
                if full:
                    use(full)
                else:
                    self.toast(err)
            elif full and self.guide and full["s"] < self.guide.left_s(self.guide.far) - 120:
                blackbox.note("reroute", how="a better one", km=round(full["km"], 1))
                use(full)
        if kind == "road":
            threading.Thread(target=quick, daemon=True).start()
        else:
            rest(None)
