"""The runner of radio connectors, with a pretended radio (draft 2 of the design) that can misbehave on purpose. Nothing here is a real radio."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import connectors  # noqa: E402

kept = tempfile.TemporaryDirectory()
connectors.KEEP = kept.name

PRETEND = r'''
import json, os, sys, threading, time
S, out = {}, threading.Lock()
def tell(**m):
    with out: print(json.dumps(m), flush=True)
class R: hz, mode, press, until, want, n, met = 7100000, "LSB", 0, None, [], 0, False
def log(x):
    with open("log", "a") as f: f.write(x + "\n")
def state(**k): tell(type="state", at=time.time(), hz=R.hz, mode=R.mode, sending=R.until is not None, by="this screen" if R.until else None, **k)
def unkey(why):
    was, R.until = R.until, None
    log("quiet " + why) if was else None
    state(ended=why)
def clock():
    while True:
        time.sleep(0.02)
        if R.until and time.monotonic() > R.until and S.get("bad") not in ("deaf", "asleep", "foot"): unkey("no-repeat")
        for w in list(R.want):
            w = w if isinstance(w, str) else w["stream"]
            if w == "meter":
                if R.n != 3: tell(type="meter", n=R.n, dbm=-90)
                R.n += 1
print("not json"); print("[1, 2]"); sys.stderr.write("a note for myself\n"); sys.stderr.flush()
log("start")
threading.Thread(target=clock, daemon=True).start()
for line in sys.stdin:
    m = json.loads(line); t, i = m["type"], m.get("id"); why = None; bad = S.get("bad")
    if t == "hello":
        S = m["settings"]; bad = S.get("bad"); log("units " + " ".join(m["units"])); log("folder " + str(m["folder"]))
        if bad == "crash": sys.exit("the cable is broken")
        if bad in ("leaves", "leaves silently"):
            if bad == "leaves": tell(type="note", text="Sharing was turned off at home.")
            sys.exit(0)
        if bad == "slow": time.sleep(0.5)
        if bad == "mute": continue
        if bad == "long": print("x" * 200000, flush=True)
        tell(type="radio", name="Pretend", maker="Nobody", can=["tune", "send", "meter", "heard", "sound", 7], modes=["LSB", "FM"], hears=[[1e5, 3e7], "x"], sends=[[7e6, 7.3e6]], controls=[{"id": "power", "kind": "number"}, 5])
        if bad == "foot": R.until = time.monotonic() + 60
        state()
    elif t == "tune":
        if R.until: why = "The radio is sending, so it stays where it is."
        elif bad != "stays": R.hz, R.mode = m["hz"], m.get("mode") or R.mode; state(moved_by="dashboard")
    elif t == "want":
        if {"stream": "sound", "rate": 192000} in m["list"]: why = "Too fast for me."
        else: R.want, R.n = m["list"], 0; log("want " + json.dumps(m["list"]))
    elif t == "send":
        if not m["on"]:
            R.press = max(R.press, m["press"])
            if R.until: unkey("released")
        elif i is None:
            if R.until and m["press"] == R.press: R.until = time.monotonic() + 1
        elif m["press"] <= R.press: why = "That press is over. Press again."
        else: R.press, R.until = m["press"], time.monotonic() + 1; log("sending"); state()
    elif t == "stop":
        log("stop")
        if bad == "deaf": continue
        if bad == "words" and R.until:                          # the page of this radio hands over a text word by word, and doesn't hear of Stop
            unkey("stop")
            def more():
                if S["left"] > 0 and not R.until: S["left"] -= 1; R.until = time.monotonic() + 9; log("sending"); state()
            threading.Timer(0.7, more).start()
        if bad == "foot":
            time.sleep(1.6)
            tell(type="refused", id=i, why="Its own key is held down.")
            continue
        unkey("stop")
    elif t == "ping" and bad == "asleep" and R.until: time.sleep(60)
    elif t == "bye": unkey("stop"); log("bye"); break
    if i is not None: tell(type="refused", id=i, why=why) if why else tell(type="done", id=i)
'''


class Bench:
    """A folder with the pretended connector, and what the dashboard was told by it."""
    def __init__(self, **settings):
        self.top = tempfile.TemporaryDirectory()
        self.folder = f"{self.top.name}/pretend"
        os.mkdir(self.folder)
        with open(f"{self.folder}/connector.py", "w") as f:
            f.write(PRETEND)
        self.about(run=[sys.executable, "-I", "connector.py"])
        self.said = []
        self.radio = connectors.Radio(connectors.Found(self.folder), settings, self.tell)

    def about(self, **k):
        with open(f"{self.folder}/connector.json", "w") as f:
            json.dump({"name": "Pretend radio", "speaks": [1], "settings": [{"id": "bad", "default": ""}], **k}, f)

    def tell(self, what, radio, m):
        self.said.append((what, m))

    def log(self):
        try:
            with open(f"{self.folder}/log") as f:
                return f.read().split("\n")[:-1]
        except OSError:
            return []

    def until(self, ok, what, limit=5):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if ok():
                return time.monotonic()
            time.sleep(0.01)
        raise AssertionError(f"{what}: {self.radio.status} {self.radio.why!r} {self.said[-5:]} {list(self.radio.notes)} {self.log()}")

    def running(self):
        self.radio.start()
        self.until(lambda: self.radio.status == "running" and self.radio.state, "starting")
        return self.radio

    def got(self, what):
        return [m for w, m in self.said if w == what]


def test_finding_and_asking():
    b = Bench()
    os.mkdir(f"{b.top.name}/broken"), open(f"{b.top.name}/broken/connector.json", "w").write("{")
    both = connectors.find([b.top.name])
    assert [(f.name, bool(f.wrong)) for f in both] == [("broken", True), ("Pretend radio", False)]
    s = {}
    c = connectors.Connectors(s, b.tell, [b.top.name])
    assert c.start() == [] and not c.radios, "it was started before anybody said yes"
    k = c.add(both[1])
    b.about(run=[sys.executable, "-I", "connector.py"], internet=["example.org"])
    assert [i for i, _ in c.start()] == [k] and not c.radios and b.log() == [], "it was started though it wants to reach the internet now"
    b.about(run=["x"], speaks=[2])
    assert "dashboard needs an update" in connectors.Found(b.folder).wrong
    b.about(run=["x"], page={"file": "../../etc/passwd"})
    assert connectors.Found(b.folder).page is None, "a page outside its folder"


def test_not_in_our_group():
    """The system may end Dashboard and everything in its group at once. The connector has to outlive that, to see its input end and stop sending."""
    import apart
    b = Bench()
    r = b.running()

    def group(p):
        with open(f"/proc/{p}/cgroup") as f:
            return f.read().strip()
    if apart.can():
        assert group(r.proc.pid) != group("self"), group("self")
    r.proc.stdin.close()
    b.until(lambda: r.status != "running", "its input ended")
    with open(f"{b.folder}/start-it", "w") as f:                # a program in its own folder, named from there
        f.write("#!/bin/sh\ncat /proc/self/cgroup\n")
    os.chmod(f"{b.folder}/start-it", 0o755)
    out = subprocess.run(apart.apart(["./start-it"], b.folder), cwd=b.folder, capture_output=True, text=True).stdout.strip()
    assert out and (out != group("self") or not apart.can()), out
    words = ["a $HOME b", "${HOME}", "$$", "/dev/x$y", "100%", "%n %h", "a;b", "\\t", ""]                                      # systemd-run filled in the second and the third
    assert subprocess.run(apart.apart([sys.executable, "-c", "import sys; print(sys.argv[1:])", *words]), capture_output=True, text=True).stdout.strip() == str(words)
    assert apart.apart(["/nowhere/at/all"]) == ["/nowhere/at/all"] and apart.apart(["no-such-program-here"]) == ["no-such-program-here"]


def test_what_it_is_and_tuning():
    b = Bench(bad="long")
    r, answers = b.running(), []
    assert r.about["name"] == "Pretend" and "send" in r.can and r.about["hears"] == [(1e5, 3e7)] and len(r.about["controls"]) == 1
    r.tune(7_050_000, "FM", lambda ok, why: answers.append((ok, why)))
    b.until(lambda: answers, "tuning")
    assert answers == [(True, "")] and (r.state["hz"], r.state["mode"]) == (7_050_000, "FM") and not r.by_hand()
    assert "a note for myself" in r.notes and any("too long" in n for n in r.notes)
    r.end()
    assert b.log()[-1] == "bye" and r.status == "off" and r.proc.poll() is not None


def test_a_radio_that_stays_where_it_is():
    b = Bench(bad="stays")
    r, answers = b.running(), []
    r.tune(r.state["hz"], None, lambda ok, why: answers.append((ok, why)))
    b.until(lambda: answers, "there already")
    r.tune(3_600_000, None, lambda ok, why: answers.append(("old", ok)))
    r.tune(3_700_000, "FM", lambda ok, why: answers.append((ok, why)))
    t = time.monotonic()
    b.until(lambda: len(answers) > 1, "it says that nothing happened")
    assert answers == [(True, ""), (False, "The radio didn't answer.")] and 2.8 < time.monotonic() - t < 3.8, answers
    r.end()


def test_what_the_recording_leaves_out():
    """A page's own words and the settings can hold a call sign or a code."""
    with tempfile.TemporaryDirectory() as d:
        os.environ["TD_RADIO_RECORD"] = d
        try:
            say = connectors.Radio.record
            r = type("R", (), {"found": type("F", (), {"key": "x"})})()
            for line in ({"type": "hello", "settings": {"code": "SECRET"}}, {"type": "page", "data": {"call": "SECRET"}, "press": 1}, {"type": "page", "press": 2, "down": True},
                         {"type": "tune", "hz": 7}):
                say(r, b">", json.dumps(line).encode() + b"\n")
            say(r, b"<", b"{broken\n")
        finally:
            del os.environ["TD_RADIO_RECORD"]
        with open(d + "/x.txt") as f:
            got = f.read()
    assert "SECRET" not in got and "(page, " in got and "(hello, " in got and '"press": 2' in got and '"hz": 7' in got and "{broken" in got, got


