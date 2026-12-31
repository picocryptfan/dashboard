"""Scheduled frequencies of a connected radio: when it goes, that it says so and can be called off, that it comes back, and that whoever uses the radio wins.
Everything made up; nothing here can send."""
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi  # noqa: E402
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

import coast  # noqa: E402
import connectors  # noqa: E402
import radios  # noqa: E402
import schedule  # noqa: E402
import soundfeed  # noqa: E402
import visits  # noqa: E402
from run_tests import run_all  # noqa: E402

N = types.SimpleNamespace
HERE = (43.65, -79.38)
DAY = 1_798_416_000                             # midnight UTC
clock = [0.0]
connectors.now = lambda: clock[0]
timers = []
soundfeed.missing = lambda job: None
visits.sdr_jobs = N(current_job=lambda check=True: running[0])
running = [""]                                  # what a receiver of this device does
visits.GLib = N(timeout_add_seconds=lambda s, f, *a: timers.append((clock[0] + s, f, a)), idle_add=lambda f, *a: f(*a))
OTHER = (90, "D", 490, "Other", "French", 0)
APART = [OTHER, (100, "A", 518, "First", "English", 0), (200, "G", 518, "Second", "English", 0), (300, "C", 518, "Third", "English", 0)]
coast.navtex_near = lambda here, now=None: APART


class Radio:
    def __init__(self, hz=14_074_000, mode="USB", modes=("USB", "FM", "AM"), can=("tune", "sound", "send")):
        self.found, self.about, self.can = N(key="made-up", name="Made-up"), {"name": "Made-up", "modes": list(modes)}, set(can)
        self.status, self.sending, self.state, self.tuned, self.wants, self.refuses, self.work = "running", False, {"hz": hz, "mode": mode}, [], {}, "", None

    def tune(self, hz, mode=None, then=None):
        self.tuned.append((hz, mode))
        if self.refuses:
            return then(False, self.refuses)
        self.state = {**self.state, "hz": hz, "mode": mode or self.state["mode"]}
        if then:
            then(True, "")

    def want(self, who, streams):
        self.wants[who] = list(streams)

    def busy(self):
        return self.work


class Feed:
    def __init__(self, kind, hz, folder, radio):
        self.kind, self.hz, self.radio, self.done = kind, hz, radio, False

    def over(self):
        return self.done

    def end(self):
        self.done = True


class Listener:
    """As marine_feed.Listener: it goes back by itself, unless somebody uses the radio."""
    def __init__(self, r):
        self.radio, self.was, self.done, self.reached = r, (r.state["hz"], r.state["mode"]), False, "21B"
        r.tune(161_650_000, "FM")

    def at_hz(self):
        return 161_650_000

    def stop(self):
        self.done = True
        if self.was[0] and not self.radio.sending and self.radio.state["hz"] == 161_650_000:
            self.radio.tune(*self.was)

    def over(self):
        return self.done


sys.modules["cm_coast"] = N(Feed=Feed)


class App(visits.VisitsKeys):
    vhf_feed = co_feed = flat_feed = None
    vs_even_now, guiding, co_folder = True, False, "/tmp"

    def __init__(self, r, **chosen):
        clock[0] = 10_000.0
        timers.clear()
        self.settings, self.conn, self.vhf_casts, self.nav = {}, N(radios={1: r}), [], N(mob=None)
        self.said, self.offers, self.asked, self.there = [], [], [], {"cx1": None}
        self.win = N(get_visible_dialog=lambda: None)
        radios.connected["cx1"] = "Made-up"
        self.vs_begin()
        timers.clear()
        self.heard, self.flat_job, running[0] = True, None, ""
        lines = {k: {"every": 0} for k in visits.FETCHES} if chosen else {}
        for k in [k for k in chosen if k in visits.FETCHES]:
            lines[k] = {"every": chosen.pop(k)}
        self.settings["schedule"] = {"lines": lines}
        if lines:
            self.settings["visits"] = {"made-up": {**visits.FIRST, "on": True, **chosen}}

    def save_settings(self):
        pass

    def home(self):
        return HERE

    def radios_there(self):
        return self.there

    def toast(self, text):
        self.said.append(text)

    def offer(self, text, key, go, seconds=30):
        self.offers.append((text, key, go))

    def vs_question(self, k, r):
        self.vs_later.add(r.found.key)
        self.asked.append(k)

    def vs_show(self):
        pass

    def co_listen(self):
        pass

    def rounds_making(self):
        return False

    def rounds_heard(self, kind, since):
        return self.heard

    def flat_begin(self, job, dev):
        self.conn.radios[1].tune(soundfeed.FLAT[job][0], "FM")
        self.flat_feed, self.flat_job = Feed(job, 0, "", self.conn.radios[1]), job

    def flat_end(self):
        f, self.flat_feed = self.flat_feed, None
        f.end()

    def co_stop(self):
        f, self.co_feed = self.co_feed, None
        f.radio.want("coast", [])
        f.end()

    def vhf_from_radio(self, dev):
        self.vhf_feed = Listener(self.conn.radios[1])

    def run(self, at, seconds, each=None):
        """at: the time of day; every five seconds a look, and the timers that are due."""
        for n in range(0, seconds, 5):
            self.vs_clock = lambda t=at + n: t
            clock[0] += 5
            for t in [t for t in timers if t[0] <= clock[0]]:
                timers.remove(t)
                t[1](*t[2])
            if each:
                each(n)
            if self.vhf_feed and self.vhf_feed.over():
                self.vhf_feed = None
            self.vs_tick(at + n)
        return at + seconds


