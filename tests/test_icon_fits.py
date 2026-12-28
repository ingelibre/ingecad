# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The icons' sizes are measured beforehand (tools/measure_icons.py)."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_the_table_is_what_the_icons_measure(qapp):
    from tools.measure_icons import measure
    from views.icon_fits import FITS

    now = measure()
    assert set(now) == set(FITS), "run tools/measure_icons.py"
    stale = [key for key, fit in now.items()
             if any(abs(a - b) > 0.35 for a, b in zip(fit, FITS[key]))]
    assert not stale, f"run tools/measure_icons.py: {stale}"


def test_icons_with_letters_are_measured_where_they_are_drawn(qapp):
    """Each system has its own font: measured elsewhere, TEXT sat 1.25 off
    centre."""
    from tools.measure_icons import lettered
    from views import icons
    from views.icon_fits import FITS

    letters = lettered()
    assert "TEXT" in letters and len(letters) < len(icons._PAINTERS) / 4
    assert not letters & {name for name, _width in FITS}


def test_a_start_measures_no_icon_and_loads_no_network_code():
    program = (
        "import os, sys\n"
        "from PySide6.QtWidgets import QApplication\n"
        "app = QApplication([])\n"
        "from views import icons\n"
        "from tools.measure_icons import lettered\n"
        "allowed = {icons._PAINTERS[name] for name in lettered()}\n"
        "real = icons._measure_fit\n"
        "def measured(painter):\n"
        "    if painter not in allowed: raise SystemExit('measured an icon')\n"
        "    return real(painter)\n"
        "icons._measure_fit = measured\n"
        "from views.main_window import MainWindow\n"
        "window = MainWindow()\n"
        "print('urllib.request' in sys.modules, flush=True)\n"
        "os._exit(0)\n")
    done = subprocess.run([sys.executable, "-c", program], cwd=ROOT, text=True,
                          capture_output=True, timeout=120)
    assert done.stdout.strip() == "False", done.stdout + done.stderr[-2000:]
