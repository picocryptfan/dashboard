"""A newer version: found, fetched, put in, and the way back. Everything in folders of its own, nothing from the internet."""
import io
import json
import os
import sys
import tarfile
import tempfile

HOME = tempfile.mkdtemp()
os.environ["HOME"] = HOME
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import rescue  # noqa: E402
import update  # noqa: E402


def release(tag, draft=False):
    return {"tag_name": tag, "draft": draft, "body": "What is new", "published_at": "2026-12-28T00:00:00Z"}


def test_order():
    vs = ["0.1.0-alpha.3", "0.1.0-beta.2", "0.1.0-beta.10", "0.1.0-rc.1", "0.1.0", "0.1.1", "0.2.0-beta.1", "1.0.0"]
    assert sorted(vs[::-1], key=update.order) == vs
    assert update.order("nonsense") == () and update.order("v1.2.3") == update.order("1.2.3")


def test_newer():
    def get(url, _most):
        assert url.startswith("https://api.github.com/repos/")
        return json.dumps([release("v0.1.0-beta.1"), release("v0.1.0-beta.10"), release("v0.1.0-beta.9"), release("v9.0.0", True), release("test")]).encode()
    assert update.newer("0.1.0-beta.1", get)["version"] == "0.1.0-beta.10"
    assert update.newer("0.1.0-beta.10", get) is None
    assert update.newer("0.0.9", get) is None, "a finished version isn't offered a beta"


def packed(version, install="", bad=None, extra=()):
    """A release as GitHub packs it."""
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w:gz") as t:
        for name, text in {"install.sh": install or f'set -e\nmkdir -p "{HOME}/live"; cp -r "$(dirname "$0")"/dashboard/. "{HOME}/live/"\necho "asked: $1, $NO_START"\n',
                           "dashboard/gridsquare.py": bad or f"print('{version}')\n", "dashboard/VERSION": version + "\n", **dict(extra)}.items():
            i = tarfile.TarInfo(name if name.startswith("..") else f"dashboard-{version}/{name}")
            i.size = len(text.encode())
            t.addfile(i, io.BytesIO(text.encode()))
    return b.getvalue()


def live(version):
    os.makedirs(f"{HOME}/live", exist_ok=True)
    for f, text in (("VERSION", version), ("gridsquare.py", f"print('{version}')\n"), ("only_old.py", "")):
        with open(f"{HOME}/live/{f}", "w") as o:
            o.write(text)


def refused(what, *a):
    try:
        update.fetch(*a)
    except Exception as e:
        return e
    raise AssertionError(what)


def test_put_in_and_back():
    here, before = f"{HOME}/live", f"{HOME}/before"
    live("0.1.0")
    for f in ("voices/one.onnx", "models/big.bin", "sounds/voices/ding.wav"):
        os.makedirs(os.path.dirname(f"{here}/{f}"), exist_ok=True)
        with open(f"{here}/{f}", "w") as o:
            o.write("sound")
    r = {"version": "0.2.0", "url": "x"}
    top = update.fetch(r, lambda *_: packed("0.2.0", extra=[("dashboard/only_new.py", "")]))
    said = update.put_in(top, here, before)
    assert "asked: --without-tabkeys, 1" in said and update.mine(here) == "0.2.0" and update.earlier(before) == "0.1.0"
    assert not os.path.exists(update.WORK), "tidied up"
    assert not os.path.exists(f"{before}/voices") and not os.path.exists(f"{before}/models") and os.path.exists(f"{before}/sounds/voices/ding.wav"), "what was downloaded isn't kept twice"
    rescue.back(here, before)
    assert os.path.exists(f"{here}/voices/one.onnx") and os.path.exists(f"{here}/models/big.bin")
    assert update.mine(here) == "0.1.0" and not os.path.exists(f"{here}/only_new.py") and os.path.exists(f"{here}/only_old.py")


def test_an_installer_that_stops():
    here, before = f"{HOME}/live", f"{HOME}/before"
    live("0.1.0")
    top = update.fetch({"version": "0.2.0", "url": "x"}, lambda *_: packed("0.2.0", install=f'echo broken > "{HOME}/live/gridsquare.py"; echo "The dashboard needs: numpy"; exit 1\n'))
    try:
        update.put_in(top, here, before)
        raise AssertionError("must say that it failed")
    except RuntimeError as e:
        assert "needs: numpy" in str(e)
    assert update.mine(here) == "0.1.0" and "0.1.0" in open(f"{here}/gridsquare.py").read(), "the old one again"


def test_refused():
    r = {"version": "0.2.0", "url": "x"}
    refused("another version inside", r, lambda *_: packed("0.3.0"))
    refused("a program that Python can't read", r, lambda *_: packed("0.2.0", bad="def (:\n"))
    refused("no archive", r, lambda *_: b"<html>sorry</html>")
    refused("a file outside the folder", r, lambda *_: packed("0.2.0", extra=[("../../outside.txt", "x")]))
    assert not os.path.exists(f"{HOME}/.cache/gridsquare/outside.txt") and not os.path.exists(f"{HOME}/.cache/outside.txt")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok ", name)
    print("update tests: all passed")
