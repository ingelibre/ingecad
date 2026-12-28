# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Where the time goes on a machine we cannot sit at.

``INGECAD_TIMES=/a/file.txt ingecad plan.dwg`` appends to that file when each
step of starting and opening was reached, in seconds since the program began,
and, while the window does not answer for more than ``STALL_S``, what every
thread is doing. Without the variable nothing here does anything.

The stacks are taken by a Python thread, which holds the interpreter lock as
it reads them. faulthandler's own timer does not: on Windows it read the
stack of a thread that was running, and brought the program down in 7 of 13
openings (2026-12-28). The price: while a native call keeps the lock there is
no stack, only how long the window was silent.
"""
from __future__ import annotations

import os
import sys
import threading
import time
import traceback

#: Before this module, a tenth of a second of Python itself starting.
_begin = time.perf_counter()
STALL_S = 0.3
_file = None
_timer = None
_profile = None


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


def profile() -> None:
    """With ``INGECAD_TIMES_PROFILE=1`` besides, tell which functions the
    start was spent in. (It makes Python itself twice as slow.)"""
    global _profile
    if _file is None or os.environ.get("INGECAD_TIMES_PROFILE", "") != "1":
        return
    import cProfile

    _profile = cProfile.Profile()
    _profile.enable()


def profile_done() -> None:
    global _profile
    if _profile is None:
        return
    import pstats

    _profile.disable()
    told = pstats.Stats(_profile, stream=_file)
    _profile = None
    told.sort_stats("tottime").print_stats(45)
    told.sort_stats("cumtime").print_stats(110)


def _stacks() -> str:
    names = {t.ident: t.name for t in threading.enumerate()}
    out = []
    for ident, frame in sys._current_frames().items():
        if ident != threading.get_ident():
            out.append(f"  thread {names.get(ident, ident)}\n"
                       + "".join(traceback.format_stack(frame)))
    return "".join(out)


def watch(app) -> None:
    """Tell when the window stops answering, and what it was doing."""
    global _timer
    if _file is None or _timer is not None:
        return
    from PySide6.QtCore import QTimer

    from core import gc_guard

    last = time.perf_counter()
    over = threading.Event()

    def beat() -> None:
        nonlocal last
        now = time.perf_counter()
        if now - last > STALL_S:
            mark(f"the window did not answer for {now - last:.2f} s")
        last = now

    def look() -> None:
        # no collection on this thread, ever (core.gc_guard): the collector
        # stays off for as long as the record lasts
        with gc_guard.paused():
            while not over.wait(STALL_S / 2):
                if time.perf_counter() - last > STALL_S:
                    mark("not answering\n" + _stacks())

    _timer = QTimer(app)
    _timer.setInterval(50)
    _timer.timeout.connect(beat)
    _timer.start()
    app.aboutToQuit.connect(over.set)
    gc_guard.start(threading.Thread(target=look, name="times", daemon=True))
