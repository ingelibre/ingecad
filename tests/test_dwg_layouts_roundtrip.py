# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Sheets in a DWG open with their viewports on, once and again.

From 0.6.7 to 0.8.0 opening a DWG added a main viewport to every sheet but
the current one *before* giving its viewports back the numbers a DWG does
not store; the repair then trusted that one number and every viewport of
the sheet stayed off. "The layouts are not saved in DWG, in DXF they are."
"""
from __future__ import annotations

import pytest

from core import layouts as layout_ops
from core import templates
from core.commands import History
from core.document import Document
from formats import dwg_bridge

needs_dwg = pytest.mark.skipif(
    dwg_bridge.find_dwg2dxf() is None or dwg_bridge.find_dxf2dwg() is None,
    reason="needs the DWG converters")


def _sheets(document) -> dict:
    """Per sheet: what it holds, and the windows it shows."""
    out = {}
    for layout in document.doc.layouts:
        if layout.name == "Model":
            continue
        windows = layout_ops.visible_viewports(layout)
        out[layout.name] = (
            sorted(e.dxftype() for e in layout),
            sorted((round(vp.dxf.center.x, 6), round(vp.dxf.view_height, 6))
                   for vp in windows))
    return out


def _drawing():
    document = templates.new_document("m")
    document.doc.modelspace().add_line((0, 0), (40, 30))
    history = History(document)
    for name in ("Planta", "Corte"):
        history.execute(layout_ops.NewLayoutCommand(name))
        for i in range(3):
            history.execute(layout_ops.AddViewportCommand(
                name, (90.0 + 100 * i, 100.0), (90.0, 80.0), (20.0, 15.0),
                30.0 + i))
        document.doc.layouts.get(name).add_text("Title")
    history.execute(layout_ops.RenameLayoutCommand("Planta", "Planta Ñ"))
    layout_ops.switch_active(document, "Corte")
    return document


@needs_dwg
def test_every_sheet_keeps_its_viewports_through_dwg_generations(tmp_path):
    document = _drawing()
    want = _sheets(document)
    assert [len(w) for _c, w in (want["Planta Ñ"], want["Corte"])] == [3, 3]
    for generation in range(3):
        path = tmp_path / f"g{generation}.dwg"
        document.save_as(path)
        document = dwg_bridge.load_dwg(path)
        assert _sheets(document) == want, f"generation {generation}"


def _damage(document) -> None:
    """What opening a DWG did to each of its sheets from 0.6.7 to 0.8.0."""
    for layout in document.doc.layouts:
        viewports = [e for e in layout if e.dxftype() == "VIEWPORT"]
        if layout.name == "Model" or not viewports:
            continue
        for vp in viewports:
            vp.dxf.status = vp.dxf.id = 0
        assert layout_ops.ensure_main_viewport(layout) is not None


@pytest.mark.parametrize("suffix", [
    ".dxf", pytest.param(".dwg", marks=needs_dwg)])
@pytest.mark.parametrize("times", [1, 3])
def test_a_drawing_saved_damaged_opens_whole(tmp_path, suffix, times):
    document = _drawing()
    want = _sheets(document)
    for _ in range(times):
        _damage(document)
    assert _sheets(document) != want                # the control
    path = tmp_path / f"damaged{suffix}"
    document.save_as(path)
    back = dwg_bridge.load_dwg(path) if suffix == ".dwg" else Document.load(path)
    assert _sheets(back) == want
    for name in ("Planta Ñ", "Corte"):
        sheet = back.doc.layouts.get(name)
        main = sheet.dxf_layout.dxf.viewport_handle
        assert [vp.dxf.id for vp in sheet if vp.dxf.handle == main] == [1]


def test_a_window_that_looks_like_the_paper_view_is_kept():
    """A 1:1 window on the model right where it stands is not a surplus
    main viewport: the sheet's own one is older than it."""
    document = templates.new_document("mm")
    history = History(document)
    history.execute(layout_ops.NewLayoutCommand("A"))
    history.execute(layout_ops.AddViewportCommand(
        "A", (100.0, 100.0), (80.0, 60.0), (100.0, 100.0), 60.0))
    want = _sheets(document)
    layout_ops.repair_viewports(document.doc)
    assert _sheets(document) == want and len(want["A"][1]) == 1


@needs_dwg
def test_a_sheet_without_a_main_viewport_keeps_its_first_window(tmp_path):
    """What IngeCAD wrote before 0.6.7."""
    document = templates.new_document("m")
    sheet = document.doc.layouts.new("Old")
    for i in range(2):
        sheet.add_viewport((90 + 100 * i, 100), (90, 80), (20, 15), 30 + i)
    path = tmp_path / "old.dwg"
    document.save_as(path)
    assert len(_sheets(dwg_bridge.load_dwg(path))["Old"][1]) == 2
