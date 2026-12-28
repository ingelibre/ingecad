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
ABI = 5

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
            ctypes.py_object, ctypes.py_object, ctypes.py_object]
        found.ingecad_write_entities.restype = ctypes.py_object
        found.ingecad_write_entities.argtypes = [
            ctypes.py_object, ctypes.py_object, ctypes.py_object, ctypes.py_object,
            ctypes.c_int, ctypes.py_object, ctypes.py_object]
        found.ingecad_fill_paths.restype = ctypes.py_object
        found.ingecad_fill_paths.argtypes = [
            ctypes.py_object, ctypes.c_double, ctypes.c_double]
        found.ingecad_path_segments.restype = ctypes.py_object
        found.ingecad_path_segments.argtypes = [ctypes.py_object, ctypes.c_double]
        found.ingecad_owner_runs.restype = ctypes.py_object
        found.ingecad_owner_runs.argtypes = [
            ctypes.py_object, ctypes.c_void_p, ctypes.c_size_t, ctypes.py_object]
        # numbers in, numbers out: the same file, called with the GIL released
        numbers = ctypes.CDLL(str(path))
        doubles, size = ctypes.POINTER(ctypes.c_double), ctypes.c_size_t
        numbers.ingecad_hatch_dashes.restype = ctypes.c_int
        numbers.ingecad_hatch_dashes.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, size, ctypes.c_char_p, size,
            ctypes.c_void_p, size, ctypes.c_double,
            ctypes.POINTER(doubles), ctypes.POINTER(size)]
        numbers.ingecad_grid_order.restype = ctypes.c_int
        numbers.ingecad_grid_order.argtypes = [
            ctypes.c_void_p, size, size, ctypes.c_void_p, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_void_p]
        numbers.ingecad_free.restype = None
        numbers.ingecad_free.argtypes = [doubles, size]
        found.numbers = numbers
    except (OSError, AttributeError) as exc:
        logger.warning("native library not usable: %s", exc)
        return None
    return found


def dxf_tag_groups(data: bytes, encoding: str, plans: tuple = ()) -> Optional[list]:
    """The text of a DXF as ezdxf's compiled tags, one ``Tags`` per structure
    tag: ``list(group_tags(tag_compiler(ascii_tags_loader(stream))))`` for a
    stream opened with ``encoding`` and ``errors="surrogateescape"``.

    With ``plans`` (:func:`_plans`), the plain entities of those types come as
    ``(class, attributes[, points])`` instead."""
    found = library()
    if found is None:
        return None
    from ezdxf.lldxf.tags import Tags
    from ezdxf.math import Vec3
    from ezdxf.lldxf.types import DXFBinaryTag, DXFTag, DXFVertex

    if DXFTag.__slots__ != ("_code", "_value"):
        return None                      # not the ezdxf this was written for
    utf8 = encoding.lower().replace("-", "").replace("_", "") == "utf8"
    groups: list = []
    done = found.ingecad_load_tags(
        data, len(data), None if utf8 else encoding.encode("ascii"),
        (DXFTag, DXFVertex, DXFBinaryTag, Tags, Vec3), plans, groups)
    return groups if done else None


#: Entity types that load nothing but attributes, each through ezdxf's
#: ``simple_dxfattribs_loader``. (What some do for R12 files besides does not
#: matter: those files get no plans.)
_SIMPLE = ("LINE", "POINT", "CIRCLE", "ARC", "ELLIPSE", "INSERT", "TEXT",
           "SOLID", "TRACE", "3DFACE", "POLYLINE", "VERTEX", "SEQEND")
_CODES = 1072
_known: Optional[tuple] = None


class _Asked(Exception):
    pass


def _simple_mapping(cls) -> dict:
    """The group codes ``cls`` loads its attributes by: what it hands to
    ``simple_dxfattribs_loader``, asked rather than copied from ezdxf."""
    from ezdxf.entities.dxfns import SubclassProcessor
    from ezdxf.lldxf.extendedtags import ExtendedTags

    class Asking(SubclassProcessor):
        def simple_dxfattribs_loader(self, dxf, group_code_mapping):
            raise _Asked(group_code_mapping)

    tags = ExtendedTags.from_text(f"0\n{cls.DXFTYPE}\n5\nFF\n100\nAcDbEntity\n")
    try:
        cls().load_dxf_attribs(Asking(tags, "AC1015"))
    except _Asked as answer:
        return answer.args[0]
    raise LookupError(cls.DXFTYPE)


