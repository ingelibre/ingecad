# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""No dialog waits for an answer while an AI tool runs.

A program calling through MCP cannot press a button, and whoever is at
the screen did not ask for the dialog: a tool that opened one would hang
the call, and the window with it. So while a tool runs, a modal dialog or
a pop-up menu that appears is cancelled (as Esc does) and what it said is
kept, to go back with the result. The questions the user MUST answer do
not come this way: they are asked with ``confirm`` (core.ai.tools), under
:func:`letting_dialogs`.
"""
from __future__ import annotations

from contextlib import contextmanager

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QMessageBox

#: the guards at work, innermost last
_GUARDS: list = []


class DialogGuard(QObject):
    """Cancels dialogs; ``said`` holds their texts."""

    def __init__(self) -> None:
        super().__init__()
        self.said: list[str] = []
        self.paused = False

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Show and not self.paused:
            if isinstance(obj, QDialog) and obj.isModal():
                text = obj.text() if isinstance(obj, QMessageBox) \
                    else obj.windowTitle()
                self.said.append(text or type(obj).__name__)
                QTimer.singleShot(0, obj.reject)
            elif isinstance(obj, QMenu):
                self.said.append(obj.title() or "menu")
                QTimer.singleShot(0, obj.close)
        return False


@contextmanager
def no_dialogs():
    """Yields the list of what the cancelled dialogs said."""
    app = QApplication.instance()
    if app is None:                      # headless: nothing to open
        yield []
        return
    guard = DialogGuard()
    app.installEventFilter(guard)
    _GUARDS.append(guard)
    try:
        yield guard.said
    finally:
        _GUARDS.remove(guard)
        app.removeEventFilter(guard)


@contextmanager
def letting_dialogs():
    """For the question the user must answer."""
    guards = [g for g in _GUARDS if not g.paused]
    for guard in guards:
        guard.paused = True
    try:
        yield
    finally:
        for guard in guards:
            guard.paused = False
