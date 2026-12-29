"""Doppler: the shift itself against another way to work it out, and a radio that follows a satellite, with everything that may come between.
Run: python3 tests/test_doppler.py"""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import doppler  # noqa: E402
import sats  # noqa: E402
from run_tests import run_all  # noqa: E402

HERE = 43.64, -79.38
ISS = sats.Sat("ISS", "1 25544U 98067A   08264.51782528 -.00002182  00000-0 -11606-4 0  2927",
               "2 25544  51.6416 247.4627 0006703 130.5360 325.0288 15.72125391563537", ("ISS",))
PASS = max(ISS.passes(*HERE, 1221912000.0), key=lambda p: p["max_el"])           # 20 Sep 2008, when these orbit data are from
RISES, SETS = PASS["aos"], PASS["los"]


def by_speed(t):
    """The same from the speed that SGP4 gives, less that of the ground here, along the line between them."""
    days = t / 86400 + 2440587.5
    jd, fr = math.floor(days), days - math.floor(days)
    _e, r, v = ISS.rec.sgp4(jd, fr)
    th, w = sats.gmst(jd + fr), 7.2921159e-5
    x, y, z = sats.geodetic_to_ecef(*HERE)
    here = math.cos(th) * x - math.sin(th) * y, math.sin(th) * x + math.cos(th) * y, z
    ground = -w * here[1], w * here[0], 0
    d, s = [a - b for a, b in zip(r, here)], [a - b for a, b in zip(v, ground)]
    return -sum(a * b for a, b in zip(d, s)) / math.sqrt(sum(a * a for a in d)) / 299792.458


def test_the_shift():
    for i in range(21):
        t = RISES + (SETS - RISES) * i / 20
        assert abs(ISS.shift(t, *HERE) - by_speed(t)) * 435e6 < 5, (i, ISS.shift(t, *HERE), by_speed(t))        # Hz
    up, top, down = (145.8e6 * ISS.shift(t, *HERE) for t in (RISES, PASS["tca"], SETS))
    assert 2800 < up < 3700 and -3700 < down < -2800 and abs(top) < 700, (up, top, down)
    assert doppler.words(3120, 145.8) == "+3.1 kHz, 145.803 MHz" and doppler.words(-9900, 435.795).startswith("−9.9 kHz, 435.785")


class Radio:
    """Tunes at once, in steps of its own; hand: where somebody turned it to."""
    def __init__(self, hz=0, step=1, deaf=False):
        self.hz, self.step, self.deaf, self.tuned = hz, step, deaf, []

    def tune(self, hz):
        self.tuned.append(hz)
        if not self.deaf:
            self.hz = round(hz / self.step) * self.step


def follow(r, hz, mode, during=None, start=RISES - 60, **k):
    """Second by second until it is over: (why, when)"""
    f = doppler.Follower("ISS", lambda t: ISS.shift(t, *HERE), RISES, SETS, hz, mode, r.tune, **k)
    t = start
    f.go(t)
    while True:
        t += 1
        sending = bool(during and during(t, r, f))
        n = len(r.tuned)
        why = f.tick(t, r.hz, sending)
        assert len(r.tuned) <= n + (not sending), "tuned while it sends, or twice in a second"
        if why:
            return why, t
        assert t < SETS + 5
        if not sending and f.asked is None and f.moved is None and not during:
            assert abs(r.hz - f.heard_at(t)) <= max(f.step, 20) + r.step + 150, (t - RISES, r.hz, f.heard_at(t))


def test_followed_until_it_sets():
    r = Radio()
    why, t = follow(r, 437.8e6, "fm")
    assert why == "ISS has set." and t > SETS and 15 <= len(r.tuned) <= 25, (why, len(r.tuned))
    assert r.tuned[0] > 437.808e6 and r.tuned[-1] < 437.792e6 and sorted(r.tuned, reverse=True) == r.tuned
    r = Radio()
    assert follow(r, 435.64e6, "usb")[0] == "ISS has set." and len(r.tuned) > 200
    r = Radio(step=5000)                                        # one with steps of 5 kHz
    assert follow(r, 437.8e6, "fm")[0] == "ISS has set."
    r = Radio()                                                 # a receiver that is silent for a moment each time
    assert follow(r, 437.8e6, "fm", step=4000)[0] == "ISS has set." and len(r.tuned) <= 6
    r = Radio()
    assert follow(r, 145.8e6, "fm", step=4000)[0] == "ISS has set." and len(r.tuned) <= 3


def test_the_hand_wins():
    def turn(t, r, _f):
        if t == round(RISES) + 100.5 or not hasattr(r, "was") and t > RISES + 100:
            r.was, r.hz = True, 146_520_000
    r = Radio()
    why, t = follow(r, 145.8e6, "fm", turn)
    assert why.startswith("You tuned the radio") and t < RISES + 105 and r.hz == 146_520_000
    r = Radio()
    why, _t = follow(r, 435.64e6, "usb", turn)                  # another band altogether
    assert "isn't followed any more" in why and r.hz == 146_520_000


