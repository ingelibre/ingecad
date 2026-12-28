# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Have Windows load the graphics driver while the program loads its code.

The first OpenGL context of a process makes Windows load the maker's driver:
0.6 s of the 2.4 the window took to come up (2026-12-28, GeForce RTX 4060).
It is another library's work, so a thread can have it done meanwhile, with a
context of its own on a window nobody sees. (Asking for the description of a
pixel format was not enough: the first context took as long.) If it cannot be
done, the first context pays for it, as before.
"""
from __future__ import annotations

import sys
import threading
from typing import Optional


def _make_one() -> bool:
    """Create an OpenGL context the old way, make it current, throw it away."""
    import ctypes
    from ctypes import wintypes as w

    class PixelFormat(ctypes.Structure):          # PIXELFORMATDESCRIPTOR
        _fields_ = ([("size", w.WORD), ("version", w.WORD), ("flags", w.DWORD)]
                    + [(f"b{i}", ctypes.c_ubyte) for i in range(20)]
                    + [(f"d{i}", w.DWORD) for i in range(3)])

    H = ctypes.c_void_p
    user, gdi, gl = (ctypes.WinDLL(n) for n in ("user32", "gdi32", "opengl32"))
    for lib, name, result, *takes in (
            (user, "CreateWindowExW", H, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
             w.INT, w.INT, w.INT, w.INT, H, H, H, H),
            (user, "DestroyWindow", w.BOOL, H),
            (user, "GetDC", H, H), (user, "ReleaseDC", w.INT, H, H),
            (gdi, "ChoosePixelFormat", w.INT, H, ctypes.POINTER(PixelFormat)),
            (gdi, "SetPixelFormat", w.BOOL, H, w.INT, ctypes.POINTER(PixelFormat)),
            (gl, "wglCreateContext", H, H), (gl, "wglDeleteContext", w.BOOL, H),
            (gl, "wglMakeCurrent", w.BOOL, H, H)):
        function = getattr(lib, name)
        function.restype, function.argtypes = result, takes

    POPUP, FOR_OPENGL = 0x80000000, 0x4 | 0x20 | 0x1   # a window, GL, two buffers
    window = user.CreateWindowExW(0, "STATIC", "", POPUP, 0, 0, 1, 1,
                                  None, None, None, None)
    if not window:
        return False
    dc = context = None
    try:
        dc = user.GetDC(window)
        wanted = PixelFormat(size=ctypes.sizeof(PixelFormat), version=1,
                             flags=FOR_OPENGL)
        wanted.b1 = 32                            # colour bits
        number = gdi.ChoosePixelFormat(dc, ctypes.byref(wanted))
        if not number or not gdi.SetPixelFormat(dc, number, ctypes.byref(wanted)):
            return False
        context = gl.wglCreateContext(dc)
        return bool(context and gl.wglMakeCurrent(dc, context))
    finally:
        if context:
            gl.wglMakeCurrent(None, None)
            gl.wglDeleteContext(context)
        if dc:
            user.ReleaseDC(window, dc)
        user.DestroyWindow(window)


def load() -> Optional[threading.Thread]:
    """Begin; None where there is nothing to do."""
    if sys.platform != "win32":
        return None
    from core import gc_guard, times

    def work() -> None:
        with gc_guard.paused():
            try:
                _make_one()
            except Exception:                 # noqa: BLE001 - see the module
                pass
            times.mark("graphics driver loaded")

    thread = threading.Thread(target=work, name="gl-early", daemon=True)
    gc_guard.start(thread)
    return thread
