# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Custom title bar, in the colours of the interface theme.

On GNOME/Wayland the Qt decoration plugins color the title bar from the
*system* color scheme (org.freedesktop.appearance), so a light desktop theme
forces a light bar no matter what the app palette says. The only way to keep
the chrome of one theme is to own the bar: frameless window + this widget.
Dragging and snapping stay native through QWindow.startSystemMove().

Windows keeps the system's frame (see :func:`own_frame`), which Qt paints
dark there to match the application's color scheme.
"""
from __future__ import annotations

import os

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolButton, QWidget

from core import paths
from views import theme

HEIGHT = 34

#: ``own`` or ``system`` forces that frame on any platform: a tester's A/B
#: switch (the same build with and without the bar), not a user setting.
ENV_FRAME = "INGECAD_FRAME"


def own_frame() -> bool:
    """Does the main window draw its own title bar, without a system frame?

    Everywhere but on Windows. There a frameless window is a WS_POPUP, and
    maximized it can cover the whole monitor (an auto-hidden taskbar leaves
    the work area as large as the screen). A window with an OpenGL surface
    that does so can be taken for full screen, and no other window of the
    application is then composed above it ("Fullscreen OpenGL Based Windows"
    in Qt's notes on Windows). It is the best explanation so far of the
    menus that opened and were never seen (#79, #101): measured by a
    reporter, not yet cured on a Windows machine. With the system's frame
    the surface leaves the title bar out, so it cannot cover the monitor.
    """
    forced = os.environ.get(ENV_FRAME, "").strip().lower()
    if forced in ("own", "system"):
        return forced == "own"
    return not paths.on_windows()


_STYLE = """
TitleBar {
    background: @title_bg;
}
TitleBar QLabel {
    color: @title_text;
    font-weight: bold;
}
TitleBar QToolButton {
    border: none;
    background: transparent;
    color: @title_text;
    font-size: 13px;
    padding: 0px;
}
TitleBar QToolButton:hover {
    background: @title_hover;
}
TitleBar QToolButton#close:hover {
    background: @title_close;
    color: @title_close_text;
}
"""


class TitleBar(QWidget):
    """Title text centered, window buttons on the right, native drag."""

    def __init__(self, window) -> None:
        super().__init__(window)
        self._window = window
        self.setFixedHeight(HEIGHT)
        self.setAttribute(Qt.WA_StyledBackground, True)
        theme.style(self, _STYLE)
        self.setAutoFillBackground(True)

        self._title = QLabel(window.windowTitle(), self)
        self._title.setAlignment(Qt.AlignCenter)
        window.windowTitleChanged.connect(self._title.setText)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 6, 0)
        layout.setSpacing(2)
        # Left spacer mirrors the buttons' width so the title stays centered.
        self._left_pad = QWidget(self)
        layout.addWidget(self._left_pad)
        layout.addWidget(self._title, 1)
        self._btn_min = self._button("–", window.showMinimized)
        self._btn_max = self._button("□", self._toggle_maximized)
        self._btn_close = self._button("✕", window.close, object_name="close")
        for btn in (self._btn_min, self._btn_max, self._btn_close):
            layout.addWidget(btn)
        self._left_pad.setFixedWidth(3 * 34 + 2 * 2)

    def _button(self, glyph: str, slot, object_name: str = "") -> QToolButton:
        btn = QToolButton(self)
        btn.setText(glyph)
        btn.setFixedSize(QSize(34, HEIGHT - 6))
        btn.setFocusPolicy(Qt.NoFocus)
        if object_name:
            btn.setObjectName(object_name)
        btn.clicked.connect(slot)
        return btn

    def _toggle_maximized(self) -> None:
        if self._window.isMaximized():
            self._window.showNormal()
        else:
            self._window.showMaximized()

    # -- native move ----------------------------------------------------------
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.LeftButton:
            handle = self._window.windowHandle()
            if handle is not None:
                handle.startSystemMove()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.LeftButton:
            self._toggle_maximized()
            return
        super().mouseDoubleClickEvent(event)
