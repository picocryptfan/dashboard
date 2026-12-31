"""Scheduled frequencies: a connected radio leaves its frequency at set times for some minutes, fetches a forecast or written warnings, and comes back. The person
allowed it for this radio, is told each time before, and can call it off. It is only tuned and listened to. When it sends, or somebody turns its knob, the
visit is over and the radio stays where that person has it."""
import os
import time

from gi.repository import GLib

import coast
import connectors
import radios
import store
from feeds import Online
from geo import km_apart

KINDS = [("marine", "Marine forecast, spoken"), ("navtex", "NAVTEX, warnings in writing")]
EVERY = {"marine": [(0, "Off"), (180, "3 h"), (360, "6 h"), (720, "12 h")], "navtex": [(0, "Off"), (720, "Twice a day"), (240, "Every 4 h")]}      # minutes
FIRST = {"on": False, "marine": 360, "navtex": 720, "back": None, "offline": False}
NOTICE_S = 30                   # said so long before
MARINE_S, NAVTEX_S = 15 * 60, 10 * 60
LEAST_S = 4 * 60                # less than this left of a station's time: not worth going
AFTER_SENDING_S, AFTER_TOUCH_S = 600, 120       # so long it is left alone after somebody talked with it, or turned a knob
VHF_KM = 200                    # so far a marine forecast on VHF may carry, as marine_listen has it
BELOW = 1000                    # Hz: NAVTEX is heard so far below, in USB


def near_enough(hz, goal):
    """Radios have steps."""
    return abs((hz or 0) - goal) <= (6000 if goal > 3e7 else 500)


def coming(now, s, kinds, last, here, navtex_hz=518_000, hours=12):
    """[{id, kind, name, hz, start, end}], the soonest first. s: what was chosen for this radio; last: {kind: when it was last tried or done}."""
    out = []
    if s.get("marine") and "marine" in kinds:
        t = last.get("marine", 0)
        start = max(now, t + s["marine"] * 60)
        out.append({"id": f"marine {int(t)}", "kind": "marine", "name": "the marine forecast", "hz": int(radios.MARINE_HZ), "start": start, "end": start + MARINE_S})
    if s.get("navtex") and "navtex" in kinds and here:
        for _km, letter, khz, name, _lang, _next in [n for n in coast.navtex_near(here, now) if n[2] * 1000 == navtex_hz][:2]:
            t = coast.next_navtex(letter, now - NAVTEX_S)               # the one that is on now, too
            while t < now + hours * 3600:
                if s["navtex"] <= 240 or t // 14400 % 3 == 0:
                    out.append({"id": f"navtex {letter} {int(t)}", "kind": "navtex", "name": f"NAVTEX from {name}", "hz": navtex_hz - BELOW, "start": t, "end": t + NAVTEX_S})
                t += 14400
    return sorted((v for v in out if v["start"] < now + hours * 3600), key=lambda v: v["start"])


def due(now, all_, done=()):
    """The visit to leave for now, or None."""
    return next((v for v in all_ if v["id"] not in done and v["start"] - NOTICE_S - 5 <= now < v["end"] - LEAST_S), None)


def short(name, s, kinds):
    """What one radio does, in a sentence, or None."""
    does = [w for k, w in (("marine", f"the marine forecast every {s['marine'] // 60} hours"), ("navtex", "NAVTEX " + ("twice a day" if s["navtex"] > 240 else "every 4 hours"))) if k in kinds and s[k]]
    if not s["on"] or not does:
        return None
    return f"The {name} fetches {' and '.join(does)}" + (" when there is no internet" if s.get("offline") else "") + ", then goes back. It says so before, and you can cancel."


def mhz(hz):
    return f"{hz / 1000:g} kHz" if hz < 1e6 else f"{hz / 1e6:.3f} MHz"


