"""The Malachite as a connector, with the pretend radio of test_malachite.py: what Dashboard sees, hears and is told."""
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_malachite import FM_AT, RATE, TMP, TOP, Radio  # noqa: E402  (it sets up the pretend radio, and has to come first)

import numpy as np  # noqa: E402

import connectors  # noqa: E402
from run_tests import run_all  # noqa: E402

connectors.KEEP = f"{TMP}/keep"


class Bench:
    def __init__(self, **settings):
        self.said = []
        found = next(c for c in connectors.find([os.path.join(TOP, "own-connectors")]) if c.key == "malachite")
        assert not found.wrong, found.wrong
        self.r = connectors.Radio(found, settings, lambda what, _r, m: self.said.append((what, m)))
        self.r.start()

    def wait(self, ok, what, limit=12):
        end = time.time() + limit
        while time.time() < end:
            for kind, m in list(self.said):
                if ok(kind, m):
                    return m
            time.sleep(0.03)
        raise AssertionError(f"{what}: {[(k, str(m)[:70]) for k, m in self.said[-3:]]} {list(self.r.notes)[-6:]}")

    def tune(self, *a):
        got = []
        self.r.tune(*a, then=lambda ok, why: got.append((ok, why)))
        end = time.time() + 6
        while not got and time.time() < end:
            time.sleep(0.02)
        return got[0]


def test_tuning_seeing_and_hearing():
    radio, b = Radio(), Bench()
    try:
        about = b.wait(lambda k, m: k == "radio" and m.get("name"), "the radio")
        assert set(b.r.can) == {"tune", "spectrum", "sound", "iq"} and not about["sends"] and "FM" in about["modes"], about
        assert b.wait(lambda k, m: k == "state" and m.get("hz"), "where it is")["hz"] == 7_100_000
        ok, why = b.tune(FM_AT - 20_000, "FM")
        assert ok and radio.hz == FM_AT - 20_000, why
        start, rows = time.time(), []
        b.r.want("page", [{"stream": "spectrum", "points": 500, "per_second": 10}])
        while len(rows) < 8 and time.time() < start + 8:         # with other tests beside it the made-up radio is slower: none may be missing, and they never come faster than asked for
            time.sleep(0.05)
            rows = [m for k, m in list(b.said) if k == "spectrum"]
        took = time.time() - start
        assert 8 <= len(rows) <= 3 + took * 12 and [m["n"] for m in rows] == list(range(len(rows))), ([m["n"] for m in rows], took)
        m = rows[-1]
        p = np.frombuffer(m["points"] if isinstance(m["points"], bytes) else __import__("base64").b64decode(m["points"]), np.uint8) * m["step"] + m["low"]
        top = m["hz"] + (np.argmax(p) / len(p) - 0.5) * m["span"]
        assert m["span"] == RATE and len(p) == 512 and abs(top - FM_AT) < 6000, (top - FM_AT, len(p))
        assert p.max() - np.median(p) > 20 and p[len(p) // 2] < p.max() - 15, "the false signal in the middle is still there"
        b.r.want("page", ["sound"])
        ok, why = b.tune(FM_AT)
        assert ok, why
        time.sleep(1.5)
        heard = [m for k, m in list(b.said) if k == "sound"][-5:]
        x = np.concatenate([np.frombuffer(m["data"] if isinstance(m["data"], bytes) else __import__("base64").b64decode(m["data"]), "<i2") for m in heard]).astype(float)
        f = np.abs(np.fft.rfft(x * np.hanning(len(x))))
        assert heard[0]["rate"] == 24000 and abs(np.argmax(f) * 24000 / len(x) - 1000) < 15, "the tone of 1 kHz isn't heard"
        n = sum(k == "spectrum" for k, _ in b.said)
        time.sleep(0.6)
        assert sum(k == "spectrum" for k, _ in b.said) <= n, "it goes on sending a picture nobody wants"
    finally:
        b.r.end()
        radio.off()


def test_refusals_and_the_knob():
    radio, b = Radio(), Bench()
    try:
        b.wait(lambda k, m: k == "state" and m.get("hz"), "where it is")
        ok, why = b.tune(390_000_000)
        assert not ok and "doesn't receive 390.000 MHz" in why and radio.hz == 7_100_000, why
        ok, why = b.tune(7_200_000, "RTTY")
        assert not ok and "RTTY" in why and radio.hz == 7_100_000
        got = []
        b.r.hold(lambda ok, why: got.append((ok, why)))
        end = time.time() + 3
        while not got and time.time() < end:
            time.sleep(0.02)
        assert got and not got[0][0] and "no transmitter" in got[0][1], got
        radio.hz = 9_410_000                        # somebody turns the knob
        assert b.wait(lambda k, m: k == "state" and m.get("hz") == 9_410_000, "the knob", 4)["moved_by"] == "radio"
        b.r.stop()
        time.sleep(0.5)
        assert b.r.status == "running"
    finally:
        b.r.end()
        radio.off()


def test_unplugged_and_back():
    os.environ.pop("TD_MALACHITE", None)
    with open(f"{TMP}/radio.json", "w") as f:
        f.write("null")
    os.environ["TD_MALACHITE"] = f"{TMP}/radio.json"
    b = Bench()
    try:
        assert "plugged in" in b.wait(lambda k, m: k == "radio" and not m.get("name"), "no radio")["why"]
        radio = Radio()                             # plugged in now
        b.wait(lambda k, m: k == "radio" and m.get("name"), "a radio that was plugged in later")
        b.r.want("page", ["spectrum"])
        b.wait(lambda k, m: k == "spectrum", "its picture")
        with open(f"{TMP}/radio.json", "w") as f:
            f.write("null")
        radio.off()
        del b.said[:]
        b.wait(lambda k, m: k == "radio" and not m.get("name"), "that it is gone", 15)
        assert b.r.status == "running"
    finally:
        b.r.end()


if __name__ == "__main__" and not shutil.which("rigctld"):
    print("not tried: Hamlib isn't installed")
    sys.exit(0)
if __name__ == "__main__":
    run_all({k: v for k, v in globals().items() if len(sys.argv) < 2 or sys.argv[1] in k or not k.startswith("test_")}, "Malachite connector")
