"""Bounded character-map reader: synthetic fonts built with fontTools in tests only."""

import ast
import io
import random
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables._c_m_a_p import CmapSubtable
from fontTools.ttLib.ttCollection import TTCollection

from unitytranslator import font_cmap
from unitytranslator.font_cmap import REASONS, read_bytes, read_font

TURKISH = "çÇğĞıİöÖşŞüÜ"
ALL = range(0x30000)


def glyph_names(chars):
    return [".notdef", *[f"u{ord(c):05X}" for c in chars]]


def ttf(chars, *, unmapped="") -> bytes:
    """A TrueType font mapping ``chars``; ``unmapped`` code points map to .notdef."""
    builder = FontBuilder(1000, isTTF=True)
    order = glyph_names(chars)
    builder.setupGlyphOrder(order)
    mapping = {ord(c): f"u{ord(c):05X}" for c in chars}
    mapping.update({ord(c): ".notdef" for c in unmapped})
    builder.setupCharacterMap(mapping)
    glyphs = {}
    for name in order:
        pen = TTGlyphPen(None)
        if name != ".notdef":
            pen.moveTo((0, 0))
            pen.lineTo((500, 0))
            pen.lineTo((250, 700))
            pen.closePath()
        glyphs[name] = pen.glyph()
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics({name: (600, 0) for name in order})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "Synthetic", "styleName": "Regular"})
    builder.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
    builder.setupPost()
    stream = io.BytesIO()
    builder.save(stream)
    return stream.getvalue()


def otf(chars) -> bytes:
    """A CFF-flavoured OpenType font mapping ``chars``."""
    builder = FontBuilder(1000, isTTF=False)
    order = glyph_names(chars)
    builder.setupGlyphOrder(order)
    builder.setupCharacterMap({ord(c): f"u{ord(c):05X}" for c in chars})
    strings = {}
    for name in order:
        pen = T2CharStringPen(600, None)
        pen.moveTo((0, 0))
        pen.lineTo((500, 0))
        pen.lineTo((250, 700))
        pen.closePath()
        strings[name] = pen.getCharString()
    builder.setupCFF("Synthetic", {"FullName": "Synthetic"}, strings, {})
    builder.setupHorizontalMetrics({name: (600, 0) for name in order})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "Synthetic", "styleName": "Regular"})
    builder.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
    builder.setupPost()
    stream = io.BytesIO()
    builder.save(stream)
    return stream.getvalue()


def with_cmap(raw: bytes, tables) -> bytes:
    """Replace the cmap with ``(platform, encoding, format, mapping)`` subtables."""
    font = TTFont(io.BytesIO(raw))
    subtables = []
    for platform, encoding, kind, mapping in tables:
        table = CmapSubtable.newSubtable(kind)
        table.platformID, table.platEncID, table.language = platform, encoding, 0
        table.cmap = dict(mapping)
        if kind == 13:
            table.reserved, table.length, table.nGroups = 0, 0, 0
        subtables.append(table)
    font["cmap"].tables = subtables
    stream = io.BytesIO()
    font.save(stream)
    return stream.getvalue()


def collection(*fonts: bytes) -> bytes:
    built = TTCollection()
    built.fonts = [TTFont(io.BytesIO(raw)) for raw in fonts]
    stream = io.BytesIO()
    built.save(stream)
    return stream.getvalue()


def present(raw: bytes, face: int = 0) -> set[int]:
    result = read_bytes(raw)
    assert result.status == "read", result
    covered = result.faces[face]
    missing = set(covered.missing(list(ALL)))
    return set(ALL) - missing


def oracle(raw: bytes, face: int = 0) -> set[int]:
    """fontTools getBestCmap with the reader's rule: glyph id not 0 and below numGlyphs."""
    font = TTFont(io.BytesIO(raw), fontNumber=face)
    count = font["maxp"].numGlyphs
    best = font.getBestCmap()
    return {cp for cp, name in best.items() if 0 < font.getGlyphID(name) < count}


def table_offset(raw: bytes, tag: bytes, base: int = 0) -> int:
    count = struct.unpack(">H", raw[base + 4:base + 6])[0]
    for i in range(count):
        record = raw[base + 12 + 16 * i:base + 28 + 16 * i]
        if record[:4] == tag:
            return struct.unpack(">I", record[8:12])[0]
    raise AssertionError(tag)


def subtable(raw: bytes, key: tuple[int, int]) -> int:
    start = table_offset(raw, b"cmap")
    records = struct.unpack(">H", raw[start + 2:start + 4])[0]
    for i in range(records):
        at = start + 4 + 8 * i
        platform, encoding, offset = struct.unpack(">HHI", raw[at:at + 8])
        if (platform, encoding) == key:
            return start + offset
    raise AssertionError(key)


