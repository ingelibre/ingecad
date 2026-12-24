# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""RECTANG's opposite corner is not bent by ORTHO, as in AutoCAD.

GeoCad Yaguareté had to patch this: with ORTHO on, the second click was
pulled onto a horizontal or vertical through the first corner, and the
command answered "Zero-size rectangle".
"""
from __future__ import annotations

import pytest


def test_ortho_leaves_the_opposite_corner_free(qapp):
    from views.main_window import MainWindow

    win = MainWindow()
    try:
        win.new_document()
        t = win.tools
        t.ortho_on = True
        win.dispatcher.submit("RECTANG")
        t.on_hover(0, 0, threshold_world=0.001)
        t.on_click(0, 0)
        t.on_hover(30, 20, threshold_world=0.001)
        t.on_click(30, 20)
        rects = list(win.document.modelspace().query("LWPOLYLINE"))
        assert len(rects) == 1, "no rectangle drawn"
        xs = sorted({round(p[0], 6) for p in rects[0].get_points("xy")})
        ys = sorted({round(p[1], 6) for p in rects[0].get_points("xy")})
        assert (xs, ys) == ([0, 30], [0, 20])
        # a LINE after it still obeys ORTHO
        win.dispatcher.submit("LINE")
        t.on_hover(0, 0, threshold_world=0.001)
        t.on_click(0, 0)
        t.on_hover(-40, -3, threshold_world=0.001)
        assert t.resolved_point(-40, -3) == (-40, 0)
        t.cancel()
    finally:
        win.document.dirty = False
        win.close()


@pytest.mark.parametrize("command", ["PLOTWINDOW", "ZOOMWINDOW", "MTEXT"])
def test_ortho_leaves_every_window_corner_free(qapp, monkeypatch, command):
    """#171: PLOT's Window never took its second corner with ORTHO on -- the
    point was bent flat and "a line is not a window"."""
    from views.main_window import MainWindow

    win = MainWindow()
    try:
        win.new_document()
        t = win.tools
        t.ortho_on, t.osnap_on, t.polar_on = True, False, False
        got = []
        win._plot_window_callback = got.append
        monkeypatch.setattr(t, "zoom_to_window", got.append, raising=False)
        monkeypatch.setattr(t, "open_mtext_editor",
                            lambda a, b, _h: got.append((*a, *b)), raising=False)
        t.start_tool(command)
        for x, y in ((10, 10), (60, 40)):
            t.on_hover(x, y)
            t.on_click(x, y)
        for _ in range(4):
            qapp.processEvents()
        assert t.tool is None, "still asking for the corner"
        assert [tuple(r) for r in got] == [(10, 10, 60, 40)]
    finally:
        win.document.dirty = False
        win.close()


def test_the_other_corner_prompts_are_free_of_ortho_too():
    """Every tool that asks for an opposite corner says so to ORTHO."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    files = [*root.glob("tools/*.py"), *root.glob("plugins/*/tools.py")]
    asking = 0
    for path in files:
        for body in re.split(r"^(?=class )", path.read_text("utf-8"), flags=re.M):
            if 'prompt("Specify opposite corner:")' not in body:
                continue
            if "class TrimTool" in body or "_cross_anchor" in body:
                continue        # keeps no last point: ORTHO has no anchor
            asking += 1
            assert "def ortho_applies" in body, body.split("\n", 1)[0]
    assert asking >= 7
