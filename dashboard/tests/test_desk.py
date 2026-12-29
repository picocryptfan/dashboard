"""Waking the screen and its brightness on KDE, GNOME and neither, with programs that only write down what they were asked."""
import os
import pathlib
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import desk  # noqa: E402

ASKED = None


def world(folder, name, kde=False, gnome=False, hangs=False):
    """PATH with only our own kscreen-doctor and busctl."""
    global ASKED
    d = pathlib.Path(folder, name)
    (d / "bin").mkdir(parents=True)
    ASKED = d / "asked"
    say = f'#!/bin/sh\necho "${{0##*/}} $*" >> {ASKED}\n'
    if kde:
        (d / "bin/kscreen-doctor").write_text(say + ("/bin/sleep 30\n" if hangs else ""))
    kept = d / "kept"           # the desktop's settings, one file each
    kept.mkdir()
    if kde:
        (d / "bin/kreadconfig6").write_text(f'#!/bin/sh\nfor k; do :; done; read v < {kept}/$k 2>/dev/null; echo "$v"\n')
        (d / "bin/kwriteconfig6").write_text(f'#!/bin/sh\n[ "$9" = "" ] && [ "$8" = --delete ] && {{ : > {kept}/$7; exit; }}; echo "$8" > {kept}/$7\n')
        (d / "bin/qdbus6").write_text(say)
    if gnome:
        (d / "bin/gsettings").write_text(f'#!/bin/sh\nif [ "$1" = get ]; then read v < {kept}/$3; echo "$v"; else echo "$4" > {kept}/$3; fi\n')
    (d / "bin/busctl").write_text(say + f'''case "$*" in
*org.kde.*get*|*get-property*org.kde*) {'echo "i 6300"' if kde else 'exit 1'};;
*org.kde.*) {'exit 0' if kde else 'exit 1'};;
*Mutter*) {'exit 0' if gnome else 'exit 1'};;
esac
''')
    for f in (d / "bin").iterdir():
        f.chmod(0o755)
    os.environ["PATH"] = str(d / "bin")
    os.environ["XDG_CURRENT_DESKTOP"] = "KDE" if kde else "ubuntu:GNOME" if gnome else ""
    for n, kind, now, most in (("panel", "raw", 400, 1000), ("acpi", "firmware", 3, 10)):
        (d / "lights" / n).mkdir(parents=True)
        for k, v in (("type", kind), ("brightness", now), ("max_brightness", most)):
            (d / "lights" / n / k).write_text(f"{v}\n")
    desk.LIGHTS = str(d / "lights")


def asked():
    t = ASKED.read_text().splitlines() if ASKED.exists() else []
    ASKED.unlink(missing_ok=True)
    return t


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as T:
        world(T, "kde", kde=True)
        assert desk.can_darken() and desk.screen(True) and desk.screen(False) and asked() == ["kscreen-doctor --dpms on", "kscreen-doctor --dpms off"]
        assert desk.light() == 63 and desk.set_light(70)
        assert asked()[-1].endswith("SetBrightness iu 7000 1")

        def night():
            return {f.name: f.read_text().strip() for f in sorted((ASKED.parent / "kept").iterdir())}

        desk.DIMMED = T + "/cache/night"
        before = {"Active": "false", "Mode": "", "NightTemperature": "4100"}
        for k, v in before.items():
            (ASKED.parent / "kept" / k).write_text(v + "\n")
        assert desk.dim() and night() == {"Active": "true", "Mode": "Constant", "NightTemperature": "2300"} and os.path.exists(desk.DIMMED)
        assert any(a.endswith("SetBrightness iu 250 1") for a in asked()) and not desk.dim() and night() == before, night()
        assert any(a.endswith("SetBrightness iu 6300 1") for a in asked()) and not os.path.exists(desk.DIMMED)
        pathlib.Path(desk.DIMMED).write_text("5200\n")          # dimmed by the version before, then updated
        assert not desk.dim() and any(a.endswith("SetBrightness iu 5200 1") for a in asked()) and not os.path.exists(desk.DIMMED)
        pathlib.Path(desk.DIMMED).write_text("")                # and one that was cut off
        assert not desk.dim() and any(a.endswith("SetBrightness iu 7000 1") for a in asked())

        world(T, "gnome", gnome=True)
        before = {"night-light-enabled": "false", "night-light-schedule-automatic": "true", "night-light-schedule-from": "20.0", "night-light-schedule-to": "6.0", "night-light-temperature": "uint32 2700"}
        for k, v in before.items():
            (ASKED.parent / "kept" / k).write_text(v + "\n")
        assert desk.dim() and night()["night-light-enabled"] == "true" and night()["night-light-temperature"] == "2300" and not desk.dim() and night() == before, night()
        asked()
        assert not desk.can_darken() and desk.screen(True)
        assert [a for a in asked() if "PowerSaveMode i 0" in a], "GNOME's screen is woken"
        assert not desk.screen(False) and not asked(), "never switched off there: a touch might not wake it"
        assert desk.light() == 30 and desk.set_light(50) and asked() == ["busctl --system call org.freedesktop.login1 /org/freedesktop/login1/session/auto org.freedesktop.login1.Session SetBrightness ssu backlight acpi 5"]
        desk.set_light(0)
        assert asked()[0].endswith("acpi 1"), "never quite dark"

        os.environ["XDG_CURRENT_DESKTOP"] = ""          # a service that isn't told which desktop there is
        assert desk.screen(True) and "PowerSaveMode i 0" in asked()[-1]

        world(T, "none")
        assert not desk.can_darken() and not desk.screen(True) and not desk.screen(False) and desk.light() == 30
        desk.LIGHTS = T + "/nowhere"
        assert desk.light() is None and desk.set_light(50) is False

        world(T, "hangs", kde=True, hangs=True)
        t = time.monotonic()
        assert not desk.screen(True) and time.monotonic() - t < 10, "a program that hangs isn't waited for"
        os.environ["PATH"], desk.LIGHTS = T + "/empty", T + "/nowhere"
        assert not desk.screen(True) and desk.light() is None and not desk.set_light(40), "no programs at all: no error"
    print("desk tests: all passed")
