"""The dashcam: ffmpeg records the camera in pieces of a minute, compressed by the graphics chip; the oldest are deleted when the
space is used up. The film itself stays clean: beside every piece lies an .srt with time, speed, road and position, shown or not when it is
played, and put into the picture or not when a copy is saved.
What is kept (by hand, by voice, or by a hard bump) goes to its own folder, where nothing is deleted by itself but old bumps.
No sound is recorded."""
import glob
import os
import re
import shutil
import subprocess
import threading
import time

FOLDER = os.path.expanduser("~/Videos/Dashcam")
KEPT = "kept"
PIECE_S = 60
PLAYER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "player.lua")     # its keys
BUMPS = 40                      # so many pieces kept because of a bump; older ones go
FREE_GB = 8                     # always left free on the disk
RUN = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
NOW = f"{RUN}/truck-dashcam.jpg"        # the last picture, about one a second
NAME = "%Y-%m-%d_%H-%M-%S"
FONTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
SAVED = os.path.expanduser("~/Videos/Dashcam saved")


def cameras():
    """[(device, name)] of what gives pictures. TD_CAMERA=test: a moving test picture instead."""
    if os.environ.get("TD_CAMERA"):
        return [("test", "Test picture")]
    out = []
    for d in sorted(glob.glob("/sys/class/video4linux/video*"), key=lambda p: int(re.sub(r"\D", "", os.path.basename(p)) or 0)):
        try:
            with open(d + "/index") as f, open(d + "/name") as g:
                if f.read().strip() == "0":                 # the others give only data about the picture
                    out.append(("/dev/" + os.path.basename(d), g.read().strip()))
        except OSError:
            pass
    return out


def road_side(cams):
    """The camera that looks at the road: the one on the back, or one on USB, rather than the one that looks at us."""
    def rank(c):
        n = c[1].lower()
        return 0 if re.search(r"rear|back|world|8 ?mp", n) else 2 if re.search(r"front|user|facing|integrated", n) else 1
    return min(cams, key=rank)[0] if cams else None


# What the camera sees in the dark, tried on the highway on 26 December 2026: its own exposure with everything turned up shows the
# road and its lines; a fixed longer exposure showed only the lamps. Mains lamps flicker at 60 Hz here.
LOOKS = {"day": {"saturation": 64, "gain": 64, "gamma": 300}, "bw": {"saturation": 0, "gain": 128, "gamma": 500}, "colour": {"saturation": 64, "gain": 128, "gamma": 500}}


def look(dev, how):
    """Set the camera for the light, also while it records. Each by itself: not every camera has them all."""
    ok = False
    for k, v in {"power_line_frequency": 2, **LOOKS[how]}.items():
        ok = subprocess.run(["v4l2-ctl", "-d", dev, f"--set-ctrl={k}={v}"], capture_output=True, timeout=5).returncode == 0 or ok
    return ok


def modes(listing):
    """[(format, width, height, pictures a second)] from what `v4l2-ctl --list-formats-ext` says."""
    out, form, size = [], None, None
    for line in listing.splitlines():
        if m := re.search(r"\[\d+\]: '(\w{4})'", line):
            form = m[1]
        elif m := re.search(r"Size: Discrete (\d+)x(\d+)", line):
            size = int(m[1]), int(m[2])
        elif (m := re.search(r"\(([\d.]+) fps\)", line)) and form and size:
            out.append((form, *size, float(m[1])))
    return out


def best(have, size="1280x720", fps=30):
    """(ffmpeg's name of the format, size, pictures a second) closest to what is wanted: smooth first, then large, compressed rather than not."""
    names = {"MJPG": "mjpeg", "YUYV": "yuyv422", "NV12": "nv12", "YU12": "yuv420p", "UYVY": "uyvy422"}
    w0, h0 = map(int, size.split("x"))
    have = [m for m in have if m[0] in names and m[1] <= 1.5 * w0]
    if not have:
        return None
    f, w, h, r = max(have, key=lambda m: (min(m[3], 15), min(m[1] * m[2], w0 * h0), -abs(m[1] * m[2] - w0 * h0), m[0] == "MJPG", min(m[3], fps), -m[3]))
    return names[f], f"{w}x{h}", min(r, max(fps, 1)) if r <= fps else r


_best = {}


