# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The welcome window's thumbnails are drawn by another process."""
import os
import sys
import time
from pathlib import Path

import ezdxf
import pytest

from formats import thumbnails


@pytest.fixture
def plan(tmp_path, monkeypatch):
    monkeypatch.setattr(thumbnails.recent, "cache_dir", lambda: tmp_path / "cache")
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(thumbnails.tempfile, "tempdir", str(temp))
    path = tmp_path / "plan.dxf"
    doc = ezdxf.new(setup=True)
    msp = doc.modelspace()
    msp.add_line((0, 0), (100, 60))
    msp.add_circle((50, 30), 20, dxfattribs={"color": 1})
    msp.add_text("ROOM", height=8).set_placement((5, 45))
    doc.saveas(path)
    return path


def _left(plan):
    return [p.name for p in (plan.parent / "temp").glob("ingecad-thumb-*")]


def test_it_is_the_picture_this_process_draws(qapp, plan):
    from PySide6.QtGui import QImage

    here = thumbnails._render(plan, (128, 80)).convertToFormat(QImage.Format_RGB32)
    made = thumbnails.generate(plan, (128, 80), stopped=lambda: False)
    there = QImage(str(made)).convertToFormat(QImage.Format_RGB32)
    assert there == here
    assert not _left(plan)


def test_the_welcome_window_does_not_draw_it_itself(qapp, plan, monkeypatch):
    from views.startup_dialog import _ThumbnailWorker

    monkeypatch.setattr(thumbnails, "_render",
                        lambda *a: pytest.fail("drawn in this process"))
    ready = []
    worker = _ThumbnailWorker([plan])
    worker._run.__self__.ready.connect(lambda *pair: ready.append(pair))
    worker._run()
    assert len(ready) == 1 and Path(ready[0][1]).exists()


def test_one_not_wanted_any_more_is_dropped_at_once(qapp, plan, monkeypatch):
    children = []
    real = thumbnails.subprocess.Popen

    def popen(command, **kwargs):
        children.append(real([sys.executable, "-c", "import time; time.sleep(60)"],
                             **kwargs))
        return children[-1]

    monkeypatch.setattr(thumbnails.subprocess, "Popen", popen)
    begin = time.monotonic()
    until = begin + 0.3
    assert thumbnails.generate(plan, stopped=lambda: time.monotonic() > until) is None
    assert time.monotonic() - begin < 5
    assert children[0].poll() is not None
    assert not _left(plan)


def test_a_drawing_that_cannot_be_drawn_has_none(qapp, plan):
    plan.write_text("not a drawing")
    assert thumbnails.generate(plan, stopped=lambda: False) is None
    assert os.path.exists(plan) and not _left(plan)
