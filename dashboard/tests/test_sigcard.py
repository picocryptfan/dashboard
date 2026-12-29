"""From the touch on a question mark to the answer and the saved name, with a made-up receiver. Run by tests/offscreen.sh."""
import os
import sys
import tempfile
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
import numpy as np  # noqa: E402
from gi.repository import Adw, GLib, Gtk  # noqa: E402
from scipy import signal  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cm_sigcard  # noqa: E402
import sdr_jobs  # noqa: E402
import sigid  # noqa: E402
import sigmarks  # noqa: E402

RATE = 960_000


class Falls:
    proc, lo, hi, asked = True, 144e6, 148e6, None
    queue_draw = staticmethod(lambda: None)


class App(cm_sigcard.SignalCard):
    testing = sdr_changing = False

    def __init__(self, air):
        self.air, self.wf, self.settings, self.log = air, Falls(), {"auto_keyboard": False}, []

    def sdr_dev(self):
        return "rtlsdr"

    def cm_beside(self, name):
        self.log.append(name)

    def sdr_start_unit(self, cmd, state, done, restart=True):
        self.wf.proc = None
        path = cmd.split()[-1]
        self.air.tofile(path)
        done(True, "")

    def wf_again(self):
        self.wf.proc = True
        self.log.append("sweeping again")

    def sig_known(self, hz):
        return [("ham", "APRS", hz / 1e6, "FM", 0, "Packet positions", "fm")]

    def toast(self, text):
        self.log.append(text)


def wait(done, secs=60):
    c, end = GLib.MainContext.default(), time.time() + secs
    while not done() and time.time() < end:
        c.iteration(False)
        time.sleep(0.01)
    assert done(), "too slow"


def main():
    if not sigid.library() or sigid.prints() is None:
        print("no library here")
        return
    Adw.init()
    s = sigid.search("aprs")[0]
    x, rng = sigid.read_sound(s["sound"], 4), np.random.default_rng(2)
    y = np.exp(2j * np.pi * np.cumsum(signal.resample_poly(x / np.abs(x).max(), 80, 1)) * 3000 / RATE)
    y = y * np.exp(-2j * np.pi * ((250_000 / RATE * np.arange(len(y))) % 1)) + (rng.normal(size=len(y)) + 1j * rng.normal(size=len(y))) * 0.35
    raw = np.empty(2 * len(y), np.uint8)
    raw[::2], raw[1::2] = np.clip(y.real * 60 + 127.5, 0, 255), np.clip(y.imag * 60 + 127.5, 0, 255)
    with tempfile.TemporaryDirectory(dir="/dev/shm") as d:
        sdr_jobs.RUN = d
        sigmarks.OWN = os.environ["TD_OWN_SIGNALS"] = f"{d}/own"              # for the program beside it too
        sdr_jobs.iq_rate, sdr_jobs.unit_active = lambda dev: RATE, lambda: False
        app = App(raw)
        win = Gtk.Window(child=app.signal_panel())
        app.on_signal_mark({"hz": 144_392_000, "width": 13_000, "db": 20})
        wait(lambda: app.sc_out)
        assert app.log == ["signal", "sweeping again"] and app.wf.proc, app.log
        assert app.sc_out["rank"][0]["id"] == s["id"] and app.sc_verdict.get_text() == "Most likely" and app.sc_save.get_sensitive(), app.sc_out
        assert not os.path.exists(f"{d}/what-is-this/signal.iq")             # the raw samples are gone
        app.sc_ask_name()
        assert app.sc_form.get_visible()
        app.sc_store()
        assert not sigmarks.own()                                              # no name, nothing saved
        app.sc_name.set_text("Digipeater on the hill")
        app.sc_store()
        assert sigmarks.named(144.39e6)["name"] == "Digipeater on the hill" and sigmarks.own()[0]["sound"], app.log
        app.air = rng.integers(100, 156, 4 * RATE, np.uint8)
        app.on_signal_mark({"hz": 144_600_000, "width": 13_000, "db": 20})
        wait(lambda: app.sc_out)
        assert app.sc_said.get_text().startswith("It was silent") and not app.sc_save.get_sensitive()
        app.air = raw
        app.on_signal_mark({"hz": 144_392_000, "width": 13_000, "db": 20})
        wait(lambda: app.sc_out)
        assert app.sc_out["rank"][0]["id"] < 0, app.sc_out                     # now it is ours... by its name
        app.sdr_dev = lambda: None
        app.on_signal_mark({"hz": 144_392_000, "width": 13_000, "db": 20})
        assert "plugged in" in app.sc_said.get_text()
        win.destroy()


main()
print("signal card: all passed", flush=True)
os._exit(0)
