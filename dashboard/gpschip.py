"""Looks after the GPS chip (u-blox NEO-M8N, protocol 15) through gpsd: the right mode for car, boat or foot, faster
updates on the move, WAAS corrections, orbit prediction and the interference monitor. The chip forgets its settings and
its satellite data when the tablet sleeps, so both are checked all the time and given back when needed.

Only settings in the chip's working memory are changed: switching it off undoes everything."""
import json
import os
import re
import socket
import struct
import threading
import time

import store

GPSD = ("127.0.0.1", 2947)
MEMORY = os.path.expanduser("~/.local/share/gridsquare/gps-memory.bin")

# the chip's motion models. At sea: assumes sea level, and gives no position above 90 km/h
MODELS = {"general": 0, "foot": 3, "car": 4, "boat": 5}
WAAS = sum(1 << (prn - 120) for prn in (131, 133, 135, 138))    # GPS.gov list of January 2026

NAV_STATUS, NAV_SBAS, NAV_AOP, NAV_SAT = (0x01, 0x03), (0x01, 0x32), (0x01, 0x60), (0x01, 0x35)
CFG_MSG, CFG_RATE, CFG_SBAS, CFG_NAVX5, CFG_NAV5, CFG_ITFM = ((0x06, i) for i in (0x01, 0x08, 0x16, 0x23, 0x24, 0x39))
MON_HW, MGA_DBD, MGA_INI, MGA_ACK = (0x0A, 0x09), (0x13, 0x80), (0x13, 0x40), (0x13, 0x60)

CHECK_S, LOOK_S, SAVE_S = 30, 5, 600        # settings, interference and status, satellite memory


def frame(kind, payload=b""):
    body = struct.pack("<BBH", *kind, len(payload)) + payload
    a = b = 0
    for v in body:
        a = (a + v) & 255
        b = (b + a) & 255
    return b"\xb5\x62" + body + bytes((a, b))


def split(buf):
    """Messages in what the chip sent, and what is left over. Damaged ones and other text are skipped."""
    out, i = [], 0
    while True:
        j = buf.find(b"\xb5\x62", i)
        if j < 0:
            return out, buf[-1:] if buf.endswith(b"\xb5") else b""
        if j + 8 > len(buf):
            return out, buf[j:]
        kind, n = (buf[j + 2], buf[j + 3]), buf[j + 4] | buf[j + 5] << 8
        if n > 4000:
            i = j + 2
            continue
        if j + 8 + n > len(buf):
            return out, buf[j:]
        payload = buf[j + 6:j + 6 + n]
        if frame(kind, payload) == buf[j:j + 8 + n]:
            out.append((kind, payload))
            i = j + 8 + n
        else:
            i = j + 2


class Picker:
    """Which mode fits what is going on. No clock of its own, so it can be tested."""

    def __init__(self):
        self.mode = "general"
        self.fast_until = 0         # recently at road speed: standing at a light is still driving
        self.slow_since = None

    def update(self, now, kmh=None, water=None, driving=False, walking=False, choice="auto"):
        """kmh: None if unknown; water: on the water by the offline coastline, None if unknown."""
        v = kmh or 0
        if v > 25 and not water or v > 45 and self.mode == "car":       # the second: over a long bridge
            self.fast_until = now + 600
        if choice in MODELS:
            mode = choice
        elif driving or now < self.fast_until:                  # before "on the water": the road may be a bridge or a ferry ramp
            mode = "car"
        elif water:
            mode = "boat"
        elif walking or 1.5 < v < 8:
            mode = "foot"
        else:
            mode = "general" if self.mode in ("boat", "car") else self.mode
        if mode == "boat" and v > 70 or mode == "foot" and v > 60:      # too fast for these: they would lose the position
            mode = "car"
        self.mode = mode
        return mode

    def hz(self, now, kmh):
        """5 updates a second on the move, 1 when slow or standing: saves power and work."""
        if (kmh or 0) > 10:
            self.slow_since = now
        return 5 if self.slow_since is not None and now - self.slow_since < 30 else 1


