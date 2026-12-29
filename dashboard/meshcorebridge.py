"""MeshCore bridge, run with venv-mesh/bin/python. The same lines as meshbridge.py, and three more:

stdout: {"ev": "channels", "channels": [{"id": "mc#0", "name"}]}, {"ev": "ack", "mid", "ok"} when a message to one person arrived or didn't, {"ev": "said", "text"}
stdin:  {"cmd": "send", "text", "to": "mc#CHANNEL" | "mc:KEY", "mid"}, {"cmd": "advert"}: tells the others that this radio is here
argv:   "auto" | serial path | "tcp:HOST[:PORT]" | "bluetooth [NAME or ADDRESS]", then "both" if Meshtastic is switched on too
MESH_PIN in the environment: the PIN of a Bluetooth radio, for the first time. {"ev": "paired"}: it isn't needed any more

It sends nothing by itself. The keys of channels stay in here."""
import asyncio
import json
import os
import re
import signal
import sys
import threading
import time

sys.path.append(os.path.dirname(os.path.abspath(__file__)))       # last: a library is never replaced by one of our files
import serial.tools.list_ports  # noqa: E402
from meshcore import EventType, MeshCore  # noqa: E402

import meshport  # noqa: E402

KINDS = {2: "repeater", 3: "room", 4: "sensor"}
out_lock = threading.Lock()


def emit(**kw):
    with out_lock:
        sys.stdout.write(json.dumps(kw, default=str) + "\n")
        sys.stdout.flush()


def when(*stamps):
    """The first time that can be true: clocks of such radios often start in the past."""
    now = time.time()
    return next((t for t in stamps if t and 1735689600 < t <= now + 60), None)


def ident(key):
    return "mc:" + key[:12]


