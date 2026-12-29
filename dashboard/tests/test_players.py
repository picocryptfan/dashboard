"""Sounds are played by whatever is installed, and the anchor alarm knows when nothing is. Made-up players that only write down what they were asked."""
import os
import subprocess
import stat
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import anchor_watch  # noqa: E402
import players  # noqa: E402

tmp = tempfile.TemporaryDirectory()
LOG = f"{tmp.name}/log"


def here(**programs):
    """Only these players are installed, each ending with the number given."""
    d = tempfile.mkdtemp(dir=tmp.name)
    for name, code in programs.items():
        p = f"{d}/{name.replace('_', '-')}"
        with open(p, "w") as f:
            f.write(f'#!/bin/sh\necho "{name.replace("_", "-")} $*" >> {LOG}\nexit {code}\n')
        os.chmod(p, stat.S_IRWXU)
    os.environ["PATH"] = d
    open(LOG, "w").close()


def said():
    return open(LOG).read().split("\n")[:-1]


was = os.environ["PATH"]
sounds = anchor_watch.SOUND
try:
    here(pw_play=0, aplay=0)
    assert players.play("/a.wav", "headset") and said() == ["pw-play --target headset /a.wav"], said()
    here(pw_play=1, paplay=0, aplay=0)                      # the first one can't: the next one does
    assert players.play("/a.wav") and said() == ["pw-play /a.wav", "paplay /a.wav"], said()
    here(pw_play=1, paplay=0, aplay=0)                      # but a headset that refuses is reported, not passed over
    assert not players.play("/a.wav", "headset") and said() == ["pw-play --target headset /a.wav"], said()
    here(paplay=0, aplay=0)
    assert players.play("/a.wav", "headset") and said() == ["paplay --device=headset /a.wav"], said()
    here(aplay=0, ffplay=0)                                 # ALSA's player knows no other files than WAV
    assert players.play("/a.wav") and players.play("/b.oga") and [x.split()[0] for x in said()] == ["aplay", "ffplay"], said()
    here()
    assert not players.play("/a.wav") and not anchor_watch.can_sound()

    anchor_watch.SOUND = f"{tmp.name}/alarm.wav"
    anchor_watch.make_sound(anchor_watch.SOUND)
    anchor_watch.time.sleep = lambda s: None
    for programs, who in (({"pw_play": 0}, "pw-play"), ({"paplay": 0}, "paplay"), ({"aplay": 0}, "aplay"), ({"ffplay": 0}, "ffplay"),
                          ({"pw_play": 1, "aplay": 0}, "pw-play aplay"), ({"pw_play": 1, "aplay": 1, "ffplay": 0}, "pw-play aplay ffplay")):
        here(**programs)
        s = anchor_watch.Siren()
        assert anchor_watch.can_sound() and s.play_once() and " ".join(x.split()[0] for x in said()) == who, (programs, said())
    here(pw_play=1, aplay=1)
    assert not anchor_watch.Siren().play_once()

    # nowhere to write the sound, the disk being full: it sounds all the same, and the players get the whole of it
    good = f"{tmp.name}/good.wav"
    anchor_watch.make_sound(good)
    anchor_watch.SOUND = "/nowhere/alarm.wav"
    here(pw_play=0)
    assert anchor_watch.Siren().play_once() and anchor_watch.Siren().play_once()
    paths = {x.split()[-1] for x in said()}
    assert len(paths) == 1, paths
    os.environ["PATH"] = was
    for _ in range(2):                                      # another program can open it, more than once
        assert subprocess.run(["cmp", good, *paths]).returncode == 0
finally:
    os.environ["PATH"], anchor_watch.SOUND = was, sounds
print("players tests: all passed")
