"""What stands out in the waterfall, signals of one's own, and finding them again."""
import os
import sys
import tempfile
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sigid  # noqa: E402
import sigmarks  # noqa: E402

LO, HI = 155e6, 163e6
X = LO + (np.arange(600) + 0.5) * (HI - LO) / 600


def run(signals, n=100, seed=1, noise=1.8, dt=0.1):
    """Marks after n rows: signals [(Hz, dB, on(i), width)]."""
    rng, f = np.random.default_rng(seed), sigmarks.Finder()
    for i in range(n):
        r = rng.normal(-70, noise, 600) + 3 * np.sin(np.arange(600) / 80)
        for hz, db, on, w in signals:
            if on(i):
                r += db * (np.abs(X - hz) <= w / 2 + 7000)
        f.add(r, LO, HI, i * dt)
    return f.marks


def test_marks():
    always = lambda i: True                             # noqa: E731
    got = run([(156.8e6, 30, always, 12e3), (161.65e6, 18, lambda i: i % 20 < 4, 12e3), (158.0e6, 25, always, 400e3)])
    assert len(got) == 3, got
    for hz, w in ((156.8e6, 40e3), (161.65e6, 40e3), (158.0e6, 440e3)):
        assert any(abs(m["hz"] - hz) < 15e3 and m["width"] < w for m in got), (hz, got)
    assert got[0]["hz"] == max(got, key=lambda m: m["db"])["hz"]


def test_noise_and_clicks():
    false = [m for seed in range(25) for m in run([], seed=seed, noise=1 + seed % 6)]
    assert len(false) <= 1, false
    assert run([(156.8e6, 30, lambda i: i == 60, 12e3)]) == []                     # one click is no signal
    assert run([(156.8e6, 30, lambda i: True, 12e3)], n=8) == []                   # not at once
    gone = run([(156.8e6, 30, lambda i: i < 40, 12e3)], n=200)
    assert gone == [], gone


def test_slow_receiver_and_still_marks():
    assert len(run([(156.8e6, 30, lambda i: True, 12e3)], n=8, dt=1.0)) == 1        # an RTL-SDR gives one row a second
    a = run([(156.803e6, 12, lambda i: True, 12e3)], n=80)
    b = run([(156.803e6, 12, lambda i: True, 12e3)], n=81)
    assert a[0]["hz"] == b[0]["hz"]


def test_light():
    f, r = sigmarks.Finder(), np.random.default_rng(1).normal(-70, 2, (150, 600))
    t = time.process_time()
    for i in range(150):
        f.add(r[i], LO, HI, i * 0.1)
    assert time.process_time() - t < 1.2, time.process_time() - t                 # 15 seconds of looking


def test_own_signals():
    """Saved under a name, found again by its sound and on its frequency, and gone when deleted."""
    if not sigid.library() or sigid.prints() is None:
        return
    s = next(x for x in sigid.search("rtty") if x["sound"])
    with tempfile.TemporaryDirectory(dir="/dev/shm") as d:
        sigmarks.OWN, there = f"{d}/own", len(sigid.prints()["id"])
        os.makedirs(f"{d}/kept")
        out = sigid.identify({"path": s["sound"], "hz": 145.5e6, "picture": f"{d}/kept/signal.png", "keep": f"{d}/kept"})
        path = sigmarks.save("  The gate   next door ", "every morning", 145.5e6, out["m"], f"{d}/kept")
        assert path and len(sigmarks.own()) == 1 and len(sigid.prints()["id"]) == there + 1
        mine = sigmarks.own()[0]
        assert mine["name"] == "The gate next door" and mine["id"] < 0 and os.path.exists(mine["sound"]) and os.path.exists(mine["picture"]), mine
        assert sigid.search("gate")[0]["id"] == mine["id"] and sigid.search("", "Mine") == [mine] and sigid.about(mine)
        assert sigmarks.named(145.5005e6)["name"] == mine["name"] and sigmarks.named(145.6e6) is None
        again = sigid.identify({"path": s["sound"], "start": 3, "hz": 145.5e6, "picture": f"{d}/p.png"})
        assert again["rank"][0]["id"] == mine["id"] and again["rank"][0]["sure"] > 0.5, again
        with open(f"{d}/own/1.json", "w") as f:
            f.write("{broken")
        assert len(sigmarks.own()) == 1
        sigmarks.forget(mine)
        assert sigmarks.own() == [] and os.listdir(f"{d}/own") == ["1.json"]
        assert sigmarks.save("   ", "", 1e8, {}, None) is None


def test_chances():
    v = [sigid.sure(x) for x in np.linspace(0, 1, 50)]
    assert v == sorted(v) and 0 <= v[0] <= v[-1] < 1
    assert sigid.chance(0.01) == "under 5 %" and sigid.chance(0.82) == "80 %" and sigid.chance(1) == "95 %"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            t = time.time()
            fn()
            print(f"ok  {name}  {time.time() - t:.1f} s", flush=True)
    print("signal marks: all passed", flush=True)
    os._exit(0)
