# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""INGECAD_TIMES tells what a window that does not answer is doing."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

PROGRAM = """
import os, sys, time
from core import times
times.start()
times.mark("ready")
from PySide6.QtCore import QCoreApplication, QTimer
app = QCoreApplication([])
times.watch(app)
def a_long_job():
    time.sleep(0.8)
QTimer.singleShot(150, a_long_job)
QTimer.singleShot(1200, app.quit)
app.exec()
"""


def _run(**env):
    clean = {k: v for k, v in os.environ.items() if k != "INGECAD_TIMES"}
    subprocess.run([sys.executable, "-c", PROGRAM], cwd=ROOT, check=True,
                   env={**clean, **env}, timeout=60)


def test_a_stall_is_written_with_its_stack(tmp_path):
    out = tmp_path / "times.txt"
    _run(INGECAD_TIMES=str(out))
    text = out.read_text()
    assert "ready" in text and "a_long_job" in text
    assert "did not answer for 0." in text


def test_nothing_is_written_unasked(tmp_path):
    _run(TMPDIR=str(tmp_path))
    assert not list(tmp_path.iterdir())


def test_the_start_is_profiled_when_asked(tmp_path):
    out = tmp_path / "times.txt"
    program = ("from core import times; times.start(); times.profile(); "
               "sorted(range(400000)); times.profile_done()")
    subprocess.run([sys.executable, "-c", program], cwd=ROOT, check=True,
                   env={**os.environ, "INGECAD_TIMES": str(out),
                        "INGECAD_TIMES_PROFILE": "1"}, timeout=60)
    assert "sorted" in out.read_text()
