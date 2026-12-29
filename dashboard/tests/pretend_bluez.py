"""A made-up Bluetooth system on a message bus of its own, with one made-up MeshCore radio in the air. The real Bluetooth is never touched.
Run with venv-mesh/bin/python: pretend_bluez.py PORT PIN [NAME ...]: what is written to the radio goes to PORT, a pretended cable (test_meshcore.py's Radio)."""
import asyncio
import os
import sys

if "/tmp" not in os.environ.get("DBUS_SYSTEM_BUS_ADDRESS", ""):
    sys.exit("only on a bus of its own")
from dbus_fast import BusType, Message, MessageType, Variant  # noqa: E402
from dbus_fast.aio import MessageBus  # noqa: E402

PORT, PIN, NAMES = sys.argv[1], int(sys.argv[2]), sys.argv[3:] or ["MeshCore-Truck"]
UART = "6e40000%d-b5a3-f393-e0a9-e50e24dcca9e"
HCI = "/org/bluez/hci0"
DEV, CHAR, ADAPTER, SERVICE = "org.bluez.Device1", "org.bluez.GattCharacteristic1", "org.bluez.Adapter1", "org.bluez.GattService1"
V = Variant


class Air:
    def __init__(self):
        self.things = {"/org/bluez": {"org.bluez.AgentManager1": {}},
                       HCI: {ADAPTER: {"Address": V("s", "00:00:00:00:00:01"), "AddressType": V("s", "public"), "Name": V("s", "test"), "Alias": V("s", "test"), "Powered": V("b", True),
                                       "Discovering": V("b", False), "Roles": V("as", ["central", "peripheral"]), "UUIDs": V("as", [])}}}
        self.agent = None
        self.fd = os.open(PORT, os.O_RDWR | os.O_NOCTTY)

    async def run(self):
        self.bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
        self.bus.add_message_handler(self.asked)
        await self.bus.request_name("org.bluez")
        asyncio.get_running_loop().add_reader(self.fd, self.from_radio)
        self.got = b""
        print("ready", flush=True)
        await self.bus.wait_for_disconnect()

    def signal(self, path, interface, member, signature, body):
        self.bus.send(Message(message_type=MessageType.SIGNAL, path=path, interface=interface, member=member, signature=signature, body=body))

    def change(self, path, interface, **props):
        self.things[path][interface].update(props)
        self.signal(path, "org.freedesktop.DBus.Properties", "PropertiesChanged", "sa{sv}as", [interface, props, []])

    def add(self, path, interface, **props):
        self.things.setdefault(path, {})[interface] = props
        self.signal("/", "org.freedesktop.DBus.ObjectManager", "InterfacesAdded", "oa{sa{sv}}", [path, {interface: props}])

    def dev(self, i):
        return f"{HCI}/dev_AA_BB_CC_DD_EE_{i:02X}"

    def appear(self):
        for i, name in enumerate(NAMES):
            d = self.dev(i)
            if d not in self.things:
                self.add(d, DEV, Address=V("s", f"AA:BB:CC:DD:EE:{i:02X}"), AddressType=V("s", "random"), Name=V("s", name), Alias=V("s", name), Paired=V("b", False), Bonded=V("b", False),
                         Trusted=V("b", False), Blocked=V("b", False), LegacyPairing=V("b", False), Connected=V("b", False), ServicesResolved=V("b", False), Adapter=V("o", HCI),
                         UUIDs=V("as", [UART % 1] if name.startswith("MeshCore") else []), RSSI=V("n", -60))
            elif not self.things[d][DEV]["Connected"].value:           # a radio that is connected doesn't call
                self.change(d, DEV, RSSI=V("n", -61))

    def connect(self, d, on):
        s = f"{d}/service0010"
        if on and s not in self.things:
            self.add(s, SERVICE, UUID=V("s", UART % 1), Primary=V("b", True), Device=V("o", d))
            self.add(f"{s}/char0011", CHAR, UUID=V("s", UART % 2), Service=V("o", s), Flags=V("as", ["write", "write-without-response"]), MTU=V("q", 185), Value=V("ay", b""))
            self.add(f"{s}/char0013", CHAR, UUID=V("s", UART % 3), Service=V("o", s), Flags=V("as", ["notify"]), Notifying=V("b", False), MTU=V("q", 185), Value=V("ay", b""))
        self.change(d, DEV, Connected=V("b", on))
        self.change(d, DEV, ServicesResolved=V("b", on))
        print("connected" if on else "let go", flush=True)

    def from_radio(self):
        """Frames of the pretended cable become messages in the air, without their head."""
        self.got += os.read(self.fd, 4096)
        while len(self.got) >= 3 and len(self.got) >= 3 + int.from_bytes(self.got[1:3], "little"):
            n = int.from_bytes(self.got[1:3], "little")
            frame, self.got = self.got[3:3 + n], self.got[3 + n:]
            c = f"{self.dev(0)}/service0010/char0013"
            if c in self.things and self.things[c][CHAR]["Notifying"].value:
                self.change(c, CHAR, Value=V("ay", frame))

    def asked(self, m):
        if m.message_type != MessageType.METHOD_CALL or not (m.path == "/" or (m.path or "").startswith("/org/bluez")) or m.interface == "org.freedesktop.DBus.Peer":
            return None
        asyncio.ensure_future(self.reply(m))
        return True

    async def reply(self, m):
        try:
            self.bus.send(Message.new_method_return(m, *await self.do(m) or ("", [])))
        except PermissionError as e:
            self.bus.send(Message.new_error(m, *e.args))

    async def do(self, m):
        w, p = m.member, m.path
        d = p.split("/service")[0]
        if w == "GetManagedObjects":
            return "a{oa{sa{sv}}}", [self.things]
        if w == "StartDiscovery":
            asyncio.get_running_loop().call_later(0.3, self.appear)
        elif w == "RegisterAgent":
            self.agent = m.sender, m.body[0]
        elif w == "Pair":
            r = await self.bus.call(Message(destination=self.agent[0], path=self.agent[1], interface="org.bluez.Agent1", member="RequestPasskey", signature="o", body=[p]))
            if r.message_type == MessageType.ERROR or r.body[0] != PIN:
                raise PermissionError("org.bluez.Error.AuthenticationFailed", "Authentication Failed")
            self.change(p, DEV, Paired=V("b", True), Bonded=V("b", True))
            self.connect(p, True)
        elif w == "Connect":
            if not self.things[p][DEV]["Connected"].value:
                self.connect(p, True)
        elif w == "Disconnect":
            self.connect(p, False)
        elif w == "StartNotify":
            if not self.things[d][DEV]["Paired"].value:
                raise PermissionError("org.bluez.Error.NotPermitted", "Insufficient authentication")
            self.change(p, CHAR, Notifying=V("b", True))
        elif w == "StopNotify":
            self.change(p, CHAR, Notifying=V("b", False))
        elif w == "WriteValue":
            f = bytes(m.body[0])
            os.write(self.fd, b"<" + len(f).to_bytes(2, "little") + f)
        elif w == "Get":
            i, k = m.body
            return "v", [self.things[p][i][k]]
        elif w == "GetAll":
            return "a{sv}", [self.things[p][m.body[0]]]
        return None


asyncio.run(Air().run())
