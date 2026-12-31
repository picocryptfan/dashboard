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
import visits  # noqa: E402
from run_tests import run_all  # noqa: E402

N = types.SimpleNamespace
HERE = (43.65, -79.38)
DAY = 1_798_416_000                             # midnight UTC
clock = [0.0]
connectors.now = lambda: clock[0]
timers = []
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
        self.radio, self.was, self.done = r, (r.state["hz"], r.state["mode"]), False
        r.tune(161_650_000, "FM")

    def stop(self):
        self.done = True
        if not self.radio.sending and self.radio.state["hz"] == 161_650_000:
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
        if chosen:
            self.settings["visits"] = {"made-up": {**visits.FIRST, "marine": 0, "navtex": 0, "on": True, **chosen}}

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

    def co_stop(self):
        f, self.co_feed = self.co_feed, None
        f.radio.want("coast", [])
        f.end()

    def vhf_from_radio(self, dev):
        self.vhf_feed = Listener(self.conn.radios[1])

    def run(self, at, seconds, each=None):
        """at: the time of day; every five seconds a look, and the timers that are due."""
        for n in range(0, seconds, 5):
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


def test_the_times():
    s = {**visits.FIRST, "navtex": 240}
    all_ = visits.coming(DAY, s, ["marine", "navtex"], {"marine": DAY - 3600}, HERE)
    assert [v["start"] for v in all_ if v["kind"] == "marine"] == [DAY + 5 * 3600], "six hours after the last one"
    nav = [v for v in all_ if v["kind"] == "navtex"]
    assert {v["name"] for v in nav} == {"NAVTEX from First", "NAVTEX from Second"} and len(nav) == 6 and all(v["hz"] == 517_000 for v in nav), nav
    twice = [v for v in visits.coming(DAY, {**s, "navtex": 720}, ["navtex"], {}, HERE, hours=24) if "First" in v["name"]]
    assert len(twice) == 2 and twice[1]["start"] - twice[0]["start"] == 43200, twice
    assert visits.coming(DAY, s, [], {}, HERE) == [] and visits.coming(DAY, {**s, "marine": 0}, ["marine", "navtex"], {}, None) == []


def test_in_a_sentence():
    s = {**visits.FIRST, "on": True}
    assert visits.short("Made-up", s, ["marine", "navtex"]) == "The Made-up fetches the marine forecast every 6 hours and NAVTEX twice a day, then goes back. It says so before, and you can cancel."
    assert visits.short("Made-up", {**s, "offline": True, "navtex": 0}, ["marine", "navtex"]).startswith("The Made-up fetches the marine forecast every 6 hours when there is no internet, then")
    assert visits.short("Made-up", {**s, "on": False}, ["marine"]) is None and visits.short("Made-up", s, []) is None


def test_when_to_leave():
    v = {"id": "x", "start": 1000, "end": 1600}
    assert not visits.due(900, [v]) and visits.due(966, [v]) and visits.due(1300, [v])
    assert not visits.due(1400, [v]), "too little of it is left"
    assert not visits.due(1000, [v], {"x"}), "once"


def test_only_what_can_be_heard_here():
    was, coast.navtex_near = coast.navtex_near, lambda here, now=None: [OTHER]
    try:
        a = App(Radio())
        coast_of = [s for s in coast.STEADY][0]
        a.home = lambda: (coast_of[2] + 0.1, coast_of[3])
        assert a.vs_kinds(1, a.conn.radios[1]) == ["marine"], "the only NAVTEX is on the other frequency"
        coast.navtex_near = lambda here, now=None: APART
        assert a.vs_kinds(1, a.conn.radios[1]) == ["marine", "navtex"]
        a.home = lambda: (52.0, -106.0)
        coast.navtex_near = lambda here, now=None: []
        a.run(DAY, 60)
        assert a.vs_kinds(1, a.conn.radios[1]) == [] and not a.asked, "nothing to fetch in the middle of the land, so no question"
        a.home = lambda: None
        assert a.vs_kinds(1, a.conn.radios[1]) == ["marine"]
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
