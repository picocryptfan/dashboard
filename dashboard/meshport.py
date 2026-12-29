"""Which plugged-in device is which mesh radio's: used by both bridges, meshbridge.py (Meshtastic) and meshcorebridge.py (MeshCore).

Both kinds run on the same boards, so the maker of a board doesn't tell them apart. Only a device that is surely a mesh board is opened by itself:
opening the cable of another radio can make it transmit. It is asked in MeshCore's language; what doesn't answer is left to Meshtastic.

"python3 meshport.py get": makes the folder with the two libraries."""
import fcntl
import os
import re
import subprocess
import sys
import time

# makers of boards that are plugged in directly (Adafruit's number: RAK; Espressif): the same ones Meshtastic's library takes for likely
BOARDS = {0x239A, 0x303A}
NAMES = ("meshtastic", "meshcore", "rak4631", "heltec", "t-beam", "t-echo", "t-deck", "lilygo", "wisblock")
HELLO = b"\x01\x03      dashboard"             # MeshCore's first message of every app; the radio answers with who it is and sends nothing
VENV = os.path.join(os.path.dirname(os.path.abspath(__file__)), "venv-mesh")
WANTED = ("meshtastic>=2.7", "meshcore>=2.3")


class Taken(RuntimeError):
    pass


def hold(device, who):
    """Keeps this device for one bridge as long as the answer is open. Taken: the other one has it."""
    d = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    f = open(os.path.join(d, f"dashboard-{os.getuid()}-{os.path.basename(os.path.realpath(device))}.mesh"), "a+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.seek(0)
        by = f.read().strip()
        f.close()
        raise Taken(f"{device} is used by {by or 'the other mesh'}") from None
    f.truncate(0)
    f.write(who)
    f.flush()
    return f


def let_go(lock):
    """Not close() alone: a program that is being started at this very moment has the open file too, and the device would stay taken for a blink."""
    fcntl.flock(lock, fcntl.LOCK_UN)
    lock.close()


def is_hello_back(got):
    """MeshCore's answer: ">", two bytes of length, then 5 and at least 57 bytes about the radio."""
    for m in re.finditer(rb">(..)\x05", got, re.S):
        n = int.from_bytes(m[1], "little")
        if 57 < n < 300 and len(got) >= m.start() + 3 + n:
            return True
    return False


def speaks_meshcore(device, wait=6.0):
    """Asks for up to `wait` seconds: some boards start anew when their port is opened."""
    import serial
    import termios
    try:
        with serial.Serial(device, 115200, exclusive=True, timeout=0.2, write_timeout=1) as s:
            a = termios.tcgetattr(s.fd)
            a[2] &= ~termios.HUPCL                  # closing it doesn't start the board anew
            termios.tcsetattr(s.fd, termios.TCSANOW, a)
            end, ask, got = time.monotonic() + wait, 0, b""
            while time.monotonic() < end:
                if time.monotonic() >= ask:
                    s.write(b"<" + len(HELLO).to_bytes(2, "little") + HELLO)
                    ask = time.monotonic() + 1.5
                got = (got + s.read(512))[-4096:]
                if is_hello_back(got):
                    return True
    except (OSError, ValueError, termios.error):    # gone, busy, or no real port
        pass
    return False


def sure(ports):
    return [p for p in ports if p.vid in BOARDS or p.vid is not None and any(n in f"{p.manufacturer or ''} {p.product or ''}".lower() for n in NAMES)]


def choose(ports, who="Meshtastic", both=False, asks=speaks_meshcore):
    """(device, its lock) of the one mesh radio that speaks this language. both: the other kind is switched on too."""
    ports = [p for p in ports if p.vid is not None]
    known, mine, other = sure(ports), [], ""
    for p in known:
        try:
            lock = hold(p.device, who)
        except Taken as e:
            other = str(e)
            continue
        if who == "MeshCore" or both:
            if asks(p.device) != (who == "MeshCore"):
                other = f"{p.device} " + ("doesn't answer as a MeshCore radio" if who == "MeshCore" else "is a MeshCore radio")
                let_go(lock)
                continue
        mine.append((p.device, lock))
    if len(mine) == 1:
        return mine[0]
    for _, lock in mine:
        let_go(lock)
    if mine:
        raise RuntimeError("several found, type the port of one: " + ", ".join(d for d, _ in mine))
    if other:
        raise RuntimeError(other)
    if ports:
        raise RuntimeError("if it is on " + " or ".join(f"{p.device} ({p.product or 'USB cable'})" for p in ports) + ", type that as the device. Other radios use such cables too")
    raise RuntimeError(f"no {who} device found")


def bluetooth(target):
    """(name or address, PIN) if this asks for a radio over Bluetooth: "bluetooth", "bluetooth 123456", "bluetooth Truck 123456". Else None."""
    m = re.fullmatch(r"(?:bluetooth|ble|bt)(?:[:\s]+(.*))?", target.strip(), re.I)
    if not m:
        return None
    pin = re.search(r"(?:^|\s)(\d{6})$", m[1] or "")
    return ((m[1] or "")[:pin.start()] if pin else m[1] or "").strip(), pin[1] if pin else ""


def bare(target):
    """The same without the PIN: it is needed once, for the pairing, and not kept."""
    b = bluetooth(target)
    return target if b is None else f"bluetooth {b[0]}".strip()


def choose_heard(heard, who=""):
    """The one radio meant. heard: [(address, name)]. Without a name only what calls itself MeshCore is taken: nothing unknown is opened."""
    if who:
        fits = [h for h in heard if who.lower() == h[0].lower()] or [h for h in heard if who.lower() in h[1].lower()]
    else:
        fits = [h for h in heard if h[1].lower().startswith("meshcore")]
    if len(fits) == 1:
        return fits[0]
    if fits:
        raise RuntimeError("several heard, type bluetooth and the name of one: " + ", ".join(sorted(n for _, n in fits)))
    raise RuntimeError(f"no radio called {who} heard over Bluetooth" if who else "no MeshCore radio heard over Bluetooth. Is it on, and is no phone connected to it?")


def libraries():
    """Both are here?"""
    import glob
    return all(glob.glob(f"{VENV}/lib/python3*/site-packages/{n}/__init__.py") for n in ("meshtastic", "meshcore"))


if __name__ == "__main__" and sys.argv[1:] == ["get"]:
    if not os.path.exists(f"{VENV}/bin/python"):
        subprocess.run([sys.executable, "-m", "venv", VENV], check=True)
    sys.exit(subprocess.run([f"{VENV}/bin/python", "-m", "pip", "install", "--disable-pip-version-check", "--only-binary", ":all:", *WANTED]).returncode)