def slot(letter):
    return coast.next_navtex(letter, DAY + 100)


def test_in_a_sentence():
    s = {**visits.FIRST, "on": True}
    assert visits.short("Made-up", s, {"marine": 360, "navtex": 720}) == "The Made-up fetches the marine forecast every 6 hours and NAVTEX twice a day, then goes back. It says so before, and you can cancel."
    assert visits.short("Made-up", {**s, "offline": True}, {"aprs": 60, "ships": 15, "navtex": 0}).startswith("The Made-up fetches APRS stations every hour and ships every 15 minutes when there is no internet, then")
    assert visits.short("Made-up", {**s, "on": False}, {"marine": 360}) is None and visits.short("Made-up", s, {}) is None


def test_when_to_leave():
    v = {"id": "x", "kind": "navtex", "start": 1000, "end": 1600}
    assert not visits.due(900, [v]) and visits.due(966, [v]) == [v] and visits.due(1300, [v])
    assert not visits.due(1400, [v]), "too little of it is left"
    assert not visits.due(1000, [v], {"x"}), "once"


def test_only_what_can_be_heard_here():
    was, coast.navtex_near = coast.navtex_near, lambda here, now=None: [OTHER]
    try:
        a = App(Radio())
        coast_of = [s for s in coast.STEADY][0]
        a.home = lambda: (coast_of[2] + 0.1, coast_of[3])
        assert a.vs_can(1, a.conn.radios[1]) == ["marine"], "the only NAVTEX is on the other frequency"
        coast.navtex_near = lambda here, now=None: APART
        assert a.vs_can(1, a.conn.radios[1]) == ["marine", "navtex"]
        a.home = lambda: (52.0, -106.0)
        coast.navtex_near = lambda here, now=None: []
        a.run(DAY, 60)
        assert a.vs_can(1, a.conn.radios[1]) == [] and not a.asked, "nothing to fetch in the middle of the land, so no question"
        a.home = lambda: None
        assert a.vs_can(1, a.conn.radios[1]) == ["marine"]
    finally:
        coast.navtex_near = was


def test_asked_once_and_not_while_driving():
    r = Radio()
    a = App(r)
    a.guiding = True
    a.run(DAY, 60)
    assert not a.asked and not a.offers
    a.guiding = False
    a.run(DAY, 60)
    assert a.asked == [1], "asked, once"
    assert not r.tuned, "and without an answer it goes nowhere"
    a = App(Radio(can=("tune",)))
    a.run(DAY, 60)
    assert not a.asked, "one that gives no sound isn't asked about"
    a = App(Radio())
    a.settings["visits"] = {"made-up": {**visits.FIRST, "on": False}}
    a.run(DAY, 3600)
    assert not a.asked and not a.offers, "No means no"


def test_navtex_there_and_back():
    r = Radio()
    a = App(r, navtex=240)
    t = slot("A")
    now = a.run(t - 120, 80)
    assert not a.offers and not r.tuned
    now = a.run(now, 20)
    assert len(a.offers) == 1 and "30 seconds" in a.offers[0][0] and a.offers[0][1] == "Cancel" and not r.tuned, a.offers
    now = a.run(now, 40)
    assert r.tuned == [(517_000, "USB")] and now <= t + 20 and r.wants["coast"] == ["sound"] and a.co_feed.hz == 518_000
    assert "Fetching NAVTEX from First" in a.vs_words(1) and a.vs_words(2) == ""
    now = a.run(now, 500)
    assert len(r.tuned) == 1, "it stays for the station's ten minutes"
    a.run(now, 120)
    assert r.tuned[1:] == [(14_074_000, "USB")] and a.co_feed is None and r.wants["coast"] == [] and a.vs_trip is None, r.tuned


