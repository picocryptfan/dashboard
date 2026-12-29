#!/usr/bin/env python3
"""Anchor watch: sounds the alarm if the boat drags, or if anything stops us from knowing whether it is.

A separate program from the dashboard, on purpose: it keeps watching if the dashboard crashes, freezes or is
closed, systemd restarts it if it dies or hangs, and it starts again by itself after a reboot. The dashboard
checks that this program is alive and sounds its own alarm if it isn't.

It alarms when:
  * the boat is outside the circle
  * there is no GPS position (signal lost, receiver stopped, gpsd down, or the same old position repeating)
  * the GPS is too inaccurate to tell
    (in both cases a phone or a radio with its own GPS stands in, if the dashboard hears one and it is known to be on board)
  * the tablet's battery is about to run out
The alarm plays at full volume on every speaker, un-muting them, until the cause is gone or someone taps
Silence (2 minutes at a time). Only the standard library is used, so there is little here that can break.

  anchor_watch.py          watch the anchor saved in anchor.json (run by anchor-watch.service)
  anchor_watch.py --test   sound the alarm for a few seconds
"""
import array
import io
import json
import math
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import wave

DATA = os.path.expanduser("~/.local/share/gridsquare")
RUN = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
ANCHOR = f"{DATA}/anchor.json"            # written by the dashboard: {"lat", "lon", "radius_m", "ts"}
SILENCE = f"{RUN}/anchor-silence"         # holds the time (monotonic) until which the sound is off
STATUS = f"{RUN}/anchor-watch.json"       # written here every second, read by the dashboard
SOUND = f"{RUN}/anchor-alarm.wav"
OTHERS = f"{RUN}/anchor-others.json"      # written by the dashboard: {"phone": [when (monotonic), lat, lon, accuracy], "radio": ...}

GPSD = ("127.0.0.1", 2947)
GPS_LOST_S = 15          # no new position for this long = alarm
DRAG_S = 3               # outside the circle for this long = alarm (ignores a single bad fix)
POOR_GPS_S = 30          # accuracy worse than the circle for this long = alarm
BATTERY_PCT = 15         # on battery and at or below this = alarm
SILENCE_S = 120
SILENCE_MAX_S = 600      # a longer value is a leftover or a mistake: ignore it


