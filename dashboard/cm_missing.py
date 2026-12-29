"""The key "Something missing?" on the pages where things are fetched. missing.py writes the request."""
from gi.repository import GLib, Gtk

import feeds
import missing
from ui import L, button, hbox, keyboard_on_focus, toggle_group, typing_popover, vbox


class MissingKey:
    def missing_key(self, where, kind="region"):
        """where: the page as the reader of the request should know it, or a function that says it."""
        kinds = list(missing.KINDS.items())
        what = {"kind": kind}
        rows = [toggle_group(kinds[i:i + 3], kind if kind in dict(kinds[i:i + 3]) else None, lambda k, i=i: k and picked(k, i)) for i in (0, 3)]
        rows[0 if kind not in dict(kinds[:3]) else 1].set_active(Gtk.INVALID_LIST_POSITION)            # one choice over both rows
        words = keyboard_on_focus(Gtk.Entry(placeholder_text="What would you like to have here?", hexpand=True, max_length=600), self)
        link = keyboard_on_focus(Gtk.Entry(placeholder_text="Do you know where to get it? An address, if you like", hexpand=True, max_length=300), self)
        note, waiting = L("", "sm"), button("", lambda: go_on(), "key small")

        def picked(k, i):
            what["kind"] = k
            rows[1 - i // 3].set_active(Gtk.INVALID_LIST_POSITION)

        def fresh(*_):
            n = len(missing.kept())
            waiting.set_visible(bool(n) and bool(missing.PROJECT))
            waiting.set_label(f"Open the {n} kept" if n > 1 else "Open the one kept")
            note.set_text("It opens as a request on the project's GitHub page, for you to check and send. Your position doesn't go along." if missing.PROJECT else
                          "The project has no page on GitHub yet. Your request is kept on this device until then." + (f" Kept so far: {n}." if n else ""))

        def show(r):
            url = missing.address(r)
            if not url or not feeds.Online.ok():
                self.toast("Kept. You can send it when there is internet" if url else "Kept until the project has its page")
                return False
            if self.testing:
                self.toast(f"Test: {url[:60]}")
                return True

            def opened(launcher, res):
                try:
                    launcher.launch_finish(res)
                    missing.done(r)
                except GLib.Error:                      # no browser: it stays kept
                    self.toast("No browser opened. The request is kept")
            Gtk.UriLauncher.new(url).launch(self.win, None, opened)
            return True

        def go_on():
            first = next(iter(missing.kept()), None)
            pop.popdown()
            if first:
                show(first)

        def send(*_):
            if len(words.get_text().strip()) < 3:
                note.set_text("Say in a few words what is missing.")
                return
            r = missing.keep(what["kind"], where() if callable(where) else where, words.get_text(), link.get_text())
            words.set_text("")
            link.set_text("")
            pop.popdown()
            show(r)
        words.connect("activate", send)
        pop = typing_popover(vbox(L("Something missing?", "head", wrap=False), *rows, words, link, note, hbox(waiting, Gtk.Box(hexpand=True), button("Ask for it", send, "key main"), spacing=10),
                                  spacing=10, width_request=520, margin_top=12, margin_bottom=12, margin_start=12, margin_end=12))
        pop.connect("map", fresh)
        key = Gtk.MenuButton(popover=pop, css_classes=["key", "small"], valign=Gtk.Align.CENTER, child=L("Something missing?", wrap=False))
        self.cm_missing_pops = [*getattr(self, "cm_missing_pops", []), pop]
        return key