def test_one_station_after_the_other():
    was, coast.navtex_near = coast.navtex_near, lambda here, now=None: [(100, "A", 518, "First", "English", 0), (200, "B", 518, "Second", "English", 0)]
    try:
        r = Radio()
        a = App(r, navtex=240)
        now = a.run(slot("A") - 60, 720)
        assert len(r.tuned) == 1 and "from Second" in a.vs_words(), "it stays for the next one"
        a.run(now, 700)
        assert r.tuned[1:] == [(14_074_000, "USB")] and len(a.offers) == 1, r.tuned
        for stop in ("knob", "send"):               # whoever took it over during the first keeps it during the second
            r = Radio()
            a = App(r, navtex=240)
            now = a.run(slot("A") - 60, 90)
            if stop == "knob":
                r.state["hz"] = 7_074_000
            else:
                r.sending = True
                now = a.run(now, 400)
                r.sending = False
            now = a.run(now, 240 if stop == "send" else 60)
            assert len(r.tuned) == 1 and not a.vs_trip, stop
    finally:
        coast.navtex_near = was


def test_called_off():
    r = Radio()
    a = App(r, navtex=240)
    now = a.run(slot("A") - 60, 40)
    a.offers[0][2]()
    a.run(now, 580)
    assert not r.tuned and len(a.offers) == 1, "called off, and not asked again for the same one"


def test_back_to_a_chosen_frequency():
    r = Radio()
    a = App(r, navtex=240, back=[146_520_000, "FM"])
    a.run(slot("A") - 60, 760)
    assert r.tuned[-1] == (146_520_000, "FM")


def test_marine_forecast():
    r = Radio()
    a = App(r, marine=360)
    now = a.run(DAY, 60)
    assert r.tuned == [(161_650_000, "FM")], r.tuned
    a.vhf_feed.stop()                           # it is done
    now = a.run(now, 60)
    assert r.tuned[-1] == (14_074_000, "USB") and a.vs_trip is None
    n = len(r.tuned)
    now = a.run(now, 5 * 3600)
    assert len(r.tuned) == n, "not again before the six hours are over"
    a.run(now, 3700)
    assert len(r.tuned) > n


def test_who_sends_wins():
    r = Radio()
    a = App(r, navtex=240)
    now = a.run(slot("A") - 60, 90)
    assert a.vs_trip["stage"] == "there"
    r.sending = True
    now = a.run(now, 10)
    assert a.vs_trip is None and a.co_feed is None and len(r.tuned) == 1, "over, and the radio isn't moved while it sends"
    assert a.offers[-1][1] == "Back to 14.074 MHz"
    r.sending = False
    now = a.run(now, 300)
    assert len(r.tuned) == 1, "nor by itself afterwards"
    a.offers[-1][2]()
    assert r.tuned[-1] == (14_074_000, "USB")
    r = Radio()                                 # somebody talks before it would leave
    a = App(r, navtex=240)
    r.sending = True
    now = a.run(slot("A") - 300, 200)
    r.sending = False
    a.run(now, 500)
    assert not r.tuned and not a.offers, "ten minutes of rest after a talk"
    r = Radio()                                 # during the notice
    a = App(r, navtex=240)
    now = a.run(slot("A") - 60, 40)
    r.sending = True
    a.run(now, 60)
    assert len(a.offers) == 1 and not r.tuned and a.vs_trip is None


def test_who_turns_the_knob_wins():
    r = Radio()
    a = App(r, navtex=240)
    now = a.run(slot("A") - 60, 90)
    r.state["hz"] = 7_074_000
    a.run(now, 700)
    assert r.tuned == [(517_000, "USB")] and a.vs_trip is None and a.co_feed is None, "it stays where the person put it"
    r = Radio()
    a = App(r, navtex=240)
    now = a.run(slot("A") - 60, 40)
    r.state["hz"] = 7_074_000                   # during the notice
    a.run(now, 60)
    assert not r.tuned
    r = Radio()
    a = App(r, navtex=240)

    def tuning(n):
        r.state["hz"] += 1000                   # all the time
    a.run(slot("A") - 60, 600, tuning)
    assert not r.tuned and not a.offers


def test_a_radio_that_refuses_or_goes():
    r = Radio()
    r.refuses = "Not in this band."
    a = App(r, navtex=240)
    a.run(slot("A") - 60, 600)
    assert "Not in this band." in a.said[0] and len(r.tuned) == 1 and a.vs_trip is None, (a.said, r.tuned)
    r = Radio()
    a = App(r, navtex=240)
    now = a.run(slot("A") - 60, 90)
    r.status = "waiting"
    a.run(now, 60)
    assert a.vs_trip is None and a.co_feed is None and len(r.tuned) == 1


