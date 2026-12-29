"""Backups: made, checked, damaged ones refused, and put back. In made-up home folders."""
import shutil
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import backup           # noqa: E402

OURS = backup.OURS


def home(tmp, name, waypoints=3):
    h = f"{tmp}/{name}"
    for d in (OURS, ".config", "Tracks/2026", "Documents/Logs"):
        os.makedirs(f"{h}/{d}")
    json.dump([{"name": f"w{i}"} for i in range(waypoints)], open(f"{h}/{OURS}/waypoints.json", "w"))
    json.dump([{"id": "m1"}], open(f"{h}/{OURS}/hazards.json", "w"))
    json.dump({"callsign": name}, open(f"{h}/.config/truck-dashboard.json", "w"))
    open(f"{h}/Tracks/2026/walk é.gpx", "w").write(f"<gpx>{name}</gpx>")
    open(f"{h}/Tracks/secret.key", "w").write("no")
    open(f"{h}/{OURS}/path.db", "w").write("where I was")
    db = sqlite3.connect(f"{h}/{OURS}/logbook.db")
    db.execute("CREATE TABLE qso (call TEXT)")
    db.executemany("INSERT INTO qso VALUES (?)", [("VE3AAA",)] * 5)
    db.commit()
    return h, db


def trouble(f, *a, **k):
    try:
        f(*a, **k)
    except backup.Trouble as e:
        return str(e)
    raise AssertionError("no trouble")


def test_there_and_back(tmp):
    a, db = home(tmp, "a")
    db.execute("INSERT INTO qso VALUES ('VE3ZZZ')")         # not finished being written: not in it
    p = backup.make(f"{tmp}/stick/{backup.FOLDER}", a)
    db.commit()
    names = set(zipfile.ZipFile(p).namelist())
    assert {f"{OURS}/waypoints.json", f"{OURS}/logbook.db", "Tracks/2026/walk é.gpx", "contents.json", "README.txt"} <= names
    assert not any("path.db" in n or "secret" in n for n in names), names
    assert os.listdir(f"{tmp}/stick/{backup.FOLDER}") == [os.path.basename(p)]
    got = backup.found(f"{tmp}/stick/{backup.FOLDER}")
    assert got[0]["holds"] == {"waypoints": 3, "marks": 1, "areas": 0, "contacts": 5}, got
    b, _db = home(tmp, "b", 1)
    open(f"{b}/Tracks/own.gpx", "w").write("stays")
    assert backup.restore(p, b) == 5
    assert len(json.load(open(f"{b}/{OURS}/waypoints.json"))) == 3 and open(f"{b}/Tracks/own.gpx").read() == "stays"
    assert sqlite3.connect(f"{b}/{OURS}/logbook.db").execute("SELECT count(*) FROM qso").fetchone()[0] == 5
    assert os.stat(f"{b}/.config/truck-dashboard.json").st_mode & 0o77 == 0
    assert open(f"{b}/{OURS}/path.db").read() == "where I was"
    before = backup.found(f"{b}/{OURS}/before-restore")
    assert before[0]["holds"]["waypoints"] == 1             # and back once more
    backup.restore(before[0]["path"], b, f"{tmp}/k")
    assert len(json.load(open(f"{b}/{OURS}/waypoints.json"))) == 1
    assert not [f for _d, _s, fs in os.walk(b) for f in fs if f.endswith((".restored", ".part"))]


def test_one_logbook(tmp):
    """Ids, corrections, earlier versions and deletions come along; what was logged after the backup stays; nothing twice."""
    import logbook
    db = f"{OURS}/logbook.db"

    def calls(h):
        b = logbook.Logbook(path=f"{h}/{db}")
        rows = {r["call"]: r for r in b.recent()}
        past = [(r["call"], r["past"]) for r in b.past()]
        assert len(b.recent()) == len(rows), "a contact is there twice"
        b.db.close()
        return rows, past
    for name in "xy":
        os.makedirs(f"{tmp}/{name}/{OURS}")
    x = logbook.Logbook(path=f"{tmp}/x/{db}")
    for n, call in enumerate(("VE3AAA", "VE3BBB", "VE3CCC", "VE3DDD")):
        x.add(ts=1_798_000_000 + n * 1000, call=call, band="20m", mode="SSB", source="by hand", my_lat=43.7, my_lon=-79.4)
    of = {r["call"]: r["id"] for r in x.recent()}
    x.correct(of["VE3BBB"], name="Sampel")
    x.correct(of["VE3BBB"], name="Sample")
    x.delete(of["VE3DDD"])
    ids = {r["call"]: r["uuid"] for r in x._rows()}
    p = backup.make(f"{tmp}/x-stick", f"{tmp}/x")
    assert backup.found(f"{tmp}/x-stick")[0]["holds"]["contacts"] == 3
    assert backup.restore(p, f"{tmp}/y") >= 1                       # a new device: the log as it was
    rows, past = calls(f"{tmp}/y")
    assert set(rows) == {"VE3AAA", "VE3BBB", "VE3CCC"} and all(rows[c]["uuid"] == ids[c] for c in rows) and rows["VE3BBB"]["name"] == "Sample", rows
    assert rows["VE3AAA"]["source"] == "by hand" and ("VE3DDD", "Deleted") in past and ("VE3BBB", "Earlier") in past, past
    x.add(ts=1_798_100_000, call="VE3EEE", band="40m", mode="CW", source="WSJT-X", my_lat=43.6, my_lon=-79.3)       # afterwards, on the old one
    x.delete(of["VE3AAA"])
    x.correct(of["VE3CCC"], name="Later")
    backup.restore(p, f"{tmp}/x")                                   # while the log is still open
    x.db.close()
    rows, past = calls(f"{tmp}/x")
    assert set(rows) == {"VE3AAA", "VE3BBB", "VE3CCC", "VE3EEE"}, set(rows)
    assert rows["VE3CCC"]["name"] == "Later" and rows["VE3EEE"]["source"] == "WSJT-X" and rows["VE3EEE"]["my_lat"] == 43.6 and ("VE3DDD", "Deleted") in past
    assert backup.found(f"{tmp}/x/{OURS}/before-restore")[0]["holds"]["contacts"] == 3
    backup.restore(p, f"{tmp}/x")
    assert set(calls(f"{tmp}/x")[0]) == set(rows)
    open(f"{tmp}/y/{db}", "wb").write(b"not a database" * 100)      # a broken one here: the one out of the backup is taken
    assert "failed" in trouble(backup.make, f"{tmp}/broken-stick", f"{tmp}/y")          # a backup of a broken log says so
    backup.restore(p, f"{tmp}/y")
    assert len(calls(f"{tmp}/y")[0]) == 3


