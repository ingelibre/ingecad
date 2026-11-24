# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The catalogue beyond lines: blocks, hatches, paragraphs, sheets, the
selection, external references and files, through ``ai.call`` on a window."""
from __future__ import annotations

import ezdxf
import pytest

from core.ai import tools as ai


@pytest.fixture
def win(qapp, clean_settings):
    from views.main_window import MainWindow

    window = MainWindow()
    window.resize(900, 600)
    window.show()
    window.new_document()
    yield window
    window.tools.cancel()
    for session in window.document_sessions():
        session.document.dirty = False
    window.document.dirty = False
    window.close()


def ok(win, tool, **arguments):
    with ai.Turn(win):
        answer = ai.call(win, tool, arguments)
    assert "error" not in answer, answer
    return answer


def fails(win, tool, **arguments):
    before = win.history.depth
    with ai.Turn(win):
        answer = ai.call(win, tool, arguments)
    assert "error" in answer, answer
    assert win.history.depth == before
    return answer["error"]


def _db(win, handle):
    return win.document.doc.entitydb[handle]


def _plan(path, units=6, at=(0.0, 0.0)):
    doc = ezdxf.new(setup=True)
    doc.header["$INSUNITS"] = units
    doc.layers.add("COTAS", color=3)
    doc.modelspace().add_line(at, (at[0] + 2, at[1]),
                              dxfattribs={"layer": "COTAS"})
    doc.saveas(path)
    return path


def test_document_and_object_info(win):
    made = ok(win, "draw_line", points=[[0, 0], [4, 0]])
    info = ok(win, "document_info")
    assert info["document_id"] and info["modified"] is True
    assert info["layout"] == "Model" and "Model" in info["layouts"]
    one = ok(win, "get_object_info", id=made["created"][0])
    assert one["box"] == [[0, 0], [4, 0]] and one["space"] == "Model"
    assert "no such entity" in fails(win, "get_object_info", id="FFFFF")


def test_layers_turn_off_and_the_undo_brings_them_back(win):
    ok(win, "create_layer", name="MUROS", color=1)
    ok(win, "set_layer_visibility", layers=["MUROS"], visible=False)
    layers = {e["name"]: e for e in ok(win, "list_layers")["layers"]}
    assert layers["MUROS"]["visible"] is False and layers["0"]["visible"]
    win._on_command_submitted("U")
    assert win.document.doc.layers.get("MUROS").is_on()
    assert "no such layer" in fails(win, "set_layer_visibility",
                                    layers=["X"], visible=False)


def test_selection_is_the_users(win):
    made = ok(win, "draw_line", points=[[0, 0], [1, 0], [2, 0]])["created"]
    assert ok(win, "select", handles=made[:1])["selected"] == made[:1]
    assert ok(win, "select", handles=made, mode="toggle")["selected"] \
        == made[1:]
    assert win.tools.selection == set(made[1:])
    assert ok(win, "get_selection")["entities"][0]["handle"] == made[1]
    ok(win, "select", clear=True)
    assert not win.tools.selection
    win._on_command_submitted("LINE")
    assert "in the middle" in fails(win, "select", handles=made)


def test_blocks(win):
    doc = win.document.doc
    block = doc.blocks.new("PUERTA")
    block.add_line((0, 0), (1, 0))
    block.add_attdef("COD", (0, 0), text="P-0", dxfattribs={"height": 0.1})
    (entry,) = ok(win, "list_blocks")["blocks"]
    assert entry["name"] == "PUERTA" and entry["attributes"] == ["COD"]
    made = ok(win, "insert_block", name="PUERTA", insert=[500000.25, 8200000],
              scale=2, rotation=90, attributes={"cod": "P-7"})["created"]
    (ref,) = (_db(win, h) for h in made)
    assert (ref.dxf.insert.x, ref.dxf.xscale, ref.dxf.rotation) \
        == (500000.25, 2, 90)
    assert ok(win, "get_object_info", id=made[0])["attributes"] \
        == {"COD": "P-7"}
    assert ok(win, "list_blocks")["blocks"][0]["references"] == 1
    assert {e["type"] for e in ok(win, "get_block", name="PUERTA")["entities"]} \
        == {"LINE", "ATTDEF"}
    assert "no block" in fails(win, "insert_block", name="X", insert=[0, 0])
    assert "no attribute" in fails(win, "insert_block", name="PUERTA",
                                   insert=[0, 0], attributes={"Z": "1"})


def test_hatch(win):
    square = [[0, 0], [10, 0], [10, 10], [0, 10]]
    hole = [[4, 4], [6, 4], [6, 6], [4, 6]]
    made = ok(win, "draw_hatch", points=[square], islands=[hole],
              pattern="ansi31")["created"]
    hatch = _db(win, made[0])
    assert hatch.dxf.pattern_name == "ANSI31" and len(hatch.paths) == 2
    circle = ok(win, "draw_circle", center=[50, 50], radius=2)["created"]
    ok(win, "draw_hatch", handles=circle)
    line = ok(win, "draw_line", points=[[0, 0], [1, 1]])["created"]
    assert "closed" in fails(win, "draw_hatch", handles=line)
    assert "pattern" in fails(win, "draw_hatch", points=[square], pattern="NO")
    assert fails(win, "draw_hatch", points=[[[0, 0], [1e6, 0], [1e6, 1e6]]],
                 pattern="ANSI31", scale=0.001)


@pytest.mark.parametrize("attachment, at", [("top_left", 1),
                                            ("middle_center", 5),
                                            ("bottom_right", 9)])
def test_mtext_sits_on_its_point(win, attachment, at):
    made = ok(win, "draw_mtext", insert=[100, 50], text="uno\ndos",
              height=2, width=40, attachment=attachment)["created"]
    mtext = _db(win, made[0])
    assert mtext.dxf.attachment_point == at
    assert mtext.dxf.width == 40 and mtext.text == "uno\\Pdos"
    assert (mtext.dxf.insert.x, mtext.dxf.insert.y) == (100, 50)


def test_sheet_with_a_viewport_to_scale(win, tmp_path):
    ok(win, "draw_line", points=[[500000, 8200000], [500010, 8200000]])
    ok(win, "create_layout", name="Planta")
    assert "Planta" in win._tab_buttons.values()
    assert fails(win, "create_layout", name="planta")
    made = ok(win, "create_viewport", layout="planta", corner1=[10, 10],
              corner2=[110, 60], scale=10, view_center=[500005, 8200000])
    vp = made["viewport"]
    assert vp["scale"] == pytest.approx(10) and vp["size"] == [100, 50]
    sheets = {e["name"]: e for e in ok(win, "list_layouts")["layouts"]}
    (listed,) = sheets["Planta"]["viewports"]
    assert listed["view_center"] == [500005, 8200000]
    # paper <-> model through the product's own mathematics
    from core.layouts import model_to_paper

    entity = _db(win, vp["handle"])
    assert model_to_paper(entity, 500010, 8200000)[0] \
        == pytest.approx(60 + 50)
    ok(win, "set_viewport", handle=vp["handle"], locked=True)
    assert "locked" in fails(win, "set_viewport", handle=vp["handle"], scale=5)
    ok(win, "set_viewport", handle=vp["handle"], locked=False, scale=5)
    assert ok(win, "list_layouts")["layouts"]
    ok(win, "set_current_layout", name="Planta")
    assert win._active_layout == "Planta"
    text = ok(win, "draw_text", text="LAMINA", insert=[20, 5], height=3)
    assert ok(win, "get_object_info", id=text["created"][0])["space"] \
        == "Planta"
    pdf = tmp_path / "planta.pdf"
    ok(win, "export_file", path=str(pdf), layout="Planta")
    assert pdf.read_bytes().startswith(b"%PDF")
    assert "no layout" in fails(win, "export_pdf", path=str(tmp_path / "x.pdf"),
                                layout="Nada")


def test_each_viewport_call_is_one_undo_step(win):
    ok(win, "create_layout", name="Planta")
    before = win.history.depth
    ok(win, "create_viewport", layout="Planta", corner1=[0, 0],
       corner2=[100, 50], scale=10)
    assert win.history.depth == before + 1


def test_xrefs(win, tmp_path):
    plan = _plan(tmp_path / "base.dxf")
    made = ok(win, "attach_xref", path=str(plan), insert=[5, 5])
    assert made["name"] == "base"
    (ref,) = ok(win, "list_xrefs")["xrefs"]
    assert ref["found_at"] == str(plan)
    ok(win, "unload_xrefs", names=["BASE"])
    ok(win, "reload_xrefs", names=["base"])
    ok(win, "detach_xrefs", names=["base"])
    assert ok(win, "list_xrefs")["xrefs"] == [] and plan.exists()
    win._on_command_submitted("U")
    assert len(ok(win, "list_xrefs")["xrefs"]) == 1
    assert "no such file" in fails(win, "attach_xref",
                                   path=str(tmp_path / "no.dxf"))
    assert "absolute" in fails(win, "attach_xref", path="base.dxf")


def test_import_as_a_block_in_the_drawings_units(win, tmp_path):
    win.document.doc.header["$INSUNITS"] = 4        # mm, the file in m
    before = win.history.depth
    made = ok(win, "import_file", path=str(_plan(tmp_path / "a.dxf")),
              insert=[10, 0])
    assert made["scale"] == 1000 and win.history.depth == before + 1
    (ref,) = (_db(win, h) for h in made["created"])
    assert ref.dxf.name == "a" and ref.dxf.xscale == 1000
    win._on_command_submitted("U")
    assert not len(win.document.modelspace())


def test_import_as_entities_keeps_layers_and_the_undo_leaves_nothing(
        win, tmp_path):
    win.document.doc.header["$INSUNITS"] = 4
    path = _plan(tmp_path / "a.dxf", at=(1, 1))
    made = ok(win, "import_file", path=str(path), insert=[10, 0],
              **{"as": "entities"})
    (line,) = (_db(win, h) for h in made["created"])
    assert line.dxf.layer == "COTAS"
    assert tuple(line.dxf.start)[:2] == (1010, 1000)
    assert win.document.doc.layers.get("COTAS").color == 3
    win._on_command_submitted("U")
    assert not len(win.document.modelspace())
    assert "COTAS" not in win.document.doc.layers
    win._on_command_submitted("REDO")
    (again,) = win.document.modelspace()
    assert again.dxf.layer == "COTAS" and tuple(again.dxf.start)[0] == 1010


def test_export_file_is_a_copy(win, tmp_path, monkeypatch):
    ok(win, "draw_line", points=[[500000.125, 8200000.5], [500001, 8200001]])
    target = tmp_path / "copy.dxf"
    name = win.document.doc.filename
    ok(win, "export_file", path=str(target))
    (line,) = ezdxf.readfile(target).modelspace().query("LINE")
    assert tuple(line.dxf.start)[:2] == (500000.125, 8200000.5)
    assert win.document.path is None and win.document.doc.filename == name
    assert win.document.dirty
    asked = []
    answer = ai.call(win, "export_file", {"path": str(target)},
                     confirm=lambda q: asked.append(q) or False)
    assert "declined" in answer["error"] and "copy.dxf" in asked[0]
    ok(win, "save_document", path=str(tmp_path / "own.dxf"))
    assert "open in IngeCAD" in fails(win, "export_file",
                                       path=str(tmp_path / "own.dxf"))


def test_screenshot_keeps_the_view(win, tmp_path):
    ok(win, "draw_line", points=[[1000, 1000], [2000, 1500]])
    view = win.viewport.view
    camera = (view.cx, view.cy, view.scale)
    path = tmp_path / "v.png"
    image = ai.call(win, "screenshot", {"fit": True, "path": str(path)})
    assert getattr(image, "png", b"").startswith(b"\x89PNG") or \
        "error" not in image
    assert path.read_bytes().startswith(b"\x89PNG")
    assert (view.cx, view.cy, view.scale) == camera


def test_save_document_is_save_drawing(win, tmp_path):
    ok(win, "draw_circle", center=[0, 0], radius=1)
    target = tmp_path / "mine.dxf"
    ok(win, "save_document", path=str(target))
    assert win.document.path == target and not win.document.dirty
