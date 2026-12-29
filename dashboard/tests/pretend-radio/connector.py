"""A made-up radio that speaks draft 2 of the radio connectors, for tests and pictures. There is no radio behind it: nothing is ever sent."""
import base64
import json
import math
import random
import sys
import threading
import time

out = threading.Lock()
KINDS = {"Everything": ["tune", "centre", "send", "meter", "spectrum", "sound", "supply", "heard", "position", "takes-position", "takes-log", "takes-time"], "Plain": ["tune", "send", "meter"], "Receiver": ["tune", "spectrum", "sound", "heard", "meter"]}


def tell(**m):
    with out:
        print(json.dumps(m), flush=True)


class R:
    hz, mode, width, by, until, press, want, n = 146_520_000, "FM", 12500, "this device", None, 0, [], {}
    centre = 146_500_000
    log, parts, count = set(), [], 0
    controls = {"power": 5, "squelch": 3, "agc": "Slow", "tuner": False}


def state(**k):
    tell(type="state", at=time.time(), hz=R.hz, mode=R.mode, width=R.width, sending=R.until is not None, by=R.by if R.until else None, controls=R.controls, **k)


def unkey(why):
    if R.until is not None:
        R.until = None
        state(ended=why)


def stream(kind, **m):
    tell(type=kind, n=R.n.get(kind, 0), at=time.time(), **m)
    R.n[kind] = R.n.get(kind, 0) + 1


def fall():
    """The spectrum, as often and as fine as it is asked for."""
    noise, due, began = [[]], 0.0, time.monotonic()
    while True:
        w = next((w if isinstance(w, dict) else {} for w in R.want if (w if isinstance(w, str) else w["stream"]) == "spectrum"), None)
        if w is None or R.until:
            time.sleep(0.05)
            continue
        points, often = max(100, min(2000, int(w.get("points", 940)))), max(1, min(30, float(w.get("per_second", 6))))
        due = max(due + 1 / often, time.monotonic() - 0.2)
        time.sleep(max(0, due - time.monotonic()))
        if len(noise[0]) != points:
            noise = [[random.gauss(62, 5) for _ in range(points)] for _ in range(24)]
        row, on = list(random.choice(noise)), int((time.monotonic() - began) / 4) % 2
        for off, high in ((-600_000, 70), (20_000, 95), (420_000, 45 * on)):
            at = points / 2 + (146_500_000 + off - R.centre) / 2_400_000 * points
            for i in range(max(0, int(at) - 6), min(points, int(at) + 7)):
                row[i] += high * math.exp(-((i - at) / 2.2) ** 2)
        stream("spectrum", hz=R.centre, span=2_400_000, low=-140, step=0.5, points=base64.b64encode(bytes(max(0, min(255, int(v))) for v in row)).decode())


def clock():
    tick = 0
    while True:
        time.sleep(0.05)
        tick += 1
        if R.until and time.monotonic() > R.until:
            unkey("no-repeat")
        want = {w if isinstance(w, str) else w["stream"]: w for w in R.want}
        if "meter" in want and tick % 4 == 0:
            stream("meter", **({"watts": R.controls["power"] * 0.96, "swr": 1.3} if R.until else {"dbm": -101 + 9 * math.sin(tick / 30) + random.random()}))
        if tick % 20 == 5:                  # a real one says things nobody asked for: its clock ticks, and nothing has changed
            state()
        if "time" in want and tick % 20 == 5:
            stream("time", accuracy_s=1, origin="Made-up 1000")
        if "supply" in want and tick % 40 == 1:
            stream("supply", volts=12.7, percent=64, charging=False)
        if "position" in want and tick % 20 == 0:
            stream("position", lat=43.7001, lon=-79.4163, accuracy_m=8, origin="Made-up 1000")
        if "heard" in want and tick in (10, 20, 30):
            stream("heard", **{10: {"what": "station", "by": "FT8", "from": "VE3ABC", "text": "CQ VE3ABC FN03", "certain": "yes", "hz": 14_074_000},
                               20: {"what": "ship", "by": "AIS", "name": "Northern Example", "text": "", "certain": "yes", "hz": 161_975_000},
                               30: {"what": "station", "by": "APRS", "from": "VA3ABC-9", "text": "On the road", "certain": "partly", "hz": 144_390_000}}[tick])