def test_a_folder_to_keep_and_a_refused_want():
    b = Bench()
    r = b.running()
    keep = next(x[7:] for x in b.log() if x.startswith("folder "))
    assert keep == f"{connectors.KEEP}/pretend" and os.path.isdir(keep) and os.stat(keep).st_mode & 0o077 == 0
    r.want("page", ["meter"])
    b.until(lambda: 'want ["meter"]' in b.log(), "a want")
    r.want("page", ["meter", {"stream": "sound", "rate": 192000}])
    b.until(lambda: r.wanted == ["meter"], "a refused want changes nothing")
    r.end()


def test_streams_and_gaps():
    b = Bench()
    r = b.running()
    r.want("page", ["meter", "spectrum", {"stream": "sound", "flat": True}])
    b.until(lambda: len(b.got("meter")) > 6, "the meter")
    assert [m["lost"] for m in b.got("meter")][:5] == [0, 0, 0, 1, 0], "a gap wasn't seen"
    assert b.log().count('want ["meter"]') == 1, "it was asked for something the radio can't do"
    k = len(b.got("meter"))
    r.want("page", [{"stream": "meter", "per_second": 20}])         # other wishes: from 0 again, and what is still on its way is no gap
    b.until(lambda: len(b.got("meter")) > k + 8, "the meter with other wishes")
    after = b.got("meter")[k:]
    assert sum(m["lost"] for m in after) == 1 and any(m["n"] == 0 for m in after), after
    r.behave(units=["km", "m"])
    r.behave(units=["km", "ft", "nm"])
    b.until(lambda: [x for x in b.log() if x.startswith("units")] == ["units km m", "units km ft nm"], "other units")
    b.until(lambda: b.log()[-1].startswith("want [{"), "the streams go on after it")
    r.want("list", ["heard"])
    r.want("sound", ["sound"])
    r.want("position", ["position"])
    r.rest(True)
    b.until(lambda: b.log()[-1] == 'want ["heard", "position", "sound"]' or "position" not in r.can and b.log()[-1] == 'want ["heard", "sound"]', "the screen is off: what is heard goes on")
    r.rest(False)
    b.until(lambda: "meter" in b.log()[-1], "the screen is on again")
    r.rest(True)
    r.wishes = {"a": [{"stream": "meter", "per_second": 5}], "b": ["meter", {"stream": "meter", "per_second": 10}]}
    r.resting = False
    assert r.wants() == [{"stream": "meter", "per_second": 10}]
    r.end()