def _plans() -> tuple:
    """What the library needs to know of the entity types it may finish by
    itself: ``(name, class, tables)``. A table says what a group code is:
    an attribute, nothing (0) or a reason to leave the entity alone (1)."""
    global _known
    if _known is not None:
        return _known
    from ezdxf.entities import factory
    from ezdxf.entities.dxfgfx import acdb_entity_group_codes
    from ezdxf.entities.lwpolyline import acdb_lwpolyline_group_codes

    def table(mapping: dict, others: int) -> tuple:
        flags = bytearray([others]) * _CODES
        names = []
        for code, name in mapping.items():
            if isinstance(name, str) and not name.startswith("*"):
                names.append((code, sys.intern(name)))
            elif isinstance(name, str):
                flags[code] = 0              # a callback: not stored
        return bytes(flags), tuple(names)

    try:
        plans = [(name.encode(), factory.cls(name),
                  (table(_simple_mapping(factory.cls(name)), 0),))
                 for name in _SIMPLE]
        # its two subclasses load apart, and an unknown code has a sequel
        # there: a proxy graphic, a misplaced attribute to recover
        graphic, sequel = table(acdb_entity_group_codes, 1), bytearray()
        sequel[:] = graphic[0]
        for code in (92, 160, 310):
            sequel[code] = 1
        names = tuple(n for n in graphic[1] if n[0] not in (92, 160, 310))
        plans.append((b"LWPOLYLINE", factory.cls("LWPOLYLINE"),
                      ((bytes(sequel), names), table(acdb_lwpolyline_group_codes, 1))))
        _known = tuple(plans)
    except Exception as exc:                 # noqa: BLE001 - another ezdxf
        logger.warning("entities are loaded by ezdxf alone: %r", exc)
        _known = ()
    return _known


def _finished(item: tuple, doc):
    """The entity ezdxf's ``factory.load`` makes, from the library's item."""
    entity = item[0]()
    entity.doc = doc
    entity.dxf.__dict__.update(item[1])
    if len(item) == 3:
        import numpy as np

        entity.lwpoints.values = np.frombuffer(
            item[2], dtype=np.float64).reshape(-1, 5).copy()
    return entity.cast() if hasattr(entity, "cast") else entity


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

    load_entities = loader.load_dxf_entities

    def load_dxf_entities(entities, doc=None):
        for entity in entities:
            if type(entity) is tuple:
                yield _finished(entity, doc)
            else:
                yield from load_entities((entity,), doc)

    group_tags._ingecad_patch = True
    loader.group_tags = group_tags
    loader.load_dxf_entities = load_dxf_entities


def read_dxf(data: bytes, encoding: str):
    """``ezdxf.read`` of a text DXF, or None when it is Python's turn. A file
    that is broken is Python's turn too: it raises what it always raised."""
    groups = dxf_tag_groups(data, encoding, _plans())
    if groups is None:
        return None
    from ezdxf.document import Drawing

    _teach_loader()
    return Drawing.from_tags(_Grouped(groups))


#: Entity types whose text the library writes by itself.
WRITTEN = frozenset(("LINE", "POINT", "CIRCLE", "ARC", "INSERT", "TEXT", "SOLID", "TRACE",
                     "3DFACE", "LWPOLYLINE", "POLYLINE", "VERTEX", "SEQEND", "ELLIPSE",
                     "ATTRIB", "ATTDEF"))
#: (class, flags or None, version) -> what it writes, or None
_told: dict = {}


class _Steps(list):
    """Stands in for the tag writer while a type is asked what it writes."""

    force_optional = False
    write_handles = True

    def __init__(self, version: str) -> None:
        super().__init__()
        self.dxfversion = version

    def write_tag2(self, code: int, value) -> None:
        self.append((0, b"%3d\n%s\n" % (code, str(value).encode("ascii"))))

    def write_tags(self, tags) -> None:
        self.append((3,))                    # a polyline's points: nothing else has any

    def attributes(self, plan) -> None:
        """The attributes core.dxf_write is asked for, by its own plan."""
        kinds = {str: 0, int: 1, float: 2, None: 3}
        for (name, _attrib, head, cast, optional, default, callback, flat, since) in plan:
            if self.dxfversion < since:
                continue
            if callback:
                if name != "count":
                    raise LookupError(name)
                self.append((2, head.encode()))
                continue
            heads = tuple(h.encode() for h in (head if cast is None else (head,) * 3))
            self.append((1, sys.intern(name), heads, 4 if flat else kinds[cast],
                         int(optional), default))