for work in (clock, fall):
    threading.Thread(target=work, daemon=True).start()
for line in sys.stdin:
    m = json.loads(line)
    t, i, why = m["type"], m.get("id"), None
    if t == "hello":
        kind = m["settings"].get("kind", "Everything")
        if kind == "None":
            tell(type="radio", name=None, can=[], why="Nothing answers at 127.0.0.1:4532. Start rigctld for your radio, or change the address.")
        else:
            can = KINDS[kind]
            tell(type="radio", name={"Everything": "Made-up 1000", "Plain": "Made-up 100", "Receiver": "Made-up 10"}[kind], maker="Nobody", can=can, modes=["LSB", "USB", "CW", "AM", "FM"],
                 hears=[[100_000, 1_000_000_000]], sends=[[144_000_000, 148_000_000]] if "send" in can else [],
                 controls=[{"id": "power", "name": "Power", "kind": "number", "low": 1, "high": 10, "step": 1, "unit": "W"}, {"id": "squelch", "name": "Squelch", "kind": "number", "low": 0, "high": 9, "step": 1},
                           {"id": "agc", "name": "AGC", "kind": "choice", "choices": ["Fast", "Slow", "Off"]}, {"id": "tuner", "name": "Antenna tuner", "kind": "switch"}] if kind != "Receiver" else [])
            state()
    elif t == "tune":
        if R.until:
            why = "The radio is sending, so it stays where it is."
        elif not 100_000 <= m["hz"] <= 1_000_000_000:
            why = "This radio hears from 0.1 to 1,000 MHz."
        else:
            R.hz, R.mode = m["hz"], m.get("mode") or R.mode
            if abs(R.hz - R.centre) > 1_100_000:
                R.centre = R.hz
            state(moved_by="dashboard")
    elif t == "set":
        R.controls[m["control"]] = m["value"]
        state()
    elif t == "page":
        if "data" in m:
            tell(type="page", data={"name": "Made-up", "press": m["press"], "down": m["down"], "you_sent": m["data"]})
        elif "press" in m:
            tell(type="note", text=f"press {m['press']} {'down' if m['down'] else 'up'}")
    elif t == "position":
        tell(type="note", text=f"The made-up radio was given a position, {m['accuracy_m']:.0f} m.")
    elif t == "log":
        if m.get("off"):
            R.log = set()
        elif "add" in m:
            R.log |= {tuple(c) for c in m["add"]} if m["count"] == R.count + 1 else set()
        else:
            R.parts = [] if m["part"] == 1 else R.parts
            R.parts += m["contacts"]
            if m["part"] == m["of"]:
                R.log = {tuple(c) for c in R.parts}
        R.count = m.get("count", 0)
        tell(type="note", text=f"The made-up radio knows {len(R.log)} stations of the log.")
    elif t == "want":
        R.want, R.n = m["list"], {}
    elif t == "send":
        if not m["on"]:
            R.press = max(R.press, m["press"])
            unkey("released")
        elif i is None:
            if R.until and m["press"] == R.press:
                R.until = time.monotonic() + 1
        elif m["press"] <= R.press:
            why = "That press is over. Press again."
        else:
            R.press, R.until, R.by = m["press"], time.monotonic() + 1, "this device"
            state()
    elif t in ("stop", "bye"):
        unkey("stop")
        if t == "bye":
            break
        state()
    if i is not None:
        tell(type="refused", id=i, why=why) if why else tell(type="done", id=i)
