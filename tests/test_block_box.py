# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The box of a block is worked out once per definition, and the plain
polylines go into the indexes in one piece: both say what they said."""
import random
import struct

import ezdxf
import numpy as np
import pytest
from ezdxf import bbox

from core import block_box, plain_rows
from core.document import Document
from core.select import GeometryIndex, flatten_points
from core.snap import SnapEngine


def _asked(insert):
    box = bbox.extents([insert], fast=True)
    return (box.extmin.x, box.extmin.y, box.extmax.x, box.extmax.y)


@pytest.fixture
def plan():
    doc = ezdxf.new("R2018", setup=True)
    door = doc.blocks.new("DOOR", base_point=(1, 2))
    door.add_line((0, 0), (5, 0))
    door.add_arc((0, 0), 5, 10, 75)
    door.add_circle((9, 1), 2)
    door.add_circle((3, 3), 1, dxfattribs={"extrusion": (0, 0, -1)})
    door.add_lwpolyline([(0, 0, .4), (3, 1, 0), (4, 4, -.2)], format="xyb")
    door.add_lwpolyline([(1, 0), (3, 1), (4, 6)], dxfattribs={"extrusion": (0, 0, -1)})
    door.add_lwpolyline([(0, -4, .5, .5), (4, -4, .5, .5)])
    door.add_text("PUERTA", height=1.5, rotation=20).set_placement((2, 7))
    door.add_mtext("dos\\Plíneas", dxfattribs={"insert": (8, 8), "char_height": 1})
    door.add_attdef("T", (90, 90), "no se dibuja")
    plain = doc.blocks.new("PLAIN")
    plain.add_line((0, 0), (3, 1))
    plain.add_solid([(0, 0), (1, 0), (0, 4), (1, 5)])
    rnd = random.Random(2)
    for _ in range(60):
        plain.add_point((rnd.uniform(-4, 4), rnd.uniform(-4, 4)))
    sign = doc.blocks.new("SIGN")              # reads forward in a mirror too
    sign.add_mtext("dos\\Plíneas largas", dxfattribs={"insert": (8, 8), "char_height": 1})
    house = doc.blocks.new("HOUSE")
    house.add_blockref("DOOR", (20, 3), dxfattribs={"rotation": 33, "xscale": -1})
    house.add_blockref("PLAIN", (0, 9), dxfattribs={"xscale": 2, "yscale": .5})
    house.add_blockref("DOOR", (40, 3), dxfattribs={"xscale": 2, "yscale": .5})
    return Document(doc)


PLACES = [{}, {"rotation": 25}, {"xscale": -1}, {"yscale": -2, "xscale": 2, "zscale": 2, "rotation": 70},
          {"xscale": .1, "yscale": .1, "zscale": .1, "rotation": 200},
          {"extrusion": (0, 0, -1), "rotation": 15}]


@pytest.mark.parametrize("name", ["DOOR", "PLAIN", "SIGN", "HOUSE"])
@pytest.mark.parametrize("place", PLACES)
def test_the_box_is_the_one_ezdxf_gives(plan, name, place):
    insert = plan.doc.modelspace().add_blockref(name, (707000, 8254000), dxfattribs=place)
    box = block_box.insert_extents(insert)
    assert box is not None
    assert box == pytest.approx(_asked(insert), abs=1e-6)


def test_what_does_not_move_as_points_is_asked(plan):
    msp = plan.doc.modelspace()
    stretched = {"xscale": 3, "yscale": 1}
    assert block_box.insert_extents(msp.add_blockref("DOOR", (0, 0), dxfattribs=stretched)) is None
    plain = msp.add_blockref("PLAIN", (0, 0), dxfattribs={**stretched, "rotation": 30})
    assert block_box.insert_extents(plain) == pytest.approx(_asked(plain))
    tilted = msp.add_blockref("DOOR", (0, 0), dxfattribs={"extrusion": (0, 1, 1)})
    assert block_box.insert_extents(tilted) is None
    assert block_box.insert_extents(msp.add_blockref("NONE", (0, 0))) is None
    many = msp.add_blockref("DOOR", (0, 0), dxfattribs={"row_count": 3, "row_spacing": 50})
    assert block_box.insert_extents(many) is None
    # ... and the index still has a box for every one of them
    index = GeometryIndex(plan)
    index.pick((0, 0), 1)
    assert len(index.boxes_of([many.dxf.handle, tilted.dxf.handle, plain.dxf.handle])) == 3
    x0, y0, x1, y1 = index.boxes_of([many.dxf.handle])[0]
    assert y1 - y0 > 100


def test_a_leader_in_a_block_keeps_its_arrow(plan):
    note = plan.doc.blocks.new("NOTE")
    note.add_leader([(0, 0), (5, 5), (9, 5)])
    msp = plan.doc.modelspace()
    for scale in (1, 10):
        insert = msp.add_blockref("NOTE", (3, 3), dxfattribs={
            "rotation": 40, "xscale": scale, "yscale": scale, "zscale": scale})
        box = block_box.insert_extents(insert)
        assert (box is None) == (scale == 10)
        if box:
            assert box == pytest.approx(_asked(insert), abs=1e-6)


def test_the_attributes_count_and_a_loop_does_not_hang(plan):
    msp = plan.doc.modelspace()
    insert = msp.add_blockref("PLAIN", (0, 0))
    insert.add_attrib("T", "lejos", (50, 50))
    assert block_box.insert_extents(insert) == pytest.approx(_asked(insert))
    assert block_box.insert_extents(insert)[2] > 50
    plan.doc.blocks.new("LOOP").add_blockref("LOOP", (0, 0))
    assert block_box.insert_extents(msp.add_blockref("LOOP", (0, 0))) is None


def test_a_definition_is_walked_once_until_it_changes(plan, monkeypatch):
    walked = []
    real = block_box._points_of
    monkeypatch.setattr(block_box, "_points_of", lambda e: walked.append(e) or real(e))
    msp = plan.doc.modelspace()
    inserts = [msp.add_blockref("DOOR", (i, 0)) for i in range(50)]
    index = GeometryIndex(plan)
    index.pick((0, 0), 1)
    assert 0 < len(walked) < 12
    plan.doc.blocks.get("DOOR").add_line((0, 0), (500, 0))
    plan.blocks_revision += 1                  # what History does
    index.invalidate()
    index.pick((0, 0), 1)
    assert index.boxes_of([inserts[0].dxf.handle])[0][2] > 490


def _proxy(plan, chunks):
    entity = plan.doc.modelspace().new_entity("ACAD_PROXY_ENTITY", {})
    body = b"".join(struct.pack("<2L", len(d) + 8, t) + d for t, d in chunks)
    entity.proxy_graphic = struct.pack("<2L", len(body) + 8, len(chunks)) + body
    return entity


def _line(*points):
    return struct.pack("<L", len(points)) + b"".join(struct.pack("<3d", x, y, 0) for x, y in points)


def test_the_picture_of_a_proxy_is_measured_without_making_entities(plan, monkeypatch):
    circle = struct.pack("<3d d 3d", 50, 0, 0, 7, 0, 0, 1)
    move = np.eye(4); move[0, 3] = 1000.0
    fill = struct.pack("<L", 1)
    entity = _proxy(plan, [
        (6, _line((0, 0), (4, 9))), (32, _line((-3, 1), (2, 2)) + struct.pack("<3d", 0, 0, 1)),
        (20, fill), (6, _line((0, 0), (1, 1))), (7, _line((0, 0), (5, -8), (6, 0))),
        (2, circle), (6, _line((2, 2)))])
    assert block_box.proxy_extents(entity) == pytest.approx(_asked(entity))
    assert block_box.proxy_extents(entity) == pytest.approx((-3, -8, 57, 9))
    moved = _proxy(plan, [(29, move.tobytes()), (6, _line((0, 0), (4, 9))),
                          (31, b""), (6, _line((0, 0), (1, 1)))])
    assert block_box.proxy_extents(moved) == pytest.approx(_asked(moved))
    assert block_box.proxy_extents(moved)[2] == pytest.approx(1004)
    assert block_box.proxy_extents(_proxy(plan, [(6, b"\\x01")])) is None      # broken


def test_a_contour_line_has_the_points_of_its_path(plan, monkeypatch):
    msp = plan.doc.modelspace()
    rows = [(0, 0, 1), (0, 0, 1), (4, 1, 2), (4, 1, 9), (7, 7, 3)]
    lines = [msp.add_polyline3d(rows, close=c) for c in (False, True)]
    lines += [msp.add_polyline3d([(i, i % 7, 0) for i in range(2000)]),
              msp.add_polyline3d([(1, 1, 1)]), msp.add_polyline3d([(1, 1, 1)] * 3)]
    ours = [flatten_points(e) for e in lines]
    monkeypatch.setattr("core.select._straight_points", lambda e: None)
    theirs = [flatten_points(e) for e in lines]
    assert ours[3:] == theirs[3:] == [None, None]
    for a, b in zip(ours[:3], theirs):
        assert np.allclose(a, b) and len(a) == len(b)


def test_plain_polylines_keep_their_place(plan, monkeypatch):
    msp = plan.doc.modelspace()
    for i in range(12):
        msp.add_line((i, 0), (i, 5))
        msp.add_lwpolyline([(i, 0), (i, 5), (i + 1, 5)], close=bool(i % 2))
        msp.add_lwpolyline([(i, 0), (i, 5)], close=True)
        msp.add_lwpolyline([(i, 0, .3), (i, 5, 0)], format="xyb")
        msp.add_lwpolyline([(i, 0), (i, 5), (3, 3)], dxfattribs={"extrusion": (0, 0, -1)})
    msp.add_lwpolyline([])
    msp.add_lwpolyline([(1, 1)])
    msp.add_blockref("HOUSE", (0, 0))

    def built():
        out = []
        for index in (GeometryIndex(plan), SnapEngine(plan)):
            index._build()
            out.append({k: v for k, v in vars(index).items() if isinstance(v, np.ndarray)})
            out.append(list(index._owners))
        return out

    taken = []
    real = plain_rows.PlainPolylines.take
    monkeypatch.setattr(plain_rows.PlainPolylines, "take",
                        lambda self, e, oid: (lambda r: (taken.append(r), r)[1])(real(self, e, oid)))
    ours = built()
    assert taken.count(True) >= 24
    monkeypatch.setattr(plain_rows.PlainPolylines, "take", lambda self, e, oid: False)
    for a, b in zip(ours, built()):
        if isinstance(a, list):
            assert a == b
            continue
        for key in a:
            assert np.array_equal(a[key], b[key]), key


def test_a_change_of_text_style_forgets_the_boxes(plan):
    """The texts in the definitions run longer or shorter with it."""
    from core.commands import History
    from core.styles import SetTextStylePropsCommand

    insert = plan.doc.modelspace().add_blockref("DOOR", (0, 0))
    learnt = [block_box.shared_cache(plan, "_block_boxes")]
    history = History(plan)
    history.execute(SetTextStylePropsCommand("Standard", {"font": "txt.shx"}))
    learnt.append(block_box.shared_cache(plan, "_block_boxes"))
    assert block_box.insert_extents(insert) == pytest.approx(_asked(insert))
    history.undo()
    learnt.append(block_box.shared_cache(plan, "_block_boxes"))
    assert len({id(c) for c in learnt}) == 3
