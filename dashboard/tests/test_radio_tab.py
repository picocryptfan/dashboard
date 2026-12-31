"""The Radio tab without a screen: what a typed frequency means, how tall the lines of the waterfall are, which receivers can be chosen, and which tabs
are there. After the first test with a real radio (30 December 2026)."""
import os
import sys
from types import SimpleNamespace as N

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cm_connect as cc  # noqa: E402
import cm_radio as cr  # noqa: E402

HF = [(100e3, 30e6), (50e6, 54e6), (144e6, 148e6)]
for typed, ranges, want in (("7096", HF, (7096000, True)),          # what the person typed who saw it first
                            ("7.096", HF, (7096000, True)), ("7.051176", HF, (7051176, True)), ("146.94", HF, (146940000, True)),
                            ("14074", HF, (14074000, True)), ("", HF, (0, False)), (".", HF, (0, False))):
    got = cr.understood(typed, ranges)
    assert (int(got[0]), bool(got[1])) == (int(want[0]), want[1]), (typed, got, want)
hz, heard = cr.understood("446.5", HF)
assert not heard, "a frequency the radio doesn't hear is said to be out of range"
hz, heard = cr.understood("162.4", None)
assert hz == 162.4e6 and heard, "nobody said what the radio hears: everything goes, in MHz"
print("a typed frequency is understood")

FAST = cc.FAST
assert cc.depth(1 / 30, FAST) == cc.depth(1 / 15, FAST) == FAST, "fast lines stay as they are"
for a_second in (5, 4, 3, 2, 1):
    n = cc.depth(1 / a_second, FAST)
    assert 40 <= n <= 200 and (n == 40 or 20 <= n / a_second <= 40), f"{a_second} lines a second: {n} rows"
n = cc.depth(1 / 4.7, FAST)
assert all(cc.depth(1 / x, n) == n for x in (4.4, 4.6, 5.0)), "it doesn't jump when the pace wobbles"
assert cc.depth(1 / 15, n) == FAST, "and it is fine again as soon as the lines come fast"
print("slow lines are drawn taller")


def radio(name, *can):
    return N(can=set(can), about={"name": name}, found=N(name="?", page=None))


class App(N):
    cx_receivers, cx_receiver_now, cx_alone, cm_tab_there, cm_tab_now = (getattr(cc.Connected, n) for n in ("cx_receivers", "cx_receiver_now", "cx_alone", "cm_tab_there", "cm_tab_now"))


def app(devs=(), radios=None, own=None, shown="own", listen="auto"):
    return App(cm_devs=set(devs), conn=N(radios=radios or {}), cx_own=own or {}, cx_tabs={}, settings={"radios": {"listen": listen}},
               cm_radio_stack=N(get_visible_child_name=lambda: shown), nav_btns={"sdr": "Radio", "tx": "Transmit", "portapack": "PortaPack", "scan": "Scan"})


assert app().cx_receivers() == [("own:", "No receiver plugged in")]
one = app({"hackrf"})
assert [n for n, _w in one.cx_receivers()] == ["own:hackrf"] and one.cx_receiver_now() == "own:hackrf"
two = app({"hackrf", "rtlsdr"})
assert [n for n, _w in two.cx_receivers()][0] == "own:auto" and len(two.cx_receivers()) == 3 and two.cx_receiver_now() == "own:auto"
assert app({"hackrf", "rtlsdr"}, listen="hackrf").cx_receiver_now() == "own:hackrf"
hf = app({"rtlsdr"}, {3: radio("OpenPMR", "send")}, shown="3")
assert hf.cx_receivers()[-1] == ("3", "OpenPMR") and hf.cx_receiver_now() == "3"
assert app({"rtlsdr"}, {3: radio("OpenPMR")}, shown="9").cx_receiver_now() == "own:rtlsdr", "one that is gone isn't shown as chosen"
print("the receivers to choose from")

assert not one.cm_tab_there("PortaPack", "scan") and one.cm_tab_there("Transmit", "scan") and one.cm_tab_there("Scan", "scan")
assert not app({"rtlsdr"}).cm_tab_there("Transmit", "scan"), "nothing there that could send"
assert app({"portapack"}).cm_tab_there("PortaPack", "scan") and app().cm_tab_there("PortaPack", "portapack"), "the page that is open keeps its tab"
only = app(radios={3: radio("Only hears"), 4: radio("Sends", "send"), 5: radio("Own page", "send")}, own={"cxown5": ("page", "tab5")})
assert [only.cx_alone(k) for k in (3, 4, 5, 6)] == [False, True, False, False]
print("tabs only for what is there")

assert [cc.no_sound(s) for s in (0, 1.9, 2, 14.4, 60, 200)] == ["", "", "No sound for 2 s", "No sound for 14 s", "No sound for 1 min", "No sound for 3 min"]


class Line:
    text, sets = "", 0

    def get_text(self):
        return self.text

    def set_text(self, t):
        self.text, self.sets = t, self.sets + 1


page = N(radio=N(state={"by": None, "mode": "USB"}, sending=False), listening=True, sound_at=cc.connectors.now() - 5, mode_pick=None, said=Line(), key=1,
         app=N(vs_words=lambda k: visit))
visit = ""
cc.RadioPage.say(page)
assert page.said.text == "No sound for 5 s"
visit = "Fetching the marine forecast"
cc.RadioPage.say(page)
assert page.said.text == visit, "what it is doing comes before the missing sound"
visit = ""
page.radio.sending, page.radio.state["by"] = True, "WSJT-X"
cc.RadioPage.say(page)
assert page.said.text == "Sending, by WSJT-X"
page.radio.sending = False
cc.RadioPage.say(page)
cc.RadioPage.say(page)
assert page.said.text == "USB" and page.said.sets == 4, "after sending it gets its two seconds again, and nothing is written twice"
page.sound_at -= 9
page.listening = False
cc.RadioPage.say(page)
assert page.said.text == "USB", "who doesn't listen isn't told"
print("no sound: said after two seconds, not while it sends")
