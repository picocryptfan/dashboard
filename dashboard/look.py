"""The colours by day and by night, for what is drawn or coloured by hand. chart.css has the same for GTK's own parts."""
import cairo

TABLES = {
    "day": {"ink": "#0E1518", "ink2": "#3C484E", "caution": "#7A4B00", "alarm": "#C1001F", "live": "#00693A", "info": "#0A5A9C", "course": "#B0006A", "on": "#FFFFFF"},
    "night": {"ink": "#D3DADB", "ink2": "#93A1A6", "caution": "#F0AA1E", "alarm": "#FF7A7F", "live": "#4CC38A", "info": "#6DB2E8", "course": "#FF5FAE", "on": "#0E1518"}}
now = "night"


def use(name):
    global now
    now = name


def text(name):
    """A colour for text, as #rrggbb."""
    return TABLES[now][name]


def rgb(name):
    c = text(name)
    return tuple(int(c[i:i + 2], 16) / 255 for i in (1, 3, 5))


def bold(cr, size, heavy=True):
    cr.select_font_face("Barlow Semi Condensed", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if heavy else cairo.FONT_WEIGHT_NORMAL)
    cr.set_font_size(size)


def write(cr, t, x, y, col, size=15, heavy=True, align=0.5):
    """Text in a drawing. align: 0 starts at x, 0.5 is centred on it, 1 ends there."""
    bold(cr, size, heavy)
    cr.set_source_rgb(*col)
    cr.move_to(x - cr.text_extents(t).x_advance * align, y)
    cr.show_text(t)
