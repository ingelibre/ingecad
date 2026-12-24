# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""A plot from the Model tab lands in the middle of the page.

The printer's margins were counted twice: everything came out 3.5 mm right
of and below the centre, and a drawing as large as the page lost an edge.
"""
from __future__ import annotations

import ezdxf
import numpy as np
import pytest

from core.document import Document
from formats import pdf_out

MM = 4                                   # pixels per paper mm in the raster


def _page(path):
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtPdf import QPdfDocument

    pdf = QPdfDocument()
    pdf.load(str(path))
    size = pdf.pagePointSize(0)
    w, h = (round(v / 72 * 25.4 * MM) for v in (size.width(), size.height()))
    image = QImage(w, h, QImage.Format_RGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    painter.drawImage(0, 0, pdf.render(0, QSize(w, h)))
    painter.end()
    grey = image.convertToFormat(QImage.Format_Grayscale8)
    return np.frombuffer(grey.constBits(), np.uint8).reshape(
        h, grey.bytesPerLine())[:, :w] < 200


def _frame(path, width, height, landscape, mm_per_unit):
    doc = ezdxf.new("R2018")
    doc.modelspace().add_lwpolyline(
        [(0, 0), (width, 0), (width, height), (0, height)], close=True)
    printer = pdf_out.make_pdf_printer(str(path), "A4", landscape)
    pdf_out.plot(Document(doc), printer, mm_per_unit=mm_per_unit)
    ink = _page(path)
    ys, xs = np.nonzero(ink)
    h, w = ink.shape
    return (xs.min() / MM, (w - 1 - xs.max()) / MM,
            ys.min() / MM, (h - 1 - ys.max()) / MM)


@pytest.mark.parametrize("landscape", [True, False])
@pytest.mark.parametrize("mm_per_unit", [10.0, None])
def test_the_drawing_is_centred(qapp, tmp_path, landscape, mm_per_unit):
    left, right, top, bottom = _frame(
        tmp_path / "a.pdf", 12, 8, landscape, mm_per_unit)
    assert left == pytest.approx(right, abs=0.5)
    assert top == pytest.approx(bottom, abs=0.5)


def test_fitted_to_the_page_it_keeps_its_four_sides(qapp, tmp_path):
    # the printable A4: no side may fall off
    left, right, top, bottom = _frame(tmp_path / "a.pdf", 290, 203, True, None)
    assert min(left, right, top, bottom) > 2.0
