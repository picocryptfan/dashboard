"""The rounds of a receiver, hour by hour, with a pretended clock and receiver. Nothing is switched on."""
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import rounds  # noqa: E402
from rounds import Rounds, hops, resting  # noqa: E402

T0 = 1_800_000_000
ALL = {"ships", "aprs", "aircraft", "sensors", "marine", "js8", "navtex", "channel"}


def run(hours, rest, every, can=ALL, heard=lambda j, s: True, last=None):
    """[(minute, job)] whenever it changes, and the share of the time at each."""
    r, was, out, share = Rounds(last), None, [], {}
    for t in range(0, int(hours * 3600), 10):
        j = r.next(T0 + t, rest, every, can, heard=heard)
        share[j] = share.get(j, 0) + 10 / (hours * 3600)
        if j != was:
            out.append((t / 60, j))
            was = j
    return out, share


def test_on_land():
    out, share = run(6, "aprs", hops({}, "auto", False), last={"marine": T0})
    assert out[0] == (0, "ships")                           # the map fills at once
    n = [j for _m, j in out].count("ships")
    assert 18 <= n <= 24 and share["aprs"] > 0.8, (n, share)
    assert set(share) == {"aprs", "ships"}
    out, share = run(13, "aprs", hops({}, "auto", False))
    assert [j for _m, j in out].count("marine") == 3, out     # at the start and every six hours
    for (m, j), (m2, _j) in zip(out, out[1:]):                # never from hop to hop
        assert j != "aprs" or m2 - m >= rounds.REST_S / 60


def test_at_sea():
    e = hops({"aprs": 15, "aircraft": 15}, "auto", True)
    assert e == {"marine": 360} and hops({"aprs": 15}, "js8", True)["aprs"] == 15
    assert run(5, "ships", e, last={"marine": T0})[0] == [(0, "ships")]


def test_resting():
    assert resting("auto", False, ALL) == "aprs" and resting("auto", True, ALL) == "ships"
    assert resting("js8", False, ALL) == "js8" and resting("js8", False, {"aprs", "ships"}) == "aprs"      # an RTL-SDR has no shortwave
    assert resting("auto", False, set()) is None


def test_where_nothing_is_heard():
    n = lambda heard: [j for _m, j in run(12, "aprs", {"ships": 15}, heard=heard)[0]].count("ships")
    assert n(lambda j, s: False) < n(lambda j, s: True) / 3


def test_changes_on_the_way():
    r = Rounds()
    assert r.next(T0, "aprs", {}, ALL) == "aprs"
    assert r.next(T0 + 20, "ships", {"aprs": 15}, ALL) == "ships" and not r.hop       # the marine map was opened
    r = Rounds({"marine": 0})
    assert r.next(T0, "aprs", {"marine": 360}, ALL) == "marine" and r.next(T0 + 60, "aprs", {"marine": 360}, ALL) == "marine"
    assert r.next(T0 + 70, "aprs", {"marine": 360}, ALL, gone=True) == "aprs"          # the forecast is written down
    assert r.next(T0 + 600, "aprs", {"marine": 360}, ALL) == "aprs"
    assert Rounds().next(T0, None, {}, set()) is None


class App(rounds.RoundsKeys):
    def __init__(self, usb=("rtlsdr",), rig=False, **s):
        self.settings, self.state, self.said, self.did = {"rounds_on": True, **s}, {}, [], []
        self.usb, self.sdr_changing, self.tx, self.vhf_casts = set(usb) | ({"rig"} if rig else set()), False, None, [{"ts": T0}]
        self.wf = type("Wf", (), {"proc": None})()
        self.ships = type("Ships", (), {"local_last": 1e12})()
        self.radios_there, self.save_settings, self.rx_opts = lambda: self.usb, lambda: None, lambda: []
        self.run_sdr = lambda a, done: self.did.append(tuple(a))
        self.sdr_start_unit = lambda cmd, state, done, restart=True: self.did.append((state, cmd))
        self.sdr_listen = lambda hz, mode, *a, **k: self.did.append(("listen", hz, mode, k["dev"]))
        self.co_rest, self.co_listen = lambda dev, done: self.did.append(("coast", dev)), lambda: self.did.append("told of new ones")
        self.marine_start = lambda dev, done, minutes: self.did.append(("marine", dev, minutes))


