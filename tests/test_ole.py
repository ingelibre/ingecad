# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Embedded objects (OLE2FRAME) show the picture they carry.

662 of 1657 real plans have one -- a pasted photo, a coat of arms, a
spreadsheet table -- and every one was an empty hole on screen and on paper
(2026-12-27): ezdxf's drawing add-on fails on them, and it was only noted.
"""
from __future__ import annotations

import struct
from io import BytesIO

import ezdxf
import numpy as np
import pytest
from PIL import Image

from core import actions, metafile, ole
from core.document import Document
from formats.dwg_bridge import have_dwg_support, load_dwg
from render.backend import build_scene
from tests.test_image_surgical import _wait_regen
from tests.test_open_shows_first import _until

RED, BLUE = (200, 30, 30), (30, 40, 200)


# -- objects as Windows writes them ------------------------------------------------

def compound(streams: dict[str, bytes]) -> bytes:
    """A minimal OLE compound file: 512-byte sectors, 64-byte small ones."""
    small = {n: d for n, d in streams.items() if len(d) < 4096}
    mini, mini_fat, sectors, fat = b"", [], [], []

    def put(data: bytes) -> int:
        """Store a chain BACKWARDS, so that following it matters."""
        pieces = [data[i:i + 512].ljust(512, b"\0") for i in range(0, len(data), 512)]
        base = len(sectors)
        for i, piece in enumerate(reversed(pieces)):
            sectors.append(piece)
            fat.append(base + i - 1 if i else 0xFFFFFFFE)
        return base + len(pieces) - 1

    starts = {}
    for name, data in small.items():
        starts[name] = len(mini_fat)
        n = -(-len(data) // 64)
        mini += data.ljust(64 * n, b"\0")
        mini_fat += [len(mini_fat) + 1 + i for i in range(n - 1)] + [0xFFFFFFFE]
    for name, data in streams.items():
        if name not in small:
            starts[name] = put(data)
    mini_at = put(mini) if mini else 0xFFFFFFFE
    table_at = put(struct.pack(f"<{len(mini_fat)}I", *mini_fat).ljust(512, b"\xff")) \
        if mini_fat else 0xFFFFFFFE

    def entry(name, kind, start, size):
        raw = name.encode("utf-16-le") + b"\0\0"
        return (raw.ljust(64, b"\0") + struct.pack("<HBB", len(raw), kind, 1)
                + b"\xff" * 12 + bytes(36) + struct.pack("<IQ", start, size))

    directory = entry("Root Entry", 5, mini_at, len(mini)) + b"".join(
        entry(n, 2, starts[n], len(d)) for n, d in streams.items())
    directory_at = put(directory)
    n = 1
    while n * 128 < len(fat) + n:
        n += 1
    tables = list(range(len(sectors), len(sectors) + n))
    fat += [0xFFFFFFFD] * n
    fat += [0xFFFFFFFF] * (128 * n - len(fat))
    head = (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(16)
            + struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + bytes(10)
            + struct.pack("<8I", n, directory_at, 0, 4096, table_at, 1,
                          0xFFFFFFFE, 0))
    head += struct.pack("<109I", *tables, *[0xFFFFFFFF] * (109 - n))
    return head + b"".join(sectors) + struct.pack(f"<{128 * n}I", *fat)


def bmp(width=60, height=40) -> bytes:
    """Red above, blue below."""
    image = Image.new("RGB", (width, height), RED)
    image.paste(BLUE, (0, height // 2, width, height))
    out = BytesIO()
    image.save(out, "BMP")
    return out.getvalue()


def add_ole(layout, content: bytes, corners, client="Picture"):
    from ezdxf.entities.oleframe import OLE2Frame
    from ezdxf.lldxf.tags import Tags
    from ezdxf.lldxf.types import DXFBinaryTag, DXFTag, DXFVertex

    head = b"\x80\x55" + struct.pack(
        "<12d", *(v for x, y in corners for v in (x, y, 0.0)))
    data = head.ljust(124, b"\0") + struct.pack("<I", len(content)) + content
    frame = OLE2Frame.new(dxfattribs={"layer": "0"}, doc=layout.doc)
    frame.acdb_ole2frame = Tags(
        [DXFTag(100, "AcDbOle2Frame"), DXFTag(70, 2), DXFTag(3, client),
         DXFVertex(10, (*corners[0], 0.0)), DXFVertex(11, (*corners[2], 0.0)),
         DXFTag(71, 2), DXFTag(72, 0), DXFTag(73, 0), DXFTag(90, len(data))]
        + [DXFBinaryTag(310, data[i:i + 127]) for i in range(0, len(data), 127)]
        + [DXFTag(1, "OLE")])
    layout.doc.entitydb.add(frame)
    layout.add_entity(frame)
    return frame


BOX = [(100.0, 80.0), (160.0, 80.0), (160.0, 40.0), (100.0, 40.0)]


@pytest.fixture
def drawing():
    doc = ezdxf.new("R2010", setup=True)
    frame = add_ole(doc.modelspace(), compound({"CONTENTS": bmp()}), BOX)
    return Document(doc), frame


# -- reading -------------------------------------------------------------------------

def test_the_streams_of_a_compound_file_are_read_whole():
    big, tiny = bytes(range(256)) * 90, b"seventy bytes " * 5
    assert ole.streams(compound({"CONTENTS": big, "\x01Ole": tiny})) \
        == {"CONTENTS": big, "\x01Ole": tiny}
    assert ole.streams(b"not one at all" * 40) == {}


def test_a_pasted_photo_is_drawn_upright_in_its_frame(drawing):
    document, frame = drawing
    scene = build_scene(document)
    (image,) = scene.images
    assert image.handle == frame.dxf.handle and not scene.skipped
    assert image.pixels.shape == (40, 60, 4)
    assert tuple(image.pixels[0, 0]) == (*RED, 255)      # the top row
    assert tuple(image.pixels[-1, 0]) == (*BLUE, 255)
    ox, oy = scene.origin
    corners = [(round(x + ox, 3), round(y + oy, 3)) for x, y in image.corners]
    assert corners == [BOX[3], BOX[2], BOX[1], BOX[0]]   # from the lower left
    assert scene.extents == pytest.approx((100, 40, 160, 80))


def wmf(*records) -> bytes:
    body = b"".join(struct.pack("<IH", 3 + len(d) // 2, kind) + d
                    for kind, d in (*records, (0, b"")))
    return struct.pack("<3HIHIH", 1, 9, 0x300, 9 + len(body) // 2, 5, 40, 0) + body


def shorts(*values) -> bytes:
    return struct.pack(f"<{len(values)}h", *values)


def test_a_table_kept_as_a_metafile_is_painted():
    """A cell filled red, its white text, and a black rule below it."""
    words = b"TOTAL "
    font = shorts(-60, 0, 0, 0, 700) + bytes(8) + b"Arial".ljust(32, b"\0")
    raw = wmf(
        (0x020B, shorts(0, 0)), (0x020C, shorts(200, 400)),
        (0x0102, shorts(1)), (0x0209, struct.pack("<I", 0xFFFFFF)),
        (0x02FC, struct.pack("<HIH", 0, 0x0000FF, 0)), (0x012D, shorts(0)),
        (0x061D, struct.pack("<I", metafile.PATCOPY) + shorts(100, 400, 0, 0)),
        (0x02FB, font), (0x012D, shorts(1)),
        (0x0A32, shorts(20, 20, 6, 0) + words + shorts(*[50] * 6)),
        (0x02FA, struct.pack("<HhhI", 0, 6, 0, 0)), (0x012D, shorts(2)),
        (0x0214, shorts(150, 0)), (0x0213, shorts(150, 400)))
    image = metafile.play_wmf(raw)
    assert image.width == 2 * image.height == metafile.LONG_SIDE
    k = metafile.LONG_SIDE / 400
    at = lambda x, y: image.getpixel((int(x * k), int(y * k)))      # noqa: E731
    assert at(390, 90) == (255, 0, 0) and at(200, 120) == (255, 255, 255)
    assert at(200, 150) == (0, 0, 0)
    cell = np.asarray(image.crop((int(20 * k), int(20 * k), int(320 * k), int(85 * k))))
    assert 0.1 < (cell == 255).all(axis=2).mean() < 0.6             # letters


def test_an_enhanced_metafile_is_painted():
    def record(kind, d=b""):
        return struct.pack("<II", kind, 8 + len(d)) + d

    head = struct.pack("<4i4i", 0, 0, 199, 99, 0, 0, 20000, 10000) \
        + b" EMF" + struct.pack("<IIIHHIIIiiii", 0x10000, 0, 0, 1, 0, 0, 0, 0,
                                1000, 1000, 1000, 1000)
    raw = record(1, head) \
        + record(39, struct.pack("<4I", 1, 0, 0x00FF00, 0)) + record(37, struct.pack("<I", 1)) \
        + record(43, struct.pack("<4i", 0, 0, 100, 100)) + record(14, bytes(12))
    image = metafile.play_emf(raw)
    assert image.size == (metafile.LONG_SIDE, metafile.LONG_SIDE // 2)
    assert image.getpixel((500, 500)) == (0, 255, 0)
    assert image.getpixel((1500, 500)) == (255, 255, 255)


@pytest.mark.parametrize("name, stream", [
    ("presentation", lambda b: struct.pack("<11I", 0xFFFFFFFF, 8, 4, 1, 0xFFFFFFFF, 2,
                                           0, 60, 40, len(b) - 14, 0)[:40] + b[14:]),
    ("paint", lambda b: struct.pack("<I", len(b)) + b),
])
def test_the_other_places_a_picture_is_kept_in(name, stream):
    where = {"presentation": "\x02OlePres000", "paint": "\x01Ole10Native"}[name]
    doc = ezdxf.new()
    frame = add_ole(doc.modelspace(), compound({where: stream(bmp())}), BOX)
    pixels = ole.picture(frame)
    assert pixels.shape == (40, 60, 4) and tuple(pixels[0, 0][:3]) == RED


def test_an_object_that_cannot_be_read_shows_its_frame():
    doc = ezdxf.new()
    add_ole(doc.modelspace(), compound({"Workbook": b"?" * 5000}), BOX)
    add_ole(doc.modelspace(), b"cut short", BOX)
    scene = build_scene(Document(doc))
    assert not scene.images and not scene.skipped
    assert scene.lines.vertex_count == 2 * 2 * 6         # its sides and a cross


# -- sheets --------------------------------------------------------------------------

def _sheet(document, *views):
    layout = document.doc.layout("Layout1")
    for x, center, height in views:
        layout.add_viewport(center=(x, 50), size=(60, 40),
                            view_center_point=center, view_height=height)
    return layout


def test_a_viewport_showing_part_of_it_does_not_cut_the_others(drawing):
    document, frame = drawing
    _sheet(document, (50, (130, 60), 60), (150, (100, 60), 20))
    whole, part = build_scene(document, "Layout1").images
    kept = ole.picture(frame)
    assert whole.pixels is kept                          # one copy for all
    assert part.pixels is not kept
    assert (part.pixels[:, :, 3] == 0).any() and (kept[:, :, 3] == 255).all()


def test_a_regen_on_several_processes_shares_the_pictures(drawing, monkeypatch):
    from render import parallel

    if not parallel.available():
        pytest.skip("no fork here")
    document, frame = drawing
    for i in range(60):
        document.doc.modelspace().add_line((i, 0), (i, 9))
    original, used = parallel.draw_parallel, []

    def small(*a, **k):
        k["min_cost"], k["processes"] = 0, 2
        used.append(original(*a, **k))
        return used[-1]

    monkeypatch.setattr(parallel, "draw_parallel", small)
    (image,) = build_scene(document).images
    assert used[0] is not None and image.pixels is ole.picture(frame)


def test_a_scene_prepared_by_another_process_names_the_pictures(drawing):
    """core.ahead: the helper's scene travels without pixels, and the
    program shows its own."""
    document, frame = drawing
    document.doc.modelspace().add_line((0, 0), (9, 9))
    scene = build_scene(document)
    ole.name_pictures(document, scene)
    assert [i.pixels for i in scene.images] == [frame.dxf.handle]
    del frame._ingecad_picture                           # another process
    ole.find_pictures(document, scene)
    assert scene.images[0].pixels is ole.picture(frame)
    scene.images[0].pixels = "FFFFF"
    with pytest.raises(KeyError):
        ole.find_pictures(document, scene)


def test_it_is_plotted(drawing, qapp):
    from formats.pdf_out import build_graphics_scene

    document, _frame = drawing
    _sheet(document, (50, (130, 60), 60))
    for name in ("Model", "Layout1"):
        scene = build_graphics_scene(document, name)
        kinds = [type(i).__name__ for i in scene.items()]
        assert "QGraphicsPixmapItem" in kinds, name


# -- editing ---------------------------------------------------------------------------

@pytest.fixture
def window(qapp, tmp_path, monkeypatch, drawing):
    from views.main_window import MainWindow

    document, _frame = drawing
    document.doc.modelspace().add_line((0, 0), (300, 0))
    path = tmp_path / "plan.dxf"
    document.doc.saveas(path)
    win = MainWindow()
    monkeypatch.setattr(win, "maybe_save_changes", lambda: True)
    win.open_path(path)
    _until(qapp, lambda: win._open_thread is None and win._regen_worker is None
           and win.viewport._scene is not None and win.viewport._scene.images)
    yield win
    win.document.dirty = False
    win.close()


def _frame_of(win):
    return win.document.modelspace().query("OLE2FRAME")[0]


def _seen(win, handle):
    """Where the picture is on screen: its lower left corner."""
    scene = win.viewport._scene
    for image in scene.images:
        if image.handle == handle and handle not in win.viewport._hidden_images:
            return (round(float(image.corners[0][0]) + scene.origin[0], 3),
                    round(float(image.corners[0][1]) + scene.origin[1], 3))
    return None


def test_it_is_picked_moved_erased_and_undone(qapp, window):
    win, frame = window, _frame_of(window)
    handle, before = frame.dxf.handle, frame.binary_data()
    assert win.tools.index.pick((130.0, 60.0), 1.0) == handle
    win.tools._execute(actions.move_entities([frame], 25.0, -10.0))
    assert _seen(win, handle) == (125.0, 30.0)
    assert ole.corners(frame)[0] == (125.0, 70.0)
    assert win.tools.index.pick((180.0, 35.0), 1.0) == handle
    win._cmd_undo()
    assert _seen(win, handle) == (100.0, 40.0)
    assert frame.binary_data() == before
    win.tools._execute(actions.EraseCommand([frame]))
    assert _seen(win, handle) is None
    win._cmd_undo()
    _wait_regen(qapp, win)
    assert _seen(win, handle) == (100.0, 40.0)


def test_a_copy_shows_and_keeps_the_object(qapp, window):
    win, frame = window, _frame_of(window)
    win.tools._execute(actions.copy_entities([frame], 0.0, 100.0))
    _wait_regen(qapp, win)
    copy = win.document.modelspace().query("OLE2FRAME")[1]
    assert _seen(win, copy.dxf.handle) == (100.0, 140.0)
    assert _seen(win, frame.dxf.handle) == (100.0, 40.0)
    assert copy.binary_data()[98:] == frame.binary_data()[98:]
    assert ole.picture(copy) is ole.picture(frame)


def test_a_corner_grip_scales_it_and_undoes(window):
    from core.select import apply_grip_edit, entity_grips

    frame = _frame_of(window)
    grips = entity_grips(frame)
    assert [g[:2] for g in grips] == BOX
    command = actions.SnapshotCommand([frame])
    assert apply_grip_edit(frame, 1, "corner", (220.0, 120.0))
    command.commit(window.document)
    assert ole.corners(frame) == [(100, 120), (220, 120), (220, 40), (100, 40)]
    command.undo(window.document)
    assert ole.corners(frame) == BOX


def test_a_turned_one_is_picked_by_its_outline(window):
    from ezdxf.math import Matrix44

    frame = _frame_of(window)
    turn = Matrix44.translate(-130, -60, 0) @ Matrix44.z_rotate(0.7853981633974483) \
        @ Matrix44.translate(130, 60, 0)
    window.tools._execute(actions.TransformCommand("ROTATE", [frame], turn))
    pick = window.tools.index.pick
    assert pick((130.0, 60.0), 0.5) == frame.dxf.handle
    assert pick((98.0, 92.0), 0.5) is None                 # in its box, not on it


@pytest.mark.skipif(not have_dwg_support(), reason="no DWG converters")
def test_a_moved_one_reaches_the_dwg(drawing, tmp_path):
    document, frame = drawing
    command = actions.move_entities([frame], 7.0, 3.0)
    command.do(document)
    document.save_as(tmp_path / "out.dwg")
    back = load_dwg(tmp_path / "out.dwg").doc.modelspace().query("OLE2FRAME")[0]
    assert ole.corners(back)[0] == (107.0, 83.0)
    assert back.binary_data() == frame.binary_data()
    assert ole.picture(back) is not None
