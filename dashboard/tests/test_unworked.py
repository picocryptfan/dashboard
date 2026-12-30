"""Stations that aren't in the log: which ones, in which order, and what is said about who heard them."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Gsk", "4.0")
import unworked  # noqa: E402

HERE = (43.65, -79.38)
NOW = 1_800_000_000


def heard(tx, rx, rx_loc, age=60, snr=-10, tx_loc="JN45"):
    return {"tx": tx, "tx_loc": tx_loc, "rx": rx, "rx_loc": rx_loc, "freq": 14075000, "mode": "FT8", "snr": snr, "ts": NOW - age}


def test_only_what_is_missing():
    reports = [heard("I2AAA", "VE3AAA", "FN03"), heard("G4AAA", "VE3AAA", "FN03"), heard("G4AAA/P", "W4AAA", "EM73"), heard("VE3ZZZ", "W4AAA", "EM73"), heard("EA8/DL1AAA", "W4AAA", "EM73"), heard("<...>", "W4AAA", "EM73"), heard("", "W4AAA", "EM73")]
    got = unworked.rows(reports, [], {"G4AAA", "DL1AAA/QRP"}, "VE3ZZZ", HERE)
    assert [r["call"] for r in got] == ["I2AAA"], got


def test_nearest_listener_first():
    """The line of a station is its report by the nearest listener; near ones come first, a newer one before an older at the same distance."""
    reports = [heard("I2AAA", "PY2AAA", "GG66", 10), heard("I2AAA", "VE3AAA", "FN03", 600), heard("PY1AAA", "W4AAA", "EM73", 30), heard("CT1AAA", "VE3BBB", "FN03", 20), heard("LU1AAA", "K1AAA", "", 5)]
    got = unworked.rows(reports, [], set(), "", HERE)
    assert [(r["call"], r["rx"], r["by"]) for r in got] == [("CT1AAA", "VE3BBB", 1), ("I2AAA", "VE3AAA", 2), ("PY1AAA", "W4AAA", 1), ("LU1AAA", "K1AAA", 1)], got
    assert got[0]["away"] < 100 and 1000 < got[2]["away"] < 1500 and got[3]["away"] is None


def test_own_radio_counts_as_here():
    own = [{"ts": NOW - 400, "call": "JA1AAA", "grid": "PM95", "snr": -20, "freq": 14075000, "band": "20m", "mode": "FT8"}]
    got = unworked.rows([heard("JA1AAA", "VE3AAA", "FN03", 10), heard("OH2AAA", "VE3ZZZ", "FN03", 10)], own, set(), "VE3ZZZ", HERE)
    assert {r["call"]: (r["away"], r["rx"], r["by"]) for r in got} == {"JA1AAA": (0.0, unworked.HERE, 2), "OH2AAA": (0.0, "VE3ZZZ", 1)}


def test_new_country():
    got = {r["call"]: r["new"] for r in unworked.rows([heard("I2AAA", "W4AAA", "EM73"), heard("G4AAA", "W4AAA", "EM73")], [], {"G3BBB"}, "", None)}
    assert got == {"I2AAA": True, "G4AAA": False}


def test_words():
    assert [unworked.ago(NOW - s, NOW) for s in (-5, 20, 60, 3000, 7200, 200000)] == ["now", "now", "1 min", "50 min", "2 h", "2 days"]
    assert [unworked.plain(c) for c in ("ve3aaa/p", "EA8/DL1AAA", "<W4AAA>", None)] == ["VE3AAA", "DL1AAA", "W4AAA", ""]


if __name__ == "__main__":
    bad = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            try:
                fn()
                print("ok ", name)
            except AssertionError as e:
                bad += 1
                print("FAILED", name, e)
    print("unworked tests:", "all passed" if not bad else f"{bad} FAILED")
    sys.exit(bool(bad))
