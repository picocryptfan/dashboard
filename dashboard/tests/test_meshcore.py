"""MeshCore beside Meshtastic, with a pretended radio on a pretended cable: who gets which radio, nodes, channels, messages, and that nothing is sent by itself."""
import json
import os
import pty
import struct
import subprocess
import sys
import tempfile
import threading
import time
import tty
import types

TOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, TOP)
os.environ["XDG_RUNTIME_DIR"] = tempfile.mkdtemp()      # the locks of the radios: other tests run at the same time
import meshport  # noqa: E402

PY = f"{TOP}/venv-mesh/bin/python"
ANNA, HILL = bytes(range(1, 33)), bytes(range(101, 133))


def name(text, size):
    return text.encode().ljust(size, b"\0")


def contact(key, kind, who, lat, lon, hops, at):
    return key + bytes([kind, 0, hops]) + bytes(64) + name(who, 32) + struct.pack("<IiiI", at, round(lat * 1e6), round(lon * 1e6), at)


class Radio(threading.Thread):
    """A MeshCore companion on a cable. asked: every command it got, by its number."""
    def __init__(self, language="meshcore"):
        super().__init__(daemon=True)
        self.mine, other = pty.openpty()
        tty.setraw(other)
        self.port, self.other = os.ttyname(other), other
        self.language, self.asked, self.waiting, self.answers = language, [], [], True
        self.clock = int(time.time())
        self.start()

    def tell(self, frame):
        os.write(self.mine, b">" + len(frame).to_bytes(2, "little") + frame)

    def run(self):
        got = b""
        while True:
            try:
                got += os.read(self.mine, 4096)
            except OSError:
                return
            if self.language != "meshcore":
                os.write(self.mine, b"\x94\xc3\x00\x04text >\x01")
                got = b""
            while len(got) >= 3 and len(got) >= 3 + int.from_bytes(got[1:3], "little"):
                n = int.from_bytes(got[1:3], "little")
                frame, got = got[3:3 + n], got[3 + n:]
                self.asked.append(frame)
                self.answer(frame)

    def answer(self, f):
        c, now = f[0], int(time.time())
        if c == 1:          # who are you
            self.tell(b"\x05\x01\x16\x16" + bytes(range(201, 233)) + struct.pack("<ii", 43_650_000, -79_380_000) + bytes(4)
                      + struct.pack("<II", 910525, 62500) + bytes([7, 5]) + b"Truck")
        elif c == 5:        # the time
            self.tell(b"\x09" + struct.pack("<I", self.clock))
        elif c == 6:
            self.clock = struct.unpack("<I", f[1:5])[0]
            self.tell(b"\x00")
        elif c == 22:       # what are you
            self.tell(b"\x0d\x08\x32\x03" + bytes(4) + name("1 Dec 2026", 12) + name("Made-up board", 40) + name("v1", 20))
        elif c == 31:       # a channel, with its key
            self.tell(b"\x12" + f[1:2] + name({0: "Public", 2: "#boats"}.get(f[1], ""), 32) + b"\xaa" * 16)
        elif c == 4:        # everybody it knows
            self.tell(b"\x02" + struct.pack("<I", 2))
            self.tell(b"\x03" + contact(ANNA, 1, "Anna", 43.7, -79.4, 1, now - 300))
            self.tell(b"\x03" + contact(HILL, 2, "Hill repeater", 0, 0, 255, now - 86400 * 5))
            self.tell(b"\x04" + struct.pack("<I", now))
        elif c == 10:       # the next message
            self.tell(self.waiting.pop(0) if self.waiting else b"\x0a")
        elif c == 3:        # to a channel
            self.tell(b"\x00")
        elif c == 2:        # to a person; it tells when it arrived
            self.tell(b"\x06\x00" + b"\x11\x22\x33\x44" + struct.pack("<I", 100))
            if self.answers:
                self.tell(b"\x82" + b"\x11\x22\x33\x44" + struct.pack("<I", 80))
        elif c == 7:
            self.tell(b"\x00")
        else:
            self.tell(b"\x01\x01")

    def person(self, text, at):
        self.waiting.append(b"\x10" + bytes([26, 0, 0]) + ANNA[:6] + b"\x00\x00" + struct.pack("<I", at) + text.encode())

    def channel(self, text, at):
        self.waiting.append(b"\x11" + bytes([12, 0, 0, 2, 1, 0]) + struct.pack("<I", at) + text.encode())


