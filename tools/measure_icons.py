#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Write views/icon_fits.py: run it after drawing or changing an icon.

    QT_QPA_PLATFORM=offscreen venv/bin/python tools/measure_icons.py

Icons painted with letters are left out: each system has its own font, so the
program measures those where it runs.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

HEAD = '''# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The scale and shift of every command icon, for the line width of each
theme. Written by tools/measure_icons.py; do not edit."""

FITS = {
'''


def lettered() -> set:
    """The names of the icons painted with a font."""
    from PySide6.QtGui import QPainter

    from views import icons

    found, current = set(), []

    class Painter(QPainter):
        def drawText(self, *args):
            found.update(current)
            return super().drawText(*args)

    was, icons.QPainter = icons.QPainter, Painter
    try:
        for name, painter in icons._PAINTERS.items():
            current[:] = [name]
            painter()
    finally:
        icons.QPainter = was
    return found


def measure() -> dict:
    """{(name, line width): (scale, dx, dy)} for both themes."""
    from views import icons, theme

    out = {}
    letters = lettered()
    was = theme.is_dark
    try:
        for dark in (True, False):
            theme.is_dark = lambda name=None, dark=dark: dark
            for name, painter in icons._PAINTERS.items():
                if name not in letters:
                    out[name, icons._stroke()] = tuple(
                        round(float(v), 4) for v in icons._measure_fit(painter))
    finally:
        theme.is_dark = was
    return out


def main() -> None:
    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv)              # noqa: F841 - pixmaps need it
    rows = [f"    {key!r}: {fit!r},\n" for key, fit in sorted(measure().items())]
    (ROOT / "views" / "icon_fits.py").write_text(
        HEAD + "".join(rows) + "}\n", encoding="utf-8")
    print(len(rows), "written")


if __name__ == "__main__":
    main()
