# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Double-click on the mouse wheel = Zoom Extents (#149), in the model, on a
sheet and inside a viewport, without costing the wheel its pan."""
from __future__ import annotations

import time

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from core import layouts as layout_ops


def _settle(qapp, win) -> None:
    end = time.monotonic() + 20
    qapp.processEvents()
    while win._regen_worker is not None and time.monotonic() < end:
        qapp.processEvents()


@pytest.fixture
def win(qapp):
    from views.main_window import MainWindow

    win = MainWindow()
    win.show()
    win.new_document("mm")
    for answer in ("LINE", "100,100", "1000,600", "400,900", ""):
        win._on_command_submitted(answer)
    assert len(win.document.doc.modelspace()) == 2
    win.regen_in_memory()
    _settle(qapp, win)
    yield win
    _settle(qapp, win)
    win.document.dirty = False
    win.close()


def _send(win, kind, x, y, button=Qt.MiddleButton, buttons=Qt.MiddleButton):
    """As the system sends it: to the canvas, through its event filters."""
    vp = win.viewport
    pos = QPointF(x, y)
    QApplication.sendEvent(vp, QMouseEvent(
        kind, pos, QPointF(vp.mapToGlobal(pos.toPoint())), button, buttons,
        Qt.NoModifier))


def _double_click(win, x=300, y=200, drag=None):
    _send(win, QEvent.MouseButtonPress, x, y)
    if drag:
        _send(win, QEvent.MouseMove, *drag, Qt.NoButton)
    _send(win, QEvent.MouseButtonRelease, *(drag or (x, y)),
          buttons=Qt.NoButton)
    _send(win, QEvent.MouseButtonDblClick, x, y)
    _send(win, QEvent.MouseButtonRelease, x, y, buttons=Qt.NoButton)


def _view(win):
    v = win.viewport.view
    return (v.cx, v.cy, v.scale)


def _set_view(win, cx, cy, scale):
    v = win.viewport.view
    v.cx, v.cy, v.scale = cx, cy, scale


def _extents(win):
    """What Zoom Extents shows, leaving the view as it was."""
    here = _view(win)
    win.viewport.zoom_extents()
    fitted = _view(win)
    _set_view(win, *here)
    return pytest.approx(fitted)


def _lose_the_drawing(win):
    _set_view(win, 90000.0, 90000.0, 0.01)


def test_in_the_model_it_fits_the_drawing(win):
    fitted = _extents(win)
    _lose_the_drawing(win)
    lost = _view(win)
    assert lost != fitted
    _double_click(win)
    assert _view(win) == fitted
    assert win.viewport.zoom_previous() and _view(win) == lost
    assert not win.viewport._panning


def test_a_jitter_in_the_first_click_is_still_a_double_click(win):
    fitted = _extents(win)
    _lose_the_drawing(win)
    _double_click(win, drag=(302, 201))
    assert _view(win) == fitted


def test_two_quick_pan_strokes_do_not_fit(win):
    cx, cy, scale = _view(win)
    _double_click(win, drag=(400, 260))
    assert _view(win) == pytest.approx(
        (cx - 100 / scale, cy + 60 / scale, scale))


def test_the_second_press_held_still_pans(win):
    fitted = _extents(win)
    _lose_the_drawing(win)
    _send(win, QEvent.MouseButtonPress, 300, 200)
    _send(win, QEvent.MouseButtonRelease, 300, 200, buttons=Qt.NoButton)
    _send(win, QEvent.MouseButtonDblClick, 300, 200)
    assert _view(win) == fitted
    cx, cy, scale = _view(win)
    _send(win, QEvent.MouseMove, 350, 220, Qt.NoButton)
    _send(win, QEvent.MouseButtonRelease, 350, 220, buttons=Qt.NoButton)
    assert _view(win) == pytest.approx(
        (cx - 50 / scale, cy + 20 / scale, scale))


def test_a_command_under_way_goes_on(win):
    win._on_command_submitted("LINE")
    win._on_command_submitted("0,0")
    tool = win.tools.tool
    assert tool is not None
    fitted = _extents(win)
    _lose_the_drawing(win)
    _double_click(win)
    assert _view(win) == fitted
    assert win.tools.tool is tool
    win._on_command_submitted("50,50")
    win._on_command_submitted("")
    assert len(win.document.doc.modelspace()) == 3


def test_the_wheel_does_not_reach_the_left_button_s_double_click(
        win, monkeypatch):
    """Entering a viewport, editing a text and the plugins' hook hang off
    on_canvas_double_click: the left button's, and only its."""
    seen = []
    monkeypatch.setattr(win, "on_canvas_double_click",
                        lambda *at: seen.append(at))
    _double_click(win)
    assert seen == []
    _send(win, QEvent.MouseButtonDblClick, 300, 200, Qt.LeftButton,
          Qt.LeftButton)
    assert len(seen) == 1


@pytest.fixture
def sheet(qapp, win):
    """A sheet whose viewport looks far away from the drawing."""
    psp = win.document.doc.layouts.get("Layout1")
    vp = psp.add_viewport(center=(150, 100), size=(200, 120),
                          view_center_point=(90000, 90000), view_height=60)
    win._refresh_layout_tabs()
    win.switch_layout("Layout1")
    _settle(qapp, win)
    return vp


def test_on_a_sheet_it_fits_the_sheet(win, sheet):
    fitted = _extents(win)
    _lose_the_drawing(win)
    _double_click(win)
    assert _view(win) == fitted
    assert sheet.dxf.view_height == 60


def test_inside_a_viewport_it_fits_the_model_and_undoes(qapp, win, sheet):
    win._activate_viewport(sheet)
    paper = _view(win)
    _double_click(win)
    assert _view(win) == paper, "the sheet stays where it was"
    c = sheet.dxf.view_center_point
    assert (c.x, c.y) == pytest.approx((550, 500))
    assert sheet.dxf.view_height >= 800
    win._cmd_undo()
    assert sheet.dxf.view_height == pytest.approx(60)


def test_inside_a_locked_viewport_it_fits_the_sheet(qapp, win, sheet):
    win._activate_viewport(sheet)
    win._on_command_submitted("VPLOCK")
    assert layout_ops.is_viewport_locked(sheet)
    fitted = _extents(win)
    _lose_the_drawing(win)
    _double_click(win)
    assert _view(win) == fitted
    assert sheet.dxf.view_height == 60
