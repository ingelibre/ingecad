# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""U after LINE takes back the whole command, as in classic CAD (U,
Command Reference: "the effects are undone, along with the effects of the
main command"). Every segment was its own undo step: three Ctrl+Z for a
three-segment LINE. While LINE runs, its Undo option still takes back one
segment at a time."""
from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest


@pytest.fixture
def win(qapp, clean_settings):
    from views.main_window import MainWindow

    w = MainWindow()
    w.resize(1200, 800)
    w.show()
    # Xvfb has no window manager: a keystroke to an inactive window goes
    # nowhere (see test_smoke's Ctrl+Z test)
    w.activateWindow()
    QTest.qWaitForWindowActive(w, 5000)
    qapp.processEvents()
    w.new_document()
    yield w
    w.tools.cancel()
    w.document.dirty = False
    w.close()


def _lines(win):
    return list(win.document.modelspace().query("LINE"))


def _draw(win, *answers):
    win._on_command_submitted("LINE")
    for text in answers:
        win._on_command_submitted(text)


def _ctrl_z(win, qapp):
    QTest.keyClick(win.viewport, Qt.Key_Z, Qt.ControlModifier)
    qapp.processEvents()


def test_one_ctrl_z_takes_back_every_segment_of_a_line(win, qapp):
    _draw(win, "0,0", "10,0")                 # an earlier LINE, one segment
    win._on_command_submitted("")
    _draw(win, "0,5", "10,5", "10,15", "0,15", "")
    assert len(_lines(win)) == 4
    _ctrl_z(win, qapp)
    assert len(_lines(win)) == 1              # the earlier LINE stays
    win._cmd_redo()
    assert len(_lines(win)) == 4
    _ctrl_z(win, qapp)
    _ctrl_z(win, qapp)
    assert _lines(win) == []


def test_close_and_escape_end_the_step_too(win, qapp):
    _draw(win, "0,0", "10,0", "10,10", "C")
    assert len(_lines(win)) == 3
    _draw(win, "20,0", "30,0", "30,10")
    win.tools.cancel()                        # Esc
    assert len(_lines(win)) == 5
    _ctrl_z(win, qapp)
    assert len(_lines(win)) == 3
    _ctrl_z(win, qapp)
    assert _lines(win) == []


def test_the_undo_option_inside_line_still_goes_one_segment_back(win, qapp):
    _draw(win, "0,0", "10,0", "10,10", "U")
    assert len(_lines(win)) == 1
    _draw_more = ("20,20", "")
    for text in _draw_more:
        win._on_command_submitted(text)
    assert len(_lines(win)) == 2
    _ctrl_z(win, qapp)
    assert _lines(win) == []
    win._cmd_redo()
    ends = sorted((tuple(e.dxf.start)[:2], tuple(e.dxf.end)[:2]) for e in _lines(win))
    assert ends == [((0, 0), (10, 0)), ((10, 0), (20, 20))]


def test_undoing_a_line_queues_no_full_redraw(win, qapp):
    _draw(win, "0,0", "10,0", "10,10", "")
    command = win.history._undo[-1]
    assert not getattr(command, "needs_regen", False)
    regens = []
    win.regen_in_memory = lambda *a, **k: regens.append(1)
    _ctrl_z(win, qapp)
    assert regens == []
