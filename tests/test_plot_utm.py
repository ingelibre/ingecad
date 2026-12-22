# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""A plan in UTM coordinates plots like the same plan drawn at the origin.

Qt's PDF engine keeps few significant digits: at 1:50 a model-space plot in
UTM lost every line, circle and block, and at 1:100 it came out shifted.
"""
from __future__ import annotations

import sys

import numpy as np
import pytest

from core.document import Document
from formats import pdf_out

UTM = (500000.0, 8200000.0)
KINDS = ("line", "circle", "text", "block", "solid", "hatch", "point",
         "dots", "image")


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture(scope="module")
def picture(app, tmp_path_factory):
    from PySide6.QtGui import QColor, QImage

    path = tmp_path_factory.mktemp("img") / "half.png"
    image = QImage(40, 40, QImage.Format_RGB32)
    image.fill(QColor("white"))
    for x in range(20):
        for y in range(40):
            image.setPixelColor(x, y, QColor("black"))
    assert image.save(str(path))
    return str(path)


def _draw(kind, ox, oy, picture):
    document = Document.new()
    doc, msp = document.doc, document.doc.modelspace()
    if kind == "line":
        for i in range(4):
            msp.add_line((ox, oy + i), (ox + 3, oy + i + 0.5))
    elif kind == "circle":
        msp.add_circle((ox + 2, oy + 2), 1.3)
    elif kind == "text":
        msp.add_text("LOTE 12", height=0.6, rotation=20).set_placement(
            (ox + 0.4, oy + 1))
    elif kind == "block":
        block = doc.blocks.new("B")
        block.add_lwpolyline([(0, 0), (1, 0), (0.5, 1)], close=True)
        for i in range(3):
            msp.add_blockref("B", (ox + 1 + i, oy + 1),
                             dxfattribs={"rotation": 25 * i})
    elif kind == "solid":
        msp.add_solid([(ox + 1, oy + 1), (ox + 3, oy + 1),
                       (ox + 1, oy + 3), (ox + 3, oy + 2)])
    elif kind == "hatch":
        hatch = msp.add_hatch(color=1)
        hatch.paths.add_polyline_path(
            [(ox + 1, oy + 1), (ox + 3, oy + 1), (ox + 2, oy + 3)],
            is_closed=True)
    elif kind == "point":
        doc.header["$PDMODE"] = 3
        doc.header["$PDSIZE"] = 0.8
        msp.add_point((ox + 2, oy + 2))
    elif kind == "dots":
        doc.linetypes.add("DOTS", [0.5, 0.0, -0.5])
        msp.add_line((ox, oy + 2), (ox + 4, oy + 2),
                     dxfattribs={"linetype": "DOTS", "lineweight": 211})
    elif kind == "image":
        image = doc.add_image_def(picture, (40, 40))
        msp.add_image(image, (ox + 1, oy + 1), (2, 2), rotation=15)
    return document


def _pixels(path):
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtPdf import QPdfDocument

    pdf = QPdfDocument()
    pdf.load(str(path))
    assert pdf.pageCount() == 1
    page = pdf.render(0, QSize(400, 400))
    sheet = QImage(400, 400, QImage.Format_Grayscale8)
    sheet.fill(QColor("white"))
    painter = QPainter(sheet)
    painter.drawImage(0, 0, page)
    painter.end()
    pdf.close()
    raw = np.frombuffer(sheet.constBits(), np.uint8)
    return raw.reshape(400, sheet.bytesPerLine())[:, :400].astype(int)


@pytest.mark.parametrize("extents", (False, True), ids=("window", "extents"))
@pytest.mark.parametrize("kind", KINDS)
def test_utm_plots_like_the_origin(app, picture, tmp_path, kind, extents):
    pages = []
    for name, (ox, oy) in (("local", (0.0, 0.0)), ("utm", UTM)):
        path = tmp_path / f"{name}.pdf"
        printer = pdf_out.make_pdf_printer_mm(str(path), 100, 100)
        area = None if extents else (ox - 0.5, oy - 0.5, ox + 4.5, oy + 4.5)
        pdf_out.plot(_draw(kind, ox, oy, picture), printer, area=area,
                     mm_per_unit=20.0, ctb="")
        pages.append(_pixels(path))
    local, utm = pages
    ink = int((local < 200).sum())
    assert ink > 20                                  # there is a drawing
    assert int((abs(local - utm) > 100).sum()) <= ink * 0.02
