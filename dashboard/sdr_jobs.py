"""Receiver jobs started by the SDR page (listen with filters, scanner, IQ record, IQ replay) and the
recordings folder. Pure functions + a small runner; no GTK, so the command lines can be unit-tested.

Jobs run as the same "sdr-job" user unit that ~/.local/bin/sdr-mode uses, so `sdr-mode off` (every Stop
button) stops them too, and only one thing uses the SDR at a time. Receive only.
"""
import os
import re
import shlex
import subprocess
import time
import wave

import malachite
import sdr_dsp
import sdr_scan

HOME = os.path.expanduser("~")
HERE = os.path.dirname(os.path.abspath(__file__))
SDR_MODE = f"{HOME}/.local/bin/sdr-mode"
RUN = sdr_dsp.RUN
STATE = f"{RUN}/sdr-mode"
SCAN_CFG = f"{RUN}/sdr-scan-cfg.json"
REC_DIR = sdr_scan.REC_DIR
IQ_RATES = sdr_scan.RATES
DEVICES = {"hackrf": "HackRF", "rtlsdr": "RTL-SDR", "malachite": "Malachite"}         # best first, for "Auto"
MALACHITE = f"python3 -I {shlex.quote(os.path.join(HERE, 'malachite.py'))}"


NO_DEVICE = {None: "No receiver plugged in. Plug in the RTL-SDR or the Malachite, or put the PortaPack in HackRF mode.",
             "rtlsdr": "The RTL-SDR isn't plugged in (or pick Auto or another one under Radios).",
             "hackrf": "The HackRF isn't in SDR mode (PortaPack: tap 'Switch to HackRF mode', or pick Auto).",
             "malachite": "The Malachite isn't plugged in or isn't switched on (or pick Auto under Radios)."}


def iq_offset(dev):
    """Raw recordings are tuned this far above the wanted frequency: it keeps the signal off the middle."""
    return malachite.OFFSET if dev == "malachite" else 250_000


def iq_rate(dev):
    if dev == "malachite":              # the device says what it has
        found = malachite.find()
        if found and found["iq"]:
            return found["iq"]["rate"]
    return IQ_RATES[dev]


def can_receive(dev, hz):
    """None, or why this receiver can't have that frequency."""
    if dev == "malachite" and not malachite.receives(hz):
        return f"The Malachite doesn't receive {hz / 1e6:.3f} MHz: it has 10 kHz to 380 MHz and 404 MHz to 2 GHz."
    if dev == "rtlsdr" and hz < 24e6:
        return f"The RTL-SDR doesn't receive {hz / 1e6:.3f} MHz: it starts at 24 MHz. The HackRF and the Malachite go lower."
    return None


def audio_out(route, rate):
    """The end of a shell pipeline that plays signed 16-bit mono."""
    cmds = [" ".join(c) for c in sdr_scan.audio_cmds(route, rate)]
    return cmds[0] if len(cmds) == 1 else f"tee >({cmds[1]}) | {cmds[0]}"


def listen_rate(mode, bw):
    """rx_fm sample rate (= channel width and audio rate) for a mode/bandwidth."""
    if mode == "wbfm":
        return 48000
    if mode == "fm":
        return 16000 if bw and bw <= 12_500 else 24000
    if mode == "am":
        return 12000 if bw and bw <= 6000 else 24000
    return 24000


def listen_cmd(dev, hz, mode, bw=None, squelch=0, opts=(), route="speaker"):
    """Shell pipeline: rx_fm -> sdr_audio.py (live noise filters / record) -> speaker or decoder apps.
    opts: subset of {'rdc', 'agc', 'fir'} (rx_fm options; need a restart to change)."""
    rate = listen_rate(mode, bw)
    helper = f"python3 -I {shlex.quote(os.path.join(HERE, 'sdr_audio.py'))} --rate {rate}"
    if dev == "malachite":              # the radio demodulates; its own squelch and AGC count
        return f"{MALACHITE} sound {int(hz)} {mode} --rate {rate} 2>/dev/null | {helper} | {audio_out(route, rate)}"
    soapy = "driver=hackrf" if dev == "hackrf" else "driver=rtlsdr"
    if mode == "wbfm":
        dem = "-M wbfm -s 200000 -r 48000"
    else:
        dem = f"-M {mode} -s {rate}"
        if squelch and mode in ("fm", "am"):
            dem += f" -l {int(squelch)}"
    for o in ("rdc", "agc"):
        if o in opts:
            dem += f" -E {o}"
    if "fir" in opts:
        dem += " -F 9"
    return f"rx_fm -d {soapy} -f {int(hz)} {dem} - 2>/dev/null | {helper} | {audio_out(route, rate)}"


def iq_cmd(dev, centre, secs, path):
    """IQ capture to a file (receive only: rtl_sdr, hackrf_transfer -r, or the Malachite's sound card)."""
    if dev == "malachite":
        return f"exec {MALACHITE} iq {int(centre)} --secs {secs:g} --out {shlex.quote(path)}"
    rate = IQ_RATES[dev]
    n = int(rate * secs)
    q = shlex.quote(path)
    if dev == "hackrf":
        return f"exec hackrf_transfer -r {q} -f {int(centre)} -s {rate} -l 32 -g 30 -a 0 -n {n}"
    return f"exec rtl_sdr -f {int(centre)} -s {rate} -n {n} {q}"


