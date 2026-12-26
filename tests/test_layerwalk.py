# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""LAYWALK (#184): looking at a drawing layer by layer leaves no trace,
unless it is asked to."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from core import actions


@pytest.fixture
def win(qapp):
    from views.main_window import MainWindow

    window = MainWindow()
    window.new_document("mm")
    window.resize(900, 700)
    window.show()
    header = window.document.doc.header
    for i, name in enumerate(("MUROS", "COTAS", "EJES")):
        window.document.doc.layers.add(name, color=i + 1)
        header["$CLAYER"] = name
        window.history.execute(actions.add_line((0, i * 20), (100, i * 20)))
    header["$CLAYER"] = "0"
    window.document.doc.layers.add("SOBRA")
    window.document.doc.layers.get("EJES").freeze()
    window.document.dirty = False
    window.regen_in_memory(zoom_after=True)
    _settle(window)
    yield window
    window._stop_layer_walk()
    window.document.dirty = False
    window.close()


def _settle(window):
    for _ in range(500):
        QApplication.processEvents()
        if window._regen_worker is None:
            return
        QTest.qWait(10)
    raise AssertionError("the regen never ended")


def _states(window):
    return {layer.dxf.name: (layer.is_on(), layer.is_frozen())
            for layer in window.document.doc.layers}


def _seen(window):
    return {layer.dxf.name for layer in window.document.doc.layers
            if layer.is_on() and not layer.is_frozen()}


def _drawn(window):
    """The layers whose vertices are in the scene and not transparent."""
    _settle(window)
    scene, out = window.viewport._scene, set()
    for handle, ranges in scene.handle_ranges.items():
        entity = window.document.doc.entitydb.get(handle)
        if entity is None:
            continue
        for batch, first, count in ranges:
            if getattr(scene, batch).data["rgba"][first:first + count, 3].any():
                out.add(entity.dxf.layer)
    return out


def _walk(window):
    window._on_command_submitted("LAYWALK")
    assert window._layer_walk is not None
    return window._layer_walk


def _click(dialog, name, modifier=Qt.NoModifier, double=False):
    item = next(i for i in dialog._items() if i.data(Qt.UserRole) == name)
    dialog.list.scrollToItem(item)
    pos = dialog.list.visualItemRect(item).center()
    where = dialog.list.viewport()
    QTest.mouseClick(where, Qt.LeftButton, modifier, pos)
    if double:
        QTest.mouseDClick(where, Qt.LeftButton, modifier, pos)
    QApplication.processEvents()


def test_it_starts_from_what_is_on_screen(win):
    before = _states(win)
    dialog = _walk(win)
    assert set(dialog.selected_names()) == _seen(win)
    assert "EJES" not in dialog.selected_names()
    assert _states(win) == before


def test_a_clicked_layer_is_the_only_one_drawn_and_closing_puts_all_back(win):
    before = _states(win)
    assert _drawn(win) == {"MUROS", "COTAS"}
    dialog = _walk(win)
    _click(dialog, "COTAS")
    assert _seen(win) == {"COTAS"} and _drawn(win) == {"COTAS"}
    _click(dialog, "EJES")                       # frozen before: shown now
    assert _seen(win) == {"EJES"} and _drawn(win) == {"EJES"}
    _click(dialog, "MUROS", Qt.ControlModifier)
    assert _drawn(win) == {"MUROS", "EJES"}
    undo = len(win.history._undo)
    QTest.mouseClick(dialog.close_button, Qt.LeftButton)
    assert _states(win) == before
    assert _drawn(win) == {"MUROS", "COTAS"}
    assert not win.document.dirty and len(win.history._undo) == undo
    assert win._layer_walk is None


def test_kept_on_exit_it_is_one_undo_step(win):
    before = _states(win)
    dialog = _walk(win)
    _click(dialog, "EJES")
    dialog.restore_box.setChecked(False)
    QTest.keyClick(dialog, Qt.Key_Escape)
    assert _seen(win) == {"EJES"} and _drawn(win) == {"EJES"}
    assert win.document.dirty
    win._cmd_undo()
    assert _states(win) == before
    assert _drawn(win) == {"MUROS", "COTAS"}


def test_a_held_layer_stays_whatever_is_clicked(win):
    dialog = _walk(win)
    _click(dialog, "MUROS", double=True)
    assert dialog.held == {"MUROS"}
    _click(dialog, "COTAS")
    assert _seen(win) == {"MUROS", "COTAS"}
    _click(dialog, "MUROS", double=True)         # and is let go the same way
    _click(dialog, "COTAS")
    assert _seen(win) == {"COTAS"}


