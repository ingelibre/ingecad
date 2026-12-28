# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The icons' sizes are measured beforehand (tools/measure_icons.py)."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def letters(monkeypatch):
    """The names of the icons painted with a font, which each system has its
    own of."""
    from PySide6.QtGui import QPainter

    from views import icons

    found = set()
    current = []

    class Painter(QPainter):
        def drawText(self, *args):
            found.update(current)
            return super().drawText(*args)

    monkeypatch.setattr(icons, "QPainter", Painter)
    for name, painter in icons._PAINTERS.items():
        current[:] = [name]
        painter()
    monkeypatch.undo()
    return found


def test_the_table_is_what_the_icons_measure(qapp, letters):
    from tools.measure_icons import measure
    from views.icon_fits import FITS

    now = measure()
    assert set(now) == set(FITS), "run tools/measure_icons.py"
    stale = [key for key, fit in now.items() if key[0] not in letters
             and any(abs(a - b) > 0.35 for a, b in zip(fit, FITS[key]))]
    assert not stale, f"run tools/measure_icons.py: {stale}"
    assert len(letters) < len(FITS) / 4


def test_a_start_measures_no_icon_and_loads_no_network_code():
    program = (
        "import os, sys\n"
        "from PySide6.QtWidgets import QApplication\n"
        "app = QApplication([])\n"
        "from views import icons\n"
        "def measured(painter): raise SystemExit('measured an icon')\n"
        "icons._measure_fit = measured\n"
        "from views.main_window import MainWindow\n"
        "window = MainWindow()\n"
        "print('urllib.request' in sys.modules, flush=True)\n"
        "os._exit(0)\n")
    done = subprocess.run([sys.executable, "-c", program], cwd=ROOT, text=True,
                          capture_output=True, timeout=120)
    assert done.stdout.strip() == "False", done.stdout + done.stderr[-2000:]
