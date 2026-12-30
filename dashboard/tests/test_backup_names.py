"""Backups made under the program's earlier name are still offered and put back from their own folder."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import backup  # noqa: E402
import page_system  # noqa: E402


class At:
    free = True

    def __init__(self, stick): self.at = stick["at"]
    def __enter__(self): return self.at
    def __exit__(self, *a): return False


class Page(page_system.__dict__[next(n for n, c in vars(page_system).items() if isinstance(c, type) and "on_restore" in vars(c))]):
    guiding = False

    def __init__(self): self.said, self.rows, self.nav = [], None, type("N", (), {"anchor": None, "save_trip": lambda s: None})()
    def show_backup(self, text=None, busy=False): self.said.append(text)
    def write_state(self): pass
    def in_background(self, work, done): self.got = work()
    def cx_unless_busy(self, do, _anyway): do()


with tempfile.TemporaryDirectory() as t:
    home = f"{t}/home"
    os.makedirs(f"{home}/{backup.OURS}")
    open(f"{home}/{backup.OURS}/waypoints.json", "w").write("[]")
    for d in backup.FOLDERS:
        backup.make(f"{t}/stick/{d}", home)
    assert backup.FOLDERS[0] == backup.FOLDER == "Dashboard backups" and backup.FOLDERS[1] == "Truck Dashboard backups"
    stick = {"name": "Stick", "dev": "x", "at": f"{t}/stick"}
    backup.sticks, backup.Mounted, backup.BEFORE = (lambda: [stick]), At, f"{t}/before"
    p = Page()
    p.on_restore()
    got = p.got
    assert {b["path"].split("/")[-2] for b in got} == set(backup.FOLDERS), got
    asked = []
    backup.restore = lambda path, keep=None: asked.append(path)
    for b in got:
        p.put_back(b)
    assert sorted(asked) == sorted(b["path"] for b in got) and all(os.path.exists(a) for a in asked), asked
print("backups under both names are found and put back")