def test_the_filter_lists_and_shows_what_matches(win):
    dialog = _walk(win)
    dialog.pattern.setFocus()
    QTest.keyClicks(dialog.pattern, "*o*s")
    QTest.keyClick(dialog.pattern, Qt.Key_Return)
    assert dialog.filter_on.isChecked()
    assert _seen(win) == {"MUROS", "COTAS", "Defpoints"} & set(dialog.walk.names()) - {"EJES"}
    assert all(i.isHidden() for i in dialog._items()
               if i.data(Qt.UserRole) in ("EJES", "0"))
    dialog.filter_on.setChecked(False)
    assert not any(i.isHidden() for i in dialog._items())


def test_purge_removes_only_unused_layers_and_undo_brings_back_their_state(win):
    layers = win.document.doc.layers
    dialog = _walk(win)
    dialog.select(dialog.walk.unreferenced())
    assert "SOBRA" in dialog.selected_names()
    assert "MUROS" not in dialog.selected_names()
    dialog.select(["SOBRA", "MUROS"])
    dialog.select(["COTAS"])                     # SOBRA is off for the walk
    dialog.select(["SOBRA", "MUROS"])
    QTest.mouseClick(dialog.purge_button, Qt.LeftButton)
    assert "SOBRA" not in layers and "MUROS" in layers
    assert win._layer_walk is dialog             # its own edit does not end it
    dialog.reject()
    assert win.document.dirty
    win._cmd_undo()
    assert layers.get("SOBRA").is_on()


def test_nothing_else_answers_while_walking_but_zoom_and_pan(win):
    dialog = _walk(win)
    view = win.viewport
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, QPoint(20, 20))
    assert not win.tools.selection and not win.tools.active()
    QTest.keyClicks(win.command_line.input, "LINE")
    assert win.command_line.input.text() == ""
    before = view._view_world_rect()
    centre = QPointF(view.width() / 2, view.height() / 2)
    QApplication.sendEvent(view, QWheelEvent(
        centre, view.mapToGlobal(centre), QPoint(), QPoint(0, 120),
        Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))
    assert view._view_world_rect() != before
    assert win._layer_walk is dialog


def test_an_object_clicked_in_the_drawing_picks_its_layer(win):
    dialog = _walk(win)
    dialog.pick_button.setChecked(True)
    x, y = win.viewport.view.world_to_screen(50, 20)
    QTest.mouseClick(win.viewport, Qt.LeftButton, Qt.NoModifier,
                     QPoint(round(x), round(y)))
    assert _seen(win) == {"COTAS"}
    assert not dialog.pick_button.isChecked()


@pytest.mark.parametrize("way", ["save", "command", "edit", "tab", "close"])
def test_whatever_else_reaches_the_drawing_finds_its_own_layers(win, way, tmp_path):
    """The AI bridge and scripts come in without the mouse."""
    before = _states(win)
    dialog = _walk(win)
    _click(dialog, "COTAS")
    assert _states(win) != before
    if way == "save":
        import ezdxf

        path = tmp_path / "plano.dxf"
        assert win._write_document(path)
        layers = ezdxf.readfile(path).layers
        assert layers.get("MUROS").is_on() and layers.get("EJES").is_frozen()
    elif way == "command":
        win._on_command_submitted("REGEN")
    elif way == "edit":
        win.history.execute(actions.add_line((0, 0), (1, 1)))
    elif way == "tab":
        win.switch_layout("Layout1")
    else:
        win.close()
    assert _states(win) == before
    assert win._layer_walk is None


def test_the_automatic_save_waits(win):
    win.document.dirty = True
    win._last_mutation = -1000.0
    assert win._autosave_idle()
    _walk(win)
    win._last_mutation = -1000.0
    assert not win._autosave_idle()


def test_a_layer_inside_a_block_is_shown_and_hidden_too(win):
    doc = win.document.doc
    block = doc.blocks.new("PUERTA")
    block.add_line((0, 0), (10, 10), dxfattribs={"layer": "COTAS"})
    block.add_line((0, 10), (10, 0), dxfattribs={"layer": "MUROS"})
    insert = doc.modelspace().add_blockref("PUERTA", (0, 60),
                                           dxfattribs={"layer": "0"})
    win.document.dirty = True
    win.document.dirty = False
    win.regen_in_memory()
    _settle(win)

    def vertices():
        _settle(win)
        scene = win.viewport._scene
        return sum(int((getattr(scene, b).data["rgba"][f:f + n, 3] > 0).sum())
                   for b, f, n in scene.handle_ranges.get(insert.dxf.handle, ()))

    whole = vertices()
    dialog = _walk(win)
    _click(dialog, "COTAS")
    assert 0 < vertices() < whole
    dialog.reject()
    assert vertices() == whole
