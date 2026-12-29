"""Many map tiles from one request: ask the map server (WMS) for one big picture and cut the tiles out of it here.

The Canadian government's servers shut a visitor out after too many requests (see govpace.py).
A picture of 16 x 16 tiles is one request instead of 256. It is the same map at the same scale, and names that small
tiles repeat are written once. Used by the map downloads and feeds.py ("Save marine charts").
"""
import http.client
import io
import socket
import urllib.parse
import urllib.request

import numpy as np
from PIL import Image

import govpace
from geo import tile_bbox_3857
from store import UA

TILE = 256


def blocks(keys, n):
    """The tiles (z, x, y) in groups that each fit in one picture of n x n tiles, in the order first needed."""
    out = {}
    for z, x, y in keys:
        out.setdefault((z, x // n, y // n), []).append((z, x, y))
    return list(out.values())


def answers(url):
    """Can the server be reached at all? (Not when it has shut us out.)"""
    try:
        u = urllib.parse.urlsplit(url)
        socket.create_connection((u.hostname, u.port or (443 if u.scheme == "https" else 80)), timeout=12).close()
        return True
    except OSError:
        return False


def get(url, keys, timeout=90, urgent=False, pace=True):
    """{(z, x, y): picture} for one block of tiles, from the smallest picture that has them all. url has {bbox}, {w}
    and {h} to fill in. urgent: see govpace.turn(); pace=False: not one of the government's map servers. Raises OSError if the server doesn't answer with that picture."""
    z = keys[0][0]
    x0, x1 = min(k[1] for k in keys), max(k[1] for k in keys)
    y0, y1 = min(k[2] for k in keys), max(k[2] for k in keys)
    a, b = tile_bbox_3857(z, x0, y1), tile_bbox_3857(z, x1, y0)
    size = (x1 - x0 + 1) * TILE, (y1 - y0 + 1) * TILE
    url = url.format(bbox=f"{a[0]},{a[1]},{b[2]},{b[3]}", w=size[0], h=size[1])
    if pace:
        govpace.turn(urgent)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout) as r:
            data = r.read()
    except http.client.HTTPException as e:      # cut off halfway
        raise OSError(str(e)) from e
    try:
        im = Image.open(io.BytesIO(data))
        if im.size != size:
            raise ValueError(f"a picture of {im.size}, not {size}")
        im.load()                               # a picture that was cut short fails here
    except Exception as e:                      # Pillow raises all kinds of errors for damaged pictures
        raise OSError(f"the server didn't send the picture: {e}") from e
    im = im.convert("RGBA" if im.mode in ("RGBA", "LA", "P", "PA") else "RGB")
    out = {}
    for k in keys:
        px, py = (k[1] - x0) * TILE, (k[2] - y0) * TILE
        out[k] = im.crop((px, py, px + TILE, py + TILE))
    return out


def png(tile):
    """The tile as a PNG file, every pixel exactly the same; with a colour table if it has few colours (smaller)."""
    out = io.BytesIO()
    rgba = tile.convert("RGBA")
    if rgba.getcolors(TILE):
        colours, index = np.unique(np.frombuffer(rgba.tobytes(), "<u4"), return_inverse=True)
        table = colours.view(np.uint8).reshape(-1, 4)
        small = Image.fromarray(index.reshape(TILE, TILE).astype(np.uint8))
        small.putpalette(table[:, :3].tobytes())
        small.save(out, "PNG", optimize=True, transparency=table[:, 3].tobytes())
    else:
        rgba.save(out, "PNG", optimize=True)
    return out.getvalue()


def jpeg(tile, quality=80):
    out = io.BytesIO()
    tile.convert("RGB").save(out, "JPEG", quality=quality, optimize=True)
    return out.getvalue()
