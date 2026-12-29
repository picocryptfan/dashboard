"""What signal is this: measuring made-up signals whose truth is known, the library, and the whole way from raw samples to a name."""
import os
import sys
import tempfile
import time

os.environ["OPENBLAS_NUM_THREADS"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import numpy as np  # noqa: E402
from scipy import signal  # noqa: E402

import assistant  # noqa: E402
import sigid  # noqa: E402

FS, SECS = 240_000, 3
N = FS * SECS
T = np.arange(N) / FS
R = np.random.default_rng(3)


def on_air(x, off, db, width):
    """x at `off` Hz with noise: db above it within `width`."""
    noise = (R.normal(size=N) + 1j * R.normal(size=N)) / np.sqrt(2) * np.sqrt(FS / width / 10 ** (db / 10))
    return x * np.exp(2j * np.pi * off * T) + noise


def fsk(baud, shift, n=2):
    s = R.integers(0, n, int(N / FS * baud) + 2)
    return np.exp(2j * np.pi * np.cumsum(s[(T * baud).astype(int)] * shift - (n - 1) * shift / 2) / FS)


def qpsk(baud):
    sps = FS // baud
    x = np.zeros(N, complex)
    at = np.arange(0, N, sps)
    x[at] = np.exp(2j * np.pi * R.integers(0, 4, len(at)) / 4)
    t = np.arange(-6 * sps, 6 * sps + 1) / sps
    return signal.fftconvolve(x, np.sinc(t) * np.cos(np.pi * 0.35 * t) / (1 - (0.7 * t) ** 2 + 1e-9), "same")


def speech():
    x = signal.sosfilt(signal.butter(9, [300, 2700], "band", fs=FS, output="sos"), R.normal(size=N))
    syllables = signal.sosfilt(signal.butter(2, 4, fs=FS, output="sos"), R.normal(size=N))
    return x / x.std() * np.clip(syllables / syllables.std() + 0.5, 0, None)


def test_measuring():
    voice = speech()
    talk = np.clip(voice, -2.5, 2.5)
    morse = (R.random(int(SECS * 17) + 2) > 0.45)[(T * 17).astype(int)].astype(float)
    ramp = np.exp(2j * np.pi * np.cumsum(((T * 50) % 1 - 0.5) * 5000) / FS)
    for name, x, kind, width in (("teletype", fsk(45.45, 170), "fsk", 300), ("pager", fsk(1200, 9000), "fsk", 11_000), ("QPSK", qpsk(2400), "psk", 3000),
                                 ("AM voice", 0.7 * (1 + 0.35 * talk), "am", 5500), ("FM voice", np.exp(2j * np.pi * np.cumsum(talk / 2.5 * 2500) / FS), "fm", 9000),
                                 ("SSB voice", signal.hilbert(voice), "ssb", 2400), ("Morse", morse, "cw", 60), ("sweeps", ramp, "chirp", 5200)):
        m = sigid.measure(on_air(x, 12_000, 25, width), FS, 12_000, 20_000)
        assert m and m["kind"] == kind, (name, m)
        assert abs(m["centre"] - (13_500 if kind == "ssb" else 12_000)) < max(300, width * 0.5) and sigid.told(m), (name, m)
        if name == "teletype":
            assert m["tones"] == 2 and abs(m["shift"] - 170) < 8 and abs(m["speed"] - 45.45) < 1.5, m
        if name == "QPSK":
            assert abs(m["speed"] - 2400) < 10, m
        if name == "sweeps":
            assert abs(m["repeat"] - 20) < 0.3, m
    for seed in range(4):
        assert sigid.measure(on_air(np.zeros(N), 0, 20 + seed, 1000), FS) is None         # noise is no signal
    assert sigid.measure(np.zeros(N, np.complex64), FS) is None and sigid.told(None)


def test_words():
    s = {"name": "X (T-1)", "text": "sent at 1,200 bps with 850 Hz shift and 75 baud; shift of 170 Hz"}
    got = sigid.numbers(s)
    assert {1200, 75} <= set(got["speed"]) and {850, 170} <= set(got["shift"]), got
    assert sigid.plain("### SUMMARY\nShort.\n### DETAILS\n**Bold** [link](http://x) a&nbsp;b") == "Short.\n\nBold link a b"
    assert sigid.hertz(161_975_000) == "161.975 MHz" and sigid.hertz(12_500) == "12.5 kHz"
    assert sigid.spans([400_000_000, 406_000_000]) == [(400_000_000, 406_000_000)] and len(sigid.spans([161_975_000, 162_025_000])) == 2


def test_library():
    lib = sigid.library()
    if not lib:
        print("(no library on this machine)")
        return
    assert len(lib) > 500 and sum(bool(s["picture"]) for s in lib) > 500 and all(os.path.exists(s["sound"]) for s in lib if s["sound"])
    first = lambda q: sigid.search(q)[0]["name"]                          # noqa: E731
    assert "APRS" in first("aprs") and first("ft8") == "FT8" and first("7074 khz") == "FT8" and "P25" in first("p25")
    assert "AIS" in [s for s in sigid.search("161.975")][0]["name"] and sigid.search("zzzz") == []
    assert all("Radar" in s["cats"] for s in sigid.search("", "Radar"))
    got = assistant.search_signals("What is the radio signal “FT8”, who uses it?")
    assert got[0]["title"] == "FT8" and "14.074 MHz" in got[0]["text"]
    assert assistant.search_signals("what sound does DMR make")[0]["title"].startswith("Digital Mobile Radio")
    assert assistant.search_signals("how do I treat a burn") == []


def test_from_samples_to_a_name():
    """A packet recording sent by FM, as an RTL-SDR gives it; the tablet works out what it is."""
    if not sigid.library() or sigid.prints() is None:
        return
    s = sigid.search("aprs")[0]
    x = sigid.read_sound(s["sound"], 4)
    rate = 960_000
    y = np.exp(2j * np.pi * np.cumsum(signal.resample_poly(x / np.abs(x).max(), 80, 1)) * 3000 / rate).astype(np.complex64)
    y *= np.exp(-2j * np.pi * ((250_000 / rate * np.arange(len(y))) % 1)).astype(np.complex64)
    y += (R.normal(size=len(y)) + 1j * R.normal(size=len(y))) * 0.35
    raw = np.empty(2 * len(y), np.uint8)
    raw[::2], raw[1::2] = np.clip(y.real * 60 + 127.5, 0, 255), np.clip(y.imag * 60 + 127.5, 0, 255)
    with tempfile.TemporaryDirectory(dir="/dev/shm") as d:
        raw.tofile(f"{d}/a.iq")
        t = time.time()
        out = sigid.identify({"path": f"{d}/a.iq", "fmt": "cu8", "rate": rate, "offset": -250_000, "hz": 144_390_000, "picture": f"{d}/p.png"})
        assert time.time() - t < 20 and os.path.getsize(f"{d}/p.png") > 5000
        assert out["rank"][0]["id"] == s["id"] and "known on this frequency" in out["rank"][0]["why"], out
        blind = sigid.identify({"path": f"{d}/a.iq", "fmt": "cu8", "rate": rate, "offset": -250_000, "hz": None, "picture": f"{d}/p.png"})
        assert s["id"] in [r["id"] for r in blind["rank"][:3]], blind
        heard = sigid.identify({"path": s["sound"], "hz": None, "picture": f"{d}/p.png"})
        assert heard["rank"][0]["id"] == s["id"], heard
        # touched in a wide waterfall: only known to be somewhere near; and what is needed to save it is kept
        off = sigid.identify({"path": f"{d}/a.iq", "fmt": "cu8", "rate": rate, "offset": -190_000, "hz": 144_450_000, "reach": 100_000, "keep": d, "picture": f"{d}/signal.png"})
        assert abs(off["hz"] - 144_390_000) < 1500 and off["rank"][0]["id"] == s["id"] and off["rank"][0]["sure"] > 0.5, off
        assert os.path.getsize(f"{d}/signal.ogg") > 2000 and os.path.exists(f"{d}/signal.npz")
        rng = R.integers(100, 156, 2 * rate, np.uint8)
        rng.tofile(f"{d}/n.iq")
        assert sigid.identify({"path": f"{d}/n.iq", "fmt": "cu8", "rate": rate, "offset": -250_000, "hz": 1e8, "picture": f"{d}/p.png"})["rank"] == []


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            t = time.time()
            fn()
            print(f"ok  {name}  {time.time() - t:.1f} s", flush=True)
    print("signal identification tests: all passed", flush=True)
    os._exit(0)
