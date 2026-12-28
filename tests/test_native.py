# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The compiled tag reader gives what ezdxf's gives, or nothing at all."""
import io
import os

import ezdxf
import pytest
from ezdxf.lldxf.tagger import ascii_tags_loader, tag_compiler
from ezdxf.lldxf.tags import Tags, group_tags
from ezdxf.lldxf.types import DXFBinaryTag, DXFTag, DXFVertex

from core import native
from core.encoding import read_dxf

compiled = pytest.mark.skipif(native.library() is None,
                              reason="native/build.sh has not been run")


def by_python(data: bytes, encoding: str) -> list:
    stream = io.TextIOWrapper(io.BytesIO(data), encoding=encoding,
                              errors="surrogateescape")
    return list(group_tags(tag_compiler(ascii_tags_loader(stream))))


def spelled(groups) -> list:
    """Every tag with its class and its value's own: 1, 1.0 and True differ."""
    return [(type(g), [(type(t), t.code, type(t.value), repr(t.value)) for t in g])
            for g in groups]


def rows(*pairs, end="\n") -> bytes:
    return "".join(f"{c}{end}{v}{end}" for c, v in pairs).encode("cp1252")


def a_drawing(version="R2018"):
    doc = ezdxf.new(version, setup=True)
    msp = doc.modelspace()
    msp.add_line((0.1, -2e-7, 3), (1e22, 5, 6), dxfattribs={"layer": "CAÑERÍAS"})
    if version == "R12":
        msp.add_polyline2d([(0, 0), (3, 4)])
        return doc
    msp.add_lwpolyline([(0, 0, .5, .5, 1), (3, 4)], dxfattribs={"color": 1})
    msp.add_mtext("Nº 45 ½ {\\fArial;x}  ").set_xdata("ACAD", [(1000, " x "), (1010, (1, 2, 3)),
                                                              (1071, -7)])
    msp.add_text("espacios al final   ")
    msp.add_hatch().paths.add_polyline_path([(0, 0), (1, 0), (1, 1)])
    return doc


@compiled
@pytest.mark.parametrize("version, encoding", [("R12", "cp1252"), ("R2000", "cp1252"),
                                               ("R2018", "utf-8")])
def test_a_drawing_gives_the_same_tags(tmp_path, version, encoding):
    path = tmp_path / "a.dxf"
    a_drawing(version).saveas(path)
    data = path.read_bytes()
    groups = native.dxf_tag_groups(data, encoding)
    assert groups and spelled(groups) == spelled(by_python(data, encoding))
    # and with the line ends of the other system
    crlf = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    assert spelled(native.dxf_tag_groups(crlf, encoding)) == spelled(groups)


@compiled
@pytest.mark.parametrize("data, encoding", [
    (rows((0, "LINE"), (10, "1"), (20, " 2.5 "), (30, "-3E2"), (0, "EOF"), (0, "X")), "cp1252"),
    # a 2D point, its next tag structural, a binary chunk, a comment inside
    (rows((0, "A"), (10, "1"), (999, "hi"), (20, "2"), (0, "B"), (310, "00fF"), (0, "EOF")),
     "cp1252"),
    (rows((1, "before"), (0, " SPACED "), (70, " +5"), (40, ".5"), (290, "1")), "cp1252"),
    (rows((0, "A"), (1, "\u2026\x0b\x1c"), (1, ""), (5, "2F")), "cp1252"),
    (b"0\nA\n1\n\x81\xc3\n1\nno end", "utf-8"),           # not UTF-8 at all
    (b"0\nA\n1\n\x81 caf\xe9", "cp1252"),                  # 81: not in cp1252
    (b"0\nA\n1\n\x93\xfa\x96\x7b\n0\nEOF\n", "cp932"),
    (b"0\nA\n8\n", "cp1252"),                              # a code and no value
    (b"", "cp1252"),
])
def test_corner_cases_give_the_same_tags(data, encoding):
    groups = native.dxf_tag_groups(data, encoding)
    assert groups is not None
    assert spelled(groups) == spelled(by_python(data, encoding))


