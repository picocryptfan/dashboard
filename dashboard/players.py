"""Plays a sound file with whatever this Linux has for it. PipeWire's own player first; then PulseAudio's, ALSA's and ffmpeg's."""
import shutil
import subprocess


def commands(path, target=None):
    """The players that are installed, best first. target: one speaker, by its PipeWire name. Then only the best one that can choose a speaker:
    another one might quietly play it somewhere else, and nobody would learn that the headset refused."""
    all_ = [["pw-play", *(["--target", target] if target else []), path], ["paplay", *([f"--device={target}"] if target else []), path]]
    if path.endswith(".wav"):
        all_.append(["aplay", "-q", path])
    all_.append(["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", path])
    there = [c for c in all_ if shutil.which(c[0])]
    return [c for c in there if c[0] in ("pw-play", "paplay")][:1] if target else there


def play(path, target=None, timeout=None):
    """Whether one of them played it to the end. One that takes too long has played (or hangs): no other one starts over it."""
    for c in commands(path, target):
        try:
            if subprocess.run(c, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout).returncode == 0:
                return True
        except subprocess.TimeoutExpired:
            return False
        except OSError:
            pass
    return False
