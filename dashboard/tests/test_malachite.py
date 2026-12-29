"""Checks of the Malachite receiver with a pretend radio: a serial port that answers Hamlib's service and a sound card
that gives what it would hear on the frequency it was tuned to. Run: python3 tests/test_malachite.py"""
import atexit
import json
import os
import pty
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tty

import numpy as np

os.environ.setdefault("TD_TOUR", tempfile.mkdtemp())
TMP = tempfile.mkdtemp()
os.environ["XDG_RUNTIME_DIR"] = TMP                     # status files of the real dashboard stay as they are
with socket.socket() as one:                            # Hamlib's service for the test, not the one of a real radio
    one.bind(("127.0.0.1", 0))
    os.environ["TD_MALACHITE_SERVICE"] = str(one.getsockname()[1])
TOP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, TOP)

FM_AT, AIS_AT = 146_520_000, 161_975_000                # what is on the air here
RATE = 192_000


@atexit.register
def end_service():
    try:
        with open(f"{TMP}/malachite-cat-{os.environ['TD_MALACHITE_SERVICE']}.json") as f:
            os.kill(json.load(f)["pid"], signal.SIGKILL)
    except OSError:
        pass


# ------------------------------------------------------------------ the pretend radio
with open(f"{TMP}/arecord", "w") as f:                  # its sound card: a carrier with a 1 kHz tone, and the ships' burst
    f.write(f"""#!{sys.executable}
import sys, time, numpy as np
a = dict(zip(sys.argv[1:], sys.argv[2:]))
rate, ch = int(a["-r"]), int(a["-c"])
iq = a["-D"].endswith(",1")
burst = np.load({TMP!r} + "/ais.npy")
n, t0, k = 0, time.time(), rate // 50
rng = np.random.default_rng(1)
while True:
    tuned, mirror = open({TMP!r} + "/tuned").read().split()
    t = (n + np.arange(k)) / rate
    if iq:
        x = 0.002 * (rng.normal(size=k) + 1j * rng.normal(size=k)) + 0.05       # noise, and the false signal in the middle
        d = {FM_AT} - int(tuned)
        if abs(d) < rate / 2:
            x = x + 0.2 * np.exp(1j * (2 * np.pi * ((d * t) % 1.0) + 2.5 * np.sin(2 * np.pi * 1000 * t)))
        d = {AIS_AT} - int(tuned)
        if abs(d) < rate / 2:
            x = x + 0.2 * burst[(n + np.arange(k)) % len(burst)] * np.exp(2j * np.pi * ((d * t) % 1.0))
        c = np.column_stack([x.imag, x.real] if mirror == "1" else [x.real, x.imag])
    else:
        c = np.repeat(0.3 * np.sin(2 * np.pi * 1000 * t)[:, None] * (int(tuned) == {FM_AT}), ch, 1)
    sys.stdout.buffer.write((c * 32767).astype("<i2").tobytes())
    sys.stdout.buffer.flush()
    n += k
    time.sleep(max(0, n / rate - (time.time() - t0)))
""")
os.chmod(f"{TMP}/arecord", 0o755)
os.environ["PATH"] = TMP + ":" + os.environ["PATH"]


class Radio(threading.Thread):
    """The serial port. Too much at once is lost, as on the real one."""

    def __init__(self, deaf=False, mirror=False, silent=False):
        super().__init__(daemon=True)
        self.silent = silent
        self.hz, self.mode, self.deaf, self.mirror, self.log, self.at, self.on = 7_100_000, "1", deaf, mirror, [], 0, True
        self.m, s = pty.openpty()
        tty.setraw(self.m)
        tty.setraw(s)
        self.s = s
        self.hear()
        with open(f"{TMP}/radio.json", "w") as f:
            json.dump({"names": ["Malahit"], "port": os.ttyname(s),
                       "rx": {"hw": "hw:7,0", "rate": 48000, "format": "S16_LE", "channels": 2},
                       "iq": {"hw": "hw:7,1", "rate": RATE, "format": "S16_LE", "channels": 2}}, f)
        os.environ["TD_MALACHITE"] = f"{TMP}/radio.json"
        self.start()

    def hear(self):
        with open(f"{TMP}/tuned.new", "w") as f:
            f.write(f"{self.hz} {int(self.mirror)}")
        os.replace(f"{TMP}/tuned.new", f"{TMP}/tuned")

    def run(self):
        buf = b""
        while self.on:
            if not select.select([self.m], [], [], 0.05)[0]:
                continue
            buf += os.read(self.m, 256)
            while b";" in buf:
                one, buf = buf.split(b";", 1)
                c, now = one.decode(), time.monotonic()
                self.log.append(c)
                says = {"FA": f"FA{self.hz:011d}", "MD": f"MD{self.mode}", "ID": "ID020", "PS": "PS1", "AI": "AI0",
                        "IF": f"IF{self.hz:011d}     +0000000000{self.mode}0000000  "[:37]}.get(c)
                if self.silent:
                    continue
                if says:
                    os.write(self.m, f"{says};".encode())
                elif now - self.at < 0.2:
                    continue                                    # still busy with the one before
                elif c.startswith("FA") and len(c) == 13 and not self.deaf:
                    self.hz, self.at = int(c[2:]), now
                    self.hear()
                elif c.startswith("MD"):
                    self.mode, self.at = c[2:], now

    def off(self):
        """Unplugged. Hamlib's service, which stays on for the next command, ends as well."""
        self.on = False
        self.join()
        end_service()
        os.close(self.m)
        os.close(self.s)


