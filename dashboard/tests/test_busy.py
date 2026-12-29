"""A radio that is busy with something that shouldn't be cut off, as writing its firmware: what Dashboard does then (OpenPMR's design of 29 December 2026). A pretended radio."""
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import connectors  # noqa: E402
import sleepguard  # noqa: E402
from run_tests import run_all  # noqa: E402

keep = tempfile.TemporaryDirectory()
connectors.KEEP = keep.name
PRETEND = r'''
import json, sys, threading, time
out = threading.Lock()
def tell(**m):
    with out: print(json.dumps(m), flush=True)
S = {}
def flash():
    end = time.monotonic() + S.get("takes", 1.5)
    while time.monotonic() < end:
        try: tell(type="busy", on=True, why="The radio's firmware is being written. Leave the radio on.", interrupt=S.get("interrupt", False), part=0.4)
        except OSError: pass
        time.sleep(0.1)
    if S.get("hangs"): time.sleep(60)
    open("written", "w").close()
    try: tell(type="busy", on=False)
    except OSError: pass
work = threading.Thread(target=flash)
for line in sys.stdin:
    m = json.loads(line); t, i = m["type"], m.get("id")
    if t == "hello":
        S = m["settings"]
        tell(type="radio", name="Pretend", can=["tune"], hears=[[1e5, 3e7]]); tell(type="state", hz=7100000, mode="LSB", sending=False); work.start()
    if t == "stop": continue            # no answer: it is busy
    if t == "bye": break
    if i is not None: tell(type="done", id=i)
work.join()
'''


class Bench:
    def __init__(self, **settings):
        self.top = tempfile.TemporaryDirectory()
        self.folder = f"{self.top.name}/pretend"
        os.mkdir(self.folder)
        with open(f"{self.folder}/connector.py", "w") as f:
            f.write(PRETEND)
        with open(f"{self.folder}/connector.json", "w") as f:
            json.dump({"name": "Pretend radio", "speaks": [1], "run": [sys.executable, "-I", "connector.py"], "settings": [{"id": k, "default": v} for k, v in settings.items()]}, f)
        self.said = []
        self.all = connectors.Connectors({}, lambda what, _r, m: self.said.append((what, m)), [self.top.name])
        self.key = self.all.add(connectors.find([self.top.name])[0], settings)
        self.all.start()
        self.radio = self.all.radios[self.key]
        self.until(self.all.busy, "busy")
        self.proc = self.radio.proc

    @staticmethod
    def until(ok, what, limit=8):
        end = time.monotonic() + limit
        while not ok():
            assert time.monotonic() < end, what
            time.sleep(0.02)

    def written(self):
        return os.path.exists(f"{self.folder}/written")


def test_what_it_says():
    b = Bench(takes=1)
    (r, w), = b.all.busy()
    assert r is b.radio and w == {"why": "The radio's firmware is being written. Leave the radio on.", "interrupt": False, "part": 0.4}, w
    assert b.all.busy([b.key]) and not b.all.busy([b.key + 1])
    b.until(lambda: not b.all.busy(), "over")
    assert b.said[-1] == ("busy", None) and b.written()
    b.all.end()


def test_it_may_finish_after_goodbye():
    """Disconnected in the middle: not killed after 4 seconds, and still known as busy until it is through."""
    b = Bench(takes=6)
    t = time.monotonic()
    b.all.drop(b.key)
    b.until(lambda: b.radio.status == "off", "goodbye")
    assert time.monotonic() - t > 3.5 and b.proc.poll() is None and not b.all.radios
    assert b.all.busy(), "nobody knows any more that it is still writing"
    b.until(lambda: b.proc.poll() is not None, "it ends")
    assert b.written() and b.proc.returncode == 0 and not b.all.busy()


def test_dashboard_ends_and_it_goes_on():
    b = Bench(takes=6)
    t = time.monotonic()
    b.all.end()
    assert 3.5 < time.monotonic() - t < 5.5 and b.proc.poll() is None, "the dashboard waited, or it was killed"
    b.until(b.written, "written")


def test_one_that_may_be_cut_off():
    b = Bench(takes=30, interrupt=True)
    b.all.end()
    assert b.proc.poll() is not None and not b.written()


def test_one_that_hangs_holds_up_nobody():
    connectors.BUSY = 1
    try:
        b = Bench(takes=0.5, hangs=True)
        b.until(lambda: not b.all.busy(), "it counts as busy for ever")
        b.all.drop(b.key)
        b.until(lambda: b.proc.poll() is not None, "it was never ended", 12)
    finally:
        connectors.BUSY = 30


def test_stop_doesn_t_end_it():
    """The red key ends every sending; a slow answer of one that writes its firmware is no reason to end it."""
    b = Bench(takes=4)
    b.all.stop()
    b.until(b.written, "written")
    assert b.radio.proc is b.proc and b.radio.status == "running"
    b.all.end()


def test_nonsense():
    r = connectors.Radio(type("F", (), {"defaults": dict, "listen": None, "key": "x"}), {}, lambda *_a: None)
    r.proc = object()
    r.take({"type": "busy", "on": True, "why": 7, "interrupt": "no", "part": 9})
    assert r.busy() == {"why": "The radio is busy.", "interrupt": True, "part": None} and not r.careful()
    r.take({"type": "busy"})
    assert r.busy() is None


def test_no_sleep_meanwhile():
    asked, real = [], sleepguard.inhibit
    sleepguard.inhibit = lambda _bus, what, why, mode: asked.append((what, why, mode)) or os.open(os.devnull, os.O_RDONLY)
    try:
        a = sleepguard.Awake(object())
        a.needed("")
        a.needed("The firmware is being written.")
        a.needed("The firmware is being written.")
        assert asked == [("sleep:idle", "The firmware is being written.", "block")] and a.fd is not None
        fd = a.fd
        a.needed("")
        assert a.fd is None
        try:
            os.fstat(fd)
            raise AssertionError("the computer is kept awake for ever")
        except OSError:
            pass
    finally:
        sleepguard.inhibit = real


def test_the_updaters_ports_are_left_alone():
    """5680:5740 is the radio's port, also while it is updated; 0483:df11 its chip's own updater. No program of ours opens either to look what it is."""
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
    for top, _dirs, files in os.walk(here):
        for f in files:
            if f.endswith((".py", ".json", ".sh")) and "tests" not in top and "__pycache__" not in top:
                with open(os.path.join(top, f), encoding="utf8", errors="replace") as x:
                    text = x.read().lower()
                assert "df11" not in text and "5680" not in text.replace("0.5680", ""), f"{f} knows the number of the updater: what for?"


if __name__ == "__main__":
    run_all(globals(), "busy")
