# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The overlay's deferred merge does not throw away a regen that is
already building the same content. On a cadastral sheet each undo started
a 5 s regen, the merge timer asked for another 2.5 s later, and the first
was discarded: the screen settled after two regens instead of one."""
from __future__ import annotations

from types import SimpleNamespace

import pytest


@pytest.fixture
def win(qapp, clean_settings):
    from views.main_window import MainWindow

    w = MainWindow()
    w.resize(1000, 700)
    w.show()
    qapp.processEvents()
    w.new_document()
    yield w
    w._regen_worker = None
    w._regen_rerun = False
    w.document.dirty = False
    w.close()


def _in_flight(win):
    win._regen_worker = SimpleNamespace(
        _document=win.document, _revision=win.document.revision,
        _layout=win._active_layout)
    win._regen_rerun = False


def test_the_merge_timer_keeps_a_regen_of_the_same_content(win):
    _in_flight(win)
    win.tools._run_deferred_regen()
    assert win._regen_rerun is False


def test_content_changed_since_it_started_still_reruns(win):
    _in_flight(win)
    win.document.dirty = True                 # an edit: a new revision
    win.tools._run_deferred_regen()
    assert win._regen_rerun is True


def test_another_tab_in_flight_still_reruns(win):
    _in_flight(win)
    win._regen_worker._layout = "Layout1" if win._active_layout == "Model" else "Model"
    win.tools._run_deferred_regen()
    assert win._regen_rerun is True