class Settings:
    """What the chip should be set to, and what to send when it isn't."""

    def __init__(self):
        self.model, self.hz = "general", 1
        self.now = {}               # kind -> what the chip last reported

    def polls(self):
        return [(CFG_NAV5, b""), (CFG_RATE, b""), (CFG_SBAS, b""), (CFG_NAVX5, b""), (CFG_ITFM, b""), (CFG_MSG, bytes(NAV_SAT))]

    def wrong(self):
        """(name, kind, payload) for every setting that differs from what we want."""
        out, got = [], self.now
        ms = 1000 // self.hz
        p = got.get(CFG_NAV5)
        if p and p[2] != MODELS[self.model]:
            out.append(("mode", CFG_NAV5, struct.pack("<HB", 1, MODELS[self.model]) + bytes(33)))
        # the satellite list is long: once a second is enough, or the serial line gets full
        rate, sat = got.get(CFG_RATE), got.get(CFG_MSG)
        steps = []
        if rate and struct.unpack_from("<HH", rate) != (ms, 1):
            steps.append(("speed", CFG_RATE, struct.pack("<HHH", ms, 1, 1)))
        if sat and len(sat) >= 8 and sat[3] != self.hz:
            steps.append(("satellite list", CFG_MSG, bytes(NAV_SAT) + bytes((self.hz,))))
        out += steps[::-1] if self.hz > 1 else steps
        p = got.get(CFG_SBAS)
        if p and p != self.sbas():
            out.append(("WAAS", CFG_SBAS, self.sbas()))
        p = got.get(CFG_NAVX5)
        if p and len(p) >= 40 and not p[27] & 1:
            out.append(("orbit prediction", CFG_NAVX5, p[:2] + struct.pack("<HI", 1 << 14, 0) + p[8:27] + b"\x01" + p[28:]))
        p = got.get(CFG_ITFM)
        if p and not p[3] & 0x80:
            out.append(("interference monitor", CFG_ITFM, p[:3] + bytes((p[3] | 0x80,)) + p[4:]))
        return out

    @staticmethod
    def sbas():
        return struct.pack("<BBBBI", 1, 3, 3, 0, WAAS)          # on; ranging and corrections; WAAS satellites only


def initial(lat, lon, alt, pos_m, when, time_s):
    """Messages that tell the chip roughly where and when it is."""
    t = time.gmtime(when)
    return [(MGA_INI, struct.pack("<BBBbHBBBBBBIH2xI", 0x10, 0, 0, -128, t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min,
                                  min(t.tm_sec, 59), 0, int(when % 1 * 1e9), int(time_s), 0)),
            (MGA_INI, struct.pack("<BB2xiiiI", 1, 0, round(lat * 1e7), round(lon * 1e7), round(alt * 100), int(pos_m * 100)))]


def save_memory(records, lat, lon, alt, when, path=MEMORY):
    head = json.dumps({"lat": lat, "lon": lon, "alt": alt, "ts": when, "n": len(records)}).encode()
    tmp = path + ".part"
    with open(tmp, "wb") as f:
        f.write(head + b"\n" + b"".join(frame(MGA_DBD, r) for r in records))
    os.replace(tmp, path)


def load_memory(path=MEMORY):
    """({lat, lon, alt, ts}, records), or None if there is none or it is damaged."""
    try:
        with open(path, "rb") as f:
            head = json.loads(f.readline())
            found = [p for k, p in split(f.read())[0] if k == MGA_DBD]
        return (head, found) if len(found) == head["n"] and head["ts"] > 0 else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def called(d):
    """What to call the receiver, from gpsd's words about it: "u-blox M8", "u-blox", "SiRF", or "" when it doesn't know either."""
    maker = d.get("driver") or ""
    if "u-blox" not in maker:
        return "" if maker in ("NMEA0183", "Generic NMEA", "NMEA") else maker
    m = re.search(r"HW 00([0-9A-F]{2})0000", d.get("subtype") or "")
    family = {"04": "5", "06": "6", "07": "7", "08": "M8", "0A": "M10", "19": "F9"}.get(m[1] if m else "")
    return f"u-blox {family}" if family else "u-blox"


