"""PortaPack (Mayhem firmware) remote control over its USB serial shell.

When the PortaPack is plugged in and running Mayhem (not in HackRF mode) it shows up as a USB
serial port (1d50:6018, /dev/portapack). The shell lets us mirror the screen (screenframeshort),
send touches / buttons / encoder / keyboard, list and start apps, feed it our GPS position and
set its clock. 'hackrf' switches it into HackRF One USB SDR mode (reset the PortaPack to return).
"""
import glob
import os
import threading
import time

import numpy as np

import malachite

try:
    import serial
except ImportError:  # pragma: no cover
    serial = None

BUTTONS = {"right": 1, "left": 2, "down": 3, "up": 4, "select": 5, "dfu": 6, "ccw": 7, "cw": 8}


def _usb_id(d):
    with open(f"{d}/idVendor") as v, open(f"{d}/idProduct") as p:
        return v.read().strip(), p.read().strip()


def find_port():
    for p in ["/dev/portapack"] + sorted(glob.glob("/dev/serial/by-id/*")):
        if os.path.exists(p) and (p == "/dev/portapack" or "PortaPack" in p or "Mayhem" in p or "1d50_6018" in p):
            return os.path.realpath(p)
    for d in glob.glob("/sys/class/tty/ttyACM*"):
        try:
            dev = os.path.realpath(f"{d}/device/..")
            if _usb_id(dev) == ("1d50", "6018"):
                return "/dev/" + os.path.basename(d)
        except OSError:
            continue
    return None


def usb_state(max_age=2.0):
    """'hackrf' (SDR mode), 'portapack' (Mayhem shell), 'rtlsdr' list etc. from sysfs. Several parts ask every second or two."""
    if time.monotonic() - usb_seen[0] > max_age:
        usb_seen[:] = time.monotonic(), look_at_usb()
    return set(usb_seen[1])


usb_seen = [-1e9, set()]


def look_at_usb():
    found = set()
    for d in glob.glob("/sys/bus/usb/devices/*"):
        try:
            v, p = _usb_id(d)
        except OSError:
            continue
        if v == "1d50" and p == "6089":
            found.add("hackrf")
        elif v == "1d50" and p == "6018":
            found.add("portapack")
        elif v == "0bda" and p in ("2832", "2838"):
            found.add("rtlsdr")
    if malachite.usb_device():
        found.add("malachite")
    return found


def decode_frame(text, w, h):
    """screenframeshort text -> HxWx3 uint8 RGB."""
    rows = [r for r in text.replace("\r", "").split("\n") if len(r) >= w]
    rows = rows[-h:] if len(rows) > h else rows
    if len(rows) < h:
        return None
    buf = np.frombuffer("".join(r[:w] for r in rows).encode("latin-1"), dtype=np.uint8).reshape(h, w)
    v = (buf.astype(np.int16) - 32).clip(0, 63).astype(np.uint8)
    rgb = np.empty((h, w, 3), dtype=np.uint8)
    rgb[..., 0] = ((v >> 4) & 3) * 85
    rgb[..., 1] = ((v >> 2) & 3) * 85
    rgb[..., 2] = (v & 3) * 85
    return rgb


class PortaPack:
    def __init__(self):
        self.ser = None
        self.lock = threading.RLock()       # connecting sends commands too
        self.w, self.h = 240, 320
        self.status = "not connected"
        self.apps = []

    def connected(self):
        return self.ser is not None

    def connect(self):
        with self.lock:
            return self.ser is not None or self._connect()

    def _connect(self):
        if serial is None:
            self.status = "python-pyserial missing"
            return False
        p = find_port()
        if not p:
            self.status = "not plugged in (or in HackRF mode)"
            return False
        try:
            self.ser = serial.Serial(p, 115200, timeout=0.2)
            self.ser.reset_input_buffer()
            self._write("\r\n")
            self._read_until(("ch> ",), 1.5)
            res = self.cmd("getres", 2)
            if "x" in res:
                try:
                    a, b = res.split("x")[:2]
                    self.w, self.h = int(a.strip().split()[-1]), int(b.strip().split()[0])
                except (ValueError, IndexError):
                    pass
            self.status = f"connected on {p}"
            return True
        except Exception as e:
            self.close()
            self.status = f"can't open port: {e}"
            return False

    def close(self):
        with self.lock:
            try:
                if self.ser:
                    self.ser.close()
            except Exception:
                pass
            self.ser = None

    def _write(self, s):
        self.ser.write(s.encode())
        self.ser.flush()

    def _read_until(self, ends, timeout):
        out = bytearray()
        t0 = time.time()
        while time.time() - t0 < timeout:
            chunk = self.ser.read(65536)
            if chunk:
                out += chunk
                t0 = time.time() if len(chunk) > 1000 else t0  # keep going while a frame streams in
                tail = out[-16:].decode("latin-1")
                if any(e in tail for e in ends):
                    break
        return out.decode("latin-1")

    def cmd(self, line, timeout=3.0):
        with self.lock:
            if not self.ser and not self.connect():
                return ""
            try:
                self.ser.reset_input_buffer()
                self._write(line + "\r\n")
                txt = self._read_until(("ch> ",), timeout)
            except Exception as e:
                self.close()
                self.status = f"disconnected ({e})"
                return ""
        # drop the echoed command and prompt
        txt = txt.replace("ch> ", "")
        if txt.startswith(line):
            txt = txt[len(line):]
        return txt.strip("\r\n")

    def frame(self):
        txt = self.cmd("screenframeshort", 8)
        if not txt:
            return None
        return decode_frame(txt, self.w, self.h)

    def touch(self, x, y):
        return self.cmd(f"touch {int(x)} {int(y)}", 3)

    def button(self, name):
        return self.cmd(f"button {BUTTONS[name]}", 3)

    def type_text(self, text):
        hx = "".join(f"{ord(c):02X}" for c in text if 32 <= ord(c) < 127)
        return self.cmd(f"keyboard {hx}", 3) if hx else ""

    def list_apps(self):
        txt = self.cmd("applist", 6)
        apps = []
        for ln in txt.splitlines():
            ln = ln.strip()
            if not ln or ln == "ok" or "[" not in ln:
                continue
            call, _, rest = ln.partition(" ")
            name, _, kind = rest.rpartition(" ")
            apps.append((call, name.strip() or call, kind.strip("[]")))
        self.apps = apps
        return apps

    def start_app(self, callname):
        return self.cmd(f"appstart {callname}", 4)

    def send_gps(self, lat, lon, alt=0, speed_kmh=0, sats=0):
        return self.cmd(f"gotgps {lat:.6f} {lon:.6f} {int(alt or 0)} {int(speed_kmh or 0)} {int(sats or 0)}", 2)

    def set_clock_utc(self):
        t = time.gmtime()
        return self.cmd(f"rtcset {t.tm_year} {t.tm_mon} {t.tm_mday} {t.tm_hour} {t.tm_min} {t.tm_sec}", 2)

    def hackrf_mode(self):
        with self.lock:
            try:
                if self.ser:
                    self._write("hackrf\r\n")
            except Exception:
                pass
        self.close()
        self.status = "switched to HackRF mode"
