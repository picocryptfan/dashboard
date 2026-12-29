"""The programs of others the dashboard works with: what each is for, whether it is here, and getting it.
Nothing is installed without two taps, and the system asks for the password itself."""
import glob
import os
import shutil
import subprocess
import sys

import meshport

# (name, what for, command (or file) that shows it is here, where from, its name there)
ALL = (
    ("Kiwix tools", "Shows and searches the books of the library", "kiwix-serve", "repo", "kiwix-tools"),
    ("OSM Scout Server", "Street maps, search, directions, offline", "io.github.rinigus.OSMScoutServer", "flatpak", "io.github.rinigus.OSMScoutServer"),
    ("GPSd", "Position from any GPS receiver", "gpsd", "repo", "gpsd"),
    ("GDAL", "Reads charts and maps you bought", "gdal_translate", "repo", "python-gdal"),
    ("Poppler", "Reads your PDF documents", "pdftotext", "repo", "poppler"),
    ("Hamlib", "Controls radios. Run rigctld only when needed", "rigctld", "repo", "hamlib"),
    ("RTL-SDR", "Receives with an RTL stick", "rtl_test", "repo", "rtl-sdr"),
    ("HackRF tools", "Receives and sends with a HackRF", "hackrf_info", "repo", "hackrf"),
    ("AIS-catcher", "Ships, received by radio", "AIS-catcher", "aur", "ais-catcher"),
    ("readsb", "Aircraft, received by radio", "readsb", "aur", "readsb-git"),
    ("Direwolf", "APRS by radio", "direwolf", "aur", "direwolf"),
    ("Mesh radios", "Meshtastic and MeshCore radios", "", "own", "meshport.py"),
    ("Pat", "Winlink mail by radio", "pat", "aur", "pat-bin"),
    ("Whisper", "Writes down radio weather reports", "whisper-cli", "repo", "whisper-cpp"),
    ("SatDump", "Pictures from weather satellites", "satdump", "aur", "satdump"),
    ("SoapySDR", "Scanning with an RTL stick or a HackRF", "/SoapySDR/modules*/*rtl*", "repo", "soapysdr soapyrtlsdr soapyhackrf"),
)
# what the same is called in Debian and Ubuntu, and in Fedora; None: they have no package of it
OTHERS = {
    "Kiwix tools": ("kiwix-tools", "kiwix-tools"),
    "GPSd": ("gpsd gpsd-clients", "gpsd gpsd-clients"),
    "GDAL": ("gdal-bin python3-gdal", "gdal python3-gdal"),
    "Poppler": ("poppler-utils", "poppler-utils"),
    "Hamlib": ("libhamlib-utils", "hamlib"),
    "RTL-SDR": ("rtl-sdr", "rtl-sdr"),
    "HackRF tools": ("hackrf", "hackrf"),
    "AIS-catcher": (None, None),
    "readsb": ("readsb", None),
    "Direwolf": ("direwolf", "direwolf"),
    "Pat": ("pat", None),
    "Whisper": (None, "whisper-cpp"),
    "SatDump": ("satdump", None),
    "SoapySDR": ("python3-soapysdr soapysdr-tools soapysdr-module-rtlsdr soapysdr-module-hackrf", "SoapySDR python3-SoapySDR soapy-rtlsdr"),
}
FROM = {"repo": "from the system's own packages", "aur": "from the AUR, built here", "flatpak": "from Flathub", "own": "from the Python Package Index, into the dashboard's own folder"}


def here(p):
    if p[3] == "own":
        return meshport.libraries()
    if p[3] == "flatpak":
        return any(os.path.isdir(f"{os.path.expanduser(d)}/{p[2]}") for d in ("/var/lib/flatpak/app", "~/.local/share/flatpak/app"))
    if p[2].startswith("/"):                    # not a command but a part others load
        return any(glob.glob(d + p[2]) for d in ("/usr/lib", "/usr/lib64", "/usr/lib/*", "/usr/local/lib"))
    return bool(shutil.which(p[2], path=os.environ.get("PATH", os.defpath) + ":/usr/sbin:/sbin"))         # Debian keeps some of them there


def called(p):
    """Its name on this system, or None when there is no package of it."""
    if p[3] in ("repo", "aur") and not shutil.which("pacman"):
        for i, manager in enumerate(("apt-get", "dnf")):
            if shutil.which(manager):
                return OTHERS[p[0]][i]
    return p[4]


def way(p):
    """The command that gets it, or None on a system where that isn't known."""
    if p[3] == "own":
        return [sys.executable, meshport.__file__, "get"]
    if p[3] == "flatpak":
        return ["flatpak", "install", "--user", "--noninteractive", "flathub", p[4]] if shutil.which("flatpak") else None
    if not shutil.which("pacman"):
        name = called(p)
        for manager in ("apt-get", "dnf"):
            if name and shutil.which(manager) and shutil.which("pkexec"):
                return ["pkexec", manager, "install", "-y", *name.split()]
        return None
    if p[3] == "repo" and shutil.which("pkexec"):
        return ["pkexec", "pacman", "-S", "--needed", "--noconfirm", *p[4].split()]
    if p[3] == "aur" and shutil.which("paru") and shutil.which("konsole"):
        return ["konsole", "-e", "paru", "-S", "--needed", p[4]]           # it shows what it builds, and asks
    return None


def get(p):
    """Installs it -> what went wrong, or None. Takes as long as it takes."""
    cmd = way(p)
    if not cmd:
        return f"Install {called(p)} the way your system does it" if called(p) else f"Your system has no package of {p[0]}. Its own website says how to get it"
    if p[3] == "flatpak":
        subprocess.run(["flatpak", "remote-add", "--user", "--if-not-exists", "flathub", "https://dl.flathub.org/repo/flathub.flatpakrepo"], capture_output=True)
    r = subprocess.run(cmd, capture_output=True, text=True)
    return None if here(p) else (r.stderr.strip().splitlines() or ["It wasn't installed"])[-1][:160]