class Chip(threading.Thread):
    """app-side: set .want(mode, hz) and .fix(...); read .hw, .status, .note. Never touches the chip in a test run."""

    def __init__(self, listen_only=None, memory=MEMORY):
        super().__init__(daemon=True)
        self.quiet = store.READONLY if listen_only is None else listen_only
        self.memory = memory
        self.set = Settings()
        self.path, self.name = None, ""
        self.sock = None
        self.hw = {}                # interference (0-255), monitor (0 unknown, 1 ok, 2 visible, 3 critical), antenna, when
        self.status = {}            # up_s: how long the chip has been running; ttff_s: how long the first fix took; waas
        self.last = None            # last good position: (lat, lon, alt, when)
        self.tries = {}
        self.note = ""
        self.helped = 0             # when the chip was last given its memory back
        self.changed = threading.Event()
        self.records, self.dump_at = None, 0
        self.saved_at = 0

    # ---------------- from the app
    def want(self, mode, hz):
        if (mode, hz) != (self.set.model, self.set.hz):
            self.set.model, self.set.hz = mode, hz
            self.tries.clear()
            self.changed.set()

    def fix(self, lat, lon, alt, acc):
        if acc is not None and acc < 30:
            self.last = (lat, lon, alt or 0.0, time.time())

    def refused(self):
        return [n for n, k in self.tries.items() if k >= 4]

    # ---------------- talking to the chip
    def send(self, kind, payload=b""):
        if self.sock and self.path and not self.quiet:
            data = frame(kind, payload)
            self.sock.sendall(b'?DEVICE={"path":"%s","hexdata":"%s"};\n' % (self.path.encode(), data.hex().encode()))
            return len(data)
        return 0

    def heard(self, kind, p):
        """One message from the chip."""
        now = time.time()
        if kind[0] == 0x06:
            if kind != CFG_MSG or tuple(p[:2]) == NAV_SAT:
                self.set.now[kind] = p
        elif kind == MON_HW and len(p) >= 60:
            self.hw = {"jam": p[45], "monitor": p[22] >> 2 & 3, "antenna": p[20], "noise": p[16] | p[17] << 8, "ts": now}
        elif kind == NAV_STATUS and len(p) >= 16:
            ttff, up = struct.unpack_from("<II", p, 8)
            was = self.status.get("up_s")
            self.status.update(up_s=up / 1000, ttff_s=ttff / 1000, fixed=bool(p[5] & 1), ts=now)
            if was is None and up < 600_000 or was is not None and up / 1000 < was - 5:         # it started again
                self.set.now.clear()
                self.tries.clear()
                self.changed.set()
                if not p[5] & 1:
                    self.give_back()
        elif kind == NAV_SBAS and len(p) >= 12:
            self.status["waas"] = p[4]
        elif kind == MGA_DBD and self.records is not None:
            self.records.append(p)
            self.dump_at = time.monotonic()

    def give_back(self):
        """The chip just started (the tablet slept): give it time, position and its own satellite data."""
        mem = load_memory(self.memory)
        now = time.time()
        if not mem or self.quiet:
            return
        head, records = mem
        age_h = max(0, now - head["ts"]) / 3600
        # the tablet may have been driven somewhere else while asleep
        for kind, p in initial(head["lat"], head["lon"], head["alt"], min(300_000, 1000 + age_h * 100_000), now, 5):
            self.send(kind, p)
            time.sleep(0.05)
        if age_h < 14 * 24:
            for p in records:
                time.sleep(self.send(MGA_DBD, p) / 2500)        # slower than the serial line, or some get lost
        self.helped = now

    def keep_memory(self):
        """Every ten minutes while there is a position: ask for the satellite data, then save it."""
        t = time.monotonic()
        if self.records is not None:
            if t - self.dump_at > 3:
                if len(self.records) >= 5 and self.last:
                    save_memory(self.records, *self.last[:3], time.time(), self.memory)
                    self.saved_at = time.time()
                self.records = None
        elif self.last and time.time() - self.last[3] < 5 and (not self.saved_at or time.time() - self.saved_at > SAVE_S):
            self.records, self.dump_at = [], t
            self.send(MGA_DBD)

    def correct(self):
        """Compare the settings and send what is wrong. Gives up on one the chip keeps refusing."""
        wrong = self.set.wrong()
        if len(self.set.now) == len(self.set.polls()):          # everything known: forget the tries of what is right now
            self.tries = {n: k for n, k in self.tries.items() if n in {w[0] for w in wrong}}
        for name, kind, payload in wrong:
            n = self.tries.get(name, 0)
            if n < 4:
                self.tries[name] = n + 1
                self.send(kind, payload)
                self.set.now.pop(kind, None)
                self.send(kind, bytes(NAV_SAT) if kind == CFG_MSG else b"")
        bad = self.refused()
        self.note = f"The chip doesn't accept: {', '.join(bad)}" if bad else ""

    def talk(self):
        buf, looked, checked, t0 = b"", 0, 0, time.monotonic()
        while True:
            try:
                data = self.sock.recv(65536)
                if not data:
                    return
                buf += data
            except TimeoutError:
                pass
            if not self.path:
                line = next((x for x in buf.split(b"\n")[:-1] if b'"DEVICES"' in x), None)
                if line:
                    known = json.loads(line).get("devices", [])
                    self.name = next((n for n in map(called, known) if n), "")
                    paths = [d["path"] for d in known if "u-blox" in d.get("driver", "")
                             or d.get("path", "").startswith("/dev/ttyS")]
                    self.path = min(paths, key=lambda p: not p.startswith("/dev/ttyS")) if paths else None
                    if not self.path:
                        return
                    self.sock.sendall(b'?WATCH={"enable":true,"json":false,"raw":2,"device":"%s"};\n' % self.path.encode())
                    buf = b""
                elif time.monotonic() - t0 > 10:
                    return
                continue
            found, buf = split(buf)
            for kind, p in found:
                self.heard(kind, p)
            t = time.monotonic()
            if self.quiet:
                continue
            if t - looked >= LOOK_S:
                looked = t
                for k in (MON_HW, NAV_STATUS, NAV_SBAS):
                    self.send(k)
            if t - checked >= CHECK_S or self.changed.is_set():
                self.changed.clear()
                checked = t
                for k, p in self.set.polls():
                    self.send(k, p)
            self.correct()
            self.keep_memory()

    def run(self):
        while True:
            try:
                with socket.create_connection(GPSD, timeout=5) as self.sock:
                    self.sock.settimeout(1)
                    self.path = None
                    self.sock.sendall(b'?DEVICES;\n')
                    self.talk()
            except (OSError, ValueError):
                pass
            self.sock = None
            time.sleep(5)

    def close(self):
        """The dashboard is closing: leave the chip in its general mode, which works everywhere."""
        self.set.model, self.set.hz = "general", 1
        try:
            for kind, p in ((CFG_NAV5, struct.pack("<HB", 1, 0) + bytes(33)), (CFG_RATE, struct.pack("<HHH", 1000, 1, 1)),
                            (CFG_MSG, bytes(NAV_SAT) + b"\x01")):
                self.send(kind, p)
        except OSError:
            pass