def test_the_screen_is_dark():
    import screen
    with tempfile.TemporaryDirectory() as d:
        def port(name, status, dpms):
            os.makedirs(f"{d}/{name}", exist_ok=True)
            for f, w in (("status", status), ("dpms", dpms)):
                with open(f"{d}/{name}/{f}", "w") as out:
                    out.write(w + "\n")
        assert not screen.dark(d + "/card*-*")                  # nothing known: somebody may be looking
        port("card1-HDMI-A-1", "disconnected", "Off")
        assert not screen.dark(d + "/card*-*")
        port("card1-eDP-1", "connected", "Off")
        assert screen.dark(d + "/card*-*")
        port("card1-HDMI-A-1", "connected", "On")
        assert not screen.dark(d + "/card*-*")


def test_the_held_key():
    b = Bench()
    r = b.running()
    n = r.hold()
    b.until(lambda: r.sending, "sending")
    for _ in range(6):                                  # longer than a second, with the finger there
        time.sleep(0.25)
        assert r.still(n)
    assert r.sending
    r.release(n)
    b.until(lambda: not r.sending, "letting go", 1)
    assert not r.still(n) and b.got("ended")[-1]["ended"] == "released" and not b.got("ended")[-1]["held"]

    n = r.hold()                                        # the main loop hangs: no more repeats
    b.until(lambda: r.sending, "sending again")
    t = time.monotonic()
    assert 0.7 < b.until(lambda: not r.sending, "a frozen screen", 2) - t < 1.4
    assert b.got("ended")[-1] == {"ended": "no-repeat", "held": True} and not r.still(n), "the finger is still there and must be told"
    time.sleep(0.3)
    assert not r.sending and b.log().count("sending") == 2

    r.hold()
    b.until(lambda: r.sending, "a third time")
    t = time.monotonic()
    r.stop()
    assert b.until(lambda: not r.sending, "Stop", 1) - t < 0.3
    said = []
    r.ask("send", lambda ok, why: said.append(why), press=1, on=True)
    b.until(lambda: said, "an old press")
    assert "over" in said[0] and not r.sending
    r.end()


