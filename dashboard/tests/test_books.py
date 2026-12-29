"""The catalogue of books, the user's own documents and files: all in a throwaway home, without internet."""
import os
import sys
import tempfile
import zipfile

os.environ["HOME"] = home = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import answers  # noqa: E402
import books  # noqa: E402
import owndocs  # noqa: E402
import packs  # noqa: E402

bad = 0


def ok(what, yes):
    global bad
    bad += not yes
    print("ok  " if yes else "FAIL", what)


def fails(what, fn, *a, word=""):
    try:
        fn(*a)
        ok(what, False)
    except (ValueError, OSError) as e:
        ok(f"{what}: {e}", word in str(e))


ENTRY = """<entry><title>{t}</title><summary>s &lt;b&gt;</summary><name>{n}</name><flavour>{f}</flavour><dc:issued>2026-01-02T00:00:00Z</dc:issued>
<link rel="http://opds-spec.org/acquisition/open-access" type="application/x-zim" href="{u}" length="{s}"/></entry>"""
os.makedirs(books.CACHE)
with open(f"{books.CACHE}/fra.xml", "w") as f:
    f.write('<feed xmlns="http://www.w3.org/2005/Atom" xmlns:dc="http://purl.org/dc/terms/">' + "".join(ENTRY.format(**x) for x in (
        dict(t="Pokemon", n="pokepedia_fr_all", f="maxi", u="https://lb.download.kiwix.org/zim/other/pokepedia_fr_all_maxi_2026-10.zim", s=5),
        dict(t="Medecine", n="wikipedia_fr_medicine", f="nopic", u="https://lb.download.kiwix.org/zim/w/wikipedia_fr_medicine_nopic_2026-10.zim.meta4", s=7),
        dict(t="Evil", n="evil", f="", u="https://evil.example/zim/evil_2026-10.zim", s=7),
        dict(t="Evil2", n="evil2", f="", u="https://lb.download.kiwix.org/zim/w/..%2Fx.zim", s=7))) + "</feed>")
c = books.catalogue("fra")
ok("only books from the library itself, the useful ones first", [b["name"] for b in c] == ["wikipedia_fr_medicine", "pokepedia_fr_all"])
ok("the address without .meta4", c[0]["url"].endswith("2026-10.zim") and c[0]["title"] == "Medecine, without pictures")
ok("searching", len(books.matching(c, "poke")) == 1 and len(books.matching(c, "")) == 2)
fails("no such language", books.catalogue, "../x")
fails("a foreign address isn't fetched", books.get, "https://evil.example/a.zim", print, lambda n: None, word="Kiwix")
os.makedirs(books.FOLDER)
open(f"{books.FOLDER}/wikipedia_fr_medicine_nopic_2025-01.zim", "w").close()
ok("an older date counts as here", books.have(c[0]["file"]) and not books.have(c[1]["file"]))

inn = tempfile.mkdtemp()


def file(name, data):
    p = f"{inn}/{name}"
    with open(p, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode())
    return p


p = file("Pump manual.txt", "Close the seacock before the impeller comes out.\n" * 40 + "<script>alert(1)</script>")
packs.get_file(p)
ok("the user's file stays", os.path.exists(p))
hit = owndocs.search(["impeller", "seacock"])
ok("a document is found by its words", hit and hit[0]["title"] == "Pump manual")
with open(f"{owndocs.FOLDER}/words/Pump manual.txt.html") as f:
    ok("nothing in it can run", "<script>" not in f.read())
packs.get_file(p)
ok("taken in twice, it is there once", len(owndocs.all_()) == 1)
ok("Ask uses it", any(d["title"].startswith("Pump manual") for d in answers.from_own("how do I change the impeller")))
with zipfile.ZipFile(f"{inn}/b.epub", "w") as z:
    z.writestr("c.xhtml", "<p>Une amarre résistante</p>")
packs.get_file(f"{inn}/b.epub")
ok("accents don't matter", bool(owndocs.search(["resistante"])))
fails("a locked chart", packs.get_file, file("x.oesu", b"\1\2" * 99), word="locked")
fails("S-57", packs.get_file, file("CA1.000", b"\1\2" * 99), word="S-57")
fails("a picture", packs.get_file, file("x.jpg", b"\xff\xd8" * 99))
fails("a broken PDF", packs.get_file, file("x.pdf", b"%PDF-1.4 no"), word="PDF")
fails("an empty document", packs.get_file, file("x.txt", b"  \n"), word="no words")
os.makedirs(f"{inn}/none")
fails("an empty folder", packs.get_file, f"{inn}/none", word="nothing")
fails("names stay in the folder", owndocs.add, file("y.txt", b"abc"), "../../y.exe")
owndocs.add(f"{inn}/y.txt", "../../..//evil.txt")
ok("no way out of the folder", not os.path.exists(f"{home}/evil.txt") and os.path.exists(f"{owndocs.FOLDER}/evil.txt"))
print("all fine" if not bad else f"{bad} FAILED")
sys.exit(bool(bad))
