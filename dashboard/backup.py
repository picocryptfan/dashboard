"""One file with everything that is the user's own, on a USB stick or memory card, and back again.

In it: waypoints, areas, marked dangers, the log, saved frequencies and signals, tracks, settings, and the program itself.
Not in it: maps (they can be downloaded again), sound recordings, and where the tablet has been (path.db, trips).
No GTK in here. Everything takes a few seconds, so it is run in the background.
"""
import datetime
import glob
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import zipfile

HOME = os.path.expanduser("~")
OURS = ".local/share/gridsquare"
FOLDER = "Dashboard backups"
FOLDERS = (FOLDER, "Truck Dashboard backups")    # the second: its name until 28 December 2026
FILES = [f"{OURS}/{n}" for n in ("waypoints.json", "areas.json", "hazards.json", "trip.json", "freqbanks.json", "mesh-messages.json",
                                 "map-areas.json", "map-route.json", "scan_hits.jsonl", "logbook.db", "spots.db")]
FILES += [".config/gridsquare.json", ".config/truck-dashboard.json", ".config/truck-dashboard-regions.json"]
DIRS = {"Tracks": (".gpx",), ".config/truck-dashboard-signals": (".json", ".png", ".ogg"), "Documents/Logs": (".adi", ".adif", ".csv", ".txt")}     # folder -> kinds of files taken along
PRIVATE = {".config/truck-dashboard.json"}      # only the user may read it
BEFORE = f"{HOME}/{OURS}/before-restore"         # what a restore replaced
PROGRAM = "truck-tablet"                        # the program's own history (git)
MOST = 500 << 20                                # nothing in a backup is larger than this
SYSTEMS = ("vfat", "exfat", "ntfs", "ntfs3", "ext2", "ext3", "ext4", "btrfs", "xfs", "f2fs")
README = """Backup of the Dashboard.

To put it back: insert this stick and use System > Backup > Restore in the dashboard.
On a new tablet, first get the program out of the newest backup (it is an ordinary zip file):
    git clone truck-tablet.bundle truck-tablet
"""


class Trouble(Exception):
    """Something the user can do something about; the text is shown."""


# ------------------------------------------------------------------ sticks and cards
def sticks(also=()):
    """[{"dev", "name", "size", "at": where it is mounted or None}] of what can be taken out. also: other devices, for tests."""
    p = subprocess.run(["lsblk", "-J", "-b", "-o", "PATH,LABEL,SIZE,FSTYPE,MOUNTPOINTS,RM,HOTPLUG,TRAN,RO,MODEL"],
                       capture_output=True, text=True, timeout=15)
    out = []

    def look(d, loose, model):
        loose = loose or d.get("rm") or d.get("hotplug") or d.get("tran") == "usb" or d["path"] in also
        model = (d.get("model") or model or "").strip()
        at = [m for m in d.get("mountpoints") or [] if m]
        if (loose and d.get("fstype") in SYSTEMS and not d.get("ro") and int(d["size"]) > 40 << 20
                and not any(m == "/" or m.startswith(("/boot", "/home", "/var", "/usr", "/efi")) for m in at)):
            out.append({"dev": d["path"], "name": d.get("label") or model or "USB stick", "size": int(d["size"]), "at": at[0] if at else None})
        for c in d.get("children") or ():
            look(c, loose, model)
    for d in json.loads(p.stdout or "{}").get("blockdevices", ()):
        look(d, False, "")
    return out


class Mounted:
    """The stick's folder while it is in use. Taken off again if it wasn't mounted before, so it can be pulled out."""

    def __init__(self, stick):
        self.stick, self.ours = stick, False
        self.free = False               # it can be pulled out now

    def __enter__(self):
        if self.stick["at"]:
            return self.stick["at"]
        p = subprocess.run(["udisksctl", "mount", "--no-user-interaction", "-b", self.stick["dev"]], capture_output=True, text=True, timeout=60)
        if p.returncode:
            raise Trouble("This stick couldn't be opened: " + (p.stderr.strip().rsplit(": ", 1)[-1] or "no reason given"))
        self.ours = True
        at = subprocess.run(["findmnt", "-n", "-o", "TARGET", "-S", self.stick["dev"]], capture_output=True, text=True, timeout=15).stdout
        return at.splitlines()[0]

    def __exit__(self, *_):
        if self.ours:
            p = subprocess.run(["udisksctl", "unmount", "--no-user-interaction", "-b", self.stick["dev"]], capture_output=True, timeout=120)
            self.free = p.returncode == 0
        return False


