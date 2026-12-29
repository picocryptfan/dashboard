"""Runs the real anchor watch against a fake GPS and checks that it alarms for every kind of failure.
Quiet: the siren is replaced by a silent sound and the speakers' volume isn't touched.
Run: python3 tests/test_anchor.py (about 25 seconds)"""
import importlib
import json
import os
import socket
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import anchor_watch as aw  # noqa: E402

LAT, LON = 43.9, -79.75


class FakeGPSD:
    """Speaks just enough of gpsd's protocol. mode: good, drift, frozen, nofix, silent, poor"""

    def __init__(self, port=0):
        self.mode = "good"
        self.s = socket.create_server(("127.0.0.1", port))
        self.port = self.s.getsockname()[1]
        self.open = []
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                c, _ = self.s.accept()
            except OSError:
                return
            self.open.append(c)
            threading.Thread(target=self.talk, args=(c,), daemon=True).start()

    def talk(self, c):
        n = 0
        try:
            c.sendall(b'{"class":"VERSION"}\nnot json\n[]\n')
            while True:
                n += 1
                m = {"class": "TPV", "mode": 3, "lat": LAT, "lon": LON, "eph": 4.0, "time": f"t{time.time()}"}
                if self.mode == "drift":
                    m["lat"] += 60 / 111200
                elif self.mode == "frozen":
                    m["time"] = "stuck"
                elif self.mode == "nofix":
                    m = {"class": "TPV", "mode": 1}
                elif self.mode == "poor":
                    m["eph"] = 200.0
                if self.mode != "silent":
                    c.sendall((json.dumps(m) + "\n").encode())
                time.sleep(0.1)
        except OSError:
            pass

    def die(self):
        for c in (self.s, *self.open):
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            c.close()


def stand_in():
    """Which position counts, without clock or files."""
    a, here, off = {"lat": LAT, "lon": LON, "radius_m": 40}, (LAT, LON), (LAT + 300 / 111200, LON)
    s = aw.StandIn()
    assert s.pick(a, None, {"phone": (100, *here, 5.0)}, 100)[1] == "", "never compared with our own: it could lie ashore"
    assert s.pick({**a, "from": "phone"}, None, {"phone": (100, *here, 5.0)}, 100)[1] == "phone", "the anchor was set with it"
    s.pick(a, (101, *here, 4.0), {"phone": (101, *off, 5.0)}, 101)
    assert s.pick({**a, "from": "phone"}, None, {"phone": (102, *here, 5.0)}, 102)[1] == "", "it was somewhere else"
    s.pick(a, (103, *here, 4.0), {"phone": (103, *here, 5.0), "radio": (103, *here, 5.0)}, 103)
    old = (103, *here, 4.0)
    assert s.pick(a, old, {"phone": (110, *here, 5.0)}, 110) == (old, ""), "ours isn't lost yet"
    assert s.pick(a, old, {"phone": (120, *here, 5.0), "radio": (120, *here, 5.0)}, 120)[1] == "phone"
    assert s.pick(a, old, {"phone": (121, *here, 90.0), "radio": (121, *here, 5.0)}, 121)[1] == "radio", "the phone is too inaccurate"
    assert s.pick(a, old, {"phone": (200, *here, 5.0)}, 200)[1] == "", "silent for over a minute: it may have gone ashore"
    for bad in ('{"phone": [1, 2]}', '{"phone": ["x", 1, 2, 3]}', '[1]', '{"phone": [NaN, 1, 2, 3]}', '{"boat": [1, 1, 2, 3]}', "{"):
        with open(aw.OTHERS, "w") as f:
            f.write(bad)
        assert aw.read_others() == {}, bad
    os.unlink(aw.OTHERS)


