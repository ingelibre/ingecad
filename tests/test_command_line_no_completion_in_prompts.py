# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Command names are completed at the Command: prompt only.

While a command asks for a point or an option, what is typed is an answer,
not a command, but the inline completer still offered command names:
"ci" showed "CIRCLE" selected after the cursor while LINE asked for its next
point, and with the plugins' commands in the list (#152) an option such as
"tipo de apertura" showed "TIPOLOGIAS" after "tipo". IngeCAD itself submits
only the typed text, but the suggestion misleads the user, Tab/Right would
accept it as the answer, and a tool that reads the line edit's text gets
the suggestion. Completion now runs only when no command is active.
"""
from __future__ import annotations

import pytest
from PySide6.QtTest import QTest


@pytest.fixture
def win(qapp, clean_settings):
    from views.main_window import MainWindow

    w = MainWindow()
    w.new_document()
    w.show()
    # Qt completes inline only in the line edit that has the focus, and
    # under Xvfb no window manager gives it to a window on its own.
    w.activateWindow()
    assert QTest.qWaitForWindowActive(w)
    yield w
    if w.tools.active():
        w.tools.cancel()
    w.document.dirty = False
    w.close()


def _type(win, qapp, text):
    edit = win.command_line.input
    edit.setFocus()
    QTest.keyClicks(edit, text)
    qapp.processEvents()
    return edit


def test_the_command_prompt_still_completes(win, qapp):
    edit = _type(win, qapp, "circ")
    assert edit.text().upper().startswith("CIRC") and len(edit.text()) > 4
    assert edit.hasSelectedText()            # the inline suggestion
    assert edit._typed_text() == "circ"


def test_an_answer_to_a_running_command_is_not_completed(win, qapp):
    win._on_command_submitted("LINE")
    assert win.tools.active()
    edit = _type(win, qapp, "circ")
    assert edit.text() == "circ"
    assert not edit.hasSelectedText()


def test_completion_comes_back_when_the_command_ends(win, qapp):
    win._on_command_submitted("LINE")
    _type(win, qapp, "ci").clear()
    win.tools.cancel()
    qapp.processEvents()
    edit = _type(win, qapp, "circ")
    assert edit.hasSelectedText() and edit._typed_text() == "circ"