@compiled
@pytest.mark.parametrize("data", [
    rows((0, "A"), ("x", "1")), rows((0, "A"), (70, "1.0")), rows((0, "A"), (40, "nan")),
    rows((0, "A"), (40, "1_0")), rows((0, "A"), (40, "")), rows((0, "A"), (10, "1"), (30, "1")),
    rows((0, "A"), (10, "1"), (20, "1")), rows((0, "A"), (310, "0")), rows((0, "A"), (-5, "1")),
    rows((0, "A"), (90, "9" * 30)), b"0\nA\rB\n", rows((0, "A"), (5000, "x")),
])
def test_anything_odd_is_left_to_python(data):
    assert native.dxf_tag_groups(data, "cp1252") is None


@compiled
def test_every_byte_of_a_picture_and_no_wrong_digit():
    every = bytes(range(256))
    good = b"0\nA\n310\n%b\n310\n%b\n" % (every.hex().encode(),
                                          every.hex().upper().encode())
    (tags,) = native.dxf_tag_groups(good, "cp1252")
    assert [t.value for t in tags[1:]] == [every, every]
    for wrong in set(every) - set(b"0123456789abcdefABCDEF\n\r"):
        line = b"00" * 60 + bytes([wrong]) + b"0"
        assert native.dxf_tag_groups(b"0\nA\n310\n" + line + b"\n", "latin-1") is None, wrong


@compiled
def test_text_seen_often_is_kept_once():
    data = rows((0, "LINE"), (8, "WALLS"), (0, "LINE"), (8, "WALLS"))
    first, second = native.dxf_tag_groups(data, "cp1252")
    assert first[1].value is second[1].value


@compiled
def test_nothing_leaks():
    """Read, drop, and every object is gone: counted, not weighed."""
    import gc

    data = rows((0, "A"), (10, "1.5"), (20, "2"), (5, "ABC"), (310, "00"), (0, "EOF")) * 50
    kinds = (DXFTag, DXFVertex, DXFBinaryTag, Tags)

    def alive():
        gc.collect()
        return sum(type(o) in kinds for o in gc.get_objects())

    before = alive()
    groups = native.dxf_tag_groups(data, "cp1252")
    assert alive() > before
    del groups
    assert native.dxf_tag_groups(data + b"0\nA\nx\n", "cp1252") is not None   # past EOF
    assert native.dxf_tag_groups(b"0\nA\n1\nB\nx\nx\n", "cp1252") is None     # gives up midway
    assert alive() == before


@pytest.mark.parametrize("version", ["R2000", "R2018"])
@pytest.mark.parametrize("escaped", [False, True])
def test_a_file_opens_the_same_with_and_without_the_library(
        tmp_path, monkeypatch, version, escaped):
    doc = a_drawing(version)
    if escaped:
        doc.modelspace().add_text("Ω 日本")       # \\U+xxxx in an R2000 file
    path = tmp_path / "a.dxf"
    doc.saveas(path)

    def content(d):
        return d.filename, d.encoding, d.dxfversion, [
            (str(e), e.dxfattribs()) for e in d.entitydb.values()]

    ours = content(read_dxf(path))
    monkeypatch.setattr(native, "_library", None)
    assert ours == content(read_dxf(path))