def test_the_user_comes_first():
    a = App()
    a.rounds_go("", T0)
    assert a.did == [("ships", "rtlsdr")] and a.rounds_making()
    a.rounds_go("ships rtlsdr", T0 + 10)
    assert len(a.did) == 1
    a.rounds_go("ships rtlsdr", T0 + 130)
    assert a.did[-1] == ("aprs", "rtlsdr")
    for job in ("listen rtlsdr 156800000 fm speaker", "scan rtlsdr x", "aircraft rtlsdr", "marine rtlsdr"):
        a.rounds_go(job, T0 + 200)                          # the user took it for something else
        assert len(a.did) == 2 and not a.rounds_making() and "wait" in a.rd_says, job
    a.rounds_go("", T0 + 210)
    assert len(a.did) == 2                                  # not the moment it is free
    a.rounds_go("", T0 + 230)
    assert len(a.did) == 3 and a.rounds_making()
    a = App()
    a.tx = object()
    a.rounds_go("", T0)
    assert not a.did


def test_radios():
    a = App((), rig=True)                                   # a transceiver is never sent around
    a.rounds_go("", T0)
    assert not a.did and "none is plugged in" in a.rd_says
    a = App(("rtlsdr",), rounds_rest="js8", rounds_every={"ships": 0})
    a.rounds_go("", T0)
    assert a.did == [("aprs", "rtlsdr")]
    a = App(("hackrf",), rounds_rest="js8", rounds_every={"ships": 0})
    a.rounds_go("", T0)
    state, cmd = a.did[0]
    assert state.startswith("listen hackrf ") and state.endswith(" usb apps") and "sdr_audio" in cmd, a.did
    a.rounds_go(state, T0 + 20)
    assert len(a.did) == 1 and a.rounds_making()
    a = App(("rtlsdr",), rounds_rest="channel", rounds_channel={"hz": 156_800_000, "mode": "fm"}, rounds_every={"ships": 0})
    a.rounds_go("", T0)
    assert a.did == [("listen", 156_800_000, "fm", "rtlsdr")]
    a = App()
    a.state["base"], a.vhf_casts = "marine", []
    a.rounds_go("", T0)
    assert a.did == [("marine", "rtlsdr", 7)]


def test_navtex():
    a = App(("rtlsdr",), rounds_rest="navtex", rounds_every={"ships": 0})       # doesn't hear 518 kHz
    a.rounds_go("", T0)
    assert a.did == [("aprs", "rtlsdr")]
    a = App(("malachite",), rounds_rest="navtex", rounds_every={"ships": 0, "marine": 0})
    a.rounds_go("", T0)
    assert a.did == [("coast", "malachite")] and "resting on NAVTEX" in a.rd_says, (a.did, a.rd_says)
    a.rounds_go("coast malachite", T0 + 300)
    assert len(a.did) == 1 and a.rounds_making()
    a = App(("hackrf",), rounds_rest="navtex", rounds_every={"ships": 0, "marine": 0}, coast={"khz": {"navtex": 4_209_500}})      # hears that one, but not 518
    a.rounds_go("", T0)
    assert a.did == [("coast", "hackrf")]
    a = App(("malachite",), rounds_rest="navtex")           # still running from before
    a.rounds_go("coast malachite", T0)
    assert a.rounds_making() and "told of new ones" in a.did
    a = App(("malachite",), rounds_rest="aprs")             # that one the user started
    a.rounds_go("coast malachite", T0)
    assert not a.did and not a.rounds_making()


def test_after_a_restart():
    a = App()
    a.rounds_go("aprs rtlsdr", T0)                          # still running from before
    assert a.did and a.rounds_making()


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_") and callable(f):
            f()
    print("rounds tests: all passed")
