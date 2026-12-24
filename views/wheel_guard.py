# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Fields in a scrolling page answer the wheel only when they have the focus.

A settings page is nearly all fields: a wheel notch meant to scroll it
landed on whichever one was under the pointer and changed its value.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QAbstractSpinBox, QComboBox, QSlider, QWidget


class _WheelGuard(QObject):
    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Wheel and not obj.hasFocus():
            event.ignore()          # on to the scroll area that wanted it
            return True
        return False


def guard_wheel(root: QWidget) -> None:
    """Every field under ``root`` as it stands. The default focus policy
    lets the first notch give the field the focus and the next one change
    it: only a click and the Tab key do now."""
    guard = _WheelGuard(root)
    for kind in (QAbstractSpinBox, QComboBox, QSlider):
        for field in root.findChildren(kind):
            field.setFocusPolicy(Qt.StrongFocus)
            field.installEventFilter(guard)
