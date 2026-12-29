"""Finding a GPS receiver and its speed (gpsfind.py), on a made-up serial port. No real port is opened."""
import os
import pty
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gpschip  # noqa: E402
import gpsfind as g  # noqa: E402


def nmea(s):
    x = 0
    for b in s.encode():
        x ^= b
    return f"${s}*{x:02X}\r\n".encode()


GPS = nmea("GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,") + nmea("GPRMC,123519,A,4807.038,N,01131.000,E,022.4,084.4,230394,003.1,W")
AIS = b"!AIVDM,1,1,,A,13aG?P0P00PD;88MD5MT?wvl0<0,0*2C\r\n" * 4
assert g.kind(GPS) == "NMEA" and g.kind(GPS.replace(b"4807", b"4808")) is None                  # a wrong check sum is noise
assert g.kind(AIS) is None and g.kind(os.urandom(5000)) is None and g.kind(b"") is None
assert g.kind(gpschip.frame((1, 7), bytes(92))) == "u-blox" and g.kind(b"\xa0\xa2\x00\x01x\xb0\xb3" * 3) == "SiRF"

heard = []


def hear(path, speed):
    heard.append(speed)
    return GPS if speed == 4800 else os.urandom(300)


assert g.probe("x", hear=hear) == {"speed": 4800, "kind": "NMEA"} and heard == [9600, 38400, 4800]
assert "no GPS" in g.probe("x", hear=lambda *_: AIS)["wrong"] and "Nothing" in g.probe("x", hear=lambda *_: b"")["wrong"]


def denied(*_):
    raise PermissionError


assert "group" in g.probe("x", hear=denied)["wrong"] and "opened" in g.probe("/dev/does-not-exist")["wrong"]

ours, theirs = pty.openpty()                    # a real terminal device, to test reading
stop = threading.Event()


def talk():
    while not stop.is_set():
        os.write(ours, GPS)
        time.sleep(0.2)


threading.Thread(target=talk, daemon=True).start()
assert g.kind(g.listen(os.ttyname(theirs), 9600)) == "NMEA"
stop.set()

arch = '# mine\nSTART_DAEMON="true"\nGPSD_OPTIONS="-n"\nDEVICES="/dev/ttyS2"\nUSBAUTO="false"\n'
assert g.settings(arch, "/dev/ttyS2") == arch
assert 'DEVICES="/dev/ttyS2 /dev/ttyACM0"' in g.settings(arch, "/dev/ttyACM0") and g.settings(arch, "/dev/ttyACM0").count("\n") == 5
assert g.settings("", "/dev/ttyUSB0") == 'DEVICES="/dev/ttyUSB0"\nGPSD_OPTIONS="-n"\n'
assert 'DEVICES="/dev/ttyUSB0"' in g.settings('DEVICES=""\nOPTIONS=""\n', "/dev/ttyUSB0") and "GPSD_OPTIONS" not in g.settings('DEVICES=""\nOPTIONS=""\n', "/dev/ttyUSB0")
for bad in ("/dev/sda", "/dev/ttyS2; rm x", "/etc/passwd", "/dev/serial/by-id/../../sda", "/dev/tty1"):
    assert not g.good_port(bad), bad
assert not g.verdict(None)[0] and not g.verdict({"devices": {}, "sky": None, "tpv": None})[0]
assert g.verdict({"devices": {"x": {}}, "sky": {"uSat": 9, "nSat": 14}, "tpv": {"mode": 3, "eph": 3.2}}) == (True, "It works: a position from 9 satellites, good to about 3 m")
assert "sky" in g.verdict({"devices": {"x": {}}, "sky": {"uSat": 0, "nSat": 0}, "tpv": {"mode": 1}})[1]
print("all fine")
