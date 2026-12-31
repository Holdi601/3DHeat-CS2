"""
A demo cut at its full packets into small demos.

The demo parser reads the whole file for every call, whatever ticks it is asked for, and holds what it hands over in
memory: all properties of a long match took ~150 to 400 calls of a whole pass each, most of an hour a map on one core.
The game writes everything anew into a full packet once a minute, so its header, its sign-on frames and the frames from
one full packet to the next are a demo of their own, a few megabytes long, that the parser reads in a tenth of a second.
"""

from __future__ import annotations

import mmap
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .stream import _snappy, fields

MAGIC = b"PBDEMS2\0"
STOP, PACKET, FULL_PACKET = 0, 7, 13
BASELINES = b"instancebaseline"
_COMPRESSED = 64


@dataclass
class Piece:
    """The frames from one full packet to the tick after the next one (or the demo's end), full packets left out: two
    pieces share the tick after the later one's full packet, told once by the frames that led to it and once by the full
    packet itself (`keep.read_props` says why that matters)."""

    first: int  # its first tick with values: the one after its full packet's
    last: int  # its last tick
    full: tuple[int, int]  # where its full packet's frame lies in the file
    spans: list[tuple[int, int]]  # where its other frames lie


def _varint(b, i: int) -> tuple[int, int]:
    r = s = 0
    while True:
        c = b[i]
        i += 1
        r |= (c & 127) << s
        if c < 128:
            return r, i
        s += 7


def _bytes(v: int) -> bytes:
    out = bytearray()
    while v > 127:
        out.append(v & 127 | 128)
        v >>= 7
    out.append(v)
    return bytes(out)


def frame(kind: int, tick: int, data: bytes) -> bytes:
    return _bytes(kind) + _bytes(tick) + _bytes(len(data)) + data


def cut(b) -> tuple[int, list[Piece]]:
    """How long the demo's head is (everything before the first full packet), and its pieces; none where it is no
    demo or has fewer than two full packets."""
    if bytes(b[:8]) != MAGIC:
        return 0, []
    i, n = 16, len(b)
    full: list[tuple[int, int, int]] = []  # tick, start and end of each full packet
    ends: list[int] = []  # per full packet, where the frames of the tick after it end
    last, end = 0, n
    try:
        while i < n:
            at = i
            kind, i = _varint(b, i)
            tick, i = _varint(b, i)
            size, i = _varint(b, i)
            if i + size > n:  # a demo cut off in the middle of a frame
                end = at
                break
            i += size
            if tick >= 1 << 31:  # before the first tick
                continue
            if len(ends) < len(full) and tick > full[-1][0] + 1:
                ends.append(at)
            if kind & ~_COMPRESSED == FULL_PACKET:
                full.append((tick, at, i))
            last = max(last, tick)
    except IndexError:
        pass
    if len(ends) < len(full):  # the demo ends right after its last full packet
        full.pop()
    if len(full) < 2 or any(z[0] - a[0] < 4 for a, z in zip(full, full[1:])):
        return 0, []
    out = [Piece(a[0] + 1, z[0] + 1, a[1:], [(a[2], z[1]), (z[2], e)]) for a, z, e in zip(full, full[1:], ends[1:])]
    out.append(Piece(full[-1][0] + 1, last, full[-1][1:], [(full[-1][2], end)]))
    return full[0][1], out


def _full(b) -> tuple[int, bytes, bytes]:
    """A full packet's frame: its tick, its string tables and its packet."""
    kind, i = _varint(b, 0)
    tick, i = _varint(b, i)
    _, i = _varint(b, i)
    data = bytes(b[i:])
    tables = packet = b""
    for number, _, value in fields(_snappy(data) if kind & _COMPRESSED else data):
        if number == 1:
            tables = value
        elif number == 2:
            packet = value
    return tick, tables, packet


def _tables(message: bytes) -> dict[bytes, list[bytes]]:
    """A string tables message by table name: each table's whole field, then its entries' (key, field) in order."""
    out = {}
    for number, _, table in fields(message):
        if number == 1:
            name = next((bytes(v) for n, _, v in fields(table) if n == 1), b"")
            out[name] = table
    return out


def _entries(table: bytes) -> dict[bytes, bytes]:
    out = {}
    for number, _, entry in fields(table):
        if number == 2:
            out[next((bytes(v) for n, _, v in fields(entry) if n == 1), b"")] = entry
    return out


def _field(number: int, data: bytes) -> bytes:
    return _bytes(number << 3 | 2) + _bytes(len(data)) + data


def string_tables(messages: list[bytes]) -> list[bytes]:
    """Each full packet's string tables made whole. The game writes a table into a full packet only when it changed since
    the one before, so a piece gets the last version of each. A new entity starts with its class's values from
    `instancebaseline`; the parser does not take a class added to it within a piece, so the classes that come later in
    the demo are there from the start (a class that is there already keeps the values it has at that time)."""
    versions = [_tables(m) for m in messages]
    every: dict[bytes, bytes] = {}
    for v in versions:
        for key, entry in _entries(v.get(BASELINES, b"")).items():
            every.setdefault(key, entry)
    out, now = [], {}
    for v in versions:
        now = {**now, **v}
        whole = b""
        for name, table in now.items():
            if name != BASELINES:
                whole += _field(1, table)
        mine = _entries(now.get(BASELINES, b""))
        entries = list(mine.values()) + [entry for key, entry in every.items() if key not in mine]
        if entries:
            whole += _field(1, _field(1, BASELINES) + b"".join(_field(2, entry) for entry in entries))
        out.append(whole)
    return out


def _opened(tick: int, tables: bytes, packet: bytes) -> bytes:
    """A full packet in two frames: one with its string tables alone, and an ordinary packet that brings every entity.
    The parser skips a full packet's entities when a property makes it read the demo in one go, and it reads string
    tables nowhere but in a full packet."""
    return frame(FULL_PACKET, tick, _field(1, tables)) + frame(PACKET, tick, packet)


@contextmanager
def files(path: str | Path):
    """The demo's pieces, and a function that writes one of them to a file of its own (the same file each time:
    use one before asking for the next)."""
    try:
        open(path, "rb").close()
    except OSError:
        yield [], None
        return
    with open(path, "rb") as f, tempfile.TemporaryDirectory(prefix="heat3d-cs2-") as tmp:
        try:
            b = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        except ValueError:  # an empty file
            yield [], None
            return
        try:
            head, found = cut(b)
            tables = dict(zip([p.first for p in found], string_tables([_full(b[p.full[0]:p.full[1]])[1] for p in found])))

            def write(p: Piece) -> str:
                out = Path(tmp) / f"{p.first}.dem"
                tick, _, packet = _full(b[p.full[0]:p.full[1]])
                for old in Path(tmp).iterdir():
                    try:
                        old.unlink()
                    except OSError:  # still held by the parser of the piece before (Windows)
                        pass
                with open(out, "wb") as o:
                    o.write(b[:head])
                    o.write(_opened(tick, tables[p.first], packet))
                    for at, end in p.spans:
                        o.write(b[at:end])
                    # The parser passes over a frame that ends where the file does.
                    o.write(frame(STOP, p.last, b""))
                return str(out)

            yield found, write
        finally:
            b.close()