# ------------------------------------------------------------------ making one
def contents(home=HOME):
    """Paths, seen from the home folder, of everything that belongs in a backup and exists."""
    out = [f for f in FILES if os.path.exists(f"{home}/{f}")]
    for d, kinds in DIRS.items():
        out += sorted(os.path.relpath(p, home) for p in glob.glob(f"{glob.escape(home)}/{d}/**", recursive=True)
                      if os.path.isfile(p) and p.lower().endswith(kinds))
    return out


def copy_of(path, tmp, damaged=False):
    """A whole copy of a file; of a database also when something is being written to it right now. damaged: one that can't be read any more is copied as it lies there."""
    to = os.path.join(tmp, "part")
    if os.path.exists(to):
        os.unlink(to)
    if path.endswith(".db"):
        a, b = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=20), sqlite3.connect(to)
        try:
            a.backup(b)
            return to
        except sqlite3.DatabaseError as e:
            if not damaged or isinstance(e, sqlite3.OperationalError):       # Operational: busy, or the disk is full
                raise
        finally:
            a.close()
            b.close()
        shutil.copyfile(path, to)
    else:
        shutil.copyfile(path, to)
    return to


def digest(path_or_file):
    with open(path_or_file, "rb") if isinstance(path_or_file, str) else path_or_file as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def count(home):
    """What it holds, in numbers, to recognise it by."""
    def items(name):
        try:
            with open(f"{home}/{OURS}/{name}") as f:
                return len(json.load(f))
        except (OSError, ValueError, TypeError):
            return 0
    try:
        db = sqlite3.connect(f"file:{home}/{OURS}/logbook.db?mode=ro", uri=True)
        table = db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'q%'").fetchone()
        marks = table and any(c[1] == "gone" for c in db.execute(f'PRAGMA table_info("{table[0]}")'))         # deleted ones stay in it as marks
        contacts = db.execute(f'SELECT count(*) FROM "{table[0]}"' + (" WHERE gone=0" if marks else "")).fetchone()[0] if table else 0
        db.close()
    except sqlite3.Error:
        contacts = 0
    return {"waypoints": items("waypoints.json"), "marks": items("hazards.json"), "areas": items("areas.json"), "contacts": contacts}