class Bridge:
    def __init__(self, *args, env=None):
        self.p = subprocess.Popen([PY, "-I", f"{TOP}/meshcorebridge.py", *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1, env=env)
        self.got = []
        threading.Thread(target=lambda: [self.got.append(json.loads(x)) for x in self.p.stdout], daemon=True).start()

    def wait(self, ok, what, limit=20):
        end = time.time() + limit
        while time.time() < end:
            r = next((m for m in list(self.got) if ok(m)), None)
            if r:
                return r
            time.sleep(0.05)
        self.p.kill()
        raise AssertionError(f"{what}: {self.got[-6:]} {self.p.stderr.read()[-800:]}")

    def order(self, **c):
        self.p.stdin.write(json.dumps(c) + "\n")
        self.p.stdin.flush()


def board(device, vid=0x239A, product="WisCore RAK4631 Board"):
    return types.SimpleNamespace(device=device, vid=vid, product=product, manufacturer=None)


def refused(ports, **kw):
    try:
        meshport.choose(ports, **kw)
    except RuntimeError as e:
        return str(e)
    raise AssertionError("one was chosen")


def test_each_network_gets_its_own_radio():
    a, b = board("/dev/ttyACM0"), board("/dev/ttyACM1")
    core = {"/dev/ttyACM1"}.__contains__
    one, lock1 = meshport.choose([a, b], "MeshCore", True, core)
    two, lock2 = meshport.choose([a, b], "Meshtastic", True, core)
    assert (one, two) == ("/dev/ttyACM1", "/dev/ttyACM0")
    assert "used by MeshCore" in refused([b], who="Meshtastic", both=True, asks=core)
    meshport.let_go(lock1), meshport.let_go(lock2)
    assert "is a MeshCore radio" in refused([b], who="Meshtastic", both=True, asks=core)
    assert "doesn't answer as a MeshCore radio" in refused([a], who="MeshCore", asks=core)
    never = []
    assert "type that as the device" in refused([board("/dev/ttyUSB0", 0x10C4, "CP2102")], who="MeshCore", asks=never.append) and not never, "an unknown cable was opened"


def test_the_question_itself():
    core, other = Radio(), Radio("meshtastic")
    assert meshport.speaks_meshcore(core.port, 3) and not meshport.speaks_meshcore(other.port, 1.5)
    assert {f[0] for f in core.asked} == {1}, "more was asked than who it is"
    assert not meshport.is_hello_back(b"noise >\x05\x00\x05 noise") and not meshport.is_hello_back(b">\x40\x00\x05 too short")


def test_a_whole_conversation():
    r = Radio()
    r.clock = 1_700_000_000                         # started in the past, as such radios do
    r.person("Are you there?", int(time.time()) - 600)
    r.channel("Bob: fog at the pier", 5)            # this one has no idea of the time
    b = Bridge(r.port)
    assert b.wait(lambda m: m.get("text") == "connected", "connecting")["me"] == "Truck"
    assert b.wait(lambda m: m["ev"] == "channels", "channels")["channels"] == [{"id": "mc#0", "name": "Public"}, {"id": "mc#2", "name": "#boats"}]
    nodes = {n["long"]: n for n in b.wait(lambda m: m["ev"] == "nodes", "nodes")["nodes"]}
    anna, hill = nodes["Anna"], nodes["Hill repeater"]
    assert nodes["Truck"]["me"] and (anna["lat"], anna["lon"], anna["hops"], anna["kind"]) == (43.7, -79.4, 1, "")
    assert hill["lat"] is None and hill["hops"] is None and hill["kind"] == "repeater", hill
    p = b.wait(lambda m: m["ev"] == "text" and m["frm"] == anna["id"], "the message that waited")
    assert p["text"] == "Are you there?" and p["to"] == nodes["Truck"]["id"] and p["snr"] == 6.5 and 590 < time.time() - p["ts"] < 640
    c = b.wait(lambda m: m["ev"] == "text" and m["to"] == "mc#2", "the channel's message")
    assert (c["frm"], c["text"]) == ("Bob", "fog at the pier") and time.time() - c["ts"] < 30
    assert abs(r.clock - time.time()) < 30, "the radio's clock stayed in the past"
    assert not {f[0] for f in r.asked} & {2, 3, 7, 25, 65}, "it sent something by itself"
    r.person("Second", int(time.time()))
    r.tell(b"\x83")                                 # the radio says that something came
    b.wait(lambda m: m.get("text") == "Second", "a message that comes later")

    b.order(cmd="send", text="Here", to=anna["id"], mid=7)
    assert b.wait(lambda m: m["ev"] == "sent" and m["mid"] == 7, "sending")["ok"] is None
    assert b.wait(lambda m: m["ev"] == "ack", "the confirmation") == {"ev": "ack", "mid": 7, "ok": True}
    r.answers = False
    b.order(cmd="send", text="Still there?", to=anna["id"], mid=8)
    assert b.wait(lambda m: m["ev"] == "ack" and m["mid"] == 8, "no confirmation")["ok"] is False
    b.order(cmd="send", text="Hello all", to="mc#2", mid=9)
    b.wait(lambda m: m["ev"] == "sent" and m["to"] == "mc#2", "sending to a channel")
    assert next(f for f in r.asked if f[0] == 3)[2] == 2 and next(f for f in r.asked if f[0] == 3)[7:] == b"Hello all"
    b.order(cmd="send", text="x", to="mc:ffffffffffff")
    b.wait(lambda m: m["ev"] == "send_failed", "an unknown person")
    assert 7 not in {f[0] for f in r.asked}
    b.order(cmd="advert")
    b.wait(lambda m: m["ev"] == "said", "announcing")
    assert [f for f in r.asked if f[0] == 7] == [b"\x07\x01"]
    assert "aaaa" not in json.dumps(b.got) and "\\xaa" not in json.dumps(b.got), "the key of a channel came out"
    b.p.stdin.close()
    assert b.p.wait(5) == 0, "it doesn't end with the dashboard"


class Bluetooth:
    """A message bus of its own with a made-up Bluetooth system on it."""
    def __init__(self, port, pin, *names):
        self.dir = tempfile.TemporaryDirectory(dir="/tmp")
        d = self.dir.name
        with open(f"{d}/bus.conf", "w") as f:
            f.write(f"""<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>system</type><listen>unix:path={d}/bus</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>""")
        self.daemon = subprocess.Popen(["dbus-daemon", f"--config-file={d}/bus.conf", "--nofork"], stderr=subprocess.DEVNULL)
        self.env = {**os.environ, "DBUS_SYSTEM_BUS_ADDRESS": f"unix:path={d}/bus"}
        for _ in range(50):
            if os.path.exists(f"{d}/bus"):
                break
            time.sleep(0.1)
        self.p = subprocess.Popen([PY, "-I", f"{TOP}/tests/pretend_bluez.py", port, str(pin), *names], stdout=subprocess.PIPE, text=True, env=self.env)
        self.said = []
        threading.Thread(target=lambda: [self.said.append(x.strip()) for x in self.p.stdout], daemon=True).start()
        for _ in range(100):
            if self.said:
                return
            time.sleep(0.1)
        raise AssertionError("the made-up Bluetooth didn't start")

    def end(self):
        self.p.kill(), self.daemon.kill()
        self.p.wait(), self.daemon.wait()
        self.dir.cleanup()


def test_what_is_typed_for_bluetooth():
    b = meshport.bluetooth
    assert b("bluetooth") == b("BLE ") == ("", "") and b("Bluetooth 123456") == ("", "123456") and b("bt: Truck radio 000111") == ("Truck radio", "000111")
    assert b("bluetooth AA:BB:CC:DD:EE:01") == ("AA:BB:CC:DD:EE:01", "") and b("auto") is b("tcp:10.0.0.2") is b("/dev/ttyACM0") is b("blender") is None
    assert meshport.bare("bluetooth Truck 123456") == "bluetooth Truck" and meshport.bare("bluetooth 123456") == "bluetooth" and meshport.bare("tcp:10.0.0.2") == "tcp:10.0.0.2"
    heard = [("AA:01", "MeshCore-Truck"), ("AA:02", "Headphones"), ("AA:03", "MeshCore-Boat")]
    choose = meshport.choose_heard
    assert choose(heard[:2]) == heard[0] and choose(heard, "boat") == heard[2] and choose(heard, "aa:01") == heard[0]
    for h, who, word in ((heard, "", "MeshCore-Boat, MeshCore-Truck"), (heard[1:2], "", "no MeshCore radio heard"), (heard, "Hill", "no radio called Hill")):
        try:
            choose(h, who)
            raise AssertionError(f"one was chosen for {who!r}")
        except RuntimeError as e:
            assert word in str(e), e


def test_over_bluetooth():
    r = Radio()
    air = Bluetooth(r.port, 424242, "MeshCore-Truck", "Headphones")
    try:
        b = Bridge("bluetooth", env=air.env)
        b.wait(lambda m: "wants its PIN" in m.get("text", ""), "a radio without its PIN", 25)
        b.p.kill()
        b = Bridge("bluetooth", env={**air.env, "MESH_PIN": "111111"})
        b.wait(lambda m: "turned the PIN down" in m.get("text", ""), "a wrong PIN", 25)
        b.p.kill()
        assert not r.asked, "the radio was asked something before it was paired"
        b = Bridge("bluetooth", env={**air.env, "MESH_PIN": "424242"})
        assert b.wait(lambda m: m.get("text") == "connected", "connecting", 40)["me"] == "Truck"
        assert any(m["ev"] == "paired" for m in b.got) and "424242" not in json.dumps(b.got), "the PIN came out"
        nodes = {n["long"]: n for n in b.wait(lambda m: m["ev"] == "nodes", "nodes")["nodes"]}
        r.person("In the air", int(time.time()))
        r.tell(b"\x83")
        assert b.wait(lambda m: m.get("text") == "In the air", "a message")["frm"] == nodes["Anna"]["id"]
        b.order(cmd="send", text="Hello", to="mc#2", mid=3)
        b.wait(lambda m: m["ev"] == "sent" and m["mid"] == 3, "sending")
        before = air.said.count("let go")
        b.p.terminate()                             # as the dashboard ends it
        assert b.p.wait(5) == 0 and [time.sleep(0.3)] and air.said.count("let go") > before, "the radio stayed connected, and nobody would find it again"
        b = Bridge("bluetooth", "both", env=air.env)                # paired: without a PIN from now on
        b.wait(lambda m: m.get("text") == "connected", "connecting again", 40)
        b.p.kill()                                  # it crashes: the radio is still connected, and is found all the same
        b.p.wait()
        b = Bridge("bluetooth truck", env=air.env)
        b.wait(lambda m: m.get("text") == "connected", "a radio that is still connected", 40)
        b.p.stdin.close()
        assert b.p.wait(5) == 0
    finally:
        air.end()


def test_both_in_one_list():
    import mesh
    mesh.LOG = "/dev/null"
    said = []
    app = types.SimpleNamespace(settings={"mesh_on": True, "meshcore_on": True}, on_mesh_text=said.append, on_mesh_failed=said.append, toast=said.append)
    mesh.GLib.idle_add = lambda f, *a: f(*a)
    mesh.store.write_json = lambda *_: None
    m = mesh.Mesh(app)
    m.messages = []
    tastic, core = m.nets["meshtastic"], m.nets["meshcore"]
    now = time.time()
    tastic.take({"ev": "nodes", "nodes": [{"id": "!1", "long": "Me", "me": True}, {"id": "!2", "long": "Carl", "lat": 43.6, "lon": -79.4, "heard": now - 60}]})
    core.take({"ev": "nodes", "nodes": [{"id": "mc:1", "long": "Anna", "heard": now, "lat": 43.7, "lon": -79.4}, {"id": "mc:2", "long": "Hill", "kind": "repeater", "lat": 43.8, "lon": -79.5, "heard": now - 86400 * 9}]})
    core.take({"ev": "channels", "channels": [{"id": "mc#0", "name": "Public"}]})
    assert [n for _, n in m.everyone()] == ["Everyone, Meshtastic", "Public, MeshCore", "Anna, MeshCore", "Carl, Meshtastic"]
    assert {n["long"]: n["net"] for n in m.positioned()} == {"Carl": "meshtastic", "Anna": "meshcore", "Hill": "meshcore"}
    tastic.take({"ev": "text", "frm": "!2", "to": "^all", "text": "a"})
    core.take({"ev": "sent", "to": "mc:1", "text": "b", "mid": 5, "ok": None})
    core.take({"ev": "ack", "mid": 5, "ok": True})
    assert [(x["net"], x["dir"], x.get("ok")) for x in m.messages] == [("meshtastic", "in", None), ("meshcore", "out", True)] and len(said) == 1
    assert m.net_of("mc#0") is core and m.net_of("^all") is tastic and m.net_of("!2") is tastic
    paired = []
    app.on_mesh_paired = paired.append
    core.take({"ev": "paired"})
    assert paired == ["meshcore"]
    core.me = "Truck"
    assert not m.too_long("x" * 153, "mc#0") and m.too_long("x" * 154, "mc#0") and not m.too_long("x" * 160, "mc:1") and m.too_long("x" * 201, "^all")
    tastic.status, core.status = "connected", "not connected: x"
    assert m.status == "Meshtastic connected, MeshCore not connected"
    core.status = "connected"
    assert m.status == "both connected"
    core.nodes = {}                                     # the radio is unplugged: old messages keep their names
    assert (m.messages[1]["to"], m.named(m.messages[1], "to"), m.named(m.messages[0], "frm")) == ("mc:1", "Anna", "Carl")
    app.settings["mesh_on"] = False
    assert [n for _, n in m.everyone()][0] == "Public", "the name of the network is only needed with two"


if __name__ == "__main__":
    if not os.path.exists(PY) or not meshport.libraries():
        print("the mesh libraries aren't here: only the choice of the radio is tried")
        test_each_network_gets_its_own_radio()
    else:
        tests = [f for n, f in list(globals().items()) if n.startswith("test_") and (len(sys.argv) < 2 or sys.argv[1] in n)]
        wrong = []

        def one(f):
            try:
                f()
            except BaseException as e:
                wrong.append(f"{f.__name__}: {type(e).__name__} {e}")
        jobs = [threading.Thread(target=one, args=(f,)) for f in tests]
        [t.start() for t in jobs], [t.join() for t in jobs]
        print("\n".join(wrong) or "meshcore tests: all passed")
        sys.stdout.flush()
        os._exit(bool(wrong))
