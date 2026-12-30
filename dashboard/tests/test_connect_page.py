"""What the page of a connector's radio makes of its messages: strength, power, modes, what was heard, and a waterfall whose past moves along."""
import base64
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np  # noqa: E402

import cm_connect as c  # noqa: E402
import cm_radio  # noqa: E402
from falling import Clock  # noqa: E402

assert c.strength({"dbm": -73}, 7e6) == (18, "S9") and c.strength({"dbm": -93}, 146e6) == (18, "S9")
assert c.strength({"dbm": -121}, 7e6) == (2, "S1") and c.strength({"dbm": -200}, 7e6) == (0, "S0")
assert c.strength({"over_s9_db": 20}, 0) == (22, "S9 +20 dB") and c.strength({"over_s9_db": 900}, 0)[0] == 30
assert c.strength({}, 7e6) == (None, "") and c.strength({"dbm": "loud"}, None) == (None, "") and c.strength({"dbm": float("nan")}, 1) == (None, "")
assert c.power_words({"watts": 4.8, "swr": 1.32}) == "4.8 W, SWR 1.3" and c.power_words({"watts": 100}) == "100 W" and c.power_words({}) == ""
assert c.supply_words({"volts": 12.66, "percent": 64, "charging": True}) == "12.7 V, 64 %, charging" and c.supply_words({"percent": 400}) == ""
assert c.mode_for("fm", ["LSB", "FMN"]) == "FMN" and c.mode_for("wbfm", ["FM", "WFM"]) == "WFM" and c.mode_for("usb", ["FM"]) is None and c.mode_for(None, ["FM"]) is None
assert c.heard_words({"from": "VE3ABC", "text": "CQ", "certain": "no"}) == ("VE3ABC", "Not certain. CQ")
assert c.sends_elsewhere({"hz": 146_940_000, "sends_on": 146_340_000}) == "Sends on 146.3400 MHz" and not c.sends_elsewhere({"hz": 146_940_000, "sends_on": None})
assert not c.sends_elsewhere({"hz": 146_520_000, "sends_on": 146_520_000}) and not c.sends_elsewhere({})
assert c.heard_words({"text": "Hello"}) == ("Unknown", "Hello") and c.heard_words({}) is None and c.heard_words({"from": 5}) is None


class Told:
    """The right time goes to a radio that wants it: only with the switch on and a clock that is right, once an hour, and again after a new start."""
    tell = c.Connected.cx_tell_time

    class Radio:
        status, can, proc = "running", {"takes-time"}, "one"

        def __init__(self):
            self.got = []

        def put(self, m):
            self.got.append(m)

    def __init__(self):
        self.cx_timed, self.surround, self.e, r = {}, {}, {}, self.Radio()
        self.r = r
        self.conn = type("C", (), {"radios": {1: r}, "entry": lambda _s, _k: self.e})()


t = Told()
t.tell()
t.surround["clock_ok"] = True
t.tell()
assert not t.r.got, "nobody switched it on"
t.e["clock"] = True
assert t.tell() and t.tell() and len(t.r.got) == 1 and t.r.got[0]["type"] == "time" and t.r.got[0]["origin"] == c.heard.OURS
t.r.proc = "two"
t.tell()
assert len(t.r.got) == 2
t.cx_timed[1] = ("two", t.cx_timed[1][1] - 3601)
t.surround["clock_ok"] = False
t.tell()
assert len(t.r.got) == 2, "our own clock isn't sure"
t.surround["clock_ok"] = True
t.tell()
assert len(t.r.got) == 3


class Rows:
    """Stream.add without a window."""
    add = c.Stream.add

    def __init__(self):
        self.clock, self.deep, self.pic = Clock(), 200, None
        import threading
        self.rows, self.lo, self.hi, self.lock, self.fresh = [], 0, 0, threading.Lock(), False


def row(hz, peak, n=100, span=100_000):
    b = np.full(n, 20, np.uint8)
    b[int((peak - (hz - span / 2)) / span * n)] = 200
    return {"hz": hz, "span": span, "low": -140, "step": 0.5, "points": base64.b64encode(b.tobytes()).decode()}


def peaks(s):
    """Where in Hz each row has its strongest point."""
    return [round(s.lo + (int(np.argmax(r)) if r.max() > r.min() else -1) * (s.hi - s.lo) / len(r)) for r in s.rows]


