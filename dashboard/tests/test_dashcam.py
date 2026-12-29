"""The dashcam with a moving test picture: pieces, captions, what is kept, the space limit, bumps, photos."""
import os
import sys
import tempfile
import time

os.environ["TD_CAMERA"] = "test"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import dashcam  # noqa: E402

T = tempfile.mkdtemp(prefix="td-cam-")


def test_records_keeps_and_forgets():
    c = dashcam.Dashcam(T, now=T + "/now.jpg", piece=3)
    assert c.start(dashcam.road_side(dashcam.cameras())), c.why
    try:
        for i in range(9):
            c.caption(f"line {i}")
            time.sleep(1)
        assert c.save(minutes=0.01) >= 1
        assert c.photo(T + "/p/a.jpg") and os.path.getsize(T + "/p/a.jpg") > 5000
        time.sleep(4)
    finally:
        c.stop()
    ps, kept = c.pieces(), c.kept_pieces()
    assert len(ps) >= 2 and kept and all(os.path.exists(p[:-4] + ".srt") for p in kept), (ps, kept)
    with open(kept[0][:-4] + ".srt") as f:
        assert "-->" in f.read()
    c.tidy(1e-9)
    assert not c.pieces() and c.kept_pieces() == kept             # what is kept never goes for space


def test_copies_with_and_without_the_information():
    """The film is clean; a copy has the bar only when asked for."""
    import subprocess
    c = dashcam.Dashcam(T + "/bar", now=T + "/bar.jpg", piece=30)
    assert c.start("test"), c.why
    for _ in range(4):
        c.caption("2026-06-21 12:00:00   100 km/h\nRue de l'Été: 50%   43.65320 -79.38320")
        time.sleep(1)
    c.stop()

    def bottom(path):
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", "2", "-i", path, "-frames:v", "1", "-vf", "crop=600:36:0:ih-36,format=gray", "-f", "rawvideo", "-"], capture_output=True)
        assert len(r.stdout) == 600 * 36, r.stderr
        return r.stdout
    film = c.pieces()[0]
    (plain, w1), (info, w2) = dashcam.export(film, False, T + "/saved"), dashcam.export(film, True, T + "/saved")
    assert plain and info and plain != info, (w1, w2)
    diff = lambda a, b: sum(abs(x - y) for x, y in zip(a, b)) / len(a)       # noqa: E731
    clean, same, bar = bottom(film), bottom(plain), bottom(info)
    assert diff(clean, same) < 1 and diff(clean, bar) > 20, (diff(clean, same), diff(clean, bar))
    assert sorted(bar)[-200] > 215                                # white letters
    os.unlink(film[:-4] + ".srt")
    assert dashcam.export(film, True, T + "/saved")[0] is None and "--sub-visibility=no" in dashcam.player([film], False)


def test_without_the_graphics_chip():
    """Each of the encoders this ffmpeg has makes a film that can be read again."""
    import subprocess
    have = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout.split()
    for soft in (s for s in dashcam.SOFT if s in have):
        d = f"{T}/{soft}"
        os.makedirs(d)
        cmd = dashcam.command("test", d, chip=soft, now=d + "/now.jpg")
        assert soft in cmd and "h264_vaapi" not in cmd and "-vaapi_device" not in cmd, cmd
        r = subprocess.Popen(cmd, stderr=subprocess.PIPE, text=True)
        time.sleep(3)
        r.terminate()
        why = r.communicate(timeout=20)[1]
        films = [f"{d}/{x}" for x in os.listdir(d) if x.endswith(".mkv")]
        if soft == "libopenh264" and not films:
            continue                            # the empty shell that some systems put in its place
        n = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", films[0]], capture_output=True, text=True).stdout.strip().strip(",")
        assert int(n) > 20, (soft, n, why)


def test_night_look():
    import datetime
    import page_cam
    asked, real = [], dashcam.subprocess.run
    dashcam.subprocess.run = lambda c, **k: asked.append(c[-1]) or real(["true"])
    try:
        assert dashcam.look("/dev/video9", "bw") and "--set-ctrl=saturation=0" in asked and "--set-ctrl=gain=128" in asked
    finally:
        dashcam.subprocess.run = real
    assert not dashcam.look("/dev/video99", "day")
    a = page_cam.CamPage.__new__(page_cam.CamPage)
    a.me, a.state, sun = (43.6, -79.4), {}, page_cam.radio.sun_position
    try:
        for hour, how in ((17, "day"), (3, "bw")):              # UTC
            ts = datetime.datetime(2026, 12, 26, hour, tzinfo=datetime.timezone.utc).timestamp()
            page_cam.radio.sun_position = lambda ts=ts: sun(ts)
            assert a.cam_light() == how
        a.state["cam_night"] = "colour"
        assert a.cam_light() == "colour"
        a.me = None
        assert a.cam_light() == "day"
    finally:
        page_cam.radio.sun_position = sun


def test_no_camera():
    c = dashcam.Dashcam(T + "/x", now=T + "/x.jpg")
    assert not c.start("/dev/video99") and c.why and not c.on


def test_which_camera_looks_at_the_road():
    assert dashcam.road_side([("/dev/video0", "Integrated Webcam"), ("/dev/video2", "Rear Camera")]) == "/dev/video2"
    assert dashcam.road_side([("/dev/video0", "Front Camera"), ("/dev/video4", "HD USB Camera")]) == "/dev/video4"
    assert dashcam.road_side([]) is None


def test_modes():
    """The right size and format for every kind of camera."""
    text = """\t[0]: 'YUYV' (YUYV 4:2:2)
\t\tSize: Discrete 640x480
\t\t\tInterval: Discrete 0.033s (30.000 fps)
\t\tSize: Discrete 1280x720
\t\t\tInterval: Discrete 0.125s (8.000 fps)
"""
    jpg = """\t[1]: 'MJPG' (Motion-JPEG, compressed)
\t\tSize: Discrete 1920x1080
\t\t\tInterval: Discrete 0.033s (30.000 fps)
\t\tSize: Discrete 1280x720
\t\t\tInterval: Discrete 0.033s (30.000 fps)
\t\t\tInterval: Discrete 0.067s (15.000 fps)
"""
    assert len(dashcam.modes(text + jpg)) == 5
    assert dashcam.best(dashcam.modes(text + jpg)) == ("mjpeg", "1280x720", 30)
    assert dashcam.best(dashcam.modes(text)) == ("yuyv422", "640x480", 30)            # eight pictures a second are too few
    assert dashcam.best([("GREY", 640, 360, 30.0)]) is None and dashcam.best(dashcam.modes("")) is None


def test_bumps():
    b = dashcam.Bumps()
    assert not any(b.feed(i * 1.0, s) for i, s in enumerate([1, 2, 5, 6, 3, 1] * 20))      # a rough road
    assert b.feed(200, 22) and not b.feed(210, 25) and b.feed(300, 25)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok ", name)
    print("dashcam tests: all passed")
