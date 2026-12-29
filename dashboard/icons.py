"""The dashboard's font and icons. Font: Barlow, drawn after road signs (Open Font License, see fonts/OFL.txt).
Icons: Material Symbols by Google (Apache License 2.0, see icons/LICENSE), one style everywhere.
They are a GTK icon theme (icons/Truck) and can also be drawn on the map. Code uses their short names: "anchor"."""
import ctypes
import math
import os
import re

import cairo

HERE = os.path.dirname(os.path.abspath(__file__))
FOLDER = os.path.join(HERE, "icons")
FONT = "Barlow"             # for everything but the names on the street map
try:                        # known to this program only; nothing has to be installed
    ctypes.CDLL("libfontconfig.so.1").FcConfigAppFontAddDir(None, os.path.join(HERE, "fonts").encode())
except (OSError, AttributeError):
    FONT = "sans"
# loaded once and kept: finding a font takes 2 ms, and cairo forgets it when no drawing uses it any more
_KEPT = [cairo.ToyFontFace(f, slant, weight) for f, slants in ((FONT, (0,)), ("Noto Sans", (0, 1)))
         for slant in slants for weight in (0, 1)]
_paths = {}
_signs = {}


def sym(name):
    """The name GTK knows it by."""
    return f"{name}-symbolic"


def install(display):
    """Use our icons in this program, also for what GTK draws itself (window buttons, arrows of drop-downs)."""
    from gi.repository import Gtk
    Gtk.IconTheme.get_for_display(display).add_search_path(FOLDER)
    s = Gtk.Settings.get_for_display(display)
    s.set_property("gtk-icon-theme-name", "Truck")
    s.set_property("gtk-font-name", f"{FONT} Medium 11")


def _path(name):
    if name not in _paths:
        import gi
        gi.require_version("Gsk", "4.0")
        from gi.repository import Gsk
        with open(f"{FOLDER}/Truck/symbolic/{sym(name)}.svg") as f:
            d = re.search(r' d="([^"]+)"', f.read()).group(1)
        cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_A8, 1, 1))
        Gsk.Path.parse(d).to_cairo(cr)
        _paths[name] = cr.copy_path()
    return _paths[name]


def sign(cr, name, x, y, r, rgb, edge=(1, 1, 1)):
    """A round sign with an icon, its middle at x, y. Drawn once for each look, and then only put in its place."""
    scale = cr.get_target().get_device_scale()[0]
    key = name, r, rgb, edge, scale
    if key not in _signs:
        half = r + 2
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, math.ceil(2 * half * scale), math.ceil(2 * half * scale))
        surf.set_device_scale(scale, scale)
        c = cairo.Context(surf)
        c.arc(half, half, r, 0, 2 * math.pi)
        c.set_source_rgba(*rgb, 0.97)
        c.fill_preserve()
        c.set_source_rgba(*edge, 0.95)
        c.set_line_width(2 if r > 8 else 1.4)
        c.stroke()
        draw(c, name, half, half, r * 1.4)
        _signs[key] = surf, half
    surf, half = _signs[key]
    cr.set_source_surface(surf, round((x - half) * scale) / scale, round((y - half) * scale) / scale)
    cr.paint()


def draw(cr, name, x, y, size=18, rgb=(1, 1, 1), halo=None):
    """Draw an icon with its middle at x, y. halo: colour of a thin edge around it, to stand out on a map."""
    path = _path(name)
    cr.save()
    cr.translate(x - size / 2, y - size / 2)
    cr.scale(size / 960, size / 960)
    cr.translate(0, 960)                    # the drawings go from 0,-960 to 960,0
    cr.new_path()
    cr.append_path(path)
    if halo:
        cr.set_source_rgba(*halo)
        cr.set_line_width(3 * 960 / size)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.stroke_preserve()
    cr.set_source_rgba(*rgb)
    cr.fill()
    cr.restore()
