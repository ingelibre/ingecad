# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""An opened drawing is shown before anything that can wait.

The picture was ready and the user still waited 0.7 s for it on an
8 000-object plan: the Layers tab was filled twice, the memory the opening
left was collected first, and the pick index was built while the panels were
being painted (2026-12-27)."""
from __future__ import annotations

import gc
import time

import ezdxf
import pytest

from core import gc_guard


def _until(qapp, condition, seconds=30.0):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.002)
    assert condition()


@pytest.fixture
def opened(qapp, tmp_path, monkeypatch):
    """A big drawing just opened: what was true as it was handed over."""
    from views.layers_panel import LayersPanel
    from views.main_window import MainWindow

    doc = ezdxf.new("R2000")
    doc.layers.add("MUROS")
    for i in range(3300):
        doc.modelspace().add_line((i, 0), (i, 5), dxfattribs={"layer": "MUROS"})
    path = tmp_path / "plan.dxf"
    doc.saveas(path)
    win = MainWindow()
    win.show()
    # the empty drawing it starts with has a warmer of its own
    _until(qapp, lambda: not win.tools._warming())
    fills, seen = [], {}
    refresh, done = LayersPanel.refresh, MainWindow._on_open_done
    monkeypatch.setattr(LayersPanel, "refresh",
                        lambda self: (fills.append(1), refresh(self))[1])

    def on_open_done(self, document, scene):
        fills.clear()
        done(self, document, scene)
        seen.update(fills=len(fills), warmers=len(self.tools._warmers),
                    soon=self.tools.big_edits.warming_soon(),
                    layers=list(self._layers_panel._rows))

    # patched on the class: the signal is connected as the drawing opens
    monkeypatch.setattr(MainWindow, "_on_open_done", on_open_done)
    win.open_path(path)
    _until(qapp, lambda: seen and win._open_thread is None)
    # the reader is gone: here its end switched the collector back on
    for _ in range(10):
        qapp.processEvents()
        time.sleep(0.002)
    seen["collecting"] = gc.isenabled()
    yield win, seen
    win.document.dirty = False
    win.close()


def test_the_layers_tab_is_filled_once(opened):
    _win, seen = opened
    assert seen["fills"] == 1 and "MUROS" in seen["layers"]


def test_the_index_and_the_collection_wait_for_the_picture(qapp, opened):
    win, seen = opened
    assert not seen["warmers"] and seen["soon"]
    assert not seen["collecting"]
    # and they do come
    _until(qapp, lambda: not win.tools._warming() and gc_guard.pauses() == 0)
    assert gc.isenabled() and not win.tools.index._dirty
