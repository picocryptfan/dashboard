"""The device's screen on the desktops Dashboard knows: on, off, and how bright. The anchor alarm wakes the screen with it, so nothing in here
raises an error or waits long. KDE Plasma can do all of it. On GNOME the screen can be woken, but isn't switched off from here: a touch might not
wake it again. The brightness goes through the system's session service on every other desktop.
    desk.py dim     the moon key: very dim and warm, and the next time as it was before"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys

KDE = ("org.kde.ScreenBrightness", "/org/kde/ScreenBrightness/display0", "org.kde.ScreenBrightness.Display")
MUTTER = ("org.gnome.Mutter.DisplayConfig", "/org/gnome/Mutter/DisplayConfig", "org.gnome.Mutter.DisplayConfig")
LIGHTS = "/sys/class/backlight"
DIMMED = os.path.expanduser("~/.cache/night-mode.state")        # there while the screen is dim: what to go back to
WARM = 2300                 # kelvin


def _run(*a):
    """(worked, output)"""
    try:
        r = subprocess.run(a, capture_output=True, text=True, timeout=4, env={**os.environ, "LC_ALL": "C"})
        return r.returncode == 0, r.stdout
    except (OSError, subprocess.SubprocessError):
        return False, ""


def _gnome():
    return "GNOME" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper()


def can_darken():
    return not _gnome() and bool(shutil.which("kscreen-doctor"))


def screen(on):
    """Whether something answered. A service that isn't told which desktop there is tries both."""
    ways = [lambda: _run("kscreen-doctor", "--dpms", "on" if on else "off")[0]]
    if on:
        ways.append(lambda: _run("busctl", "--user", "set-property", *MUTTER, "PowerSaveMode", "i", "0")[0])
    return any(w() for w in (reversed(ways) if _gnome() else ways))


def _lamp():
    """(name, now, most) of the screen's light, as the kernel tells it, or None."""
    found = []
    for d in glob.glob(LIGHTS + "/*"):
        try:
            v = [open(f"{d}/{n}").read().strip() for n in ("type", "brightness", "max_brightness")]
            found.append((("firmware", "platform", "raw").index(v[0]), os.path.basename(d), int(v[1]), int(v[2])))
        except (OSError, ValueError):
            pass
    return min(found)[1:] if found else None


def light():
    """How bright, in percent, or None."""
    ok, out = (False, "") if _gnome() else _run("busctl", "--user", "get-property", *KDE, "Brightness")
    m = re.search(r"(\d+)", out) if ok else None
    if m:
        return round(int(m[1]) / 100)
    lamp = _lamp()
    return round(lamp[1] * 100 / lamp[2]) if lamp and lamp[2] else None


def set_light(percent):
    percent = max(1, min(100, percent))
    if not _gnome() and _run("busctl", "--user", "call", *KDE, "SetBrightness", "iu", str(round(percent * 100)), "1")[0]:
        return True
    lamp = _lamp()
    return bool(lamp) and _run("busctl", "--system", "call", "org.freedesktop.login1", "/org/freedesktop/login1/session/auto", "org.freedesktop.login1.Session",
                               "SetBrightness", "ssu", "backlight", lamp[0], str(max(1, round(lamp[2] * percent / 100))))[0]


# ------------------------------------------------------------------ the moon key
NIGHT = ("--file", "kwinrc", "--group", "NightColor", "--key")
COLOR = "org.gnome.settings-daemon.plugins.color"


def _colours(want=None):
    """The desktop's own night colours: what is set now, or set to `want`. A key without a value goes back to the desktop's own."""
    if _gnome():
        keys = ("night-light-enabled", "night-light-schedule-automatic", "night-light-schedule-from", "night-light-schedule-to", "night-light-temperature")
        if want is None:
            return {k: v.strip() for k in keys for ok, v in [_run("gsettings", "get", COLOR, k)] if ok}
        for k, v in want.items():
            _run("gsettings", "set", COLOR, k, v)
        return want
    if not shutil.which("kwriteconfig6"):
        return {}
    if want is None:
        return {k: _run("kreadconfig6", *NIGHT, k)[1].strip() for k in ("Active", "Mode", "NightTemperature")}
    for k, v in want.items():
        _run("kwriteconfig6", "--notify", *NIGHT, k, *([v] if v else ["--delete"]))
    _run("qdbus6", "org.kde.KWin", "/KWin", "reconfigure")
    return want


def dim():
    """Very dim and warm, or back. True: it is dim now."""
    try:
        with open(DIMMED) as f:
            was = json.load(f)
    except (OSError, ValueError):
        was = {} if os.path.exists(DIMMED) else None
    if was is None:
        os.makedirs(os.path.dirname(DIMMED), exist_ok=True)
        was = {"light": light(), "colours": _colours()}
        with open(DIMMED + ".new", "w") as f:
            json.dump(was, f)
        os.replace(DIMMED + ".new", DIMMED)
        set_light(2.5)
        if was["colours"]:
            _colours({"night-light-enabled": "true", "night-light-schedule-automatic": "false", "night-light-schedule-from": "0.0", "night-light-schedule-to": "23.99",
                      "night-light-temperature": str(WARM)} if _gnome() else {"Active": "true", "Mode": "Constant", "NightTemperature": str(WARM)})
        return True
    os.remove(DIMMED)
    if not isinstance(was, dict):           # as it was kept until 2026: only the brightness
        was = {"light": was / 100, "colours": {} if _gnome() else {"Mode": "", "NightTemperature": ""}}
    set_light(was.get("light") or 70)
    _colours(was.get("colours") or {})
    return False


if __name__ == "__main__" and sys.argv[1:] == ["dim"]:
    on = dim()
    _run("notify-send", "-i", "weather-clear-night" if on else "weather-clear", "Night mode on" if on else "Night mode off", "Tap again to go back" if on else "The screen is as before")
