"""The GPS helpers: chip settings against a pretend chip, the choice of mode, the trust checks and the averaging.
Never talks to the real receiver. Run: python3 tests/test_gps.py"""
import os
import random
import socket
import struct
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import gpschip as gc  # noqa: E402
import gpstrust as gt  # noqa: E402

LAT, LON = 43.9, -79.75


class FakeChip:
    """A pretend gpsd with a u-blox behind it: remembers settings, answers questions, can refuse one or restart."""

    def __init__(self):
        self.refuse, self.memory, self.log = set(), [bytes([i]) * 40 for i in range(12)], []
        self.restart()
        self.s = socket.create_server(("127.0.0.1", 0))
        threading.Thread(target=self.serve, daemon=True).start()

    def restart(self):
        self.t0, self.fixed = time.time(), False
        self.cfg = {gc.CFG_NAV5: struct.pack("<HBB", 0xFFFF, 0, 3) + bytes(32), gc.CFG_RATE: struct.pack("<HHH", 1000, 1, 1),
                    gc.CFG_SBAS: struct.pack("<BBBBI", 1, 3, 3, 0, 0x6A251), gc.CFG_NAVX5: bytes(40),
                    gc.CFG_ITFM: struct.pack("<II", 0x2D62ACF3, 0x31E), gc.CFG_MSG: bytes(gc.NAV_SAT) + bytes((0, 1, 0, 0, 0, 0))}
        self.given = []

    def serve(self):
        while True:
            c, _ = self.s.accept()
            threading.Thread(target=self.talk, args=(c,), daemon=True).start()

    def answer(self, kind, p):
        if kind in self.cfg:
            if len(p) == (2 if kind == gc.CFG_MSG else 0):
                return gc.frame(kind, self.cfg[kind])
            self.log.append(kind)
            if kind in self.refuse:
                return gc.frame((5, 0), bytes(kind))
            if kind == gc.CFG_NAV5:
                self.cfg[kind] = self.cfg[kind][:2] + p[2:3] + self.cfg[kind][3:]
            elif kind == gc.CFG_MSG:
                self.cfg[kind] = p[:2] + bytes((0, p[2], 0, 0, 0, 0))
            else:
                self.cfg[kind] = p
            return gc.frame((5, 1), bytes(kind))
        if kind == gc.MON_HW:
            return gc.frame(kind, bytes(20) + bytes((2, 1, 1 << 2)) + bytes(22) + b"\xcf" + bytes(14))
        if kind == gc.NAV_STATUS:
            return gc.frame(kind, bytes((0, 0, 0, 0, 3, int(self.fixed), 0, 0)) + struct.pack("<II", 9000, int((time.time() - self.t0) * 1000)))
        if kind == gc.MGA_DBD and not p:
            return b"".join(gc.frame(kind, r) for r in self.memory) + gc.frame(gc.MGA_ACK, bytes(8))
        if kind in (gc.MGA_DBD, gc.MGA_INI):
            self.given.append((kind, p))
        return b""

    def talk(self, c):
        buf = b""
        try:
            c.sendall(b'{"class":"DEVICES","devices":[{"class":"DEVICE","path":"/dev/fake","driver":"u-blox"}]}\r\n')
            while True:
                buf += c.recv(65536)
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if b"hexdata" in line:
                        assert b'"/dev/fake"' in line
                        for kind, p in gc.split(bytes.fromhex(line.split(b'"hexdata":"')[1].split(b'"')[0].decode()))[0]:
                            c.sendall(b"noise\xb5" + self.answer(kind, p))
        except OSError:
            pass


def until(cond, secs=8):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_frames():
    f = gc.frame(gc.MON_HW)
    assert f.hex() == "b5620a0900001343", f.hex()
    bad = bytearray(gc.frame(gc.NAV_STATUS, bytes(16)))
    bad[9] ^= 1
    got, rest = gc.split(b'{"x":1}\n' + bytes(bad) + gc.frame(gc.MON_HW, bytes(60)) + f[:5])
    assert [k for k, _ in got] == [gc.MON_HW] and rest == f[:5], (got, rest)
    t, pos = gc.initial(LAT, LON, 12.5, 1000, 1798211000.25, 5)
    assert len(t[1]) == 24 and len(pos[1]) == 20 and struct.unpack_from("<ii", pos[1], 4) == (439000000, -797500000)
    assert struct.unpack_from("<HBBBBB", t[1], 4) == time.gmtime(1798211000)[:6]


