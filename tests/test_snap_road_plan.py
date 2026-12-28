# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Object snaps on a road plan (#111): the window froze for seconds with
the snaps on, and Intersection came and went.

Measured on a synthetic plan (60 alignments of 800 vertices, 250 contours,
800 long diagonals, symbols as blocks), one mouse move with every mode on:

============================== ========= ========
                                  before    after
============================== ========= ========
26 400 arcs in the blocks         108 ms    12 ms
600 000 arcs in the blocks       2200 ms    78 ms
============================== ========= ========

Over 1500 cursors on it INT found nothing 304 times where two objects did
cross in reach, and took a farther crossing another 302 times. Timings make
flaky tests: what is pinned is the work behind each number.
"""
from __future__ import annotations

import time

import pytest

import core.snap as snap
from core import actions

#: stands for a cache warmer that has not finished
_IN_FLIGHT = object()


@pytest.fixture
def win(qapp):
    from views.main_window import MainWindow

    window = MainWindow()
    window.show()
    window.new_document()
    qapp.processEvents()
    yield window
    window.tools._warmers.discard(_IN_FLIGHT)
    window.document.dirty = False
    window.close()


def _hover(win, x, y, kinds, after=None):
    t = win.tools
    if t.tool is None:
        win.dispatcher.submit("LINE")
    if after is not None:
        t.osnap_on = False
        t.on_hover(*after, threshold_world=1.0)
        t.on_click(*after)
    t.osnap_on = True
    t.osnap_modes = set(kinds)
    t.on_hover(x, y, threshold_world=1.0)
    return t.snap_hit


def _long_diagonals(win, count=100):
    """Lines whose boxes all hold (0, 0) and which all pass far from it,
    drawn BEFORE the objects the cursor is on."""
    for i in range(count):
        win.tools._execute(actions.add_line((-500, 520 + i), (520 + i, -500)))


def test_int_is_found_whatever_passes_far_from_the_cursor(win):
    _long_diagonals(win)
    win.tools._execute(actions.add_line((-5, 0), (5, 0)))
    win.tools._execute(actions.add_line((0, -5), (0, 5)))
    hit = _hover(win, 0.3, 0.2, {"INT"})
    assert hit is not None and hit.kind == "INT"
    assert (hit.x, hit.y) == pytest.approx((0, 0))


def test_int_takes_the_crossing_nearest_the_cursor_of_many(win):
    """More lines in reach of the cursor than the cap tries."""
    for i in range(150):
        y = 0.9 - i * 1e-3
        win.tools._execute(actions.add_line((-9, y), (9, y)))
    win.tools._execute(actions.add_line((-9, 0.1), (9, 0.1)))
    win.tools._execute(actions.add_line((0, -9), (0, 9)))
    hit = _hover(win, 0.05, 0.1, {"INT"})
    assert hit is not None
    assert (hit.x, hit.y) == pytest.approx((0, 0.1))


def test_nearest_and_perpendicular_see_the_line_under_the_cursor(win):
    _long_diagonals(win)
    win.tools._execute(actions.add_line((-5, 0), (5, 0)))
    hit = _hover(win, 1.0, 0.2, {"NEA"})
    assert hit is not None and (hit.x, hit.y) == pytest.approx((1, 0))
    hit = _hover(win, 1.0, 0.2, {"PER"}, after=(2.0, 4.0))
    assert hit is not None and (hit.x, hit.y) == pytest.approx((2, 0))


def test_int_of_a_line_with_the_nearest_of_many_arcs(win):
    for i in range(40):
        win.tools._execute(actions.add_circle((0, -100), 100.9 - i * 1e-3))
    win.tools._execute(actions.add_circle((0, -100), 100.1))
    win.tools._execute(actions.add_line((0, -9), (0, 9)))
    hit = _hover(win, 0.02, 0.1, {"INT"})
    assert hit is not None
    assert (hit.x, hit.y) == pytest.approx((0, 0.1))


def test_tangent_solves_only_the_arcs_in_reach(win, monkeypatch):
    """It solved EVERY arc of the drawing at every mouse move."""
    block = win.document.doc.blocks.new("TREE")
    for i in range(50):
        block.add_arc((i * 0.01, 0), 1, 0, 200)
    for i in range(20):
        win.document.modelspace().add_blockref("TREE", (100 + i * 10, 100))
    win.tools._execute(actions.add_circle((0, 0), 5))
    win.tools._invalidate_geometry()
    solved = []
    real = snap._tangent_points
    monkeypatch.setattr(snap, "_tangent_points",
                        lambda row, x, y: solved.append(1) or real(row, x, y))
    hit = _hover(win, 0.2, 5.1, {"TAN"}, after=(-20, 5))
    assert hit is not None and hit.kind == "TAN"
    assert (hit.x, hit.y) == pytest.approx((0, 5))
    assert len(win.tools.snap_engine._arcs) == 1000
    assert len(solved) <= 2              # the hover, and the click before it


# -- a plan drawn as a few big references is a big plan ------------------------

def _wait_warmers(win):
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + 20
    while win.tools._warming() and time.monotonic() < deadline:
        QApplication.processEvents()


def _plan_of_blocks(win):
    block = win.document.doc.blocks.new("PLAN")
    for i in range(400):
        block.add_line((i, 0), (i, 9))
    for i in range(10):                           # 10 objects, 4000 lines
        win.document.modelspace().add_blockref("PLAN", (0, i * 20))
    _wait_warmers(win)
    win.document.revision += 1
    win.tools._invalidate_geometry()


def test_a_plan_drawn_as_blocks_waits_for_the_warmer(win):
    _plan_of_blocks(win)
    t = win.tools
    t._warmers.add(_IN_FLIGHT)
    assert _hover(win, 0.1, 0.1, {"END"}) is None
    assert t.snap_engine._dirty, "built on the GUI thread, under the warmer"
    t._warmers.discard(_IN_FLIGHT)
    assert _hover(win, 0.1, 0.1, {"END"}) is not None


def test_a_one_shot_snap_waits_for_the_warmer(win):
    """Changing the snap mode re-runs the search where the cursor is."""
    _plan_of_blocks(win)
    t = win.tools
    t._warmers.add(_IN_FLIGHT)
    _hover(win, 0.1, 0.1, {"END"})
    t.set_osnap_override({"INT"})
    assert t.snap_engine._dirty
    assert t.snap_hit is None


def test_a_sheet_waits_for_the_model_it_snaps_through_to(win):
    _plan_of_blocks(win)
    sheet = win.document.doc.layouts.get("Layout1")
    sheet.add_viewport(center=(150, 100), size=(200, 120),
                       view_center_point=(0, 0), view_height=120)
    win.switch_layout("Layout1")
    _wait_warmers(win)
    t = win.tools
    t._model_snap_engine = None
    t._warmers.add(_IN_FLIGHT)
    _hover(win, 150.1, 100.1, {"END"})
    assert t._model_snap_engine is None
    t._warmers.discard(_IN_FLIGHT)
    hit = _hover(win, 150.1, 100.1, {"END"})
    assert hit is not None and hit.via
