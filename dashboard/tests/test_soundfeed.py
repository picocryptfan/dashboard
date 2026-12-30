"""Ships and APRS from a connected radio's flat sound (soundfeed.py): who may do it, what is started and ended, and made-up ships through the real decoder."""
import base64
import os
import shutil
import socket
import sys
import tempfile
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]
os.environ.setdefault("TD_TOUR", tempfile.gettempdir())
import numpy as np  # noqa: E402

import radios  # noqa: E402
import run_tests  # noqa: E402
import soundfeed  # noqa: E402

RADIO = types.SimpleNamespace(status="running", about={"name": "Made-up"})


# ------------------------------------------------------------------ a ship's signal, as an FM detector gives it
def bits(*fields):
    return [(v >> (n - 1 - i)) & 1 for v, n in fields for i in range(n)]


def position(mmsi, lat, lon):
    return bits((1, 6), (0, 2), (mmsi, 30), (0, 4), (128, 8), (123, 10), (1, 1), (int(lon * 600000) & 0xFFFFFFF, 28), (int(lat * 600000) & 0x7FFFFFF, 27), (450, 12), (45, 9), (30, 6), (0, 25))


def burst(message, fs):
    """GMSK, 9600 a second: lowest bit of each byte first, checksum, stuffed ones, flags, and a change of tone for every 0."""
    line, crc = [b for i in range(0, len(message), 8) for b in message[i:i + 8][::-1]], 0xFFFF
    for b in line:
        crc = crc >> 1 ^ (0x8408 if (crc ^ b) & 1 else 0)
    line += [((crc ^ 0xFFFF) >> i) & 1 for i in range(16)]
    stuffed, ones = [], 0
    for b in line:
        stuffed.append(b)
        ones = ones + 1 if b else 0
        if ones == 5:
            stuffed.append(0)
            ones = 0
    flag, level, tones = [0, 1, 1, 1, 1, 1, 1, 0], 1, []
    for b in [0, 1] * 12 + flag + stuffed + flag + [0] * 8:
        level = level if b else -level
        tones.append(level)
    per = fs / 9600
    x = np.asarray(tones, float)[(np.arange(int(len(tones) * per)) / per).astype(int)]
    t = np.arange(-int(2 * per), int(2 * per) + 1) / per
    g = np.exp(-(t ** 2) / (2 * (np.sqrt(np.log(2)) / (2 * np.pi * 0.4)) ** 2))
    return np.convolve(x, g / g.sum(), "same")


def sea(fs, ships=6):
    r, parts = np.random.default_rng(3), []
    for i in range(ships):
        parts += [np.zeros(int(fs * 0.08)), burst(position(316000100 + i, 43.6 + i / 1000, -79.3), fs)]
    x = np.concatenate([*parts, np.zeros(fs)]) * 0.35
    return (np.clip(x + r.normal(0, 0.05, len(x)), -1, 1) * 30000).astype("<i2").tobytes()


def messages(data, rate, flat=True, size=9600):
    return [{"rate": rate, "flat": flat, "data": base64.b64encode(data[i:i + size]).decode()} for i in range(0, len(data), size)]


def test_ships():
    if soundfeed.missing("ships"):
        print("  the ship decoder isn't installed here: not tried")
        return
    for rate in (48000, 96000):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind(("127.0.0.1", 0))
            s.settimeout(8)
            feed = soundfeed.SoundFeed(lambda r, port=s.getsockname()[1]: soundfeed.flat_command("ships", r, (port,)), RADIO, flat=True)
            for m in messages(sea(rate), rate):
                feed.put(m)
            until = time.monotonic() + 5
            while (feed.parts or feed.proc is None) and time.monotonic() < until:
                time.sleep(0.05)
            time.sleep(0.3)
            feed.end()                      # it works in long blocks: the last one comes out when the sound is over
            got = []
            try:
                while len(got) < 6:
                    got += [x for x in s.recv(4000).decode().split("\r\n") if x.startswith("!AIVDM")]
            except TimeoutError:
                pass
        assert len(got) == 6 and all(",A," in x for x in got), (rate, got)


def test_nothing_leaves():
    """The ship decoder shares what it hears with a website unless it is told not to. Wherever it is started, it is told."""
    assert " -X off " in soundfeed.flat_command("ships", 48000)[2]
    mode = os.path.join(ROOT, "bin", "sdr-mode")
    mode = mode if os.path.exists(mode) else os.path.expanduser("~/.local/bin/sdr-mode")
    if os.path.exists(mode):
        with open(mode, encoding="utf8") as f:
            starts = [x for x in f if "$AISC" in x and "10110" in x]
        assert starts and all(" -X off " in x for x in starts), starts
        with open(mode, encoding="utf8") as f:
            planes = [x for x in f if "readsb" in x and "--net" in x]
        assert planes and all("--net-bind-address=127.0.0.1" in x for x in planes), "others on the same network could read along"


