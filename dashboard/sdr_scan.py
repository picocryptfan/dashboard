#!/usr/bin/env python3
"""SDR scanner and IQ-file demodulator (runs as the "sdr-job" user unit, started by the SDR page).

  sdr_scan.py scan CONFIG.json          scan memories / a band range (SoapySDR: RTL-SDR or HackRF)
  sdr_scan.py replay FILE [--offset HZ] [--mode fm] [--route speaker]   demodulate a recorded IQ file

Scanning: channels are grouped into blocks that fit inside one tuning of the SDR; each block is tuned once,
~20 ms of IQ is captured and every channel's strength is measured from one FFT (dB above the noise floor),
so a 4 MHz band range is only 2-3 tunings. When a channel is above squelch it is demodulated and played
until it has been quiet for the hang time (or the dwell limit is reached). A priority channel is checked
every N seconds, even while another channel is playing. Live settings (squelch, hang, dwell, lockouts,
record, skip/hold commands) come from $XDG_RUNTIME_DIR/sdr-scan-ctl.json; status goes to sdr-scan.json and
every hit is appended to ~/.local/share/gridsquare/scan_hits.jsonl.
Receive only: nothing here can transmit.
"""
import argparse
import json
import os
import re
import signal as sig
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np  # noqa: E402

import sdr_dsp  # noqa: E402
import sdr_rewind  # noqa: E402

RUN = sdr_dsp.RUN
SCAN_CTL = f"{RUN}/sdr-scan-ctl.json"
SCAN_STATUS = f"{RUN}/sdr-scan.json"
HITS = os.path.expanduser("~/.local/share/gridsquare/scan_hits.jsonl")
REC_DIR = os.path.expanduser("~/Recordings/SDR")
RATES = {"rtlsdr": 1_920_000, "hackrf": 2_400_000, "malachite": 192_000}   # samples/s: multiples of 48 kHz and 240 kHz: click-free demod
AUDIO_RATE = 24000
DC_GUARD = 5_000           # prefer channels at least this far from the tuned centre (RTL DC spike)
SCAN_DEFAULTS = {"squelch_db": 10.0, "hang_s": 2.0, "dwell_s": 15.0, "prio_every_s": 2.0, "record": False,
                 "lockouts": [], "cmd": None, "cmd_id": 0}


# ---------------------------------------------------------------------------- audio out
def audio_cmds(route, rate):
    spk = ["aplay", "-q", "-t", "raw", "-f", "S16_LE", "-c", "1", "-r", str(rate)]
    app = ["pw-cat", "--playback", "--raw", "--target", "sdr_audio", "--rate", str(rate), "--channels", "1",
           "--format", "s16", "-"]
    return {"apps": [app], "both": [spk, app]}.get(route, [spk])


class AudioOut:
    """The loudspeaker, and on the way there the rewind."""

    def __init__(self, route="speaker", rate=AUDIO_RATE):
        self.procs = []
        for c in audio_cmds(route, rate):
            try:
                self.procs.append(subprocess.Popen(c, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL))
            except OSError:
                pass
        self.player = sdr_rewind.Player(rate, self.play)

    def write(self, pcm16, label=""):
        self.player.put(pcm16, label)

    def play(self, pcm16):
        b = pcm16.tobytes()
        for p in list(self.procs):
            try:
                p.stdin.write(b)
                p.stdin.flush()
            except (BrokenPipeError, OSError):
                self.procs.remove(p)

    def close(self):
        self.player.close()
        for p in self.procs:
            try:
                p.stdin.close()
                p.terminate()
            except OSError:
                pass


# ---------------------------------------------------------------------------- IQ sources
def why_not(driver, e, modules=None):
    """What to say when a receiver can't be opened. Without its driver SoapySDR says the same as for one that isn't plugged in."""
    get = "Look under Library, Add, Programs"
    if isinstance(e, ImportError):
        return f"can't scan: SoapySDR isn't installed. {get}"
    if "no match" not in str(e):
        return f"busy or failed ({e})"
    if driver in ("rtlsdr", "hackrf"):
        if modules is None:
            import SoapySDR
            modules = SoapySDR.listModules()
        if not any(driver in os.path.basename(m).lower() for m in modules):
            return f"can't scan: SoapySDR's driver for it isn't installed. {get}"
    return "not found — is it plugged in?"


