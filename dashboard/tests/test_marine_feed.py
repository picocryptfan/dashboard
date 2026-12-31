"""The marine forecast with the sound of a connected radio: finds the clearest channel, records, marks what was lost, stops when somebody uses the radio, and puts
it back. With a made-up radio; a stand-in writes the words. Run: python3 tests/test_marine_feed.py"""
import base64
import glob
import json
import os
import sys
import tempfile
import threading
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import marine_feed as mf  # noqa: E402
import marine_listen as ml  # noqa: E402
from run_tests import run_all  # noqa: E402

RATE, FAST = 12000, 12              # the radio's rate; it plays this many times faster than a real one
rng = np.random.default_rng(3)
mf.SETTLE_S, mf.TRY_S, mf.TUNE_S = 0.5, 4, 1
ml.print = lambda *a, **k: None


def noise(seconds):
    x = rng.normal(0, 1, int(seconds * RATE))
    return 0.05 * np.convolve(x, np.ones(4) / 2, "same")            # as a radio gives it: high tones turned down, and not flat


def voice(seconds, clear):
    t = np.arange(int(seconds * RATE)) / RATE
    return clear * 0.3 * np.sin(2 * np.pi * 440 * t) * np.sin(2 * np.pi * 1.7 * t) ** 4 * (t % 5 < 4.5) + noise(seconds)


SOUNDS = {"noise": noise(30), "tone": 0.3 * np.sin(2 * np.pi * 800 * np.arange(30 * RATE) / RATE) + noise(30), "shut": np.zeros(30 * RATE), "weak": voice(30, 0.35),
          "good": voice(30, 1)}


class Radio:
    """What Listener uses of connectors.Radio."""
    def __init__(self, air, refuses=()):
        self.air, self.refuses, self.status, self.about, self.can = air, refuses, "running", {"name": "Made-up", "modes": ["FM"]}, frozenset({"tune", "sound"})
        self.state, self.sending, self.wants, self.tuned, self.lose, self.feed = {"hz": 146_520_000, "mode": "USB"}, False, [], [], False, None
        threading.Thread(target=self.play, daemon=True).start()

    def want(self, who, streams):
        self.wants = streams

    def tune(self, hz, mode, then=None):
        self.tuned.append((hz, mode))
        ok = hz not in [round(ml.ALL[c] * 1e6) for c in self.refuses]
        if ok:
            self.state = {"hz": hz, "mode": mode}
        if then:
            then(ok, "" if ok else "It can't go there.")

    def play(self):
        i, n = 0, RATE // 10
        while True:
            time.sleep(0.1 / FAST)
            if not self.wants or not self.feed or self.sending:
                continue
            x = SOUNDS[next((s for c, s in self.air.items() if abs(ml.ALL[c] * 1e6 - self.state["hz"]) < 100), "noise")]
            i = (i + n) % len(x)
            lost, self.lose = self.lose, False
            self.feed.put({"rate": RATE, "lost": 3 if lost else 0, "data": base64.b64encode((np.clip(x[i:i + n], -1, 1) * 32767).astype("<i2").tobytes()).decode()})


def go(air, minutes=1.5 / 60, during=None, **k):
    """(the radio, its folder, what the broadcast's file says or None, the last status)"""
    r, folder, wrote = Radio(air, **k), tempfile.mkdtemp(), []
    f = r.feed = mf.Listener(r, "FM", minutes, folder, list(air), wrote.append)
    f.start()
    if during:
        end = time.time() + 20
        while not glob.glob(f"{folder}/2*.raw") and time.time() < end:
            time.sleep(0.02)
        time.sleep(0.3)
        during(r, f)
    f.thread.join(30)
    assert f.over(), "it doesn't end"
    assert r.wants == [], "the sound is still asked for"
    files = glob.glob(f"{folder}/2*.json")
    assert len(files) == len(wrote)
    return r, folder, json.load(open(files[0])) if files else None, json.load(open(f"{folder}/status.json"))


def length(folder):
    return os.path.getsize(glob.glob(f"{folder}/2*.raw")[0]) / 2 / ml.RATE


def test_what_is_a_voice():
    got = {k: ml.speaking(mf.Resample(RATE)(x[:5 * RATE].astype(np.float32))) for k, x in SOUNDS.items()}
    assert got["shut"] == 0 and got["noise"] < 1.3 and got["tone"] < 1.3 and ml.SPEAKS < got["weak"] < got["good"], got


