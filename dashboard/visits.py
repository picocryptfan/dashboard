"""Scheduled frequencies: a connected radio leaves its frequency at set times for some minutes, fetches a forecast or written warnings, and comes back. The person
allowed it for this radio, is told each time before, and can call it off. It is only tuned and listened to. When it sends, or somebody turns its knob, the
visit is over and the radio stays where that person has it."""
import os
import time

from gi.repository import GLib

import connectors
import radios
import schedule
import sdr_jobs
import soundfeed
import store
from feeds import Online

FETCHES = ("marine", "navtex", "aprs", "ships")         # what a connected radio can bring, by lending its sound
MODES = {"marine": {"FM", "NFM", "FMN"}, "navtex": {"USB"}, "aprs": {"FM", "NFM", "FMN"}, "ships": {"FM", "NFM", "FMN"}}
FIRST = {"on": False, "back": None, "offline": False}   # what was chosen for one radio; what is fetched and how often: schedule.py
NOTICE_S = 30                   # said so long before
LEAST_S = 4 * 60                # less than this left of a station's time: not worth going
AFTER_SENDING_S, AFTER_TOUCH_S = 600, 120       # so long it is left alone after somebody talked with it, or turned a knob
TUNE_S = 8                      # so long it may take to get there


def near_enough(hz, goal):
    """Radios have steps."""
    return abs((hz or 0) - goal) <= (6000 if goal > 3e7 else 500)


def due(now, all_, done=()):
    """Those to leave for now, first the one whose time ends first."""
    return sorted((v for v in all_ if v["id"] not in done and v["start"] - NOTICE_S - 5 <= now < v["end"] - min(LEAST_S, (v["end"] - v["start"]) / 2)), key=lambda v: (v["kind"] != "navtex", v["end"]))


def together(words):
    return ", ".join(words[:-1]) + " and " + words[-1] if len(words) > 1 else "".join(words)


def short(name, s, plan):
    """What one radio does, in a sentence, or None. plan: {kind: minutes}"""
    says = {"marine": "the marine forecast", "navtex": "NAVTEX", "aprs": "APRS stations", "ships": "ships"}
    does = [says[k] + (" twice a day" if k == "navtex" and m > 240 else f" every {m // 60} hours" if m > 60 else " every hour" if m == 60 else f" every {m} minutes") for k, m in plan.items() if m]
    if not s["on"] or not does:
        return None
    return f"The {name} fetches {together(does)}" + (" when there is no internet" if s.get("offline") else "") + ", then goes back. It says so before, and you can cancel."


def mhz(hz):
    return f"{hz / 1000:g} kHz" if hz < 1e6 else f"{hz / 1e6:.4f}".removesuffix("0") + " MHz"         # 4.2095 is another one than 4.210


