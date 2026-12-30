"""Trip recorder: what the dashboard got, showed and said during a real trip, to find out afterwards what went wrong.

It starts by itself when we really move and stops when we have stood still for a while. Kept on this tablet only, never in
the backup; the newest KEEP trips stay. One line of JSON per event: t (time), k (kind) and what belongs to it.

  python3 blackbox.py                   the trips on this tablet
  python3 blackbox.py last              what stands out in the last one (or give a file)
"""
import glob
import gzip
import json
import os
import shutil
import sys
import threading
import time
import traceback
from collections import Counter, deque
from datetime import datetime

import battery
import feeds
from geo import dist_bearing

FOLDER = os.path.expanduser("~/.local/share/gridsquare/trips")
HERE = os.path.dirname(os.path.abspath(__file__)) + os.sep
KEEP = 30
START_M, STILL_M, STILL_S = 150, 60, 900     # starts after moving this far, stops after this long within so many metres
BEFORE_S = 60                               # a trip begins with what happened just before it
FREEZE_S = 0.25                             # the screen didn't react for longer: noted, with what it was doing

BOX = None                                  # the recorder of this program


def note(kind, /, **what):
    """Something happened. Any thread, any time; nothing is written unless a trip is being recorded."""
    if BOX:
        BOX.note(kind, **what)


class Recorder:
    def __init__(self, folder=FOLDER, on=True):
        self.folder, self.on = folder, on
        self.lock = threading.RLock()
        self.before = deque()               # the last minute, while standing still
        self.path = self.file = None        # of the trip being recorded
        self.at = None                      # (lat, lon, time) where we last stood
        self.new = []
        self.beat = self.main = None        # the screen's heartbeat, see watch()
        for p in glob.glob(f"{glob.escape(folder)}/*.jsonl") if on else ():     # the power went off during that trip; a test run leaves the real one's alone
            self.pack(p)

    def note(self, kind, /, now=None, **what):
        if not self.on:
            return
        now = now or time.time()
        with self.lock:
            line = {"t": round(now, 2), "k": kind, **what}
            if self.file:
                self.new.append(line)
                if now - self.new[0]["t"] > 10 or now < self.new[0]["t"]:       # no more than this is lost in a power cut
                    self.write()
            else:
                self.before.append(line)
                while self.before and now - self.before[0]["t"] > BEFORE_S or len(self.before) > 2000:
                    self.before.popleft()

    def fix(self, m, trust=None, mode=None, now=None):
        """A real position from the receiver, as it came. Starts and stops the recording."""
        now = now or time.time()
        lat, lon = m["lat"], m["lon"]
        self.note("fix", now, **{k: round(m[k], 7) if isinstance(m[k], float) else m[k] for k in
                                 ("lat", "lon", "speed", "track", "eph", "mode", "altMSL", "time") if m.get(k) is not None},
                  **({"trust": trust} if trust and trust != "good" else {}), by=mode)
        if not self.on:
            return
        if self.at is None:
            self.at = (lat, lon, now)
        far = dist_bearing(self.at[0], self.at[1], lat, lon)[0] * 1000
        if self.file:
            if far > STILL_M:
                self.at = (lat, lon, now)
            elif now - self.at[2] > STILL_S:
                self.stop()
        elif far > START_M:
            if (m.get("speed") or 0) > 1 and trust in ("good", "weak", None):
                self.start(now)
            self.at = (lat, lon, now)       # a position that jumped starts nothing

    def start(self, now=None):
        with self.lock:
            if self.file or not self.on:
                return
            os.makedirs(self.folder, exist_ok=True)
            self.path = f"{self.folder}/{time.strftime('%Y-%m-%d %H.%M.%S', time.localtime(now or time.time()))}.jsonl"
            self.file = open(self.path, "a")
            self.new = list(self.before)
            self.before.clear()
            self.write()
        if self.main:
            threading.Thread(target=self.look, args=(self.file,), daemon=True).start()

    def write(self):
        try:
            self.file.write("".join(json.dumps(x, ensure_ascii=False, separators=(",", ":")) + "\n" for x in self.new))
            self.file.flush()
        except (OSError, ValueError):       # the disk is full: the trip matters more than its record
            pass
        self.new = []

    def stop(self):
        with self.lock:
            if not self.file:
                return
            self.write()
            self.file.close()
            path, self.path, self.file = self.path, None, None
        t = threading.Thread(target=self.pack, args=(path,))
        t.start()
        return t

    def pack(self, path):
        """Compress a finished trip, and let go of the oldest."""
        try:
            with open(path, "rb") as a, gzip.open(path + ".gz.part", "wb") as b:
                shutil.copyfileobj(a, b)
            os.replace(path + ".gz.part", path + ".gz")
            os.unlink(path)
            for old in trips(self.folder)[KEEP:]:
                for p in [old, *glob.glob(glob.escape(old.split(".jsonl")[0]) + "*.png")]:
                    os.unlink(p)
        except OSError:
            pass

    def erase(self):
        with self.lock:
            self.before.clear()
            for p in trips(self.folder) + glob.glob(f"{glob.escape(self.folder)}/*.png"):
                if not self.path or not p.startswith(self.path[:-6]):
                    os.unlink(p)

    # ---------------- how the tablet copes
    def watch(self):
        """Call from the screen's thread a few times a second."""
        self.beat, self.main = time.monotonic(), threading.get_ident()
        return True

    def look(self, file):
        """While a trip is recorded: freezes of the screen, and every half minute how the tablet is doing."""
        said = None
        last = 0
        while self.file is file:
            time.sleep(0.1)
            now, beat = time.monotonic(), self.beat
            if now - beat > FREEZE_S + 0.2 and said != beat:
                said = beat
                f, own, waits = sys._current_frames().get(self.main), [], []
                for s in traceback.extract_stack(f)[::-1] if f else ():
                    if os.path.abspath(s.filename).startswith(HERE):
                        own.append(f"{os.path.basename(s.filename)}:{s.lineno} {s.name}")
                while self.beat == beat and self.file is file and time.monotonic() - beat < 60:
                    if len(waits) < int(time.monotonic() - beat) < 6:       # once a second: what the system makes it wait for
                        waits.append(kernel_wait())
                    time.sleep(0.02)
                self.note("freeze", s=round(time.monotonic() - beat, 2), doing=own[:4], waits=waits)
            if now - last > 30:
                last = now
                self.note("tablet", **tablet())