class SoapySource:
    def __init__(self, driver, rate=None, gain=None):
        import SoapySDR
        from SoapySDR import SOAPY_SDR_CF32, SOAPY_SDR_RX
        self.RX = SOAPY_SDR_RX
        self.rate = float(rate or RATES.get(driver, 1_920_000))
        self.dev = SoapySDR.Device({"driver": driver})
        self.dev.setSampleRate(SOAPY_SDR_RX, 0, self.rate)
        if driver == "hackrf":
            for name, v in (("LNA", 32), ("VGA", 30), ("AMP", 0)):
                try:
                    self.dev.setGain(SOAPY_SDR_RX, 0, name, v)
                except Exception:
                    pass
        else:
            try:
                self.dev.setGainMode(SOAPY_SDR_RX, 0, False)
                self.dev.setGain(SOAPY_SDR_RX, 0, float(gain if gain is not None else 40))
            except Exception:
                pass
        try:
            self.st = self.dev.setupStream(SOAPY_SDR_RX, SOAPY_SDR_CF32, [0], {"bufflen": "32768", "buffers": "8"})
        except Exception:
            self.st = self.dev.setupStream(SOAPY_SDR_RX, SOAPY_SDR_CF32)
        self.dev.activateStream(self.st)
        self.buf = np.empty(65536, np.complex64)
        self.center = None

    def clock(self):
        return time.time()

    def tune(self, hz):
        if hz != self.center:
            self.dev.setFrequency(self.RX, 0, float(hz))
            self.center = hz
            for _ in range(64):                   # drop what was received before the change...
                if self.dev.readStream(self.st, [self.buf], len(self.buf), timeoutUs=0).ret <= 0:
                    break
            self.read(int(self.rate * 0.012))     # ...and while the tuner settles

    def read(self, n):
        out, got, errs = [], 0, 0
        while got < n:
            sr = self.dev.readStream(self.st, [self.buf], min(len(self.buf), n - got), timeoutUs=300000)
            if sr.ret > 0:
                out.append(self.buf[:sr.ret].copy())
                got += sr.ret
            else:
                errs += 1
                if errs > 20:
                    raise IOError(f"SDR stopped delivering samples (error {sr.ret})")
        return np.concatenate(out) if out else np.zeros(0, np.complex64)

    def close(self):
        try:
            self.dev.deactivateStream(self.st)
            self.dev.closeStream(self.st)
        except Exception:
            pass


IQ_FORMAT = {"rtlsdr": "cu8", "hackrf": "cs8", "malachite": "cs16"}
IQ_NAME = re.compile(r"_(?P<mhz>\d+(?:\.\d+)?)MHz_(?P<sps>\d+)sps", re.I)


def iq_meta(path):
    """(centre Hz, sample rate, format) from an IQ file name like IQ_20261224-101500_146.520000MHz_1920000sps.cu8"""
    m = IQ_NAME.search(os.path.basename(path))
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    fmt = ext if ext in ("cu8", "cs8", "cf32", "cs16") else "cu8"
    if not m:
        return None, None, fmt
    return float(m["mhz"]) * 1e6, float(m["sps"]), fmt


def iq_seconds(path):
    c, rate, fmt = iq_meta(path)
    if not rate:
        return None
    bps = {"cu8": 2, "cs8": 2, "cs16": 4, "cf32": 8}[fmt]
    return os.path.getsize(path) / bps / rate


