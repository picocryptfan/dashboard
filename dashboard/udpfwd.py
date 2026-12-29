"""Forward a decoder's text/JSON lines to the dashboard (UDP 127.0.0.1:1434) tagged with a source name.

usage: some_decoder | python3 udpfwd.py TAG [FREQ_MHZ]
JSON lines pass through with "_src" added; other non-empty lines become {"_src": TAG, "text": line}.
"""
import json
import re
import socket
import sys

tag = sys.argv[1] if len(sys.argv) > 1 else "decoder"
freq = float(sys.argv[2]) if len(sys.argv) > 2 else None
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
ansi = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
for line in sys.stdin:
    line = ansi.sub("", line).strip()
    if not line:
        continue
    try:
        m = json.loads(line)
        if not isinstance(m, dict):
            raise ValueError
    except ValueError:
        m = {"text": line[:400]}
    m["_src"] = tag
    if freq:
        m.setdefault("_freq", freq)
    try:
        s.sendto(json.dumps(m).encode()[:60000], ("127.0.0.1", 1434))
    except OSError:
        pass