s = Rows()
s.add(row(7_100_000, 7_110_000))
assert s.fresh and (s.lo, s.hi) == (7_050_000, 7_150_000) and s.rows[0].max() == -40 and peaks(s) == [7_110_000]
s.add(row(7_120_000, 7_110_000))        # the radio's middle moved up: the signal stays where it was, in the old row too
assert (s.lo, s.hi) == (7_070_000, 7_170_000) and peaks(s) == [7_110_000, 7_110_000], peaks(s)
s.add(row(7_090_000, 7_110_000))        # and down
assert peaks(s) == [7_110_000] * 3
s.add(row(14_100_000, 14_110_000))      # somewhere else altogether
assert peaks(s) == [14_110_000]
s.add(row(14_100_000, 14_110_000, span=50_000))
assert len(s.rows) == 1 and s.hi - s.lo == 50_000
for bad in ({**row(1e6, 1e6), "span": 0}, {**row(1e6, 1e6), "points": ""}, {**row(1e6, 1e6), "low": None}):
    s.add(bad)
assert len(s.rows) == 1
for _ in range(300):
    s.add(row(14_100_000, 14_110_000, span=50_000))
assert len(s.rows) in (300, 301), len(s.rows)
for _ in range(300):
    s.add(row(14_100_000, 14_110_000, span=50_000))
assert len(s.rows) == c.FAST + 10


class Falls(c.Falls):
    """The picture of the past without a window."""
    def __init__(self):
        self.luts, self.range_now, self.pic, self.deep = {}, None, None, 200


def seen(parts):
    """{number of a row: its line in the pictures}; the one under a seam must be the same in both."""
    res = {}
    for p in parts:
        for m in range(p.first, p.last + 1):
            line = p.img[p.k * cm_radio.PART + cm_radio.PART - 1 - m].tobytes()
            assert res.setdefault(m, line) == line, m
    return res


f, rng = Falls(), np.random.default_rng(1)
many = [rng.normal(-100, 3, 300) for _ in range(500)]
kept = None
for n in (1, 2, 7, 60, 63, 64, 65, 66, 130, 131, 190, 206, 207, 300, 301, 302, 420):      # new rows one by one and many at once: always the same as made at once
    parts = f.past(many[max(0, n - 210):n], n, -105, -70)
    now, fresh = seen(parts), seen(Falls().past(many[max(0, n - 210):n], n, -105, -70))
    assert set(fresh) == set(range(max(1, n - 205), n + 1)) and all(now[m] == fresh[m] for m in fresh), n
    if n == 302:
        assert parts[:-1] == kept[:-1] and parts[0] is kept[0], "only the newest picture changes with a row"
    kept = parts
other = [*many[:200], *(x + 20 for x in many[200:420])]
assert seen(f.past(other[210:], 420, -105, -70))[420] == seen(Falls().past(other[210:], 420, -105, -70))[420] != now[420], "other rows under the same numbers are painted anew"
assert f.past(many[:50], 50, -90, -70)[0].img.any() and f.pic[0][0] == -90, "another scale paints it anew"

img = cm_radio.curve(np.array([80.0] * 50 + [10.0] + [80.0] * 49), 300, 100, 3, (0, 0, 1))
a = img >> 24
assert a.shape == (100, 300) and (a[90] == 40).all() and not a[:8].any() and (a[80, :140] == 255).all() and a[9:80, 145:158].max(1).min() == 255, "the curve: a line, tint below, nothing above"
assert cm_radio.curve(np.zeros(20), 40, 30, 3, (1, 0, 0)).any() and cm_radio.curve(np.full(20, 30.0), 40, 30, 3, (1, 0, 0)).any(), "at the very top and bottom too"
for state, saver, battery, how in (({}, False, True, "smooth"), ({}, False, False, "fine"), ({}, True, False, "calm"), ({"waterfall": "fine"}, False, True, "fine"),
                                   ({"waterfall": "calm"}, False, False, "calm"), ({"waterfall": "fine"}, True, True, "calm"), ({"waterfall": "?"}, False, True, "smooth"), ({"waterfall": "auto"}, False, False, "fine")):
    app = type("App", (), {"state": state, "saver": saver, "on_battery": battery})()
    assert c.Connected.cx_water(app) == how, (state, saver, battery)
print("connector page tests: all passed")
