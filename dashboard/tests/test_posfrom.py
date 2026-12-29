"""Whose position counts: automatic, a choice, a source that falls silent, and two that disagree."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import posfrom
from posfrom import Chooser


def km(a, b, c, d):
    return ((a - c) ** 2 + (b - d) ** 2) ** 0.5 * 111


def test_by_itself():
    c = Chooser()
    assert c.who(100) is None
    c.heard("radio", 43.6, -79.3, 10, 100)
    assert c.who(101) == "radio"
    c.heard("phone", 43.6, -79.3, 10, 101)
    assert c.who(102) == "phone"
    c.heard("device", 43.6, -79.3, 4, 102)
    assert c.who(103) == "device"
    assert c.who(106.5) == "device" and c.who(107.5) is None


def test_a_choice_and_its_silence():
    c = Chooser("phone")
    c.heard("device", 43.6, -79.3, 4, 100)
    assert c.who(100) == "device", "the phone was never heard: nobody is left without a position"
    c.heard("phone", 43.6, -79.3, 8, 101)
    assert c.who(101) == "phone"
    c.heard("device", 43.6, -79.3, 4, 107)
    assert c.who(107) == "device"
    assert "Nothing from the phone now, so this device counts" in c.says(km, lambda m: f"{m:.0f} m", 107)
    c.how = "device"
    c.heard("phone", 43.6, -79.3, 8, 120)
    assert c.who(120) is None, "this device only: no other stands in"
    assert Chooser("nonsense").how == "auto"


def test_apart():
    c = Chooser()
    for t in range(100, 130):
        c.heard("device", 43.6, -79.3, 4, t)
        c.heard("phone", 43.7, -79.3, 8, t)
        far = c.far("phone", km, t)
        assert (far is None) == (t < 100 + posfrom.phonegps.APART_S), t
    assert 11 < far < 11.2
    says = c.says(km, lambda m: f"{m:.0f} m", 129)
    assert says.startswith("This device to about 4 m; the phone to about 8 m, 11"), says
    assert c.far("phone", km, 140) is None and c.apart["phone"].since is None, "silence starts it anew"
    assert c.says(km, str, 140) == ""


for name, fn in list(globals().items()):
    if name.startswith("test_"):
        fn()
        print("ok ", name)
print("position tests: all passed")