def test_memory_file():
    p = os.path.join(tempfile.mkdtemp(), "m.bin")
    assert gc.load_memory(p) is None
    recs = [os.urandom(random.randint(12, 164)) for _ in range(70)]
    gc.save_memory(recs, LAT, LON, 3.0, 1000.0, p)
    head, got = gc.load_memory(p)
    assert got == recs and head["lat"] == LAT
    data = open(p, "rb").read()
    open(p, "wb").write(data[:-30])
    assert gc.load_memory(p) is None, "a cut-off file must not be used"


def test_chip_is_set_and_kept_so():
    fake = FakeChip()
    gc.GPSD, gc.CHECK_S, gc.LOOK_S = ("127.0.0.1", fake.s.getsockname()[1]), 0.5, 0.2
    c = gc.Chip(listen_only=False, memory=os.path.join(tempfile.mkdtemp(), "m.bin"))
    gc.save_memory(fake.memory, LAT, LON, 5, time.time() - 3600, c.memory)
    fake.refuse = {gc.CFG_ITFM}
    c.want("car", 5)
    c.start()
    right = lambda: (fake.cfg[gc.CFG_NAV5][2], fake.cfg[gc.CFG_RATE][:2], fake.cfg[gc.CFG_MSG][3]) == (4, b"\xc8\x00", 5)  # noqa: E731
    assert until(right), fake.cfg
    assert until(lambda: fake.cfg[gc.CFG_SBAS] == gc.Settings.sbas() and fake.cfg[gc.CFG_NAVX5][27] == 1)
    assert fake.cfg[gc.CFG_NAVX5][2:4] == b"\x00\x40", "only the orbit prediction may be touched"
    assert until(lambda: c.refused() == ["interference monitor"]), c.tries
    assert until(lambda: c.hw.get("jam") == 0xCF and c.hw["monitor"] == 1 and c.hw["antenna"] == 2), c.hw
    # it was just switched on, so it gets the time, the place and its satellite data back
    assert until(lambda: len(fake.given) >= 14), len(fake.given)
    assert [k for k, _ in fake.given[:2]] == [gc.MGA_INI] * 2 and [p for k, p in fake.given[2:14]] == fake.memory
    # with a good position the memory is saved again
    fake.fixed, fake.memory = True, fake.memory + [b"new" * 10]
    c.fix(LAT, LON, 7, 4)
    assert until(lambda: len(gc.load_memory(c.memory)[1]) == 13, 9), len(gc.load_memory(c.memory)[1])
    # the tablet slept: everything is forgotten, and must come back
    time.sleep(3)
    sent = len(fake.log)
    fake.restart()
    assert until(lambda: right() and len(fake.given) >= 15), (fake.cfg, len(fake.given))
    assert until(lambda: c.refused() == ["interference monitor"]), c.tries      # it tries that one four times again
    n = len(fake.log)
    time.sleep(1.5)
    assert len(fake.log) == n > sent, "no more sending once everything is right"
    c.want("boat", 1)
    assert until(lambda: fake.cfg[gc.CFG_NAV5][2] == 5 and fake.cfg[gc.CFG_RATE][:2] == b"\xe8\x03" and fake.cfg[gc.CFG_MSG][3] == 1)
    c.close()
    assert until(lambda: fake.cfg[gc.CFG_NAV5][2] == 0), "closing leaves the mode that works everywhere"


def test_a_test_copy_never_touches_the_chip():
    fake = FakeChip()
    gc.GPSD = ("127.0.0.1", fake.s.getsockname()[1])
    c = gc.Chip(listen_only=True)
    c.want("boat", 5)
    c.start()
    time.sleep(1.5)
    c.close()
    assert not fake.log and not fake.given


def test_modes():
    p = gc.Picker()
    assert p.update(0, 0) == "general"
    assert p.update(10, 5, water=False) == "foot"
    assert p.update(20, 50, water=False) == "car"
    assert p.update(60, 0, water=False) == "car", "waiting at a light"
    assert p.update(300, 60, water=True) == "car" and p.update(1200, 60, water=True) == "car", "on a long bridge"
    assert p.update(2000, 12, water=True) == "boat"
    assert p.update(2020, 85, water=True) == "car", "boat mode gives no position above 90 km/h"
    assert p.update(2030, 0, water=False) == "general"
    assert p.update(2040, 110, choice="boat", water=False) == "car" and p.update(2050, 110, choice="foot", water=False) == "car"
    assert p.update(3000, 3, choice="boat") == "boat"
    assert p.hz(0, 3) == 1 and p.hz(5, 40) == 5 and p.hz(20, 0) == 5 and p.hz(60, 0) == 1