def _steps(entity, flags: int, version: str):
    """What the type of ``entity`` writes: asked of ezdxf, not copied from it.
    ``(flagged, parts, needed, bounded, steps)`` or None: Python writes it."""
    from ezdxf.entities import DXFEntity, Insert, LWPolyline, Polyline

    cls = type(entity)
    kind = cls.DXFTYPE
    own_export = {"POLYLINE": Polyline, "INSERT": Insert}.get(kind, DXFEntity).export_dxf
    own_check = (LWPolyline if kind == "LWPOLYLINE" else DXFEntity).preprocess_export
    if (kind not in WRITTEN or version < "AC1015"
            # there they carry more than attributes
            or (kind in ("ATTRIB", "ATTDEF") and version >= "AC1032")
            or cls.export_dxf is not own_export
            or cls.preprocess_export is not own_check
            or cls.export_base_class is not DXFEntity.export_base_class
            or cls.export_xdata is not DXFEntity.export_xdata):
        return None
    flagged = kind in ("POLYLINE", "VERTEX")
    key = cls, flags if flagged else None, version, cls.export_entity
    if key not in _told:
        try:
            model = cls()
            needed = ("vtx2", "vtx3") if kind in ("SOLID", "TRACE", "3DFACE") else ()
            for name in needed:
                model.dxf.set(name, (0, 0, 0))
            bounded = ()
            if kind == "ELLIPSE":            # ezdxf corrects it, or refuses
                needed, bounded = ("ratio",), (("ratio", 1e-10, 1.0),)
                model.dxf.ratio = 0.5
            elif kind == "INSERT":           # else it is another subclass
                bounded = tuple((n, float("-inf"), 1.0)
                                for n in ("column_count", "row_count"))
            if flagged:
                model.dxf.flags = flags
            steps = _Steps(version)
            steps.append((0, b"  0\n%s\n" % kind.encode()))
            model.export_entity(steps)
            if kind == "INSERT":
                name = next(i for i, s in enumerate(steps)
                            if s == (0, b"100\nAcDbBlockReference\n"))
                steps.insert(name + 1, (4, b" 66\n1\n"))
            _told[key] = (int(flagged), {"POLYLINE": 1, "INSERT": 2}.get(kind, 0),
                          tuple(map(sys.intern, needed)),
                          bounded, tuple(steps))
        except Exception as exc:             # noqa: BLE001 - another ezdxf
            logger.warning("%s is written by ezdxf alone: %r", kind, exc)
            _told[key] = None
    return _told[key]


def write_entities(entities, version: str, encoding: str, errors: str, force: bool,
                   other) -> Optional[bytes]:
    """The text of ``entities`` in a DXF, encoded, line ends ``\\n``; None
    without the library. ``other(entity, part)`` gives the bytes of what is
    out of the ordinary: the entity (0), its head (1) or its tail (2)."""
    found = library()
    if found is None:
        return None
    from ezdxf.math import Vec2, Vec3

    return found.ingecad_write_entities(
        tuple(entities), (float, int, str, Vec3, Vec2, None, str.encode),
        encoding, errors, int(force),
        lambda entity, flags: _steps(entity, flags, version), other)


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


def _parts(paths) -> tuple:
    out = []
    for path in paths:
        out.append(path._vertices)
        out.append(path._commands)
    return tuple(out)


def fill_paths(paths, distance: float, heights: float):
    """The outlines of ezdxf's ``NumpyPath2d`` paths filled, holes and all:
    (triangles as the bytes of x, y doubles, ``heights`` plus the height of
    each exterior, how many exteriors); None: Python's turn. It is what
    ``VertexBackend.draw_filled_paths`` makes with ezdxf's flattening and
    earcut, to the last bit."""
    found = library()
    if found is None:
        return None
    return found.ingecad_fill_paths(_parts(paths), distance, heights) or None


def path_segments(path, distance: float) -> Optional[bytes]:
    """The path flattened, as the bytes of x0 y0 x1 y1 doubles; or None."""
    found = library()
    if found is None:
        return None
    segments = found.ingecad_path_segments(_parts((path,)), distance)
    return None if segments is False else segments


def grid_order(xy, per: int, extents, div: int):
    """(cell of each primitive, order) sorted by cell: what render.batches
    makes of ``xy``, (n * per, 2) points; or None."""
    found = library()
    if found is None:
        return None
    import numpy as np

    n = len(xy) // per
    cells, order = np.empty(n, np.int32), np.empty(n, np.int64)
    box = np.array(extents, dtype=np.float64)
    if not found.numbers.ingecad_grid_order(xy.ctypes.data, n, per, box.ctypes.data, div,
                                            cells.ctypes.data, order.ctypes.data):
        return None
    return cells, order


def owner_runs(owners: list, order) -> Optional[list]:
    """[(owner, first, count)] of ``owners`` taken in ``order``, without the
    runs of None; or None, without the library."""
    found = library()
    if found is None or type(owners) is not list:
        return None
    flat = found.ingecad_owner_runs(owners, order.ctypes.data, len(order), None)
    return list(zip(flat[0::3], flat[1::3], flat[2::3]))
