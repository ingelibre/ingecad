# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""A sheet carries AutoCAD's main viewport -- id 1, status 1, the paper
view itself -- before any floating viewport.

IngeCAD's sheets had none, and AutoCAD and ODA, renumbering on opening,
took the FIRST floating viewport for the paper view: a sheet sent to a
colleague lost its first viewport (found checking annotative scales through
ODA, 2026-10-10: the 1:1 viewport came back empty).
"""
from __future__ import annotations

import os
import shutil
import subprocess

import ezdxf
import pytest

from core import layouts as L
from core.commands import History
from core.document import Document


def _viewports(layout):
    return [(v.dxf.id, v.dxf.status) for v in layout if v.dxftype() == "VIEWPORT"]


def test_mview_brings_the_main_viewport_and_undo_takes_it():
    document = Document.new()
    history = History(document)
    sheet = document.doc.layouts.get("Layout1")
    assert _viewports(sheet) == []
    history.execute(L.AddViewportCommand("Layout1", (100, 100), (80, 60), (0, 0), 60))
    ids = _viewports(sheet)
    assert ids[0] == (1, 1), ids
    assert len(ids) == 2 and ids[1][0] != 1
    assert L.visible_viewports(sheet) == [v for v in sheet
                                          if v.dxftype() == "VIEWPORT" and v.dxf.id != 1]
    history.execute(L.AddViewportCommand("Layout1", (200, 100), (80, 60), (0, 0), 60))
    assert [i for i, _s in _viewports(sheet)].count(1) == 1, "a second main one"
    history.undo()
    history.undo()
    assert _viewports(sheet) == []


def test_a_sheet_saved_without_it_gets_it_on_opening(tmp_path):
    doc = ezdxf.new("R2018")
    sheet = doc.layouts.get("Layout1")
    vp = sheet.add_viewport(center=(100, 100), size=(80, 60),
                            view_center_point=(0, 0), view_height=60)
    vp.dxf.id = 3
    doc.saveas(tmp_path / "old.dxf")
    document = Document.load(tmp_path / "old.dxf")
    again = document.doc.layouts.get("Layout1")
    assert _viewports(again)[0] == (1, 1)
    assert len(L.visible_viewports(again)) == 1


@pytest.mark.parametrize("numbers", [((0, 0), (0, 0)), ((1, 1), (2, 2))])
def test_windows_numbered_by_the_dwg_reader_all_stay(tmp_path, numbers):
    """A DWG stores no viewport numbers. LibreDWG 0.14 left them at 0 and
    0.15 counts them 1..N: the first window must not become the main one."""
    doc = ezdxf.new("R2018")
    sheet = doc.layouts.get("Layout1")
    for x, (status, number) in zip((100, 200), numbers):
        vp = sheet.add_viewport(center=(x, 100), size=(80, 60),
                                view_center_point=(0, 0), view_height=60)
        vp.dxf.status, vp.dxf.id = status, number
    L.repair_viewports(doc)
    assert _viewports(sheet)[0] == (1, 1)
    assert len(L.visible_viewports(sheet)) == 2, _viewports(sheet)


@pytest.mark.skipif(shutil.which("ODAFileConverter") is None
                    or not os.environ.get("DISPLAY"),
                    reason="ODA File Converter (a Qt app) is the development "
                           "judge only, and needs a display")
def test_odas_round_trip_keeps_every_floating_viewport(tmp_path):
    document = Document.new()
    for x in (75, 225):
        L.AddViewportCommand("Layout1", (x, 100), (130, 120), (0, 0), 120).do(document)
    (tmp_path / "in").mkdir()
    (tmp_path / "dwg").mkdir()
    (tmp_path / "back").mkdir()
    document.doc.saveas(tmp_path / "in" / "s.dxf")
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
    for src, dst, fmt in (("in", "dwg", "DWG"), ("dwg", "back", "DXF")):
        subprocess.run(["ODAFileConverter", str(tmp_path / src), str(tmp_path / dst),
                        "ACAD2018", fmt, "0", "1"], timeout=120, env=env,
                       capture_output=True, check=False)
    back = ezdxf.readfile(tmp_path / "back" / "s.dxf").layouts.get("Layout1")
    assert len(L.visible_viewports(back)) == 2, _viewports(back)


@pytest.mark.skipif(shutil.which("ODAFileConverter") is None
                    or not os.environ.get("DISPLAY"),
                    reason="ODA File Converter (a Qt app) is the development "
                           "judge only, and needs a display")
def test_a_sheet_saved_as_dwg_keeps_its_main_viewport_for_oda(tmp_path):
    """#165: the bundled dxf2dwg wrote the viewports' VX table without the
    empty first record every classic CAD writes. ODA skips that record, so
    the main viewport read as off and the first window became the sheet:
    in another program the window was gone."""
    from core.encoding import write_dwg_intermediate
    from formats.dwg_bridge import find_dxf2dwg, write_dwg

    if find_dxf2dwg() is None:
        pytest.skip("needs the bundled dxf2dwg")
    document = Document.new()
    for x in (75, 225):
        L.AddViewportCommand("Layout1", (x, 100), (130, 120), (0, 0), 120).do(document)
    (tmp_path / "dwg").mkdir()
    (tmp_path / "back").mkdir()
    write_dwg_intermediate(document.doc, tmp_path / "s.dxf")
    assert write_dwg(tmp_path / "s.dxf", tmp_path / "dwg" / "s.dwg") == []
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
    subprocess.run(["ODAFileConverter", str(tmp_path / "dwg"), str(tmp_path / "back"),
                    "ACAD2018", "DXF", "0", "1"], timeout=120, env=env,
                   capture_output=True, check=False)
    back = ezdxf.readfile(tmp_path / "back" / "s.dxf").layouts.get("Layout1")
    assert _viewports(back)[0] == (1, 1), _viewports(back)
    assert len(L.visible_viewports(back)) == 2, _viewports(back)