def dist_m(lat1, lon1, lat2, lon2):
    a, b = math.radians(lat1), math.radians(lat2)
    h = (math.sin((b - a) / 2) ** 2
         + math.cos(a) * math.cos(b) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * 6371008.8 * math.asin(min(1.0, math.sqrt(h)))


def write(path, text):
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        f.write(text)
    os.replace(tmp, path)


# ------------------------------------------------------------------ GPS
class GPS(threading.Thread):
    """Reads gpsd directly. fix = (when received, lat, lon, accuracy in metres or None)."""

    def __init__(self):
        super().__init__(daemon=True)
        self.fix = None
        self.fix_time = None      # the receiver's own clock: the same value again is not a new position
        self.device = None        # with two receivers plugged in, only one of them counts
        self.connected = False

    def feed(self, m, now):
        if m.get("class") != "TPV" or m.get("mode", 0) < 2 or "lat" not in m or "lon" not in m:
            return
        if m.get("device") != self.device:
            if self.fix and now - self.fix[0] < 5:
                return
            self.device, self.fix_time = m.get("device"), None
        if m.get("time") and m["time"] == self.fix_time:
            return
        self.fix_time = m.get("time")
        acc = m.get("eph")
        if acc is None and "epx" in m and "epy" in m:
            acc = math.hypot(m["epx"], m["epy"])
        self.fix = (now, m["lat"], m["lon"], acc)

    def run(self):
        while True:
            try:
                with socket.create_connection(GPSD, timeout=10) as s:
                    s.sendall(b'?WATCH={"enable":true,"json":true};\n')
                    self.connected = True
                    for line in s.makefile("r", errors="replace"):
                        try:
                            self.feed(json.loads(line), time.monotonic())
                        except (ValueError, TypeError, AttributeError):
                            continue
            except OSError:
                pass
            self.connected = False
            time.sleep(2)


# ------------------------------------------------------------------ the phone or a radio stands in
def read_others():
    """What other receivers say, as the dashboard hears them. Anything odd in it counts as nothing."""
    out = {}
    try:
        with open(OTHERS) as f:
            for who, v in json.load(f).items():
                at, lat, lon, acc = (float(x) for x in v)
                if who in NAMES and all(math.isfinite(x) for x in (at, lat, lon, acc)):
                    out[who] = (at, lat, lon, acc)
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return out


NAMES = {"phone": "phone", "radio": "radio"}


class StandIn:
    """This device's own position as long as it is good, else that of the phone or a radio. One that lies ashore would never move and hide a
    dragging anchor. So it only counts if it agreed with our own until that was lost and was heard ever since, or if the anchor was set with it."""
    GAP_S = 60

    def __init__(self):
        self.trust = {}           # who -> when it was last heard, since it agreed with our own
        self.wrong = set()        # those that were somewhere else when last compared

    def pick(self, anchor, own, others, now):
        """(the position that counts, "" or who stands in)"""
        need = max(anchor["radius_m"], 25)
        there = own is not None and now - own[0] < GPS_LOST_S
        good = there and (own[3] is None or own[3] <= need)
        fresh = {w: f for w, f in others.items() if 0 <= now - f[0] < GPS_LOST_S}
        for w, f in fresh.items():
            if good and now - own[0] < 5 and now - f[0] < 5:
                if dist_m(own[1], own[2], f[1], f[2]) <= max(30, min(anchor["radius_m"], (own[3] or 15) + f[3])):
                    self.trust[w] = now
                    self.wrong.discard(w)
                else:
                    self.trust.pop(w, None)
                    self.wrong.add(w)
            elif w in self.trust and now - self.trust[w] < self.GAP_S:
                self.trust[w] = now
        if good:
            return own, ""
        for w in NAMES:
            known = now - self.trust.get(w, -1e9) < self.GAP_S or (anchor.get("from") == w and w not in self.wrong)
            if w in fresh and known and fresh[w][3] <= need:
                return fresh[w], w
        return own, ""


# ------------------------------------------------------------------ is anything wrong?
class Judge:
    """Decides whether to alarm. No clock, files or sound of its own, so it can be tested."""

    def __init__(self, started):
        self.started = started
        self.since = {}           # problem -> when it began

    def _lasting(self, name, is_so, now, seconds):
        if not is_so:
            self.since.pop(name, None)
            return False
        return now - self.since.setdefault(name, now) >= seconds

    def check(self, anchor, fix, battery, now):
        """battery: (percent or None, plugged in). Returns (state, message, distance in metres or None)."""
        radius = anchor["radius_m"]
        age = now - (fix[0] if fix else self.started)
        dist = dist_m(anchor["lat"], anchor["lon"], fix[1], fix[2]) if fix else None
        out = self._lasting("drag", dist is not None and dist > radius, now, DRAG_S)
        acc = fix[3] if fix else None
        poor = self._lasting("poor", acc is not None and acc > max(radius, 25), now, POOR_GPS_S)
        if age >= GPS_LOST_S:
            return "nogps", f"GPS LOST for {age:.0f} s. Can't tell if the anchor is holding.", dist
        if out:
            return "drag", f"ANCHOR DRAGGING: {dist:.0f} m from the anchor (limit {radius:.0f} m).", dist
        if poor:
            return "poor", f"GPS too inaccurate (±{acc:.0f} m) to watch a {radius:.0f} m circle.", dist
        pct, plugged = battery
        if pct is not None and pct <= BATTERY_PCT and not plugged:
            return "battery", f"The battery is at {pct}%. The anchor watch stops when it runs out.", dist
        return "ok", "", dist


def battery(base="/sys/class/power_supply"):
    """(percent or None, plugged in). battery.py knows every kind of charger; this stands in when it can't be used, for the alarm depends on no other file."""
    try:
        import battery as power
        st = power.look(base)
        if st.get("bat_pct"):
            return int(st["bat_pct"]), bool(st["ac"])
    except Exception as e:                      # whatever is wrong with it
        print("battery.py can't be used:", repr(e), flush=True)
    pct = plugged = None
    try:
        for n in sorted(os.listdir(base)):
            def said(what, n=n):
                with open(f"{base}/{n}/{what}") as f:
                    return f.read().strip()
            try:
                if os.path.exists(f"{base}/{n}/scope") and said("scope") == "Device":       # a mouse's or a headset's
                    continue
                kind = said("type")
                if kind in ("Mains", "USB", "Wireless"):
                    plugged = plugged or said("online") != "0"
                elif kind == "Battery" and pct is None:
                    pct = int(said("capacity"))
            except (OSError, ValueError):
                continue
    except OSError:
        pass
    return pct, bool(plugged)


# ------------------------------------------------------------------ noise
def make_sound(path, rate=48000, seconds=3.0, onto=False):
    """Two-tone siren around 2-3 kHz, where small speakers and ears are both at their best. onto: into the open file itself."""
    pcm = array.array("h")
    ph = 0.0
    for i in range(int(rate * seconds)):
        t = i / rate
        ph += (2900 if int(t * 6) % 2 else 2200) / rate
        s = math.sin(2 * math.pi * ph)
        pcm.append(int(32000 * max(-1.0, min(1.0, 2.5 * s))))        # clipped on purpose: louder
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    tmp = path if onto else f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(out.getvalue())
        if not onto:
            os.replace(tmp, path)
    except OSError:
        if not onto and os.path.exists(tmp):
            os.unlink(tmp)                       # half a file
        raise


in_memory = []


def sound_file():
    """The alarm as a file the players can open. If it can't be written, the disk being full for example, it is kept in memory: the alarm sounds all the same."""
    if not os.path.exists(SOUND):
        try:
            make_sound(SOUND)
        except OSError:
            if not in_memory:
                fd = os.memfd_create("anchor-alarm")
                make_sound(f"/proc/self/fd/{fd}", onto=True)
                in_memory.append(fd)
            return f"/proc/{os.getpid()}/fd/{in_memory[0]}"
    return SOUND


def run(cmd, timeout=5):
    """(worked, output). Never raises: a broken tool must not stop the alarm."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, "LC_ALL": "C"})
        return r.returncode == 0, r.stdout
    except (OSError, subprocess.SubprocessError):
        return False, ""


def wake():
    """The screen on. Only a help: whatever goes wrong in there, the alarm goes on."""
    try:
        import desk
        desk.screen(True)
    except Exception as e:
        print("the screen wasn't woken:", repr(e), flush=True)


def speakers():
    """Every real output (built-in, USB, HDMI, Bluetooth), not the virtual ones used by the radio decoders."""
    ok, out = run(["pactl", "list", "short", "sinks"])
    names = [ln.split("\t")[1] for ln in out.splitlines() if ln.count("\t") >= 2] if ok else []
    return [n for n in names if n.startswith(("alsa_output", "bluez_output"))]


def can_sound():
    """Whether anything is installed that can play the alarm."""
    return any(shutil.which(p) for p in ("pw-play", "paplay", "aplay", "ffplay"))


class Siren(threading.Thread):
    """Plays the alarm over and over while `on` is set."""

    def __init__(self):
        super().__init__(daemon=True)
        self.on = threading.Event()
        self.saved = {}           # speaker -> (volume, muted) from before the alarm
        self.failures = 0

    def loud(self, sinks):
        for s in sinks:
            if s not in self.saved:
                v = run(["pactl", "get-sink-volume", s])[1]
                pct = [p for p in v.replace("/", " ").split() if p.endswith("%")]
                self.saved[s] = (pct[0] if pct else "60%", "yes" in run(["pactl", "get-sink-mute", s])[1])
            run(["pactl", "set-sink-mute", s, "0"])
            run(["pactl", "set-sink-volume", s, "100%"])

    def restore(self):
        for s, (vol, muted) in self.saved.items():
            run(["pactl", "set-sink-volume", s, vol])
            run(["pactl", "set-sink-mute", s, "1" if muted else "0"])
        self.saved = {}

    def play_once(self):
        """One burst on all speakers. True if at least one played it."""
        sound = sound_file()
        sinks = speakers()
        self.loud(sinks)
        ps = []
        for s in sinks or [None]:
            for cmd in (["pw-play", *(["--target", s] if s else []), sound], ["paplay", *([f"--device={s}"] if s else []), sound]):
                try:
                    ps.append(subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
                    break
                except OSError:                  # not installed here: the next one
                    pass
        good = False
        for p in ps:
            try:
                good |= p.wait(timeout=10) == 0
            except subprocess.TimeoutExpired:
                p.kill()
        # sound system down: talk to the sound card directly, then try to bring the system back
        good = good or run(["aplay", "-q", sound], 10)[0] or run(["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", sound], 10)[0]
        if good:
            self.failures = 0
        else:
            self.failures += 1
            if os.path.exists(SOUND):
                os.unlink(SOUND)             # perhaps the file is damaged: make a new one next time
            if self.failures % 5 == 2:
                run(["systemctl", "--user", "restart", "pipewire", "pipewire-pulse", "wireplumber"], 20)
            time.sleep(1)
        return good

    def run(self):
        try:
            sound_file()                         # ready before it is needed
        except Exception as e:
            print("siren:", e, flush=True)
        while True:
            self.on.wait()
            try:
                self.play_once()
            except Exception as e:           # whatever happens, keep trying
                print("siren:", e, flush=True)
                time.sleep(1)
            if not self.on.is_set() and self.saved:
                self.restore()


# ------------------------------------------------------------------ screen
def silence(seconds=SILENCE_S):
    write(SILENCE, str(time.monotonic() + seconds))


def silenced(now):
    try:
        with open(SILENCE) as f:
            return 0 < float(f.read()) - now <= SILENCE_MAX_S
    except (OSError, ValueError):
        return False


class Popup:
    """A notification that stays on screen, with a Silence button, for when the dashboard isn't in front."""

    def __init__(self):
        self.p = None
        self.state = None

    def show(self, state, msg):
        if state == self.state and self.p and self.p.poll() is None:
            return
        self.close()
        self.state = state
        threading.Thread(target=wake, daemon=True).start()
        try:
            self.p = subprocess.Popen(["notify-send", "-a", "Dashboard", "-u", "critical", "-t", "0",
                                       "--action=silence=Silence 2 minutes", "ANCHOR ALARM", msg],
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            threading.Thread(target=self._wait, args=(self.p,), daemon=True).start()
        except OSError:
            self.p = None

    @staticmethod
    def _wait(p):
        if p.stdout.read().strip() == "silence":
            silence()

    def close(self):
        if self.p and self.p.poll() is None:
            self.p.terminate()
        self.p = self.state = None


# ------------------------------------------------------------------ main loop
def tell_systemd(msg):
    addr = os.environ.get("NOTIFY_SOCKET")
    if addr:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
                s.sendto(msg.encode(), "\0" + addr[1:] if addr[0] == "@" else addr)
        except OSError:
            pass


def read_anchor():
    """The anchor, None if it has been raised, or False if the file can't be read right now."""
    try:
        with open(ANCHOR) as f:
            a = json.load(f)
        return {"lat": float(a["lat"]), "lon": float(a["lon"]), "radius_m": float(a["radius_m"]), "from": a.get("from")}
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):
        return False


def watch():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))    # not a clean end: systemd starts it again
    anchor = read_anchor()
    if anchor is None:
        return 0
    gps, siren, popup = GPS(), Siren(), Popup()
    gps.start()
    siren.start()
    judge, stand_in, by = Judge(time.monotonic()), StandIn(), ""
    # the tablet must not fall asleep while anchored ("cat" ends when we do, however we end)
    awake = subprocess.Popen(["systemd-inhibit", "--what=sleep:idle", "--mode=block", "--who=Anchor watch",
                              "--why=The anchor alarm is on", "cat"], stdin=subprocess.PIPE,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    tell_systemd("READY=1")
    kicked = time.monotonic()
    try:
        while True:
            now = time.monotonic()
            a = read_anchor()
            if a is None:
                return 0
            anchor = a or anchor
            if anchor:
                was = by
                fix, by = stand_in.pick(anchor, gps.fix, read_others(), now)
                state, msg, dist = judge.check(anchor, fix, battery(), now)
                if by:
                    told = f"This device has no good GPS position. The {NAMES[by]}'s GPS watches the anchor: keep it on board."
                    msg = f"{msg} {told}".strip()
                    if by != was:
                        threading.Thread(target=run, args=(["notify-send", "-a", "Dashboard", "Anchor watch", told],), daemon=True).start()
            else:
                state, msg, dist = "error", "The saved anchor can't be read. Set the anchor alarm again.", None
            quiet = state != "ok" and silenced(now)
            if state != "ok" and not quiet:
                siren.on.set()
                popup.show(state, msg)
            else:
                siren.on.clear()
                popup.close()
            if state == "ok" and os.path.exists(SILENCE):
                os.unlink(SILENCE)               # the next problem must sound straight away
            try:
                write(STATUS, json.dumps({"at": now, "state": state, "msg": msg, "dist_m": dist, "by": by,
                                          "silenced": quiet, "sound_failing": siren.failures > 0}))
            except OSError:
                pass                             # the dashboard notices the old time and alarms too
            if not gps.connected and now - kicked > 60:       # gpsd itself is down: start it again
                kicked = now
                threading.Thread(target=run, args=(["sudo", "-n", "systemctl", "restart", "gpsd"], 20),
                                 daemon=True).start()
            tell_systemd("WATCHDOG=1")
            time.sleep(1)
    finally:
        siren.on.clear()
        siren.restore()
        popup.close()
        awake.terminate()


def test(seconds=6):
    s = Siren()
    end = time.monotonic() + seconds
    ok = False
    try:
        while time.monotonic() < end:
            ok |= s.play_once()
    finally:
        s.restore()
    print("alarm sound played" if ok else "THE ALARM SOUND DID NOT PLAY")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(test() if "--test" in sys.argv else watch())
