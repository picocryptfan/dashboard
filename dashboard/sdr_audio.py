#!/usr/bin/env python3
"""Audio filter pipe for SDR listening:  rx_fm ... | sdr_audio.py --rate R | aplay ...

Reads signed 16-bit mono at R Hz on stdin, applies the noise filters from $XDG_RUNTIME_DIR/sdr-audio.json
(re-read whenever the file changes, so the dashboard sliders act live), writes the result to stdout and,
when "record" names a path, also to that WAV file. Any DSP error falls back to passing audio through.
On its way out the sound goes through the rewind (sdr_rewind.py), so that the last minutes can be heard again.
"""
import argparse
import os
import select
import signal as sig
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np  # noqa: E402

import sdr_dsp  # noqa: E402
import sdr_rewind  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rate", type=int, default=24000)
    ap.add_argument("--ctl", default=sdr_dsp.AUDIO_CTL)
    ap.add_argument("--status", default=sdr_dsp.AUDIO_STATUS)
    ap.add_argument("--rewind", default=sdr_rewind.CTL)
    a = ap.parse_args()
    sig.signal(sig.SIGTERM, lambda *_: sys.exit(0))
    sig.signal(sig.SIGPIPE, sig.SIG_IGN)            # the loudspeaker may stop first: what was heard is still kept then
    ctl = sdr_dsp.CtlFile(a.ctl, sdr_dsp.FILTER_DEFAULTS)
    ctl.poll()
    chain = sdr_dsp.AudioChain(a.rate, ctl.data, sdr_dsp.NOISE)
    rec, rec_for = None, None           # the open recording, and the name that was asked for
    fd = sys.stdin.fileno()
    out = sys.stdout.buffer

    def play(pcm):
        out.write(pcm.tobytes())
        out.flush()
    folder = os.path.dirname(a.rewind)
    player = sdr_rewind.Player(a.rate, play, a.rewind, f"{folder}/{os.path.basename(sdr_rewind.STATUS)}", f"{folder}/{os.path.basename(sdr_rewind.KEPT)}")
    block = max(256, a.rate // 50) * 2          # ~20 ms of bytes
    pending = b""
    last_poll = last_status = heard = 0.0       # heard: when sound last came; none comes while the squelch is closed
    level = -99.0
    try:
        while True:
            r, _, _ = select.select([fd], [], [], 0.25)
            now = time.time()
            if now - last_poll > 0.25:
                last_poll = now
                if ctl.poll():
                    chain.configure(ctl.data)
                want = ctl.data.get("record")
                if want != rec_for:
                    if rec:
                        rec.close()
                    rec_for = want
                    try:
                        rec = sdr_dsp.WavWriter(want, a.rate) if want else None
                    except OSError as e:
                        print("sdr_audio: can't record:", e, file=sys.stderr)
                        rec = None
            if now - last_status > 0.25:
                last_status = now
                sdr_dsp.write_json(a.status, {"ts": now, "level_db": round(level, 1), "open": now - heard < 0.4,
                                              "rec": rec.path if rec and rec.f else None,
                                              "rec_s": round(rec.seconds, 1) if rec else 0,
                                              "notch_hz": chain.notch_found})
            if not r:
                continue
            data = os.read(fd, block)
            if not data:
                break
            heard = now
            data = pending + data
            cut = len(data) - len(data) % 2
            pending = data[cut:]
            x = np.frombuffer(data[:cut], dtype="<i2").astype(np.float32) / 32768
            try:
                y = chain.process(x)
            except Exception as e:  # never kill the audio because of a filter problem
                print("sdr_audio: filter error, passing through:", e, file=sys.stderr)
                chain = sdr_dsp.AudioChain(a.rate, {})
                y = x
            if len(y):
                level = float(20 * np.log10(np.sqrt(np.mean(y * y)) + 1e-9))
            pcm = sdr_dsp.to_pcm16(y)
            if rec:
                rec.write(pcm)
            player.put(pcm, ctl.data.get("label") or "")
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), out.fileno())
    finally:
        player.close()
        if rec:
            rec.close()


if __name__ == "__main__":
    main()