def ais_burst():
    """A ship's position report (type 1, MMSI 316001234) as it sounds on the air, at 0 Hz."""
    bits = lambda v, n: [(v >> (n - 1 - i)) & 1 for i in range(n)]  # noqa: E731
    msg = (bits(1, 6) + bits(0, 2) + bits(316001234, 30) + bits(0, 4) + bits(0, 8) + bits(57, 10) + bits(0, 1)
           + bits(int(-80.05 * 600000) & (2**28 - 1), 28) + bits(int(43.8 * 600000), 27) + bits(900, 12) + bits(90, 9)
           + bits(30, 6) + bits(0, 2) + bits(0, 3) + bits(0, 1) + bits(0, 19))
    assert len(msg) == 168
    msg = [b for i in range(0, 168, 8) for b in msg[i:i + 8][::-1]]
    crc = 0xFFFF
    for b in msg:
        crc = (crc >> 1) ^ (0x8408 if (crc ^ b) & 1 else 0)
    body, ones = [], 0
    for b in msg + [((crc ^ 0xFFFF) >> i) & 1 for i in range(16)]:
        body.append(b)
        ones = ones + 1 if b else 0
        if ones == 5:
            body.append(0)
            ones = 0
    flag, level, out = [0, 1, 1, 1, 1, 1, 1, 0], 1, []
    for b in [0, 1] * 12 + flag + body + flag + [0] * 8:
        level = level if b else -level
        out.append(level)
    sps = RATE // 9600
    t = np.arange(-2 * sps, 2 * sps + 1) / sps
    g = np.exp(-2 * (np.pi * 0.4 * t) ** 2 / np.log(2))
    f = np.convolve(np.repeat(out, sps).astype(float), g / g.sum(), "same")
    x = np.exp(1j * np.cumsum(f) * np.pi / 2 / sps)
    return np.concatenate([np.zeros(RATE // 4), x, np.zeros(RATE // 4)])


np.save(f"{TMP}/ais.npy", ais_burst())

import radios
import malachite    # noqa: E402
import sdr_dsp      # noqa: E402
import sdr_jobs     # noqa: E402
import sdr_scan     # noqa: E402
import sigid        # noqa: E402
from run_tests import run_all  # noqa: E402

SHIPS = os.path.expanduser("~/.local/bin/ais-catcher-sdr")      # what sdr-mode uses
PROGRAM = [sys.executable, "-I", os.path.join(TOP, "malachite.py")]


def heard(args, secs, rate=24000):
    """What one of the commands gives in that time, as sound."""
    p = subprocess.Popen(PROGRAM + args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    x = np.frombuffer(p.stdout.read(int(rate * secs) * 2), "<i2") / 32768
    p.terminate()
    p.wait(5)
    p.stdout.close()
    return x


def tone(x, rate=24000):
    """(its frequency, how much of the sound is that tone)"""
    x = x[len(x) // 3:]
    p = np.abs(np.fft.rfft(x * np.blackman(len(x)))) ** 2
    k = int(np.argmax(p[5:])) + 5
    return k * rate / len(x), float(p[max(0, k - 5):k + 6].sum() / p[5:].sum())


# ------------------------------------------------------------------ finding it
STREAM = """Malahit at usb-0000:00:14.0-2, full speed : USB Audio #1

Playback:
  Status: Stop
  Interface 1
    Altset 1
    Format: S16_LE
    Channels: 2
    Rates: 48000

Capture:
  Status: Stop
  Interface 4
    Altset 1
    Format: S16_LE
    Channels: 2
    Endpoint: 0x82 (2 IN) (ASYNC)
    Rates: 96000, 192000
    Bits: 16
"""


def test_found_by_name():
    root = tempfile.mkdtemp()
    usb = f"{root}/sys/devices/pci/usb1/1-2"
    for d in (f"{usb}/1-2:1.0/sound/card3", f"{usb}/1-2:1.6/tty/ttyACM1", f"{root}/sys/bus/usb/devices", f"{root}/sys/class/sound",
              f"{root}/sys/class/tty", f"{root}/proc/asound/card3", f"{root}/sys/devices/pci/usb1/1-3/1-3:1.0/tty/ttyACM0"):
        os.makedirs(d)
    for a, b in ((usb, "bus/usb/devices/1-2"), (f"{root}/sys/devices/pci/usb1/1-3", "bus/usb/devices/1-3"),
                 (f"{usb}/1-2:1.0/sound/card3", "class/sound/card3"), (f"{usb}/1-2:1.6/tty/ttyACM1", "class/tty/ttyACM1"),
                 (f"{root}/sys/devices/pci/usb1/1-3/1-3:1.0/tty/ttyACM0", "class/tty/ttyACM0")):
        os.symlink(a, f"{root}/sys/{b}")
    assert malachite.find(root) is None
    with open(f"{usb}/product", "w") as f:
        f.write("Malahit DSP2\n")
    with open(f"{root}/proc/asound/card3/stream0", "w") as f:
        f.write(STREAM.replace("96000, 192000", "48000"))
    with open(f"{root}/proc/asound/card3/stream1", "w") as f:
        f.write(STREAM)
    d = malachite.find(root)
    assert d["port"] == "/dev/ttyACM1", d                       # not the other device's
    assert (d["iq"]["hw"], d["iq"]["rate"], d["rx"]["hw"], d["rx"]["rate"]) == ("hw:3,1", 192000, "hw:3,0", 48000), d
    os.remove(f"{root}/proc/asound/card3/stream1")              # only the sound: that isn't the raw signal
    d = malachite.find(root)
    assert d["iq"] is None and d["rx"]["rate"] == 48000, d
    assert malachite.parse_stream("Playback:\n  Altset 1\n    Format: S16_LE\n    Channels: 2\n    Rates: 48000\n") is None


def test_sample_formats():
    v = np.array([0.5, -0.25, 0.0, -1.0])
    s24 = b"".join(int(x * 8388608).to_bytes(3, "little", signed=True) for x in v)
    for fmt, data in (("S16_LE", (v * 32768).astype("<i2").tobytes()), ("S24_3LE", s24), ("S32_LE", (v * 2147483648).astype("<i4").tobytes())):
        assert np.allclose(malachite.to_floats(data, fmt), v, atol=1e-4), fmt


# ------------------------------------------------------------------ with the pretend radio (one at a time)
def test_radio_all():
    if not shutil.which("rigctld"):
        print("not tried: Hamlib isn't installed")
        return
    # its own sound: tuned with the radio's commands, one after the other, and without clicks at another rate
    r = Radio()
    f, pure = tone(heard(["sound", str(FM_AT), "fm"], 1.5))
    assert abs(f - 1000) < 3 and pure > 0.999, (f, pure)
    first = [c for c in r.log if len(c) > 2]
    assert r.hz == FM_AT and r.mode == "4" and first == ["MD4", f"FA{FM_AT:011d}"], r.log
    # Hamlib's service stays: the next one doesn't have to connect again, and hears about the knob
    n = len(r.log)
    cat = malachite.Cat(malachite.find()["port"])
    assert not {"ID", "AI"} & set(r.log[n:]), r.log[n:]
    r.hz = 7_100_500
    assert cat.frequency() == 7_100_500
    t = time.monotonic()
    cat.tune(FM_AT, "am")
    assert r.hz == FM_AT and r.mode == "5" and time.monotonic() - t < 1.5, (r.hz, r.mode, time.monotonic() - t)
    cat.close()
    pid = cat.pid
    assert os.path.exists(f"/proc/{pid}")
    # worked out here from the raw signal
    f, pure = tone(heard(["demod", str(FM_AT), "fm"], 1.5))
    assert abs(f - 1000) < 3 and pure > 0.98, (f, pure)
    assert r.hz == FM_AT + malachite.OFFSET
    # a raw recording, and finding the signal in it
    path = f"{TMP}/a.iq"
    cmd = sdr_jobs.iq_cmd("malachite", FM_AT + sdr_jobs.iq_offset("malachite"), 1, path)
    subprocess.run(["bash", "-c", cmd], check=True, timeout=20, stderr=subprocess.DEVNULL)
    assert os.path.getsize(path) == RATE * 4, os.path.getsize(path)
    x, fs = sigid.read_iq(path, "cs16", RATE, -malachite.OFFSET)
    db = sdr_dsp.psd_db(x, 1024)
    assert abs((int(np.argmax(np.convolve(db, np.ones(41), "same"))) - 512) * fs / 1024) < 3000
    # the spectrum over several stops: the signal where it is, and nothing false in the middle of a stop
    p = subprocess.Popen(PROGRAM + ["sweep", str(FM_AT - 230_000), str(FM_AT + 170_000), "2000"], stdout=subprocess.PIPE, text=True)
    seen = {}
    for _ in range(4):
        q = p.stdout.readline().split(",")
        for i, v in enumerate(q[6:]):
            seen[float(q[2]) + i * float(q[4])] = float(v)
    p.terminate()
    p.wait(5)
    p.stdout.close()
    hz = np.array(sorted(seen))
    db = np.array([seen[h] for h in hz])
    assert hz[0] < FM_AT - 225_000 and hz[-1] > FM_AT + 165_000 and np.diff(hz).max() < 4000, (hz[0], hz[-1], np.diff(hz).max())
    loud = hz[db > np.median(db) + 15]
    assert len(loud) and np.all(np.abs(loud - FM_AT) < 12_000), loud - FM_AT
    # the scanner
    chans = [{"hz": FM_AT + d, "mode": "fm", "bw": 12500, "name": ""} for d in (-600_000, -50_000, 0, 75_000)]
    src = malachite.Source()
    sc = sdr_scan.Scanner(src, chans, {**sdr_scan.SCAN_DEFAULTS, "dwell_s": 1.0, "hang_s": 0.2}, None,
                          status_path=f"{TMP}/scan.json", hits_path=f"{TMP}/hits")
    end = time.time() + 15
    while not os.path.exists(f"{TMP}/hits") and time.time() < end:
        sc.step()
    src.close()
    with open(f"{TMP}/hits") as f:
        hits = {json.loads(line)["hz"] for line in f}
    assert hits == {FM_AT}, hits
    r.off()
    # a radio that gives I and Q the other way round: wrong without the setting, right with it
    r = Radio(mirror=True)
    assert tone(heard(["demod", str(FM_AT), "fm"], 1.2))[1] < 0.5
    assert tone(heard(["demod", str(FM_AT), "fm", "--swap"], 1.2))[1] > 0.98
    r.off()
    # where it can't go, and when it doesn't go there: said in words the page can show
    r = Radio(deaf=True)
    for hz, word in ((390_000_000, "doesn't receive"), (FM_AT, "stayed on 7.1000 MHz")):
        q = subprocess.run(PROGRAM + ["sound", str(hz), "fm"], capture_output=True, text=True, timeout=20)
        with open(malachite.STATUS) as f:
            assert q.returncode == 2 and word in json.load(f)["problem"], q.stderr
    r.off()
    # switched off, or another device behind that port
    r = Radio(silent=True)
    q = subprocess.run(PROGRAM + ["sound", str(FM_AT), "fm"], capture_output=True, text=True, timeout=30)
    assert q.returncode == 2 and "doesn't answer" in q.stderr, q.stderr
    r.off()


def test_unplugged_ends_the_service():
    if not shutil.which("rigctld"):
        return
    end_service()
    r = Radio()
    cat = malachite.Cat(malachite.find()["port"])
    cat.close()
    assert os.path.exists(f"/proc/{cat.pid}"), "it stays while the radio is there"
    again = malachite.Cat(malachite.find()["port"])
    assert again.pid == cat.pid
    r.on = False
    r.join()
    os.close(r.m)
    os.close(r.s)
    assert again.frequency() is None
    t = time.monotonic()
    again.close()
    assert not os.path.exists(f"/proc/{again.pid}") and time.monotonic() - t < 2.5, "it stays although the radio is gone"


def test_ships_from_its_raw_signal():
    if not os.path.exists(SHIPS):
        print("not tried: the ship decoder isn't installed")
        return
    r = Radio()
    p = subprocess.run(["bash", "-c", " ".join(PROGRAM) + " iq 162000000 --secs 3 | " + SHIPS + " -s 192000 -r CS16 . -n"],
                       capture_output=True, text=True, timeout=30)
    r.off()
    assert "!AIVDM" in p.stdout, (p.stdout[-300:], p.stderr[-300:])


def test_choosing():
    assert radios.pick("look", "auto", {"malachite"}) == ("malachite", None)
    assert radios.pick("look", "auto", {"malachite", "rtlsdr"}) == ("rtlsdr", None)
    assert radios.pick("look", "malachite", {"rtlsdr"}, others=False)[0] is None
    assert sdr_jobs.can_receive("malachite", 7.1e6) is None and sdr_jobs.can_receive("rtlsdr", 7.1e6)
    assert "malachite.py sound 156800000 fm --rate 24000" in sdr_jobs.listen_cmd("malachite", 156.8e6, "fm")
    assert sdr_scan.iq_name(1e8, 192000, "malachite").endswith(".cs16")


if __name__ == "__main__":
    run_all(globals(), "Malachite")
