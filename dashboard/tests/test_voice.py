"""The voice with a pretend headset: nothing is played, no real sound setting is touched."""
import json
import os
import subprocess
import sys
import tempfile
import time
import wave

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="td-voice-test-")
BIN = TMP + "/bin"
os.mkdir(BIN)
STATE, SAID = TMP + "/state.json", TMP + "/said"
FAKE = f'''#!{sys.executable}
import json, os, sys, time, wave
s = json.load(open({STATE!r}))
a = sys.argv[1:]
if os.path.basename(sys.argv[0]) == "pacat":
    d = sys.stdin.buffer.read()
    open({SAID!r}, "a").write(json.dumps(dict(to=a[-1], way=s["way"], long=len(d) / 2 / 22050, zeros=len(d) - len(d.lstrip(bytes(1))))) + "\\n")
    sys.exit(0)
if os.path.basename(sys.argv[0]) == "pw-play":
    w = wave.open(a[-1]); n = w.getnframes(); d = memoryview(w.readframes(n)).cast("h")
    first = next((i for i, x in enumerate(d) if abs(x) > 300), n) / w.getframerate()
    open({SAID!r}, "a").write(json.dumps(dict(to=a[1] if a[0] == "--target" else "", way=s["way"], first=first, peak=max(d))) + "\\n")
    time.sleep(s.get("long", 0))
    sys.exit(1 if s.get("deaf") and a[0] == "--target" else 0)
if os.path.basename(sys.argv[0]) == "parec":          # a dead call gives only zeros
    dead = s["log"].count("headset-head-unit") <= s.get("dead", 0)
    while True:
        sys.stdout.buffer.write(bytes(3200) if dead else b"ab" * 1600); sys.stdout.flush(); time.sleep(0.1)
if a[0] == "get-default-sink":
    print("alsa_output.pci-1.analog-stereo")
elif a[0] == "set-card-profile":
    if s.get("refuses") and a[2].startswith("headset"):
        sys.exit(1)
    s["way"] = a[2]; s["log"].append(a[2]); json.dump(s, open({STATE!r} + ".new", "w")); os.replace({STATE!r} + ".new", {STATE!r})
elif a[-1] == "cards":
    print(json.dumps([dict(name="bluez_card.00", active_profile=s["way"], profiles=dict((k, dict(available=True, priority=p)) for k, p in
          dict([("off", 0), ("a2dp-sink-sbc", 132), ("a2dp-sink", 135), ("headset-head-unit", 8)]).items()))] if s["there"] else []))
elif a[-1] == "sources":
    print(json.dumps([dict(name="bluez_input.00")] if s["there"] and "dead" in s else []))
elif a[-1] == "sinks":
    print(json.dumps([dict(name="bluez_output.00.1", properties=dict([("api.bluez5.profile", s["way"])]))] if s["there"] else []))
'''
for name in ("pactl", "pw-play", "pacat", "parec"):
    with open(f"{BIN}/{name}", "w") as f:
        f.write(FAKE)
    os.chmod(f"{BIN}/{name}", 0o755)
os.environ["PATH"] = BIN + ":" + os.environ["PATH"]
os.environ["TMPDIR"] = tempfile.tempdir = TMP
sys.path.insert(0, HERE)
import voiceout  # noqa: E402

assert voiceout.LOCK.startswith(TMP)


def begin(**kw):
    with open(STATE, "w") as f:
        json.dump({"there": True, "way": "a2dp-sink", "log": [], **kw}, f)
    for p in (SAID, voiceout.LOCK):
        if os.path.exists(p):
            os.unlink(p)


def state():
    with open(STATE) as f:
        return json.load(f)


def said():
    with open(SAID) as f:
        return [json.loads(x) for x in f]


