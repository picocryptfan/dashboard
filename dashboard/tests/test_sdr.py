"""Checks of the SDR code: filters, demodulators, scanner, recorder, and transmitting into a pretend HackRF.
Nothing here can reach real radio hardware or make a sound. Run: python3 tests/test_sdr.py"""
import json
import os
import signal as sig
import subprocess
import sys
import tempfile
import threading
import time

import numpy as np

os.environ.setdefault("TD_TOUR", tempfile.mkdtemp())
TOP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, TOP)
import portapack  # noqa: E402
import sdr_banks  # noqa: E402
import sdr_dsp    # noqa: E402
import sdr_jobs   # noqa: E402
import sdr_scan   # noqa: E402
import apart      # noqa: E402
import sdrtx      # noqa: E402
from run_tests import run_all  # noqa: E402

# A pretend hackrf_transfer: takes samples at the real speed, notes how many, and how it ended.
FAKE = tempfile.mkdtemp()
with open(f"{FAKE}/hackrf_transfer", "w") as f:
    f.write(f"""#!{sys.executable}
import os, signal, sys, time
d = {FAKE!r}
n, t0, end = 0, time.time(), "eof"
def note():
    open(d + "/log", "a").write(f"{{n}} {{end}}\\n")
def stop(*a):
    global end
    end = "stopped"
    note()
    os._exit(0)
signal.signal(signal.SIGTERM, signal.SIG_IGN if os.path.exists(d + "/stubborn") else stop)
if os.path.exists(d + "/broken"):
    print("hackrf_open() failed: HackRF not found (-5)", file=sys.stderr)
    sys.exit(1)
open(d + "/on", "w").close()
while True:
    b = os.read(0, 262144)
    if not b:
        while os.path.exists(d + "/stubborn"):
            time.sleep(0.05)
        break
    n += len(b)
    time.sleep(max(0, n / 2 / 2400000 - (time.time() - t0) - 0.1))
note()
""")
with open(f"{FAKE}/hackrf_spiflash", "w") as f:
    f.write(f"#!/bin/sh\nsleep 0.3\necho reset >> {FAKE}/log\n")
for n in os.listdir(FAKE):
    os.chmod(f"{FAKE}/{n}", 0o755)
os.environ["PATH"] = FAKE + ":/usr/bin:/bin"
subprocess.run(["sh", "-c", f'[ "$(command -v hackrf_transfer)" = {FAKE}/hackrf_transfer ]'], check=True)


def tx_log():
    try:
        with open(f"{FAKE}/log") as f:
            return f.read().split("\n")[:-1]
    except OSError:
        return []


def clear_log():
    for n in ("log", "on", "stubborn", "broken"):
        if os.path.exists(f"{FAKE}/{n}"):
            os.remove(f"{FAKE}/{n}")


def on_air(folder=FAKE):
    """Wait until the pretend transmitter is really on (it takes a while to start on a busy computer)."""
    end = time.monotonic() + 30
    while not os.path.exists(f"{folder}/on") and time.monotonic() < end:
        time.sleep(0.02)
    assert os.path.exists(f"{folder}/on"), "it never transmitted"


def stop_soon(tx, seconds):
    """Stop it that long after it is on the air. Returns a list with the time it was told to."""
    told = []

    def wait():
        on_air()
        time.sleep(seconds)
        told.append(time.monotonic())
        tx.stop()
    threading.Thread(target=wait).start()
    return told


