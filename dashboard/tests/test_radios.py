"""Which radio does what: the choice for each task, what takes over, and what a tap then does. No radio is touched."""
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import page_radio  # noqa: E402
import radios  # noqa: E402
import sdr_ui  # noqa: E402

VHF, HF = 156_800_000, 7_074_000


def test_one_radio_does_all_it_can():
    for only in ("rtlsdr", "hackrf", "malachite", "rig"):
        assert radios.pick("listen", "auto", {only}, VHF) == (only, None)
    assert radios.pick("bands", "auto", {"rig"}, HF)[0] == "rig" and radios.pick("bands", "auto", {"hackrf"}, HF)[0] == "hackrf"
    r, why = radios.pick("bands", "auto", {"rtlsdr"}, HF)
    assert r is None and "24 MHz" in why
    for task in ("look", "follow", "marine"):               # no raw signal from a transceiver
        assert radios.pick(task, "auto", {"rig"})[0] is None
    assert radios.pick("listen", "auto", set())[0] is None


def test_several():
    all4 = {"rtlsdr", "hackrf", "malachite", "rig"}
    assert radios.pick("listen", "auto", all4, VHF)[0] == "hackrf" and radios.pick("bands", "auto", all4, HF)[0] == "rig"
    assert radios.pick("listen", "rig", all4, VHF) == ("rig", None)
    r, said = radios.pick("listen", "rig", {"rtlsdr"}, VHF)
    assert r == "rtlsdr" and said == "The transceiver isn't there: the RTL-SDR takes over."
    r, said = radios.pick("bands", "rtlsdr", {"rtlsdr", "rig"}, HF)
    assert r == "rig" and said == "The RTL-SDR can't do this: the transceiver takes over."
    assert radios.pick("listen", "rig", {"rtlsdr"}, VHF, others=False) == (None, "The transceiver isn't connected.")
    assert radios.pick("follow", "malachite", {"malachite", "rtlsdr"}, job="aircraft")[0] == "rtlsdr"
    assert radios.pick("follow", "malachite", {"malachite"}, job="ships")[0] == "malachite"
    assert radios.able("listen", all4, HF) == ["hackrf", "malachite", "rig"]


def test_antennas():
    s = {"antennas": {"rig": {"kind": "hf"}, "rtlsdr": {"kind": "vhf"}, "hackrf": {"kind": "own", "lo": 7, "hi": 7.3}, "malachite": {"kind": "own", "lo": 9, "hi": 3}}}
    there = {r: radios.reach(s, r, [(0.1, 60), (100, 180)] if r == "rig" else None) for r in ("rig", "rtlsdr", "hackrf", "malachite")}
    assert there == {"rig": [(0.1, 30)], "rtlsdr": [(30, 1766)], "hackrf": [(7, 7.3)], "malachite": [(0.01, 380), (404, 2000)]}, there
    assert radios.reach({"antennas": {"rig": {"kind": "hf"}}}, "rig") == [(0, 30)] and radios.reach({}, "rig") is None
    assert radios.able("listen", there, VHF) == ["rtlsdr", "malachite"] and radios.able("listen", there, HF) == ["hackrf", "malachite", "rig"]
    del there["malachite"]
    assert radios.able("follow", there, job="ships") == ["rtlsdr"]          # the HackRF has a 40 metre antenna on it
    r, why = radios.pick("listen", "rig", {"rig": there["rig"]}, VHF)
    assert r is None and why == "156.800 MHz is outside the range set for the transceiver (Radios page).", why


def test_antennas_by_name():
    s = {"antennas": {"rtlsdr": {"kind": "ham"}, "cx1": {"kind": "own", "lo": 7, "hi": 7.3}, "rig": {"kind": "own", "lo": 9, "hi": 3}, "hackrf": {"kind": "gone"}}}
    assert radios.reach(s, "rtlsdr") == [(136, 174), (400, 480)] and radios.reach(s, "hackrf") == [(1, 6000)], "one that was deleted keeps nothing away"
    assert radios.antenna(s, "cx1") == ("own", [(7, 7.3)]) and radios.reach(s, "cx1", [(0.1, 60)]) == [(7, 7.3)]
    assert radios.described(s) and not radios.described(s)
    assert s["my_antennas"] == [{"id": "a1", "name": "7 to 7.3 MHz", "ranges": [[7, 7.3]]}] and radios.antenna(s, "cx1") == ("a1", [(7, 7.3)]) and radios.antenna(s, "rig") == ("all", None)
    a = radios.keep_antenna(s, "Whip on the roof ", [(400, 480), (144, 148), (5, 5), (9, "x")])
    s["antennas"]["rig"] = {"kind": a}
    assert radios.antennas(s)[-1] == ("a2", "Whip on the roof", [(144, 148), (400, 480)]) and radios.reach(s, "rig", [(0.1, 60), (100, 180)]) == [(144, 148)]
    assert radios.keep_antenna(s, "", [(144, 148)], a) == a and radios.antennas(s)[-1] == ("a2", "Antenna", [(144, 148)])
    radios.drop_antenna(s, a)
    assert radios.antenna(s, "rig") == ("all", None) and len(s["my_antennas"]) == 1 and radios.keep_antenna(s, "Wire", []) == "a2"


