# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The command line as one box: what runs, what it asks and its options."""
from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from core import i18n
from core.i18n.keywords import shown_options
from views import theme
from views.main_window import MainWindow


@pytest.fixture
def win(qapp, clean_settings):
    window = MainWindow()
    window.resize(1500, 800)
    window.show()
    window.new_document()
    yield window
    window.document.dirty = False
    window.close()


def _box(win):
    line = win.command_line
    return line._name.text(), [b.toolTip() for b in line.option_buttons]


def test_a_prompt_is_read_in_pieces():
    assert shown_options("Specify next point or [Close/Undo]:") == (
        "Specify next point or", [("Close", "C"), ("Undo", "U")], ":")
    assert shown_options("Designe [mOdo(O)/Último/?] <Modo>:") == (
        "Designe", [("mOdo", "O"), ("Último", "U"), ("?", "?")], "<Modo>:")
    assert shown_options("Specify first point:")[1] == []


def test_the_box_says_what_runs_and_clears_when_it_ends(win):
    assert _box(win) == ("", [])
    for text in ("LINE", "0,0", "10,0", "10,8"):
        win._on_command_submitted(text)
    assert _box(win) == ("LINE", ["Close (C)", "Undo (U)"])
    win._on_prompt_cancelled()
    assert _box(win) == ("", [])
    assert win.command_line.input.placeholderText()


@pytest.mark.parametrize("language", ["en", "es"])
def test_a_clicked_option_is_the_option_typed(win, language):
    i18n.set_language(language)
    try:
        for text in ("LINE", "0,0", "10,0", "10,8"):
            win._on_command_submitted(text)
        close = win.command_line.option_buttons[0]
        QTest.mouseClick(close, Qt.LeftButton)
        lines = list(win.document.modelspace().query("LINE"))
        assert len(lines) == 3 and win.tools.tool is None
        assert (lines[-1].dxf.end.x, lines[-1].dxf.end.y) == (0, 0)
        assert _box(win) == ("", [])
        assert win.command_line.history.toPlainText().rstrip().endswith(": C")
    finally:
        i18n.set_language("en")


def test_the_options_leave_room_to_type(win):
    for text in ("PLINE", "0,0"):
        win._on_command_submitted(text)
    line = win.command_line
    for width in (1400, 700, 400, 260):
        line.resize(width, 110)
        line._fit_row()
        line.box.layout().activate()
        used = line._name.sizeHint().width() + sum(
            w.sizeHint().width() for w in [line._prompt, *line.option_buttons]
            if not w.isHidden())
        assert width - used >= 120, width


def test_typing_stays_as_it_was(win, qapp):
    line = win.command_line
    line.input.setFocus()
    QTest.keyClicks(line.input, "l")
    QTest.keyClick(line.input, Qt.Key_Space)             # Space is Enter
    assert win.tools.tool.name == "LINE"
    assert line._name.text() == "LINE"
    QTest.keyClick(line.input, Qt.Key_Escape)
    assert win.tools.tool is None and line._name.text() == ""


def test_the_historys_colours_follow_the_theme(win, qapp):
    line = win.command_line
    win._on_command_submitted("LINE")

    def shade():
        block = line.history.document().lastBlock()
        while not block.text().startswith("Command:"):
            block = block.previous()
        layout = block.layout()               # each held: Qt owns the next
        ranges = layout.formats()
        name = ranges[-1].format
        brush = name.foreground()
        return brush.color().name()

    before = theme.choice()
    try:
        for name in (theme.DARK, theme.LIGHT):
            theme.choose(name)
            assert shade() == theme.value("icon_accent")
    finally:
        theme.choose(before)


def test_the_last_line_of_the_history_sits_at_its_foot(win, qapp):
    history = win.command_line.history
    for n in range(30):
        win.command_line.echo(str(n))
    qapp.processEvents()
    history.setFixedHeight(history.sizeHint().height())
    win.command_line.echo("last")
    qapp.processEvents()
    shown = (history.document().blockCount()
             - history.verticalScrollBar().value())
    assert shown == 4


def test_it_stands_in_the_middle_of_a_wide_window(win, qapp):
    line = win.command_line
    line.setParent(None)
    line.show()
    try:
        for width, wide in ((1800, True), (1400, True), (600, False)):
            line.resize(width, 110)
            qapp.processEvents()
            left, box = line.box.x(), line.box.width()
            assert abs(left - (width - left - box)) <= 1, width     # centred
            assert line.history.x() == left
            assert (box < width * 0.7) is wide, width
            assert box >= min(width - 12, 800)
    finally:
        win._command_dock.setWidget(line)


def test_it_does_not_keep_the_window_from_narrowing(win, qapp):
    before = win.command_line.minimumSizeHint().width()
    for text in ("PLINE", "0,0"):
        win._on_command_submitted(text)
    qapp.processEvents()
    assert win.command_line.minimumSizeHint().width() == before <= 300
