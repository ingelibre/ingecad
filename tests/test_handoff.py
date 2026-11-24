# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""A UTM drawing to IngeTrazo and back, on coordinates and units.

IngeTrazo's side is played with what its formats do (read in its sources):
its importer multiplies by the unit it is told and keeps positions in
single precision; its exporter writes an R12 file with no header, in
metres from the camera's axis, nine significant digits, layer names in
capitals with ``_`` for a space.
"""
from __future__ import annotations

import hashlib
import json

import ezdxf
import numpy as np
import pytest

from core import handoff
from core.ai import tools as ai

E0, N0 = 500123.4567, 8200456.7891            # metres


@pytest.fixture
def win(qapp, clean_settings):
    from views.main_window import MainWindow

    window = MainWindow()
    window.resize(900, 600)
    window.show()
    window.new_document()
    yield window
    for session in window.document_sessions():
        session.document.dirty = False
    window.document.dirty = False
    window.close()


def _draw(win, code, mpu):
    """A lot of 30 x 20 m in UTM, in the drawing's unit."""
    doc = win.document.doc
    doc.header["$INSUNITS"] = code
    ring = [((E0 + x) / mpu, (N0 + y) / mpu)
            for x, y in ((0, 0), (30, 0), (30, 20), (0, 20))]
    ai.call(win, "create_layer", {"name": "Lindero Norte", "color": 1})
    ai.call(win, "create_layer", {"name": "Oculta", "color": 2})
    for points, layer in ((ring + ring[:1], "Lindero Norte"),
                          ([[0, 0], [1, 1]], "Oculta")):
        ai.call(win, "set_current_layer", {"name": layer})
        made = ai.call(win, "draw_line", {"points": points})
        assert "error" not in made, made
    ai.call(win, "set_current_layer", {"name": "0"})
    ai.call(win, "set_layer_visibility", {"layers": ["Oculta"],
                                          "visible": False})
    return ring


def _ingetrazo(manifest, path, back, target=(0.0, 0.0)):
    """What IngeTrazo makes of the exported file, and the DXF it returns."""
    unit = manifest["import_in_ingetrazo"]["arguments"]["unit"]
    factor = {"mm": 0.001, "cm": 0.01, "m": 1.0, "in": 0.0254,
              "ft": 0.3048}[unit]
    out = ["0", "SECTION", "2", "ENTITIES"]
    for line in ezdxf.readfile(path).modelspace().query("LINE"):
        a = np.float32(np.array(line.dxf.start) * factor)
        b = np.float32(np.array(line.dxf.end) * factor)
        layer = line.dxf.layer.strip().upper().replace(" ", "_")
        ax, ay, bx, by = (float(v) for v in (a[0] - target[0], a[1] - target[1],
                                             b[0] - target[0], b[1] - target[1]))
        out += ["0", "LINE", "8", layer, "10", f"{ax:.9g}", "20", f"{ay:.9g}",
                "30", "0", "11", f"{bx:.9g}", "21", f"{by:.9g}", "31", "0"]
    out += ["0", "ENDSEC", "0", "EOF"]
    back.write_text("\n".join(out) + "\n", encoding="ascii")


@pytest.mark.parametrize("code, unit, mpu", [
    (6, "m", 1.0), (4, "mm", 0.001), (5, "cm", 0.01), (2, "ft", 0.3048)])
