# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The UCS icon and the axis lines can be turned off, and stay off.

The icon's pixels are painted here; the axis lines are OpenGL's, and their
pixels are in test_ucs_pixels.py, which needs a real context.
"""
from __future__ import annotations

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QImage, QPainter

from views import viewport as vp


@pytest.fixture
def make(qapp):
    from views.main_window import MainWindow

    made = []

    def build() -> MainWindow:
        win = MainWindow()
        win.new_document("mm")
        win.resize(1000, 700)
        made.append(win)
        return win

    for key in (vp.SETTING_UCSICON, vp.SETTING_AXES):
        QSettings().remove(key)
    yield build
    for key in (vp.SETTING_UCSICON, vp.SETTING_AXES):
        QSettings().remove(key)
    for win in made:
        win.document.dirty = False
        win.close()


def _icon_painted(win) -> bool:
    img = QImage(win.viewport.size(), QImage.Format_ARGB32)
    img.fill(0)
    painter = QPainter(img)
    win.viewport._draw_ucs_icon(painter)
    painter.end()
    return any(img.pixel(x, y) for x in range(img.width())
               for y in range(img.height()))


def test_both_are_shown_until_turned_off(make):
    win = make()
    assert _icon_painted(win)
    assert win.viewport._shows_axes(on_paper=False)
    assert not win.viewport._shows_axes(on_paper=True)


@pytest.mark.parametrize("name", ["UCSICON", "ucsicon"])
def test_ucsicon_asks_and_the_next_session_remembers(make, name):
    win = make()
    win._on_command_submitted(name)
    win._on_command_submitted("maybe")       # refused, and asked again
    assert _icon_painted(win)
    win._on_command_submitted("off")
    assert not _icon_painted(win)
    assert not _icon_painted(make())
    win._on_command_submitted(name)
    win._on_command_submitted("")            # Enter keeps it
    assert not _icon_painted(win)
    win._on_command_submitted(name)
    win._on_command_submitted("ON")
    assert _icon_painted(win) and _icon_painted(make())


def test_options_turns_each_off_on_its_own(make):
    from views.options_dialog import OptionsDialog

    win = make()
    dialog = OptionsDialog(win)
    assert dialog.show_ucsicon.isChecked() and dialog.show_axes.isChecked()
    dialog.show_axes.setChecked(False)
    dialog.apply()
    assert _icon_painted(win)
    assert not win.viewport._shows_axes(on_paper=False)

    dialog.show_ucsicon.setChecked(False)
    dialog.apply()
    assert not _icon_painted(win)
    again = OptionsDialog(make())
    assert not again.show_ucsicon.isChecked()
    assert not again.show_axes.isChecked()