def test_a_station_found_by_hand_is_followed():
    seen = {}

    def turn(t, r, f):
        k = int(t - RISES - 100)
        if 0 <= k < 5:                                          # five seconds of turning, 400 Hz each
            r.hz += 400
            seen[k] = len(r.tuned)
        if k == 40:
            seen["then"] = f.hz
    r = Radio()
    why, _t = follow(r, 435.64e6, "usb", turn)
    assert why == "ISS has set.", why
    assert seen[4] - seen[1] <= 1, "it was tuned while a hand was turning the knob"
    assert 435.641e6 < seen["then"] < 435.6428e6, seen          # what the satellite really sends there


def test_never_while_it_sends():
    def key(t, _r, _f):
        return RISES + 100 < t < RISES + 160
    r = Radio()
    assert follow(r, 437.8e6, "fm", key)[0] == "ISS has set."


def test_gone_or_elsewhere():
    r = Radio(145_000_000, deaf=True)
    why, t = follow(r, 145.8e6, "fm")
    assert "somewhere else" in why and t <= RISES - 60 + 7 and len(r.tuned) == 1

    def pull(t, r, _f):
        if t > RISES + 50:
            r.hz = None
    r = Radio()
    assert "isn't connected" in follow(r, 145.8e6, "fm", pull)[0]



def test_the_key_on_the_page():
    """Listen while a satellite passes: a connected radio is tuned to where it is heard now and follows; a second tap ends it."""
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    import cm_radio
    import radios
    page = next(c for c in vars(cm_radio).values() if isinstance(c, type) and "cm_sat_go" in vars(c))
    now = [RISES + 60]
    real, cm_radio.time = cm_radio.time, type("Clock", (), {"time": staticmethod(lambda: now[0])})
    timers, cm_radio.GLib = [], type("GLib", (), {"timeout_add": staticmethod(lambda _ms, fn: timers.append(fn) or 1)})

    class Connected:
        sending, state = False, {}

        def tune(self, hz):
            did.append(("tune", hz))
            self.state = {"hz": hz}
    did, x = [], Connected()

    class App(page):
        def __init__(self):
            self.me, self.cm_follow, self.cm_follow_dev, self.cm_follow_tick, self.ls_cur, self.ls_on, self.sdr_changing = HERE, None, None, 0, None, False, False
            self.cm_pass = sats.Sat.__new__(sats.Sat), PASS
            self.cm_pass[0].__dict__.update(ISS.__dict__, meta=("ISS", 25544, 437.8, "FM", "", "fm"))
            self.stack = type("Stack", (), {"get_visible_child_name": staticmethod(lambda: "sdr")})()
            self.dev = "cx1"

        def on_listen(self, hz, mode, dev=None):
            did.append(("listen", hz, mode, dev))
            x.state = {"hz": hz}
            self.ls_cur, self.ls_on = {"hz": hz, "dev": dev}, True

        sdr_listen = on_listen
        go_page = toast = cm_show_pass = lambda self, *_a: None

        def radio_ask(self, *_a):
            return False

        def radio_for(self, *_a):
            return self.dev

        def cx_radio(self, _r):
            return x
    radios.connected["cx1"] = "Made-up"
    try:
        a = App()
        a.cm_sat_go()
        assert did[0][0] == "listen" and did[0][1] > 437.8e6 + 5000 and did[0][3] == "cx1" and len(timers) == 1, did
        for _ in range(260):
            now[0] += 1
            assert timers[0]()
        assert len(did) > 3 and all(d[0] == "tune" for d in did[1:]) and a.cm_follow
        n = len(did)
        a.cm_sat_go()
        assert a.cm_follow is None and len(did) == n and timers[0]() is False
        now[0] = RISES - 7200                                   # long before: the plain frequency, and nothing follows
        a.cm_sat_go()
        assert did[-1] == ("listen", 437_800_000, "fm", "cx1") and a.cm_follow is None and len(timers) == 1
        now[0], a.dev = RISES + 60, "rtlsdr"                    # a receiver: a few tunings in all
        a.cm_sat_go()
        n = len(did)
        for _ in range(330):
            now[0] += 1
            timers[-1]()
        at = [d[1] for d in did[n - 1:]]
        assert 2 <= len(did) - n <= 5 and all(a - b >= 4000 for a, b in zip(at, at[1:])) and did[-1][3] == "rtlsdr", did[n:]
        a.ls_on = False                                         # stopped
        now[0] += 1
        timers[-1]()
        assert a.cm_follow is None
    finally:
        cm_radio.time, cm_radio.GLib = real, gi.repository.GLib
        radios.connected.clear()


if __name__ == "__main__":
    run_all(globals(), "doppler")
