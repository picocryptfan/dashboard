"""Hearing the last minutes of the receiver again: nothing is lost, nothing is played twice, and "live" is live."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import numpy as np

from sdr_rewind import Rewind, obey

RATE = 1000


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def fed(seconds, keep=60):
    """A buffer that has heard so many seconds; every sample is its own number."""
    c = Clock()
    r = Rewind(RATE, keep, c)
    r.n = 0
    for _ in range(int(seconds * 50)):
        tick(r)
    return r, c


def tick(r, sound=True):
    """20 ms go by. What the loudspeaker gets."""
    r.clock.t += 0.02
    if sound:
        new = (np.arange(r.n, r.n + 20) % 30000).astype(np.int16)
        r.n += 20
        r.put(new)
        return new if r.at is None else r.play()
    return r.play()


def test_back_plays_what_was_heard():
    r, c = fed(20)
    r.back(5)
    heard = np.concatenate([tick(r) for _ in range(500)])               # ten seconds
    assert heard[0] == 15000 and np.all(np.diff(heard) == 1), heard[:5]
    assert abs(len(heard) - 10000) < 100, len(heard)                    # as fast as it came in
    assert abs(r.status()["behind_s"] - 5) < 0.1 and abs(c.t - r.when() - 5) < 0.1
    r.back(3)
    assert abs(r.status()["behind_s"] - 8) < 0.1
    r.back(-60)
    assert r.at is None and r.status()["behind_s"] == 0


def test_not_further_than_kept():
    r, _ = fed(100, keep=60)
    assert r.status()["kept_s"] == 60
    r.back(1000)
    first = tick(r)[0]
    assert abs(first - 40000 % 30000) <= 40, first                      # the oldest that is still there
    assert np.array_equal(r.last_seconds(2), np.arange(98000, 100000 + 20)[-2000:].astype(np.int64) % 30000)


def test_catches_up_when_the_channel_is_quiet():
    r, c = fed(10)
    r.back(4)
    heard = np.concatenate([tick(r, sound=False) for _ in range(300)])
    assert heard[0] == 6000 and heard[-1] == 9999 and len(heard) == 4000 and r.at is None       # to the end, then live


def test_pause():
    r, _ = fed(10)
    r.pause()
    assert not sum(len(tick(r)) for _ in range(150))
    r.pause()
    heard = np.concatenate([tick(r) for _ in range(50)])
    assert heard[0] == 10000 and np.all(np.diff(heard) == 1)            # goes on exactly there
    r.pause()
    for _ in range(80 * 50):                                            # longer than there is room for
        tick(r)
    assert r.at == r.oldest()


def test_time_of_a_quiet_channel():
    """Pauses aren't kept, but the time shown is when it was really heard."""
    r, c = fed(3)
    early = c.t
    for _ in range(3000 * 50 // 50):
        r.clock.t += 1
    for _ in range(100):
        tick(r)
    r.back(4)
    assert abs(r.when() - (early - 2)) < 0.2, (r.when(), early)
    obey(r, {"do": "live"}, None)
    saved = []
    obey(r, {"do": "keep", "s": 2, "path": "x"}, lambda p, pcm: saved.append((p, len(pcm))))
    assert r.at is None and saved == [("x", 2000)]


def test_another_channel_keeps_what_was_heard():
    r, c = fed(20, keep=10)
    after = Rewind(RATE, 10, c)
    state = r.state()
    after.take_over(state["rate"], state["pcm"], state["marks"])
    assert after.status()["kept_s"] == 10 and abs(after.when() - r.when()) < 0.05
    after.put(np.zeros(20, np.int16), "Channel 9")
    after.back(5)
    assert after.mark()[1] == "" and abs(c.t - after.when() - 5) < 0.1
    after.live()
    assert after.mark()[1] == "Channel 9"
    other = Rewind(RATE * 2, 10, c)
    other.take_over(state["rate"], state["pcm"], state["marks"])
    assert other.total == 0                                             # another sample rate: nothing to be done with it
    r.to(4)
    r.to(7)
    assert abs(r.status()["behind_s"] - 7) < 0.05


def test_the_real_pipe():
    """sdr_audio.py as it runs, fed with a rising number instead of sound: back, pause, live, keep, and a new start."""
    import json
    import signal
    import subprocess
    import tempfile
    import threading
    import time
    d = tempfile.mkdtemp(prefix="td-rewind-")
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sdr_audio.py")
    json.dump({"dc": False, "label": "Channel 16"}, open(f"{d}/ctl.json", "w"))
    rate, n = 24000, [0]

    def start():
        p = subprocess.Popen([sys.executable, here, "--rate", str(rate), "--ctl", f"{d}/ctl.json", "--status", f"{d}/st.json", "--rewind", f"{d}/sdr-rewind.json"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        got = []

        def read():
            try:
                while data := os.read(p.stdout.fileno(), 65536):
                    got.append((time.time(), data))
            except ValueError:                                          # closed by the test
                pass
        threading.Thread(target=read, daemon=True).start()
        return p, got

    def feed(p, seconds):
        end = time.time() + seconds
        while time.time() < end:                                        # 50 steps a second, each a little higher
            p.stdin.write(np.full(rate // 50, n[0], "<i2").tobytes())
            p.stdin.flush()
            n[0] += 10
            time.sleep(0.02)

    def ask(**what):
        ask.n += 1
        with open(f"{d}/new", "w") as f:
            json.dump({"n": ask.n, **what}, f)
        os.replace(f"{d}/new", f"{d}/sdr-rewind.json")
    ask.n = 0

    def heard(got, since):
        return np.frombuffer(b"".join(x for t, x in got if t >= since), "<i2")

    def told():
        return json.load(open(f"{d}/sdr-rewind-status.json"))
    p, got = start()
    feed(p, 2.5)
    ask(do="back", s=1.5)
    feed(p, 0.4)
    t = time.time()
    feed(p, 0.8)
    old = heard(got, t)
    st = told()
    assert st["back"] and 1.0 < st["behind_s"] < 2.0 and st["heard"] == "Channel 16", st
    assert 500 < n[0] - old[-1] < 1100 and 0.5 * rate < len(old) < 1.2 * rate, (n[0], old[-1], len(old))
    ask(do="pause")
    feed(p, 0.3)
    t = time.time()
    feed(p, 0.4)
    assert not len(heard(got, t)) and told()["paused"]
    ask(do="live")
    feed(p, 0.3)
    t = time.time()
    feed(p, 0.3)
    assert n[0] - heard(got, t)[-1] < 60 and not told()["back"]
    ask(do="keep", s=2, path=f"{d}/kept.wav")
    feed(p, 0.4)
    assert abs(os.path.getsize(f"{d}/kept.wav") - 44 - 2 * 2 * rate) < 4000
    p.send_signal(signal.SIGTERM)
    p.wait(5)
    assert os.path.getsize(f"{d}/sdr-heard.npz") > 100000
    last = n[0]
    json.dump({"dc": False, "label": "Channel 9"}, open(f"{d}/ctl.json", "w"))
    p, got = start()                                                    # tuned to another channel
    ask(do="to", s=2.5)                                                 # pressed before the new program is ready
    for _ in range(100):
        feed(p, 0.1)
        if told()["ts"] > os.path.getmtime(f"{d}/sdr-heard.npz") and told()["back"]:
            break
    st = told()
    assert st["heard"] == "Channel 16" and st["back"], st
    assert heard(got, time.time() - 0.2)[-1] < last
    p.stdout.close()                                                    # the loudspeaker goes first
    try:
        feed(p, 1.0)
        p.stdin.close()
    except BrokenPipeError:
        try:
            p.stdin.close()
        except BrokenPipeError:
            pass
    p.wait(5)


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            f()
    print("rewind tests: all passed")
