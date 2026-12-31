"""What is worth a visit on shortwave, and when: suggestions for a transceiver when no receiver here can hear those frequencies.
The transceiver belongs to the user: the dashboard suggests, and only goes there by itself, and back, if they switched that on. It only ever
changes the frequency and the mode, never while the radio is sending, and it never makes it send."""
import shutil
import time

from gi.repository import GLib

import coast
import radios
import schedule
import store
from feeds import Online
from geo import km_apart

KINDS = [("marine", "Marine forecasts, read out"), ("navtex", "NAVTEX: warnings in writing"), ("js8", "JS8: stations for the map"), ("ft8", "FT8: stations for the map"), ("wwv", "Radio conditions, when offline")]
COAST_KM = 450
# US Coast Guard, Chesapeake: weather.gov/marine/uscg_broadcasts (same day). time in UTC: (what, the frequency that carries best at that hour, kHz)
NMN = {"0330": ("offshore", 6501), "0515": ("high seas", 6501), "0930": ("offshore", 6501), "1115": ("high seas", 8764), "1530": ("offshore", 13089),
       "1715": ("high seas", 13089), "2130": ("offshore", 8764), "2315": ("high seas", 8764)}
NMN_AT, NMN_KM = (36.73, -76.01), 3000
NEEDS = {"js8": "js8call", "ft8": "wsjtx"}
IDLE_S = 600                    # it goes by itself only when nobody turned a knob for this long
NOTICE_S = 15                   # and says so this long before


def by_day(hour):
    return 7 <= hour < 19


def coming(now, here, kinds, offline=False, hours=12):
    """[{id, kind, name, hz, modes, start, end}] from now on, the soonest first. here: (lat, lon) or None."""
    out = []

    def add(kind, name, khz, modes, start, minutes):
        if start + minutes * 60 > now and start < now + hours * 3600:
            out.append({"id": f"{kind} {khz} {int(start)}", "kind": kind, "name": name, "hz": int(khz * 1000), "modes": modes, "start": start, "end": start + minutes * 60})
    if "navtex" in kinds and here:                          # the two nearest in English; the dial one kilohertz below, as the Coast radio page has it
        for _km, letter, khz, name, _lang, _next in [n for n in coast.navtex_near(here, now) if n[2] == 518][:2]:
            t = coast.next_navtex(letter, now - 600)        # the one that is on now, too
            while t < now + hours * 3600:
                add("navtex", f"NAVTEX {khz} kHz, {name}", khz - 1, ("USB",), t, 10)
                t += 14400
    midnight = now - now % 86400
    for day in (midnight - 86400, midnight, midnight + 86400):
        def at(hhmm):
            return day + int(hhmm[:2]) * 3600 + int(hhmm[2:]) * 60
        if "marine" in kinds and here:
            for name, khz, lat, lon, times in coast.VOICE:
                if km_apart(*here, lat, lon) < COAST_KM:
                    for t, what in times:
                        if "weather" in what:
                            add("marine", f"Marine forecast, {name}", khz, ("USB",), at(t.replace(":", "")), 15)
            if km_apart(*here, *NMN_AT) < NMN_KM:
                for t, (what, khz) in NMN.items():
                    add("marine", f"US Coast Guard, {what} forecast", khz, ("USB",), at(t), 25)
    for h in range(-1, hours + 1):                          # by the clock here
        start = now - now % 3600 + h * 3600
        hour = time.localtime(start).tm_hour
        if "js8" in kinds and hour % 6 == 2:
            add("js8", "JS8 stations", 14078 if by_day(hour) else 7078, ("PKTUSB", "USB"), start, 20)
        if "ft8" in kinds and hour % 6 == 5:
            add("ft8", "FT8 stations", 14074 if by_day(hour) else 7074, ("PKTUSB", "USB"), start, 20)
        if "wwv" in kinds and offline and hour % 4 == 0:
            add("wwv", "Radio conditions, WWV", 15000 if by_day(hour) else 5000, ("AM",), start + 17.5 * 60, 3)
    return sorted(out, key=lambda t: (t["start"], t["hz"]))