def test_truetype_format_4_and_12_match_the_oracle():
    raw = ttf("Aaçğİş" + "\U0001d538", unmapped="Ğ")
    result = read_bytes(raw)
    assert result.status == "read" and result.faces_total == 1
    assert result.faces[0].cmap == "3/10/12" and result.faces[0].glyphs == 8
    assert present(raw) == oracle(raw) == {ord(c) for c in "Aaçğİş\U0001d538"}
    best = TTFont(io.BytesIO(raw)).getBestCmap()
    bmp = with_cmap(raw, [(3, 1, 4, {k: v for k, v in best.items() if k <= 0xFFFF})])
    assert read_bytes(bmp).faces[0].cmap == "3/1/4"
    assert present(bmp) == oracle(bmp)
    # Consecutive code points with unordered glyph ids use idRangeOffset segments.
    ranged = ttf("acbğĞzyx")
    words = TTFont(io.BytesIO(ranged))["cmap"].getcmap(3, 1)
    assert read_bytes(ranged).faces[0].cmap == "3/1/4" and words.format == 4
    assert present(ranged) == oracle(ranged) == {ord(c) for c in "acbğĞzyx"}


def test_cff_opentype_and_collection_faces():
    raw = otf(TURKISH + "abc")
    assert present(raw) == oracle(raw) == {ord(c) for c in TURKISH + "abc"}
    pair = collection(ttf("abc" + TURKISH), ttf("abc"))
    result = read_bytes(pair)
    assert result.status == "read" and result.faces_total == 2 and len(result.faces) == 2
    assert present(pair, 0) == oracle(pair, 0)
    assert present(pair, 1) == oracle(pair, 1) == {ord(c) for c in "abc"}


def test_format_6_and_0_tables_and_glyph_bounds():
    raw = ttf("abcdef")
    names = {ord(c): f"u{ord(c):05X}" for c in "abcdef"}
    six = with_cmap(raw, [(3, 1, 6, {k: v for k, v in names.items() if k <= ord("d")})])
    assert read_bytes(six).faces[0].cmap == "3/1/6"
    assert present(six) == oracle(six) == {ord(c) for c in "abcd"}
    zero = with_cmap(raw, [(0, 3, 0, names)])
    assert read_bytes(zero).faces[0].cmap == "0/3/0"
    assert present(zero) == oracle(zero)
    # A glyph id at or past maxp.numGlyphs reads as missing.
    patched = bytearray(raw)
    maxp = table_offset(raw, b"maxp")
    patched[maxp + 4:maxp + 6] = struct.pack(">H", 4)
    assert present(bytes(patched)) == oracle(bytes(patched)) == {ord(c) for c in "abc"}


@pytest.mark.parametrize(("tables", "reason"), [
    ([(1, 0, 0, {ord("a"): "u00061"})], "no_unicode_cmap"),
    ([(3, 0, 4, {0xF061: "u00061"})], "no_unicode_cmap"),
    ([(0, 6, 13, {ord("a"): "u00061"}), (3, 1, 4, {ord("a"): "u00061"})], "last_resort_cmap"),
])
def test_mac_symbol_and_last_resort_maps_are_unknown(tables, reason):
    result = read_bytes(with_cmap(ttf("a"), tables))
    assert result.status == "unknown" and result.reason == reason


def test_format_4_quirks_are_read_like_a_tolerant_engine():
    raw = ttf("abcxyz")
    expected = {ord(c) for c in "abcxyz"}
    format4 = subtable(raw, (3, 1))
    short = bytearray(raw)
    short[format4 + 2:format4 + 4] = struct.pack(">H", 16)  # A truncated u16 length.
    assert present(bytes(short)) == expected
    empty = bytearray(raw)
    segments = struct.unpack(">H", raw[format4 + 6:format4 + 8])[0] // 2
    starts = format4 + 16 + 2 * segments
    end = struct.unpack(">H", raw[format4 + 14:format4 + 16])[0]
    empty[starts:starts + 2] = struct.pack(">H", end + 1)  # startCode > endCode: empty.
    assert present(bytes(empty)) == expected - set(range(end + 1))
    # A collection whose face offset is not four-byte aligned is still bounded and read.
    unaligned = bytearray(b"ttcf" + struct.pack(">HHII", 1, 0, 1, 18) + b"\0\0" + raw)
    tables = struct.unpack(">H", raw[4:6])[0]
    for i in range(tables):
        at = 18 + 12 + 16 * i + 8
        unaligned[at:at + 4] = struct.pack(">I", struct.unpack(">I", unaligned[at:at + 4])[0] + 18)
    assert present(bytes(unaligned)) == expected


