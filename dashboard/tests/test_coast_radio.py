"""NAVTEX and weather fax from made-up sound: noise, drift, fading, a chart taken from the middle; the program around them; the list of stations. No receiver needed."""
import io
import json
import os
import sys
import tempfile

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import coast  # noqa: E402
import navtex  # noqa: E402
import sea_decode  # noqa: E402
import wxfax  # noqa: E402

RATE = 12000
WORDS = "141200 UTC DEC 26\nEXAMPLE COAST RADIO\nNAVIGATIONAL WARNING 417/26\nLIGHT BUOY 43-39.2N 079-23.0W UNLIT.\nKEEP CLEAR (0.5 MILE)"
rng = np.random.default_rng(1)


def noisy(x, db, rate=RATE):
    """db: the signal over the noise in 3 kHz."""
    return x + rng.normal(size=len(x)) * np.sqrt(np.mean(x ** 2) / 10 ** (db / 10) * rate / 6000)


def fed(reader, x, step=2400):
    got = []
    for i in range(0, len(x), step):
        got += reader.feed(x[i:i + step])
    return got


def test_navtex():
    text = f"ZCZC KA17\n{WORDS}\nNNNN\n"
    for db, how in ((30, {}), (3, {"f0": 1700, "ppm": -60, "turned": True}), (-3, {"f0": 1007})):
        got = fed(navtex.Reader(RATE, 518000), np.concatenate([rng.normal(size=20000) * 0.01, noisy(navtex.sound(text, RATE, **how), db)]))
        assert len(got) == 1 and got[0]["text"] == WORDS and got[0]["whole"] and got[0]["unclear"] == 0 and (got[0]["station"], got[0]["subject"], got[0]["number"]) == ("K", "A", "17"), (db, got)
    got = fed(navtex.Reader(RATE), noisy(navtex.sound(text, RATE), -9))
    for a, b in zip(got[0]["text"], WORDS) if got and len(got[0]["text"]) == len(WORDS) else ():
        assert a in (b, "_") or got[0]["unclear"] > 0.03, "much noise: unclear, and not something else"


def test_navtex_in_pieces():
    x = navtex.sound(f"ZCZC KE02\n{WORDS}\nNNNN\nZCZC KB03\n{WORDS[:60]}", RATE)
    got = fed(r := navtex.Reader(RATE), noisy(x[:int(len(x) * 0.97)], 15), 1111)
    assert [g["number"] for g in got] == ["02"] and r.now["number"] == "03"
    last = r.end(False)
    assert last[0]["whole"] is False and last[0]["text"].startswith("141200"), "cut off, and it says so"
    middle = fed(navtex.Reader(RATE), noisy(np.concatenate([x[int(len(x) * 0.2):], rng.normal(size=RATE * 9) * 0.5]), 15))
    assert middle and middle[-1]["station"] in ("K", ""), "joined in the middle"
    assert not fed(r := navtex.Reader(RATE), rng.normal(size=RATE * 25)) and r.f0 is None, "noise is nothing"


def page():
    p = np.ones((160, wxfax.WIDE))
    p[8:12, 60:1750] = p[-12:-8, 60:1750] = p[8:-8, 60:64] = p[8:-8, 1746:1750] = 0
    p[60:90, 300:900] = 0
    return p


def test_fax():
    p = page()
    for db, how in ((30, {}), (10, {"ppm": 90, "off": 40, "white_pulse": False})):
        got = fed(wxfax.Reader(RATE, 9110000), noisy(wxfax.sound(p, RATE, **how), db))
        assert len(got) == 1 and got[0].whole and got[0].edge and abs(len(got[0].rows) - 160) <= 2, [len(g.rows) for g in got]
        seen = wxfax.picture(got[0]) / 255
        assert np.mean(seen[70:80, 330:870]) < 0.35 and np.mean(seen[100:140, 100:1700]) > 0.75, "black where it is black"
        top, bottom = (int(np.argmin(np.mean(seen[y:y + 8, 20:200], 0))) + 20 for y in (30, 130))
        assert abs(top - bottom) <= 5 and abs(top - 62) <= 20, f"upright, and the edge at the edge: {db} {top} {bottom}"
    r = wxfax.Reader(RATE)
    x = noisy(wxfax.sound(p, RATE, start=False, stop=False), 25)
    r.feed(x[:3000])
    r.begin()
    assert not fed(r, x[3000:]) and len(got := r.end()) == 1 and not got[0].whole and not got[0].edge
    assert not fed(r := wxfax.Reader(RATE), rng.normal(size=RATE * 30)) and r.phase == "waiting"


