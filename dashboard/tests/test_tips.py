"""Suggestions for the transceiver, with a pretended clock and radio. Nothing is tuned."""
import calendar
import os
import sys
import time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["TZ"] = "America/Toronto"
time.tzset()
import schedule  # noqa: E402
import tips  # noqa: E402

HERE = 43.64, -79.38
T = calendar.timegm((2026, 12, 28, 14, 0, 0))               # 9:00 here
tips.GLib = type("G", (), {"timeout_add_seconds": staticmethod(lambda s, f, *a: LATER.append((s, f, a)))})
tips.shutil = type("S", (), {"which": staticmethod(lambda n: n)})
LATER = []
tips.coast.VOICE = [(n, 2749, la, lo, [[f"{t[:2]}:{t[2:]}", ["weather"]] for t in ts]) for n, la, lo, ts in (
    ("Lakeside", 43.9, -78.9, ("0040", "0740", "1440", "2010")), ("Lakeside, from Point", 44.2, -77.5, ("0240", "0810", "1540", "2120")), ("Long Island, French first", 44.8, -80.0, ("0437", "0847", "1407", "2317")))]        # made-up stations near HERE, at real times


def test_times():
    c = tips.coming(T, HERE, ["marine"], hours=12)
    first = [(time.strftime("%H%M", time.gmtime(t["start"])), t["name"], t["hz"]) for t in c]
    assert first[0] == ("1407", "Marine forecast, Long Island, French first", 2_749_000) and ("1440", "Marine forecast, Lakeside", 2_749_000) in first, first[:4]
    assert ("1530", "US Coast Guard, offshore forecast", 13_089_000) in first and all(T - 1500 < t["start"] < T + 12 * 3600 for t in c)
    assert len({t["id"] for t in c}) == len(c)
    assert not [t for t in tips.coming(T, (51.0, -114.0), ["marine"]) if "Marine" in t["name"]]        # Calgary
    late = tips.coming(T + 47 * 60, HERE, ["marine"], hours=1)      # 1447: Lakeside is still reading
    assert late[0]["name"].endswith("Lakeside") and late[0]["start"] < T + 47 * 60
    js = tips.coming(T, HERE, ["js8"], hours=12)
    assert [(time.localtime(t["start"]).tm_hour, t["hz"]) for t in js] == [(14, 14_078_000), (20, 7_078_000)], js
    assert not tips.coming(T, HERE, ["wwv"]) and tips.coming(T, HERE, ["wwv"], offline=True)[0]["modes"] == ("AM",)


def test_navtex():
    was, tips.coast.NAVTEX = tips.coast.NAVTEX, [("B", 518, "Lakeside", 43.9, -78.9, "en"), ("F", 490, "Lakeside", 43.9, -78.9, "fr"), ("X", 518, "Point", 44.2, -77.5, "en"),
                                                 ("H", 518, "Bay", 46.0, -75.0, "en"), ("C", 518, "Far away", 60.0, -130.0, "en")]
    t0 = calendar.timegm((2026, 12, 28, 12, 0, 0))
    c = [(time.strftime("%H%M", time.gmtime(t["start"])), t["name"], t["hz"]) for t in tips.coming(t0 + 14 * 60, HERE, ["navtex"], hours=9)]
    assert c == [("1210", "NAVTEX 518 kHz, Lakeside", 517_000), ("1550", "NAVTEX 518 kHz, Point", 517_000), ("1610", "NAVTEX 518 kHz, Lakeside", 517_000), ("1950", "NAVTEX 518 kHz, Point", 517_000),
                 ("2010", "NAVTEX 518 kHz, Lakeside", 517_000)], c
    assert not tips.coming(t0, None, ["navtex"]) and not tips.fitting(tips.coming(t0, HERE, ["navtex"]), {"rig": [(1.8, 30)]})
    tips.coast.NAVTEX = was


