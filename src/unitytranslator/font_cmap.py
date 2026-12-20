"""Bounded, read-only character-map reader for untrusted TrueType/OpenType font files.

Only the sfnt header, the table directory, ``maxp`` and the chosen Unicode ``cmap``
subtable are read. Font bytes are data: nothing is rendered, hinted or executed, and
no third-party font library is used. Every malformed or oversized input becomes a
result with a fixed reason code; no ``Exception`` escapes ``read_font``.

The Unicode subtable is chosen in the order of fontTools ``getBestCmap``: (3,10),
(0,6), (0,4), (3,1), (0,3), (0,2), (0,1), (0,0). A glyph mapped by the table may still
be blank; this reader reports character-map coverage, not rendering.
"""

import struct
from array import array
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Literal

MAX_FILE_BYTES = 256 * 1024 * 1024
MAX_COLLECTION_FONTS = 64
MAX_FACES_CHECKED = 16
MAX_TABLES = 256
MAX_CMAP_BYTES = 16 * 1024 * 1024
MAX_CMAP_TOTAL = 32 * 1024 * 1024
MAX_ENCODING_RECORDS = 64
MAX_GROUPS = 262_144
MAX_CODEPOINT = 0x10FFFF
PREFERENCES = ((3, 10), (0, 6), (0, 4), (3, 1), (0, 3), (0, 2), (0, 1), (0, 0))
REASONS = frozenset({
    "signature", "unsupported_container", "collection", "table_directory", "table_bounds",
    "limit", "cmap_bounds", "cmap_order", "truncated", "io",
    "no_cmap", "no_unicode_cmap", "unsupported_cmap", "last_resort_cmap",
})
_U32 = "I" if array("I").itemsize == 4 else "L"  # 4 bytes on supported platforms
ReadAt = Callable[[int, int], bytes]