def ask_modes(dev):
    try:
        return modes(subprocess.run(["v4l2-ctl", "-d", dev, "--list-formats-ext"], capture_output=True, text=True, timeout=8).stdout)
    except (OSError, subprocess.SubprocessError):
        return []


def source(dev, size, fps):
    if dev == "test":
        return ["-re", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate={fps}"]
    if (dev, size, fps) not in _best:                # not every camera has this size, or pictures that are compressed already
        _best[dev, size, fps] = best(ask_modes(dev), size, fps) or ("mjpeg", size, fps)
    form, size, fps = _best[dev, size, fps]
    return ["-f", "v4l2", "-input_format", form, "-video_size", size, "-framerate", f"{fps:g}", "-i", dev]


def test_picture(dev, out):
    """One picture of a camera that isn't recording, a second after it opened its eye. None, or why there is none."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *source(dev, "1280x720", 30), "-ss", "1", "-frames:v", "1", "-vf", "scale=640:-2", out], capture_output=True, text=True, timeout=20)
    if r.returncode == 0 and os.path.exists(out):
        return None
    why = r.stderr.lower()
    return "Another program is using it" if "busy" in why else "This user may not use it: add the user to the group video" if "permission" in why else "No picture comes from it"


# without the graphics chip, the best first: Fedora's ffmpeg comes without the first, and on some systems the second is an empty shell
SOFT = {"libx264": ["-preset", "ultrafast"], "libopenh264": [], "mpeg4": []}


def command(dev, folder, size="1280x720", fps=30, mbit=5, chip=True, now=NOW, piece=PIECE_S):
    """chip: "whole" (it packs and unpacks), True (it packs), or the name of what packs without it."""
    soft, chip = chip or "libx264", chip in ("whole", True) and chip
    enc = ["-c:v", "h264_vaapi", "-b:v", f"{mbit}M", "-maxrate", f"{mbit * 1.6:g}M", "-g", str(fps * 2)] if chip else \
          ["-c:v", soft, *SOFT.get(soft, []), "-b:v", f"{mbit}M", "-g", str(fps * 2), "-pix_fmt", "yuv420p"]
    whole = chip == "whole" and dev != "test"       # it also unpacks the camera's pictures: a quarter of the work for the processor
    film = "[a]scale_vaapi=format=nv12[film]" if whole else "[a]format=nv12,hwupload[film]" if chip else "[a]null[film]"
    still = "fps=1,scale_vaapi=format=nv12,hwdownload,format=nv12" if whole else "fps=1"
    return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *(["-hwaccel", "vaapi", "-hwaccel_device", "/dev/dri/renderD128", "-hwaccel_output_format", "vaapi"] if whole else ["-vaapi_device", "/dev/dri/renderD128"] if chip else []),
            *source(dev, size, fps), "-filter_complex", f"[0:v]split[a][b];{film};[b]{still}[still]",
            "-map", "[film]", *enc, "-an", "-f", "segment", "-segment_time", str(piece), "-segment_format", "matroska", "-reset_timestamps", "1", "-strftime", "1", f"{folder}/{NAME}.mkv",
            "-map", "[still]", "-q:v", "3", "-update", "1", "-atomic_writing", "1", now]


def player(paths, info):
    """The command that plays these pieces, with or without the line of information."""
    return ["mpv", "--no-config", "--fs=yes", "--osc=no", "--osd-level=0", "--keep-open=yes", "--window-dragging=no", "--hwdec=auto-safe", f"--script={PLAYER}", "--sub-auto=exact", f"--sub-visibility={'yes' if info else 'no'}", f"--sub-fonts-dir={FONTS}", f"--osd-fonts-dir={FONTS}", "--sub-font=Barlow Medium",
            "--sub-font-size=26", "--sub-border-style=background-box", "--sub-back-color=#99000000", "--sub-align-x=left", "--sub-margin-x=14", "--sub-margin-y=10", "--title=Dashcam", "--", *paths]


def export(path, info, folder=SAVED):
    """A copy as .mp4, which every phone and computer plays. info: with a bar of time, speed, road and position in the picture.
    -> (the copy or None, what went wrong). Takes a while with the bar: not on the screen's thread."""
    os.makedirs(folder, exist_ok=True)
    name = os.path.basename(path)[:-4]
    out = f"{folder}/{name}{'_info' if info else ''}.mp4"
    if info and not os.path.exists(path[:-4] + ".srt"):
        return None, "There is no information for this video"
    part = out[:-4] + ".part.mp4"
    head = ["nice", "-n", "15", "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    tail = ["-an", "-sn", "-movflags", "+faststart", part]
    style = "Fontname=Barlow Medium,Fontsize=11,PrimaryColour=&HFFFFFF,Outline=0,Shadow=0,Alignment=1,MarginL=6,MarginV=2"
    bar = f"drawbox=x=0:y=ih-ih/20:w=iw:h=ih/20:color=black@0.6:t=fill,subtitles=f={name}.srt:fontsdir={FONTS}:force_style='{style}'"
    ways = [["-i", name + ".mkv", "-c", "copy"]] if not info else \
        [["-vaapi_device", "/dev/dri/renderD128", "-i", name + ".mkv", "-vf", bar + ",format=nv12,hwupload", "-c:v", "h264_vaapi", "-b:v", "6M"],
         ["-i", name + ".mkv", "-vf", bar, "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p"],
         *(["-i", name + ".mkv", "-vf", bar, "-c:v", c, "-b:v", "8M", "-pix_fmt", "yuv420p"] for c in list(SOFT)[1:])]
    why = ""
    for w in ways:
        r = subprocess.run([*head, *w, *tail], capture_output=True, text=True, cwd=os.path.dirname(path), timeout=600)
        if r.returncode == 0:
            os.replace(part, out)
            return out, ""
        why = Dashcam._last(r.stderr)
    if os.path.exists(part):
        os.unlink(part)
    return None, why


def stamp(s):
    return f"{int(s // 3600):02d}:{int(s // 60) % 60:02d}:{int(s) % 60:02d},{int(s * 1000) % 1000:03d}"


def began(path):
    """When a piece began, from its name."""
    try:
        return time.mktime(time.strptime(os.path.basename(path)[:19], NAME))
    except ValueError:
        return 0.0


class Dashcam:
    def __init__(self, folder=FOLDER, note=lambda *a, **k: None, now=NOW, piece=PIECE_S):
        self.folder, self.kept, self.note, self.now, self.piece = folder, f"{folder}/{KEPT}", note, now, piece
        self.p = self.dev = None
        self.since = None
        self.why = ""                   # what went wrong last
        self.keep = {}                  # names of pieces to keep once they are complete -> why
        self.srt = None                 # (piece, number of its lines)
        self.lock = threading.Lock()

    # ------------------------------------------------------------------ on and off
    @property
    def on(self):
        return self.p is not None and self.p.poll() is None

    def start(self, dev, size="1280x720", fps=30, mbit=5):
        """Takes a second or two: not on the screen's thread. True if it records."""
        with self.lock:
            if self.on:
                return True
            os.makedirs(self.kept, exist_ok=True)
            for chip in ("whole", True, *SOFT):
                self.p = subprocess.Popen(command(dev, self.folder, size, fps, mbit, chip, self.now, self.piece), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
                begun = int(time.time())
                for _ in range(30):
                    time.sleep(0.1)
                    if self.p.poll() is not None or any(began(x) >= begun for x in self.pieces()[-1:]):
                        break
                if self.on:
                    self.dev, self.since, self.why = dev, time.time(), ""
                    threading.Thread(target=self._errors, args=(self.p,), daemon=True).start()
                    self.note("dashcam", what="on", chip=chip)
                    return True
                self.why = self._last(self.p.stderr.read())
                if "ncoder" not in self.why and re.search(r"No such file|busy|Permission|not found", self.why, re.I):
                    break                       # it is the camera, not the graphics chip
            self.p = None
            self.note("dashcam", what="failed", why=self.why[:120])
            return False

    @staticmethod
    def _last(text):
        return next((x.strip() for x in reversed((text or "").splitlines()) if x.strip()), "It ended at once")

    def _errors(self, p):
        text = p.stderr.read()
        if p.wait() not in (0, 255, -15) and p is self.p:
            self.why = self._last(text)
            self.note("dashcam", what="ended", why=self.why[:120])

    def stop(self):
        with self.lock:
            p, self.p = self.p, None
            if p and p.poll() is None:
                p.terminate()                   # ffmpeg finishes the file
                try:
                    p.wait(6)
                except subprocess.TimeoutExpired:
                    p.kill()
                self.note("dashcam", what="off")
            self.since = self.srt = None
        self.tidy(None)

    # ------------------------------------------------------------------ the pieces
    def pieces(self):
        """The pieces on the disk, oldest first. While it records the last one isn't complete."""
        return sorted(glob.glob(glob.escape(self.folder) + "/20*.mkv"))

    def kept_pieces(self):
        return sorted(glob.glob(glob.escape(self.kept) + "/20*.mkv"), reverse=True)

    def caption(self, text):
        """Once a second: a line for the piece being recorded."""
        ps = self.pieces()
        if not (self.on and ps):
            return
        path = ps[-1][:-4] + ".srt"
        n = self.srt[1] + 1 if self.srt and self.srt[0] == path else 1
        t = max(0.0, time.time() - began(ps[-1]))
        self.srt = path, n
        try:
            with open(path, "a") as f:
                f.write(f"{n}\n{stamp(t)} --> {stamp(t + 1)}\n" + re.sub(r"\s*\n\s*", "   ", text) + "\n\n")
        except OSError:
            pass

    def save(self, minutes=3, why="by hand"):
        """Keep the last minutes. The piece being recorded follows when it is complete. -> how many pieces"""
        ps = self.pieces()
        from_ = time.time() - minutes * 60 - self.piece
        want = [p for p in ps if began(p) >= from_] or ps[-1:]
        for p in want:
            self.keep.setdefault(os.path.basename(p), why)
        self.note("dashcam", what="keep", why=why, n=len(want))
        self.tidy()
        return len(want)

    def tidy(self, limit_gb=None):
        """Moves what is to be kept, and deletes the oldest pieces above the limit."""
        ps = self.pieces()
        done = ps[:-1] if self.on else ps
        for p in done:
            why = self.keep.pop(os.path.basename(p), None)
            if why:
                mark = "_bump" if why == "bump" else ""
                for end in (".mkv", ".srt"):
                    if os.path.exists(p[:-4] + end):
                        os.replace(p[:-4] + end, f"{self.kept}/{os.path.basename(p)[:-4]}{mark}{end}")
        for p in sorted(glob.glob(glob.escape(self.kept) + "/*_bump.mkv"))[:-BUMPS]:
            self.delete(p)
        if limit_gb is None:
            return
        done = [p for p in done if os.path.exists(p)]
        size = {p: os.path.getsize(p) for p in done}
        total, free = sum(size.values()), shutil.disk_usage(self.folder).free
        for p in done:
            if total <= limit_gb * 1e9 and free >= FREE_GB * 1e9:
                break
            self.delete(p)
            total, free = total - size[p], free + size[p]

    @staticmethod
    def delete(path):
        for end in (".mkv", ".srt"):
            try:
                os.unlink(path[:-4] + end)
            except OSError:
                pass

    # ------------------------------------------------------------------ a photo
    def photo(self, path, dev=None):
        """A single picture: from the film while it records, else from the camera at its best. True if there is one."""
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if self.on:
            if os.path.exists(self.now) and time.time() - os.path.getmtime(self.now) < 5:
                shutil.copyfile(self.now, path)
                return True
            return False
        for size in ("3264x2448", "1920x1080", "1280x720"):
            src = source(dev, size, 30 if dev == "test" else 15)
            r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *[x for x in src if x not in ("-framerate", "15")], "-frames:v", "1",
                                *(["-ss", "0.7"] if dev != "test" else []), "-q:v", "2", path], capture_output=True, text=True, timeout=20)
            if r.returncode == 0 and os.path.exists(path):
                return True
            self.why = self._last(r.stderr)
        return False


class Bumps:
    """Tells a crash or a hard brake from a rough road: how strongly the tablet was shaken against what is usual on this road."""
    LEAST = 9.0                 # m/s2; potholes give 3 to 6

    def __init__(self):
        self.usual, self.last = 1.0, -1e9

    def feed(self, now, shake):
        hard = shake > max(self.LEAST, self.usual * 6) and now - self.last > 60
        self.usual += (min(shake, 6.0) - self.usual) * 0.02
        if hard:
            self.last = now
        return hard
