# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Save As and Export write DXF R2000 (AC1015) on request (#147)."""
from __future__ import annotations

import ezdxf
import pytest

from core.document import Document
from core.i18n import tr


@pytest.fixture(scope="module")
def qapp():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    yield QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp):
    from views.main_window import MainWindow

    window = MainWindow()
    window.document = Document.new()
    window.tools.attach_document(window.document)
    msp = window.document.doc.modelspace()
    msp.add_line((0, 0), (500000.123456789, 8000000.5))
    msp.add_mtext("Ñandú 45° Ω", dxfattribs={"true_color": 0x102030})
    window.document.doc.layouts.new("Lámina 1").add_text("Title")
    yield window
    window.document.dirty = False
    window.close()


def _version(path) -> str:
    lines = path.read_bytes().decode("latin-1").splitlines()
    return lines[lines.index("$ACADVER") + 2].strip()


def _answer(monkeypatch, path, filter_text):
    from views import file_dialogs

    offered = []

    def dialog(parent, caption, name, filters, **k):
        offered.extend(filters.split(";;"))
        return str(path), filter_text

    monkeypatch.setattr(file_dialogs, "get_save_file", dialog)
    return offered


def test_save_as_dxf_2000_and_save_keeps_the_format(win, tmp_path, monkeypatch):
    path = tmp_path / "plano.dxf"
    offered = _answer(monkeypatch, path, tr("DXF 2000 (*.dxf)"))
    assert win._save_as_dialog()
    assert tr("DXF 2000 (*.dxf)") in offered
    assert _version(path) == "AC1015"
    # the drawing in memory is not downgraded
    assert win.document.doc.dxfversion == "AC1032"
    mtext = win.document.doc.modelspace().query("MTEXT").first
    assert mtext.dxf.true_color == 0x102030
    assert not any(o.has_xdata("ACAD") for o in win.document.doc.objects
                   if o.dxftype() == "VISUALSTYLE")

    doc = Document.load(path).doc
    assert not doc.audit().errors
    assert doc.modelspace().query("LINE").first.dxf.end.x == 500000.123456789
    assert doc.modelspace().query("MTEXT").first.text == "Ñandú 45° Ω"
    assert [e.dxftype() for e in doc.layouts.get("Lámina 1")] == ["TEXT"]

    win.document.doc.modelspace().add_circle((0, 0), 1)
    assert win.save_document()                      # Ctrl+S
    assert _version(path) == "AC1015"
    assert len(ezdxf.readfile(path).modelspace().query("CIRCLE")) == 1

    later = tmp_path / "now.dxf"
    _answer(monkeypatch, later, tr("DXF (*.dxf)"))
    assert win._save_as_dialog()
    assert _version(later) == "AC1032"              # and back


def test_characters_outside_the_codepage_come_back(tmp_path):
    """R2000 has one codepage: the rest is written as \\U+xxxx, and a layer
    or a layout read back by that code is another layer."""
    from core.encoding import write_dxf_2000

    document = Document.new()
    document.doc.layers.add("中Ω")
    msp = document.doc.modelspace()
    msp.add_text("Ω", dxfattribs={"layer": "中Ω"})
    msp.add_mtext("中Ω\\P" * 200)                # longer than one 250 chunk
    document.doc.layouts.new("Ω-01")
    path = tmp_path / "o.dxf"
    write_dxf_2000(document.doc, path)
    assert b"\\U+" in path.read_bytes()           # the control
    back = Document.load(path).doc
    assert "中Ω" in back.layers and "Ω-01" in back.layouts
    text = back.modelspace().query("TEXT").first
    assert (text.dxf.text, text.dxf.layer) == ("Ω", "中Ω")
    assert back.modelspace().query("MTEXT").first.text == "中Ω\\P" * 200


def test_the_chosen_format_wins_over_the_suggested_extension(
        win, tmp_path, monkeypatch):
    """Some file choosers leave "plano.dwg" in the name box when another
    format is picked: that wrote a DWG."""
    from views import main_window

    _answer(monkeypatch, tmp_path / "plano.dwg", tr("DXF 2000 (*.dxf)"))
    assert win._save_as_dialog()
    assert not (tmp_path / "plano.dwg").exists()
    assert _version(tmp_path / "plano.dxf") == "AC1015"

    # over a file the chooser never asked about, it is asked here
    (tmp_path / "plano.dxf").write_text("precious")
    monkeypatch.setattr(main_window.QMessageBox, "question",
                        lambda *a, **k: main_window.QMessageBox.No)
    assert not win._save_as_dialog()
    assert (tmp_path / "plano.dxf").read_text() == "precious"


def test_a_typed_extension_wins_over_the_format_it_starts_on(
        win, tmp_path, monkeypatch):
    _answer(monkeypatch, tmp_path / "plano.dxf", win._save_formats()[0][1])
    assert win._save_as_dialog()
    assert _version(tmp_path / "plano.dxf") == "AC1032"


def test_dxfout_2000(win, tmp_path, monkeypatch):
    out = tmp_path / "out.dxf"
    win._on_command_submitted(f"DXFOUT {out} 2000")
    assert _version(out) == "AC1015"
    _answer(monkeypatch, tmp_path / "menu.dxf", tr("DXF 2000 (*.dxf)"))
    win._on_command_submitted("DXFOUT")
    assert _version(tmp_path / "menu.dxf") == "AC1015"
    assert win.document.path is None and not win.document.dxf_2000