class VisitsKeys:
    """The part of the dashboard that goes there and comes back."""
    vs_trip = None              # {"radio", "key", "visit", "back", "stage": "notice" or "there"}
    vs_even_now = False         # for tests: also where nothing is saved
    vs_clock = staticmethod(time.time)

    def vs_begin(self):
        self.vs_done, self.vs_tried, self.vs_empty, self.vs_known, self.vs_later = set(), {}, {}, {}, set()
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

    def vs_can(self, k, r):
        """What this radio could fetch here: it is tuned from here, gives its sound to this device, and hears there with its antenna."""
        if r.status != "running" or not {"tune", "sound"} <= r.can:
            return []
        name, there, modes = f"cx{k}", self.radios_there(), {m.upper() for m in r.about.get("modes") or []}
        heard = schedule.in_range(self.settings, self.home())
        return [kind for kind in FETCHES if kind in heard and MODES[kind] & modes and name in there and not schedule.able(self.settings, kind, {name: there[name]}).get(name, "no")
                and not (kind in soundfeed.FLAT and soundfeed.missing(kind))]

    def vs_kinds(self, k, r):
        """What is this radio's to do, by the list: not what another one does, nor what a receiver rests on all the time."""
        there, parked = self.radios_there(), self.vs_parked()
        return [kind for kind in self.vs_can(k, r) if kind not in parked and schedule.doer(self.settings, kind, there)[0] == f"cx{k}"]

    def vs_parked(self):
        """{kind: radio}: what somebody hears all the time already."""
        out = {}
        if self.flat_feed and not (self.vs_trip and self.vs_trip.get("feed") is self.flat_feed):
            out[self.flat_job] = next((f"cx{k}" for k, r in self.conn.radios.items() if r is self.flat_feed.radio), None)
        w = sdr_jobs.current_job(check=False).split()
        if len(w) > 1 and not (self.rounds_making() and self.rd and self.rd.hop):
            out[{"coast": "navtex"}.get(w[0], w[0])] = w[1]
        return out

    def vs_last(self):
        """{kind: when it was last there}. Where nothing is heard it looks less and less often."""
        out = dict(self.vs_tried)
        out["marine"] = max([c.get("ts") or 0 for c in self.vhf_casts] + [self.vs_tried.get("marine", 0)])
        for kind, n in self.vs_empty.items():
            out[kind] = out.get(kind, 0) + schedule.every(self.settings, kind) * 60 * (2 ** n - 1)
        return out

    def vs_coming(self, k, r, now, hours=12):
        here, last = self.home(), self.vs_last()
        return sorted((v for kind in self.vs_kinds(k, r) for v in schedule.coming(self.settings, kind, now, here, last.get(kind, 0), f"cx{k}", hours)), key=lambda v: v["start"])

    def vs_short(self):
        some = [(k, r) for k, r in self.conn.radios.items() if self.vs_set(r)] if hasattr(self, "conn") else []
        return [w for k, r in some if (w := short(radios.named(f"cx{k}"), self.vs_set(r), {kind: schedule.every(self.settings, kind, f"cx{k}") for kind in self.vs_kinds(k, r)}))]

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
                if r.found.key not in self.vs_later and any(schedule.every(self.settings, kind, f"cx{k}") for kind in self.vs_kinds(k, r)) and self.vs_may_ask():
                    self.vs_question(k, r)
                    return
                continue
            why = self.vs_blocked(k, r, now)            # asked every time: it also notes who touched it
            if why or not s["on"] or s.get("offline") and Online.ok():
                continue
            some = due(now, self.vs_coming(k, r, now, 1), self.vs_done)
            if some:
                self.vs_notice(k, r, some, now)
                return

    def vs_may_ask(self):
        """A question over the whole screen: not while directions are given, somebody is overboard, or another one is open."""
        return not self.guiding and not self.nav.mob and not self.win.get_visible_dialog()

    # ------------------------------------------------------------------ there and back
    def vs_notice(self, k, r, some, now, seconds=NOTICE_S):
        """some: what is due; one after the other, then back."""
        for v in some:
            self.vs_done.add(v["id"])
            if v["kind"] != "navtex":
                self.vs_tried[v["kind"]] = now          # called off or nothing heard: the next one is due after the whole time
        s = self.vs_set(r) or FIRST
        name, back = radios.named(f"cx{k}"), tuple(s["back"]) if s.get("back") else None
        trip = self.vs_trip = {"radio": r, "key": k, "todo": list(some), "visit": some[0], "kinds": {v["kind"] for v in some}, "stage": "notice", "back": back,
                               "was": (r.state.get("hz"), r.state.get("mode"))}
        minutes = max(1, round(sum(v["end"] - max(now, v["start"]) for v in some) / 60))
        trip["toast"] = self.offer(f"{name} leaves in {seconds} seconds to fetch {together([v['name'] for v in some])}, for about {minutes} {'minute' if minutes == 1 else 'minutes'}. Then it comes back.",
                                   "Cancel", lambda: self.vs_cancel(trip), seconds)
        GLib.timeout_add_seconds(seconds, self.vs_leave, trip)
        self.vs_show()

    def vs_cancel(self, trip):
        if self.vs_trip is trip and trip["stage"] == "notice":
            self.vs_trip = None
            self.vs_show()

    def vs_leave(self, trip):
        r, k = trip["radio"], trip["key"]
        if self.vs_trip is not trip or trip["stage"] != "notice":
            return False
        if self.conn.radios.get(k) is not r or r.status != "running" or r.sending or (r.state.get("hz"), r.state.get("mode")) != trip["was"]:
            self.vs_trip = None                         # somebody used it in the meantime
            self.vs_show()
            return False
        if store.READONLY and not self.vs_even_now:     # a picture of the notice: nothing is fetched
            self.vs_trip = None
            return False
        trip["stage"], trip["back"] = "there", trip["back"] or trip["was"]
        self.vs_leg(trip, trip["todo"].pop(0))
        return False

    def vs_leg(self, trip, v):
        """One of the things to fetch begins."""
        r, k = trip["radio"], trip["key"]
        now = self.vs_clock()
        long = schedule.STAY_S[v["kind"]]
        trip.update(visit=v, end=v["end"] if v["kind"] == "navtex" else now + long, there=False, left=connectors.now(), since=now, feed=None)
        if v["kind"] == "marine":
            self.vhf_from_radio(f"cx{k}")
            f = self.vhf_feed
            if f and f.radio is r:
                trip["feed"], trip["there"] = f, True
                f.was = None, None                      # where it goes afterwards is decided here
            else:
                self.vs_leg_over(trip, now)
        elif v["kind"] == "navtex":
            self.vs_navtex(trip)
        else:
            trip["dial"] = soundfeed.FLAT[v["kind"]][0]
            self.flat_begin(v["kind"], f"cx{k}")
            trip["feed"] = self.flat_feed
            if not self.flat_feed:
                self.vs_leg_over(trip, now)
        self.vs_show()

    def vs_navtex(self, trip):
        from cm_coast import Feed
        r, v = trip["radio"], trip["visit"]
        trip["dial"] = v["hz"] - schedule.BELOW
        os.makedirs(self.co_folder, exist_ok=True)
        self.co_listen()                                # a new warning is told on whatever page is open
        trip["feed"] = self.co_feed = Feed("navtex", v["hz"], self.co_folder, r)
        r.want("coast", ["sound"])
        usb = next(m for m in r.about["modes"] if m.upper() == "USB")

        def there(ok, why):
            if not ok and self.vs_trip is trip and trip["visit"] is v:
                trip["why"] = why
            return False
        r.tune(trip["dial"], usb, lambda ok, why: GLib.idle_add(there, ok, why))

    def vs_on_trip(self, trip, now):
        r, v, f = trip["radio"], trip["visit"], trip.get("feed")
        if trip["stage"] == "notice":
            return
        name = radios.named(f"cx{trip['key']}")
        if self.conn.radios.get(trip["key"]) is not r or r.status != "running":
            self.vs_over(trip)
        elif r.sending:
            hz = trip["back"][0]
            self.vs_over(trip, by_hand=True)
            self.offer(f"{name} was sent on, so fetching the weather is over. It is on {mhz(r.state.get('hz') or 0)}.", f"Back to {mhz(hz)}", lambda: self.vs_go_back(trip))
        elif v["kind"] == "marine":
            if f.over():
                if self.vs_near_marine(f, r):
                    self.vs_leg_over(trip, now)
                else:                                   # somebody tuned it to something else: it stays there
                    self.vs_over(trip, by_hand=True)
        elif not trip["there"]:
            if near_enough(r.state.get("hz"), trip["dial"]):
                trip["there"] = True
            elif trip.get("why") or connectors.now() - trip["left"] > TUNE_S:
                self.vs_over(trip, f"{name} didn't go to {mhz(trip['dial'])}. {trip.get('why') or ''}".rstrip())
        elif not near_enough(r.state.get("hz"), trip["dial"]):
            self.vs_over(trip, by_hand=True)            # somebody turned the knob: it stays there
        elif now >= trip["end"] and v["kind"] == "navtex" and not f.over() and (more := self.vs_station_after(trip, now)):
            self.vs_done.add(more["id"])                # the next station begins as this one ends: the same frequency, and it goes on reading
            trip.update(visit=more, end=more["end"])
            self.vs_show()
        elif now >= trip["end"] or f.over():
            self.vs_leg_over(trip, now)

    def vs_station_after(self, trip, now):
        return next((v for v in due(now, self.vs_coming(trip["key"], trip["radio"], now, 1), self.vs_done) if v["kind"] == "navtex"), None)

    def vs_near_marine(self, f, r):
        """Whether it still stands where the forecast put it, or where it was before that."""
        hz = r.state.get("hz")
        return any(near_enough(hz, x) for x in ([f.at_hz()] if getattr(f, "reached", None) else [self.vs_trip["was"][0]]))

    def vs_leg_over(self, trip, now):
        """This one is done. The next one that is due, or back."""
        kind = trip["visit"]["kind"]
        if kind in soundfeed.FLAT:
            self.vs_empty[kind] = 0 if self.rounds_heard(kind, trip["since"]) else min(self.vs_empty.get(kind, 0) + 1, 2)
        self.vs_end_feed(trip)
        more = trip["todo"] or [v for v in due(now, self.vs_coming(trip["key"], trip["radio"], now, 1), self.vs_done) if v["kind"] == "navtex" or v["kind"] not in trip["kinds"]]
        if more and self.vs_trip is trip:
            v = more.pop(0) if more is trip["todo"] else more[0]
            self.vs_done.add(v["id"])
            trip["kinds"].add(v["kind"])
            if v["kind"] != "navtex":
                self.vs_tried[v["kind"]] = now
            if not (v["kind"] == "navtex" and now >= v["end"]):
                self.vs_leg(trip, v)
                return
        self.vs_over(trip)
        self.vs_go_back(trip)

    def vs_end_now(self):
        """A finger on "Back now"."""
        trip = self.vs_trip
        if not trip or trip["stage"] != "there":
            return
        if trip["visit"]["kind"] == "marine":
            trip["feed"].was = trip["back"]             # it may just be on its way to another channel: it goes back itself, after that
            self.vs_over(trip)
        else:
            self.vs_over(trip)
            self.vs_go_back(trip)

    def vs_end_feed(self, trip):
        f, trip["feed"] = trip.get("feed"), None
        if not f:
            return
        if f is self.co_feed:
            self.co_stop()
        elif f is self.flat_feed:
            self.flat_end()
        elif trip["visit"]["kind"] == "marine" and not f.over():
            f.stop()

    def vs_over(self, trip, say="", by_hand=False):
        """The receiving ends. Where the radio goes is somebody else's matter."""
        if self.vs_trip is trip:
            self.vs_trip = None
        self.vs_end_feed(trip)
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
            return f"Leaves in a moment to fetch {together([v['name'] for v in t['todo']])}"
        return f"Fetching {t['visit']['name']}, until about {time.strftime('%H:%M', time.localtime(t['end']))}"
