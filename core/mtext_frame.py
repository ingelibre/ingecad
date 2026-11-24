# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The rectangle an MTEXT's text really covers.

ezdxf's bounding box of an MTEXT is, in its own words, an educated guess: it
broke a text without a column width at every space, took the whole column of
one that has it, and knew neither inline codes nor the style's width. The
selection rectangle and the click went by that guess. Here the text is laid
out by the layouters the drawing uses, only measuring.
"""
from __future__ import annotations

from ezdxf.addons.drawing import frontend as _frontend
from ezdxf.addons.drawing.text import simplified_text_chunks
from ezdxf.addons.drawing.unified_text_renderer import UnifiedTextRenderer
from ezdxf.fonts import fonts
from ezdxf.math import Vec2, Vec3
from ezdxf.tools import text_layout
from ezdxf.tools.text_size import WordSizeDetector

#: What a layout's word box lacks under its baseline, in text heights.
DESCENDER = 0.3


#: (font face, height, width factor) -> font. ezdxf looks the file up in the
#: whole font list for every word: nine tenths of the time of a layout.
_FONTS: dict = {}


class _Measure(WordSizeDetector):
    """Word boxes of a formatted MTEXT."""

    def get_font(self, ctx):
        key = (ctx.font_face, ctx.cap_height, ctx.width_factor)
        font = _FONTS.get(key)
        if font is None:
            font = _FONTS[key] = super().get_font(ctx)
        return font


def _formatted(mtext):
    """Word corners of an MTEXT with inline codes, as drawn by ezdxf's
    complex renderer: (points relative to the insert, x axis, y axis)."""
    measure = _Measure()
    measure.reset()
    layout = measure.layout_engine(mtext)
    layout.place(align=text_layout.LayoutAlignment(mtext.dxf.attachment_point))
    layout.render()
    points = []
    for low, high in measure.word_boxes():
        points.append(Vec2(low.x, low.y - DESCENDER * (high.y - low.y)))
        points.append(high)
    ucs = mtext.ucs()
    return points, ucs.ux, ucs.uy


_engine = UnifiedTextRenderer()


def _plain(mtext):
    """The same for an MTEXT without them, by ezdxf's simple renderer."""
    face = fonts.get_entity_font_face(mtext)
    ux = Vec3.from_deg_angle(mtext.get_rotation())
    uy = Vec3(-ux.y, ux.x)
    insert = Vec3(mtext.dxf.insert)
    points = []
    for line, transform, height in simplified_text_chunks(
            mtext, _engine, font_face=face):
        if not line.strip():
            continue
        metrics = _engine.get_font_measurements(face, height)
        width = _engine.get_text_line_width(line, face, height)
        for corner in (Vec3(0, -metrics.descender_height), Vec3(width, height)):
            at = transform.transform(corner) - insert
            points.append(Vec2(at.dot(ux), at.dot(uy)))
    return points, ux, uy


def mtext_quad(mtext):
    """The four corners [(x, y)] of the text's rectangle, from its lower left
    one and turned with it, or None when it shows nothing."""
    # the frontend's own answer (and core.ezdxf_patches') to which layouter
    if _frontend.is_complex_mtext(mtext):
        points, ux, uy = _formatted(mtext)
    else:
        points, ux, uy = _plain(mtext)
    if not points:
        return None
    x0, x1 = min(p.x for p in points), max(p.x for p in points)
    y0, y1 = min(p.y for p in points), max(p.y for p in points)
    insert = Vec3(mtext.dxf.insert)
    corners = (insert + ux * x + uy * y
               for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)))
    return [(c.x, c.y) for c in corners]