def drive(t, start=0, secs=60, kmh=100, hz=1, noise=3, acc=5):
    """Along a road to the north; returns the time and place it got to."""
    lat = LAT
    for i in range(int(secs * hz)):
        now = start + i / hz
        lat = LAT + kmh / 3.6 * (now - start) / 111_320
        t.fix(now, lat + random.gauss(0, noise) / 111_320, LON, kmh / 3.6, acc, f"g{now}")
        assert t.verdict(now)[0] == "good", (now, t.verdict(now))
    return now, lat


def test_trust():
    random.seed(1)
    for hz, kmh in ((1, 100), (5, 100), (1, 0), (5, 30)):
        t = gt.Trust()
        assert t.verdict(0)[0] == "none"
        now, lat = drive(t, hz=hz, kmh=kmh)
        t.fix(now + 1, lat + 0.01, LON, kmh / 3.6, 5, "jump")
        assert t.verdict(now + 1)[0] == "doubtful" and "jumped" in t.verdict(now + 1)[1][0], (hz, kmh, t.verdict(now + 1))
        assert t.verdict(now + 40)[0] == "none", "nothing heard for a while"
    t = gt.Trust()
    now, lat = drive(t, kmh=0)
    for i in range(8):                                          # the same position over and over
        t.fix(now + 1 + i, lat, LON, 0, 5, "stuck")
    assert t.verdict(now + 8) == ("doubtful", ["the position is frozen"]), t.verdict(now + 8)
    t = gt.Trust()                                              # pulled away slowly while it says it stands still
    for i in range(40):
        t.fix(i, LAT + i * 8 / 111_320, LON, 0.1, 5, f"g{i}")
    assert t.verdict(39)[0] == "doubtful", t.verdict(39)
    t = gt.Trust()
    for i in range(30):
        t.fix(i, LAT, LON, 0, 5, f"g{i}", clock=3600 if i > 20 else 0.1, height=30, ground=20)
    assert "clock" in t.verdict(29)[1][0]
    t = gt.Trust()
    for i in range(30):
        t.fix(i, LAT, LON, 0, 5, f"g{i}", height=900, ground=20)
    assert "height" in t.verdict(29)[1][0]
    t = gt.Trust()
    for i in range(20):
        t.fix(i, LAT, LON, 0, 5, f"g{i}")
        t.compare(i, (LAT, LON), 5, (LAT + (0.0001 if i < 10 else 0.003), LON, 5))
        assert t.verdict(i)[0] == ("good" if i < 14 else "doubtful"), (i, t.verdict(i))
    # weak, not wrong
    t = gt.Trust()
    now, _ = drive(t, kmh=0)
    t.sats({"hdop": 1.0, "satellites": [{"used": i < 4, "ss": 35} for i in range(9)]})
    assert t.verdict(now) == ("weak", ["only 4 satellites"])
    t.sats({"hdop": 1.0, "satellites": [{"used": True, "ss": 35} for i in range(9)]})
    assert t.verdict(now)[0] == "good"
    for i in range(200):                                        # normal here: around 200, with single low readings
        t.hardware({"jam": 120 if i % 9 == 0 else random.randint(190, 215), "monitor": 1, "antenna": 2, "ts": i})
        assert t.verdict(now)[0] == "good", i
    t = gt.Trust()
    now, _ = drive(t, kmh=0)
    for i in range(60):
        t.hardware({"jam": random.randint(40, 80) if i < 55 else 180, "monitor": 1, "antenna": 2, "ts": i})
    assert t.verdict(now)[1] == ["more radio interference than usual"]
    t.hardware({"jam": 60, "monitor": 3, "antenna": 2, "ts": 99})
    assert t.verdict(now + 60) == ("none", ["strong radio interference"])


def test_average():
    random.seed(2)
    a = gt.Average(60)
    assert a.result() is None
    for i in range(60):
        stray = 80 if i in (20, 21, 40) else 0
        a.add(i, LAT + (random.gauss(0, 3) + stray) / 111_320, LON + random.gauss(0, 3) / 76_600, 5)
    lat, lon, spread = a.result()
    off = ((lat - LAT) * 111_320, (lon - LON) * 76_600)
    assert abs(off[0]) < 1.2 and abs(off[1]) < 1.2 and 2 < spread < 7, (off, spread)
    assert a.progress(30) == 0.5 and a.progress(99) == 1


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("GPS tests: all passed")
