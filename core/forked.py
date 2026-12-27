# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Do a job on several cores: numbered pieces, each on a fork of this process.

A fork inherits the drawing as it is in memory -- nothing to serialise,
nothing to read again -- and sends back only its result. The regen
(render.parallel) and the DXF writer (core.dxf_write) share this. Linux only;
anywhere else, and whenever anything goes wrong, :func:`run` says None and the
caller does the job by itself, as it always did.
"""
from __future__ import annotations

import itertools
import logging
import os
import sys
import warnings
from typing import Optional

logger = logging.getLogger(__name__)

#: Pieces that have not come back in this long are given up on.
TIMEOUT_S = 60.0

#: The jobs under way, by number: a regen and an automatic save may each
#: have one, on their own threads.
_works: dict = {}
_keys = itertools.count()


def available() -> bool:
    return sys.platform.startswith("linux") and hasattr(os, "fork")


def workers() -> int:
    return max(1, min(8, (os.cpu_count() or 1) - 1))


def run(work, weights, processes: Optional[int] = None, what: str = "work",
        timeout: float = TIMEOUT_S):
    """``[work(0), work(1), ...]``, one piece per weight, on forked workers;
    None if it could not be done. ``work`` must not touch Qt."""
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor

    count = len(weights)
    key = next(_keys)
    _works[key] = work            # the forked children find it here
    try:
        with warnings.catch_warnings():
            # "this process is multi-threaded, fork() may deadlock": the
            # children run only ezdxf and never Qt (see _run_piece), and a
            # child that dies or hangs anyway costs the serial way, not the
            # drawing: a dead one is noticed at once (BrokenProcessPool),
            # a stuck one at the timeout
            warnings.simplefilter("ignore", DeprecationWarning)
            pool = ProcessPoolExecutor(
                max_workers=min(processes or workers(), count),
                mp_context=multiprocessing.get_context("fork"))
            try:
                # the children fork here, inside this filter
                _spawn_gently(pool)
                # the longest first: one of them left for last was what
                # every other worker waited for
                order = sorted(range(count), key=lambda n: -weights[n])
                done = dict(zip(order, pool.map(
                    _run_piece, [(key, n) for n in order], timeout=timeout)))
                return [done[n] for n in range(count)]
            finally:
                for process in list(getattr(pool, "_processes", {}).values()):
                    process.kill()    # a stuck child must not outlive the job
                pool.shutdown(wait=False, cancel_futures=True)
    except Exception as exc:                  # noqa: BLE001 - serial will do
        logger.warning("parallel %s failed, going on without: %s: %s",
                       what, type(exc).__name__, exc)
        return None
    finally:
        _works.pop(key, None)


#: Pause between two forks, so the GUI thread gets the interpreter back.
FORK_BREATH_S = 0.006


def _spawn_gently(pool) -> None:
    """Start the pool's workers one by one with a pause in between.

    A fork of the window's process holds the GIL for ~20 ms (its page
    tables: a real plan open is a gigabyte), and the executor forks all of
    them back to back on the first submit -- eight in a row froze the GUI
    for 160-240 ms at the start of EVERY parallel regen, on every edit of a
    big plan and every sheet switch (measured, Planos Constructivos). Spread
    out, they are eight hiccups of a frame each. ``_spawn_process`` is the
    executor's own (3.9+) and spawns only the missing workers afterwards;
    without it the executor forks the burst as before.
    """
    import time

    spawn = getattr(pool, "_spawn_process", None)
    processes = getattr(pool, "_processes", None)
    if spawn is None or processes is None:
        return
    try:
        while len(processes) < pool._max_workers:
            spawn()
            time.sleep(FORK_BREATH_S)
    except Exception:                         # noqa: BLE001 - the burst, then
        return


def _run_piece(piece):
    # The fork copied every object of the window, Qt wrappers included. A
    # garbage collection here would run their destructors outside Qt's
    # thread -- the crash core/gc_guard exists for. The child lives for
    # seconds: it never collects.
    import gc

    gc.disable()
    key, number = piece
    return _works[key](number)
