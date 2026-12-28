# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The window closed while a drawing was still being opened.

The drawing was handed to the closed window all the same, and on Windows the
program stayed alive without one: 840 MB, 25 threads (2026-12-28)."""
import os
import subprocess
import sys
from pathlib import Path

import ezdxf
import pytest

ROOT = Path(__file__).resolve().parent.parent

PROGRAM = """
import sys
import views.main_window as mw
from core import single_instance

class Alone:
    def __getattr__(self, name): return lambda *a, **k: None
shown = mw.MainWindow._show_document
mw.MainWindow._show_document = lambda self, *a: (
    print("HANDED OVER, closed:", self.closed, flush=True), shown(self, *a))
begin = mw.MainWindow.open_path
def open_path(self, path, *a, **k):
    begin(self, path, *a, **k)
    worker = self._open_worker
    if {late}:
        worker.wait()                 # its result is queued already
        self.close()
    else:
        mw.QTimer.singleShot(0, self.close)
mw.MainWindow.open_path = open_path
if {stuck}:                           # Qt does not end it, as on Windows
    from PySide6.QtWidgets import QApplication
    real = QApplication.exec
    def run(*a):
        QApplication.setQuitOnLastWindowClosed(False)
        return real()
    QApplication.exec = run
import main
sys.argv = ["ingecad", {plan!r}]
print("ended", main.main(), flush=True)
"""


@pytest.mark.parametrize("late", [True, False])
@pytest.mark.parametrize("stuck", [True, False])
def test_the_program_ends_and_shows_nothing(tmp_path, late, stuck):
    plan = tmp_path / "plan.dxf"
    doc = ezdxf.new(setup=True)
    doc.modelspace().add_line((0, 0), (10, 10))
    doc.saveas(plan)
    done = subprocess.run(
        [sys.executable, "-c", PROGRAM.format(late=late, stuck=stuck, plan=str(plan))],
        cwd=ROOT, text=True, capture_output=True, timeout=60,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen",
             "XDG_CONFIG_HOME": str(tmp_path), "XDG_RUNTIME_DIR": str(tmp_path),
             "TMPDIR": str(tmp_path), "INGECAD_NO_AHEAD": "1"})
    assert "HANDED OVER" not in done.stdout
    assert "ended 0" in done.stdout, done.stdout + done.stderr[-2000:]