def kernel_wait():
    try:
        with open("/proc/self/wchan") as f, open("/proc/self/stat") as g:
            return f"{g.read().rsplit(')', 1)[1].split()[0]} {f.read()}"          # e.g. "S futex_do_wait", "D wait_on_commit"
    except OSError:
        return "?"


def tablet():
    def read(path, by=1):
        try:
            with open(path) as f:
                return round(float(f.read()) / by, 1)
        except (OSError, ValueError):
            return None
    power, light = battery.look(), next(iter(glob.glob("/sys/class/backlight/*/brightness")), "")
    most = read(light.replace("brightness", "max_brightness")) or 1
    pages = None
    try:
        with open("/proc/self/statm") as f:
            pages = int(f.read().split()[1])
    except (OSError, ValueError):
        pass
    return {"battery": float(power["bat_pct"]) if power.get("bat_pct") else None, "plugged": float(power["ac"]), "load": round(os.getloadavg()[0], 1),
            "watts": power.get("watts") and round(power["watts"], 1), "screen": light and round(100 * (read(light) or 0) / most), "cpu_c": feeds.cpu_temp(), "mb": pages and round(pages * 4096 / 1e6)}


# ------------------------------------------------------------------ afterwards
def trips(folder=FOLDER):
    """Files of the recorded trips, the newest first."""
    return sorted(glob.glob(f"{glob.escape(folder)}/*.jsonl.gz") + glob.glob(f"{glob.escape(folder)}/*.jsonl"), reverse=True)


def load(path):
    out = []
    with (gzip.open if path.endswith(".gz") else open)(path, "rt") as f:
        for line in f:
            try:
                out.append(json.loads(line))
            except ValueError:              # cut off by a power cut
                continue
    return out