# ------------------------------------------------------------------ transmit
def test_tx_all():
    """One after the other: there is one transmitter."""
    # a tone of the right length
    clear_log()
    ok, msg = sdrtx.send_tone(sdrtx.Transmission(146.52e6), 1.0)
    assert ok and tx_log() == [f"{2 * sdrtx.FS} eof"], (msg, tx_log())
    # stopped in the middle
    clear_log()
    tx = sdrtx.Transmission(146.52e6)
    told = stop_soon(tx, 0.4)
    ok, msg = sdrtx.send_tone(tx, 60)
    assert ok and "stopped" in msg and time.monotonic() - told[0] < 1.5, (msg, time.monotonic() - told[0])
    assert tx_log()[0].endswith("stopped"), tx_log()
    # stopped before it began
    clear_log()
    tx = sdrtx.Transmission(146.52e6)
    tx.stop()
    try:
        sdrtx.send_tone(tx, 1)
        raise AssertionError("it transmitted")
    except sdrtx.TxRefused:
        pass
    assert not tx_log()
    # it won't listen: killed, and the HackRF restarted so it can't stay on the air
    # (several times: two threads end it, and the one that comes second must wait for the restart too)
    for _ in range(4):
        clear_log()
        open(f"{FAKE}/stubborn", "w").close()
        tx = sdrtx.Transmission(146.52e6)
        told = stop_soon(tx, 0.2)
        sdrtx.send_tone(tx, 60)
        assert tx_log() == ["reset"] and time.monotonic() - told[0] < 4, (tx_log(), time.monotonic() - told[0])
    # two at once
    clear_log()
    a = sdrtx.Transmission(146.52e6)
    t = threading.Thread(target=sdrtx.send_tone, args=(a, 60))
    t.start()
    time.sleep(0.3)
    try:
        sdrtx.send_tone(sdrtx.Transmission(446e6), 1)
        raise AssertionError("two transmissions at once")
    except sdrtx.TxRefused:
        pass
    a.stop().join()
    t.join(3)
    assert not t.is_alive() and not sdrtx.Transmission.busy.locked()
    # no HackRF: says why
    clear_log()
    open(f"{FAKE}/broken", "w").close()
    ok, msg = sdrtx.send_cw(sdrtx.Transmission(7.03e6), "VE3XX", "TEST")
    assert not ok and "not found" in msg, msg
    clear_log()
    # CW of the right length: PARIS + space is 50 units, less the pause this keyer leaves out
    ok, msg = sdrtx.send_cw(sdrtx.Transmission(7.03e6), "E", "E", wpm=60)     # E, one dot: 1 + 1 + 2 + 4 units of 20 ms
    assert ok and tx_log() == [f"{2 * int(8 * 0.02 * sdrtx.FS)} eof"], (msg, tx_log())


def test_tx_ends_with_the_dashboard():
    code = (f"import sys; sys.path.insert(0, {TOP!r}); import sdrtx;"
            "sdrtx.send_tone(sdrtx.Transmission(146.52e6), 60)")
    mine = tempfile.mkdtemp()
    with open(f"{FAKE}/hackrf_transfer") as f:
        prog = f.read().replace(FAKE, mine)
    with open(f"{mine}/hackrf_transfer", "w") as f:
        f.write(prog)
    os.chmod(f"{mine}/hackrf_transfer", 0o755)
    p = subprocess.Popen([sys.executable, "-c", code], env=dict(os.environ, PATH=f"{mine}:/usr/bin:/bin"))
    on_air(mine)
    time.sleep(0.5)
    assert not os.path.exists(f"{mine}/log")
    if apart.can():                     # the system may end everything in one group at once: then this one has to see its input end, and switch off
        groups = [open(f"/proc/{n}/cgroup").read() for n in (p.pid, subprocess.run(["pgrep", "-f", f"{mine}/hackrf_transfer"], capture_output=True, text=True).stdout.split()[0])]
        assert groups[0] != groups[1], groups
    p.send_signal(sig.SIGKILL)
    p.wait()
    end = time.monotonic() + 3
    while not os.path.exists(f"{mine}/log") and time.monotonic() < end:
        time.sleep(0.05)
    assert os.path.exists(f"{mine}/log"), "still on the air after the dashboard died"