def test_not_beside_other_work():
    for what in ("busy", "feed"):
        r = Radio()
        a = App(r, navtex=240)
        if what == "busy":
            r.work = {"why": "Updating"}
        else:
            a.co_feed = Feed("fax", 1, "", r)
        a.run(slot("A") - 60, 600)
        assert not r.tuned and not a.offers, what
    was, visits.Online.ok = visits.Online.ok, lambda: True
    try:
        r = Radio()
        a = App(r, navtex=240, offline=True)
        a.run(slot("A") - 60, 600)
        assert not r.tuned, "only without internet"
        visits.Online.ok = lambda: False
        a = App(r, navtex=240, offline=True)
        a.run(slot("A") - 60, 200)
        assert r.tuned
    finally:
        visits.Online.ok = was


def flat(fn):
    def go():
        radios.flat.add("cx1")
        try:
            fn()
        finally:
            radios.flat.clear()
    return go


@flat
def test_aprs_and_ships():
    r = Radio()
    a = App(r, aprs=60, ships=60)
    now = a.run(DAY, 45)
    assert len(a.offers) == 1 and "to fetch ships and APRS stations, for about 5 minutes" in a.offers[0][0], a.offers
    assert r.tuned == [(161_975_000, "FM")] and a.flat_job == "ships"
    now = a.run(now, 120)
    assert r.tuned[-1] == (144_390_000, "FM") and a.flat_job == "aprs", "from one to the other, not home in between"
    now = a.run(now, 190)
    assert r.tuned[-1] == (14_074_000, "USB") and len(r.tuned) == 3 and a.flat_feed is None and a.vs_trip is None, r.tuned
    now = a.run(now, 3000)
    assert len(r.tuned) == 3
    a.heard = False
    now = a.run(now, 900)
    n = len(r.tuned)
    assert n == 6, "an hour later"
    now = a.run(now, 3600)
    assert len(r.tuned) == n, "nothing was heard, so it leaves only every second time"


@flat
def test_not_where_a_receiver_is_parked():
    r = Radio()
    a = App(r, aprs=15)
    running[0] = "aprs rtlsdr"
    a.run(DAY, 1800)
    assert not r.tuned and not a.offers, "a receiver hears APRS all the time already"
    running[0] = ""
    a.run(DAY + 1800, 60)
    assert r.tuned
    r = Radio()
    a = App(r, aprs=15)
    a.there = {"cx1": None, "rtlsdr": [(24, 1766)]}
    a.run(DAY, 1800)
    assert not r.tuned, "a receiver is there that can: this one stays free for talking"
    schedule.choose(a.settings, "aprs", radio="cx1")
    a.run(DAY + 1800, 60)
    assert r.tuned, "the user wants this one"


def test_forecast_and_navtex_in_one_trip():
    r = Radio()
    a = App(r, navtex=240, marine=360)
    a.vhf_casts = [{"ts": slot("A") + 60 - 6 * 3600}]               # due one minute after the station begins
    now = a.run(slot("A") - 60, 600)
    assert r.tuned == [(517_000, "USB")] and len(a.offers) == 1
    now = a.run(now, 100)
    assert r.tuned[-1] == (161_650_000, "FM") and a.vs_trip["visit"]["kind"] == "marine", r.tuned
    a.vhf_feed.stop()
    a.run(now, 20)
    assert r.tuned[-1] == (14_074_000, "USB") and len(r.tuned) == 3 and a.vs_trip is None and len(a.offers) == 1, r.tuned


def test_somebody_tunes_during_the_forecast():
    r = Radio()
    a = App(r, marine=360)
    now = a.run(DAY, 60)
    r.state["hz"] = 156_800_000
    a.vhf_feed.done = True                      # as the listener does when it sees that
    a.run(now, 300)
    assert r.state["hz"] == 156_800_000 and len(r.tuned) == 1 and a.vs_trip is None


def test_back_now():
    for some in ({"navtex": 240}, {"marine": 360}):
        r = Radio()
        a = App(r, **some)
        a.run(slot("A") - 60, 90)
        assert a.vs_trip["stage"] == "there"
        a.vs_end_now()
        assert r.tuned[-1] == (14_074_000, "USB") and a.vs_trip is None and len(r.tuned) == 2, (some, r.tuned)


if __name__ == "__main__":
    run_all(globals(), "scheduled frequencies")