def classify(raw: bytes):
    result = read_bytes(raw)
    assert result.status in ("read", "unreadable", "unknown")
    assert result.reason is None or result.reason in REASONS
    return result


def test_every_truncation_and_random_mutation_returns_a_fixed_result():
    raw = ttf("ab" + TURKISH)
    for size in range(len(raw)):
        classify(raw[:size])
    generator = random.Random(7)
    for _ in range(3000):
        mutated = bytearray(raw)
        for _ in range(generator.randint(1, 8)):
            mutated[generator.randrange(len(mutated))] = generator.randrange(256)
        result = classify(bytes(mutated))
        if result.status == "read":
            for face in result.faces:
                if face.status == "read":
                    face.missing(list(range(0, 0x400)))


def directory(raw: bytes, tag: bytes, *, offset=None, length=None) -> bytes:
    patched = bytearray(raw)
    count = struct.unpack(">H", raw[4:6])[0]
    for i in range(count):
        at = 12 + 16 * i
        if raw[at:at + 4] == tag:
            if offset is not None:
                patched[at + 8:at + 12] = struct.pack(">I", offset)
            if length is not None:
                patched[at + 12:at + 16] = struct.pack(">I", length)
    return bytes(patched)


def test_specific_malformed_inputs_have_fixed_reasons(tmp_path):
    raw = ttf("abc" + TURKISH)
    format4 = subtable(raw, (3, 1))
    odd = bytearray(raw)
    odd[format4 + 6:format4 + 8] = struct.pack(">H", 7)
    many = bytearray(raw)
    many[4:6] = struct.pack(">H", 65535)
    groups = ttf("a\U0001d538\U0001d539")
    format12 = subtable(groups, (3, 10))
    unsorted = bytearray(groups)
    first, second = format12 + 16, format12 + 28
    unsorted[first:first + 12], unsorted[second:second + 12] = (
        groups[second:second + 12], groups[first:first + 12],
    )
    huge_collection = b"ttcf" + struct.pack(">HHI", 1, 0, 10 ** 6) + b"\0" * 64
    cases = {
        "empty": (b"", "truncated"),
        "text": (b"This is a text file named like a font.\n" * 4, "signature"),
        "woff": (b"wOFF" + raw[4:], "unsupported_container"),
        "num_tables": (bytes(many), "table_directory"),
        "table_offset": (directory(raw, b"cmap", offset=len(raw) + 4), "table_bounds"),
        "cmap_cap": (directory(raw, b"cmap", length=font_cmap.MAX_CMAP_BYTES + 1), "table_bounds"),
        "collection": (huge_collection, "collection"),
        "odd_segments": (bytes(odd), "cmap_bounds"),
        "unsorted_groups": (bytes(unsorted), "cmap_order"),
    }
    for name, (value, reason) in cases.items():
        result = read_bytes(value)
        assert (result.status, result.reason) == ("unreadable", reason), name


def test_cmap_size_limit_and_io_errors(monkeypatch):
    raw = ttf("abc")
    monkeypatch.setattr(font_cmap, "MAX_CMAP_BYTES", 8)
    assert read_bytes(raw).reason == "limit"
    monkeypatch.undo()
    calls = []

    def failing(offset, length):
        calls.append(offset)
        if len(calls) > 2:
            raise OSError("locked by another process")
        return raw[offset:offset + length]

    result = read_font(failing, len(raw))
    assert (result.status, result.reason) == ("unreadable", "io")
    assert "locked" not in repr(result)
    assert read_font(lambda offset, length: raw[offset:offset + length], 10**12).reason == "limit"


def test_shared_collection_tables_are_read_once():
    raw = collection(ttf("abc"), ttf("abc"))
    reads = []

    def read_at(offset, length):
        reads.append((offset, length))
        return raw[offset:offset + length]

    result = read_font(read_at, len(raw))
    assert result.status == "read" and len(result.faces) == 2
    large = [item for item in reads if item[1] > 64]
    assert len(large) == len(set(large))


def test_runtime_modules_never_import_fonttools():
    root = Path(__file__).parents[1] / "src/unitytranslator"
    for name in ("font_cmap.py", "font_coverage.py"):
        tree = ast.parse((root / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert not any(a.name.split(".")[0] == "fontTools" for a in node.names)
            if isinstance(node, ast.ImportFrom):
                assert (node.module or "").split(".")[0] != "fontTools"
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "import unitytranslator.font_coverage, unitytranslator.font_cmap; "
        "print(any(m.split('.')[0] == 'fontTools' for m in sys.modules))"
    )
    output = subprocess.run(
        [sys.executable, "-I", "-c", code, str(root.parent)],
        capture_output=True, text=True, check=True,
    ).stdout
    assert output.strip() == "False"
