"""Library, Add: books for use without internet in any language, the user's own maps and documents, and the programs the dashboard
works with. books.py has the catalogue, packs.py gets and converts, programs.py knows the programs."""
import os
import threading

from gi.repository import Gio, GLib, Gtk

import books
import packs
import programs
import smallwin
import store
from cm_missing import MissingKey
from cm_radio import sheet
from page_downloads import gb
from ui import L, button, clear, hbox, keyboard_on_focus, steady, toggle_group, two_taps, vbox
from upright import Columns, Flow, across, not_on_phones, widths

ROWS = 5                    # of two books each


def found(folders, most=60, deep=3):
    """Files the dashboard can take in, in these folders, the newest first."""
    out = []
    for top in folders:
        for d, subs, files in os.walk(top):
            if d[len(top):].count("/") >= deep:
                subs[:] = []
            subs[:] = [s for s in subs if not s.startswith(".")][:60]
            for f in files:
                if not f.startswith(".") and os.path.splitext(f)[1].lower() in packs.ENDINGS and os.path.splitext(f)[1].lower() not in (".json", ".html", ".htm", ".gz", ".md"):
                    p = f"{d}/{f}"
                    try:
                        s = os.stat(p)
                        out.append((s.st_mtime, p, s.st_size))
                    except OSError:
                        pass
            if len(out) > 2000:
                break
    return [(p, n) for _t, p, n in sorted(out, reverse=True)[:most]]


def sticks():
    top = f"/run/media/{os.environ.get('USER', '')}"
    try:
        return [f"{top}/{d}" for d in os.listdir(top)]
    except OSError:
        return []