def scan_cmd():
    return f"exec python3 -I {shlex.quote(os.path.join(HERE, 'sdr_scan.py'))} scan {shlex.quote(SCAN_CFG)}"


def replay_argv(path, offset, mode, route="speaker", bw=None):
    a = ["python3", "-I", os.path.join(HERE, "sdr_scan.py"), "replay", path, "--offset", str(int(offset)),
         "--mode", mode, "--route", route]
    return a + (["--bw", str(int(bw))] if bw else [])


def run_unit(cmd, state, restart=True, run=subprocess.run):
    """Free the SDR (sdr-mode off), start `cmd` as the sdr-job unit, record `state` for sdr-mode status.
    Returns (ok, message)."""
    run([SDR_MODE, "off"], capture_output=True, text=True, timeout=20)
    argv = ["systemd-run", "--user", "--unit=sdr-job", "--collect", "--quiet"]
    if restart:
        argv += ["-p", "Restart=on-failure", "-p", "RestartSec=10"]
    r = run(argv + ["/bin/bash", "-c", cmd], capture_output=True, text=True, timeout=20)
    if r.returncode != 0:
        return False, (r.stderr or r.stdout or "systemd-run failed").strip()[:200]
    try:
        with open(STATE, "w") as f:
            f.write(state + "\n")
    except OSError:
        pass
    return True, ""


def current_job(check=True):
    """First line of the sdr-mode state file, e.g. 'listen rtlsdr 146520000 fm speaker'; '' if nothing runs
    (check=True also asks systemd whether the sdr-job unit is still alive)."""
    try:
        with open(STATE) as f:
            job = f.readline().strip()
    except OSError:
        return ""
    if job in ("", "off") or (check and not unit_active()):
        return ""
    return job


def unit_active(run=subprocess.run):
    try:
        return run(["systemctl", "--user", "is-active", "-q", "sdr-job.service"], timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


# ---------------------------------------------------------------------------- recordings
AUDIO_RE = re.compile(r"^(?P<ts>\d{8}-\d{6})_(?P<mhz>\d+\.\d+)MHz_(?P<mode>[A-Z]+)(?:_(?P<name>.*))?\.wav$")
IQ_RE = re.compile(r"^IQ_(?P<ts>\d{8}-\d{6})_(?P<mhz>\d+\.\d+)MHz_(?P<sps>\d+)sps")
REC_EXT = (".wav", ".cu8", ".cs8", ".cs16", ".cf32")


def fmt_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def fmt_dur(s):
    if s is None:
        return "?"
    s = int(round(s))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def wav_seconds(path):
    try:
        with wave.open(path) as w:
            return w.getnframes() / float(w.getframerate())
    except (OSError, EOFError, wave.Error):
        return None


def recording_info(path):
    """dict(kind 'audio'|'iq', title, ts (epoch or mtime), hz, mode, size, secs, centre, rate, target)."""
    base = os.path.basename(path)
    st = os.stat(path)
    d = {"path": path, "name": base, "size": st.st_size, "ts": st.st_mtime, "hz": None, "mode": None,
         "kind": "audio" if base.lower().endswith(".wav") else "iq"}
    if d["kind"] == "audio":
        m = AUDIO_RE.match(base)
        d["secs"] = wav_seconds(path)
        if m:
            d["hz"] = float(m["mhz"]) * 1e6
            d["mode"] = m["mode"].lower()
            d["ts"] = _ts(m["ts"], st.st_mtime)
            d["title"] = f"{float(m['mhz']):.4f} MHz {m['mode']}" + (f" · {m['name']}" if m["name"] else "")
        else:
            d["title"] = base
    else:
        centre, rate, fmt = sdr_scan.iq_meta(path)
        d.update(centre=centre, rate=rate, fmt=fmt, target=sdr_scan.iq_target(path), secs=sdr_scan.iq_seconds(path))
        m = IQ_RE.match(base)
        if m:
            d["ts"] = _ts(m["ts"], st.st_mtime)
        tgt = d["target"] or centre
        d["hz"] = tgt
        d["title"] = (f"IQ {tgt / 1e6:.4f} MHz · {rate / 1e6:g} MS/s" if tgt and rate else f"IQ {base}")
    return d


def _ts(s, default):
    try:
        return time.mktime(time.strptime(s, "%Y%m%d-%H%M%S"))
    except ValueError:
        return default


def list_recordings(folder=None):
    folder = folder or REC_DIR
    try:
        names = [n for n in os.listdir(folder) if n.lower().endswith(REC_EXT)]
    except OSError:
        return []
    out = []
    for n in names:
        try:
            out.append(recording_info(os.path.join(folder, n)))
        except OSError:
            continue
    return sorted(out, key=lambda d: -d["ts"])


def free_bytes(folder=None):
    folder = folder or REC_DIR
    try:
        os.makedirs(folder, exist_ok=True)
        s = os.statvfs(folder)
        return s.f_bavail * s.f_frsize
    except OSError:
        return None
