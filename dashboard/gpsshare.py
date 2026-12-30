"""Shares the position over Wi-Fi as standard NMEA text on TCP port 10110, for a phone, laptop or chart plotter.
Off unless switched on: anyone on the same Wi-Fi can read it then. The firewall is opened for that network only while it is on."""
import ipaddress
import json
import os
import socket
import subprocess
import threading

import store

PORT = 10110
GPSD = ("127.0.0.1", 2947)
MOST = 8                # devices at once
NOTE = "Dashboard position"
KEEP = os.path.expanduser("~/.cache/gridsquare")
LOOK_S = 30             # another Wi-Fi may have been joined


def networks():
    """[(this tablet's address, its network)] on Wi-Fi and cable, private addresses only."""
    try:
        out = json.loads(subprocess.run(["ip", "-j", "-4", "addr"], capture_output=True, text=True, timeout=5).stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    found = []
    for i in out:
        if i.get("ifname", "").startswith(("wl", "en", "eth")):
            for a in i.get("addr_info", []):
                net = ipaddress.ip_network(f"{a['local']}/{a['prefixlen']}", strict=False)
                if net.is_private:
                    found.append((a["local"], str(net)))
    return found


def firewall(net, on, port=PORT, proto="tcp", note=NOTE):
    rule = ["allow", "from", net, "to", "any", "port", str(port), "proto", proto]
    cmd = ["sudo", "-n", "ufw"] + (rule + ["comment", note] if on else ["delete"] + rule)
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
    except (OSError, subprocess.SubprocessError):
        pass


class Door:
    """One port in this computer's own firewall: open for the networks it is on, and only while something listens there. Looking and opening are one step,
    so two threads, or off and on again at once, can't leave it open. What a power cut left open is closed the next time."""
    def __init__(self, port, protos, note, use):
        self.port, self.protos, self.note, self.use = port, protos, note, use
        self.lock, self.file = threading.Lock(), f"{KEEP}/door-{port}.json"
        self.opened = None                      # not known before the first look

    def follow(self, nets):
        """nets(): the networks it has to be open for at this moment; none: closed."""
        if not self.use:
            return
        with self.lock:
            now, new = list(dict.fromkeys(nets())), self.opened is None
            was = store.read_json(self.file, []) if new else self.opened
            if now or was:
                store.write_json(self.file, list(dict.fromkeys(was + now)))
            for n in was:
                if n not in now:
                    self.turn(n, False)
            for n in now:
                if new or n not in was:
                    self.turn(n, True)
            self.opened = now
            if now or was:
                store.write_json(self.file, now)

    def turn(self, net, on):
        for proto in self.protos:
            firewall(net, on, self.port, proto, self.note)


class Switch:
    """On and off take a moment, each in a thread of its own. When they come faster than that, they wait for each other, and the last wish counts."""
    def __init__(self):
        self.want, self.turning = False, threading.Lock()

    def start(self):
        self.turn(True)

    def stop(self):
        self.turn(False)

    def turn(self, on):
        self.want = on
        with self.turning:
            self.begin() if self.want else self.end()


class Share(Switch):
    def __init__(self, port=PORT, open_firewall=not store.READONLY):
        super().__init__()
        self.port, self.door = port, Door(port, ("tcp",), NOTE, open_firewall)
        self.server = None
        self.clients = {}           # socket -> address
        self.nets = []
        self.error = ""

    def begin(self):
        if self.server:
            return
        self.error = ""
        try:
            self.server = socket.create_server(("0.0.0.0", self.port))
        except OSError as e:
            self.error = f"Couldn't start sharing: {e.strerror}"
            return
        self.server.settimeout(LOOK_S)
        self.nets = networks()
        threading.Thread(target=self.serve, args=(self.server,), daemon=True).start()
        threading.Thread(target=self.look, daemon=True).start()

    def look(self):
        """Also after another Wi-Fi was joined: open for that one, closed for the one before."""
        self.nets = networks()
        self.door.follow(lambda: [n for _a, n in self.nets] if self.server else [])

    def end(self):
        s, self.server = self.server, None
        for c in ([s] if s else []) + list(self.clients):
            for f in (lambda: c.shutdown(socket.SHUT_RDWR), c.close):
                try:
                    f()
                except OSError:
                    pass
        self.clients.clear()
        self.door.follow(list)

    def serve(self, server):
        while self.server is server:
            try:
                c, addr = server.accept()
            except TimeoutError:
                self.look()
                continue
            except OSError:
                return
            if len(self.clients) >= MOST or not ipaddress.ip_address(addr[0]).is_private:
                c.close()
                continue
            self.clients[c] = addr[0]
            threading.Thread(target=self.feed, args=(c,), daemon=True).start()

    def feed(self, c):
        """Pass on what gpsd says, only the position sentences. Nothing the other side sends is read."""
        try:
            c.settimeout(10)                # a phone that walked away
            with socket.create_connection(GPSD, timeout=30) as g:
                g.sendall(b'?WATCH={"enable":true,"nmea":true};\n')
                for line in g.makefile("rb"):
                    if line.startswith((b"$", b"!")):
                        c.sendall(line.rstrip() + b"\r\n")
        except OSError:
            pass
        finally:
            self.clients.pop(c, None)
            c.close()
