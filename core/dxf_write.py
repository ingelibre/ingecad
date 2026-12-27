# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Write a DXF faster, to the same byte.

ezdxf writes one group at a time, and for each one looks up its definition,
reads the value through three calls, builds a tag object, formats it and
hands it to the encoder: 1.7 million times in a 20 MB drawing. Here the
definitions an object type needs are looked up once, and the text of many
objects is encoded in one go.

A big drawing is written on several cores besides: forks of this process
write runs of objects (core.forked), and what is between them -- header,
tables, the head and tail of every block -- is written here, around them.
"""
from __future__ import annotations

from ezdxf.document import Drawing
from ezdxf.entities.dxfns import DXFNamespace
from ezdxf.entitydb import EntitySpace
from ezdxf.lldxf import types
from ezdxf.lldxf.attributes import XType
from ezdxf.lldxf.tagwriter import TagWriter

from core import forked

#: objects written between two trips to the encoder
_FLUSH = 500

#: (id of the definitions, names) -> (the definitions, one step per name)
_plans: dict = {}

#: What :func:`install` replaces, as ezdxf has it.
ORIGINALS = ((DXFNamespace, "export_dxf_attribs", DXFNamespace.export_dxf_attribs),
             (TagWriter, "write_tags", TagWriter.write_tags),
             (EntitySpace, "export_dxf", EntitySpace.export_dxf),
             (Drawing, "export_sections", Drawing.export_sections))
_one_by_one = DXFNamespace.export_dxf_attribs


#: Drawings lighter than this (see _weight) are written by this process alone.
MIN_WEIGHT = 25_000
#: Runs of objects per worker: each takes the next one when it is free.
RUNS_PER_WORKER = 3


class _Text:
    """Stands in for the file while a drawing is written: collects."""

    def __init__(self, stream) -> None:
        self.stream = stream
        #: id(entity space) -> its objects as bytes, already written
        self.ready: dict[int, list[bytes]] = {}
        self.parts: list[str] = []
        self.write = self.parts.append

    def flush(self) -> None:
        self.stream.write("".join(self.parts))
        self.parts.clear()


def _plan(definitions, names):
    steps = []
    for name in names:
        attrib = definitions.get(name)
        if attrib is None or attrib.code in types.BINARY_DATA:
            return None                      # let ezdxf raise, or write it
        code = attrib.code
        if code in types.POINT_CODES:
            head = tuple(types.TAG_STRING_FORMAT.split("\n")[0] % c + "\n"
                         for c in (code, code + 10, code + 20))
            cast = None
        else:
            head = types.TAG_STRING_FORMAT.split("\n")[0] % code + "\n"
            cast = types.TYPE_TABLE.get(code, str)
        steps.append((name, attrib, head, cast, attrib.optional, attrib.default,
                      attrib.xtype == XType.callback,
                      attrib.xtype == XType.point2d, attrib.dxfversion))
    return definitions, steps


def _export_dxf_attribs(self, tagwriter, attribs) -> None:
    if type(tagwriter) is not TagWriter:
        return _one_by_one(self, tagwriter, attribs)
    names = (attribs,) if isinstance(attribs, str) else tuple(attribs)
    definitions = self.dxfattribs
    key = (id(definitions), names)
    try:
        plan = _plans[key]
    except KeyError:
        plan = _plans[key] = _plan(definitions, names)
    if plan is None:
        return _one_by_one(self, tagwriter, names)
    values = self.__dict__
    force = tagwriter.force_optional
    version = tagwriter.dxfversion
    out = []
    for (name, attrib, head, cast, optional, default, callback, flat,
         since) in plan[1]:
        value = values.get(name)
        if value is None:
            if callback and name not in values:
                value = attrib.get_callback_value(self._entity)
            if value is None:
                if optional or default is None:
                    continue
                value = default
        if optional and not force and default is not None and default == value:
            continue
        if version < since:
            continue
        if cast is None:
            if flat and len(value) > 2:
                try:
                    value = (value.x, value.y)
                except AttributeError:
                    value = value[:2]
            for start, number in zip(head, value):
                out.append(f"{start}{float(number)}\n")
            continue
        if isinstance(value, str):
            assert "\n" not in value, "line break '\\n' not allowed"
            assert "\r" not in value, "line break '\\r' not allowed"
        out.append(f"{head}{cast(value)}\n")
    if out:
        tagwriter._stream.write("".join(out))


def _write_tags(self, tags) -> None:
    write = self._stream.write
    form = types.TAG_STRING_FORMAT
    plain = types.DXFTag
    for tag in tags:
        if type(tag) is plain:
            write(form % (tag._code, tag._value))
        else:
            write(tag.dxfstr())


def _export_entities(self, tagwriter) -> None:
    stream = getattr(tagwriter, "_stream", None)
    if type(stream) is not _Text:
        for entity in iter(self):
            entity.export_dxf(tagwriter)
        return
    ready = stream.ready.pop(id(self), None)
    if ready is not None:
        stream.flush()
        stream.stream.flush()
        for data in ready:
            stream.stream.buffer.write(data)
        return
    for number, entity in enumerate(iter(self), 1):
        entity.export_dxf(tagwriter)
        if number % _FLUSH == 0:
            stream.flush()
    stream.flush()


def _weight(entity) -> int:
    """How much there is to write of an object, roughly in LINEs."""
    kind = entity.DXFTYPE
    if kind == "LWPOLYLINE":
        return 1 + len(entity.lwpoints) // 4
    if kind == "HATCH":
        return 12
    if kind in ("POLYLINE", "INSERT"):
        return 2 + len(entity.vertices if kind == "POLYLINE" else entity.attribs)
    return 1


def _spaces(doc):
    """The entity spaces export_sections goes through."""
    for record in doc.block_records:
        if not (record.is_modelspace or record.is_active_paperspace):
            yield record.entity_space
    yield doc.layouts.modelspace().entity_space
    yield doc.layouts.active_layout().entity_space
    yield doc.objects._entity_space


def _write_in_parallel(doc, tagwriter, stream) -> dict:
    """Every object of ``doc`` as bytes, by entity space; {} if the drawing
    is small or it cannot be done."""
    if not forked.available() or forked.workers() < 2 \
            or getattr(stream, "buffer", None) is None:
        return {}
    spaces = list(_spaces(doc))
    if sum(len(space.entities) for space in spaces) * 3 < MIN_WEIGHT:
        return {}
    weights = [[_weight(e) if e.is_alive else 0 for e in space.entities]
               for space in spaces]
    total = sum(map(sum, weights))
    if total < MIN_WEIGHT:
        return {}
    # runs of consecutive objects, across spaces where these are small
    limit = max(1, total // (forked.workers() * RUNS_PER_WORKER))
    jobs, job, load = [], [], 0
    loads = []
    for index, costs in enumerate(weights):
        start = 0
        for stop, cost in enumerate(costs, 1):
            load += cost
            if load >= limit:
                job.append((index, start, stop))
                jobs.append(job)
                loads.append(load)
                job, load, start = [], 0, stop
        if start < len(costs):
            job.append((index, start, len(costs)))
    if job:
        jobs.append(job)
        loads.append(load)

    def write(number):
        out = []
        for index, start, stop in jobs[number]:
            text = tagwriter._stream = _Text(None)
            for entity in spaces[index].entities[start:stop]:
                if entity.is_alive:
                    entity.export_dxf(tagwriter)
            out.append("".join(text.parts).encode(stream.encoding, stream.errors))
        return out

    parts = forked.run(write, loads, what="save")
    if parts is None:
        return {}
    ready = {id(space): [] for space in spaces}
    for job, written in zip(jobs, parts):
        for (index, _start, _stop), data in zip(job, written):
            ready[id(spaces[index])].append(data)
    return ready


def install() -> None:
    """Make every DXF ezdxf writes go this way (once)."""
    if getattr(DXFNamespace.export_dxf_attribs, "_ingecad_patch", False):
        return
    whole = Drawing.export_sections

    def export_sections(self, tagwriter) -> None:
        if type(tagwriter) is not TagWriter:
            return whole(self, tagwriter)
        stream = tagwriter._stream
        text = tagwriter._stream = _Text(stream)
        try:
            text.ready = _write_in_parallel(self, tagwriter, stream)
            whole(self, tagwriter)
            text.flush()
        finally:
            tagwriter._stream = stream

    _export_dxf_attribs._ingecad_patch = True
    DXFNamespace.export_dxf_attribs = _export_dxf_attribs
    TagWriter.write_tags = _write_tags
    EntitySpace.export_dxf = _export_entities
    Drawing.export_sections = export_sections
