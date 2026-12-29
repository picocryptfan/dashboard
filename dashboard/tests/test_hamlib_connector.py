"""OpenPMR's connector for the radios of Hamlib, as it comes with Dashboard, on Hamlib's own made-up radio (model 1): nothing real is behind it."""
import os
import shutil
import sys
import tempfile
import time

TOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [TOP, os.path.dirname(os.path.abspath(__file__))]
import connectors  # noqa: E402
from run_tests import run_all  # noqa: E402

TMP = tempfile.mkdtemp()
connectors.KEEP = f"{TMP}/keep"


def found():
    f = next(f for f in connectors.find([connectors.OWN]) if f.key == "hamlib")
    assert not f.wrong and f.ours and f.listen == ["--listen-only"], f.wrong
    return f


def until(ok, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not ok():
        time.sleep(0.02)
    return ok()


def programs(r):
    """The words of the program that runs."""
    with open(f"/proc/{r.proc.pid}/cmdline", encoding="utf8") as f:
        return f.read().split("\0")


def test_only_listening_until_somebody_says_otherwise():
    settings = {}
    c = connectors.Connectors(settings, lambda *_a: None, [connectors.OWN])
    key = c.add(found(), {"model": "1"})
    try:
        assert c.entry(key)["listen"] is True and c.start() == []
        r = c.radios[key]
        assert until(lambda: r.can and r.state.get("hz")), (r.why, list(r.notes))
        assert "--listen-only" in programs(r) and "send" not in r.can and not r.about["sends"], (r.can, r.about["sends"])
        said = []
        r.tune(7_120_000, "USB", lambda *a: said.append(a))
        assert until(lambda: said) and said[0][0] and until(lambda: r.state["hz"] == 7_120_000), said
        said.clear()
        n = r.hold(lambda *a: said.append(a))
        assert said == [(False, "This radio is set to only listen.")] and not r.still(n)
        time.sleep(1)
        assert not r.sending
        # past Dashboard's own word: the program itself refuses too
        r.ask("send", lambda *a: said.append(a), press=99, on=True)
        assert until(lambda: len(said) == 2) and not said[1][0] and not r.sending, said
    finally:
        c.radios[key].end()


def test_sending_once_it_is_allowed():
    c = connectors.Connectors({}, lambda *_a: None, [connectors.OWN])
    key = c.add(found(), {"model": "1"}, listen=False)
    c.start()
    r = c.radios[key]
    try:
        assert until(lambda: "send" in r.can and r.state.get("hz")), (r.why, list(r.notes))
        assert "--listen-only" not in programs(r)
        n = r.hold()
        assert until(lambda: r.sending, 4)
        for _ in range(6):
            time.sleep(0.25)
            assert r.still(n)
        assert r.sending
        r.release(n)
        assert until(lambda: not r.sending, 4)
        r.hold()                                # nobody repeats this one
        assert until(lambda: r.sending, 4) and until(lambda: not r.sending, 4) and r.state.get("ended") == "no-repeat", r.state
    finally:
        r.end()


def test_the_yes_covers_the_words_for_listening():
    f = found()
    was = f.sign()
    f.listen = ["--something-else"]
    assert f.sign() != was
    f.listen = []
    assert not connectors.Connectors({}, None).only_listens({}, f), "a program that has no such words can't be kept from sending by them"


if __name__ == "__main__":
    if not shutil.which("rigctl"):
        print("hamlib connector: Hamlib isn't here, not checked")
        sys.exit()
    try:
        run_all(globals(), "hamlib connector")
    finally:
        shutil.rmtree(TMP, True)
