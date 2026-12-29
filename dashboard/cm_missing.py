"""The key "Something missing?" on the pages where things are fetched, and "Report a problem" at the version. missing.py writes the request, crashnote.py its
technical part."""
import threading

from gi.repository import Gdk, GLib, Gtk

import crashnote
import feeds
import missing
import update
from ui import L, button, hbox, keyboard_on_focus, toggle_group, typing_popover, vbox
from upright import widths


class MissingKey:
    def screen_words(self):
        """"1920x1200 at 1.5", for whoever reads about a problem"""
        m = next(iter(Gdk.Display.get_default().get_monitors()), None)
        if not m:
            return None
        g, k = m.get_geometry(), m.get_scale() if hasattr(m, "get_scale") else m.get_scale_factor()
        return f"{g.width * k:.0f}x{g.height * k:.0f} at {k:g}"

    def missing_key(self, where, kind="region", word="Something missing?"):
        """where: the page as the reader of the request should know it, or a function that says it."""
        kinds, details = list(missing.KINDS.items()), {"text": ""}
        what = {"kind": kind}
        rows = [toggle_group(kinds[i:i + 3], kind if kind in dict(kinds[i:i + 3]) else None, lambda k, i=i: k and picked(k, i)) for i in (0, 3)]
        rows[0 if kind not in dict(kinds[:3]) else 1].set_active(Gtk.INVALID_LIST_POSITION)            # one choice over both rows
        words = keyboard_on_focus(Gtk.Entry(placeholder_text="What would you like to have here?", hexpand=True, max_length=600), self)
        link = keyboard_on_focus(Gtk.Entry(placeholder_text="Do you know where to get it? An address, if you like", hexpand=True, max_length=300), self)
        note, waiting = L("", "sm"), button("", lambda: go_on(), "key small")

        def picked(k, i):
            what["kind"] = k
            rows[1 - i // 3].set_active(Gtk.INVALID_LIST_POSITION)
            wrong()

        def wrong():
            """With a problem the technical details go along, unless the person doesn't want that."""
            it = what["kind"] == "wrong"
            tech.set_visible(it)
            ask.set_label("Report it" if it else "Ask for it")
            words.set_placeholder_text("What happened, and what did you do before?" if it else "What would you like to have here?")
            link.set_visible(not it)
            if it and not details["text"]:
                details["text"] = " "
                screen = self.screen_words()

                def work():                     # it reads all our files once: about two seconds
                    text = crashnote.report(update.mine(), screen)
                    GLib.idle_add(lambda: (details.update(text=text), seen.set_text(text)) and False)
                threading.Thread(target=work, daemon=True).start()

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
                note.set_text("Say in a few words what happened." if what["kind"] == "wrong" else "Say in a few words what is missing.")
                return
            bad = what["kind"] == "wrong"
            r = missing.keep(what["kind"], where() if callable(where) else where, words.get_text(), "" if bad else link.get_text(), details["text"].strip() if bad and along.get_active() else "")
            words.set_text("")
            link.set_text("")
            pop.popdown()
            show(r)
        words.connect("activate", send)
        steps, ask = Gtk.Stack(vhomogeneous=False, hhomogeneous=True), button("Ask for it", send, "key main")
        along = Gtk.Switch(active=True, valign=Gtk.Align.CENTER)
        tech = hbox(vbox(L("Technical details go along", "body", wrap=False), L("Version, system, screen, and where the last errors happened.", "sm"), spacing=0, hexpand=True),
                    button("Read them", lambda: steps.set_visible_child_name("details"), "key small"), along, spacing=12)
        seen = L("", "sm", selectable=False)
        steps.add_named(vbox(hbox(button("Back", lambda: steps.set_visible_child_name("form"), "key small", "arrow_back"), L("Technical details", "head", wrap=False), spacing=12), seen,
                             L("This and what you write yourself is all. Nothing you typed elsewhere is in it, and no places, names or call signs.", "sm"), spacing=10), "details")
        steps.add_named(vbox(L(word, "head", wrap=False), *rows, words, link, tech, note, hbox(waiting, Gtk.Box(hexpand=True), ask, spacing=10),
                                  spacing=10), "form")
        steps.set_visible_child_name("form")
        pop = typing_popover(vbox(widths(steps, 520, 330), margin_top=12, margin_bottom=12, margin_start=12, margin_end=12))
        pop.connect("map", fresh)
        pop.connect("map", lambda *_: (steps.set_visible_child_name("form"), wrong()))
        pop.steps, pop.word = steps, word
        key = Gtk.MenuButton(popover=pop, css_classes=["key", "small"], valign=Gtk.Align.CENTER, child=L(word, wrap=False))
        self.cm_missing_pops = [*getattr(self, "cm_missing_pops", []), pop]
        return key
