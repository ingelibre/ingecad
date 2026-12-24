# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 IngeCAD contributors.
"""A plugin's tool that raises in on_point, on_option or preview_segments
is reported on the command line, as its keys, selection steps, previews and
overlays already are, and the window goes on working.

preview_segments is called while the viewport paints: a raise there failed
every repaint while the cursor moved. on_point and on_option raised into
the Qt mouse handler or the command line half-way through.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from core.plugins import LoadedPlugin, PluginSpec
from tools.base import Tool

PLUGIN = "ejemplo_errores"


class Faulty(Tool):
    def start(self) -> None:
        self.name = "FAULTY"
        self.points = []
        self.prompt("Specify a point:")

    def on_point(self, point) -> None:
        if not self.points:
            self.points.append(point)
            raise RuntimeError("point refused")
        self.points.append(point)

    def on_option(self, text: str) -> bool:
        if text.upper() == "BAD":
            raise ValueError("option refused")
        return False

    def preview_segments(self, cursor):
        raise ZeroDivisionError("no preview")


@pytest.fixture
def win(qapp, clean_settings):
    from views.main_window import MainWindow

    w = MainWindow()
    w.resize(1200, 800)
    w.show()
    w.new_document()
    spec = PluginSpec(id=PLUGIN, name="Errors", tools={"FAULTY": Faulty})
    w.plugins.loaded[spec.id] = LoadedPlugin(spec.id, Path("."), False, spec=spec)
    assert w.plugins.activate(spec.id)
    w._on_command_submitted("FAULTY")
    yield w
    w.tools.cancel()
    w.plugins.deactivate(PLUGIN)
    w.plugins.loaded.pop(PLUGIN, None)
    w.document.dirty = False
    w.close()


def _history(win):
    return win.command_line.history.toPlainText()


def test_a_typed_point_that_raises_is_reported_and_the_tool_goes_on(win):
    tool = win.tools.tool
    win._on_command_submitted("1,2")
    assert "RuntimeError: point refused" in _history(win)
    assert win.tools.tool is tool
    win._on_command_submitted("3,4")
    assert tool.points == [(1.0, 2.0), (3.0, 4.0)]


def test_a_clicked_point_that_raises_is_reported(win):
    win.tools.on_click(5.0, 6.0)
    assert "RuntimeError: point refused" in _history(win)
    assert win.tools.tool is not None


def test_an_option_that_raises_is_reported_not_read_as_a_point(win):
    tool = win.tools.tool
    win._on_command_submitted("bad")
    assert "ValueError: option refused" in _history(win)
    assert tool.points == []


def test_a_preview_that_raises_draws_nothing_and_painting_goes_on(win):
    win.tools.on_hover(1.0, 1.0, threshold_world=2.0)
    assert win.tools.preview_segments() == []
    win.viewport.repaint()                  # paintEvent with the tool running
    assert win.tools.tool is not None
