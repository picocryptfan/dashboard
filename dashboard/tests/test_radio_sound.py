"""A connected radio's sound: held long enough that a busy screen makes no gap, silent at once when it is switched off."""
import base64
import os
import stat
import sys
import tempfile
import time

here = tempfile.mkdtemp()
with open(f"{here}/pacat", "w") as f:           # stands for the real player: notes how it was called and what it got, at the pace of sound
    f.write(f"""#!/usr/bin/python3 -I
import os, sys, time
rate = int(next(a for a in sys.argv if a.startswith("--rate=")).split("=")[1])
log = open("{here}/log", "a", buffering=1)
print("start", *sys.argv[1:], file=log)
while d := os.read(0, rate // 10):
    print("got", len(d), file=log)
    time.sleep(len(d) / 2 / rate)
print("ended", file=log)
""")
os.chmod(f"{here}/pacat", stat.S_IRWXU)
os.environ["PATH"] = here + ":" + os.environ["PATH"]
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cm_connect  # noqa: E402


def log():
    try:
        with open(f"{here}/log") as f:
            return f.read().splitlines()
    except OSError:
        return []


def wait(what, s=5):
    t = time.monotonic()
    while not what():
        assert time.monotonic() - t < s, log()[-5:]
        time.sleep(0.02)


def part(rate, ms):
    return {"rate": rate, "data": base64.b64encode(b"\1\0" * (rate * ms // 1000)).decode()}


s = cm_connect.RadioSound()
s.play({"rate": 12000, "data": base64.b64encode(b"abc").decode()})
s.play({"rate": 5, "data": ""})
assert s.proc is None, "half a sample or a rate that can't be starts nothing"

for _ in range(10):
    s.play(part(12000, 20))
wait(lambda: any(x.startswith("got") for x in log()))
first = log()[0]
assert "--rate=12000" in first and "--format=s16le" in first
held = int(first.split("--latency-msec=")[1].split()[0])
assert 300 <= held <= 600, f"{held} ms: a change of colours takes longer than 120 ms, and more than half a second is late"

s.play(part(48000, 20))                         # the radio changes its rate: a new player
wait(lambda: sum(x.startswith("start") for x in log()) == 2)

for _ in range(200):                            # far too much at once: the oldest goes, nothing waits
    t = time.monotonic()
    s.play(part(48000, 20))
    assert time.monotonic() - t < 0.2
assert s.parts.qsize() <= 40

old = s.proc
s.end()
old.join(2)
assert not old.is_alive(), "switched off, but it still plays"
n = len(log())
time.sleep(0.4)
assert len(log()) == n, "it went on after the end"
s.play(part(12000, 20))                         # and it can be switched on again
wait(lambda: sum(x.startswith("start") for x in log()) == 3)
s.end()
print("radio sound: held, live, and silent at once")
