"""A radio's own page: its folder and nothing else, only the names that were agreed to, and the colours of the rest of the dashboard."""
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import cm_ownpage as o  # noqa: E402
import look  # noqa: E402
import units  # noqa: E402

with tempfile.TemporaryDirectory() as top:
    root = os.path.join(top, "radio")
    os.makedirs(root + "/page")
    for f in ("radio/page/a b.html", "secret.txt", "radio/connector.py"):
        open(os.path.join(top, f), "w").close()
    os.symlink(top + "/secret.txt", root + "/page/link.txt")
    os.makedirs(top + "/radio-other")
    open(top + "/radio-other/x.html", "w").close()

    def there(path, host="radio"):
        return o.inside(root, f"radio-page://{host}/{path}", "radio")
    assert there("page/a%20b.html?x=1#y") == os.path.realpath(root + "/page/a b.html")
    for bad in ("../secret.txt", "..%2fsecret.txt", "%2e%2e/secret.txt", "page/link.txt", "../radio-other/x.html", "/etc/hostname", "", "page", "page/none.html", "page/%00"):
        assert there(bad) is None, bad
    assert there("page/a%20b.html", "other") is None

r = json.loads(o.rules("my-radio", ["maps.example.org", "bad name", "*", "a.b/.*", "Example.COM"]))
allowed = [x["trigger"]["url-filter"] for x in r[1:]]
assert r[0]["action"]["type"] == "block" and len(allowed) == 4, allowed


def ok(url):
    return any(re.match(a, url) for a in allowed)


assert ok("radio-page://my-radio/page/x.js") and ok("https://maps.example.org/a") and ok("wss://example.com:443/")
assert not any(map(ok, ("http://maps.example.org/", "https://maps.example.org.evil.net/", "https://evil.net/maps.example.org/", "radio-page://my-radio2/", "file:///etc/hostname", "https://mapsxexample.org/", "http://127.0.0.1:4532/")))

css = open(HERE + "/chart.css").read()
blocks = [dict(re.findall(r"--([a-z0-9-]+):(#[0-9A-Fa-f]{6})", b)) for b in re.findall(r"\{([^}]*--sheet:[^}]*)\}", css)[:2]]
assert [o.COLOURS["day"], o.COLOURS["night"]] == [{k: b[k] for k in o.COLOURS["day"]} for b in blocks], "other colours than chart.css"
units.use({"units": {"far": "mi", "height": "ft", "sea": "nm"}})
look.use("night")
assert '"night"' in o.dress() and '"mi ft nm"' in o.dress() and o.COLOURS["night"]["sheet"] in o.dress()
look.use("cards")
assert '"day"' in o.dress()
assert (o.plain(144 * 1024), o.plain(96 * 1024), o.plain(-1), o.plain(1)) == (2 / 3, 1, 1, 3)
print("own page tests: all passed")