def test_one_finger_and_all_radios():
    b = Bench()
    c = connectors.Connectors({}, b.tell, [b.top.name])
    f = connectors.find([b.top.name])[0]
    c.add(f), c.add(f)                                  # two radios with the same connector
    assert c.start() == []
    one, two = c.radios.values()
    b.radio = one
    b.until(lambda: one.status == two.status == "running", "both")
    n = c.hold(one)
    assert c.hold(two) is None, "two fingers"
    b.until(lambda: one.sending, "the first")
    two.hold()
    b.until(lambda: len(c.sending()) == 2, "the second")
    assert c.quiet() and not c.sending() and not one.still(n), "before the computer sleeps"
    t = time.monotonic()
    c.end()
    assert time.monotonic() - t < 2 and b.log().count("bye") == 2
    first, second = [e["key"] for e in c.kept()]
    c.forget(first)
    assert [e["key"] for e in c.kept()] == [second] and c.add(f) == second + 1, "the other radio keeps its key"


def test_stop_while_it_starts():
    b = Bench(bad="slow")
    b.radio.start()
    b.until(lambda: "start" in b.log(), "the program")
    b.radio.stop()
    b.until(lambda: "stop" in b.log(), "Stop didn't get through", 2)
    b.until(lambda: b.radio.status == "running", "it goes on")
    assert b.log().count("start") == 1
    b.radio.end()