def report(events):
    """What stands out in a trip: lines of text."""
    fixes = [e for e in events if e["k"] == "fix"]
    clock = lambda e: time.strftime("%H:%M:%S", time.localtime(e["t"]))     # noqa: E731
    if len(fixes) < 2:
        return ["No positions in it"]
    km, gaps, jumps = 0.0, [], []
    for a, b in zip(fixes, fixes[1:]):
        d, dt = dist_bearing(a["lat"], a["lon"], b["lat"], b["lon"])[0], b["t"] - a["t"]
        if dt > 3:
            gaps.append(f"{clock(a)}: no position for {dt:.0f} s, {d * 1000:.0f} m apart")
        elif d * 1000 > 30 + 3 * max(a.get("speed", 0), b.get("speed", 0)) * max(dt, 0.2):
            jumps.append(f"{clock(b)}: jumped {d * 1000:.0f} m in {dt:.1f} s")
            continue
        if max(a.get("speed", 1), b.get("speed", 1)) > 0.5:         # at rest the position only wanders
            km += d
    acc = sorted(e["eph"] for e in fixes if e.get("eph"))
    doubt = Counter(e["trust"] for e in fixes if e.get("trust"))
    out = [f"{clock(fixes[0])} to {clock(fixes[-1])}, {km:.1f} km, {len(fixes)} positions"
           + (f", accuracy {acc[len(acc) // 2]:.1f} m (worst 5%: {acc[int(len(acc) * 0.95)]:.0f} m)" if acc else "")
           + "".join(f", {k} {100 * n / len(fixes):.0f}% of the time" for k, n in doubt.items())]
    late = sorted(e["t"] - datetime.fromisoformat(e["time"].replace("Z", "+00:00")).timestamp() for e in fixes if e.get("time"))
    if late:
        out.append(f"GPS delay  {late[len(late) // 2]:.2f} s, worst 5% over {late[int(len(late) * 0.95)]:.2f} s")
    maps = [e for e in events if e["k"] == "map"]
    if maps:
        s = sorted(e["s"] for e in maps)
        out.append(f"Map  drawn {len(maps)} times, {s[len(s) // 2]:.1f} s each, worst 5% over {s[int(len(s) * 0.95)]:.1f} s; "
                   f"part of the screen without map {sum(1 for e in maps if e.get('gap'))} times, {sum(e['s'] for e in maps if e.get('gap')):.0f} s in all")
    out += [f"GPS gap  {x}" for x in gaps[:20]] + [f"GPS jump  {x}" for x in jumps[:20]]
    names = {"warning": "Warning", "area": "Area alert", "say": "Spoken", "toast": "Message", "route": "Route", "guide": "Guidance",
             "error": "ERROR", "problem": "PROBLEM NOTED BY THE USER", "freeze": "Freeze"}
    for e in events:
        if e["k"] in names:
            what = ", ".join(f"{k} {v}" for k, v in e.items() if k not in ("t", "k"))
            near = min(fixes, key=lambda f: abs(f["t"] - e["t"]))
            out.append(f"{clock(e)}  {names[e['k']]}: {what[:600]}   (at {near['lat']:.5f}, {near['lon']:.5f})")
    t = [e for e in events if e["k"] == "tablet"]
    w = [e["watts"] for e in t if e.get("watts") and not e.get("plugged")]
    if w:
        out.append(f"Battery: {sum(w) / len(w):.1f} W on average, {min(w):.1f} to {max(w):.1f} W")
    for key, unit, pick in (("cpu_c", "°C", max), ("mb", " MB", max), ("battery", "%", min)):
        v = [e[key] for e in t if e.get(key) is not None]
        if v:
            out.append(f"Tablet: {key} {v[0]:.0f}{unit} at first, {pick(v):.0f}{unit} at the {'most' if pick is max else 'least'}, {v[-1]:.0f}{unit} at the end")
    return out


def main():
    if len(sys.argv) < 2:
        for p in trips():
            e = load(p)
            print(os.path.basename(p), f"{os.path.getsize(p) >> 10} KB ", report(e)[0], " ", dict(Counter(x["k"] for x in e)))
        return
    p = trips()[0] if sys.argv[1] == "last" and trips() else sys.argv[1]
    print(p, *report(load(p)), sep="\n")


if __name__ == "__main__":
    main()
