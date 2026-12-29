"""A phone as the GPS that stands in: an app on it (gpsdRelay, GPSd Forwarder) sends its position here over Wi-Fi as standard NMEA text, by UDP or TCP.
Off unless switched on. The firewall is opened for that network only while it is on. Nothing is ever sent to the phone."""
import ipaddress
import math
import re
import select
import socket
import threading
import time

import gpsshare
import store

PORT = 29998            # what the apps suggest
NOTE = "Dashboard phone GPS"
OTHER_S = 30            # a second phone is only listened to when the first has been silent for so long
APART_S = 15            # so long the two have to disagree before it is said


def degrees(text, side, most):
    """"4339.192", "N" -> 43.6532"""
    m = re.fullmatch(r"(\d{1,3})(\d\d(?:\.\d+)?)", text)
    if not m or side not in "NSEW" or len(side) != 1:
        return None
    d = int(m[1]) + float(m[2]) / 60
    return None if d > most or float(m[2]) >= 60 else -d if side in "SW" else d


def number(text, low=-math.inf, high=math.inf):
    try:
        v = float(text)
    except ValueError:
        return None
    return v if low <= v <= high else None


def sentence(line):
    """The fields of an NMEA line, or None unless its checksum is right."""
    m = re.fullmatch(r"\$(G[A-Z](?:RMC|GGA|GST),[^*$]*)\*([0-9A-Fa-f]{2})", line.strip())
    if not m:
        return None
    x = 0
    for c in m[1]:
        x ^= ord(c) & 0xff
    return m[1].split(",") if x == int(m[2], 16) else None


class Reader:
    """Lines of one phone -> positions like gpsd's. A place is given out once for each moment."""
    def __init__(self):
        self.alt = self.acc = None
        self.extra_at = self.rmc_at = -1e9
        self.said = ""

    def line(self, text, now):
        f = sentence(text)
        if not f:
            return None
        kind = f[0][2:]
        f += [""] * 14
        if kind == "GST":
            a, b = number(f[6], 0, 1e5), number(f[7], 0, 1e5)
            if a is not None and b is not None:
                self.acc, self.extra_at = math.hypot(a, b), now
            return None
        if kind == "GGA":
            if f[6] in ("", "0", "6", "7", "8"):        # none, estimated, typed in, made up
                return None
            hdop = number(f[8], 0.1, 100)
            self.alt, self.extra_at = number(f[9], -500, 20000), now
            if hdop:
                self.acc = max(hdop * 5, 3)
            if now - self.rmc_at < 3:                   # the other sentence says more
                return None
            lat, lon, speed, track = degrees(f[2], f[3], 90), degrees(f[4], f[5], 180), None, None
        else:
            if f[2] != "A" or f[12] in ("N", "E", "M", "S"):
                return None
            lat, lon = degrees(f[3], f[4], 90), degrees(f[5], f[6], 180)
            speed, track = number(f[7], 0, 2000), number(f[8], 0, 360)
            speed = None if speed is None else speed * 1852 / 3600
            self.rmc_at = now
        if lat is None or lon is None or (lat == 0 and lon == 0) or f[1] and f[1] == self.said:
            return None
        self.said = f[1]
        fresh = now - self.extra_at < 5
        m = {"class": "TPV", "mode": 3 if fresh and self.alt is not None else 2, "lat": lat, "lon": lon, "speed": speed, "track": track, "eph": self.acc if fresh and self.acc else 15,
             "device": "the phone"}
        if fresh and self.alt is not None:
            m["altMSL"] = self.alt
        return m