class FileSource:
    """Replays an IQ file at real time (realtime=False: as fast as possible, for tests)."""

    def __init__(self, path, rate, center=0, fmt="cu8", realtime=True):
        self.f = open(path, "rb")
        self.rate, self.center, self.fmt, self.realtime = float(rate), center, fmt, realtime
        self.t0 = time.time()
        self.n = 0

    def clock(self):
        return self.n / self.rate

    def tune(self, hz):
        pass

    def read(self, n):
        bps = {"cu8": 2, "cs8": 2, "cs16": 4, "cf32": 8}[self.fmt]
        raw = self.f.read(n * bps)
        if len(raw) < bps:
            return np.zeros(0, np.complex64)
        raw = raw[:len(raw) - len(raw) % bps]
        if self.fmt == "cu8":
            v = (np.frombuffer(raw, np.uint8).astype(np.float32) - 127.4) / 128
        elif self.fmt == "cs8":
            v = np.frombuffer(raw, np.int8).astype(np.float32) / 128
        elif self.fmt == "cs16":
            v = np.frombuffer(raw, "<i2").astype(np.float32) / 32768
        else:
            v = np.frombuffer(raw, "<f4")
        iq = (v[0::2] + 1j * v[1::2]).astype(np.complex64)
        self.n += len(iq)
        if self.realtime:
            ahead = self.n / self.rate - (time.time() - self.t0)
            if ahead > 0.05:
                time.sleep(ahead - 0.03)
        return iq

    def close(self):
        self.f.close()


# ---------------------------------------------------------------------------- planning
def plan_blocks(channels, rate, guard=DC_GUARD):
    """Group channels into tunings: [(centre_hz, [channel, ...]), ...]. Each channel stays inside ±0.4·rate
    of the centre (filter roll-off) and at least `guard` away from it (DC spike)."""
    half = 0.4 * rate
    chans = sorted(channels, key=lambda c: c["hz"])
    blocks, i = [], 0
    while i < len(chans):
        j = i
        while j + 1 < len(chans) and chans[j + 1]["hz"] - chans[i]["hz"] <= 2 * half - 2 * guard:
            j += 1
        grp = chans[i:j + 1]
        lo, hi = grp[0]["hz"], grp[-1]["hz"]
        if j == i:                      # single channel: offset tune, well clear of DC
            c = lo - min(100_000, half / 2)
        else:                           # else centre between channels if possible (DC bins are ignored anyway)
            c = _centre(lo, hi, [g["hz"] for g in grp], half, guard)
            if c is None:
                c = (lo + hi) / 2
        blocks.append((int(c), grp))
        i = j + 1
    return blocks


def _centre(lo, hi, fs, half, guard):
    mid = (lo + hi) / 2
    for k in range(0, 40):
        for c in (mid + k * guard * 0.75, mid - k * guard * 0.75):
            if all(guard <= abs(f - c) <= half for f in fs):
                return c
    return None


