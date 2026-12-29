"""Fast checks of the logic that must never be wrong (no window, no network, no radio).
Run: python3 tests/test_logic.py"""
import os
import sys
import time

import numpy as np  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import assistant  # noqa: E402
import procs      # noqa: E402
import sats       # noqa: E402
from run_tests import run_all  # noqa: E402


def test_layout_that_does_not_start():
    """The second layout is given up after two starts that didn't last, so the dashboard always comes up."""
    import json
    import tempfile

    import gridsquare
    import store
    d = tempfile.mkdtemp()
    keep = gridsquare.STATE, gridsquare.TRYING, store.READONLY, os.environ.pop("TD_LAYOUT", None)
    gridsquare.STATE, gridsquare.TRYING, store.READONLY = f"{d}/state.json", f"{d}/tries.json", False
    try:
        assert [gridsquare.chosen_layout() for _ in range(4)] == ["chart", "chart", "cards", "cards"], "the safe start after two that didn't last"
        gridsquare.tries(0)                                             # what a start that lasts leaves behind, and the key "Start as usual"
        assert gridsquare.chosen_layout() == "chart"
        with open(gridsquare.TRYING, "w") as f:
            json.dump({"times": 2, "version": 1}, f)
        assert gridsquare.chosen_layout() == "chart", "after an update it is tried in the usual way again"
        # the usual one breaks while it starts: noted, and the program starts again, now with the safe start
        gridsquare.tries(0)
        again, hook = [], sys.excepthook
        app = type("App", (), {"layout": "chart", "testing": False, "start_up": lambda self: 1 / 0})()
        keep_exec, os.execv, sys.excepthook = os.execv, lambda *a: again.append(a), lambda *a: None
        try:
            gridsquare.Dashboard.do_activate(app)
            assert len(again) == 1 and gridsquare.chosen_layout() == "cards" and "ZeroDivisionError" in store.read_json(gridsquare.TRYING, {})["why"]
            app.layout = "cards"
            try:
                gridsquare.Dashboard.do_activate(app)
                raise AssertionError("the safe start must not start itself again and again")
            except ZeroDivisionError:
                pass
        finally:
            os.execv, sys.excepthook = keep_exec, hook
    finally:
        gridsquare.STATE, gridsquare.TRYING, store.READONLY = keep[:3]
        if keep[3]:
            os.environ["TD_LAYOUT"] = keep[3]


def test_every_import_loads():
    """Each outside library the code uses must be installed (removing an unrelated package once took scipy)."""
    import ast
    import glob
    import importlib
    top = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
    own = {os.path.basename(f)[:-3] for f in glob.glob(top + "/*.py")}
    other_env = {"meshbridge", "meshcorebridge", "meshport", "tts_server"}          # these run in their own venv
    missing = []
    for f in glob.glob(top + "/*.py"):
        if os.path.basename(f)[:-3] in other_env:
            continue
        for n in ast.walk(ast.parse(open(f).read())):
            names = ([a.name for a in n.names] if isinstance(n, ast.Import) else
                     [n.module] if isinstance(n, ast.ImportFrom) and n.module else [])
            for m in names:
                if m.split(".")[0] in own or m.split(".")[0] in sys.stdlib_module_names or m.startswith("gi.") or m in ("piper", "regional_data"):    # the voice has its own Python; regional.py does without the other
                    continue
                try:
                    importlib.import_module(m)
                except ImportError:
                    if m == "SoapySDR":                 # only for scanning; the page says so
                        continue
                    missing.append(f"{m} ({os.path.basename(f)})")
    assert not missing, missing


def direct(q):
    return assistant.direct_answer(q, assistant.search_freqs(q, 6))


def test_emergency_answers():
    for q in ("what is the marine distress channel", "Mayday", "boat emergency frequency", "vhf distress freq",
              "coast guard channel", "SOS"):
        a = direct(q)
        assert a and "channel 16, 156.800 MHz" in a and "121.500 MHz" in a and "911" in a, (q, a)
    for q in ("signs of respiratory distress", "emergency shelter building", "how do I treat hypothermia?"):
        assert direct(q) is None, q


def test_channel_answers():
    assert "27.185 MHz" in direct("CB trucker channel")
    first = direct("Marine weather channels").splitlines()[1]
    assert "Ch 21B: 161.650 MHz" in first, first
    assert "156.800" in direct("what frequency is marine channel 16")
    assert direct("how to tie a bowline") is None
    assert direct("what frequency is the zzyzx repeater") is None


def test_parse_log():
    p = assistant.parse_log
    assert p("log VE3ABC 20m SSB 59 57 grid FN25dk note met at 59 km") == {
        "call": "VE3ABC", "band": "20m", "mode": "SSB", "rst_sent": "59", "rst_rcvd": "57", "gridsquare": "FN25dk",
        "comment": "met at 59 km"}
    assert p("log 20m VE3ABC")["call"] == "VE3ABC"
    r = p("worked k1a 14.250 usb 59")
    assert (r["call"], r["freq"], r["mode"], r["rst_sent"]) == ("K1A", 14250000, "SSB", "59")
    assert p("log VE3ABC/P 2m fm")["call"] == "VE3ABC/P"
    assert p("log FN25dk 20m") is None and p("how does a log splitter work") is None


def test_satellite_passes():
    s = sats.Sat("ISS", "1 25544U 98067A   08264.51782528 -.00002182  00000-0 -11606-4 0  2927",
                 "2 25544  51.6416 247.4627 0006703 130.5360 325.0288 15.72125391563537", ("ISS",))
    start = 1221912000.0                                    # 20 Sep 2008, when these orbit data are from
    t = start + np.arange(0, 86400, 977)
    one_by_one = [s.look(x, 43.64, -79.38)[1] for x in t]
    assert np.abs(s.heights(t, 43.64, -79.38) - one_by_one).max() < 1e-3
    ps = s.passes(43.64, -79.38, start)
    assert 3 <= len(ps) <= 8 and all(p["aos"] < p["tca"] < p["los"] and p["los"] - p["aos"] < 800 and p["max_el"] >= 10 for p in ps), ps
    assert all(abs(s.look(p[k], 43.64, -79.38)[1]) < 0.05 for p in ps for k in ("aos", "los"))


def test_tied_process():
    t = procs.Tied(["sleep", "60"])
    assert t.running()
    t.stop()
    time.sleep(0.5)
    assert not t.running()
    t = procs.Tied(["true"])
    time.sleep(0.5)
    assert not t.running()


if __name__ == "__main__":
    run_all(globals(), "logic")