def test_a_broken_file_raises_what_it_always_raised(tmp_path, monkeypatch):
    path = tmp_path / "a.dxf"
    a_drawing().saveas(path)
    whole = path.read_bytes()
    for damage in (whole[:len(whole) // 2], b"not a drawing\n", whole.replace(b"ENDSEC", b"X")):
        path.write_bytes(damage)
        raised = []
        for library in (native.library(), None):
            monkeypatch.setattr(native, "_library", library)
            with pytest.raises(Exception) as caught:
                read_dxf(path)
            raised.append((type(caught.value), str(caught.value)))
        assert raised[0] == raised[1]


def test_the_library_is_optional(tmp_path, monkeypatch):
    monkeypatch.setattr(native, "library_path", lambda: tmp_path / "none.so")
    assert native._load() is None
    (tmp_path / "none.so").write_bytes(b"not a library")
    assert native._load() is None
    monkeypatch.setitem(os.environ, "INGECAD_NATIVE", "0")
    assert native._load() is None


# -- entities the library finishes by itself ---------------------------------

HEAD = [(0, "SECTION"), (2, "HEADER"), (9, "$ACADVER"), (1, "AC1015"), (0, "ENDSEC"),
        (0, "SECTION"), (2, "ENTITIES")]
TAIL = [(0, "ENDSEC"), (0, "EOF")]
LINE = [(0, "LINE"), (5, "A1"), (330, "1F"), (100, "AcDbEntity"), (8, "MURO"), (62, 3),
        (100, "AcDbLine"), (10, 1), (20, 2), (30, 3), (11, 4), (21, 5), (31, 6)]
POLY = [(0, "LWPOLYLINE"), (5, "A2"), (330, "1F"), (100, "AcDbEntity"), (8, "MURO"),
        (100, "AcDbPolyline"), (90, 2), (70, 1), (43, 0.5),
        (10, 1), (20, 2), (40, 0.1), (41, 0.2), (42, -1), (10, 3), (20, 4), (210, 0),
        (220, 0), (230, -1)]


def _with(entity, after, *extra):
    """``entity`` with tags put in after the first one of group ``after``."""
    at = [code for code, _ in entity].index(after) + 1
    return entity[:at] + list(extra) + entity[at:]


def _state(value):
    """All an object holds, types included."""
    import numpy as np

    if isinstance(value, np.ndarray):
        return str(value.dtype), value.shape, value.tolist(), value.flags.owndata
    if hasattr(value, "values") and hasattr(value, "VERTEX_SIZE"):
        return type(value), _state(value.values)
    if isinstance(value, (list, tuple)):
        return type(value), [_state(v) for v in value]
    if hasattr(value, "dxf"):
        return type(value), value.dxf.handle
    if hasattr(value, "data") and not isinstance(value, (str, bytes)):
        return type(value), _state(value.data)
    return type(value), repr(value) if " at 0x" not in repr(value) else ""


def _entities(data: bytes):
    doc = native.read_dxf(data, "cp1252")
    if doc is None:
        return None
    found = []
    for e in doc.entitydb.values():
        assert e.doc is doc and e.dxf._entity is e
        found.append((type(e), sorted((k, _state(v)) for k, v in vars(e.dxf).items()
                                      if k != "_entity"),
                      {k: _state(v) for k, v in vars(e).items() if k not in ("doc", "dxf")}))
    return found


def _both_ways(data: bytes, monkeypatch):
    """How many entities the library finished; they are ezdxf's own."""
    finished = []
    real = native._finished
    monkeypatch.setattr(native, "_finished",
                        lambda item, doc: finished.append(item) or real(item, doc))
    ours = _entities(data)
    monkeypatch.setattr(native, "_known", ())        # no plans: ezdxf loads them
    count = len(finished)
    theirs = _entities(data)
    assert ours == theirs and ours
    assert len(finished) == count
    return count


@compiled
def test_every_plain_type_is_the_entity_ezdxf_loads(tmp_path, monkeypatch):
    doc = ezdxf.new("R2000", setup=True)
    doc.blocks.new("B").add_line((0, 0), (1, 1))
    msp = doc.modelspace()
    look = {"layer": "Ñ", "color": 3, "linetype": "DASHED", "ltscale": 2.5,
            "true_color": 0x123456, "lineweight": 35, "invisible": 1}
    msp.add_line((1, 2, 3), (4, 5, 6), dxfattribs=look)
    msp.add_point((1, 2), dxfattribs=look)
    msp.add_circle((1, 2, 3), 4, dxfattribs={**look, "extrusion": (0, 0, -1)})
    msp.add_arc((1, 2), 4, 10, 200, dxfattribs={"thickness": 2})
    msp.add_ellipse((1, 2), (3, 0), 0.5)
    msp.add_text("Área 50 %%c", dxfattribs={"height": 2, "rotation": 30})
    msp.add_solid([(0, 0), (1, 0), (0, 1), (1, 1)])
    msp.add_trace([(0, 0), (1, 0), (0, 1), (1, 1)])
    msp.add_3dface([(0, 0), (1, 0), (0, 1), (1, 1)])
    msp.add_blockref("B", (5, 5), dxfattribs={"xscale": -2, "rotation": 45})
    msp.add_blockref("B", (5, 5)).add_attrib("T", "x", (1, 1))
    msp.add_polyline2d([(0, 0, 0.5), (3, 4, 0)], format="xyb", close=True)
    msp.add_polyline3d([(0, 0, 1), (3, 4, 5)])
    msp.add_polyface_mesh() if hasattr(msp, "add_polyface_mesh") else None
    msp.add_polymesh((3, 3))
    msp.add_lwpolyline([(0, 0, 0.1, 0.2, 1), (3, 4)], dxfattribs=look, close=True)
    path = tmp_path / "a.dxf"
    doc.saveas(path)
    finished = _both_ways(path.read_bytes(), monkeypatch)
    assert finished >= 15 and len(native._plans()) == 0      # both ways were taken


@compiled
@pytest.mark.parametrize("entity, plain", [
    (LINE, True),
    (_with(LINE, 8, (8, "OTRA"), (999, "comment")), True),            # the last one counts
    ([t for t in LINE if t[0] not in (30, 31)], True),                # points without z
    (_with(LINE, 5, (102, "{ACAD_REACTORS"), (330, "2A"), (102, "}")), False),
    (_with(LINE, 5, (102, "{ACAD_XDICTIONARY"), (360, "2A"), (102, "}")), False),
    (LINE + [(1001, "ACAD"), (1000, "x"), (1070, 5)], False),
    (LINE + [(101, "Embedded Object"), (70, 1)], False),
    ([t for t in LINE if t[0] != 5], False),                          # no handle
    ([t for t in LINE if t[0] != 330], True),                         # no owner
    (_with(LINE, 5, (5, "B7")), False),                               # two handles
    ([t for t in LINE if t[0] != 100], False),                        # as in R12
    (POLY, True),
    (_with(POLY, 100, (92, 4), (310, "00FF00FF")), False),            # a proxy graphic
    (_with(POLY, 100, (160, 4), (310, "00FF00FF")), False),
    (_with(POLY, 330, (67, 1)), False),                               # out of its subclass
    (_with(POLY, 90, (40, 9), (42, 9)), True),                        # before any point
    (_with(POLY, 90, (6, "CONTINUOUS")), False),                      # to be recovered
    (_with(POLY, 90, (91, 7)), False),                                # vertex identifiers
    ([t for t in POLY if t[0] not in (10, 20, 40, 41, 42)], False),   # no points
])
def test_what_is_not_plain_is_left_to_ezdxf(entity, plain, monkeypatch):
    data = rows(*HEAD, *entity, *TAIL)
    assert _both_ways(data, monkeypatch) == plain


@compiled
@pytest.mark.parametrize("head", [
    [(c, "AC1009" if v == "AC1015" else v) for c, v in HEAD],
    [t for t in HEAD if t[0] not in (9, 1)],                          # no version: R12
])
def test_an_r12_file_is_left_to_ezdxf(head, monkeypatch):
    assert _both_ways(rows(*head, *LINE, *TAIL), monkeypatch) == 0


@compiled
def test_a_header_after_the_entities_is_pythons_turn():
    data = rows(*HEAD, *LINE, (0, "ENDSEC"), *HEAD[:5], (0, "EOF"))
    assert native.dxf_tag_groups(data, "cp1252", native._plans()) is None
    assert native.dxf_tag_groups(data, "cp1252")


@compiled
def test_finished_entities_do_not_leak():
    import gc

    data = rows(*HEAD, *(LINE + POLY) * 50, *TAIL)
    plans = native._plans()
    native.dxf_tag_groups(data, "cp1252", plans)

    def counted():
        gc.collect()
        return [sys.getrefcount(o) for p in plans for o in (p[1], *(n[1] for n in p[2][0][1]))]

    import sys
    before = counted()
    blocks = sys.getallocatedblocks()
    for _ in range(5):
        items = native.dxf_tag_groups(data, "cp1252", plans)
        assert sum(type(i) is tuple for i in items) == 100
        del items
    assert counted() == before
    assert abs(sys.getallocatedblocks() - blocks) < 100
