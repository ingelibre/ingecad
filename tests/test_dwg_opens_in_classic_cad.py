# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""What made the classic CAD refuse, or complain about, a DWG we had saved.

Judged in the classic CAD itself on real drawings (2026-12-28): a building
plan with parametric constraints did not open at all, and every numbered
block, associative hatch and true-colour layer was an error of its AUDIT."""
import ezdxf
import pytest
from ezdxf.entities import DXFClass
from ezdxf.lldxf.tags import Tags
from ezdxf.lldxf.types import dxftag

from core.document import Document
from core.encoding import write_dwg_intermediate
from formats.dwg_bridge import find_dwg2dxf, find_dxf2dwg, load_dwg

needs_libredwg = pytest.mark.skipif(
    find_dxf2dwg() is None or find_dwg2dxf() is None,
    reason="LibreDWG not available")


def _records(path):
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    out = []
    for i in range(0, len(lines) - 1, 2):
        pair = (int(lines[i]), lines[i + 1].strip())
        if pair[0] == 0:
            out.append([])
        out[-1].append(pair) if out else None
    return out


def _raw_object(doc, kind, owner, *tags):
    """An object of a class ezdxf only carries, as it comes from a file."""
    from ezdxf.entities import factory
    from ezdxf.lldxf.extendedtags import ExtendedTags

    handle = doc.entitydb.next_handle()
    entity = factory.load(ExtendedTags(Tags(
        [dxftag(0, kind), dxftag(5, handle), dxftag(330, owner)]
        + [dxftag(*t) for t in tags])), doc)
    doc.entitydb.add(entity)
    doc.objects.add_object(entity)
    return entity


def _with_constraints():
    doc = Document.new().doc
    line = doc.modelspace().add_line((0, 0), (10, 0))
    outer = doc.objects.add_dictionary(owner=doc.rootdict.dxf.handle)
    doc.rootdict["ACAD_ASSOCNETWORK"] = outer
    network = _raw_object(doc, "ACDBASSOCNETWORK", outer.dxf.handle,
                          (100, "AcDbAssocAction"), (90, 2))
    outer["ACAD_ASSOCNETWORK"] = network
    dependency = _raw_object(doc, "ACDBASSOCGEOMDEPENDENCY",
                             network.dxf.handle,
                             (100, "AcDbAssocDependency"), (90, 2))
    line.append_reactor_handle(dependency.dxf.handle)
    line.append_reactor_handle(doc.rootdict.dxf.handle)
    return doc, line, outer, network, dependency


def test_constraints_stay_out_of_the_file_and_in_the_drawing(tmp_path):
    doc, line, outer, network, dependency = _with_constraints()
    objects = [o.dxf.handle for o in doc.objects]
    reactors = line.get_reactors()

    out = tmp_path / "s.dxf"
    write_dwg_intermediate(doc, out)

    records = _records(out)
    assert not [r for r in records if r[0][1].startswith("ACDBASSOC")]
    # nothing in the file names them either, nor the dictionary they emptied
    gone = {o.dxf.handle for o in (outer, network, dependency)}
    assert not [(r[0], p) for r in records for p in r if p[1] in gone]
    written = next(r for r in records if r[0][1] == "LINE")
    assert (330, doc.rootdict.dxf.handle) in written      # its other reactor
    # the caller's drawing did not notice
    assert [o.dxf.handle for o in doc.objects] == objects
    assert doc.rootdict["ACAD_ASSOCNETWORK"] is outer
    assert outer["ACAD_ASSOCNETWORK"] is network
    assert line.get_reactors() == reactors


@pytest.mark.parametrize("colour, sign", [(256, 1), (-256, -1)])
def test_a_true_colour_layer_gets_a_colour_of_the_palette(
        tmp_path, colour, sign):
    doc = Document.new().doc
    doc.layers.add("HATCH", color=177).rgb = (255, 0, 0)
    # as LibreDWG hands it over: only a file can say it, ezdxf corrects it
    # when assigned
    given = tmp_path / "given.dxf"
    doc.saveas(given)
    text = given.read_text(encoding="utf-8")
    assert text.count("\n 62\n177\n") == 1
    given.write_text(text.replace("\n 62\n177\n", f"\n 62\n{colour}\n"),
                     encoding="utf-8")
    doc = ezdxf.readfile(given)
    layer = doc.layers.get("HATCH")
    assert layer.dxf.color == colour

    out = tmp_path / "s.dxf"
    write_dwg_intermediate(doc, out)

    written = next(r for r in _records(out)
                   if r[0][1] == "LAYER" and (2, "HATCH") in r)
    assert (62, str(sign)) in written                     # 1: red
    assert layer.dxf.color == colour and layer.rgb == (255, 0, 0)


@needs_libredwg
def test_a_numbered_block_is_flagged_anonymous(tmp_path):
    document = Document.new()
    doc = document.doc
    block = doc.blocks.new("*D12")
    block.add_line((0, 0), (1, 0))
    doc.blocks.new("DOOR").add_line((0, 0), (1, 0))
    doc.modelspace().add_blockref("*D12", (0, 0))
    doc.modelspace().add_blockref("DOOR", (5, 0))
    path = tmp_path / "s.dwg"
    document.save_as(path)

    loaded = load_dwg(path)
    back = getattr(loaded, "doc", loaded)
    assert back.blocks.get("*D12").block.dxf.flags & 1
    assert not back.blocks.get("DOOR").block.dxf.flags & 1
    assert [i.dxf.name for i in back.modelspace().query("INSERT")] == [
        "*D12", "DOOR"]
    assert len(back.blocks.get("*D12")) == 1


@needs_libredwg
def test_a_dynamic_block_grip_keeps_its_place(tmp_path):
    document = Document.new()
    doc = document.doc
    doc.classes.register(DXFClass.new(doc=doc, dxfattribs={
        "name": "BLOCKVISIBILITYGRIP",
        "cpp_class_name": "AcDbBlockVisibilityGrip",
        "app_name": "ObjectDBX Classes",
        "flags": 1153, "was_a_proxy": 0, "is_an_entity": 0}))
    _raw_object(
        doc, "BLOCKVISIBILITYGRIP", doc.rootdict.dxf.handle,
        (100, "AcDbEvalExpr"), (90, 2), (98, 33), (99, 197),
        (100, "AcDbBlockElement"), (300, "Grip"), (98, 33), (99, 197),
        (1071, 0),
        (100, "AcDbBlockGrip"), (91, 3), (92, 4),
        (1010, (1.5, -2.5, 0.0)), (280, 0), (93, -1),
        (100, "AcDbBlockVisibilityGrip"))
    path = tmp_path / "s.dwg"
    document.save_as(path)

    loaded = load_dwg(path)
    back = getattr(loaded, "doc", loaded)
    grips = [o for o in back.objects if o.dxftype() == "BLOCKVISIBILITYGRIP"]
    assert len(grips) == 1
    tags = [(t.code, t.value) for sub in grips[0].xtags.subclasses for t in sub]
    place = [v for c, v in tags if c in (1010, 1020, 1030)]
    flat = [n for v in place for n in (v if hasattr(v, "__iter__") else (v,))]
    assert flat[:2] == [1.5, -2.5]
    assert grips[0].xdata is None or not grips[0].xdata.data
