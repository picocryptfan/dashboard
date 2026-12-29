"""The technical part of a reported problem: nothing in it may say who somebody is, where they are or what they typed. Whatever is in the error log."""
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import crashnote  # noqa: E402
import missing  # noqa: E402
from run_tests import run_all  # noqa: E402

HERE = crashnote.HERE
SECRETS = ("jane", "roe", "ve3abc", "toronto", "43.65", "79.38", "secret", "password", "hunter2", "queen", "home", "example.org", "316001234", "bluebird", "+1416")
LOG = f'''--- 2026-12-26 19:36:34 ui
Traceback (most recent call last):
  File "{HERE}/ui.py", line 354, in run
    return fn(*args)
  File "/home/jane/.local/share/gridsquare/page_cam.py", line 74, in tick_light
    if want != getattr(self, "cam_lit", None) and now - self.cam.since > 1:
TypeError: unsupported operand type(s) for -: 'float' and 'NoneType'

--- 2026-12-26 19:37:34 thread jane-roe
Traceback (most recent call last):
  File "{HERE}/search.py", line 7, in find
    raise ValueError("VE3ABC at 43.6532, -79.3832 typed 12 Queen Street, Toronto")
ValueError: VE3ABC at 43.6532, -79.3832 typed 12 Queen Street, Toronto

--- 2026-12-26 19:38:34 ui
Traceback (most recent call last):
  File "/home/jane/secret plan/jane_roe_tool.py", line 3, in call_ve3abc
    open("/home/jane/password.txt")
  File "{HERE}/store.py", line 12, in read_json
KeyError: 'hunter2'

--- 2026-12-26 19:39:34 ui
Traceback (most recent call last):
  File "{HERE}/places.py", line 9, in by_name
AttributeError: 'Radio' object has no attribute 'jane_bluebird'

During handling of the above exception, another exception occurred:

Traceback (most recent call last):
  File "{HERE}/places.py", line 10, in by_name
TypeError: can only concatenate str (not "Toronto") to str at 43.6532 for +14165550100 in /home/jane/x of https://example.org/jane
{{TWICE}}'''
TWICE = f'''
--- 2026-12-26 19:40:34 ui
Traceback (most recent call last):
  File "{HERE}/geo.py", line 5, in km_apart
ZeroDivisionError: division by zero
'''


def report(log):
    with tempfile.TemporaryDirectory() as d:
        with open(f"{d}/errors.log", "w") as f:
            f.write(log)
        return crashnote.report("0.1.0-beta.7", "1920x1200 at 1.5", f"{d}/errors.log")


def test_nothing_private():
    text = report(LOG.replace("{TWICE}", ""))
    low = text.lower().replace(os.path.basename(HERE), "")
    assert not [s for s in SECRETS if s in low], text
    assert not re.search(r"2026|19:3\d", text), "when it happened is nobody's business"
    for n in range(4):                                  # each by itself: only the last three are shown together
        one = "--- " + LOG.replace("{TWICE}", "").split("--- ")[n + 1]
        low = report(one).lower()
        assert not [s for s in SECRETS if s in low], report(one)


def test_what_it_is_for():
    text = report(LOG.replace("{TWICE}", TWICE * 3))
    assert "Dashboard 0.1.0-beta.7" in text and "1920x1200 at 1.5" in text, text
    assert "3 times: ZeroDivisionError: division by zero\n  geo.py:5 km_apart" in text, text
    assert "2 other kinds of errors before these" in text and len(text) <= crashnote.MOST, text
    one = report("--- " + LOG.split("--- ")[1])
    assert "Once: TypeError: unsupported operand type(s) for -: 'float' and 'NoneType'\n  page_cam.py:74 tick_light < ui.py:354 run" in one, one
    assert "Once: ValueError\n  search.py:7 find" in report("--- " + LOG.split("--- ")[2])
    assert "store.py:12 read_json" in report("--- " + LOG.split("--- ")[3]) and "jane" not in report("--- " + LOG.split("--- ")[3])


def test_no_log_and_nonsense():
    assert "No error was noted." in crashnote.report("1", None, "/nowhere/errors.log")
    assert "No error was noted." in report("nothing\nof use\n--- \n")
    assert len(report("--- x\nTraceback (most recent call last):\n" + "x" * 400_000)) <= crashnote.MOST


def test_it_is_in_the_request():
    title, text = missing.written("wrong", "Settings", "The map stays grey", details="Dashboard 1\n```\nOnce: TypeError")
    assert title.startswith("Problem: The map stays grey") and text.count("```") == 2 and text.endswith("Once: TypeError\n```"), text
    assert "```" not in missing.written("region", "Get maps", "Iceland")[1]


if __name__ == "__main__":
    run_all(globals(), "crashnote")