def test_modulator_has_no_seams():
    t = np.arange(sdrtx.AUDIO_FS) / sdrtx.AUDIO_FS
    a = 0.3 * np.sin(2 * np.pi * 1000 * t)
    whole = sdrtx.FmModulator(5000, voice=True)(a)
    m = sdrtx.FmModulator(5000, voice=True)
    parts = np.concatenate([m(a[i:i + 2400]) for i in range(0, len(a), 2400)])
    assert np.max(np.abs(whole - parts)) < 1e-6
    # received again: a clean 1 kHz tone with the deviation that belongs to 0.3
    x = np.diff(np.unwrap(np.angle(parts[::10]))) * sdrtx.FS / 10 / 2 / np.pi
    x = x[len(x) // 4:]
    s = np.abs(np.fft.rfft(x * np.hanning(len(x)))) / len(x) * 4
    f = np.fft.rfftfreq(len(x), 10 / sdrtx.FS)
    k = int(np.argmax(s))
    assert abs(f[k] - 1000) < 5 and 1300 < s[k] < 1700, (f[k], s[k])
    assert np.max(s[np.abs(f - 1000) > 50]) < s[k] / 100, "extra tones"
    loud = np.random.default_rng(1).normal(0, 3, 48000)
    y = sdrtx.FmModulator(5000, voice=True)(loud)
    dev = np.abs(np.diff(np.unwrap(np.angle(y)))) * sdrtx.FS / 2 / np.pi
    assert np.max(dev) < 7500, np.max(dev)


def test_aprs_packet_reads_back():
    import aprs
    frame = sdrtx.ax25_frame("VE3XX-9", sdrtx.aprs_position(43.64, -79.38, comment="hi"))
    d = aprs.parse(aprs.ax25_to_tnc2(frame[:-2]))
    assert d["call"] == "VE3XX-9" and abs(d["lat"] - 43.64) < 1e-3 and abs(d["lon"] + 79.38) < 1e-3, d


# ------------------------------------------------------------------ audio filters
def test_filter_blocks_join_up():
    rate = 24000
    x = (0.2 * np.sin(2 * np.pi * 440 * np.arange(rate * 2) / rate)).astype(np.float32)
    for block in (480, 256, 600, 97, 1000):
        ch = sdr_dsp.AudioChain(rate, {"dc": False, "notch": True, "notch_auto": True})
        ch._auto_notch = lambda: None
        y = np.concatenate([ch.process(x[i:i + block]) for i in range(0, len(x), block)])
        assert len(y) == len(x)
        delay = 2 * ch.hop
        assert np.max(np.abs(y[delay + ch.hop:] - x[ch.hop:-delay])) < 1e-4, f"blocks of {block} don't join up"


def test_noise_reduction_helps():
    rate, rng = 24000, np.random.default_rng(2)
    n = rng.normal(0, 0.05, rate * 4).astype(np.float32)
    ch = sdr_dsp.AudioChain(rate, {"nr": True, "nr_amount": 1.0})
    y = np.concatenate([ch.process(n[i:i + 480]) for i in range(0, len(n), 480)])
    assert np.std(y[-rate:]) < 0.5 * np.std(n), np.std(y[-rate:])


def test_learned_noise_is_kept():
    rate, rng = 24000, np.random.default_rng(3)
    prof = tempfile.mkdtemp() + "/noise.json"
    cfg = {"nr": True, "nr_learn": 12345}
    ch = sdr_dsp.AudioChain(rate, cfg, prof)
    assert ch.learn_frames
    for _ in range(100):
        ch.process(rng.normal(0, 0.05, 480).astype(np.float32))
    assert ch.noise is not None and os.path.exists(prof)
    again = sdr_dsp.AudioChain(rate, cfg, prof)
    assert not again.learn_frames and np.allclose(again.noise, ch.noise, rtol=1e-3)
    assert sdr_dsp.AudioChain(rate, {"nr": True, "nr_learn": 999}, prof).learn_frames
    assert sdr_dsp.AudioChain(48000, cfg, prof).learn_frames


def test_am_and_ssb_start_at_full_volume():
    rate = 240_000
    t = np.arange(rate // 2) / rate
    tone = np.sin(2 * np.pi * 800 * t)
    for mode, iq in (("am", 1e-3 * (1 + 0.5 * tone)), ("usb", 1e-3 * np.exp(2j * np.pi * 800 * t))):
        d = sdr_dsp.Demod(rate, 0, mode)
        y = [d.process(iq[i:i + 6000].astype(np.complex64)) for i in range(0, len(iq), 6000)]
        early, late = np.std(np.concatenate(y[2:4])), np.std(np.concatenate(y[-2:]))
        assert 0.5 * late < early < 2 * late and late > 0.1, (mode, early, late)


# ------------------------------------------------------------------ recordings
def test_recordings_are_never_overwritten():
    d = tempfile.mkdtemp()
    names = []
    for i in range(3):
        w = sdr_dsp.WavWriter(f"{d}/a.wav", 24000)
        w.write(np.full(2400, i, np.int16))
        w.close()
        names.append(os.path.basename(w.path))
    assert names == ["a.wav", "a-2.wav", "a-3.wav"] and sdr_jobs.wav_seconds(f"{d}/a-3.wav") == 0.1
    b = sdr_banks.Banks(f"{d}/banks.json")
    assert b.export_chirp("Starter", d) != b.export_chirp("Starter", d)


def test_recording_stops_before_the_disk_is_full():
    d = tempfile.mkdtemp()
    saved = sdr_dsp.MIN_FREE
    sdr_dsp.MIN_FREE = 1 << 60
    try:
        w = sdr_dsp.WavWriter(f"{d}/a.wav", 24000)
        w.checked = 0
        w.write(np.zeros(2400, np.int16))
        w.write(np.zeros(2400, np.int16))
        assert w.f is None and sdr_jobs.wav_seconds(w.path) == 0.1
    finally:
        sdr_dsp.MIN_FREE = saved


# ------------------------------------------------------------------ scanner
class FakeRadio:
    """Signals (Hz -> on from, until) in noise, on a clock that runs as fast as we read."""
    rate = 240_000.0

    def __init__(self, signals):
        self.signals, self.n, self.center = signals, 0, 0
        self.rng = np.random.default_rng(4)

    def clock(self):
        return self.n / self.rate

    def tune(self, hz):
        self.center = hz

    def read(self, n):
        t = (self.n + np.arange(n)) / self.rate
        iq = self.rng.normal(0, 0.01, n) + 1j * self.rng.normal(0, 0.01, n)
        for hz, (a, b) in self.signals.items():
            off = hz - self.center
            if abs(off) < self.rate / 2 and a <= self.clock() < b:
                iq += 0.3 * np.exp(2j * np.pi * off * t)
        self.n += n
        return iq.astype(np.complex64)


def scanner(signals, chans, **cfg):
    d = tempfile.mkdtemp()
    with open(f"{d}/ctl.json", "w") as f:
        json.dump({k: v for k, v in cfg.items() if k != "prio"}, f)
    return sdr_scan.Scanner(FakeRadio(signals), chans, cfg, None, f"{d}/st.json", f"{d}/hits.jsonl", f"{d}/ctl.json",
                            f"{d}/audio.json", d)


def run_scan(s, secs):
    hits = []
    while s.src.clock() < secs:
        h = s.step()
        if h:
            hits.append(h)
    return s.hits


def test_scanner_moves_on():
    a, b = 156_800_000, 156_850_000
    s = scanner({a: (0, 99), b: (0, 99)}, [{"hz": a}, {"hz": b}], dwell_s=1.0, hang_s=0.3)
    hits = run_scan(s, 4)
    assert {h["hz"] for h in hits} == {a, b}, "stuck on a channel that never stops"
    assert sdr_scan.SCAN_DEFAULTS["dwell_s"] == 15


def test_locked_out_priority_channel_stays_quiet():
    a, p = 156_800_000, 156_825_000
    for lock in (False, True):
        s = scanner({a: (0, 99), p: (0, 99)}, [{"hz": a}], dwell_s=3, hang_s=0.3, prio_every_s=0.5,
                    prio={"hz": p, "mode": "fm"}, lockouts=[p] if lock else [])
        hits = run_scan(s, 3.5)
        assert any(h["prio"] for h in hits) == (not lock), (lock, hits)


def test_channel_width_follows_the_mode():
    s = scanner({}, [{"hz": 7_100_000, "mode": "lsb"}, {"hz": 121_500_000, "mode": "am"}, {"hz": 98e6, "mode": "wbfm"},
                     {"hz": 462.5625e6, "mode": "fm", "bw": 12500}])
    assert [c["bw"] for c in s.all] == [3000, 10000, 200000, 12500]


def test_scan_error_is_shown():
    d = tempfile.mkdtemp()

    class Broken(FakeRadio):
        def __init__(self, *_a, **_k):
            super().__init__({})

        def read(self, n):
            raise OSError("SDR stopped delivering samples")

        def close(self):
            pass
    saved = sdr_scan.SoapySource, sdr_scan.AudioOut, sdr_scan.SCAN_STATUS
    sdr_scan.SoapySource, sdr_scan.SCAN_STATUS = Broken, f"{d}/st.json"
    sdr_scan.AudioOut = lambda *a: type("A", (), {"close": lambda self: None, "write": lambda self, b, label="": None})()
    with open(f"{d}/cfg.json", "w") as f:
        json.dump({"channels": [{"hz": 156_800_000}]}, f)
    try:
        sdr_scan.cmd_scan(f"{d}/cfg.json")
    except OSError:
        pass
    finally:
        sdr_scan.SoapySource, sdr_scan.AudioOut, sdr_scan.SCAN_STATUS = saved
    with open(f"{d}/st.json") as f:
        st = json.load(f)
    assert st["state"] == "error" and "stopped delivering" in st["msg"], st


# ------------------------------------------------------------------ the rest
def test_decoder_apps_get_raw_audio():
    assert "--raw" in sdr_jobs.audio_out("apps", 24000) and "tee >(pw-cat" in sdr_jobs.audio_out("both", 24000)
    assert sdr_jobs.audio_out("speaker", 24000).startswith("aplay")


def test_portapack_connects_without_locking_up():
    class Serial:
        def __init__(self, *a, **k):
            self.out = b""

        def reset_input_buffer(self):
            self.out = b""

        def write(self, b):
            self.out = b"getres\r\n320x240\r\nok\r\nch> " if b"getres" in b else b"\r\nok\r\nch> "

        def flush(self):
            pass

        def read(self, n):
            b, self.out = self.out, b""
            return b

        def close(self):
            pass
    saved = portapack.find_port, portapack.serial
    portapack.find_port = lambda: "/dev/null"
    portapack.serial = type("S", (), {"Serial": Serial})
    pp = portapack.PortaPack()
    res = []
    t = threading.Thread(target=lambda: res.append(pp.cmd("button 5")), daemon=True)
    try:
        t.start()
        t.join(6)
        assert res and pp.connected() and (pp.w, pp.h) == (320, 240), (res, pp.status, pp.w, pp.h)
    finally:
        portapack.find_port, portapack.serial = saved


if __name__ == "__main__":
    run_all(globals(), "SDR")