def test_two_wishes_at_once():
    """A page asks while the radio has just said what it can: the later wish is the last one its program hears."""
    b = Bench()
    r = b.running()
    real, r.wanted = r.put, None

    def slow(m, **k):
        if m.get("list") == []:
            time.sleep(0.4)
        real(m, **k)
    r.put = slow
    other = threading.Thread(target=r.say_wants)
    other.start()
    time.sleep(0.1)
    r.want("page", ["meter"])
    other.join()
    b.until(lambda: b.log().count('want ["meter"]') == 1, "the page's wish")
    time.sleep(0.2)
    assert b.log()[-1] == 'want ["meter"]' and r.wanted == ["meter"], b.log()
    r.end()


def test_stop_counts_until_the_next_touch():
    b = Bench(bad="words", left=3)
    r = b.running()
    r.hold()
    b.until(lambda: r.sending, "the finger")
    r.stop()
    b.until(lambda: b.log().count("sending") == 4 and not r.sending, "each word is stopped", 6)
    time.sleep(1)
    assert b.log().count("stop") == 4 and not r.sending, b.log()
    notes = [m["text"] for w, m in b.said if w == "note" and "after Stop" in m["text"]]
    assert len(notes) == 1, notes
    r.release(r.press[0])
    r.put({"type": "page", "press": next(r.presses), "down": True})     # a new touch, in its own page: what it starts is meant
    r.take_state({"sending": True, "by": "this screen"})
    time.sleep(0.3)
    assert b.log().count("stop") == 4, "a new touch may send"
    r.take_state({"sending": False})
    r.stop()
    b.until(lambda: b.log().count("stop") == 5, "Stop with nothing sent")
    r.take_state({"sending": True, "by": "the radio's own key"})
    time.sleep(0.3)
    assert b.log().count("stop") == 5, "a person at the radio is not stopped by an old Stop"
    r.end()


def test_the_page_is_over():
    b = Bench()
    r = b.running()
    r.page_over()
    r.hold()
    b.until(lambda: r.sending, "the finger")
    assert "stop" not in b.log(), "nothing was sent"
    r.page_over()
    b.until(lambda: not r.sending, "its page died")
    assert b.log().count("stop") == 1
    r.take_state({"sending": True, "by": "the radio's own key"})
    r.page_over()
    time.sleep(0.2)
    assert b.log().count("stop") == 1, "a person at the radio goes on"
    r.end()


def test_deaf_to_stop():
    b = Bench(bad="deaf")
    r = b.running()
    n = r.hold()
    b.until(lambda: r.sending, "sending")
    p = r.proc
    r.stop()
    end = time.monotonic() + 0.8
    while time.monotonic() < end:                       # a finger that stays doesn't help: the press is over
        assert not r.still(n)
        time.sleep(0.05)
    b.until(lambda: p.poll() is not None, "ending it", 1)
    assert p.returncode == -signal.SIGKILL
    b.until(lambda: r.status == "running" and r.proc is not p, "starting anew")
    assert not r.sending and b.log().count("sending") == 1, "it sends again after the new start"
    r.end()


def test_a_key_on_the_radio_itself():
    """Stop can't end that: the program is left alone and the owner is told why, once."""
    b = Bench(bad="foot")
    r = b.running()
    b.until(lambda: r.sending, "sending by itself")
    p = r.proc
    assert not r.ours
    r.stop()
    b.until(lambda: b.got("note"), "saying why", 3)
    time.sleep(1.2)
    assert p.poll() is None and r.sending and [n["text"] for n in b.got("note")] == ["Its own key is held down."] and b.log().count("start") == 1
    r.end()


