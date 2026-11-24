# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""A viewport on a layer that is off shows its content and no frame (#146).

Drafters put the viewports on a layer of their own and turn it off so the
sheet shows no frames. Ours drew them anyway, on screen and in the plot.
"""
from __future__ import annotations

import time

import pytest

from core import layouts
from core.document import Document


def _document(**layer):
    """A sheet with two viewports on a line of the model: one on layer 0,
    the other on MARCOS."""
    document = Document.new()
    doc = document.doc
    doc.layers.add("MARCOS")
    for name, value in layer.items():
        getattr(doc.layers.get("MARCOS"), name)(*value)
    doc.modelspace().add_line((-100, 0), (100, 0))
    for x0 in (20, 150):
        layouts.AddViewportCommand("Layout1", (x0, 50), (x0 + 100, 150),
                                   (0, 0), 100).do(document)
    shown = layouts.visible_viewports(doc.layouts.get("Layout1"))
    assert len(shown) == 2
    shown[0].dxf.layer = "0"
    shown[1].dxf.layer = "MARCOS"
    return document, shown


def _framed(scene, shown):
    return [vp.dxf.handle in scene.handle_ranges for vp in shown]


@pytest.mark.parametrize("serial", ["", "1"])
@pytest.mark.parametrize("state", ["off", "freeze"])
def test_the_frame_goes_with_its_layer_and_the_content_stays(
        monkeypatch, state, serial):
    from render.backend import build_scene

    monkeypatch.setenv("INGECAD_SERIAL_REGEN", serial)
    document, shown = _document()
    line = document.doc.modelspace()[0].dxf.handle

    def vertices(scene):
        return sum(n for _b, _first, n in scene.handle_ranges[line])

    before = build_scene(document, "Layout1")
    assert _framed(before, shown) == [True, True]
    getattr(document.doc.layers.get("MARCOS"), state)()
    after = build_scene(document, "Layout1")
    assert _framed(after, shown) == [True, False]
    assert vertices(after) == vertices(before)


def test_frames_asked_for_in_the_plot_obey_the_layer_too(qapp):
    from formats import pdf_out

    def strokes(document):
        sheet = document.doc.layouts.get("Layout1")
        sheet.dxf.plot_layout_flags = int(
            sheet.dxf.get_default("plot_layout_flags")) | 1
        return len(pdf_out.build_graphics_scene(document, "Layout1").items())

    shown = strokes(_document()[0])
    assert strokes(_document(off=())[0]) == shown - 4
    # a layer that does not plot, the other usual way
    document, _vps = _document()
    document.doc.layers.get("MARCOS").dxf.plot = 0
    assert strokes(document) == shown - 4


# -- the window ---------------------------------------------------------------

def _settle(qapp, win, timeout_s=30.0):
    t0 = time.monotonic()
    while win._regen_worker is not None and time.monotonic() - t0 < timeout_s:
        qapp.processEvents()
    qapp.processEvents()


def test_turning_the_layer_off_and_on_in_the_window(qapp, clean_settings):
    from views.main_window import MainWindow

    win = MainWindow()
    try:
        win.resize(1200, 800)
        win.show()
        win.new_document()
        win.document.doc.layers.add("MARCOS")
        win.tools._execute(layouts.AddViewportCommand(
            "Layout1", (80, 50), (180, 150), (0, 0), 100))
        vp = layouts.visible_viewports(
            win.document.doc.layouts.get("Layout1"))[0]
        vp.dxf.layer = "MARCOS"
        win._refresh_layout_tabs()
        win.switch_layout("Layout1")

        def framed():
            _settle(qapp, win)
            scene = win.viewport._scene
            return (vp.dxf.handle in scene.handle_ranges
                    and vp.dxf.handle not in scene.hidden)

        assert framed()
        for text in ("-LAYER", "OFF", "MARCOS", ""):
            win._on_command_submitted(text)
        win.regen_in_memory()                  # what any later edit causes
        assert not framed()
        for text in ("-LAYER", "ON", "MARCOS", ""):
            win._on_command_submitted(text)
        assert framed()
    finally:
        win.document.dirty = False
        win.close()