class _Bad(Exception):
    """A fixed reason code; never carries font-supplied text."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _array(kind: str, raw: bytes) -> "array[int]":
    values = array(kind)
    values.frombytes(raw)
    if values.itemsize > 1 and struct.pack("=H", 1) == b"\x01\x00":
        values.byteswap()  # The sfnt format is big-endian.
    return values


@dataclass(frozen=True)
class FaceCoverage:
    """The Unicode character map of one face, held as compact validated arrays."""

    index: int
    status: Literal["read", "unknown"]
    reason: str | None = None
    cmap: str | None = None  # "platform/encoding/format"
    glyphs: int | None = None  # maxp numGlyphs; None when the table is absent
    _format: int = 0
    # Non-empty segments or groups with ascending ends: format 4 keeps idDelta in
    # _values and the byte address of the first glyph index in _addresses (0: none);
    # format 12 keeps the start glyph in _values.
    _starts: "array[int]" = field(default_factory=lambda: array("H"), repr=False)
    _ends: "array[int]" = field(default_factory=lambda: array("H"), repr=False)
    _values: "array[int]" = field(default_factory=lambda: array("H"), repr=False)
    _addresses: "array[int]" = field(default_factory=lambda: array(_U32), repr=False)
    _words: bytes = field(default=b"", repr=False)
    _first: int = 0

    def _glyph(self, segment: int, codepoint: int) -> int:
        if self._format == 4:
            address = self._addresses[segment]
            if address == 0:
                return (codepoint + self._values[segment]) & 0xFFFF
            at = address + 2 * (codepoint - self._starts[segment])
            glyph = int.from_bytes(self._words[at:at + 2], "big")
            return (glyph + self._values[segment]) & 0xFFFF if glyph else 0
        if self._format == 12:
            return self._values[segment] + codepoint - self._starts[segment]
        at = 2 * (codepoint - self._first) if self._format == 6 else codepoint
        size = 2 if self._format == 6 else 1
        return int.from_bytes(self._words[at:at + size], "big")

    def _present(self, glyph: int) -> bool:
        return glyph != 0 and (self.glyphs is None or glyph < self.glyphs)

    def missing(self, needed: Sequence[int]) -> list[int]:
        """Code points of ascending ``needed`` that this face does not map to a glyph.

        One merge walk over the needed code points and the validated segments. Only a
        face with status ``read`` has a character map; callers check the status first.
        """
        absent = []
        if self._format in (0, 6):
            limit = len(self._words) // (2 if self._format == 6 else 1)
            for codepoint in needed:
                position = codepoint - self._first
                if not (0 <= position < limit and self._present(self._glyph(0, codepoint))):
                    absent.append(codepoint)
            return absent
        segment, count = 0, len(self._ends)
        for codepoint in needed:
            while segment < count and self._ends[segment] < codepoint:
                segment += 1
            if not (
                segment < count and self._starts[segment] <= codepoint
                and self._present(self._glyph(segment, codepoint))
            ):
                absent.append(codepoint)
        return absent


@dataclass(frozen=True)
class FontRead:
    status: Literal["read", "unreadable", "unknown"]
    reason: str | None
    faces: tuple[FaceCoverage, ...] = ()
    faces_total: int = 0


class _Reader:
    def __init__(self, read_at: ReadAt, size: int):
        self.read_at = read_at
        self.size = size
        self.cmap_total = 0
        self.subtables: dict[tuple[int, int], FaceCoverage] = {}

    def read(self, offset: int, length: int) -> bytes:
        if offset < 0 or length < 0 or offset + length > self.size:
            raise _Bad("truncated")
        raw = self.read_at(offset, length)
        if not isinstance(raw, bytes) or len(raw) != length:
            raise _Bad("truncated")
        return raw

    def u16(self, raw: bytes, at: int) -> int:
        if at + 2 > len(raw):
            raise _Bad("truncated")
        return int.from_bytes(raw[at:at + 2], "big")

    def u32(self, raw: bytes, at: int) -> int:
        if at + 4 > len(raw):
            raise _Bad("truncated")
        return int.from_bytes(raw[at:at + 4], "big")

    def faces(self) -> tuple[list[int], int]:
        header = self.read(0, 12)
        tag = header[:4]
        if tag in (b"wOFF", b"wOF2"):
            raise _Bad("unsupported_container")
        if tag in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
            return [0], 1
        if tag != b"ttcf":
            raise _Bad("signature")
        if self.u16(header, 4) not in (1, 2):
            raise _Bad("collection")
        count = self.u32(header, 8)
        if not 1 <= count <= MAX_COLLECTION_FONTS:
            raise _Bad("collection")
        checked = min(count, MAX_FACES_CHECKED)
        table = self.read(12, 4 * checked)
        offsets = [self.u32(table, 4 * i) for i in range(checked)]
        if any(offset < 12 or offset + 12 > self.size for offset in offsets):
            raise _Bad("collection")
        return offsets, count

    def face(self, index: int, offset: int) -> FaceCoverage:
        header = self.read(offset, 12)
        if header[:4] not in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
            raise _Bad("signature")
        count = self.u16(header, 4)
        if not 1 <= count <= MAX_TABLES:
            raise _Bad("table_directory")
        directory = self.read(offset + 12, 16 * count)
        tables: dict[bytes, tuple[int, int]] = {}
        for i in range(count):
            tag = directory[16 * i:16 * i + 4]
            if tag in tables:
                raise _Bad("table_directory")
            tables[tag] = (self.u32(directory, 16 * i + 8), self.u32(directory, 16 * i + 12))
        for tag in (b"cmap", b"maxp"):
            if tag in tables and sum(tables[tag]) > self.size:
                raise _Bad("table_bounds")
        glyphs = None
        if b"maxp" in tables and tables[b"maxp"][1] >= 6:
            glyphs = self.u16(self.read(tables[b"maxp"][0], 6), 4)
        if b"cmap" not in tables:
            return FaceCoverage(index, "unknown", "no_cmap", glyphs=glyphs)
        start, length = tables[b"cmap"]
        if length > MAX_CMAP_BYTES:
            raise _Bad("limit")
        if length < 4:
            raise _Bad("cmap_bounds")
        head = self.read(start, 4)
        records = self.u16(head, 2)
        if records > MAX_ENCODING_RECORDS or 4 + 8 * records > length:
            raise _Bad("cmap_bounds")
        listing = self.read(start + 4, 8 * records)
        found: dict[tuple[int, int], int] = {}
        for i in range(records):
            key = (self.u16(listing, 8 * i), self.u16(listing, 8 * i + 2))
            sub = self.u32(listing, 8 * i + 4)
            if sub + 4 > length:
                raise _Bad("cmap_bounds")
            found.setdefault(key, sub)
        chosen = next((key for key in PREFERENCES if key in found), None)
        if chosen is None:
            return FaceCoverage(index, "unknown", "no_unicode_cmap", glyphs=glyphs)
        sub = found[chosen]
        cache = self.subtables.get((start + sub, length - sub))
        if cache is None:
            cache = self.subtable(start + sub, length - sub)
            self.subtables[(start + sub, length - sub)] = cache
        label = f"{chosen[0]}/{chosen[1]}/{cache._format}" if cache.status == "read" else None
        return FaceCoverage(
            index, cache.status, cache.reason, label, glyphs, cache._format, cache._starts,
            cache._ends, cache._values, cache._addresses, cache._words, cache._first,
        )

    def take(self, offset: int, length: int) -> bytes:
        self.cmap_total += length
        if self.cmap_total > MAX_CMAP_TOTAL:
            raise _Bad("limit")
        return self.read(offset, length)

    def subtable(self, offset: int, available: int) -> FaceCoverage:
        """Validate one subtable; ``available`` is the bounds-checked cmap table end."""
        kind = self.u16(self.read(offset, 2), 0)
        if kind == 13:
            return FaceCoverage(0, "unknown", "last_resort_cmap")
        if kind == 4:
            return self.format4(offset, available)
        if kind == 12:
            return self.format12(offset, available)
        if kind == 6:
            head = self.read(offset, 10)
            first, entries = self.u16(head, 6), self.u16(head, 8)
            if first + entries > 0x10000 or 10 + 2 * entries > available:
                raise _Bad("cmap_bounds")
            return FaceCoverage(0, "read", _format=6, _first=first,
                                _words=self.take(offset + 10, 2 * entries))
        if kind == 0:
            if 262 > available:
                raise _Bad("cmap_bounds")
            return FaceCoverage(0, "read", _format=0, _words=self.take(offset + 6, 256))
        return FaceCoverage(0, "unknown", "unsupported_cmap")

    def format4(self, offset: int, available: int) -> FaceCoverage:
        # The u16 length is often wrong in large fonts; the cmap table end bounds it.
        if available < 16:
            raise _Bad("cmap_bounds")
        head = self.read(offset, 14)
        doubled = self.u16(head, 6)
        if doubled < 2 or doubled % 2:
            raise _Bad("cmap_bounds")
        segments = doubled // 2
        if 16 + 8 * segments > available:
            raise _Bad("cmap_bounds")
        words = self.take(offset, available - available % 2)
        ends = _array("H", words[14:14 + doubled])
        starts = _array("H", words[16 + doubled:16 + 2 * doubled])
        deltas = _array("H", words[16 + 2 * doubled:16 + 3 * doubled])
        ranges = _array("H", words[16 + 3 * doubled:16 + 4 * doubled])
        base = 16 + 3 * doubled
        kept_starts, kept_ends, kept_deltas = array("H"), array("H"), array("H")
        addresses = array(_U32)
        previous_end = previous_start = -1
        for i in range(segments):
            start, end = starts[i], ends[i]
            if end <= previous_end:
                raise _Bad("cmap_order")
            previous_end = end
            if start > end or (start == end == 0xFFFF and i == segments - 1):
                continue  # An empty segment or the final 0xFFFF sentinel maps nothing.
            if start < previous_start:
                raise _Bad("cmap_order")
            previous_start = start
            address = 0
            if ranges[i]:
                address = base + 2 * i + ranges[i]
                if address % 2 or address + 2 * (end - start) + 2 > len(words):
                    raise _Bad("cmap_bounds")
            kept_starts.append(start)
            kept_ends.append(end)
            kept_deltas.append(deltas[i])
            addresses.append(address)
        return FaceCoverage(0, "read", _format=4, _starts=kept_starts, _ends=kept_ends,
                            _values=kept_deltas, _addresses=addresses, _words=words)

    def format12(self, offset: int, available: int) -> FaceCoverage:
        head = self.read(offset, 16)
        length, groups = self.u32(head, 4), self.u32(head, 12)
        if groups > MAX_GROUPS:
            raise _Bad("limit")
        if length > available or 16 + 12 * groups > min(length, available):
            raise _Bad("cmap_bounds")
        values = _array(_U32, self.take(offset + 16, 12 * groups))
        starts, ends, glyphs = values[0::3], values[1::3], values[2::3]
        previous = -1
        for i in range(groups):
            if not previous < starts[i] <= ends[i] <= MAX_CODEPOINT:
                raise _Bad("cmap_order")
            previous = ends[i]
        return FaceCoverage(0, "read", _format=12, _starts=starts, _ends=ends, _values=glyphs)


def read_font(read_at: ReadAt, size: int) -> FontRead:
    """Read the Unicode character maps of up to ``MAX_FACES_CHECKED`` faces.

    ``read_at(offset, length)`` must return exactly ``length`` bytes. Malformed input
    yields ``unreadable``; a face without a usable Unicode map yields ``unknown``.
    Exception text is never copied into the result.
    """
    try:
        if type(size) is not int or size < 12:
            raise _Bad("truncated")
        if size > MAX_FILE_BYTES:
            raise _Bad("limit")
        reader = _Reader(read_at, size)
        offsets, total = reader.faces()
        faces = []
        for index, offset in enumerate(offsets):
            faces.append(reader.face(index, offset))
    except _Bad as bad:
        return FontRead("unreadable", bad.reason)
    except OSError:
        return FontRead("unreadable", "io")
    except (MemoryError, RecursionError, OverflowError):
        return FontRead("unreadable", "limit")
    except (ValueError, struct.error, IndexError, TypeError):
        return FontRead("unreadable", "truncated")
    readable = [face for face in faces if face.status == "read"]
    if not readable:
        return FontRead("unknown", faces[0].reason, tuple(faces), total)
    return FontRead("read", None, tuple(faces), total)


def read_bytes(raw: bytes) -> FontRead:
    """``read_font`` over bytes already in memory, such as a bounded archive member."""
    view = memoryview(raw)
    return read_font(lambda offset, length: bytes(view[offset:offset + length]), len(raw))
