"""Helper process for the street map: reads lines 'z x y dark outdoors scale', draws each tile into the disk cache."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    os.nice(5)              # the map UI stays responsive
except OSError:
    pass
import vector  # noqa: E402

r = vector.VectorRenderer()
for line in sys.stdin:
    try:
        z, x, y, dark, outdoors, scale = line.split()
        z, x, y, look = int(z), int(x), int(y), (dark == "1", int(outdoors), float(scale))
        if not os.path.exists(r.disk_path(z, x, y, look)):
            r.to_disk(z, x, y, look, r._render(z, x, y, look))
    except Exception:
        pass
    print("ok", flush=True)
