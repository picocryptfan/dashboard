#!/bin/sh
# Installs Dashboard for the user who runs it. Packages only after asking. A second run brings it up to date; your data stay.
#   --with-tabkeys / --without-tabkeys    the touch keyboard, without being asked
set -e
from=$(cd "$(dirname "$0")" && pwd); to="$HOME/.local/share/gridsquare"; bin="$HOME/.local/bin"; units="$HOME/.config/systemd/user"
keys=ask; for a in "$@"; do case "$a" in --with-tabkeys) keys=yes;; --without-tabkeys) keys=no;; *) echo "unknown: $a"; exit 2;; esac; done
ask() { [ -n "$YES" ] && return 0; [ -t 0 ] || return 1; printf '%s [y/N] ' "$1"; read -r a; case "$a" in y|Y) return 0;; *) return 1;; esac; }
PATH="$PATH:/usr/sbin:/sbin"            # where Debian keeps gpsd
missing=""
adw() { python3 -c 'import gi; gi.require_version("Gtk","4.0"); gi.require_version("Adw","1"); from gi.repository import Gtk, Adw; assert (Adw.MAJOR_VERSION, Adw.MINOR_VERSION) >= (1, 7)' 2>/dev/null; }
adw || missing="GTK4+libadwaita-1.7"
for m in numpy scipy PIL cairo contourpy; do python3 -c "import $m" 2>/dev/null || missing="$missing $m"; done
for p in ffmpeg gdbus; do command -v $p >/dev/null || missing="$missing $p"; done
for m in osgeo pyarrow sgp4 websockets; do python3 -c "import $m" 2>/dev/null || later="$later $m"; done
python3 -c 'import gi; gi.require_version("WebKit","6.0")' 2>/dev/null || later="$later webkit"
# sound for the alarms, the camera's films, USB sticks, text in PDF files, notes on the desktop
for p in gpsd pactl pw-play aplay mpv udisksctl pdftotext notify-send; do command -v $p >/dev/null || later="$later $p"; done
if [ -n "$missing$later" ]; then
  if command -v pacman >/dev/null; then get="sudo pacman -S --needed gtk4 libadwaita python-gobject python-cairo python-numpy python-scipy python-pillow python-contourpy python-gdal python-pyarrow python-sgp4 python-websockets webkitgtk-6.0 gpsd ffmpeg mpv v4l-utils poppler libnotify libpulse pipewire-audio alsa-utils udisks2"
  elif command -v apt >/dev/null; then get="sudo apt install libglib2.0-bin python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-webkit-6.0 python3-numpy python3-scipy python3-pil python3-contourpy python3-gdal python3-sgp4 python3-websockets gpsd gpsd-clients ffmpeg mpv v4l-utils poppler-utils libnotify-bin pulseaudio-utils pipewire-bin alsa-utils udisks2 python3-pip"
  elif command -v dnf >/dev/null; then get="sudo dnf install gtk4 libadwaita webkitgtk6.0 python3-gobject python3-cairo python3-numpy python3-scipy python3-pillow python3-contourpy python3-gdal python3-pyarrow python3-sgp4 python3-websockets gpsd gpsd-clients ffmpeg mpv v4l-utils poppler-utils libnotify pulseaudio-utils pipewire-utils alsa-utils udisks2"
  else get=""; fi
  [ -n "$missing" ] && echo "Needed and not here:$missing"
  [ -n "$later" ] && echo "Useful and not here:$later"
  if [ -z "$get" ]; then echo "Please install these with your system's package manager."; [ -n "$missing" ] && exit 1
  else
    echo "This would install them:"; echo "  $get"
    if ask "Go ahead?"; then $get; elif [ -n "$missing" ]; then echo "The dashboard can't run without:$missing"; exit 1; fi
  fi
  if ! adw; then
    echo "This system's GTK 4 or libadwaita is too old: libadwaita 1.7 is needed. Debian has it since 13, Ubuntu since 25.04, Fedora since 42. Nothing was installed of Dashboard."; exit 1
  fi
  # Debian and Ubuntu have no package of it: from PyPI, only for this user
  if ! python3 -c 'import pyarrow' 2>/dev/null; then
    if python3 -m pip --version >/dev/null 2>&1 && ask "House numbers and businesses need pyarrow, which your system has no package of. Get it from PyPI, only for you (about 50 MB)?"; then
      python3 -m pip install --user --break-system-packages --quiet pyarrow || true
    fi
    python3 -c 'import pyarrow' 2>/dev/null || echo "Note: without pyarrow, house numbers and businesses can't be downloaded. Everything else works."
  fi
fi
mkdir -p "$to" "$bin" "$units" "$HOME/.local/share/applications" "$HOME/.local/share/icons/hicolor/scalable/apps" "$HOME/Kiwix"
cp -r "$from"/dashboard/. "$to/"
cp "$from"/bin/* "$bin/"; for f in "$from"/bin/*; do chmod +x "$bin/$(basename "$f")"; done
cp "$from"/systemd/* "$units/"
cp "$from/icons/local.gridsquare.svg" "$HOME/.local/share/icons/hicolor/scalable/apps/"
printf '[Desktop Entry]\nType=Application\nName=Dashboard\nComment=Maps, weather, marine, radio and books, with and without internet\nExec=python3 %s/gridsquare.py\nIcon=local.gridsquare\nCategories=Utility;Maps;HamRadio;\nStartupWMClass=local.gridsquare\n' "$to" > "$HOME/.local/share/applications/local.gridsquare.desktop"
if [ -z "$NO_START" ] && systemctl --user daemon-reload 2>/dev/null; then
  systemctl --user enable --now map-around.timer reports.timer anchor-watch.service >/dev/null 2>&1 || true
  if ls /sys/bus/iio/devices/*/in_illuminance_raw >/dev/null 2>&1 && command -v kscreen-doctor >/dev/null && ask "Let the screen's brightness follow the light, in place of the desktop's own automatic?"; then
    systemctl --user enable --now auto-light.service >/dev/null 2>&1 || true
  fi
fi
if [ $keys = yes ] || { [ $keys = ask ] && [ ! -e "$HOME/.local/share/tabkeys/tabkeys.py" ] && ask "Install TabKeys too, the touch keyboard?"; }; then sh "$from/tabkeys/install.sh" || echo "TabKeys is not (completely) installed; Dashboard doesn't need it. Try again later: sh $from/tabkeys/install.sh"; fi
if [ ! -x "$HOME/.local/share/hfpredict/hfpredict" ] && [ -z "$NO_START" ] && ask "Shortwave predictions for radio amateurs too (134 MB, needs gcc)?"; then sh "$from/hfpredict/install.sh" || echo "That didn't work; the rest is unaffected."; fi
if [ -z "$NO_START" ] && ask "Start the dashboard with the computer?"; then mkdir -p "$HOME/.config/autostart"; cp "$HOME/.local/share/applications/local.gridsquare.desktop" "$HOME/.config/autostart/gridsquare.desktop"; fi
echo "Installed. It is in the menu as Dashboard."
[ -n "$NO_START" ] || (cd / && setsid python3 "$to/gridsquare.py" >/dev/null 2>&1 &)