def test_asleep_while_it_sends():
    b = Bench(bad="asleep")
    r = b.running()
    n = r.hold()
    b.until(lambda: r.sending, "sending")
    p, t = r.proc, time.monotonic()
    while p.poll() is None and time.monotonic() - t < 5:
        r.still(n)
        time.sleep(0.05)
    assert 1.8 < time.monotonic() - t < 3.5 and p.returncode == -signal.SIGKILL, "a connector that hangs while sending"
    b.until(lambda: b.got("ended"), "saying so", 1)
    assert not r.sending and b.got("ended")[-1] == {"ended": "gone", "held": True}
    r.end()


def test_ended_on_purpose():
    """It said why and ended without an error: it isn't started again until a person wants it. Without a word it is."""
    was, connectors.AGAIN = connectors.AGAIN, (0.05, 0.1, 0.1, 0.1, 0.1)
    try:
        for _ in range(5):                      # its last word must never be missed
            b = Bench(bad="leaves")
            b.radio.start()
            b.until(lambda: b.radio.status == "ended", "resting")
            time.sleep(0.2)
            assert b.log().count("start") == 1 and b.radio.why == "Sharing was turned off at home.", (b.log(), b.radio.why)
            b.radio.end()
        b = Bench(bad="leaves")
        b.radio.start()
        b.until(lambda: b.radio.status == "ended", "resting")
        b.radio.settings["bad"] = ""
        b.radio.try_again()
        b.until(lambda: b.radio.status == "running", "trying again when asked")
        b.radio.end()
        b = Bench(bad="leaves silently")
        b.radio.start()
        b.until(lambda: b.radio.status == "given up", "giving up", 8)
        assert b.log().count("start") == 5
        b.radio.end()
    finally:
        connectors.AGAIN = was


def test_crashes():
    connectors_again, connectors.AGAIN = connectors.AGAIN, (0.05, 0.1, 0.1, 0.1, 0.1)
    b = Bench(bad="crash")
    b.radio.start()
    b.until(lambda: b.radio.status == "given up", "giving up", 8)
    assert b.log().count("start") == 5 and b.radio.why == "the cable is broken"
    b.radio.settings["bad"] = ""
    b.radio.try_again()
    b.until(lambda: b.radio.status == "running", "trying again")
    b.radio.end()
    connectors.AGAIN = connectors_again
    n = Bench()
    n.about(run=["/nowhere/at/all"])
    r = connectors.Radio(connectors.Found(n.folder), {}, n.tell)
    r.start()
    n.radio = r
    n.until(lambda: r.status == "waiting", "a program that isn't there")
    assert "can't be started" in r.why
    r.end()


def test_a_program_in_its_own_folder():
    """Found by its name alone, before one of the system; what isn't there or can't be run stays as it is."""
    with tempfile.TemporaryDirectory() as top:
        def of(*run):
            with open(top + "/connector.json", "w") as f:
                json.dump({"name": "Own", "speaks": [1], "run": list(run)}, f)
            return connectors.Found(top).command()
        for name, mode in (("own-program", 0o755), ("cat", 0o755), ("notes", 0o644)):
            with open(f"{top}/{name}", "w") as f:
                f.write("#!/bin/sh\nexec cat\n")
            os.chmod(f"{top}/{name}", mode)
        assert of("own-program", "-x") == [top + "/own-program", "-x"] and of("cat") == [top + "/cat"]
        for as_is in (["python3", "-I", "connector.py"], ["notes"], ["./own-program"], ["/usr/bin/cat"], ["not-there"]):
            assert of(*as_is) == as_is, as_is


if __name__ == "__main__":
    tests = [(n, f) for n, f in list(globals().items()) if n.startswith("test_") and callable(f)]
    wrong = []

    def one(n, f):
        try:
            f()
        except BaseException as e:
            wrong.append(f"{n}: {type(e).__name__} {e}")
    slow = [threading.Thread(target=one, args=t) for t in tests if t[0] != "test_crashes"]
    [t.start() for t in slow], [t.join() for t in slow]
    one(*next(t for t in tests if t[0] == "test_crashes"))
    print("\n".join(wrong) or "connector tests: all passed")
    sys.stdout.flush()
    os._exit(bool(wrong))
