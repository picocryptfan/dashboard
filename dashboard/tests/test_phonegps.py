"""A phone's position over Wi-Fi: a made-up phone on this computer. No firewall is touched."""
import os
import socket
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import phonegps  # noqa: E402

PORT = 38998


def nmea(body):
    x = 0
    for c in body:
        x ^= ord(c)
    return f"${body}*{x:02X}"


def rmc(t="120000.00", lat="4339.192", ns="N", lon="07922.992", ew="W", ok="A", kn="10.0", mode="A"):
    return nmea(f"GNRMC,{t},{ok},{lat},{ns},{lon},{ew},{kn},90.0,281226,,,{mode}")


def gga(t="120000.00", quality="1", hdop="0.8", alt="76.0"):
    return nmea(f"GNGGA,{t},4339.192,N,07922.992,W,{quality},12,{hdop},{alt},M,-36.0,M,,")


def test_lines():
    r = phonegps.Reader()
    assert r.line(gga(), 0)["speed"] is None, "a phone that only sends this sentence"
    p = r.line(rmc("120001.00"), 1)
    assert abs(p["lat"] - 43.6532) < 1e-6 and abs(p["lon"] + 79.38320) < 1e-4 and abs(p["speed"] - 5.144) < 0.01 and p["track"] == 90 and p["altMSL"] == 76 and p["mode"] == 3 and p["eph"] == 4
    assert r.line(rmc("120001.00"), 1.1) is None, "the same moment twice"
    assert r.line(gga("120002.00"), 2) is None and r.line(rmc("120002.00", lat="3351.000", ns="S", lon="15112.000", ew="E"), 2)["lat"] == -33.85
    r.line(nmea("GPGST,120003.00,,,,,1.5,2.0,3.0"), 3)
    assert r.line(rmc("120003.00"), 3)["eph"] == 2.5
    assert r.line(rmc("120020.00"), 20)["eph"] == 15 and "altMSL" not in r.line(rmc("120021.00"), 21), "old additions don't count"


def test_wrong_lines():
    r = phonegps.Reader()
    good = rmc()
    for bad in (good[:-1] + ("0" if good[-1] != "0" else "1"), good.split("*")[0], rmc(ok="V"), rmc(mode="N"), rmc(mode="E"), rmc(mode="S"), rmc(lat=""), rmc(lat="9939.192"), rmc(lat="4399.000"), rmc(ns="E", lat="4339.192x"),
                rmc(lat="0000.000", lon="00000.000"), gga(quality="0"), gga(quality="8"), "", "$", "hello", nmea("GNRMC,"), nmea("GNGGA"), nmea("PQTX,1"), "\x00" * 400):
        assert r.line(bad, 0) is None, bad
    assert r.line(good + "\r\n", 0)


def until(what, s=3):
    end = time.monotonic() + s
    while not what() and time.monotonic() < end:
        time.sleep(0.02)
    return what()


def test_udp_and_tcp():
    got = []
    ph = phonegps.Phone(got.append, PORT, open_firewall=False)
    ph.start()
    assert ph.on and "port 38998" in ph.says() or "no Wi-Fi" in ph.says(), ph.says()
    u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    u.sendto(b"rubbish\xff\xfe", ("127.0.0.1", PORT))
    u.sendto(nmea("GNGSA,A,1").encode(), ("127.0.0.1", PORT))
    time.sleep(0.1)
    assert ph.who is None, "nobody yet"
    u.sendto((gga() + "\r\n" + rmc() + "\r\n").encode(), ("127.0.0.1", PORT))
    assert until(lambda: got) and ph.there() and "accurate to about 4 m" in ph.says()
    c = socket.create_connection(("127.0.0.1", PORT))
    line = (rmc("120005.00", lat="4340.000") + "\r\n").encode()
    c.sendall(line[:20])
    time.sleep(0.05)
    c.sendall(line[20:])
    assert until(lambda: len(got) > 1) and round(got[-1]["lat"], 4) == 43.6667, "a line in two pieces"
    ph.take(rmc("120006.00", lat="1000.000").encode(), "10.0.0.66")
    ph.take(rmc("120006.00", lat="1000.000").encode(), "8.8.8.8")
    assert len(got) == 2, "somebody else, and somebody from the internet"
    ph.heard_at -= 60
    ph.take(rmc("120006.00", lat="1000.000").encode(), "8.8.8.8")
    assert len(got) == 2
    ph.take(rmc("120007.00").encode(), "10.0.0.66")
    assert len(got) == 3 and ph.who == "10.0.0.66", "another phone, after the first went silent"
    ph.stop()
    assert not ph.on and not ph.there() and ph.says() == ""
    ph.start()
    assert ph.on, "on again at once: " + ph.error
    for _ in range(40):
        ph.stop()
        ph.start()
        assert ph.on, "off and on many times: " + ph.error
    other = phonegps.Phone(got.append, PORT, open_firewall=False)
    other.start()
    assert not other.on and "Can't listen" in other.says()
    ph.stop()
    c.close()


def test_firewall_only_while_on():
    did = []
    was, phonegps.gpsshare.firewall = phonegps.gpsshare.firewall, lambda net, on, port, proto, note: did.append((net, on, port, proto))
    nets, phonegps.gpsshare.networks = phonegps.gpsshare.networks, lambda: [("192.168.7.2", "192.168.7.0/24")]
    ph = phonegps.Phone(lambda p: None, PORT + 1, open_firewall=True)
    ph.start()
    assert did == [("192.168.7.0/24", True, PORT + 1, "udp"), ("192.168.7.0/24", True, PORT + 1, "tcp")]
    phonegps.gpsshare.networks = lambda: [("10.1.1.2", "10.1.1.0/24")]
    ph.networks()
    assert [d[:2] for d in did[2:]] == [("192.168.7.0/24", False)] * 2 + [("10.1.1.0/24", True)] * 2
    ph.stop()
    assert [d[:2] for d in did[6:]] == [("10.1.1.0/24", False)] * 2 and not ph.opened
    phonegps.gpsshare.firewall, phonegps.gpsshare.networks = was, nets


def test_apart():
    a = phonegps.Apart()
    assert a.look(0.15, 5, 5, 0) is None and a.look(3, 5, 5, 10) is None and a.look(3, 5, 5, 20) is None and a.look(3, 5, 5, 26) == 3
    assert a.look(0.1, 5, 5, 27) is None and a.look(3, 5, 5, 28) is None, "it has to last again"
    assert a.look(0.4, 100, 50, 0) is None and a.look(0.4, 100, 50, 99) is None, "rough ones may differ"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok ", name)
    print("phone gps: all passed")
