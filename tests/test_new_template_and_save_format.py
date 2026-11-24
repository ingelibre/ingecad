# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Options: the drawing New starts from, and the format Save As starts on."""
from __future__ import annotations

import pytest

from core import templates as templates_mod
from core.document import Document
from core.i18n import tr
from formats import dwg_bridge


@pytest.fixture(scope="module")
def qapp():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    yield QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp):
    from PySide6.QtCore import QSettings

    from views.main_window import MainWindow
    from views.options_dialog import SETTING_SAVE_FORMAT
    from views.startup_dialog import SETTING_TEMPLATE, SETTING_TEMPLATE_FILE

    keys = (SETTING_SAVE_FORMAT, SETTING_TEMPLATE, SETTING_TEMPLATE_FILE)
    for key in keys:
        QSettings().remove(key)
    window = MainWindow()
    yield window
    for key in keys:
        QSettings().remove(key)
    for session in window._sessions:
        session.document.dirty = False
    if window.document is not None:
        window.document.dirty = False
    window.close()


def _template(path) -> None:
    document = Document.new()
    document.doc.layers.add("MUROS")
    document.doc.header["$INSUNITS"] = 5
    document.doc.modelspace().add_line((0, 0), (10, 0))
    document.doc.layouts.new("A1").add_text("Title block")
    document.save_as(path)


def _set_template(win, path) -> None:
    from views.options_dialog import OptionsDialog

    dialog = OptionsDialog(win)
    dialog.template.setCurrentIndex(
        dialog.template.findData(templates_mod.FILE_TEMPLATE))
    dialog.template_file.setText(str(path))
    dialog.apply()
    dialog.close()


@pytest.mark.parametrize("name", ["base.dxf", pytest.param(
    "base.dwg", marks=pytest.mark.skipif(
        dwg_bridge.find_dwg2dxf() is None or dwg_bridge.find_dxf2dwg() is None,
        reason="needs the DWG converters")), pytest.param(
    "base.dwt", marks=pytest.mark.skipif(
        dwg_bridge.find_dwg2dxf() is None or dwg_bridge.find_dxf2dwg() is None,
        reason="needs the DWG converters"))])
def test_new_starts_from_the_drawing_set_in_options(win, tmp_path, monkeypatch, name):
    path = tmp_path / name
    made = path.with_suffix(".dwg") if path.suffix == ".dwt" else path
    _template(made)
    if made != path:
        made.rename(path)
    before = path.read_bytes()
    _set_template(win, path)

    for _ in range(2):                   # New, and New again: two drawings
        win.new_document()
        doc = win.document.doc
        assert "MUROS" in doc.layers and "A1" in doc.layouts
        assert doc.header["$INSUNITS"] == 5
        assert len(doc.modelspace()) == 1
        assert win.viewport._scene is not None      # and it is on the canvas
        assert win.document.path is None and not win.document.dirty
        doc.modelspace().add_circle((0, 0), 1)
    # Save asks for a name: the template is never written over
    from views import file_dialogs

    asked = []
    monkeypatch.setattr(file_dialogs, "get_save_file",
                        lambda *a, **k: (asked.append(a), ("", ""))[1])
    assert not win.save_document() and asked
    assert path.read_bytes() == before


def test_a_template_that_cannot_be_read_does_not_stop_new(win, tmp_path):
    _set_template(win, tmp_path / "gone.dxf")
    said = []
    win.command_line.echo = lambda text, *a, **k: said.append(text)
    win.new_document()
    assert win.document is not None and win.document.doc.header["$INSUNITS"] == 6
    assert any("gone.dxf" in s for s in said), said


def test_the_startup_window_offers_it(win, tmp_path):
    from views.startup_dialog import StartupDialog

    path = tmp_path / "base.dxf"
    _template(path)
    _set_template(win, path)
    dialog = StartupDialog()
    try:
        assert dialog.selected_template() == templates_mod.FILE_TEMPLATE
        dialog._start_selected()
        assert dialog.choice() == ("new", templates_mod.FILE_TEMPLATE)
    finally:
        dialog.close()
    win.new_document(dialog.choice()[1])
    assert "MUROS" in win.document.doc.layers


def test_drawing_file_without_a_file_keeps_the_previous_template(win):
    _set_template(win, "")
    assert win.startup_template() == templates_mod.DEFAULT_TEMPLATE


def test_options_keeps_the_inches_template(win):
    """The list lacked it: a plain OK switched New to millimetres."""
    from PySide6.QtCore import QSettings

    from views.options_dialog import OptionsDialog
    from views.startup_dialog import SETTING_TEMPLATE

    QSettings().setValue(SETTING_TEMPLATE, "in")
    dialog = OptionsDialog(win)
    dialog.apply()
    dialog.close()
    assert win.startup_template() == "in"


@pytest.mark.parametrize("key, version", [
    ("dwg", None), ("dxf", "AC1032"), ("dxf2000", "AC1015")])
def test_save_as_starts_on_the_format_set_in_options(
        win, tmp_path, monkeypatch, key, version):
    from views import file_dialogs
    from views.options_dialog import OptionsDialog

    if key == "dwg" and dwg_bridge.find_dxf2dwg() is None:
        pytest.skip("needs the DWG converters")
    dialog = OptionsDialog(win)
    dialog.save_format.setCurrentIndex(dialog.save_format.findData(key))
    dialog.apply()
    dialog.close()
    win.document = Document.new()
    win.tools.attach_document(win.document)

    def chooser(parent, caption, name, filters, **k):
        # the name typed without extension, the list left as it starts
        return str(tmp_path / "plano"), filters.split(";;")[0]

    monkeypatch.setattr(file_dialogs, "get_save_file", chooser)
    assert win.save_document()                      # unnamed: asks
    path = win.document.path
    assert path.suffix == (".dwg" if key == "dwg" else ".dxf")
    if version is not None:
        assert Document.load(path).doc.dxfversion == version
    assert {t for _k, t in win._save_formats()} == {
        tr("DWG (*.dwg)"), tr("DXF (*.dxf)"), tr("DXF 2000 (*.dxf)")}
