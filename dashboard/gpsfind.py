"""Finds a GPS receiver, built in or plugged in, and its speed, and gives it to gpsd. It only listens while looking: nothing is sent
to a port. A port that gpsd uses is left alone and its state is asked from gpsd. Opening the cable of a radio can key the radio with
some interfaces, so only ports that are a GPS by their name, and the computer's own, are looked at without asking (sure=True).

Usage: python3 gpsfind.py            what there is, and what comes from it
       gpsfind.py give PORT SPEED    (as root, through pkexec) writes gpsd's settings and starts it"""
import glob
import json
import os
import re
import select
import shutil
import socket
import subprocess
import sys
import termios
import time

GPSD = ("127.0.0.1", 2947)
SPEEDS = (9600, 38400, 4800, 115200, 57600, 19200, 230400, 460800)      # the usual ones first
LISTEN_S = 2.3                                  # most receivers speak once a second
MAKERS = {"1546": "u-blox", "091e": "Garmin"}                           # their USB devices are receivers and nothing else
SETTINGS = ("/etc/default/gpsd", "/etc/sysconfig/gpsd")                 # Arch and Debian; Fedora


def text(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def usb(name):
    """(maker's number, what it calls itself) of the USB device a port belongs to."""
    d = os.path.realpath(f"/sys/class/tty/{name}/device")
    for _ in range(5):
        if os.path.exists(d + "/idVendor"):
            return text(d + "/idVendor").lower(), " ".join(x for x in (text(d + "/manufacturer"), text(d + "/product")) if x)
        d = os.path.dirname(d)
    return "", ""


def ports():
    """[{"path", "name", "builtin", "sure"}]: the serial ports a receiver could be on."""
    out = []
    for d in sorted(glob.glob("/sys/class/tty/tty*")):
        n = os.path.basename(d)
        if re.match(r"tty(USB|ACM)\d", n):
            maker, title = usb(n)
            sure = maker in MAKERS or bool(re.search(r"\bgps|gnss|u-?blox|navilock|globalsat", title, re.I))
            stable = next((p for p in glob.glob("/dev/serial/by-id/*") if os.path.realpath(p) == f"/dev/{n}"), f"/dev/{n}")
            out.append({"path": f"/dev/{n}", "stable": stable, "name": title or "USB serial cable", "builtin": False, "sure": sure})
        elif re.match(r"tty(S|AMA|THS|HS)\d", n) and text(d + "/type") not in ("0", ""):
            out.append({"path": f"/dev/{n}", "stable": f"/dev/{n}", "name": "Built into the device", "builtin": True, "sure": True})
    return out


# ------------------------------------------------------------------ what comes from a port
def sentences(data):
    """The complete NMEA sentences with the right check sum."""
    out = []
    for m in re.finditer(rb"[$!]([A-Z]{2}[A-Z0-9]{3,8},[^*\r\n$!]{0,100})\*([0-9A-Fa-f]{2})", data):
        x = 0
        for b in m[1]:
            x ^= b
        if x == int(m[2], 16):
            out.append(m[1].decode("ascii", "replace"))
    return out


def kind(data):
    """"NMEA", "u-blox" or "SiRF" when these bytes are from a receiver, else None. AIS receivers speak NMEA too (!AIVDM): not a GPS."""
    import gpschip
    said = [s for s in sentences(data) if s[2:5] in ("GGA", "RMC", "GSA", "GSV", "GLL", "VTG", "ZDA", "GNS") or s.startswith("PUBX")]
    if len(said) >= 2:
        return "NMEA"
    if gpschip.split(data)[0]:
        return "u-blox"
    return "SiRF" if data.count(b"\xa0\xa2") >= 2 and data.count(b"\xb0\xb3") >= 2 else None


def listen(path, speed, seconds=LISTEN_S):
    """What comes in at that speed. Nothing is sent."""
    fd = os.open(path, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
    old = None
    try:
        old = termios.tcgetattr(fd)
        s = getattr(termios, f"B{speed}")
        termios.tcsetattr(fd, termios.TCSANOW, [0, 0, termios.CS8 | termios.CREAD | termios.CLOCAL, 0, s, s, old[6]])
        termios.tcflush(fd, termios.TCIFLUSH)
        data, end = b"", time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0 and len(data) < 60_000:
            if select.select([fd], [], [], left)[0]:
                got = os.read(fd, 4096)
                if not got:
                    break
                data += got
                if kind(data):
                    break
        return data
    finally:
        if old:
            termios.tcsetattr(fd, termios.TCSANOW, old)
        os.close(fd)


def probe(path, say=lambda t: None, hear=listen):
    """{"speed", "kind"} of the receiver on this port; {"wrong": why} when there is none."""
    anything = False
    for speed in SPEEDS:
        say(f"Listening at {speed:,} baud")
        try:
            data = hear(path, speed)
        except PermissionError:
            return {"wrong": "This user may not read the port. Add the user to the group that owns it (uucp or dialout) and sign in again"}
        except (OSError, termios.error) as e:
            return {"wrong": f"The port can't be opened: {e}"}
        k = kind(data)
        if k:
            return {"speed": speed, "kind": k}
        anything = anything or len(data) > 8
    return {"wrong": "Something speaks there, but it is no GPS receiver" if anything else "Nothing comes from this port"}


# ------------------------------------------------------------------ gpsd
def ask_gpsd(seconds=4.0):
    """{"devices": {path: device}, "sky", "tpv", "rate"} from gpsd; None when it doesn't run."""
    out, times = {"devices": {}, "sky": None, "tpv": None, "rate": 0}, []
    try:
        with socket.create_connection(GPSD, timeout=2) as s:
            s.sendall(b'?WATCH={"enable":true,"json":true};\n')
            end, buf = time.monotonic() + seconds, b""
            while (left := end - time.monotonic()) > 0:
                s.settimeout(left)
                try:
                    got = s.recv(65536)
                except TimeoutError:
                    break
                if not got:
                    break
                *lines, buf = (buf + got).split(b"\n")
                for line in lines:
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    if d.get("class") == "DEVICES":
                        out["devices"].update({x["path"]: x for x in d["devices"] if "path" in x})
                    elif d.get("class") == "SKY" and (d.get("satellites") or "uSat" in d):
                        out["sky"] = d
                    elif d.get("class") == "TPV":
                        out["tpv"] = d
                        times.append(d.get("time"))
    except OSError:
        return None
    out["rate"] = len(set(filter(None, times))) / seconds
    return out


def verdict(a):
    """(works, one sentence) about what gpsd gets."""
    if a is None:
        return False, "The position service, gpsd, isn't running"
    if not a["devices"]:
        return False, "gpsd runs, but no receiver has been given to it"
    if not a["tpv"]:
        return False, "gpsd has the receiver, but nothing comes from it"
    sky, t = a["sky"] or {}, a["tpv"]
    used = sky.get("uSat", sum(bool(s.get("used")) for s in sky.get("satellites", [])))
    seen = sky.get("nSat", len(sky.get("satellites", [])))
    if t.get("mode", 0) >= 2:
        return True, f"It works: a position from {used} satellites" + (f", good to about {t['eph']:.0f} m" if t.get("eph") else "")
    return True, f"The receiver answers and sees {seen} satellites, but has no position yet. Give it a few minutes with a view of the sky" if seen else "The receiver answers, but sees no satellites yet. It needs a view of the sky"


def settings(old, port):
    """gpsd's settings file with this port added, everything else as it was."""
    m = re.search(r'^DEVICES=(["\']?)(.*?)\1[ \t]*$', old, re.M)
    have = m[2].split() if m else []
    line = f'DEVICES="{" ".join([*have, *([] if port in have else [port])])}"'
    new = old[:m.start()] + line + old[m.end():] if m else old.rstrip("\n") + ("\n" if old else "") + line + "\n"
    return new if re.search(r"^GPSD_OPTIONS=|^OPTIONS=", new, re.M) else new + 'GPSD_OPTIONS="-n"\n'


def good_port(port):
    return bool(re.fullmatch(r"/dev/(tty(S|AMA|THS|HS|USB|ACM)\d{1,3}|serial/by-id/[\w.:+@-]{1,200})", port)) and os.path.exists(port)


def give(port, speed):
    """As root. Keeps the file as it was beside it."""
    if not good_port(port) or int(speed) not in SPEEDS:
        sys.exit("not a serial port or not a speed")
    path = next((p for p in SETTINGS if os.path.exists(p)), SETTINGS[0] if os.path.isdir("/etc/default") else SETTINGS[1])
    old = text(path) + "\n" if text(path) else ""
    if old and not os.path.exists(path + ".before-dashboard"):
        shutil.copy2(path, path + ".before-dashboard")
    new = settings(old, port)
    if new != old:
        with open(path + ".new", "w") as f:
            f.write(new)
        os.chmod(path + ".new", 0o644)
        os.replace(path + ".new", path)
    run = lambda *a: subprocess.run(a, timeout=40).returncode             # noqa: E731
    run("systemctl", "stop", "gpsd.service", "gpsd.socket")
    run("stty", "-F", port, str(int(speed)), "raw", "-echo")            # gpsd begins with the speed it finds
    sys.exit(run("systemctl", "enable", "--now", "gpsd.socket", "gpsd.service"))


def hand_over(port, speed):
    """From the dashboard: asks for the password and gives the port to gpsd. None, or what went wrong."""
    if not shutil.which("gpsd"):
        return "The program gpsd isn't installed yet. It is under Library, Add, Programs"
    r = subprocess.run(["pkexec", sys.executable, "-I", os.path.abspath(__file__), "give", port, str(speed)], capture_output=True, text=True, timeout=180)
    return None if r.returncode == 0 else "It wasn't allowed" if r.returncode in (126, 127) else (r.stderr.strip().splitlines() or ["gpsd didn't start"])[-1]


if __name__ == "__main__":
    if sys.argv[1:2] == ["give"] and len(sys.argv) == 4:
        give(*sys.argv[2:])
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    a = ask_gpsd()
    print(verdict(a)[1])
    for p in ports():
        if a and (p["path"] in a["devices"] or p["stable"] in a["devices"]):
            print(p["path"], p["name"], "is with gpsd")
        else:
            print(p["path"], p["name"], probe(p["path"], print) if p["sure"] else "could be a radio's cable: not looked at")