# ---------------------------------------------------------------------------- scanner
class Scanner:
    def __init__(self, src, channels, cfg, audio=None, status_path=SCAN_STATUS, hits_path=HITS,
                 ctl_path=SCAN_CTL, audio_ctl=sdr_dsp.AUDIO_CTL, rec_dir=REC_DIR):
        self.src = src
        self.all = [self.channel(c) for c in channels]
        self.cfg = dict(SCAN_DEFAULTS)
        self.cfg.update({k: v for k, v in cfg.items() if k in SCAN_DEFAULTS})
        self.prio = cfg.get("prio")          # channel dict or None
        self.label = cfg.get("label", "")
        self.audio = audio
        self.status_path, self.hits_path, self.rec_dir = status_path, hits_path, rec_dir
        self.ctl = sdr_dsp.CtlFile(ctl_path, {})
        self.actl = sdr_dsp.CtlFile(audio_ctl, sdr_dsp.FILTER_DEFAULTS)
        self.actl.poll()
        self.ignore = {}                     # hz -> clock until which it is ignored (skip / dwell)
        self.hits = []
        self.last_cmd = None
        self.hold = False
        self.block_i = 0
        self.last_prio = -1e9
        self.sweep_t0 = self.src.clock()
        self.sweep_s = 0.0
        self.state = "scanning"
        self.cur = None
        self.cur_snr = None
        self.last_status = 0
        self.replan()

    @staticmethod
    def channel(c):
        mode = c.get("mode") or "fm"
        return dict(c, mode=mode, bw=c.get("bw") or sdr_dsp.DEFAULT_BW[mode])

    # -- settings
    def locked(self, hz):
        return any(abs(hz - x) <= 500 for x in self.cfg["lockouts"])

    def replan(self):
        live = [c for c in self.all if not c.get("skip") and not self.locked(c["hz"])]
        self.blocks = plan_blocks(live, self.src.rate)
        self.block_i = self.block_i % len(self.blocks) if self.blocks else 0
        self.prio_block = None
        if self.prio:
            self.prio_block = plan_blocks([self.channel(self.prio)], self.src.rate)[0]

    def poll_ctl(self):
        if self.ctl.poll():
            old_lock = list(self.cfg["lockouts"])
            self.cfg.update({k: v for k, v in self.ctl.data.items() if k in SCAN_DEFAULTS})
            if self.cfg["lockouts"] != old_lock:
                self.replan()
            cid = self.ctl.data.get("cmd_id")
            if cid and cid != self.last_cmd:
                self.last_cmd = cid
                return self.ctl.data.get("cmd")
        return None

    # -- measurement
    def measure(self, centre, chans, secs=0.02):
        self.src.tune(centre)
        iq = self.src.read(int(self.src.rate * secs))
        nfft = 1 << int(np.ceil(np.log2(self.src.rate / 1500)))
        psd = sdr_dsp.psd_db(iq, nfft)
        return self.snrs(psd, centre, chans)

    def snrs(self, psd, centre, chans):
        # a sideband lies beside its frequency, not around it
        side = {"usb": 1500, "lsb": -1500}
        return sdr_dsp.channel_snr(psd, self.src.rate, [c["hz"] - centre + side.get(c["mode"], 0) for c in chans],
                                   [c["bw"] for c in chans])[0]

    def active(self, chans, snrs):
        now = self.src.clock()
        best = None
        for c, s in zip(chans, snrs):
            if s >= self.cfg["squelch_db"] and self.ignore.get(c["hz"], 0) <= now and not self.locked(c["hz"]):
                if best is None or s > best[1]:
                    best = (c, s)
        return best

    # -- main loop pieces
    def step(self):
        """One scan step (one tuning). Returns a finished hit dict, or None."""
        cmd = self.poll_ctl()
        if cmd == "hold":
            self.hold = not self.hold
        now = self.src.clock()
        if self.prio_block and now - self.last_prio >= self.cfg["prio_every_s"]:
            self.last_prio = now
            c, grp = self.prio_block
            snrs = self.measure(c, grp)
            a = self.active(grp, snrs)
            if a:
                return self.receive(c, a[0], a[1], prio=True)
        if not self.blocks:
            self.state = "idle"
            self.write_status("Nothing to scan (all channels locked out?)")
            if not isinstance(self.src, FileSource):
                time.sleep(0.2)
            return None
        if self.block_i >= len(self.blocks):
            self.block_i = 0
        if self.block_i == 0:
            self.sweep_s = now - self.sweep_t0
            self.sweep_t0 = now
        c, grp = self.blocks[self.block_i]
        self.block_i += 1
        snrs = self.measure(c, grp)
        a = self.active(grp, snrs)
        self.state = "scanning"
        self.cur = None
        self.write_status()
        if a:
            return self.receive(c, a[0], a[1])
        return None

    def receive(self, centre, ch, snr0, prio=False):
        rate = self.src.rate
        dem = sdr_dsp.Demod(rate, ch["hz"] - centre, ch["mode"], ch["bw"], AUDIO_RATE)
        chain = sdr_dsp.AudioChain(AUDIO_RATE, self.actl.data, sdr_dsp.NOISE)
        nfft = 1 << int(np.ceil(np.log2(rate / 1500)))
        t0 = last_loud = self.src.clock()
        peak = snr0
        self.state, self.cur, self.cur_snr = "receiving", ch, snr0
        wav, saved = None, []
        if self.cfg["record"]:
            wav = self._open_wav(ch)
        prio_grp_same = (self.prio_block and not prio and self.prio_block[0] == centre)
        ended = "quiet"
        self.src.tune(centre)
        while True:
            iq = self.src.read(int(rate * 0.025))
            if not len(iq):
                ended = "end of data"
                break
            now = self.src.clock()
            psd = sdr_dsp.psd_db(iq[:nfft * 6], nfft)
            snr, = self.snrs(psd, centre, [ch])
            self.cur_snr = snr
            peak = max(peak, snr)
            if snr >= self.cfg["squelch_db"] - 2:      # 2 dB hysteresis
                last_loud = now
            audio = chain.process(dem.process(iq))
            pcm = sdr_dsp.to_pcm16(audio)
            if self.audio:
                self.audio.write(pcm, ch.get("name") or f"{ch['hz'] / 1e6:.4f} MHz")
            if wav:
                wav.write(pcm)
            # live settings / commands
            cmd = self.poll_ctl()
            if self.actl.poll():
                chain.configure(self.actl.data)
            if cmd == "skip":
                self.ignore[ch["hz"]] = now + 30
                ended = "skipped"
                break
            if cmd == "hold":
                self.hold = not self.hold
            if self.locked(ch["hz"]):
                ended = "locked out"
                break
            if self.cfg["record"] and not wav:
                wav = self._open_wav(ch)
            elif not self.cfg["record"] and wav:
                saved.append(self._close_wav(wav))
                wav = None
            if self.hold:
                self.write_status()
                continue
            if now - last_loud > self.cfg["hang_s"]:
                break
            if self.cfg["dwell_s"] and now - t0 > self.cfg["dwell_s"] and not prio:
                self.ignore[ch["hz"]] = now + max(10, self.cfg["dwell_s"])
                ended = "dwell limit"
                break
            # priority channel
            if self.prio_block and not prio and now - self.last_prio >= self.cfg["prio_every_s"]:
                self.last_prio = now
                pc, pgrp = self.prio_block
                if prio_grp_same:
                    psnr = self.snrs(psd, centre, pgrp)
                else:
                    psnr = self.measure(pc, pgrp, 0.015)
                    self.src.tune(centre)
                if self.active(pgrp, psnr):
                    ended = "priority"
                    break
            self.write_status()
        dur = max(0.0, last_loud - t0) if ended == "quiet" else self.src.clock() - t0
        if wav:
            saved.append(self._close_wav(wav))
        saved = [p for p in saved if p]
        hit = {"t": round(time.time() - dur, 1), "hz": ch["hz"], "name": ch.get("name", ""), "mode": ch["mode"],
               "snr": round(peak, 1), "dur": round(dur, 1), "wav": saved[-1] if saved else None,
               "prio": prio, "end": ended}
        self.hits.append(hit)
        self._log(hit)
        self.state, self.cur = "scanning", None
        if ended == "priority":
            pc, pgrp = self.prio_block
            self.last_prio = self.src.clock()
            return [hit, self.receive(pc, pgrp[0], self.cfg["squelch_db"], prio=True)][0]
        return hit

    def _open_wav(self, ch):
        return sdr_dsp.WavWriter(os.path.join(self.rec_dir, audio_name(ch["hz"], ch["mode"], ch.get("name"))),
                                 AUDIO_RATE)

    @staticmethod
    def _close_wav(wav):
        wav.close()
        if wav.n:
            return wav.path
        try:
            os.remove(wav.path)     # our own empty file
        except OSError:
            pass
        return None

    def _log(self, hit):
        if not self.hits_path:
            return
        try:
            os.makedirs(os.path.dirname(self.hits_path), exist_ok=True)
            with open(self.hits_path, "a") as f:
                f.write(json.dumps(hit) + "\n")
        except OSError:
            pass

    def write_status(self, msg=""):
        now = time.time()
        if not self.status_path or now - self.last_status < 0.25:
            return
        self.last_status = now
        cur = self.cur or {}
        sdr_dsp.write_json(self.status_path, {
            "ts": now, "pid": os.getpid(), "state": self.state, "hz": cur.get("hz"), "name": cur.get("name", ""),
            "mode": cur.get("mode"), "snr": None if self.cur_snr is None else round(float(self.cur_snr), 1),
            "hold": self.hold, "sweep_s": round(self.sweep_s, 2), "blocks": len(self.blocks),
            "channels": sum(len(g) for _, g in self.blocks), "label": self.label, "msg": msg})