def test_recommended():
    try:
        radios.connected["cx1"] = "Made-up"
        s = {"antennas": {"rtlsdr": {"kind": "adsb"}, "cx1": {"kind": "marine"}, "hackrf": {"kind": "wide"}}}
        assert radios.recommend(s, ["hackrf", "malachite", "cx1"], 161.75e6) == ("hackrf", "its antenna is made for this"), "a receiver first: the connected one may be needed for talking"
        assert radios.recommend(s, ["malachite", "cx1"], 161.75e6) == ("cx1", "its antenna is made for this")
        s["antennas"]["malachite"] = {"kind": "marine"}
        assert radios.recommend(s, ["hackrf", "malachite", "cx1"], 161.75e6)[0] == "malachite", "the one made for just that"
        assert radios.recommend({}, ["cx1", "malachite"], 161.75e6) == ("malachite", "a receiver, so the radio you talk with stays free")
        assert radios.recommend({}, ["cx1"], 161.75e6) == ("cx1", "the only one here that can") and radios.recommend({}, [], 1) == (None, "")
    finally:
        radios.connected.clear()


def test_settings():
    assert radios.choice({}, "listen") == "auto"
    old = {"sdr_device": "rtlsdr"}                          # the one choice there was before
    assert radios.choice(old, "listen") == radios.choice(old, "marine") == "rtlsdr"
    assert radios.choice({"sdr_device": "rtlsdr", "radios": {"listen": "rig"}}, "listen") == "rig"
    assert radios.choice({"radios": {"look": "rig", "marine": "ask", "bands": "ask", "listen": "nonsense"}}, "look") == "auto"
    assert radios.choice({"radios": {"marine": "ask"}}, "marine") == "auto" and radios.choice({"radios": {"bands": "ask"}}, "bands") == "ask"
    for t in radios.TASKS:
        o = dict(radios.options(t))
        assert o["auto"] and ("ask" in o) == (t in radios.ASKS) and ("rig" in o) == ("rig" in radios.TASKS[t][1])


def test_connected():
    """The radios of connectors take part like any other, by what they said of themselves."""
    radios.connected.update(cx1="Big Rig 7", cx2="Little Ear")
    radios.senders.add("cx1")
    try:
        assert radios.who("listen")[-2:] == ("cx1", "cx2") and radios.who("bands")[0] == "cx1" and radios.who("bands")[-1] == "cx2" and "cx1" not in radios.who("follow")
        assert dict(radios.options("listen"))["cx1"] == "Big Rig 7" == dict(radios.options("marine"))["cx1"] and "cx1" not in dict(radios.options("look"))
        both = {"cx1": None, "cx2": None}                       # the marine forecast needs the radio's sound
        radios.silent.add("cx1")
        assert radios.pick("marine", "auto", both, radios.MARINE_HZ) == ("cx2", None) and radios.pick("listen", "auto", both, VHF)[0] == "cx1"
        assert radios.pick("marine", "cx1", both, radios.MARINE_HZ) == ("cx2", "Big Rig 7 can't do this: Little Ear takes over.")
        assert radios.pick("marine", "auto", {"cx1": None}, radios.MARINE_HZ) == (None, "Big Rig 7 doesn't give its sound to this device.")
        assert radios.pick("marine", "auto", {**both, "rtlsdr": None}, radios.MARINE_HZ)[0] == "rtlsdr" and radios.receivers({**both, "rtlsdr": None}) == {"rtlsdr": None}
        radios.silent.clear()
        s = {"radios": {"listen": "cx2", "bands": "cx9", "look": "cx1"}, "antennas": {"cx1": {"kind": "hf"}}}
        assert radios.choice(s, "listen") == "cx2" and radios.choice(s, "bands") == "auto" and radios.choice(s, "look") == "auto"
        there = {"rtlsdr": [(24, 1766)], "cx1": radios.reach(s, "cx1", [(0.1, 60), (100, 180)]), "cx2": None}
        assert there["cx1"] == [(0.1, 30)] and radios.pick("bands", "auto", there, HF) == ("cx1", None) and radios.pick("listen", "cx2", there, VHF) == ("cx2", None)
        assert radios.pick("listen", "auto", {"cx1": None}, VHF) == ("cx1", None), "alone it does everything it can"
        assert radios.pick("bands", "auto", there, VHF)[0] == "rtlsdr", "its antenna is for shortwave"
        r, why = radios.pick("listen", "cx1", there, VHF)
        assert r == "rtlsdr" and why == "Big Rig 7 can't do this: the RTL-SDR takes over.", why
        assert radios.pick("listen", "cx1", {}, VHF) == (None, "Big Rig 7 isn't connected.")
        assert radios.pick("listen", "cx1", {"cx1": there["cx1"]}, VHF)[1] == "156.800 MHz is outside the range set for Big Rig 7 (Radios page)."
    finally:
        radios.connected.clear()
        radios.senders.clear()


