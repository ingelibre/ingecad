# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The compiled loops of ``native/`` (Rust), each optional.

Python owns the behaviour: every function here answers None when the library
is missing, was built for another version of itself, or meets data it does
not vouch for, and the caller goes on with the Python way it replaces, which
gives the same result (tests/test_native.py). ``native/build.sh`` makes the
library; ``INGECAD_NATIVE=0`` does without it.

Loaded with ctypes and speaking Python's stable ABI, so one build serves
every Python from 3.12 on.
"""
from __future__ import annotations

import ctypes
import logging
import os
import sys
from pathlib import Path
from typing import Optional

from core import paths

logger = logging.getLogger("ingecad")

#: What the functions below expect; `ingecad_native_abi` in native/src/lib.rs.
ABI = 2

_UNTRIED = object()
_library = _UNTRIED


def library_path() -> Path:
    name = "ingecad_native.dll" if paths.on_windows() else "libingecad_native.so"
    return paths.app_root() / "native" / "bin" / name


def library() -> Optional[ctypes.PyDLL]:
    """The library, or None: absent, unusable or switched off."""
    global _library
    if _library is _UNTRIED:
        _library = _load()
    return _library


def _load() -> Optional[ctypes.PyDLL]:
    if os.environ.get("INGECAD_NATIVE") == "0" or sys.version_info < (3, 12):
        return None
    if not getattr(sys, "_is_gil_enabled", lambda: True)():
        return None                      # another ABI: no stable one yet
    path = library_path()
    if not path.is_file():
        return None
    try:
        # PyDLL, not CDLL: the functions touch Python objects, GIL held
        found = ctypes.PyDLL(str(path))
        if found.ingecad_native_abi() != ABI:
            logger.warning("%s is of another version: not used", path)
            return None
        found.ingecad_load_tags.restype = ctypes.py_object
        found.ingecad_load_tags.argtypes = [
            ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p,
            ctypes.py_object, ctypes.py_object]
        # numbers in, numbers out: the same file, called with the GIL released
        numbers = ctypes.CDLL(str(path))
        doubles, size = ctypes.POINTER(ctypes.c_double), ctypes.c_size_t
        numbers.ingecad_hatch_dashes.restype = ctypes.c_int
        numbers.ingecad_hatch_dashes.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, size, ctypes.c_char_p, size,
            ctypes.c_void_p, size, ctypes.c_double,
            ctypes.POINTER(doubles), ctypes.POINTER(size)]
        numbers.ingecad_free.restype = None
        numbers.ingecad_free.argtypes = [doubles, size]
        found.numbers = numbers
    except (OSError, AttributeError) as exc:
        logger.warning("native library not usable: %s", exc)
        return None
    return found


def dxf_tag_groups(data: bytes, encoding: str) -> Optional[list]:
    """The text of a DXF as ezdxf's compiled tags, one ``Tags`` per structure
    tag: ``list(group_tags(tag_compiler(ascii_tags_loader(stream))))`` for a
    stream opened with ``encoding`` and ``errors="surrogateescape"``."""
    found = library()
    if found is None:
        return None
    from ezdxf.lldxf.tags import Tags
    from ezdxf.lldxf.types import DXFBinaryTag, DXFTag, DXFVertex

    if DXFTag.__slots__ != ("_code", "_value"):
        return None                      # not the ezdxf this was written for
    utf8 = encoding.lower().replace("-", "").replace("_", "") == "utf8"
    groups: list = []
    done = found.ingecad_load_tags(
        data, len(data), None if utf8 else encoding.encode("ascii"),
        (DXFTag, DXFVertex, DXFBinaryTag, Tags), groups)
    return groups if done else None


class _Grouped:
    """Tags already grouped, on their way through ``Drawing.from_tags``."""

    def __init__(self, groups: list) -> None:
        self.groups = groups


def _teach_loader() -> None:
    """ezdxf's loader groups whatever stream it is given: let it take ours
    as it comes."""
    from ezdxf.lldxf import loader

    original = loader.group_tags
    if getattr(original, "_ingecad_patch", False):
        return

    def group_tags(tags, *args, **kwargs):
        if isinstance(tags, _Grouped):
            return iter(tags.groups)
        return original(tags, *args, **kwargs)

    group_tags._ingecad_patch = True
    loader.group_tags = group_tags


def read_dxf(data: bytes, encoding: str):
    """``ezdxf.read`` of a text DXF, or None when it is Python's turn. A file
    that is broken is Python's turn too: it raises what it always raised."""
    groups = dxf_tag_groups(data, encoding)
    if groups is None:
        return None
    from ezdxf.document import Drawing

    _teach_loader()
    return Drawing.from_tags(_Grouped(groups))


class HatchBoundary:
    """The boundary paths of a hatch, laid out once for all its line
    families. Built from the paths ``hatching.hatch_paths`` takes."""

    def __init__(self, paths) -> None:
        from array import array

        from ezdxf.math import Bezier4P
        from ezdxf.render.hatching import _path_elements

        kinds, coords = bytearray(), array("d")
        for path in paths:
            for element in _path_elements(path):
                curve = isinstance(element, Bezier4P)
                kinds.append(4 if curve else 2)
                for p in (element.control_points if curve else element):
                    coords.append(p.x)
                    coords.append(p.y)
        self.kinds, self.coords = bytes(kinds), coords


def hatch_dashes(baseline, boundary: HatchBoundary, seconds: float):
    """Every dash of a ``HatchBaseLine`` inside the boundary, as an (n, 4)
    array of x0 y0 x1 y1, and whether ``seconds`` ran out before the end;
    or None: what ``hatch_paths`` and ``PatternRenderer.render`` yield."""
    found = library()
    if found is None:
        return None
    import math
    from array import array

    import numpy as np

    pattern = array("d", baseline.line_pattern)
    line = array("d", (
        *baseline.origin, *baseline.direction, *baseline.offset,
        baseline.normal_distance, math.fsum([abs(e) for e in pattern])))
    out, count = ctypes.POINTER(ctypes.c_double)(), ctypes.c_size_t()

    def at(numbers):
        return numbers.buffer_info()[0]

    state = found.numbers.ingecad_hatch_dashes(
        at(line), at(pattern), len(pattern), boundary.kinds, len(boundary.kinds),
        at(boundary.coords), len(boundary.coords), max(0.0, seconds),
        ctypes.byref(out), ctypes.byref(count))
    if state not in (0, 1):
        return None
    try:
        dashes = (np.ctypeslib.as_array(out, (count.value,)).reshape(-1, 4).copy()
                  if count.value else np.empty((0, 4)))
    finally:
        found.numbers.ingecad_free(out, count)
    return dashes, state == 1