@pytest.mark.parametrize("target", [(0.0, 0.0), (15.0, 10.0)])
def test_round_trip_in_utm(win, tmp_path, code, unit, mpu, target):
    ring = _draw(win, code, mpu)
    path = tmp_path / "lote.dxf"
    answer = ai.call(win, "export_for_ingetrazo", {"path": str(path)})
    assert "error" not in answer, answer
    manifest = json.loads((tmp_path / "lote.handoff.json").read_text())
    assert manifest == answer["manifest"]
    assert manifest["import_in_ingetrazo"]["arguments"]["unit"] == unit
    assert manifest["dxf"]["sha256"] \
        == hashlib.sha256(path.read_bytes()).hexdigest()

    # the file: near the origin, in the same unit, layers as they are, and
    # the shift gives the exact place back
    sent = ezdxf.readfile(path)
    assert sent.header["$INSUNITS"] == code
    lines = sent.modelspace().query("LINE")
    assert {e.dxf.layer for e in lines} == {"Lindero Norte"}
    assert sent.layers.get("Lindero Norte").color == 1
    ox, oy = manifest["origin"]["drawing_units"]
    assert max(abs(c) * mpu for e in lines for c in e.dxf.start) < 100
    assert {(round((e.dxf.start.x + ox) * mpu, 5),
             round((e.dxf.start.y + oy) * mpu, 5)) for e in lines} \
        == {(round(x * mpu, 5), round(y * mpu, 5)) for x, y in ring}
    # the drawing itself was not touched
    first = win.document.modelspace().query("LINE")[0]
    assert tuple(first.dxf.start)[:2] == ring[0]

    back = tmp_path / "vuelta.dxf"
    _ingetrazo(manifest, path, back, target)
    before = win.history.depth
    with ai.Turn(win):
        answer = ai.call(win, "import_from_ingetrazo", {
            "path": str(back), "manifest": str(tmp_path / "lote.handoff.json"),
            "view_center": list(target)})
    assert "error" not in answer, answer
    assert answer["count"] == 4 and win.history.depth == before + 1
    db = win.document.doc.entitydb
    came = [db[h] for h in answer["created"]]
    assert {e.dxf.layer for e in came} == {"Lindero Norte"}
    corners = np.array(ring) * mpu
    for line in came:
        for point in (line.dxf.start, line.dxf.end):
            here = np.array([point.x, point.y]) * mpu
            # single precision at 30 m and nine digits: far below 0.01 mm
            assert np.min(np.abs(corners - here).max(axis=1)) < 1e-5
    win._on_command_submitted("U")
    assert len(win.document.modelspace()) == 5


def test_without_the_shift_single_precision_would_lose_it():
    """The control: the same lot at its UTM place does not survive."""
    assert abs(float(np.float32(N0)) - N0) > 0.01


def test_unit_must_be_known(win, tmp_path):
    win.document.doc.header["$INSUNITS"] = 0
    ai.call(win, "draw_line", {"points": [[0, 0], [1, 1]]})
    path = tmp_path / "a.dxf"
    answer = ai.call(win, "export_for_ingetrazo", {"path": str(path)})
    assert "unit" in answer["error"] and not path.exists()
    answer = ai.call(win, "export_for_ingetrazo", {"path": str(path),
                                                   "unit": "cm"})
    assert answer["manifest"]["unit"]["insunits"] == 5
    assert answer["manifest"]["origin"]["metres"] == [0, 0]


def test_overwriting_the_manifest_asks_too(win, tmp_path):
    win.document.doc.header["$INSUNITS"] = 6
    ai.call(win, "draw_line", {"points": [[0, 0], [1, 1]]})
    kept = tmp_path / "a.handoff.json"
    kept.write_text("mine")
    answer = ai.call(win, "export_for_ingetrazo",
                     {"path": str(tmp_path / "a.dxf")},
                     confirm=lambda q: False)
    assert "declined" in answer["error"] and kept.read_text() == "mine"


def test_another_drawing_or_a_broken_manifest_is_refused(win, tmp_path):
    _draw(win, 6, 1.0)
    path = tmp_path / "lote.dxf"
    ai.call(win, "export_for_ingetrazo", {"path": str(path)})
    manifest = tmp_path / "lote.handoff.json"
    data = json.loads(manifest.read_text())

    def back(**changes):
        manifest.write_text(json.dumps({**data, **changes}))
        answer = ai.call(win, "import_from_ingetrazo",
                         {"path": str(path), "manifest": str(manifest)})
        assert len(win.document.modelspace()) == 5
        return answer["error"]
    assert "not a handoff" in back(format="x")
    assert "version" in back(version=99)
    assert "incomplete" in back(origin={})
    assert "cannot be" in back(unit={"insunits": 6, "metres_per_unit": 0})
    assert "open that drawing" in back(source={"name": "otro", "guid": "{X}"})
    win.document.doc.header["$INSUNITS"] = 4
    assert "unit changed" in back()


def test_layer_names_come_back():
    manifest = {"layers": [("Lindero Norte", "LINDERO_NORTE"),
                           ("lindero norte", "LINDERO_NORTE"),
                           ("Ejes", "EJES")]}
    back, twice = handoff.layer_names_back(manifest)
    assert twice == ["LINDERO_NORTE"]
    assert handoff._our_layer("EJES-PERFIL", back) == "Ejes-PERFIL"
    assert handoff._our_layer("LINDERO_NORTE", back) is None
