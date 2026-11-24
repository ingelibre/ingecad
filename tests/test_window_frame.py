# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The main window's frame: IngeCAD's own, and the system's on Windows.

#79 and #101: on Windows, maximized from the title bar's button, the menus
opened and never reached the screen. The window was a frameless one with an
OpenGL surface as large as the monitor. Nothing here proves the cure -- that
takes Windows -- only that Windows gets the system's frame, whole, and that
the other platforms keep the one they had.
"""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest


@pytest.fixture
def make(qapp, monkeypatch):
    from core import paths
    from views.main_window import MainWindow

    monkeypatch.delenv("INGECAD_FRAME", raising=False)
    made = []

    def build(windows: bool) -> MainWindow:
        # the window only: where the user's files live is another question,
        # and asking it as Windows does would write outside the test folder
        real = paths.on_windows
        monkeypatch.setattr("views.title_bar.paths.on_windows",
                            lambda: windows)
        from views.title_bar import own_frame

        frame = own_frame()
        monkeypatch.setattr(paths, "on_windows", real)
        monkeypatch.setattr("views.main_window.own_frame", lambda: frame)
        win = MainWindow()
        win.new_document("m")
        win.resize(1000, 700)
        win.show()
        qapp.processEvents()
        made.append(win)
        return win

    yield build
    for win in made:
        win.document.dirty = False
        win.close()


def _press_on_the_left_edge(win, monkeypatch) -> list:
    handle = win.windowHandle()
    edges: list = []
    monkeypatch.setattr(handle, "startSystemResize",
                        lambda e: edges.append(e) or True, raising=False)
    at = QPoint(2, win.height() // 2)
    QTest.mousePress(handle, Qt.LeftButton, Qt.NoModifier, at)
    QTest.mouseRelease(handle, Qt.LeftButton, Qt.NoModifier, at)
    return edges


def test_windows_keeps_the_system_frame(make, monkeypatch):
    from views.title_bar import TitleBar

    win = make(windows=True)
    assert not win.windowFlags() & Qt.FramelessWindowHint
    assert win.findChild(TitleBar) is None          # not two title bars
    assert win._menu_bar.isVisible()
    # the system's borders resize: the first pixels belong to the toolbars
    assert _press_on_the_left_edge(win, monkeypatch) == []


def test_the_other_platforms_keep_their_own_frame(make, monkeypatch):
    from views.title_bar import TitleBar

    win = make(windows=False)
    assert win.windowFlags() & Qt.FramelessWindowHint
    assert win.findChild(TitleBar) is not None
    assert _press_on_the_left_edge(win, monkeypatch) == [Qt.LeftEdge]


@pytest.mark.parametrize("value,own", [("own", True), ("system", False),
                                       ("SYSTEM", False)])
@pytest.mark.parametrize("windows", [True, False])
def test_a_tester_can_force_either_frame(monkeypatch, value, own, windows):
    from views import title_bar

    monkeypatch.setattr(title_bar.paths, "on_windows", lambda: windows)
    monkeypatch.setenv(title_bar.ENV_FRAME, value)
    assert title_bar.own_frame() is own