class AddPage(MissingKey):
    def build_add_page(self):
        self.ad_books, self.ad_at, self.ad_langs, self.ad_was, self.ad_files = [], 0, [], None, []
        self.ad_what = toggle_group([("books", "Books"), ("own", "Your own files"), ("programs", "Programs")], "books", lambda k: k and self.ad_show(k))
        self.ad_views = Gtk.Stack(vexpand=True, hexpand=True, vhomogeneous=False)
        self.ad_status = L("", "sm", wrap=False, ellipsize=3, hexpand=True)
        self.ad_stop = button("Stop", self.rg_stopped, "key small", None)
        # books
        self.ad_lang = Gtk.DropDown(model=Gtk.StringList.new(["English"]), enable_search=True, expression=Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"), search_match_mode=Gtk.StringFilterMatchMode.SUBSTRING)
        self.ad_lang.set_size_request(230, -1)
        self.ad_lang.connect("notify::selected", lambda *_: self.ad_lang_picked())
        self.ad_find = keyboard_on_focus(Gtk.SearchEntry(placeholder_text="Medicine, survival, repair, a city…", hexpand=True), self)
        widths(self.ad_find, -1, 190)
        self.ad_find.connect("search-changed", lambda *_: self.ad_list(0))
        self.ad_count = L("", "sm", wrap=False)
        self.ad_prev, self.ad_next = button("Back", lambda: self.ad_list(self.ad_at - 2 * ROWS), "key small"), button("More", lambda: self.ad_list(self.ad_at + 2 * ROWS), "key small")
        self.ad_grid = Gtk.Grid(column_spacing=32, column_homogeneous=True, vexpand=True, valign=Gtk.Align.START)
        self.ad_views.add_named(vbox(Flow(self.ad_lang, self.ad_find, self.ad_count, self.ad_prev, self.ad_next, spacing=10), self.ad_grid, spacing=8), "books")
        # own files
        self.ad_own = Gtk.Grid(column_spacing=32, column_homogeneous=True, vexpand=True, valign=Gtk.Align.START)
        self.ad_own_head = L("", "num s", wrap=False, hexpand=True)
        self.ad_views.add_named(vbox(
            Columns(vbox(L("Maps and charts: MBTiles, KAP, GeoTIFF. Tracks: GPX, KML, GeoJSON. Addresses: CSV. Books: ZIM.", "body"),
                      L("Documents: PDF, EPUB, Word, text. They are searched together with the books. The dashboard makes its own copy, your file stays as it is.", "body"), spacing=2, hexpand=True),
                 button("Choose a file", lambda: self.ad_choose(False), "key main"), button("A whole folder", lambda: self.ad_choose(True), "key"), spacing=10, phone_only=True),
            L("Charts locked to another program can't be opened here: Navionics, C-MAP, Garmin, o-charts, S-63.", "sm"),
            hbox(self.ad_own_head, button("Look again", self.ad_look, "key small", "refresh"), spacing=10), self.ad_own, spacing=10), "own")
        # programs
        self.ad_prog = Gtk.Grid(column_spacing=24, column_homogeneous=True, vexpand=True, valign=Gtk.Align.START)
        self.ad_views.add_named(vbox(L("The dashboard uses these programs of others. Take the ones for what you want to do. The system may ask for your password.", "sm"), self.ad_prog, spacing=8), "programs")
        GLib.timeout_add_seconds(3, steady(self.ad_tick))
        page = sheet(Flow(not_on_phones(L("Add to the library", "title", wrap=False, hexpand=True)), self.missing_key(lambda: f"Library, {self.ad_what.get_active_name()}", "book"), self.ad_what, spacing=12), self.ad_views, hbox(self.ad_status, self.ad_stop, spacing=12, height_request=42), spacing=10, vexpand=True)
        page.connect("map", lambda *_: self.ad_show(self.ad_what.get_active_name()))
        return page

    def ad_show(self, what):
        self.ad_views.set_visible_child_name(what)
        if what == "books" and not self.ad_langs:
            self.ad_load(None)
        elif what == "own":
            self.ad_look()
        elif what == "programs":
            self.ad_programs()

    @staticmethod
    def ad_row(title, line, end):
        end.set_valign(Gtk.Align.CENTER)
        end.set_size_request(104, -1)
        return hbox(vbox(L(title, "num s", wrap=False, ellipsize=3), L(line, "sm", wrap=False, ellipsize=3), spacing=0, hexpand=True, valign=Gtk.Align.CENTER), end, spacing=12, cls="setting low")

    # ------------------------------------------------------------------ books
    def ad_load(self, code):
        """The list of languages at first, then the books of one."""
        self.ad_count.set_text("Asking the Kiwix library")

        def work():
            try:
                langs = self.ad_langs or books.languages()
                pick = code or self.state.get("book_language") or "eng"
                got, wrong = books.catalogue(pick), None
            except (OSError, ValueError) as e:
                langs, pick, got, wrong = self.ad_langs, code, [], str(e)
            GLib.idle_add(done, langs, pick, got, wrong)

        def done(langs, pick, got, wrong):
            if wrong:
                self.ad_count.set_text(wrong[0].upper() + wrong[1:])
                return False
            self.ad_books = got
            if not self.ad_langs:
                names = Gtk.StringList.new([n for _c, n, _k in langs])
                self.ad_lang.set_model(names)
                self.ad_langs = langs
                self.ad_lang.set_selected(next((i for i, x in enumerate(langs) if x[0] == pick), 0))
            self.ad_list(0)
            return False
        threading.Thread(target=work, daemon=True).start()

    def ad_lang_picked(self):
        i = self.ad_lang.get_selected()
        if self.ad_langs and i < len(self.ad_langs) and self.ad_langs[i][0] != self.state.get("book_language", "eng"):
            self.state["book_language"] = self.ad_langs[i][0]
            self.ad_load(self.ad_langs[i][0])

    def ad_list(self, at):
        hits = books.matching(self.ad_books, self.ad_find.get_text())
        self.ad_at = at = max(0, min(at, max(0, len(hits) - 1) // (2 * ROWS) * 2 * ROWS))
        self.ad_count.set_text(f"{at + 1} to {min(len(hits), at + 2 * ROWS)} of {len(hits)}" if hits else "Nothing found")
        self.ad_prev.set_sensitive(at > 0)
        self.ad_next.set_sensitive(at + 2 * ROWS < len(hits))
        clear(self.ad_grid)
        q = packs.queue()
        for i, b in enumerate(hits[at:at + 2 * ROWS]):
            if books.have(b["file"]):
                end = L("Saved", "num s", wrap=False, xalign=0.5)
            elif ["book", b["url"]] in q:
                end = L("Coming" if q[0] == ["book", b["url"]] else "Waiting", "num s", wrap=False, xalign=0.5)
            else:
                end = button("Get", None, "key small")
                if b["size"] > 1e9:
                    two_taps(end, "Sure?", lambda u=b["url"]: self.ad_job(["book", u]))
                else:
                    end.connect("clicked", lambda _b, u=b["url"]: self.ad_job(["book", u]))
            self.ad_grid.attach(self.ad_row(b["title"], f"{gb(b['size'])}. {b['about']}", end), i % across(2, 1), i // across(2, 1), 1, 1)

    # ------------------------------------------------------------------ own files
    def ad_look(self):
        def work():
            on = sticks()
            files = found(on + [d for d in (os.path.expanduser("~/Downloads"),) if os.path.isdir(d)])
            GLib.idle_add(done, files, len(on))

        def done(files, on):
            self.ad_files = files
            self.ad_own_head.set_text(("Found on the stick and in Downloads" if on else "Found in Downloads. Put in a stick, and what is on it shows here too") if files else "Nothing found in Downloads or on a stick")
            self.ad_own_list()
            return False
        threading.Thread(target=work, daemon=True).start()

    def ad_own_list(self):
        clear(self.ad_own)
        q = packs.queue()
        for i, (p, size) in enumerate(self.ad_files[:10]):
            end = L("Coming", "num s", wrap=False, xalign=0.5) if ["file", p] in q else button("Take in", lambda p=p: self.ad_job(["file", p]), "key small")
            self.ad_own.attach(self.ad_row(os.path.basename(p), f"{gb(size)}, {os.path.basename(os.path.dirname(p))}", end), i % across(2, 1), i // across(2, 1), 1, 1)

    def ad_choose(self, folder):
        d = Gtk.FileDialog(title="A folder with maps or documents" if folder else "A map, a chart, a track or a document", modal=True)
        start = next((x for x in (*sticks(), os.path.expanduser("~/Downloads")) if os.path.isdir(x)), os.path.expanduser("~"))
        d.set_initial_folder(Gio.File.new_for_path(start))

        def done(dlg, res):
            try:
                f = (dlg.select_folder_finish if folder else dlg.open_finish)(res)
            except GLib.Error:                          # closed without choosing
                return
            if f and f.get_path():
                self.ad_job(["file", f.get_path()])
        (d.select_folder if folder else d.open)(self.win, smallwin.asking(), done)

    # ------------------------------------------------------------------ programs
    def ad_programs(self):
        clear(self.ad_prog)
        for i, p in enumerate(programs.ALL):
            if programs.here(p):
                end = L("Here", "num s", wrap=False, xalign=0.5)
            else:
                end = button("Install", None, "key small")
                two_taps(end, "Sure?", lambda p=p: self.ad_install(p))
            self.ad_prog.attach(self.ad_row(p[0], p[1], end), i % across(3, 1), i // across(3, 1), 1, 1)

    def ad_install(self, p):
        if self.testing:
            self.toast(f"Test: {programs.way(p)}")
            return
        self.toast(f"Installing {p[0]}")

        def work():
            wrong = programs.get(p)
            GLib.idle_add(lambda: (self.toast(wrong or f"{p[0]} is here now"), self.ad_programs(), False)[-1])
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ the queue is the one of Downloads
    def ad_job(self, job):
        if self.testing:
            self.toast(f"Test: {job}")
            return
        packs.add(job)
        self.toast("Added to the downloads")
        self.ad_again()

    def ad_again(self):
        what = self.ad_what.get_active_name()
        if what == "books":
            self.ad_list(self.ad_at)
        elif what == "own":
            self.ad_own_list()

    def ad_tick(self):
        if not self.ad_status.get_mapped():
            return True
        q = packs.queue()
        self.ad_stop.set_visible(bool(q))
        self.ad_status.set_text((store.read_line(packs.STATUS) or "Nothing is being taken in") + (f"  ({len(q) - 1} waiting)" if len(q) > 1 else ""))
        if self.ad_was is not None and len(q) != self.ad_was:
            self.map.renderer.look_again()
            self.refresh_docs()
            self.ad_again()
        self.ad_was = len(q)
        return True