def test_only_what_no_receiver_hears():
    c = tips.coming(T, HERE, ["marine"])
    assert len(tips.fitting(c, {"rig": [(0, 30)], "rtlsdr": [(24, 1766)]})) == len(c)
    assert not tips.fitting(c, {"rig": [(0, 30)], "hackrf": None}) and not tips.fitting(c, {"rtlsdr": None})
    assert {t["hz"] for t in tips.fitting(tips.coming(T, HERE, ["marine"], hours=24), {"rig": [(5, 10)]})} == {6_501_000, 8_764_000}             # what its antenna is for


class Rig:
    def __init__(self):
        self.freq, self.mode, self.since, self.sent = 7_100_000, "LSB", 0, []

    def set_freq(self, hz, *modes):
        self.sent.append((hz, modes))
        self.freq, self.mode = hz, modes[0]


class App(tips.TipsKeys):
    def __init__(self, **s):
        self.settings, self.state, self.rig, self.said, self.offers = {"tips": s}, {"base": "marine"}, Rig(), [], []
        schedule.moved(self.settings)
        self.toast, self.offer = self.said.append, lambda text, key, go: self.offers.append((text, key, go))
        self.home, self.radios_there = lambda: HERE, lambda: {"rig": [(0, 30)], "rtlsdr": [(24, 1766)]}


LAKESIDE = T + 41 * 60


def test_it_only_suggests():
    a = App(js8=False, ft8=False)
    a.tips_tick(LAKESIDE)
    a.tips_tick(LAKESIDE + 10)
    assert len(a.offers) == 1 and a.offers[0][1] == "Go there" and "Lakeside" in a.offers[0][0] and not a.rig.sent, a.offers
    a.offers[0][2]()
    assert a.rig.sent == [(2_749_000, ("USB",))]
    a.tp_trip["went"] = LAKESIDE
    a.tips_tick(LAKESIDE + 60)
    assert len(a.offers) == 1
    a.tips_tick(LAKESIDE + 15 * 60)                           # over: it asks before it goes back
    assert a.offers[1][1] == "Back to 7.100 MHz" and len(a.rig.sent) == 1
    a.offers[1][2]()
    assert a.rig.sent[-1] == (7_100_000, ("LSB",))
    a = App(js8=False, ft8=False)
    a.state["base"] = "street"
    a.tips_tick(LAKESIDE)
    assert not a.offers and a.tips_next(LAKESIDE)
    a = App(on=False)
    a.tips_tick(LAKESIDE)
    assert not a.offers


def test_by_itself():
    a = App(auto=True, js8=False, ft8=False)
    LATER.clear()
    a.tips_tick(LAKESIDE)
    assert a.offers[0][1] == "Stay here" and not a.rig.sent
    s, f, args = LATER.pop()
    f(*args)
    assert a.rig.sent == [(2_749_000, ("USB",))]
    a.tp_trip["went"] = LAKESIDE
    a.tips_tick(LAKESIDE + 15 * 60)
    assert a.rig.sent[-1] == (7_100_000, ("LSB",)) and a.tp_trip is None
    a = App(auto=True, js8=False, ft8=False)                # "Stay here"
    a.tips_tick(LAKESIDE)
    a.offers[0][2]()
    s, f, args = LATER.pop()
    f(*args)
    assert not a.rig.sent
    a = App(auto=True, js8=False, ft8=False)                # somebody turns the knob in those seconds
    a.tips_tick(LAKESIDE)
    a.rig.freq += 500
    s, f, args = LATER.pop()
    f(*args)
    assert not a.rig.sent
    a = App(auto=True, js8=False, ft8=False)                # in use a minute ago: it only suggests
    a.rig.since = LAKESIDE - 60
    a.tips_tick(LAKESIDE)
    assert a.offers[0][1] == "Go there" and not LATER


def test_the_knob_wins():
    a = App(auto=True, js8=False, ft8=False)
    a.tips_tick(LAKESIDE)
    s, f, args = LATER.pop()
    f(*args)
    a.tp_trip["went"] = LAKESIDE
    a.rig.freq = 3_750_000
    a.tips_tick(LAKESIDE + 60)
    a.tips_tick(LAKESIDE + 16 * 60)
    assert a.tp_trip is None and len(a.rig.sent) == 1       # it is not pulled back


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_") and callable(f):
            f()
    print("tips tests: all passed")