class Said:
    def __init__(self):
        self.words = ""

    def set_text(self, t):
        self.words = t


class Rig:
    def __init__(self, freq):
        self.freq, self.sent = freq, []

    def set_freq(self, hz, *modes):
        self.sent.append((hz, modes))


class App(page_radio.RadioPage, sdr_ui.SdrTools):
    """Only what choosing a radio needs."""
    def __init__(self, usb, rig=None, **choices):
        self.usb, self.rig, self.settings, self.said, self.asked, self.jobs, self.pages = set(usb), Rig(rig), {"radios": choices}, [], [], [], []
        self.ls_on, self.ls_cur, self.ls_lbl, self.ls_freq = False, None, Said(), Said()
        self.ls_mod = type("Mod", (), {"set_selected": lambda *_: None})()
        self.toast, self.go_page, self.run_sdr = self.said.append, self.pages.append, self.jobs.append

    def radios_there(self):
        return self.usb | ({"rig"} if self.rig.freq else set())

    def radio_ask(self, task, hz, go, at=None):
        can = radios.able(task, self.radios_there(), hz) if radios.choice(self.settings, task) == "ask" else []
        self.asked.append((can, go))
        return len(can) > 1


def test_a_tap_goes_to_the_chosen_radio():
    a = App((), rig=145_000_000)                            # the transceiver is all there is: channels go to it
    a.sdr_listen(VHF, "fm", name="Channel 16")
    assert a.rig.sent == [(VHF, ("FM",))] and "on the radio itself" in a.ls_lbl.words and not a.ls_on
    a.on_band(HF)
    assert a.rig.sent[-1] == (HF, ("PKTUSB", "USB")) and not a.pages
    a = App((), rig=145_000_000)
    a.ls_on, a.ls_cur = True, {"hz": 1, "dev": "rtlsdr"}    # a receiver was playing: it stops
    a.sdr_listen(VHF, "fm")
    assert a.jobs == [["off"]] and not a.ls_on and a.rig.sent
    a = App(("hackrf",))                                    # no transceiver: a receiver listens on the band
    heard = []
    a.sdr_listen = lambda hz, mode, **k: heard.append((hz, mode, k["dev"]))
    a.on_band(HF)
    assert heard == [(HF, "usb", "hackrf")] and a.pages == ["sdr"] and not a.rig.sent
    a = App(())
    a.on_band(HF)
    assert a.said == ["No radio is plugged in that could do this."] and not a.rig.sent


def test_ask():
    a = App(("hackrf",), rig=145_000_000, listen="ask")
    a.sdr_listen(VHF, "fm")
    can, go = a.asked[-1]
    assert can == ["hackrf", "rig"] and not a.rig.sent      # nothing happens before the answer
    go("rig")
    assert a.rig.sent == [(VHF, ("FM",))]


def test_in_short():
    import cm_radios
    said = dict(cm_radios.in_short({"rounds_on": True, "tips": {"auto": True}}, {"rtlsdr": [(24, 1766)], "rig": [(0.1, 30)]}, False))
    assert said["Receivers"] == "The RTL-SDR rests on APRS and looks for ships every 15 minutes and the marine forecast every 6 hours. When you use it, the schedule waits.", said
    assert "by itself, and come back" in said["Transceiver"] and "amateur band" in said["Transceiver"] and "0.1 to 30 MHz" in said["Transceiver"]
    said = dict(cm_radios.in_short({"rounds_on": True}, {"rig": None}, False))
    assert "Receivers" not in said and "plays the channels you tap" in said["Transceiver"] and "only suggests" in said["Transceiver"], said
    said = dict(cm_radios.in_short({"rounds_on": True}, {"rtlsdr": None}, True))
    assert said["Receivers"].startswith("The RTL-SDR rests on ships and looks for the marine forecast every 6 hours."), said
    said = dict(cm_radios.in_short({"radios": {"listen": "ask"}}, {"rtlsdr": None, "rig": None}, False))
    assert said["You are asked"] == "which radio to use when you tap a channel." and said["Receivers"].startswith("They only do what you start.")
    assert ("Scheduled frequencies", "So it is.") in cm_radios.in_short({}, {"cx1": None}, False, ["So it is."])
    assert cm_radios.in_short({}, {}, False)[0][0] == "No radio is connected"


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_") and callable(f):
            f()
    print("radios tests: all passed")