def test_damaged_and_foreign(tmp):
    c, _db = home(tmp, "c")
    p = backup.make(f"{tmp}/c-stick", c)
    raw = bytearray(open(p, "rb").read())
    for at in (len(raw) // 3, len(raw) // 2, len(raw) - 40):
        bad = bytearray(raw)
        bad[at:at + 8] = b"\0\1\2\3\4\5\6\7"
        open(f"{tmp}/bad.zip", "wb").write(bad)
        try:
            backup.check(f"{tmp}/bad.zip")          # a changed byte in the README or the zip's own notes does no harm
        except backup.Trouble:
            pass
    open(f"{tmp}/bad.zip", "wb").write(raw[:len(raw) // 2])
    assert "damaged" in trouble(backup.restore, f"{tmp}/bad.zip", c)
    with zipfile.ZipFile(f"{tmp}/evil.zip", "w") as z:      # one that wants to write elsewhere
        sums = {}
        for n in ("../../evil", ".bashrc", "Tracks/../.bashrc.gpx", f"{OURS}/gridsquare.py", "/etc/x.gpx"):
            z.writestr(n, "boo")
            sums[n] = backup.hashlib.sha256(b"boo").hexdigest()
        z.writestr("contents.json", json.dumps({"made": "2026", "holds": {}, "sha256": sums}))
    assert "nothing to put back" in trouble(backup.restore, f"{tmp}/evil.zip", c)
    assert not os.path.exists(f"{c}/.bashrc") and not os.path.exists(f"{tmp}/evil")
    json.dump({}, open(f"{tmp}/x.json", "w"))
    assert backup.found(tmp) and "damaged" in trouble(backup.check, f"{tmp}/x.json")


def test_full_or_locked(tmp):
    d, _db = home(tmp, "d")
    os.makedirs(f"{tmp}/ro")
    os.chmod(f"{tmp}/ro", 0o500)
    assert "can't be written" in trouble(backup.make, f"{tmp}/ro", d)
    old = backup.os.fsync
    backup.os.fsync = lambda fd: (_ for _ in ()).throw(OSError(28, "No space left on device"))
    try:
        assert trouble(backup.make, f"{tmp}/full", d) == "The stick is full" and not os.listdir(f"{tmp}/full")
    finally:
        backup.os.fsync = old


def test_the_program_is_in_it(tmp):
    if not shutil.which("git"):
        print("not tried: git isn't installed")
        return
    e, _db = home(tmp, "e")
    subprocess.run(f"git init -q {e}/truck-tablet && cd {e}/truck-tablet && echo 1 > a && git add a && "
                   "git -c user.name=x -c user.email=x@x commit -q -m x", shell=True, check=True)
    p = backup.make(f"{tmp}/e-stick", e)
    zipfile.ZipFile(p).extract("truck-tablet.bundle", f"{tmp}/new")
    subprocess.run(["git", "clone", "-q", f"{tmp}/new/truck-tablet.bundle", f"{tmp}/new/t"], check=True, capture_output=True)
    assert open(f"{tmp}/new/t/a").read() == "1\n"


def test_sticks():
    for s in backup.sticks():
        assert s["at"] is None or not s["at"].startswith(("/boot", "/var"))
    assert not any(s["dev"].startswith("/dev/sda") for s in backup.sticks())


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            with tempfile.TemporaryDirectory() as t:
                f(t) if f.__code__.co_argcount else f()
    print("backup tests: all passed")
