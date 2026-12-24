# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""A titled part of a page that folds away with a click on its title, the
piece IngeTrazo's preferences are made of."""
from __future__ import annotations

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QFrame, QSizePolicy, QToolButton, QVBoxLayout, QWidget


class FoldSection(QWidget):
    """Fill ``body``. Whether it is open is remembered under
    ``settings_key``."""

    def __init__(self, title: str, settings_key: str, parent=None) -> None:
        super().__init__(parent)
        self._key = settings_key
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        self.header = QToolButton(self)
        self.header.setText(title)
        self.header.setCheckable(True)
        self.header.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.header.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.header.setStyleSheet(
            "QToolButton { border: none; background: transparent; "
            "font-weight: bold; text-align: left; padding: 3px 0; }")
        column.addWidget(self.header)
        self.body = QFrame(self)
        self.body.setFrameShape(QFrame.StyledPanel)
        column.addWidget(self.body, 1)
        # as tall as its rows: the page's spare room stays below the last one
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.header.setChecked(str(QSettings().value(settings_key, "1")) != "0")
        self.show_body(self.header.isChecked())
        self.header.toggled.connect(self._toggled)

    def title(self) -> str:
        return self.header.text()

    def _toggled(self, on: bool) -> None:
        QSettings().setValue(self._key, "1" if on else "0")
        self.show_body(on)

    def show_body(self, on: bool) -> None:
        """Open or fold on screen only; a search does it without changing
        what is remembered."""
        self.header.setArrowType(Qt.DownArrow if on else Qt.RightArrow)
        self.body.setVisible(on)