def make(path):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(22050)
        w.writeframes(b"".join(int(6000 * (-1) ** (i // 40)).to_bytes(2, "little", signed=True) for i in range(11025)))


def say():
    voiceout.say(make, TMP + "/v.wav")


def test_as_a_call_and_back_to_the_podcast():
    begin()
    say()
    say()                                       # "Then, turn left": the same call, without another pause
    assert state()["way"] == "headset-head-unit"
    a, b = said()
    assert a["to"] == b["to"] == "bluez_output.00.1" and a["way"] == b["way"] == "headset-head-unit"
    assert a["first"] > 1.1 and b["first"] < 0.1 and a["peak"] < 7000, (a, b)       # not louder: it is at the ear
    time.sleep(voiceout.HOLD_S + 0.8)
    assert state()["log"] == ["headset-head-unit", "a2dp-sink"], state()["log"]


def test_many_sentences_without_gaps():
    begin()
    one = b"\1\1" * 22050                       # a second each
    assert voiceout.say_on(iter([one] * 3), 22050, lambda: False) is None
    x = said()[0]
    assert x["way"] == "headset-head-unit" and x["to"].endswith("bluez_output.00.1") and abs(x["long"] - 3 - voiceout.WAKE_S) < 0.01, x
    asked = []

    def parts():
        yield one
        yield one
        asked.append(1)
        time.sleep(1)
        yield b"\2\2" * 99
    left = voiceout.say_on(parts(), 22050, lambda: bool(asked))
    assert left == one + b"\2\2" * 99           # a direction came: this waits, and what was perhaps not heard to its end
    voiceout.hang_up()
    assert state()["way"] == "headset-head-unit"            # too soon
    time.sleep(voiceout.HOLD_S)
    voiceout.hang_up()
    assert state()["way"] == "a2dp-sink"


def test_a_direction_stops_it_in_the_middle():
    begin()
    long, asked = b"\1\1" * 22050, []

    def parts():
        yield long
        asked.append(1)
        time.sleep(1)
    assert voiceout.say_on(parts(), 22050, lambda: bool(asked)) == long


def test_the_call_ends_too_early():
    begin()
    one, two, three = (bytes([n, n]) * 22050 for n in (1, 2, 3))

    def parts():
        yield one
        yield two
        s = state()                             # something puts the headset back to the podcast while the second is said
        s["way"] = "a2dp-sink"
        with open(STATE, "w") as f:
            json.dump(s, f)
        time.sleep(1)
        yield three
    assert voiceout.say_on(parts(), 22050, lambda: False) == two + three
    assert voiceout.say_on(iter([two + three]), 22050, lambda: False) is None and said()[-1]["way"] == "headset-head-unit"


def test_the_call_ends_in_the_last_sentence():
    begin()

    def parts():
        yield b"\1\1" * 22050
        with open(STATE, "w") as f:
            json.dump({"there": True, "way": "a2dp-sink", "log": []}, f)
        time.sleep(1)
    assert voiceout.say_on(parts(), 22050, lambda: False) == b"\1\1" * 22050


def test_without_a_headset_from_the_speaker():
    begin(there=False)
    say()
    assert said()[0]["to"] == "" and said()[0]["peak"] > 15000 and not state()["log"]


def test_many_sentences_from_the_speaker():
    begin(there=False)
    one = b"\0\x10" * 22050
    assert voiceout.say_on(iter([one, one]), 22050, lambda: False) is None
    assert "bluez" not in said()[0]["to"] and abs(said()[0]["long"] - 2) < 0.01


def test_a_call_without_sound_is_made_again():
    """Every fifth call to the real headset was dead, and what was said in it was lost."""
    rate, keep, resets = 22050, (voiceout.lost, voiceout.reset), []
    voiceout.lost = lambda *a: None
    voiceout.reset = lambda: resets.append(1) or True
    try:
        for dead, calls in ((0, 1), (1, 2), (2, 3), (9, 3)):
            begin(dead=dead, long=4)
            resets.clear()
            voiceout.Probe.gave_up = -1e9
            voiceout.say(make, TMP + "/v.wav")
            assert state()["log"].count("headset-head-unit") == calls and len(resets) == (dead > 1), (dead, resets, state()["log"])     # never more than three times
            time.sleep(1.8)
        time.sleep(1)
        begin(dead=1, long=0.5)                 # "Continue for 8 kilometers." was over before anybody noticed
        voiceout.Probe.gave_up = -1e9
        voiceout.say(make, TMP + "/v.wav")
        assert state()["log"].count("headset-head-unit") == 2, state()["log"]
        time.sleep(1.8)
        begin(dead=0)                           # a living call answers at once: no long silence before the first word
        voiceout.say(make, TMP + "/v.wav")
        assert said()[-1]["first"] < 0.4, said()
        time.sleep(1.8)
        begin(dead=1)
        voiceout.say_on.dead = 0
        three = [bytes([i, 1]) * (rate // 4) for i in (1, 2, 3)]
        assert voiceout.say_on(iter(three), rate, lambda: False) == b"".join(three)
        voiceout.say_on.dead = 0
        time.sleep(1.8)
        voiceout.Probe.gave_up = -1e9
        assert voiceout.Probe("bluez_output.00.1").dead() is False

        def slow():
            for _ in range(6):
                time.sleep(1)
                yield b"ab" * rate
        begin(dead=1)
        left = voiceout.say_on(slow(), rate, lambda: False)
        assert left and state()["way"].startswith("a2dp"), (left and len(left), state())
        time.sleep(1.8)
        assert voiceout.say_on(iter([left]), rate, lambda: False) is None and state()["way"] == "headset-head-unit"
    finally:
        voiceout.lost, voiceout.reset = keep


def test_a_headset_that_will_not():
    for how in ("refuses", "deaf"):
        begin(**{how: True})
        say()
        assert said()[-1]["to"] == "", said()           # the direction isn't lost
        assert state()["way"] == "a2dp-sink"


def test_after_a_restart_of_the_tablet():
    begin()
    with open(voiceout.LOCK, "w") as f:
        f.write("999999999")                    # its clock began again
    say()
    assert said()[0]["first"] > 1.1
    time.sleep(voiceout.HOLD_S + 0.8)
    assert state()["way"] == "a2dp-sink"


def test_pauses():
    c, e = voiceout.COMMA_S, voiceout.STOP_S
    assert voiceout.phrases("In 2 kilometres, keep right, then turn left. Done.") == [
        ("In 2 kilometres,", c), ("keep right,", c), ("then turn left.", e), ("Done.", e)]
    assert voiceout.phrases("Yes, 1,099 kilometres at 2.5 metres") == [("Yes, 1,099 kilometres at 2.5 metres", e)]


def test_saints_and_streets():
    for a, b in (("winds along the St. Clair", "winds along the Saint Clair"), ("Exit to St-Denis, Ste-Anne", "Exit to Saint Denis, Sainte Anne"),
                 ("Turn onto Main St. Then stop.", "Turn onto Main Street. Then stop."), ("Lake St. Clair, St. John's", "Lake Saint Clair, Saint John's"),
                 ("Sault Ste. Marie", "Sault Sainte Marie"), ("St-Hubert Express", "Saint Hubert Express"), ("Stop at the store", "Stop at the store")):
        assert voiceout.saints(a) == b, voiceout.saints(a)
    assert voiceout.said("the St. Clair") == "the Saint Clair"


def test_numbers_as_people_say_them():
    for a, b in (("at 11:59, exit 375 onto Route 10", "at eleven fifty nine, exit three seventy five onto Route ten"),
                 ("889 kilometres, about 8.5 hours", "eight hundred and eighty nine kilometres, about eight and a half hours"),
                 ("1,099 km at 7.7 W", "one thousand and ninety nine kilometres at seven point seven watts"),
                 ("45% by 3:05 p.m. or 14:00", "forty five percent by three oh five p m or two o'clock"),
                 ("$150, 2-3 stops, NB 107", "a hundred and fifty dollars, two to three stops, NB one oh seven"),
                 ("Call 506-446-4444 or (506) 555-0120.", "Call five oh six, four four six, four four four four or five oh six, five five five, oh one two oh."),
                 ("Highway 364, 110 km/h, then 100 kilometres and 120 km", "Highway three sixty four, a hundred and ten kilometres an hour, then a hundred kilometres and a hundred and twenty kilometres"),
                 ("Keep right on NB 2, TCH, 1,100 km", "Keep right on NB two, Trans Canada Highway, one thousand one hundred kilometres"),
                 ("Turn right onto 1, TCH, Trans-Canada Highway.", "Turn right onto one, Trans Canada Highway."),
                 ("take exit 19B onto 2 West", "take exit nineteen B onto two West"), ("Libritts_r2 and MP3", "Libritts_r2 and MP3")):
        assert voiceout.said(a) == b, (a, voiceout.said(a))


def test_stopped_in_the_middle():
    """The dashboard is restarted while it speaks: the headset must not stay in a call."""
    begin(long=20)
    os.makedirs(TMP + "/piper", exist_ok=True)
    with open(TMP + "/piper/__init__.py", "w") as f:
        f.write("from types import SimpleNamespace as N\nSynthesisConfig = N\nclass PiperVoice:\n    config = N(sample_rate=22050, length_scale=1)\n    @staticmethod\n    def load(p): return PiperVoice()\n    def synthesize(self, t, how): return [N(audio_int16_bytes=b'\\1\\1' * 9000)]\n")
    p = subprocess.Popen([sys.executable, HERE + "/tts_server.py"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                         env={**os.environ, "PYTHONPATH": TMP})
    assert p.stdout.readline() == "ready\n"
    p.stdin.write("Turn right.\n")
    p.stdin.flush()
    for _ in range(60):
        if os.path.exists(SAID):
            break
        time.sleep(0.1)
    assert state()["way"] == "headset-head-unit"
    t = time.monotonic()
    p.terminate()
    p.wait(5)
    assert time.monotonic() - t < 3 and state()["way"] == "a2dp-sink", state()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok ", name)
    print("voice tests: all passed")