def make(folder, home=HOME, now=None, damaged=False):
    """Write a backup into a folder, read it back and compare. Returns its path. damaged: a database that is broken is no reason to stop (before a restore, which may be done because of it)."""
    now = now or datetime.datetime.now()
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"Dashboard {now:%Y-%m-%d %H.%M.%S}.zip")
    part = path + ".part"
    try:
        with tempfile.TemporaryDirectory() as tmp:
            sums = {}
            with open(part, "wb") as f:
                with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
                    for name in contents(home):
                        got = copy_of(f"{home}/{name}", tmp, damaged)
                        sums[name] = digest(got)
                        z.write(got, name)
                    if os.path.isdir(f"{home}/{PROGRAM}/.git"):
                        got = os.path.join(tmp, "bundle")
                        subprocess.run(["git", "-C", f"{home}/{PROGRAM}", "bundle", "create", "--quiet", got, "--all"], check=True,
                                       capture_output=True, timeout=120)
                        sums["truck-tablet.bundle"] = digest(got)
                        z.write(got, "truck-tablet.bundle")
                    z.writestr("README.txt", README)
                    z.writestr("contents.json", json.dumps({"made": now.isoformat(timespec="seconds"), "holds": count(home), "sha256": sums}, indent=1))
                f.flush()
                os.fsync(f.fileno())
                os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)      # so the check reads the stick, not the memory
            check(part)
            os.replace(part, path)
            fd = os.open(folder, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    except OSError as e:
        raise Trouble("The stick is full" if e.errno == 28 else "The stick can't be written to" if e.errno in (13, 30)
                      else f"Writing failed: {e.strerror or e}") from e
    except (subprocess.SubprocessError, sqlite3.Error) as e:
        raise Trouble(f"The backup failed: {e}") from e
    finally:
        if os.path.exists(part):
            os.unlink(part)
    return path


def check(path):
    """Read a whole backup and compare it with its own list. Returns the list; Trouble if anything is wrong."""
    try:
        with zipfile.ZipFile(path) as z:
            if z.getinfo("contents.json").file_size > 1 << 20:
                raise Trouble("This isn't a backup of the dashboard")
            info = json.loads(z.read("contents.json"))
            for name, sha in info["sha256"].items():
                if z.getinfo(name).file_size > MOST or digest(z.open(name)) != sha:
                    raise Trouble("This backup is damaged")
            return info
    except (zipfile.BadZipFile, KeyError, ValueError, TypeError, AttributeError, EOFError, zipfile.zlib.error) as e:
        raise Trouble("This backup is damaged or not one of the dashboard") from e
    except OSError as e:
        raise Trouble(f"The backup couldn't be read: {e.strerror or e}") from e


# ------------------------------------------------------------------ putting one back
def found(folder):
    """[{"path", "made", "holds"}] of the backups in a folder, the newest first."""
    out = []
    for p in glob.glob(f"{glob.escape(folder)}/*.zip"):
        try:
            with zipfile.ZipFile(p) as z:
                if z.getinfo("contents.json").file_size < 1 << 20:
                    info = json.loads(z.read("contents.json"))
                    out.append({"path": p, "made": str(info["made"]), "holds": {str(k): int(v) for k, v in info["holds"].items()}})
        except (OSError, zipfile.BadZipFile, KeyError, ValueError, TypeError, AttributeError):
            continue
    return sorted(out, key=lambda b: b["made"], reverse=True)


def belongs(name):
    """Only files a backup is made of are ever written, whatever a zip file says it has."""
    if name in FILES:
        return True
    d = next((d for d in DIRS if name.startswith(d + "/")), None)
    return bool(d) and name.lower().endswith(DIRS[d]) and ".." not in name.split("/") and "\\" not in name and "\0" not in name


def one_log(back, now, tmp):
    """The logbook out of a backup (back) takes in what was logged since then (now), so that no contact is lost by a restore. If that can't be done, the one out of
    the backup is taken as it is; the other lies in "before-restore" all the same."""
    import logbook
    both = [os.path.join(tmp, n) for n in ("back.db", "now.db")]
    logs = []
    try:
        for a, b in zip((back, now), both):
            shutil.move(copy_of(a, tmp), b)
            logs.append(logbook.Logbook(path=b))
        logs[0].rejoin(logs[1])
        logs[0].db.close()
        with open(copy_of(both[0], tmp), "rb") as f, open(back, "r+b") as to:
            shutil.copyfileobj(f, to)
            to.truncate()
            to.flush()
            os.fsync(to.fileno())
        return True
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError) as e:
        print(f"backup: the two logbooks stay apart: {type(e).__name__}: {e}")
        return False


def restore(path, home=HOME, keep=None):
    """Put a backup back. What is on the tablet now goes into the folder `keep` first. Tracks and exported logs that
    aren't in the backup stay, and so do contacts that were logged since then. Returns the number of files."""
    info = check(path)
    names = [n for n in info["sha256"] if belongs(n)]
    if not names:
        raise Trouble("There is nothing to put back in it")
    make(keep or f"{home}/{OURS}/before-restore", home, damaged=True)
    for old in found(keep or f"{home}/{OURS}/before-restore")[3:]:
        os.unlink(old["path"])
    with zipfile.ZipFile(path) as z:
        ready = []
        try:
            for n in names:                 # everything beside its place first, then all swapped in at once
                to = f"{home}/{n}"
                os.makedirs(os.path.dirname(to), exist_ok=True)
                fd = os.open(to + ".restored", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600 if n in PRIVATE else 0o644)
                with z.open(n) as a, os.fdopen(fd, "wb") as b:
                    shutil.copyfileobj(a, b)
                    b.flush()
                    os.fsync(b.fileno())
                ready.append(to)
        except OSError as e:
            for to in ready:
                os.unlink(to + ".restored")
            raise Trouble(f"Nothing was changed: {e.strerror or e}") from e
        log = f"{home}/{OURS}/logbook.db"
        if log in ready and os.path.exists(log):
            with tempfile.TemporaryDirectory() as tmp:
                one_log(log + ".restored", log, tmp)
        for to in ready:
            for old in ("-wal", "-shm", "-journal"):        # leftovers of the database that is being replaced
                if to.endswith(".db") and os.path.exists(to + old):
                    os.unlink(to + old)
            os.replace(to + ".restored", to)
    return len(ready)