def test_program():
    sea_decode.EACH_S = 0
    with tempfile.TemporaryDirectory() as d:
        x = navtex.sound(f"ZCZC KA17\n{WORDS}\nNNNN\n", 44100)
        sound = lambda y: io.BytesIO((np.clip(y * 0.5, -1, 1) * 32767).astype("<i2").tobytes())            # noqa: E731
        sea_decode.run("navtex", 518000, 44100, d, sound(noisy(x, 20, 44100)))
        sea_decode.run("navtex", 518000, 44100, d, sound(noisy(x, 20, 44100)))
        got = sea_decode.listing(d)
        assert len(got) == 1 and got[0]["text"] == WORDS and got[0]["hz"] == 518000, "the same number twice is one text"
        with open(f"{d}/now.json") as f:
            assert json.load(f)["state"] == "off"
        sea_decode.run("fax", 9110000, RATE, d, sound(wxfax.sound(page(), RATE)))
        chart = sea_decode.listing(d)[0]
        assert chart["kind"] == "fax" and chart["whole"], chart
        assert os.path.getsize(chart["path"] + ".png") > 1000 and os.path.exists(f"{d}/now.png"), os.listdir(d)
        sea_decode.tidy(d, chart["at"] + 8 * 86400, 14)
        assert [m["kind"] for m in sea_decode.listing(d)] == ["navtex"]


def test_from_a_connected_radio():
    import base64
    import time

    import cm_coast

    class Radio:
        status = "running"
    x = noisy(navtex.sound(f"ZCZC KE05\n{WORDS}\nNNNN\n", RATE), 20)
    data = (np.clip(x * 0.5, -1, 1) * 32767).astype("<i2").tobytes()
    with tempfile.TemporaryDirectory() as d:
        f = cm_coast.Feed("navtex", 518000, d, Radio())
        for i in range(0, len(data), 48000):
            f.put({"rate": RATE, "data": base64.b64encode(data[i:i + 48000]).decode()})
        assert not f.over()
        end = time.monotonic() + 25
        while not sea_decode.listing(d) and time.monotonic() < end:
            time.sleep(0.2)
        reader = f.proc
        f.end()
        assert sea_decode.listing(d)[0]["text"] == WORDS
        reader.wait(20)                         # it writes that it is off, and the folder goes after this
        Radio.status = "given up"
        assert f.over()
    c = cm_coast.command("hackrf", "navtex", 518000, "/a b/c")
    assert "-f 517000 -M usb -s 24000 -" in c and c.endswith("navtex 518000 24000 '/a b/c'") and " sound 9108100 usb --rate 24000" in cm_coast.command("malachite", "fax", 9110000, "/x")
    assert cm_coast.places("BUOY 43-39.2N 079-23.0W AND 10-30S 151-12.5E, 141200 UTC") == [(43 + 39.2 / 60, -(79 + 23 / 60)), (-10.5, 151 + 12.5 / 60)]


def test_new_ones_are_told():
    """While the rounds rest there, a message is told once, on whatever page is open; repeats and old ones are not; and the watch ends by itself."""
    import cm_coast
    with tempfile.TemporaryDirectory() as d:
        def write(name, **m):
            with open(f"{d}/{name}.json", "w") as f:
                json.dump({"kind": "navtex", "station": "", "subject": "B", "number": "05", "hz": 518000, "at": 1, "text": "x", "whole": True, "unclear": 0, **m}, f)
        write("100")
        p, told, on = cm_coast.CoastPage(), [], [True]
        p.co_folder, p.me, p.testing, p.toast, p.co_on = d, (43.6, -79.4), True, told.append, lambda: on[0]
        real, cm_coast.GLib.timeout_add_seconds = cm_coast.GLib.timeout_add_seconds, lambda s, f: 7
        try:
            p.co_listen()
        finally:
            cm_coast.GLib.timeout_add_seconds = real
        assert p.co_watch() and not told
        write("200")
        write("300", kind="fax")
        write("400", again=5)
        assert p.co_watch() and p.co_watch() and len(told) == 1 and "Weather warning" in told[0], told
        on[0] = False
        assert [p.co_watch() for _ in range(6)] == [True] * 5 + [False] and p.co_watching is None


def test_stations():
    assert len(coast.STEADY) > 100 and {ch for _n, ch, _a, _b in coast.STEADY} <= {"21B", "23B", "25B", "28B", "83B", "WX1", "WX2", "WX3"}
    assert all(41 < la < 77 and -142 < lo < -47 for _n, _c, la, lo in coast.STEADY) and len(coast.NAVTEX) == 12
    assert coast.next_navtex("B", 0) == 600 and coast.next_navtex("B", 600) == 600 + 14400 and coast.next_navtex("Z") is None
    assert coast.navtex_name("D", 518, (54, -130)) == "Digby Island" and coast.navtex_name("D", 490, (50, -66)) == "Moisie" and coast.navtex_name("D", 518, (50, 0)) == ""
    assert coast.fax_near((48, -125))[0][1] == "NMC" and coast.fax_best((4235, 6340.5, 9110, 12750), 12) == 9110 and coast.fax_best((4235, 6340.5, 9110), 23) == 4235


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok ", name, flush=True)
    print("coast radio: all passed")
