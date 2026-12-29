"""What is made for one region only: a home area of one's own for the map downloads, coast stations, sharper aerial pictures. None of it
is needed. It lies in regional_data.py beside this file, if there is one, under the names that are asked for with get()."""
try:
    import regional_data as _own
except ImportError:
    _own = None


def get(name, default):
    return getattr(_own, name, default)