def test_only_flat():
    """Ordinary sound never gets to the ship decoder: it would hear nothing and nobody would know why."""
    feed = soundfeed.SoundFeed(lambda _r: ["cat"], RADIO, flat=True)
    feed.put({"rate": 48000, "data": "AAAAAAAAAAA="})
    feed.put({"rate": 48000, "flat": False, "data": "AAAAAAAAAAA="})
    feed.put({"rate": 8000, "flat": True, "data": "AAAAAAAAAAA="})
    assert not feed.parts and feed.proc is None
    feed.end()


def test_ends():
    """What was started ends with the feed, also when it doesn't want to."""
    feed = soundfeed.SoundFeed(lambda _r: ["cat"], RADIO)
    feed.put({"rate": 48000, "data": "AAAAAAAAAAA="})
    until = time.monotonic() + 5
    while feed.proc is None and time.monotonic() < until:
        time.sleep(0.02)
    p = feed.proc
    feed.end()
    assert p.wait(5) == 0 and feed.over()
    gone = soundfeed.SoundFeed(lambda _r: ["/nonexistent"], RADIO)
    gone.put({"rate": 48000, "data": "AAAAAAAAAAA="})
    until = time.monotonic() + 5
    while not gone.over() and time.monotonic() < until:
        time.sleep(0.02)
    assert gone.over() and soundfeed.SoundFeed(lambda _r: ["cat"], types.SimpleNamespace(status="ended", about={})).over()


def test_a_program_that_crashes():
    """It is over, and known to be the program's fault; switched off by a person or by the radio it isn't."""
    for command, broke in ((["true"], True), (["sh", "-c", "kill -ABRT $$"], True), (["cat"], False)):
        feed = soundfeed.SoundFeed(lambda _r, c=command: c, RADIO, flat=True)
        until = time.monotonic() + 4
        while not feed.done and time.monotonic() < until and (broke or time.monotonic() < until - 3):
            feed.put({"rate": 48000, "flat": True, "data": base64.b64encode(bytes(9600)).decode()})
            time.sleep(0.02)
        assert (feed.done, feed.broke, feed.over()) == (broke, broke, broke), command
        feed.end()
        time.sleep(0.1)
        assert feed.broke == broke, command


def test_who():
    radios.connected.update(cx1="Flat One", cx2="Plain")
    radios.flat.add("cx1")
    try:
        there = {"cx1": [(100, 200)], "cx2": [(100, 200)]}
        assert radios.pick("follow", "auto", there, job="ships") == ("cx1", None) and radios.pick("follow", "cx1", there, job="aprs") == ("cx1", None)
        assert radios.pick("follow", "auto", {"rtlsdr": [(24, 1766)], **there}, job="ships")[0] == "rtlsdr", "a receiver hears both channels: it comes first"
        no, why = radios.pick("follow", "cx1", there, job="aircraft")
        assert no is None and "ships and APRS" in why
        assert ("cx1", "Flat One") in radios.options("follow") and "cx2" not in dict(radios.options("follow"))
        assert radios.pick("follow", "auto", {"cx1": [(1, 30)]}, job="ships")[0] is None               # a shortwave radio
    finally:
        radios.connected.clear()
        radios.flat.clear()


def test_page():
    """The key starts it, another job or Stop ends it, and the radio is told both times."""
    import page_sdr
    P, told = next(c for c in vars(page_sdr).values() if isinstance(c, type) and "flat_begin" in vars(c)), []
    radio = types.SimpleNamespace(status="running", about={"name": "Made-up"}, want=lambda who, what: told.append((who, what)))
    app = types.SimpleNamespace(cx_radio=lambda _d: radio, cx_tune=lambda *a: told.append(a), set_layer=lambda *a: told.append(a), refresh_sdr_page=lambda: None, toast=told.append, flat_feed=None, flat_job=None)
    old, soundfeed.missing = soundfeed.missing, lambda _j: None
    try:
        P.flat_begin(app, "ships", "cx1")
        assert told == [("cx1", 161_975_000, "fm"), ("flat", [{"stream": "sound", "flat": True}]), ("ships", True)] and app.flat_feed.flat and app.flat_job == "ships"
        feed = app.flat_feed
        P.flat_end(app)
        assert told[-1] == ("flat", []) and feed.over() and app.flat_feed is None
        soundfeed.missing = lambda _j: "sox"
        P.flat_begin(app, "ships", "cx1")
        assert "sox isn't installed" in told[-1] and app.flat_feed is None
    finally:
        soundfeed.missing = old


if __name__ == "__main__":
    shutil.which("sox") or print("  no sox here")
    run_tests.run_all(globals(), "sound of radios")