class Link:
    """One connected radio."""
    def __init__(self, mc):
        self.mc, self.heard, self.snr, self.lost, self.busy = mc, {}, {}, asyncio.Event(), 0
        self.me = ident(mc.self_info.get("public_key", ""))
        mc.subscribe(EventType.ADVERTISEMENT, lambda e: self.heard.__setitem__(e.payload["public_key"], time.time()))
        mc.subscribe(EventType.NEW_CONTACT, lambda e: self.heard.__setitem__(e.payload["public_key"], time.time()))
        mc.subscribe(EventType.CONTACT_MSG_RECV, self.from_person)
        mc.subscribe(EventType.CHANNEL_MSG_RECV, self.from_channel)
        mc.subscribe(EventType.DISCONNECTED, lambda e: self.lost.set())

    def from_person(self, e):
        m = e.payload
        if m.get("txt_type") == 1:                  # the answer of a repeater to a command
            return
        frm = "mc:" + m["pubkey_prefix"]
        self.snr[frm] = m.get("SNR")
        emit(ev="text", frm=frm, to=self.me, text=m["text"], snr=m.get("SNR"), ts=when(m.get("sender_timestamp")) or time.time())

    def from_channel(self, e):
        m = e.payload
        name, colon, text = m["text"].partition(": ")       # who wrote it is only in the text
        emit(ev="text", frm=name if colon else "", to=f"mc#{m['channel_idx']}", text=text if colon else m["text"], snr=m.get("SNR"),
             ts=when(m.get("sender_timestamp")) or time.time())

    def nodes(self):
        s = self.mc.self_info
        res = [{"id": self.me, "long": s.get("name", ""), "me": True, **self.place(s)}]
        for key, c in list(self.mc.contacts.items()):
            res.append({"id": ident(key), "long": c.get("adv_name", ""), "kind": KINDS.get(c.get("type"), ""), "me": False, **self.place(c),
                        "hops": c["out_path_len"] if c.get("out_path_len", -1) >= 0 else None, "snr": self.snr.get(ident(key)),
                        "heard": when(self.heard.get(key), c.get("lastmod"), c.get("last_advert"))})
        return res

    @staticmethod
    def place(c):
        lat, lon = c.get("adv_lat") or 0, c.get("adv_lon") or 0
        return {"lat": lat, "lon": lon} if (lat or lon) and abs(lat) <= 90 and abs(lon) <= 180 else {"lat": None, "lon": None}

    async def start(self):
        c = self.mc.commands
        t = await c.get_time()
        if t.type == EventType.CURRENT_TIME and t.payload["time"] < time.time() - 60:
            await c.set_time(int(time.time()))      # as every MeshCore app does: others turn down messages from the past
        q = await c.send_device_query()
        channels = []
        for i in range(min(40, 0 if q.is_error() else q.payload.get("max_channels", 8))):
            r = await c.get_channel(i)
            if not r.is_error() and r.payload["channel_name"]:
                channels.append({"id": f"mc#{i}", "name": r.payload["channel_name"]})
        emit(ev="channels", channels=channels)
        await self.mc.ensure_contacts()
        while (await c.get_msg()).type in (EventType.CONTACT_MSG_RECV, EventType.CHANNEL_MSG_RECV, EventType.CHANNEL_DATA_RECV):
            pass                                    # all that came while nobody asked, then each as it comes
        await self.mc.start_auto_message_fetching()

    async def run(self):
        self.mc.auto_update_contacts = False
        while not self.lost.is_set():
            emit(ev="nodes", nodes=self.nodes())
            try:
                await asyncio.wait_for(self.lost.wait(), 10)
            except asyncio.TimeoutError:
                pass
            if not self.busy and not self.lost.is_set():
                await self.mc.ensure_contacts(follow=True)

    async def send(self, c):
        to, text, mid = c.get("to", "mc#0"), c["text"], c.get("mid")
        if to.startswith("mc#"):
            r = await self.mc.commands.send_chan_msg(int(to[3:]), text)
            if r.is_error():
                raise RuntimeError("the radio didn't take it")
            emit(ev="sent", text=text, to=to, mid=mid, ts=time.time())
            return
        person = self.mc.get_contact_by_key_prefix(to[3:])
        if not person:
            raise RuntimeError("the radio doesn't know this person any more")
        emit(ev="sent", text=text, to=to, mid=mid, ts=time.time(), ok=None)
        self.busy += 1
        try:
            emit(ev="ack", mid=mid, ok=bool(await self.mc.commands.send_msg_with_retry(person, text)))
        finally:
            self.busy -= 1

    async def advert(self):
        r = await self.mc.commands.send_advert(flood=True)
        emit(ev="said", text="The radio didn't take it" if r.is_error() else "Told the others that this radio is here")


link = None
air = None                                          # the connection while it goes over Bluetooth
UART = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"      # the service in which such radios talk


async def heard_radios(seconds=8):
    """{address: (name, what bleak needs to connect)}. A radio that is still connected from last time (the program crashed) doesn't call: it is let go first."""
    from bleak import BleakScanner
    from dbus_fast import BusType, Message
    from dbus_fast.aio import MessageBus
    try:
        bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
        try:
            got = await asyncio.wait_for(bus.call(Message(destination="org.bluez", path="/", interface="org.freedesktop.DBus.ObjectManager", member="GetManagedObjects")), 5)
            for path, things in got.body[0].items():
                d = {k: v.value for k, v in things.get("org.bluez.Device1", {}).items()}
                if d.get("Connected") and d.get("Name", "").lower().startswith("meshcore"):
                    await asyncio.wait_for(bus.call(Message(destination="org.bluez", path=path, interface="org.bluez.Device1", member="Disconnect")), 5)
        finally:
            bus.disconnect()
    except Exception:
        pass                                        # no Bluetooth: the search says so
    res = {}
    for address, (device, said) in (await BleakScanner.discover(timeout=seconds, return_adv=True)).items():
        name = said.local_name or device.name or ""
        if name.lower().startswith("meshcore") or UART in [u.lower() for u in said.service_uuids]:
            res[address] = name or address, device
    return res


