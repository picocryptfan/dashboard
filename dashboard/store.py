"""Saving and loading small files and databases safely.

Files are written to a temporary name and swapped in, so a crash or power cut leaves the old file or the
new one, never half of one. Test runs (TD_TOUR) read the real data but can't change any of it.
"""
import json
import os
import sqlite3
import threading

UA = "TruckDashboard/1.0 (personal ham radio tablet; low volume)"     # sent to every web service we use
READONLY = bool(os.environ.get("TD_TOUR"))


def report_days(default=14):
    """So many days what was heard by radio is kept, as chosen. Also asked by the programs that write it, which have no window."""
    d = (read_json(os.path.expanduser("~/.config/truck-dashboard.json"), {}) or {}).get("report_days")
    return d if isinstance(d, int) and 1 <= d <= 366 else default


def read_json(path, default=None, precious=False):
    """The file's contents, or `default`. precious=True: a damaged file is kept as .unreadable, not overwritten."""
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        if precious and not READONLY:
            try:
                os.replace(path, path + ".unreadable")
            except OSError:
                pass
    return default


def write_json(path, obj, precious=False, private=False, indent=None):
    """Save atomically; True if it worked. precious: also survive a power cut straight after saving.
    private: only the user can read the file."""
    if READONLY:
        return True
    tmp = f"{path}.{os.getpid()}-{threading.get_ident()}.tmp"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600 if private else 0o644)
        with os.fdopen(fd, "w") as f:
            json.dump(obj, f, indent=indent)
            if precious:
                f.flush()
                os.fsync(f.fileno())
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False


class Later:
    """Saves one file from a thread of its own, the newest state only. Waiting for the disk once held up the screen for 8 s."""

    def __init__(self, path):
        self.path, self.lock, self.new = path, threading.Lock(), None
        self.wake = threading.Event()
        self.busy = threading.Lock()
        threading.Thread(target=self._run, daemon=True).start()

    def put(self, obj):
        text = json.dumps(obj)                  # now: it may change while it is written
        with self.lock:
            self.new = text
        self.wake.set()

    def flush(self):
        """Write what is still waiting. True if nothing failed."""
        with self.busy:
            with self.lock:
                text, self.new = self.new, None
            return text is None or write_json(self.path, json.loads(text), precious=True)

    def _run(self):
        while True:
            self.wake.wait()
            self.wake.clear()
            self.flush()


def open_db(path):
    """SQLite database shared between threads (callers use a lock). Test runs get a copy in memory."""
    if not READONLY:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        return sqlite3.connect(path, check_same_thread=False)
    mem = sqlite3.connect(":memory:", check_same_thread=False)
    if os.path.exists(path):
        src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        src.backup(mem)
        src.close()
    return mem


def read_line(path):
    """What a small text file says, or None."""
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


def write_status(path, msg):
    """One line saying what a download is doing, for the Downloads page (and the service's log)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w") as f:
        f.write(msg + "\n")
    os.replace(path + ".tmp", path)
    print(msg, flush=True)
