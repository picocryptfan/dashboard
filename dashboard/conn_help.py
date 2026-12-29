"""Help with setting up radio programs (connectors.py): lists to pick a setting from, and adding a program from a file."""
import glob
import os
import re
import shutil
import stat
import subprocess
import tempfile
import zipfile

import connectors

MOST, FILES = 200 << 20, 5000           # bytes and files of a program for a radio: more isn't one


def hamlib_radios():
    """[(number, "Icom IC-7300")] of the radios that this computer's Hamlib knows, by name. Nothing is opened for it."""
    try:
        out = subprocess.run(["rigctl", "-l"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in out.splitlines():
        m = re.match(r"\s*(\d+)\s{2}(.{23})(.{24})", line)      # number, maker, model: columns
        if m and int(m[1]) > 10:                # the first ones are programs, not radios
            rows.append((m[1], f"{m[2].strip()} {m[3].strip()}"))
    return sorted(rows, key=lambda r: r[1].lower())


def serial_ports(folder="/dev/serial/by-id"):
    """[(path, "Silicon Labs CP2102 USB to UART Bridge Controller (ttyUSB0)")]: the cables that say what they are. Only their names are read: some radios
    start to send when their port is opened."""
    rows = []
    for p in sorted(glob.glob(f"{folder}/*")):
        name = re.sub(r"^usb-|-if\d+(-port\d+)?$", "", os.path.basename(p)).replace("_", " ").strip()
        rows.append((p, f"{name} ({os.path.basename(os.path.realpath(p))})"))
    return rows


LISTS = {"hamlib-radios": (hamlib_radios, "Pick your radio", "Hamlib is not on this computer, or doesn't answer."),
         "serial-ports": (serial_ports, "Pick the cable", "No cable that says what it is. Plug the radio in and try again.")}


def list_for(setting, program):
    """The key into LISTS that helps with this setting, or None. A program asks for one with "suggest"; Hamlib's own settings get theirs without asking."""
    want = setting.get("suggest")
    if want is None and "hamlib" in program.lower():
        want = {"model": "hamlib-radios", "port": "serial-ports"}.get(setting["id"])
    return want if want in LISTS else None


def matching(rows, typed, most=40):
    """The rows where every typed word begins a word of the name ("icom 73": IC-7300), or the number."""
    ws = typed.lower().replace("-", "").split()

    def fits(value, name):
        name = name.lower()
        parts = [*re.split(r"[^a-z0-9]+|(?<=[a-z])(?=\d)", name), *name.replace("-", "").split(), value.lower()]
        return all(any(p.startswith(w) for p in parts) for w in ws)
    return [r for r in rows if fits(*r)][:most]


def add(path, to=None):
    """A program for a radio from a zip file or a folder: checked, and copied to where they are looked for. Returns its key. Nothing of it is run here:
    that takes the person's yes on the Connect page. One of the same name is replaced; its settings stay, and it is asked for again when it does something else."""
    to = to or connectors.FOLDERS[0]
    os.makedirs(to, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=to, prefix=".adding-") as d:
        if os.path.isdir(path):
            size = n = 0
            for f in glob.iglob(f"{glob.escape(path)}/**", recursive=True, include_hidden=True):
                size, n = size + (0 if os.path.islink(f) or os.path.isdir(f) else os.path.getsize(f)), n + 1
                if size > MOST or n > FILES:
                    raise ValueError("This folder is much too large for a radio program.")
            tops = [path] if os.path.isfile(f"{path}/connector.json") else [os.path.dirname(f) for f in glob.glob(f"{glob.escape(path)}/*/connector.json")]
            name = os.path.basename(os.path.normpath(tops[0])) if len(tops) == 1 else ""
            if name:
                shutil.copytree(tops[0], f"{d}/{name}", ignore=lambda folder, names: [x for x in names if x in ("__pycache__", ".git") or os.path.islink(f"{folder}/{x}")])
        else:
            try:
                z = zipfile.ZipFile(path)
            except (OSError, zipfile.BadZipFile):
                raise ValueError("This is not a zip file.") from None
            with z:
                infos = z.infolist()
                if sum(i.file_size for i in infos) > MOST or len(infos) > FILES:
                    raise ValueError("This file is much too large for a radio program.")
                for i in infos:
                    if stat.S_ISLNK(i.external_attr >> 16):
                        raise ValueError("There are links in this file. That isn't allowed for a radio program.")
                    got = z.extract(i, f"{d}/all")              # never outside: zipfile leaves out .. and /
                    if i.external_attr >> 16 & stat.S_IXUSR and os.path.isfile(got):
                        os.chmod(got, 0o755)
            tops = [os.path.dirname(f) for f in [*glob.glob(f"{d}/all/connector.json"), *glob.glob(f"{d}/all/*/connector.json"), *glob.glob(f"{d}/all/*/*/connector.json")]]
            name = "" if len(tops) != 1 else os.path.basename(tops[0]) if tops[0] != f"{d}/all" else os.path.splitext(os.path.basename(path))[0]
            if name:
                os.rename(tops[0], f"{d}/{name}")
        if not name:
            raise ValueError("There is more than one radio program in it. Unpack it, and add them one by one." if tops else "There is no radio program in it: no connector.json.")
        key = re.sub(r"[^A-Za-z0-9_.-]+", "-", name).strip(".-") or "radio"
        if key != name:
            os.rename(f"{d}/{name}", f"{d}/{key}")
        found = connectors.Found(f"{d}/{key}")
        if found.wrong:
            raise ValueError(found.wrong)
        there = f"{to}/{key}"
        if os.path.exists(there):
            if not os.path.isfile(f"{there}/connector.json"):
                raise ValueError(f"There is already a folder {key} that is something else.")
            os.rename(there, f"{d}/before")
        os.rename(f"{d}/{key}", there)
    return key