def why(e, pin):
    """What went wrong with Bluetooth, for a person."""
    t = f"{type(e).__name__} {e}"
    if re.search(r"NotAvailable|No powered|turned off|not powered|NotReady|no Bluetooth adapter|ServiceUnknown", t, re.I):
        return "Bluetooth is off, or this device has none"
    if re.search(r"Authenti|Encrypt|NotPermitted|NotAuthorized|insufficient", t, re.I):
        return "the radio turned the PIN down" if pin else "it wants its PIN: type bluetooth and the six digits, many radios have 123456"
    return str(e) or type(e).__name__


async def over_the_air(who, pin):
    global air
    try:
        radios = await heard_radios()
        address, name = meshport.choose_heard([(a, n) for a, (n, _) in radios.items()], who)
        emit(ev="status", text=f"connecting ({name})…")
        air = await MeshCore.create_ble(device=radios[address][1], pin=pin or None)
    except Exception as e:
        raise RuntimeError(why(e, pin)) from e
    if air is None:
        raise RuntimeError(f"{name} doesn't answer. Is a phone connected to it?")
    if pin:
        emit(ev="paired")
    return air


async def bye():
    """Over Bluetooth a radio that isn't let go stays connected, and then nobody finds it."""
    try:
        await asyncio.wait_for(air.disconnect(), 2)
    except Exception:
        pass
    os._exit(0)


async def order(c):
    try:
        if link is None:
            raise RuntimeError("no radio connected")
        if c.get("cmd") == "advert":
            await link.advert()
        elif c.get("cmd") == "send" and c.get("text"):
            await link.send(c)
    except Exception as e:
        emit(ev="send_failed", text=str(e))


def listen(loop):
    """What the dashboard wants. The program ends with it."""
    for line in sys.stdin:
        try:
            c = json.loads(line)
        except ValueError:
            continue
        asyncio.run_coroutine_threadsafe(order(c), loop)
    if air:
        asyncio.run_coroutine_threadsafe(bye(), loop)
    else:
        os._exit(0)


async def connect(target, both):
    """(the connection, its lock)"""
    if target.startswith("tcp:"):
        host, _, port = target[4:].partition(":")
        return await MeshCore.create_tcp(host, int(port or 5000)), None
    wireless = meshport.bluetooth(target)
    if wireless:
        return await over_the_air(wireless[0], wireless[1] or os.environ.get("MESH_PIN", "")), None
    if target == "auto":
        device, lock = await asyncio.to_thread(meshport.choose, serial.tools.list_ports.comports(), "MeshCore", both)
    else:
        device, lock = target, meshport.hold(target, "MeshCore")
    try:
        mc = await MeshCore.create_serial(device)
    except BaseException:
        meshport.let_go(lock)
        raise
    if mc is None:
        meshport.let_go(lock)
        raise RuntimeError(f"{device} doesn't answer. It needs MeshCore's program for a companion on USB")
    return mc, lock


async def main():
    global link, air
    target, both = (sys.argv[1:2] or ["auto"])[0], "both" in sys.argv[2:]
    threading.Thread(target=listen, args=(asyncio.get_running_loop(),), daemon=True).start()
    if meshport.bluetooth(target):
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, lambda: asyncio.ensure_future(bye()) if air else os._exit(0))
    while True:
        mc = lock = None
        try:
            emit(ev="status", text=f"connecting ({target})…")
            mc, lock = await connect(target, both)
            if mc is None:
                raise RuntimeError("it doesn't answer")
            a = Link(mc)
            await a.start()
            link = a
            emit(ev="status", text="connected", me=mc.self_info.get("name", ""))
            await a.run()
            raise RuntimeError("connection lost")
        except Exception as e:
            emit(ev="status", text=f"{'disconnected' if link else 'not connected'}: {e}")
        link = None
        if mc:
            try:
                await asyncio.wait_for(mc.disconnect(), 5)
            except Exception:
                pass
        air = None
        if lock:
            meshport.let_go(lock)
        await asyncio.sleep(40 if meshport.bluetooth(target) else 20)      # listening for one takes power


if __name__ == "__main__":
    asyncio.run(main())
