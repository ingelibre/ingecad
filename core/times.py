# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Where the time goes on a machine we cannot sit at.

``INGECAD_TIMES=/a/file.txt ingecad plan.dwg`` appends to that file when each
step of starting and opening was reached, in seconds since the program began,
and, while the window does not answer for more than ``STALL_S``, what every
thread is doing. Without the variable nothing here does anything.

The stacks are written by faulthandler, from a C thread that needs no
interpreter lock: a native call that keeps the lock is seen too.
"""
from __future__ import annotations

import os
import time

#: Before this module, a tenth of a second of Python itself starting.
_begin = time.perf_counter()
STALL_S = 0.3
_file = None
_timer = None


def start() -> None:
    """Begin the record, if it was asked for."""
    global _file
    path = os.environ.get("INGECAD_TIMES", "")
    if not path or _file is not None:
        return
    try:
        _file = open(path, "a", encoding="utf-8", buffering=1)
    except OSError:
        return
    mark("begin")


def mark(what: str) -> None:
    """``what`` has just been reached."""
    if _file is not None:
        try:
            _file.write(f"{time.perf_counter() - _begin:8.3f}  {what}\n")
        except (OSError, ValueError):
            pass


def watch(app) -> None:
    """Tell when the window stops answering, and what it was doing."""
    global _timer
    if _file is None or _timer is not None:
        return
    import faulthandler

    from PySide6.QtCore import QTimer

    last = time.perf_counter()

    def beat() -> None:
        nonlocal last
        now = time.perf_counter()
        if now - last > STALL_S:
            mark(f"the window did not answer for {now - last:.2f} s")
        last = now
        faulthandler.dump_traceback_later(STALL_S, repeat=True, file=_file)

    _timer = QTimer(app)
    _timer.setInterval(50)
    _timer.timeout.connect(beat)
    _timer.start()
    app.aboutToQuit.connect(faulthandler.cancel_dump_traceback_later)