def audio_name(hz, mode, name=None):
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", (name or "").strip())[:28].strip("-")
    return (time.strftime("%Y%m%d-%H%M%S") + f"_{hz / 1e6:.6f}MHz_{mode.upper()}" +
            (f"_{safe}" if safe else "") + ".wav")


def iq_name(centre, rate, dev, target=None):
    """IQ_20261224-101500_146.770000MHz_1920000sps_tgt146.520000.cu8 (centre, rate, the listened frequency)"""
    tgt = f"_tgt{target / 1e6:.6f}" if target else ""
    return (time.strftime("IQ_%Y%m%d-%H%M%S") + f"_{centre / 1e6:.6f}MHz_{int(rate)}sps{tgt}."
            + IQ_FORMAT[dev])


def iq_target(path):
    m = re.search(r"_tgt(\d+(?:\.\d+)?)", os.path.basename(path))
    return float(m[1]) * 1e6 if m else None


# ---------------------------------------------------------------------------- CLI
def cmd_scan(cfg_path):
    with open(cfg_path) as f:
        cfg = json.load(f)
    try:
        if cfg.get("driver") == "malachite":
            import malachite
            src = malachite.Source(malachite.mirrored())
        else:
            src = SoapySource(cfg.get("driver", "rtlsdr"), gain=cfg.get("gain"))
    except Exception as e:
        name = {"hackrf": "HackRF", "rtlsdr": "RTL-SDR", "malachite": "Malachite"}.get(cfg.get("driver"), "SDR")
        why = why_not(cfg.get("driver", "rtlsdr"), e)
        sdr_dsp.write_json(SCAN_STATUS, {"ts": time.time(), "state": "error", "msg": f"{name} {why}"})
        print("sdr_scan: can't open SDR:", e, file=sys.stderr)
        return 2
    audio = AudioOut(cfg.get("route", "speaker"))
    end = {"state": "stopped", "msg": ""}
    try:
        sc = Scanner(src, cfg["channels"], cfg, audio)
        while True:
            sc.step()
    except Exception as e:
        end = {"state": "error", "msg": str(e) or type(e).__name__}
        raise                       # with the details, into the journal
    finally:
        audio.close()
        src.close()
        sdr_dsp.write_json(SCAN_STATUS, {"ts": time.time(), **end})


