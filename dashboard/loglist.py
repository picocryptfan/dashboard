"""The logbook for a radio's page ("takes-log" in radio-connector/design.md): call, band, mode and grid, nothing else, and only where the owner switched it on."""
import json

ADD_MOST = 200          # more new ones at once than this: the whole list


def lines(rows, room):
    """The rows in parts that fit into so many bytes."""
    part, size = [], 0
    for r in rows:
        n = len(json.dumps(r, separators=(",", ":")).encode()) + 1
        if part and size + n > room:
            yield part
            part, size = [], 0
        part.append(r)
        size += n
    yield part


class Teller:
    """What one radio's program was told. update() gives the messages it still needs."""
    def __init__(self):
        self.proc, self.sent, self.count = None, None, 0

    def update(self, proc, on, marks, longest):
        """proc: the running program; on: whether the switch is on; marks: the set of the logbook."""
        if proc is not self.proc:               # a new start knows nothing
            self.proc, self.sent = proc, None
        if not on:
            told, self.sent = self.sent is not None, None
            return [{"type": "log", "contacts": [], "off": True}] if told else []
        if marks == self.sent:
            return []
        self.count += 1
        new = marks - self.sent if self.sent is not None and self.sent <= marks else None
        self.sent = set(marks)
        if new and len(new) <= ADD_MOST:
            return [{"type": "log", "count": self.count, "add": sorted(map(list, new))}]
        parts = list(lines(sorted(map(list, marks)), longest - 200))
        return [{"type": "log", "count": self.count, "part": i + 1, "of": len(parts), "contacts": p} for i, p in enumerate(parts)]
