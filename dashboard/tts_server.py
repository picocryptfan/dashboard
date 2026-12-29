"""Tiny offline speech server: reads one sentence per line on stdin, speaks it with Piper.
Run with venv-tts/bin/python. Keeps the voice model loaded so each phrase starts quickly."""
import os
import signal
import sys
import tempfile
import wave

import voiceout
from piper import PiperVoice

HERE = os.path.dirname(os.path.abspath(__file__))
voice = PiperVoice.load(os.path.join(HERE, "voices", "en_US-libritts_r-medium.onnx"))
tmp = os.path.join(tempfile.gettempdir(), f"td-voice-{os.getuid()}.wav")
spoke = False


def leave(*_):
    """Never leave a headset in a call."""
    if spoke:
        voiceout.end_call()
    os._exit(0)


signal.signal(signal.SIGTERM, leave)
print("ready", flush=True)
for line in sys.stdin:
    text = line.strip()
    if not text:
        continue

    def make(path, text=text):
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(voice.config.sample_rate)
            w.writeframes(voiceout.speech(voice, text))
    try:
        spoke = True
        voiceout.say(make, tmp)
        result = "done"
    except Exception as e:  # keep serving
        result = f"error {e}".replace("\n", " ")
    print(result, flush=True)      # exactly one line per phrase: the dashboard waits for it
leave()
