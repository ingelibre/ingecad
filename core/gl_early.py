# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Have Windows load the graphics driver while the program loads its code.

The first OpenGL context of a process makes Windows load the maker's driver:
0.6 s of the 2.4 the window took to come up (2026-12-28, GeForce RTX 4060).
It is another library's work, so a thread can have it done meanwhile. Asking
for the description of a pixel format is enough to load it; no window, no
context. If it cannot be done, the first context pays for it, as before.
"""
from __future__ import annotations

import sys
import threading
from typing import Optional


def _ask() -> int:
    import ctypes

    user = ctypes.WinDLL("user32")
    gdi = ctypes.WinDLL("gdi32")
    user.GetDC.restype = ctypes.c_void_p
    screen = ctypes.c_void_p(user.GetDC(None))
    try:
        return gdi.DescribePixelFormat(screen, 1, 0, None)
    finally:
        user.ReleaseDC(None, screen)


def load() -> Optional[threading.Thread]:
    """Begin; None where there is nothing to do."""
    if sys.platform != "win32":
        return None
    from core import gc_guard

    def work() -> None:
        with gc_guard.paused():
            try:
                _ask()
            except Exception:                 # noqa: BLE001 - see the module
                pass

    thread = threading.Thread(target=work, name="gl-early", daemon=True)
    gc_guard.start(thread)
    return thread