def cmd_replay(path, offset, mode, route, bw=None):
    centre, rate, fmt = iq_meta(path)
    if not rate:
        print("replay: can't tell the sample rate from the file name", file=sys.stderr)
        return 2
    out_rate = 48000 if mode == "wbfm" else AUDIO_RATE
    src = FileSource(path, rate, centre or 0, fmt)
    dem = sdr_dsp.Demod(rate, offset, mode, bw, out_rate)
    actl = sdr_dsp.CtlFile(sdr_dsp.AUDIO_CTL, sdr_dsp.FILTER_DEFAULTS)
    actl.poll()
    chain = sdr_dsp.AudioChain(out_rate, actl.data, sdr_dsp.NOISE)
    audio = AudioOut(route, out_rate)
    try:
        while True:
            iq = src.read(int(rate * 0.05))
            if not len(iq):
                break
            if actl.poll():
                chain.configure(actl.data)
            audio.write(sdr_dsp.to_pcm16(chain.process(dem.process(iq))))
    finally:
        audio.close()
        src.close()
    return 0


def main():
    sig.signal(sig.SIGTERM, lambda *_: sys.exit(0))
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("config")
    r = sub.add_parser("replay")
    r.add_argument("file")
    r.add_argument("--offset", type=float, default=0)
    r.add_argument("--mode", default="fm")
    r.add_argument("--bw", type=float, default=None)
    r.add_argument("--route", default="speaker")
    a = ap.parse_args()
    if a.cmd == "scan":
        return cmd_scan(a.config)
    return cmd_replay(a.file, a.offset, a.mode, a.route, a.bw)


if __name__ == "__main__":
    sys.exit(main() or 0)
