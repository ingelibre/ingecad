# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""A solid whose shape cannot be written is never dropped without asking."""
from __future__ import annotations

import ezdxf
import pytest

from core.document import Document


def _with_solid(shape: bool = False) -> Document:
    document = Document.new()
    space = document.doc.modelspace()
    space.add_line((0, 0), (10, 0))
    solid = space.add_3dsolid()
    if shape:
        solid.sat = ["700 0 1 0"]
    return document


def test_what_each_format_would_lose():
    empty, whole = _with_solid(), _with_solid(shape=True)
    assert empty.solids_lost_in("a.dwg") == 1
    assert empty.solids_lost_in("a.dxf") == 1
    assert whole.solids_lost_in("a.dwg") == 0
    # the count is of what is in the drawing, erased objects aside
    space = empty.doc.modelspace()
    space.unlink_entity(space.query("3DSOLID").first)
    assert empty.solids_lost_in("a.dwg") == 0


def test_a_recent_dxf_keeps_the_binary_shape():
    document = _with_solid()
    document.doc = ezdxf.new("R2018")
    document.doc.modelspace().add_3dsolid().sab = b"ACIS BinaryFile"
    assert document.solids_lost_in("a.dxf") == 0
    assert document.solids_lost_in("a.dwg") == 1
    document.dxf_2000 = True
    assert document.solids_lost_in("a.dxf") == 1


@pytest.fixture
def win():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from views.main_window import MainWindow

    window = MainWindow()
    window.document = Document.new()
    window.tools.attach_document(window.document)
    yield window
    app.processEvents()
    window.document.dirty = False
    window.close()


def _press(monkeypatch, wanted) -> list:
    """Answer the real question box; returns the texts it showed."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox

    shown = []

    def answer():
        box = QApplication.activeModalWidget()
        assert isinstance(box, QMessageBox)
        shown.append(box.text())
        assert box.defaultButton() is box.button(QMessageBox.Cancel)
        button = (box.button(QMessageBox.Cancel) if wanted == "cancel" else
                  next(b for b in box.buttons()
                       if box.buttonRole(b) == QMessageBox.DestructiveRole))
        button.click()

    QTimer.singleShot(0, answer)
    return shown


def test_cancel_leaves_the_file_and_the_drawing_unsaved(
        win, tmp_path, monkeypatch):
    path = tmp_path / "solid.dxf"
    path.write_text("the original")
    win.document.doc.modelspace().add_3dsolid()
    win.document.path = path
    win.document.dirty = True
    shown = _press(monkeypatch, "cancel")
    assert win.save_document() is False
    assert len(shown) == 1 and "solid.dxf" in shown[0]
    assert path.read_text() == "the original"
    assert win.document.dirty


def test_accepted_once_it_is_not_asked_again_for_that_file(
        win, tmp_path, monkeypatch):
    path = tmp_path / "solid.dxf"
    win.document.doc.modelspace().add_3dsolid()
    win.document.path = path
    shown = _press(monkeypatch, "save")
    assert win.save_document() is True
    assert len(shown) == 1 and path.exists()
    asked = []
    monkeypatch.setattr(win, "_ask_to_lose",
                        lambda *a: asked.append(a) or False)
    assert win.save_document() is True and not asked
    assert win._write_document(tmp_path / "other.dxf") is False and asked


def test_a_drawing_without_solids_is_saved_as_always(
        win, tmp_path, monkeypatch):
    monkeypatch.setattr(win, "_ask_to_lose",
                        lambda *a: pytest.fail("asked"))
    win.document.path = tmp_path / "plain.dxf"
    assert win.save_document() is True


def _with_civil_object(alive: int = 1) -> Document:
    """What a DWG of a civil design program is once it has been read."""
    from ezdxf.entities import factory

    document = Document.new()
    doc = document.doc
    doc.classes.register(factory.new("CLASS", dxfattribs={
        "name": "AECC_COGO_POINT", "cpp_class_name": "AeccDbCogoPoint",
        "app_name": "AeccLand", "flags": 129, "instance_count": alive,
        "was_a_proxy": 0, "is_an_entity": 1}))
    doc.modelspace().add_entity(
        factory.create_db_entry("ACAD_PROXY_ENTITY", {}, doc))
    return document


def test_civil_objects_are_told_while_they_are_alive():
    document = _with_civil_object()
    assert document.civil_objects_lost_in("a.dwg") == 1
    assert document.civil_objects_lost_in("a.dxf") == 1
    # one we wrote before has nothing left to lose
    assert _with_civil_object(alive=0).civil_objects_lost_in("a.dwg") == 0
    # nor has a drawing with only the classes of a template
    space = document.doc.modelspace()
    space.unlink_entity(space[0])
    assert document.civil_objects_lost_in("a.dwg") == 0


def test_a_dxf_with_its_data_objects_stays_whole_as_dxf():
    from ezdxf.entities import factory
    from ezdxf.lldxf.extendedtags import ExtendedTags

    document = _with_civil_object()
    document.doc.objects.add_object(factory.load(ExtendedTags.from_text(
        "0\nACAD_PROXY_OBJECT\n5\nFFF0\n330\n0\n100\nAcDbProxyObject\n"
        "90\n499\n91\n500\n"), document.doc))
    assert document.civil_objects_lost_in("a.dxf") == 0
    assert document.civil_objects_lost_in("a.dwg") == 1


def test_civil_objects_are_asked_about_before_saving(
        win, tmp_path, monkeypatch):
    path = tmp_path / "road.dxf"
    path.write_text("the original")
    win.document = _with_civil_object()
    win.tools.attach_document(win.document)
    win.document.path = path
    win.document.dirty = True
    shown = _press(monkeypatch, "cancel")
    assert win.save_document() is False
    assert len(shown) == 1 and "road.dxf" in shown[0]
    assert path.read_text() == "the original"
