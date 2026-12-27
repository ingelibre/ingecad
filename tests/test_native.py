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
