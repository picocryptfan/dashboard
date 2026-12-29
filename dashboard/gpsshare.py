"""Shares the position over Wi-Fi as standard NMEA text on TCP port 10110, for a phone, laptop or chart plotter.
Off unless switched on: anyone on the same Wi-Fi can read it then. The firewall is opened for that network only while it is on."""
import ipaddress
import json
import socket
import subprocess
import threading

import store

PORT = 10110
GPSD = ("127.0.0.1", 2947)
MOST = 8                # devices at once
NOTE = "Dashboard position"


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


class Share:
    def __init__(self, port=PORT, open_firewall=not store.READONLY):
        self.port, self.fw = port, open_firewall
        self.server = None
        self.clients = {}           # socket -> address
        self.nets, self.opened = [], []
        self.error = ""

    def start(self):
        if self.server:
            return
        self.error = ""
        try:
            self.server = socket.create_server(("0.0.0.0", self.port))
        except OSError as e:
            self.error = f"Couldn't start sharing: {e.strerror}"
            return
        self.nets = networks()
        threading.Thread(target=self.serve, args=(self.server,), daemon=True).start()
        if self.fw:
            self.opened = [n for _, n in self.nets]
            threading.Thread(target=lambda: [firewall(n, True) for n in self.opened], daemon=True).start()

    def stop(self):
        s, self.server = self.server, None
        for c in ([s] if s else []) + list(self.clients):
            for f in (lambda: c.shutdown(socket.SHUT_RDWR), c.close):
                try:
                    f()
                except OSError:
                    pass
        self.clients.clear()
        for n in self.opened:
            firewall(n, False)
        self.opened = []

    def serve(self, server):
        while self.server is server:
            try:
                c, addr = server.accept()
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