def main():
    d = tempfile.mkdtemp()
    for name in ("ANCHOR", "SILENCE", "STATUS", "SOUND", "OTHERS"):
        setattr(aw, name, f"{d}/{name.lower()}")
    stand_in()
    aw.GPS_LOST_S, aw.DRAG_S, aw.POOR_GPS_S = 2, 0.5, 1
    sounded = []
    aw.Siren.play_once = lambda self: (sounded.append(time.monotonic()), time.sleep(0.1))
    aw.Siren.restore = lambda self: None
    aw.Popup.show = lambda self, state, msg: None
    aw.battery = lambda: batt
    batt = (80, False)
    g = FakeGPSD()
    aw.GPSD = ("127.0.0.1", g.port)
    aw.signal.signal = lambda *a: None
    json.dump({"lat": LAT, "lon": LON, "radius_m": 40}, open(aw.ANCHOR, "w"))
    result = []
    t = threading.Thread(target=lambda: result.append(aw.watch()), daemon=True)
    t.start()

    def status():
        return json.load(open(aw.STATUS))

    def expect(state, sound, within=7):
        end = time.monotonic() + within
        while time.monotonic() < end:
            time.sleep(0.2)
            try:
                s = status()
            except (OSError, ValueError):
                continue
            quiet = not sounded or time.monotonic() - sounded[-1] > 1.3
            if s["state"] == state and quiet != sound:
                print(f"  ok: {state:8} {'ALARM' if sound else 'quiet'}  {s['msg']}")
                return
        raise AssertionError(f"wanted {state} sound={sound}, got {status()} (sounded {len(sounded)}x)")

    expect("ok", False)
    for mode, state in (("drift", "drag"), ("nofix", "nogps"), ("frozen", "nogps"), ("silent", "nogps"),
                        ("poor", "poor")):
        g.mode = mode
        expect(state, True)
        g.mode = "good"
        expect("ok", False)
    batt = (12, False)
    expect("battery", True)
    batt = (12, True)
    expect("ok", False)
    # silencing works, runs out, and never hides the next problem
    g.mode = "drift"
    expect("drag", True)
    aw.silence(3)
    expect("drag", False, 3)
    expect("drag", True)
    aw.write(aw.SILENCE, "9e99")
    expect("drag", True)
    g.mode = "good"
    expect("ok", False)
    assert not os.path.exists(aw.SILENCE)
    # damaged anchor file: keeps watching the anchor it already knows
    open(aw.ANCHOR, "w").write("{half a fi")
    g.mode = "drift"
    expect("drag", True)
    json.dump({"lat": LAT, "lon": LON, "radius_m": 40}, open(aw.ANCHOR, "w"))
    g.mode = "good"
    expect("ok", False)
    # the phone stands in: it agreed with our own until that was lost
    phone = [LAT, LON]
    sending = threading.Event()
    sending.set()

    def tell():
        while True:
            if sending.is_set():
                aw.write(aw.OTHERS, json.dumps({"phone": [time.monotonic(), *phone, 5.0]}))
            time.sleep(0.1)
    threading.Thread(target=tell, daemon=True).start()
    time.sleep(1.5)
    n = len(sounded)
    for mode in ("nofix", "poor", "silent"):
        g.mode = mode
        time.sleep(3.5)
        assert status()["state"] == "ok" and status()["by"] == "phone" and "phone" in status()["msg"], (mode, status())
        g.mode = "good"
        time.sleep(1.2)
        assert status()["by"] == ""
    assert len(sounded) == n, "it sounded although the phone stood in"
    g.mode = "nofix"
    time.sleep(3)
    phone[0] += 60 / 111200                     # the boat drags, and only the phone sees it
    expect("drag", True)
    phone[0] = LAT
    expect("ok", False)
    sending.clear()                             # and now the phone falls silent too
    expect("nogps", True)
    g.mode = "good"
    sending.set()
    expect("ok", False)
    phone[0] += 200 / 111200                    # a phone that is ashore while ours works: no alarm, and it never stands in
    time.sleep(1.5)
    expect("ok", False)
    g.mode = "nofix"
    time.sleep(2.8)     # until ours is too old to compare with
    phone[0] = LAT
    expect("nogps", True)
    g.mode = "good"
    expect("ok", False)
    # gpsd dies, then comes back
    sending.clear()
    port = g.port
    g.die()
    expect("nogps", True)
    g = FakeGPSD(port)
    expect("ok", False, 10)
    # raising the anchor ends the watch normally
    os.unlink(aw.ANCHOR)
    t.join(4)
    assert result == [0], result
    print("anchor watch: all passed")


def whose_battery():
    """This device's own, on any computer, with and without battery.py."""
    real = aw.battery
    with tempfile.TemporaryDirectory() as d:
        def there(name, **files):
            os.makedirs(f"{d}/{name}", exist_ok=True)
            for k, v in files.items():
                with open(f"{d}/{name}/{k}", "w") as f:
                    f.write(v + "\n")
        there("AA_mouse", type="Battery", scope="Device", capacity="4", status="Discharging")
        for module in (importlib.import_module("battery"), None):           # None: it can't be imported
            sys.modules["battery"] = module
            there("CMB0", type="Battery", capacity="57", status="Discharging")
            there("ucsi-1", type="USB", online="0")
            assert real(d) == (57, False), (module, real(d))
            there("CMB0", capacity="12", status="Charging")
            there("ucsi-1", online="1")                                     # a charger on a USB-C plug is one too
            assert real(d) == (12, True), (module, real(d))
        sys.modules.pop("battery")
        assert real(d + "/nothing")[0] is None                              # a computer without a battery: no alarm about it


if __name__ == "__main__":
    whose_battery()
    main()
