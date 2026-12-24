# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The command line as one box: what runs, what it asks and its options."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMenu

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


def _narrow(win, width):
    line = win.command_line
    area = line._area
    line.place(QRect(area.x(), area.y(), width, area.height()))
    # the moment before the window hears of it and puts the line back
    for part in (line._ask, line.box, line):     # the inner answers first
        part.layout().invalidate()
        part.layout().activate()
    line.box.layout().activate()
    line._ask.layout().activate()


def test_the_options_leave_room_to_type(win):
    for text in ("PLINE", "0,0"):
        win._on_command_submitted(text)
    line = win.command_line
    for width in (1400, 700, 440, 260):
        _narrow(win, width)
        assert line.input.width() >= 120, width
        for part in (line.input, line.more):       # nothing squashed
            assert part.isHidden() or part.height() >= part.sizeHint().height()
        # nothing past the box's edge, and the prompt always says something
        assert line._ask.geometry().right() <= line.box.width(), width
        assert len(line._prompt.text()) > 5, width
        area = line._area
        assert line.geometry().bottom() <= area.bottom()


def test_on_a_narrow_drawing_the_prompt_goes_above_the_typing(win):
    line = win.command_line
    alone = line.height()
    for text in ("PLINE", "0,0"):
        win._on_command_submitted(text)
    assert line.height() == alone and line.more.isHidden()
    _narrow(win, 440)
    assert line._ask.geometry().bottom() <= line.input.geometry().top() + 1
    assert line.height() > alone
    win._on_prompt_cancelled()                # and back to a single line
    assert line.height() == alone


def test_the_options_that_do_not_fit_wait_in_a_menu(win):
    for text in ("PLINE", "0,0"):
        win._on_command_submitted(text)
    line = win.command_line
    _narrow(win, 260)
    hidden = [b.toolTip() for b in line.option_buttons if b.isHidden()]
    assert hidden and not line.more.isHidden()
    line.more.click()
    menu = line.findChild(QMenu)
    assert [a.text() for a in menu.actions()] == hidden
    chosen = []
    line.submitted.connect(chosen.append)
    menu.actions()[-1].trigger()
    assert chosen == [hidden[-1][-2]]
    menu.close()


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


def test_it_floats_in_the_middle_of_the_drawings_foot(win, qapp):
    line, view = win.command_line, win.viewport
    for width in (1900, 1500, 900):
        win.resize(width, 800)
        qapp.processEvents()
        here = QRect(line.mapTo(win, QPoint(0, 0)), line.size())
        canvas = QRect(view.mapTo(win, QPoint(0, 0)), view.size())
        assert canvas.contains(here), width                 # over it
        assert abs(here.center().x() - canvas.center().x()) <= 1
        assert 5 < canvas.bottom() - here.bottom() < 30
        assert here.width() <= max(920, canvas.width() * 0.61)
        assert here.width() >= min(canvas.width() - 12, 900)


def test_the_last_lines_pass_by_and_let_clicks_through(win, qapp):
    line, view = win.command_line, win.viewport
    host = line.parentWidget()
    line.echo("hello")
    history = line.history
    assert history.isVisible() and not history.geometry().intersects(
        line.geometry())
    assert (history.document().blockCount()
            - history.verticalScrollBar().value()) <= 3
    assert host.childAt(history.geometry().center()) is view
    assert host.childAt(line.geometry().center()) is not view
    line._last_words.setInterval(1)
    line.echo("bye")
    QTest.qWait(line.FADE_MS // 2)
    assert history.isVisible() and 0 < line._veil.opacity() < 1   # fading
    line._last_words.setInterval(line.LAST_WORDS_MS)
    line.echo("wait")                                  # written to: back whole
    assert history.isVisible() and not line._veil.isEnabled()
    QTest.qWait(line.FADE_MS + 200)
    assert history.isVisible()
    line._last_words.stop()
    line._settle_history()
    QTest.qWait(line.FADE_MS + 200)
    assert not history.isVisible() and line.isVisible()


def test_a_pinned_history_stays_and_is_remembered(win, qapp):
    line = win.command_line
    host = line.parentWidget()
    for n in range(30):
        line.echo(str(n))
    line._last_words.stop()
    line._settle_history()
    QTest.mouseClick(line.pin, Qt.LeftButton)
    history = line.history
    assert history.isVisible()
    qapp.processEvents()
    line.echo("last")
    qapp.processEvents()
    assert (history.document().blockCount()
            - history.verticalScrollBar().value()) == 8
    under = host.childAt(history.geometry().center())
    assert history.isAncestorOf(under)                      # scrolls, copies
    win._toggle_command_line()
    assert not history.isVisible() and not line.isVisible()
    win._toggle_command_line()
    assert history.isVisible() and line.isVisible()
    other = MainWindow()
    try:
        assert other.command_line.pin.isChecked()
    finally:
        other.close()


@pytest.mark.parametrize("language", ["en", "es"])
def test_every_option_of_a_polyline_fits_on_a_common_screen(win, language):
    i18n.set_language(language)
    try:
        for text in ("PLINE", "0,0", "10,0"):
            win._on_command_submitted(text)
        buttons = win.command_line.option_buttons
        assert len(buttons) == 6
        assert [b for b in buttons if b.isHidden()] == []
        assert not win.command_line._prompt.isHidden()
    finally:
        i18n.set_language("en")
