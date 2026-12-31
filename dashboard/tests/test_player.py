"""The keys of the video player: every one of them is pressed in a real player, on the invisible screen (tests/offscreen.sh)."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import dashcam  # noqa: E402

D = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp()
os.makedirs(D, exist_ok=True)
films = [f"{D}/{n}.mkv" for n in "ab"]
for f in films:
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=15:d=40", "-c:v", "mpeg4", "-q:v", "4", "-g", "30", f], check=True)
    with open(f[:-4] + ".srt", "w") as s:
        s.write("1\n00:00:00,000 --> 00:00:40,000\n21 Jun 12:00   88 km/h   Highway 401\n")
if os.path.exists(f"{D}/s"):
    os.unlink(f"{D}/s")
p = subprocess.Popen([*dashcam.player(films, True)[:-4], f"--input-ipc-server={D}/s", "--", *films])
for _ in range(400):                    # up to 40 s: on a busy computer it takes long to come up
    if os.path.exists(f"{D}/s"):
        break
    assert p.poll() is None, "the player didn't start"
    time.sleep(0.1)
s = socket.socket(socket.AF_UNIX)
s.connect(f"{D}/s")
f = s.makefile("rw")


def ask(*c):
    f.write(json.dumps({"command": c, "request_id": 7}) + "\n")
    f.flush()
    while True:
        r = json.loads(f.readline())
        if r.get("request_id") == 7:
            return r.get("data")


def get(name):
    return ask("get_property", name)


for _ in range(100):
    if (get("time-pos") or 0) > 0.2 and (get("osd-width") or 0) > 100:
        break
    time.sleep(0.1)
W, H = get("osd-width"), get("osd-height")
K = H / 800


def touch(x, y, wait=0.5):
    ask("mouse", int(x), int(y))
    time.sleep(0.1)
    ask("keydown", "MBTN_LEFT")
    time.sleep(0.08)
    ask("keyup", "MBTN_LEFT")
    time.sleep(wait)


def key(n, wait=0.5):               # eight keys: close, start, previous, back, play, on, slow, next
    touch(W * (n + 0.5) / 8, H - 45 * K, wait)


time.sleep(0.4)
ask("screenshot-to-file", f"{D}/keys.png", "window")
for _ in range(3):                          # on a busy processor the keys may be gone again by now (5 s): then the first touch only brings them back
    key(4)
    for _ in range(20):
        if get("pause") is True:
            break
        time.sleep(0.1)
    else:
        continue
    break
assert get("pause") is True, "pause"
at = get("time-pos")
key(5)
assert 9 < get("time-pos") - at < 11, ("ten on", at, get("time-pos"))
key(3, 0.2)
assert abs(get("time-pos") - at) < 1.5 and get("pause") is False, "ten back"
touch(110 * K + (W - 260 * K) * 0.75, H - 116 * K)
assert 28 < get("time-pos") < 33, ("the bar", get("time-pos"))
ask("mouse", int(110 * K + (W - 260 * K) * 0.2), int(H - 116 * K))
time.sleep(0.1)
ask("keydown", "MBTN_LEFT")
for i in range(2, 6):
    ask("mouse", int(110 * K + (W - 260 * K) * i / 10), int(H - 116 * K))
    time.sleep(0.08)
ask("keyup", "MBTN_LEFT")
time.sleep(0.4)
assert 18 < get("time-pos") < 23 and get("pause") is False, ("dragged", get("time-pos"))
key(6)
assert get("speed") == 0.25
key(6)
assert get("speed") == 1
key(1)
assert get("time-pos") < 2, "from the start"
key(7, 1)
assert get("playlist-pos") == 1, "next"
key(2, 1)
assert get("playlist-pos") == 0, "previous"
key(7, 1)
touch(110 * K + (W - 260 * K) * 0.985, H - 116 * K, 1.5)
assert get("eof-reached") is True, "it stays open at the end"
ask("screenshot-to-file", f"{D}/end.png", "window")
key(4)
assert get("time-pos") < 2 and get("eof-reached") is False, "again"
time.sleep(5.3)
at = get("time-pos")
key(4, 0.2)                           # the keys are gone: the first tap only brings them back
assert get("pause") is False and get("time-pos") >= at, "a hidden key was pressed"
key(4)
assert get("pause") is True
try:
    key(0, 0)
except (OSError, ValueError):
    pass
try:
    f.close()
except OSError:                         # the player went first
    pass
s.close()
assert p.wait(timeout=5) == 0
print("player: all passed", flush=True)