def test_resampled_without_a_seam():
    for rate in (8000, 11025, 12000, 16000, 24000, 44100, 48000, 96000):
        t = np.arange(rate * 2) / rate
        x, fit = np.sin(2 * np.pi * 500 * t).astype(np.float32), mf.Resample(rate)
        y = np.concatenate([fit(x[i:i + rate // 10]) for i in range(0, len(x), rate // 10)])
        assert 1.8 * ml.RATE < len(y) <= 2 * ml.RATE, (rate, len(y))
        best = max(abs(np.vdot(y[2000:-2000], np.exp(2j * np.pi * 500 * np.arange(len(y))[2000:-2000] / ml.RATE))) * 2 / len(y[2000:-2000]) for _ in (0,))
        assert abs(best - 1) < 0.01, (rate, best)           # one clean tone all the way: a seam would take from it


def test_the_clearest_channel_and_back_again():
    r, folder, info, status = go({"21B": "noise", "23B": "weak", "25B": "good", "28B": "tone", "83B": "shut"})
    assert info["channel"] == "25B" and info["filtered"] is True and info["mhz"] == ml.ALL["25B"]
    assert r.tuned[-1] == (146_520_000, "USB") and r.state["hz"] == 146_520_000, r.tuned
    assert status["state"] == "writing" and length(folder) > 5
    assert not glob.glob(f"{folder}/*.holes")


def test_nobody_there():
    r, _f, info, status = go({"21B": "noise", "28B": "tone", "83B": "shut"})
    assert info is None and status["state"] == "nothing" and "No marine broadcast" in status["text"] and r.state["hz"] == 146_520_000
    r, _f, info, status = go({"21B": "good"}, refuses=("21B",))
    assert info is None and status["text"] == "It can't go there." and r.state["hz"] == 146_520_000


def test_back_although_the_last_channel_was_refused():
    r, _f, _info, _status = go({"21B": "noise", "23B": "good"}, refuses=("23B",))
    assert r.tuned[-1] == (146_520_000, "USB") and r.state["hz"] == 146_520_000, r.tuned


def test_lost_sound_is_marked():
    def lose(r, _f):
        r.lose = True
    _r, folder, _i, _s = go({"25B": "good"}, during=lose)
    found = ml.holes(glob.glob(f"{folder}/2*.json")[0][:-5])
    assert len(found) == 1 and 0 < found[0] < length(folder), found


def test_somebody_uses_the_radio():
    r, _f, info, status = go({"25B": "good"}, minutes=5, during=lambda r, _f: r.tune(7_074_000, "USB"))
    assert info and "tuned to something else" in status["text"] and r.state["hz"] == 7_074_000        # and it stays there

    def send(r, _f):
        r.sending = True
        time.sleep(0.5)
        r.sending = False
        time.sleep(0.3)
    r, folder, info, status = go({"25B": "good"}, minutes=2 / 60, during=send)
    assert info and "ends here" not in status["text"], status


def test_stop_and_a_radio_that_goes():
    r, folder, info, status = go({"25B": "good"}, minutes=5, during=lambda _r, f: f.stop())
    assert info and status["text"] == "Writing down what was said" and r.state["hz"] == 146_520_000

    def leave(r, _f):
        r.status = "waiting"
    r, _f, info, status = go({"25B": "good"}, minutes=5, during=leave)
    assert info and "The radio is gone" in status["text"] and r.tuned[-1][0] == round(ml.ALL["25B"] * 1e6)


def test_words_over_a_hole_dont_count():
    folder = tempfile.mkdtemp()
    base, raw = ml.begin("25B", None, folder, filtered=True)
    x = np.concatenate([mf.Resample(RATE)(SOUNDS["good"].astype(np.float32))] * 2)
    raw.write((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
    raw.close()
    ml.hole(base, 14.0)
    said = []

    class Writer:
        def write(self, _x, model="base"):
            said.append(model)
            return "Lake Erie. Wind south 10 knots." if len(said) != 2 else "Seas 1 metre.", True
    was, ml.Writer = ml.Writer, Writer
    try:
        ml.write(base)
    finally:
        ml.Writer = was
    info = json.load(open(base + ".json"))
    torn = [p for p in info["pieces"] if p.get("torn")]
    assert len(torn) == 1 and torn[0]["start"] <= 14 <= torn[0]["end"] and torn[0]["text"] and not torn[0]["ok"], info["pieces"]
    assert info["sound"] and info["done"]


if __name__ == "__main__":
    run_all(globals(), "marine forecast from a connected radio")