class VisitsKeys:
    """The part of the dashboard that goes there and comes back."""
    vs_trip = None              # {"radio", "key", "visit", "back", "stage": "notice" or "there"}
    vs_even_now = False         # for tests: also where nothing is saved

    def vs_begin(self):
        self.vs_done, self.vs_tried, self.vs_known, self.vs_later = set(), {}, {}, set()
        GLib.timeout_add_seconds(5, self.vs_steady)

    def vs_steady(self):
        try:
            self.vs_tick()
        except Exception as e:                  # a fault in here must not end it for good
            print("scheduled frequency:", repr(e), flush=True)
        return True

    # ------------------------------------------------------------------ what was chosen
    def vs_set(self, r):
        """What was chosen for this kind of radio, or None: nobody was asked yet."""
        return (self.settings.get("visits") or {}).get(r.found.key)

    def vs_choose(self, r, **some):
        all_ = self.settings.setdefault("visits", {})
        all_[r.found.key] = {**FIRST, **(all_.get(r.found.key) or {}), **some}
        self.save_settings()

    def vs_kinds(self, k, r):
        """What this radio can fetch: it is tuned from here, gives its sound to this device, and hears there with its antenna."""
        if r.status != "running" or not {"tune", "sound"} <= r.can:
            return []
        name, there, modes = f"cx{k}", self.radios_there(), {m.upper() for m in r.about.get("modes") or []}
        ways = {"marine": (radios.MARINE_HZ, {"FM", "NFM", "FMN"}), "navtex": (coast.navtex_hz(self.settings) - BELOW, {"USB"})}
        heard = self.vs_in_range()
        return [kind for kind, _n in KINDS if kind in heard and ways[kind][1] & modes and not radios.cannot(name, ways[kind][0], there=there)]

    def vs_in_range(self):
        """What is on the air here at all. Without a position nobody knows, and the usual channels are tried."""
        here, hz = self.home(), coast.navtex_hz(self.settings)
        if not here:
            return ["marine"]
        return ["marine"] * any(km_apart(*here, la, lo) < VHF_KM for _n, _ch, la, lo in coast.STEADY) + ["navtex"] * any(n[2] * 1000 == hz for n in coast.navtex_near(here))

    def vs_last(self):
        return {"marine": max([c.get("ts") or 0 for c in self.vhf_casts] + [self.vs_tried.get("marine", 0)])}

    def vs_coming(self, k, r, now, hours=12):
        s = self.vs_set(r) or FIRST
        return coming(now, s, self.vs_kinds(k, r), self.vs_last(), self.home(), coast.navtex_hz(self.settings), hours)

    def vs_short(self):
        some = [(k, r) for k, r in self.conn.radios.items() if self.vs_set(r)] if hasattr(self, "conn") else []
        return [w for k, r in some if (w := short(radios.named(f"cx{k}"), self.vs_set(r), self.vs_kinds(k, r)))]

    # ------------------------------------------------------------------ whether it is free
    def vs_blocked(self, k, r, now):
        """Why it isn't sent away now, in words, or None."""
        t, s = connectors.now(), r.state
        seen = self.vs_known.setdefault(k, {"at": None, "touched": -1e9, "sent": -1e9})
        at = s.get("hz"), s.get("mode")
        if seen["at"] not in (None, at):
            seen["touched"] = t
        seen["at"] = at
        if r.sending:
            seen["sent"] = t
        used = s.get("used_at")
        if not s.get("hz"):
            return "it hasn't said where it is"
        if t - max(seen["sent"], getattr(r, "since", None) or -1e9) < AFTER_SENDING_S:
            return "somebody talked with it less than ten minutes ago"
        if t - seen["touched"] < AFTER_TOUCH_S or used and 0 <= now - used < AFTER_TOUCH_S:
            return "somebody just used it"
        if r.busy():
            return "it is busy"
        if any(f and f.radio is r for f in (self.vhf_feed, self.co_feed, self.flat_feed)):
            return "it is receiving something already"
        return None

    # ------------------------------------------------------------------ every five seconds
    def vs_tick(self, now=None):
        now = now or time.time()
        if store.READONLY and not self.vs_even_now:
            return
        if self.vs_trip:
            self.vs_on_trip(self.vs_trip, now)
            return
        for k, r in list(self.conn.radios.items()):
            s = self.vs_set(r)
            if s is None:
                if r.found.key not in self.vs_later and self.vs_kinds(k, r) and self.vs_may_ask():
                    self.vs_question(k, r)
                    return
                continue
            why = self.vs_blocked(k, r, now)            # asked every time: it also notes who touched it
            if why or not s["on"] or s.get("offline") and Online.ok():
                continue
            v = due(now, self.vs_coming(k, r, now, 1), self.vs_done)
            if v:
                self.vs_notice(k, r, v, now)
                return

    def vs_may_ask(self):
        """A question over the whole screen: not while directions are given, somebody is overboard, or another one is open."""
        return not self.guiding and not self.nav.mob and not self.win.get_visible_dialog()

    # ------------------------------------------------------------------ there and back
    def vs_notice(self, k, r, v, now, seconds=NOTICE_S):
        self.vs_done.add(v["id"])
        if v["kind"] == "marine":
            self.vs_tried["marine"] = now               # called off or nothing heard: the next one is due after the whole time
        s = self.vs_set(r) or FIRST
        name, back = radios.named(f"cx{k}"), tuple(s["back"]) if s.get("back") else None
        trip = self.vs_trip = {"radio": r, "key": k, "visit": v, "stage": "notice", "back": back, "was": (r.state.get("hz"), r.state.get("mode")), "end": max(v["end"], now + LEAST_S)}
        trip["toast"] = self.offer(f"{name} leaves in {seconds} seconds to fetch {v['name']}, for about {round((v['end'] - max(now, v['start'])) / 60)} minutes. Then it comes back.",
                                   "Cancel", lambda: self.vs_cancel(trip), seconds)
        GLib.timeout_add_seconds(seconds, self.vs_leave, trip)
        self.vs_show()

    def vs_cancel(self, trip):
        if self.vs_trip is trip and trip["stage"] == "notice":
            self.vs_trip = None
            self.vs_show()

    def vs_leave(self, trip):
        r, k, v = trip["radio"], trip["key"], trip["visit"]
        if self.vs_trip is not trip or trip["stage"] != "notice":
            return False
        if self.conn.radios.get(k) is not r or r.status != "running" or r.sending or (r.state.get("hz"), r.state.get("mode")) != trip["was"]:
            self.vs_trip = None                         # somebody used it in the meantime
            self.vs_show()
            return False
        if store.READONLY and not self.vs_even_now:     # a picture of the notice: nothing is fetched
            self.vs_trip = None
            return False
        trip["stage"] = "there"
        trip["back"] = trip["back"] or trip["was"]
        if v["kind"] == "marine":
            self.vhf_from_radio(f"cx{k}")
            trip["feed"] = f = self.vhf_feed
            if f and f.radio is r:
                f.was = trip["back"]                    # it goes back by itself when it is done
            else:
                self.vs_trip = None
        else:
            self.vs_navtex(trip)
        self.vs_show()
        return False

    def vs_navtex(self, trip):
        from cm_coast import Feed
        r, v = trip["radio"], trip["visit"]
        os.makedirs(self.co_folder, exist_ok=True)
        self.co_listen()                                # a new warning is told on whatever page is open
        trip["feed"] = self.co_feed = Feed("navtex", v["hz"] + BELOW, self.co_folder, r)
        r.want("coast", ["sound"])
        usb = next(m for m in r.about["modes"] if m.upper() == "USB")

        def there(ok, why):
            trip["there"] = ok
            if not ok and self.vs_trip is trip:
                self.vs_over(trip, f"{radios.named('cx%d' % trip['key'])} didn't go: {why}" if why else "")
            return False
        r.tune(v["hz"], usb, lambda ok, why: GLib.idle_add(there, ok, why))

    def vs_on_trip(self, trip, now):
        r, v, f = trip["radio"], trip["visit"], trip.get("feed")
        if trip["stage"] == "notice":
            return
        if self.conn.radios.get(trip["key"]) is not r or r.status != "running":
            self.vs_over(trip)
        elif r.sending:
            hz = trip["back"][0]
            self.vs_over(trip, by_hand=True)
            self.offer(f"{radios.named('cx%d' % trip['key'])} was sent on, so fetching the weather is over. It is on {mhz(r.state.get('hz') or 0)}.", f"Back to {mhz(hz)}",
                       lambda: self.vs_go_back(trip))
        elif v["kind"] == "marine":
            if f.over():                                # it is back, or somebody tuned it to something else
                self.vs_over(trip, by_hand=not near_enough(r.state.get("hz"), trip["back"][0] or 0))
        elif trip.get("there") and not near_enough(r.state.get("hz"), v["hz"]):
            self.vs_over(trip, by_hand=True)            # somebody turned the knob: it stays there
        elif now >= trip["end"] and not f.over() and (more := self.vs_next(trip, now)):
            self.vs_done.add(more["id"])                # the next station begins as this one ends: not home and out again
            trip["visit"], trip["end"] = more, more["end"]
            self.vs_show()
        elif now >= trip["end"] or f.over():
            self.vs_over(trip)
            self.vs_go_back(trip)

    def vs_next(self, trip, now):
        return next((v for v in self.vs_coming(trip["key"], trip["radio"], now, 1) if v["hz"] == trip["visit"]["hz"] and v["id"] not in self.vs_done and -60 <= v["start"] - now <= 60), None)

    def vs_end_now(self):
        """A finger on "Back now"."""
        trip = self.vs_trip
        if not trip or trip["stage"] != "there":
            return
        if trip["visit"]["kind"] == "marine":
            trip["feed"].stop()                         # goes back by itself
            self.vs_over(trip)
        else:
            self.vs_over(trip)
            self.vs_go_back(trip)

    def vs_over(self, trip, say="", by_hand=False):
        """The receiving ends. Where the radio goes is somebody else's matter."""
        if self.vs_trip is trip:
            self.vs_trip = None
        f = trip.get("feed")
        if f and f is self.co_feed:
            self.co_stop()
        elif f and trip["visit"]["kind"] == "marine" and not f.over():
            f.stop()
        r, t = trip["radio"], connectors.now()
        if by_hand:                                     # that person has it now
            self.vs_known[trip["key"]] = {"at": (r.state.get("hz"), r.state.get("mode")), "touched": t, "sent": t if r.sending else -1e9}
        else:
            self.vs_known.pop(trip["key"], None)        # where it is now isn't somebody's hand
        if say:
            self.toast(say)
        self.vs_show()

    def vs_go_back(self, trip):
        r, (hz, mode) = trip["radio"], trip["back"]
        if hz and r.status == "running" and not r.sending:
            r.tune(int(hz), mode or None, lambda ok, why: None if ok else GLib.idle_add(lambda: self.toast(why or f"The radio didn't go back to {mhz(hz)}.") and False))

    # ------------------------------------------------------------------ in words
    def vs_words(self, k=None):
        """What goes on now, for the pages, or ""."""
        t = self.vs_trip
        if not t or k not in (None, t["key"]):
            return ""
        if t["stage"] == "notice":
            return f"Leaves in a moment to fetch {t['visit']['name']}"
        return f"Fetching {t['visit']['name']}, until about {time.strftime('%H:%M', time.localtime(t['end']))}"
