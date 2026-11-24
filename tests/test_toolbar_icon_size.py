# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Options > Display sets the size of the toolbar icons."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QSettings, QSize, Qt
from PySide6.QtWidgets import QToolBar, QToolButton

from views import icons


@pytest.fixture
def make(qapp):
    from views.main_window import MainWindow

    made = []

    def build() -> MainWindow:
        win = MainWindow()
        win.new_document("mm")
        win.resize(1200, 800)
        win.show()
        qapp.processEvents()
        made.append(win)
        return win

    QSettings().remove(icons.SETTING_TOOLBAR_ICON)
    yield build
    QSettings().remove(icons.SETTING_TOOLBAR_ICON)
    for win in made:
        win.document.dirty = False
        win.close()


def _sizes(win) -> set:
    bars = win.findChildren(QToolBar, options=Qt.FindDirectChildrenOnly)
    assert len(bars) > 5
    return {bar.iconSize().toTuple() for bar in bars}


def _button(win) -> QToolButton:
    bar = win.findChild(QToolBar, "modify_toolbar")
    return bar.widgetForAction(bar.actions()[0])


def _choose(win, size: int) -> None:
    from views.options_dialog import OptionsDialog

    dialog = OptionsDialog(win)
    dialog.toolbar_icons.setCurrentIndex(dialog.toolbar_icons.findData(size))
    dialog.apply()


def test_nothing_chosen_is_the_size_there_always_was(make):
    assert _sizes(make()) == {(24, 24)}


@pytest.mark.parametrize("size", [16, 32, 48])
def test_the_choice_reaches_every_bar_at_once_and_the_next_session(
        make, qapp, size):
    win = make()
    before = _button(win).sizeHint().width()
    _choose(win, size)
    qapp.processEvents()
    assert _sizes(win) == {(size, size)}
    grown = _button(win).sizeHint().width()
    assert grown - before == size - 24              # and the buttons with it
    later = QToolBar("later", win)                  # a plugin turned on now
    win.addToolBar(later)
    assert later.iconSize() == QSize(size, size)
    assert _sizes(make()) == {(size, size)}
    _choose(win, 24)
    assert _sizes(win) == {(24, 24)}


def test_a_nonsense_size_is_the_normal_one(make):
    QSettings().setValue(icons.SETTING_TOOLBAR_ICON, 33)
    assert icons.toolbar_icon_size() == 24


def test_every_icon_fills_the_larger_sizes(qapp):
    """A pixmap is never enlarged: with only the 24 px one, a 48 px button
    was a small icon in a large frame."""
    for name in icons._PAINTERS:
        icon = icons.command_icon(name)
        for size in icons.TOOLBAR_SIZES:
            assert icon.actualSize(QSize(size, size)) == QSize(size, size), name
        # the same drawing: every pixel the 24 px one inks, the 48 px inks too
        small = icon.pixmap(QSize(24, 24)).toImage()
        big = icon.pixmap(QSize(48, 48)).toImage()
        lost = inked = 0
        for x in range(24):
            for y in range(24):
                if small.pixelColor(x, y).alpha() < 128:
                    continue
                inked += 1
                lost += not any(big.pixelColor(2 * x + i, 2 * y + j).alpha()
                                for i in (0, 1) for j in (0, 1))
        assert inked and lost <= inked * 0.05, (name, lost, inked)


def test_the_normal_size_paints_the_same_pixels_as_before(qapp):
    for name, painter in icons._PAINTERS.items():
        assert (icons.command_icon(name).pixmap(QSize(24, 24)).toImage()
                == painter().toImage()), name
