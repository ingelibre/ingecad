# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The classic command window, floating over the drawing: a single box with
the running command, its prompt, its options -- which can be clicked -- and
what is being typed. The last lines of the history show above it for a
moment, letting clicks through to the drawing, or stay if they are pinned.

Muscle-memory semantics live here: Space and Enter both execute, Enter on
an empty prompt repeats the last command (the dispatcher handles that),
Esc cancels, Up/Down walk the input history. Autocompletion offers command
names and aliases.
"""
from __future__ import annotations

import re
from functools import partial

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPropertyAnimation,
    QRect,
    QSettings,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QFont,
    QKeyEvent,
    QSyntaxHighlighter,
    QTextCharFormat,
)
from PySide6.QtWidgets import (
    QCompleter,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from core.i18n.keywords import shown_options
from views import theme

#: the history stays open above the box instead of passing by
SETTING_HISTORY = "display/command_history"

_HISTORY_STYLE = """
QPlainTextEdit {
    background: @command_history;
    color: @text_well;
    border: 1px solid @border;
    border-radius: 6px;
    font-family: "Cascadia Mono", "Consolas", "DejaVu Sans Mono", monospace;
}
QScrollBar:vertical {
    background: transparent;
    border: none;
    width: 8px;
    margin: 0;
}
QScrollBar::handle:vertical {
    background: @grip;
    border-radius: 3px;
    min-height: 18px;
    margin: 0 1px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical,
QScrollBar::sub-page:vertical { background: transparent; }
"""

_STYLE = """
CommandLine { background: transparent; }
QFrame#command_box {
    background: @well;
    border: 1px solid @border;
    border-radius: 6px;
}
QFrame#command_box[typing="true"] { border-color: @icon_accent; }
QFrame#command_box QLineEdit {
    background: transparent;
    color: @text_well;
    border: none;
    padding: 5px 2px;
    font-family: "Cascadia Mono", "Consolas", "DejaVu Sans Mono", monospace;
}
QLabel#command_mark { color: @icon_accent; font-size: 17px; font-weight: bold; }
QLabel#command_name { color: @icon_accent; font-weight: bold; }
QLabel#command_prompt { color: @text_well; }
QToolButton#command_option {
    color: @text_well;
    background: @menu_button;
    border: 1px solid @border;
    border-radius: 4px;
    padding: 1px 5px;
}
QToolButton#command_pin {
    color: @note;
    background: transparent;
    border: none;
    padding: 0 5px;
}
QToolButton#command_pin:hover, QToolButton#command_pin:checked {
    color: @icon_accent;
}
QToolButton#command_option:hover { border-color: @icon_accent; }
QToolButton#command_option:pressed { background: @menu_button_pressed; }
"""


class _HistoryColors(QSyntaxHighlighter):
    """The history's text, untouched, read at a glance: "Command:" steps
    back, the command stands out and so do a prompt's options."""

    _OPTIONS = re.compile(r"\[[^\]]+\]")

    def highlightBlock(self, text: str) -> None:  # noqa: N802
        prefix = f"{tr('Command')}:"
        if text.startswith(prefix):
            self.setFormat(0, len(prefix), theme.color("note"))
            name = QTextCharFormat()
            name.setForeground(theme.color("icon_accent"))
            name.setFontWeight(QFont.Bold)
            self.setFormat(len(prefix), len(text) - len(prefix), name)
            return
        for found in self._OPTIONS.finditer(text):
            self.setFormat(found.start(), len(found.group()),
                           theme.color("icon_accent"))


def _option_text(words: str, key: str) -> str:
    """"Close C": the option and the letters that type it. The capitals
    that mark them in a prompt ("mOdo") are not needed beside them."""
    if words.upper() == key:
        return words
    if any(c.islower() for c in words):
        words = words[:1].upper() + words[1:].lower()
    return f"{words} {key}"


