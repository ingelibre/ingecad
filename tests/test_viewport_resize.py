# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The frame Qt paints while the window changes size."""
import pytest
from PySide6.QtCore import Qt

from views.viewport import Viewport


def test_the_frame_painted_while_resizing_has_the_new_proportions(qapp):
    seen = []

    class Watched(Viewport):
        def paintGL(self):
            seen.append((self.view.width, self.view.height)
                        == (self.width(), self.height()))
            super().paintGL()

    view = Watched()
    try:
        view.setAttribute(Qt.WA_DontShowOnScreen)
        view.resize(400, 300)
        view.show()
        view.grabFramebuffer()
        if view.context() is None or not seen:
            pytest.skip("no OpenGL on this platform")
        seen.clear()
        view.resize(900, 300)
        qapp.processEvents()
        assert seen and all(seen)
    finally:
        view.close()
        view.deleteLater()
