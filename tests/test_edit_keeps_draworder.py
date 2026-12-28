# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""An edited object is shown in its place in the draw order at once.

What an edit leaves on screen until the next regen was drawn over the whole
drawing: the fills somebody had sent to the back came out on top of the
walls, or under lines they cover, for two seconds and a half after each MOVE
(2026-12-28). The picture right after the edit is compared with the regen's,
pixel by pixel."""
from __future__ import annotations

import time

import numpy as np
import pytest
from ezdxf.math import Matrix44

from core import actions
from core.draworder import DrawOrderCommand
from render.backend import build_scene
from render.batches import part_of

CASES = ["few", "many", "copy", "copy many"]


def _settle(qapp, win):
    end = time.monotonic() + 30
    while time.monotonic() < end:
        qapp.processEvents()
        if not (win._regen_worker or win.viewport._scene is None
                or win.tools._regen_timer.isActive()
                or win.tools._merge_timer.isActive()):
            return
        time.sleep(0.002)
    raise AssertionError("never settled")


def _drawing(win, lines, side=9.0):
    """A red fill at the back, a green one over it, a blue one in front,
    all crossed by lines, some of them thick."""
    msp = win.document.modelspace()
    fills = []
    for color, x in ((1, 0), (3, 6), (5, 12)):
        fills.append(msp.add_solid([(x, 0), (x + side, 0), (x, 9), (x + side, 9)],
                                   dxfattribs={"color": color}))
    for i in range(lines):
        msp.add_line((-2, 0.5 + 8 * i / lines), (23, 1 + 8 * i / lines), dxfattribs={
            "color": 2 + 4 * (i % 2), "lineweight": 70 if i % 3 == 0 else 13})
    history = win.history
    history.execute(DrawOrderCommand([fills[0]], "back"))
    history.execute(DrawOrderCommand([fills[2]], "front"))
    return fills


@pytest.fixture
def window(qapp, monkeypatch):
    from views.main_window import MainWindow

    win = MainWindow()
    monkeypatch.setattr(win, "maybe_save_changes", lambda: True)
    win.resize(1000, 700)
    win.show()
    win.new_document()
    yield win
    win.close()


def test_the_cut_out_and_the_overlay_know_the_groups(window):
    from render.backend import build_scene_for_entities

    fills = _drawing(window, 12)
    handles = [f.dxf.handle for f in fills]
    whole = build_scene(window.document)
    for scene in (part_of(whole, handles),
                  build_scene_for_entities(window.document, fills, 0.01)):
        colors = {}
        for group in (-1, 0, 1):
            (run,) = scene.triangles.group_runs(group)
            colors[group] = tuple(scene.triangles.data["rgba"][run[0]][:3])
        assert colors == {-1: (255, 0, 0), 0: (0, 255, 0), 1: (0, 0, 255)}
        assert scene.triangles.group_runs(5) == []


@pytest.mark.parametrize("case", CASES)
def test_the_picture_after_an_edit_is_the_regens(qapp, window, case):
    win = window
    if not win.viewport.isValid():
        pytest.skip("no OpenGL on this platform")
    # (which of two overlapping fills of one group is on top is the regen's
    # own choice, by layer and colour: the copies, all of one, do not overlap)
    fills = _drawing(win, 400 if "many" in case else 12,
                     5.0 if case == "copy many" else 9.0)
    win.regen_in_memory()
    _settle(qapp, win)
    win.viewport.view.zoom_extents(-4, -4, 28, 22)

    def grab():
        win.viewport.grabFramebuffer()
        image = win.viewport.grabFramebuffer()
        image = image.convertToFormat(image.Format.Format_RGB888)
        return np.frombuffer(image.constBits(), np.uint8).reshape(
            image.height(), image.bytesPerLine())[:, :3 * image.width()].astype(int)

    before = grab()
    if case == "copy":
        command = actions.copy_entities(fills, 1.0, 3.0)
    elif case == "copy many":
        command = actions.copy_entities(list(win.document.modelspace()), 0.0, 10.0)
    elif case == "few":
        command = actions.move_entities(fills, 1.0, 3.0)
    else:
        command = actions.TransformCommand(
            "MOVE", list(win.document.modelspace()), Matrix44.translate(1, 3, 0))
    win.tools._execute(command)
    at_once = grab()
    assert (abs(at_once - before) > 40).mean() > 0.01     # it shows
    win.tools._merge_timer.stop()
    win.regen_in_memory()
    _settle(qapp, win)
    assert not win.viewport._stamps
    assert (abs(at_once - grab()) > 40).mean() < 2e-4