class _PromptLabel(QLabel):
    """A prompt that gives way when the window is narrow: cut at the end,
    whole in its tooltip and in the history."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._whole = ""
        self.setObjectName("command_prompt")

    def show_text(self, text: str) -> None:
        self._whole = text
        self.setToolTip(text)

    def wanted(self) -> int:
        """The pixels its whole text takes."""
        return self.fontMetrics().horizontalAdvance(self._whole)

    def fit(self, room: int) -> int:
        """Take at most ``room`` pixels; returns those taken."""
        text = self.fontMetrics().elidedText(self._whole, Qt.ElideRight, room)
        self.setText(text)
        self.setVisible(bool(text))
        return self.sizeHint().width() if text else 0


class _PromptEdit(QLineEdit):
    """Input line with AutoCAD keys: Space executes, Esc cancels."""

    submitted = Signal(str)
    cancelled = Signal()
    #: Ctrl+Z / Ctrl+Y here mean the drawing, not the typed text.
    undo_requested = Signal()
    redo_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._history: list[str] = []
        self._cursor = 0
        # True while the active tool takes literal text (dimension text
        # override): Space inserts a space instead of executing.
        self.raw_text_check = lambda: False
        # Tab and Shift+Tab with the typed text, offered to the running tool
        # (Tool.on_tab) before Qt moves the focus. True = used.
        self.tab_handler = lambda text, backwards: False
        # True while command names may be completed: at the Command: prompt.
        # While a command asks for a point or an option, what is typed is an
        # answer, and an inline command name after it would mislead.
        self.completion_check = lambda: True

    def _typed_text(self) -> str:
        """The text the user actually typed, without the inline suggestion.

        Muscle memory rules: "l" must run LINE (via the alias), not whatever
        completion happens to be highlighted. The inline suggestion sits as
        a trailing selection; strip it on execute (Tab/Right accept it).
        """
        text = self.text()
        if self.hasSelectedText():
            start = self.selectionStart()
            if start + len(self.selectedText()) == len(text):
                return text[:start]
        return text

    def event(self, event) -> bool:
        """Let the window's Undo/Redo shortcuts through.

        A QLineEdit claims Ctrl+Z for its own text undo by accepting the
        shortcut-override event, and the focus sits here the moment a command
        is typed — so pressing Ctrl+Z right after a TRIM undid nothing at
        all, which is not what that key means in a CAD. Declining the
        override hands it to the window, where it undoes the drawing.
        """
        if (event.type() == QEvent.KeyPress
                and event.key() in (Qt.Key_Tab, Qt.Key_Backtab)
                and not event.modifiers() & (Qt.ControlModifier
                                             | Qt.AltModifier)):
            backwards = (event.key() == Qt.Key_Backtab
                         or bool(event.modifiers() & Qt.ShiftModifier))
            if self.tab_handler(self._typed_text(), backwards):
                self.clear()
                return True
        if event.type() == QEvent.ShortcutOverride:
            mods = event.modifiers() & ~Qt.KeypadModifier
            if (mods, event.key()) in (
                    (Qt.ControlModifier, Qt.Key_Z),
                    (Qt.ControlModifier, Qt.Key_Y),
                    (Qt.ControlModifier | Qt.ShiftModifier, Qt.Key_Z)):
                event.ignore()
                return False
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        # A belt for the platforms where the override never arrives: the
        # drawing's undo, never the line edit's.
        if event.modifiers() & Qt.ControlModifier and key in (Qt.Key_Z,
                                                              Qt.Key_Y):
            if key == Qt.Key_Y or event.modifiers() & Qt.ShiftModifier:
                self.redo_requested.emit()
            else:
                self.undo_requested.emit()
            return
        if key in (Qt.Key_Return, Qt.Key_Enter) or (
            key == Qt.Key_Space and not self.text().endswith(" ")
            and self._space_executes()
        ):
            self.execute_typed()
            return
        if key == Qt.Key_Escape:
            self.clear()
            self.cancelled.emit()
            return
        if key == Qt.Key_Up and self._history:
            self._cursor = max(0, self._cursor - 1)
            self.setText(self._history[self._cursor])
            return
        if key == Qt.Key_Down and self._history:
            self._cursor = min(len(self._history), self._cursor + 1)
            self.setText(self._history[self._cursor]
                         if self._cursor < len(self._history) else "")
            return
        typed = bool(event.text()) and event.text().isprintable()
        super().keyPressEvent(event)
        if typed and not self.completion_check():
            self._drop_suggestion()

    def _drop_suggestion(self) -> None:
        """Take back the inline command name the completer has just put
        after the cursor (a trailing selection), keeping what was typed.
        The completer runs inside QLineEdit's own keyPressEvent, so it is
        undone right after it."""
        if not self.hasSelectedText():
            return
        text = self.text()
        start = self.selectionStart()
        if start + len(self.selectedText()) == len(text):
            self.setText(text[:start])

    def execute_typed(self) -> None:
        """Enter: run what is typed (nothing typed repeats, as ever)."""
        text = self._typed_text()
        stripped = text.strip()
        # adjacent duplicates collapse, like AutoCAD's recall list
        if stripped and (not self._history
                         or self._history[-1] != stripped):
            self._history.append(stripped)
        self._cursor = len(self._history)
        self.clear()
        self.submitted.emit(text)

    def _space_executes(self) -> bool:
        # Space acts as Enter — except while the active tool takes literal
        # text ("Enter dimension text <>:"), where it must stay a space.
        return not self.raw_text_check()


class _History(QPlainTextEdit):
    """The command history, a card above the box."""

    def tall(self, lines: int) -> int:
        self.ensurePolished()                  # the font is the style sheet's
        # a line of text is up to one pixel over the font's spacing, and one
        # that only half fits is left blank
        return lines * (self.fontMetrics().lineSpacing() + 1) + 14


class CommandLine(QWidget):
    """The typing box, floating at the foot of the drawing, and its history.

    Both are children of the same parent, side by side: the history lets the
    mouse through to the drawing under it, which a child of the box could
    not. The window says where they go (:meth:`place`)."""

    submitted = Signal(str)
    cancelled = Signal()
    undo_requested = Signal()
    redo_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("CommandLine")
        theme.style(self, _STYLE)

        self.setCursor(Qt.ArrowCursor)         # not the drawing's crosshair
        self.history = _History(parent if parent is not None else self)
        theme.style(self.history, _HISTORY_STYLE)
        self.history.hide()
        self._area = QRect()
        # only on while it fades: an effect is painted through a picture
        self._veil = QGraphicsOpacityEffect(self.history)
        self._veil.setEnabled(False)
        self.history.setGraphicsEffect(self._veil)
        self._fade = QPropertyAnimation(self._veil, b"opacity", self)
        self._fade.setDuration(self.FADE_MS)
        self._fade.setEndValue(0.0)
        self._fade.setEasingCurve(QEasingCurve.InOutQuad)
        self._fade.finished.connect(self._faded)
        self._last_words = QTimer(self)
        self._last_words.setSingleShot(True)
        self._last_words.setInterval(self.LAST_WORDS_MS)
        self._last_words.timeout.connect(self._settle_history)
        self.history.setReadOnly(True)
        self.history.setMaximumBlockCount(500)
        self.history.setFocusPolicy(Qt.NoFocus)

        self._colors = _HistoryColors(self.history.document())

        self.box = QFrame(self)
        self.box.setObjectName("command_box")
        self.input = _PromptEdit(self.box)
        self.input.setFrame(False)
        self.input.installEventFilter(self)
        mark = QLabel("›", self.box)
        mark.setObjectName("command_mark")
        self._name = QLabel(self.box)
        self._name.setObjectName("command_name")
        self._prompt = _PromptLabel(self.box)
        #: the running prompt's options, a button each
        self.option_buttons: list[QToolButton] = []
        self._shown = ("", "")
        self._last_prompt = ""
        #: the running command's name, or None at the Command: prompt
        self.running_check = lambda: None
        # what the command asks: beside the typing, or on a line of its own
        # above it when the drawing is too narrow for both (_fit_row)
        self._ask = QWidget(self.box)
        ask = QHBoxLayout(self._ask)
        ask.setContentsMargins(0, 0, 0, 0)
        ask.setSpacing(6)
        ask.addWidget(self._name)
        ask.addWidget(self._prompt)
        self._options = QHBoxLayout()
        self._options.setSpacing(3)
        ask.addLayout(self._options)
        #: the options there was no room for, in a menu
        self.more = QToolButton(self._ask)
        self.more.setObjectName("command_option")
        self.more.setText("…")
        self.more.setFocusPolicy(Qt.NoFocus)
        self.more.setCursor(Qt.PointingHandCursor)
        self.more.clicked.connect(self._show_more)
        self.more.hide()
        ask.addWidget(self.more)
        self._stacked = False
        rows = QVBoxLayout(self.box)
        rows.setContentsMargins(9, 0, 6, 0)
        rows.setSpacing(0)
        self._above = QHBoxLayout()
        self._above.setContentsMargins(0, 0, 0, 0)
        rows.addLayout(self._above)
        row = self._row = QHBoxLayout()
        row.setSpacing(6)
        rows.addLayout(row)
        row.addWidget(mark)
        row.addWidget(self._ask)
        row.addWidget(self.input, 1)
        self.pin = QToolButton(self.box)
        self.pin.setObjectName("command_pin")
        self.pin.setText("▴")
        self.pin.setCheckable(True)
        self.pin.setChecked(QSettings().value(SETTING_HISTORY, False, type=bool))
        self.pin.setFocusPolicy(Qt.NoFocus)
        self.pin.setToolTip(tr("Keep the command history open (F2: all of it)"))
        self.pin.toggled.connect(self._pin_history)
        row.addWidget(self.pin)
        self._name.hide()
        self._prompt.hide()
        self.input.setPlaceholderText(tr("Type a command"))
        self.input.submitted.connect(self.submitted)
        self.input.cancelled.connect(self.cancelled)
        self.input.undo_requested.connect(self.undo_requested)
        self.input.redo_requested.connect(self.redo_requested)

        # Classic command-line shortcut menu: Recent Commands / Copy /
        # Copy History / Paste (AutoCAD's own entries).
        for widget in (self.input, self.history):
            widget.setContextMenuPolicy(Qt.CustomContextMenu)
            widget.customContextMenuRequested.connect(
                lambda pos, w=widget: self._context_menu(w, pos))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.box)
        self._settle_history()

    # -- where it floats --------------------------------------------------------
    LAST_WORDS_MS = 7000        # how long the last lines stay up
    FADE_MS = 600               # and how long they take to go
    _LINES, _LINES_PINNED = 3, 8
    _FOOT = 12                  # from the drawing's lower edge
    _SIDE = 6                   # from its sides, at least
    _COLUMN = 920               # the width under which it is never squeezed

    def place(self, area: QRect) -> None:
        """Float in the middle of the foot of ``area`` (the drawing), in the
        parent's coordinates."""
        self._area = QRect(area)
        whole = area.width() - 2 * self._SIDE
        width = max(120, min(whole, max(self._COLUMN, round(whole * 0.6))))
        height = self._tall()
        self.setGeometry(area.x() + (area.width() - width) // 2,
                         area.bottom() + 1 - self._FOOT - height,
                         width, height)
        lines = self._LINES_PINNED if self.pin.isChecked() else self._LINES
        room = max(0, self.y() - 4 - area.y() - self._SIDE)
        tall = min(self.history.tall(lines), room)
        self.history.setGeometry(self.x(), self.y() - 4 - tall, width, tall)
        self._to_the_end()
        self.history.raise_()
        self.raise_()

    def _tall(self) -> int:
        """The box's height with one line or two, asked of its parts: right
        after the prompt moves, the layouts still answer for before."""
        self.input.ensurePolished()
        lines = self.input.sizeHint().height() + 2      # and the border
        if self._stacked:
            self.more.ensurePolished()
            lines += self._ABOVE + max(self.more.sizeHint().height(),
                                       self._name.sizeHint().height())
        return lines

    def _to_the_end(self) -> None:
        bar = self.history.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _pin_history(self, on: bool) -> None:
        QSettings().setValue(SETTING_HISTORY, bool(on))
        self._last_words.stop()
        self._settle_history()
        self.place(self._area)

    def _settle_history(self) -> None:
        """Up while pinned or just written to. Unpinned it only passes by:
        a click on it is a click on the drawing."""
        pinned = self.pin.isChecked()
        self.history.setAttribute(Qt.WA_TransparentForMouseEvents, not pinned)
        self.history.setVerticalScrollBarPolicy(
            Qt.ScrollBarAsNeeded if pinned else Qt.ScrollBarAlwaysOff)
        if self.isHidden():
            self._fade.stop()
            self.history.hide()
        elif pinned or self._last_words.isActive():
            self._fade.stop()                  # written to while it faded
            self._veil.setEnabled(False)
            self.history.show()
        elif self.history.isVisible():
            if self._fade.state() != QPropertyAnimation.Running:
                self._veil.setOpacity(1.0)
                self._veil.setEnabled(True)
                self._fade.setStartValue(1.0)
                self._fade.start()
        else:
            self.history.hide()

    def _faded(self) -> None:
        self.history.hide()
        self._veil.setEnabled(False)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._settle_history()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self._settle_history()          # at once, with no farewell

    # -- the running command ----------------------------------------------------
    def show_running(self, name: str, prompt: str) -> None:
        """What runs and what it asks, inside the typing box; both empty at
        the Command: prompt."""
        if (name, prompt) == self._shown:
            return
        self._shown = (name, prompt)
        head, options, _tail = shown_options(prompt)
        self._name.setText(name)
        self._name.setVisible(bool(name))
        self._prompt.show_text(head.rstrip(":").rstrip())
        for button in self.option_buttons:
            self._options.removeWidget(button)
            button.hide()
            button.deleteLater()
        self.option_buttons = []
        for words, key in options:
            button = QToolButton(self._ask)
            button.setObjectName("command_option")
            button.setText(_option_text(words, key))
            button.setToolTip(f"{words} ({key})")
            button.setFocusPolicy(Qt.NoFocus)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(partial(self._choose, key))
            self._options.addWidget(button)
            self.option_buttons.append(button)
        self.input.setPlaceholderText(
            "" if name or prompt else tr("Type a command"))
        self._fit_row()

    def refresh_running(self) -> None:
        name = self.running_check()
        if name is None:
            self.show_running("", "")
        else:
            self.show_running(name, self._last_prompt)

    def _choose(self, key: str, _checked: bool = False) -> None:
        """An option clicked is that option typed."""
        self.input.clear()
        self.submitted.emit(key)

    _TYPING = 195               # what the typing keeps of a shared line
    _ABOVE = 4                  # over the prompt's own line
    _LEAST_PROMPT = 80          # what the options leave of the prompt

    def _fit_row(self) -> None:
        """The typing keeps its room. When the prompt and its options do not
        fit beside it they take a line of their own above; there the options
        come first and the prompt is cut to what is left (the history has it
        entire). Options that still do not fit wait in the "..." menu."""
        name = self._name.sizeHint().width() if self._name.text() else 0
        widths = [b.sizeHint().width() + 4 for b in self.option_buttons]
        least = min(self._prompt.wanted(), self._LEAST_PROMPT)
        room = self.width() - name - self._TYPING
        if not self.option_buttons:
            least = self._prompt.wanted()
        self._ask.setVisible(bool(name or least))
        self._stack(bool(name or least) and sum(widths) + least > room)
        if self._stacked:
            room = self.width() - name - 40     # margins and spacing
        for_options = room - min(self._prompt.wanted(), self._LEAST_PROMPT)
        if sum(widths) > for_options:
            for_options -= self.more.sizeHint().width() + 6
        taken, whole = 0, True
        for button, wide in zip(self.option_buttons, widths):
            # the first that does not fit ends the list: no gaps in it
            whole = whole and taken + wide <= for_options
            button.setVisible(whole)
            taken += wide if whole else 0
        self.more.setVisible(not whole)
        if not whole:
            taken += self.more.sizeHint().width() + 6
        self._prompt.fit(max(0, room - taken))

    def _stack(self, on: bool) -> None:
        """What the command asks above the typing, or beside it."""
        if on == self._stacked:
            return
        self._stacked = on
        if on:
            self._row.removeWidget(self._ask)
            self._above.addWidget(self._ask, 0, Qt.AlignLeft)
            self._above.setContentsMargins(0, self._ABOVE, 0, 0)
        else:
            self._above.removeWidget(self._ask)
            self._row.insertWidget(1, self._ask)
            self._above.setContentsMargins(0, 0, 0, 0)
        self.box.layout().invalidate()
        self.layout().invalidate()
        if not self._area.isNull():
            self.place(self._area)

    def _show_more(self) -> None:
        menu = QMenu(self)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        for button in self.option_buttons:
            if button.isHidden():
                menu.addAction(button.toolTip()).triggered.connect(
                    button.click)
        menu.popup(self.more.mapToGlobal(
            self.more.rect().topLeft() - QPoint(0, menu.sizeHint().height())))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit_row()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self.input and event.type() in (QEvent.FocusIn,
                                                      QEvent.FocusOut):
            self.box.setProperty(
                "typing", "true" if event.type() == QEvent.FocusIn else "false")
            self.box.style().unpolish(self.box)
            self.box.style().polish(self.box)
        return super().eventFilter(watched, event)

    def theme_changed(self) -> None:
        """views.theme's hook: the history's colours are painted in it."""
        self._colors.rehighlight()

    def set_completions(self, names: list[str]) -> None:
        """Offer ``names`` as completions. Called again whenever commands
        are added or removed (plugins register theirs after the window is
        built): the existing completer keeps its settings and gets the new
        list."""
        current = self.input.completer()
        if current is not None and hasattr(current.model(), "setStringList"):
            current.model().setStringList(list(names))
            return
        completer = QCompleter(names, self.input)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        # Inline, not popup: a popup steals the first Enter (and can hijack
        # "l" into "LA"), breaking the type-alias-hit-Enter muscle memory.
        completer.setCompletionMode(QCompleter.InlineCompletion)
        self.input.setCompleter(completer)

    def echo(self, text: str) -> None:
        self.history.appendPlainText(text)
        self._prompt_open = False
        self._to_the_end()
        self._last_words.start()
        self._settle_history()

    def echo_prompt(self, text: str) -> None:
        """A command's prompt: written, and left open for its answer."""
        self.echo(text)
        self._prompt_open = True
        self._last_prompt = text
        self.refresh_running()

    def forget_prompt(self) -> None:
        """The running command is over: its last prompt must not come back
        with the answers of the next one (``echo_answer`` repeats it when a
        message was printed after it)."""
        self._prompt_open = False
        self._last_prompt = ""
        self.refresh_running()

    def echo_input(self, text: str) -> None:
        self.forget_prompt()                  # a new command starts afresh
        prompt = text.strip() or ""
        self.echo(f"{tr('Command')}: {prompt}")

    def echo_answer(self, text: str) -> None:
        """The answer to a command's prompt goes at the end of the prompt's
        own line, as AutoCAD's history reads ("Specify first point: 0,0").
        It was written as "Command: 0,0", as if a new command had been
        typed -- a number looked like a command name (Rafael's seventh
        review). A message printed after the prompt gets the prompt repeated
        with the answer."""
        answer = text.strip()
        if getattr(self, "_prompt_open", False):
            if answer:
                cursor = self.history.textCursor()
                cursor.movePosition(cursor.MoveOperation.End)
                cursor.insertText(" " + answer)
                self.history.setTextCursor(cursor)
            self._prompt_open = False
            return
        prompt = getattr(self, "_last_prompt", "")
        self.echo(f"{prompt} {answer}".strip() if prompt else answer)

    def type_ahead(self, event: QKeyEvent) -> None:
        """Forward a keystroke typed over the viewport (AutoCAD feel)."""
        self.input.setFocus()
        self.input.keyPressEvent(event)

    def recent_commands(self, count: int = 6) -> list[str]:
        """Most recent distinct command lines, newest first."""
        seen: list[str] = []
        for text in reversed(self.input._history):
            token = text.split()[0].upper() if text.split() else ""
            if token and token not in seen:
                seen.append(token)
            if len(seen) >= count:
                break
        return seen

    def _context_menu(self, widget, pos) -> None:
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtWidgets import QMenu

        menu = QMenu(self)
        recent = self.recent_commands()
        if recent:
            sub = menu.addMenu(tr("Recent Commands"))
            for name in recent:
                sub.addAction(name, lambda n=name: self.submitted.emit(n))
            menu.addSeparator()
        menu.addAction(tr("Copy"), lambda: (
            self.history.copy() if widget is self.history else self.input.copy()))
        menu.addAction(tr("Copy History"), lambda:
                       QGuiApplication.clipboard().setText(
                           self.history.toPlainText()))
        menu.addAction(tr("Paste"), self.input.paste)
        menu.exec(widget.mapToGlobal(pos))