def fitting(tips, there):
    """Those the transceiver hears and no receiver here does."""
    others = {r: v for r, v in there.items() if r != "rig"}
    return [t for t in tips if "rig" in there and not radios.cannot("rig", t["hz"], there=there) and not any(not radios.cannot(r, t["hz"], there=others) for r in others)]


class TipsKeys:
    """The part of the dashboard that suggests, and goes there and back when it may."""
    tp_done, tp_trip, tp_soon = frozenset(), None, None

    def tip_kinds(self):
        """Those that are on in the list of scheduled frequencies."""
        return [k for k, _n in KINDS if schedule.every(self.settings, "voice" if k == "marine" else k) and (k not in NEEDS or shutil.which(NEEDS[k]))]

    def tips_next(self, now=None, hours=12):
        return fitting(coming(now or time.time(), self.home(), self.tip_kinds(), not Online.ok(), hours), self.radios_there())

    def tips_tick(self, now=None):
        rig, now = self.rig, now or time.time()
        if rig.freq is not None and not self.settings.get("rig_seen"):
            self.settings["rig_seen"] = True                # its lines stay in the list of scheduled frequencies while it is away
        if store.READONLY or rig.freq is None:
            self.tp_trip = self.tp_soon = None
            return True
        if self.tp_trip:
            self.tips_on_trip(self.tp_trip, now)
            return True
        s = self.settings.get("tips") or {}
        if self.tp_soon or not s.get("on", True):
            return True
        for t in self.tips_next(now, 1):
            if t["start"] > now or now > t["end"] - 60 or t["id"] in self.tp_done:
                continue
            if t["kind"] in ("marine", "navtex") and self.state.get("base") != "marine":
                continue                                    # on land it is only in the list
            self.tp_done = self.tp_done | {t["id"]}
            what = f"{t['name']}, {t['hz'] / 1e6:.3f} MHz"
            if s.get("auto") and now - rig.since > IDLE_S:
                self.tp_soon = t
                self.offer(f"The transceiver goes to {what} in {NOTICE_S} seconds, and comes back after it.", "Stay here", self.tips_stay)
                GLib.timeout_add_seconds(NOTICE_S, self.tips_leave, t, rig.freq)
            else:
                self.offer(f"Now worth a visit with the transceiver: {what}.", "Go there", lambda t=t: self.tips_go(t))
            break
        return True

    def tips_stay(self):
        self.tp_soon = None

    def tips_leave(self, t, was):
        if self.tp_soon is t:
            self.tp_soon = None
            if self.rig.freq == was:                        # nobody touched the radio in the meantime
                self.tips_go(t, auto=True)
        return False

    def tips_go(self, t, auto=False):
        rig = self.rig
        if rig.freq is None:
            self.toast("The transceiver isn't connected.")
            return
        back = (self.tp_trip or {}).get("back") or (rig.freq, rig.mode)
        self.tp_trip = {**t, "back": back, "auto": auto, "went": time.time()}
        rig.set_freq(t["hz"], *t["modes"])
        self.toast(f"The transceiver goes to {t['hz'] / 1e6:.3f} MHz. It was on {back[0] / 1e6:.3f} MHz. Look at the frequency before you send.")

    def tips_on_trip(self, t, now):
        if abs(self.rig.freq - t["hz"]) > 100:
            if now - t["went"] > 12:                        # the user turned the knob, or the radio didn't go: it stays where it is
                self.tp_trip = None
        elif now >= t["end"]:
            self.tp_trip = None
            hz, mode = t["back"]
            if t["auto"]:
                self.tips_back(hz, mode)
            else:
                self.offer(f"{t['name']}: over.", f"Back to {hz / 1e6:.3f} MHz", lambda: self.tips_back(hz, mode))

    def tips_back(self, hz, mode):
        self.rig.set_freq(hz, *([mode] if mode else []))
        self.toast(f"The transceiver goes back to {hz / 1e6:.3f} MHz.")