class Phone:
    """tell(position) is called in a thread of its own."""
    def __init__(self, tell, port=PORT, open_firewall=not store.READONLY):
        self.tell, self.port, self.fw = tell, port, open_firewall
        self.on, self.error = False, ""
        self.udp = self.tcp = self.bell = None
        self.threads = []
        self.nets, self.opened = [], []
        self.who, self.heard_at, self.reader = None, -1e9, Reader()
        self.last, self.last_at = None, -1e9
        self.lock = threading.Lock()

    def start(self):
        if self.on:
            return
        self.error = ""
        try:
            self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.udp.bind(("0.0.0.0", self.port))
            self.tcp = socket.create_server(("0.0.0.0", self.port))
        except OSError as e:
            self.error = f"Can't listen for the phone: {e.strerror}"
            self.close()
            return
        self.on = True
        self.networks()
        over, self.bell = socket.socketpair()               # closing the bell ends every wait at once
        self.threads = [threading.Thread(target=w, args=(x, over), daemon=True) for w, x in ((self.packets, self.udp), (self.calls, self.tcp))]
        for t in self.threads:
            t.start()

    def close(self):
        """First the threads, then the sockets: one that somebody still waits on would hold the port, and off and on again would fail."""
        if self.bell:
            self.bell.close()
        for t in self.threads:
            t.join(2)
        for x in (self.udp, self.tcp):
            if x:
                x.close()
        self.udp = self.tcp = self.bell = None
        self.threads = []

    def stop(self):
        self.on = False
        self.close()
        with self.lock:
            was, self.opened = self.opened, []
        for n in was:
            self.allow(n, False)
        self.who, self.last, self.last_at = None, None, -1e9

    def allow(self, net, on):
        for proto in ("udp", "tcp"):
            gpsshare.firewall(net, on, self.port, proto, NOTE)

    def networks(self):
        """Also after another Wi-Fi was joined: open for that one, closed for the one before."""
        self.nets = gpsshare.networks()
        if self.fw:
            now = [n for _a, n in self.nets]
            with self.lock:
                if not self.on:
                    return
                was, self.opened = self.opened, now
            for n in set(was) - set(now):
                self.allow(n, False)
            for n in set(now) - set(was):
                self.allow(n, True)

    @staticmethod
    def wait(sock, over, seconds):
        """True: there is something to read. False: nothing for that long. None: it was switched off."""
        got = select.select([sock, over], [], [], seconds)[0]
        return None if over in got else bool(got)

    def packets(self, sock, over):
        while (some := self.wait(sock, over, 30)) is not None:
            if not some:
                self.networks()
                continue
            try:
                data, addr = sock.recvfrom(4096)
            except OSError:                     # one that another computer refused
                continue
            self.take(data, addr[0])

    def calls(self, server, over):
        while (some := self.wait(server, over, 600)) is not None:
            if not some:
                continue
            try:
                c, addr = server.accept()
            except OSError:
                continue
            if threading.active_count() > 200 or not self.welcome(addr[0]):
                c.close()
                continue
            threading.Thread(target=self.call, args=(c, addr[0], over), daemon=True).start()

    def call(self, c, who, over):
        with c:
            rest = b""
            try:
                while self.wait(c, over, 60):
                    data = c.recv(4096)
                    if not data:
                        return
                    *lines, rest = (rest + data).split(b"\n")
                    if len(rest) > 1000:                # this isn't NMEA
                        return
                    self.take(b"\n".join(lines), who)
            except (OSError, ValueError):
                pass

    def welcome(self, who):
        return ipaddress.ip_address(who).is_private and (self.who in (None, who) or time.monotonic() - self.heard_at > OTHER_S)

    def take(self, data, who):
        now = time.monotonic()
        with self.lock:
            if not self.on or not self.welcome(who):
                return
            got = []
            if self.who != who:
                reader = Reader()
            else:
                reader = self.reader
            for line in data.decode("ascii", "replace").splitlines():
                if sentence(line):
                    self.who, self.heard_at, self.reader = who, now, reader
                p = reader.line(line, now)
                if p:
                    got.append(p)
            if got:
                self.last, self.last_at = got[-1], now
        if got:
            self.tell(got[-1])

    def there(self):
        return self.on and time.monotonic() - self.last_at < 5

    def says(self):
        """What the page says under the switch."""
        if self.error or not self.on:
            return self.error
        if self.there():
            return f"The phone sends, accurate to about {self.last['eph']:.0f} m"
        to = " or ".join(a for a, _n in self.nets)
        if time.monotonic() - self.heard_at < 10:
            return "The phone is here, but has no position yet"
        return f"In the app on the phone: address {to}, port {self.port}" if to else "This device is on no Wi-Fi that the phone could reach"


class Apart:
    """Do the phone and the device's own receiver agree? Gives the km between them once it has lasted, else None."""
    def __init__(self):
        self.since = None

    def look(self, km, acc_a, acc_b, now):
        if km * 1000 <= max(200, 3 * ((acc_a or 15) + (acc_b or 15))):
            self.since = None
            return None
        self.since = self.since or now
        return km if now - self.since >= APART_S else None
