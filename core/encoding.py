# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
r"""The DXF handed to the DWG converter, and the escapes read back from one.

``dxf2dwg`` writes an r2000 DWG, and what it does with the DXF it is given
depends on that file's own version. Measured on real drawings, with the
converters IngeCAD ships:

* A drawing whose DXF version is **pre-R13** loses everything: the DWG comes
  back with zero entities (LibreDWG's pre-R13 writer gap, issue #1386). Four
  R12 files in the test bench did exactly that.
* Handing it an **R2000** DXF instead converts those same four completely.

So the intermediate always goes out as R2000. That is the version the DWG
will have anyway, which is what makes the downgrade free: nothing an r2000
DWG could carry is lost by it.

Accents used to need a second half here — MTEXT pre-escaped to ``\U+xxxx``,
because LibreDWG mangled non-ASCII text on the way in. That was
LibreDWG issue #1393, fixed by PR #1375 and shipped in ``vendor/`` since the
0.14.8580 re-vendorization, so the escaping is gone: the file now carries the
text the user actually typed.

Reading the escapes back stays. AutoCAD itself writes ``\U+xxxx`` for a
character its codepage cannot hold, and ezdxf does not decode it, so without
this the canvas shows the raw code instead of the character.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from functools import partialmethod
from pathlib import Path

from ezdxf.entities import Body

#: The DXF version handed to ``dxf2dwg``. Matches the DWG we write (r2000),
#: which is why the downgrade costs nothing.
INTERMEDIATE_DXF_VERSION = "AC1015"


def escape_non_ascii(text: str) -> str:
    """``Nº 45°`` -> ``N\\U+00BA 45\\U+00B0`` — AutoCAD's own escape.

    Not used when saving any more (see the module docstring); kept as the
    documented inverse of :func:`decode_escapes`, which the tests pin.

    Characters outside ASCII become ``\\U+`` plus four uppercase hex digits.
    Anything already ASCII, MTEXT's own formatting codes included, is left
    exactly as it is: those are ASCII by construction.
    """
    if text.isascii():
        return text
    out = []
    for ch in text:
        if ord(ch) < 128:
            out.append(ch)
        elif ord(ch) > 0xFFFF:
            # Beyond the BMP there is no four-digit escape; a surrogate pair
            # is what AutoCAD writes.
            code = ord(ch) - 0x10000
            out.append(f"\\U+{0xD800 + (code >> 10):04X}"
                       f"\\U+{0xDC00 + (code & 0x3FF):04X}")
        else:
            out.append(f"\\U+{ord(ch):04X}")
    return "".join(out)


#: ``\U+00D1`` and its surrogate-pair form, as AutoCAD writes them.
_ESCAPE_RE = re.compile(r"\\U\+([0-9A-Fa-f]{4})")


def decode_escapes(text: str) -> str:
    """``N\\U+00BA 45`` -> ``Nº 45``, surrogate pairs included.

    The inverse of :func:`escape_non_ascii`. Text without an escape is
    returned unchanged and untouched.
    """
    if "\\U+" not in text:
        return text

    def one(match) -> str:
        return chr(int(match.group(1), 16))

    decoded = _ESCAPE_RE.sub(one, text)
    # A pair of escaped surrogates is one character, not two.
    try:
        return decoded.encode("utf-16", "surrogatepass").decode("utf-16")
    except UnicodeError:
        return decoded


def read_dxf(path: Path):
    """``ezdxf.readfile``, with the characters an R2000 file cannot hold.

    Before R2007 a DXF is in one codepage, and any other character is
    written ``\\U+xxxx`` -- in texts and in the names of layers, layouts and
    blocks alike. ezdxf writes those but does not read them back, so what it
    would show (and compare names by) is the raw code. Later files are UTF-8
    and are read as they are, as is a file with no escape in it.

    The tags are made by the native library when it is there (core.native),
    by ezdxf otherwise, and for anything the library leaves to it.
    """
    import io

    import ezdxf
    from ezdxf.lldxf.validator import is_dxf_file

    from core import native

    path = Path(path)
    data = path.read_bytes()
    if data.startswith(b"AutoCAD Binary DXF") or not is_dxf_file(str(path)):
        return ezdxf.readfile(path)          # or its error
    info = ezdxf.filemanagement.dxf_file_info(path)
    if info.version >= "AC1021" or b"\\U+" not in data:
        doc = native.read_dxf(data, info.encoding)
        if doc is None:
            return ezdxf.readfile(path)
        doc.filename = str(path)
        return doc

    def one(match) -> str:
        code = int(match.group(1), 16)
        # never a control character (a line end would break the tags) nor
        # half of a surrogate pair
        return match.group(0) if code < 0xA0 or 0xD800 <= code < 0xE000 \
            else chr(code)

    with open(path, "rt", encoding=info.encoding,
              errors="surrogateescape") as fh:
        text = _ESCAPE_RE.sub(one, fh.read())
    try:
        doc = native.read_dxf(text.encode("utf-8"), "utf-8")
    except UnicodeEncodeError:               # bytes the codepage does not have
        doc = None
    if doc is None:
        doc = ezdxf.read(io.StringIO(text))
    doc.filename = str(path)
    return doc


def decode_escapes_in_document(doc) -> int:
    """Decode the escapes of every text in a freshly-opened drawing.

    Returns how many entities changed, for the tests. MTEXT was the only one
    for long, and a TEXT with an ohm or a "less than or equal" -- which the
    codepage of an r2000 DWG cannot hold -- came back as its raw code.
    """
    changed = 0
    for entity in _text_carriers(doc):
        found = False
        for owner, name in _text_fields(entity):
            text = getattr(owner, name, None)
            if isinstance(text, str) and "\\U+" in text:
                decoded = decode_escapes(text)
                if decoded != text:
                    setattr(owner, name, decoded)
                    found = True
        changed += found
    return changed


def _text_carriers(doc):
    """Every entity that shows text -- model space, layouts and blocks,
    attributes included."""
    kinds = {"MTEXT", "TEXT", "ATTDEF", "DIMENSION", "MULTILEADER", "MLEADER"}
    for block in doc.blocks:              # the layouts' own blocks too
        for entity in block:
            kind = entity.dxftype()
            if kind in kinds:
                yield entity
            elif kind == "INSERT":
                yield from entity.attribs


def _text_fields(entity):
    """(object, attribute name) of each text ``entity`` holds."""
    kind = entity.dxftype()
    if kind == "MTEXT":
        return [(entity, "text")]
    if kind in ("MULTILEADER", "MLEADER"):
        content = getattr(getattr(entity, "context", None), "mtext", None)
        return [(content, "default_content")] if content is not None else []
    if not entity.dxf.hasattr("text"):
        return []
    fields = [(entity.dxf, "text")]
    embedded = getattr(entity, "_embedded_mtext", None)     # multiline ATTRIB
    if embedded is not None:
        fields.append((embedded, "text"))
    return fields


def repair_invalid_defaults(doc) -> int:
    """Normalize impossible MTEXT values a broken writer left behind.

    Every DWG IngeCAD saved before v0.4.5 carries them: the intermediate DXF
    omitted groups equal to their default (as DXF allows) and LibreDWG stored
    the missing group as ZERO — so multiline text came back with
    ``line_spacing_factor 0.0`` and every line of the paragraph drew on top
    of the first. The valid range is 0.25-4.0 and 0 is not a flow direction
    or a spacing style, so this only ever touches corrupt values.

    Returns how many entities changed, for the tests.
    """
    changed = 0
    for entity in _mtext_entities(doc):
        dirty = False
        d = entity.dxf
        factor = d.get("line_spacing_factor", None)
        if factor is not None and not (0.25 <= factor <= 4.0):
            d.line_spacing_factor = 1.0
            dirty = True
        if d.get("line_spacing_style", None) == 0:
            d.line_spacing_style = 1
            dirty = True
        if d.get("flow_direction", None) == 0:
            d.flow_direction = 1
            dirty = True
        changed += dirty
    return changed


#: Dimension-style variables whose value ezdxf assumes, when the group is
#: absent, to be something other than the DXF default of 0.
_DIMSTYLE_ZERO_DEFAULTS = ("dimadec", "dimaltd", "dimarcsym", "dimatfit",
                           "dimazin", "dimdec", "dimgap", "dimtdec",
                           "dimtmove", "dimtofl", "dimzin")


def repair_dimstyle_defaults(doc) -> int:
    """Write out the zeros LibreDWG left implicit in every DIMSTYLE.

    dwg2dxf omits a dimension-style group whose value is 0 (as DXF allows:
    an absent group is 0), but ezdxf fills some of them with its own
    defaults -- DIMZIN 8 above all, so a style the author set to show
    trailing zeros lost them on the first redraw of each dimension ("0.10"
    became "0.1" after a grip edit in dozens of corpus plans). Measured on
    a real plan against ``dwgread -O JSON``: every absent group was 0 in
    the DWG. Returns how many styles changed, for the tests.
    """
    changed = 0
    for style in doc.dimstyles:
        dirty = False
        for name in _DIMSTYLE_ZERO_DEFAULTS:
            if not style.dxf.hasattr(name):
                style.dxf.set(name, 0)
                dirty = True
        changed += dirty
    return changed


def repair_dimension_rotation(doc) -> int:
    """Give back the rotation that Save as DWG took from rotated dimensions.

    Until the vendored LibreDWG was fixed (tools/libredwg-patches,
    2026-10-28), every vertical or rotated dimension IngeCAD saved as DWG
    lost its rotation: the first re-render measured it horizontally, and a
    vertical "12,4" read "0" (Rafael's eighth review). The *D block still
    draws the dimension as it was, so it tells the rotation: the dimension
    line is the block line through the definition point that is not in line
    with either extension line origin (those are the extension lines).

    Only dimensions of type 0 with no rotation are looked at, and only a
    non-horizontal dimension line changes one. Returns how many changed.
    """
    import math

    changed = 0
    for dim in list(doc.entitydb.values()):
        if not dim.is_alive or dim.dxftype() != "DIMENSION":
            continue
        d = dim.dxf
        if d.get("dimtype", 0) & 7 != 0 or abs(d.get("angle", 0.0) or 0.0) > 1e-9:
            continue
        angle = _drawn_dimension_angle(dim)
        if angle is None or abs(math.sin(math.radians(angle))) < 1e-9:
            continue
        d.angle = angle
        oblique = d.get("oblique_angle", 0.0) or 0.0
        if oblique and abs(math.sin(math.radians(oblique - angle))) < 1e-9:
            d.discard("oblique_angle")     # the rotation, stored in its place
        changed += 1
    return changed


def _drawn_dimension_angle(dim):
    """The direction (degrees, 0 to 180) of the dimension line a linear
    dimension's block draws, or None."""
    import math

    try:
        block = dim.get_geometry_block()
        p = dim.dxf.defpoint
        origins = (dim.dxf.defpoint2, dim.dxf.defpoint3)
    except Exception:                       # noqa: BLE001 - no usable data
        return None
    if block is None:
        return None
    ox = oy = 0.0
    if dim.dxf.hasattr("insert"):           # a moved copy's block offset
        ox, oy = dim.dxf.insert.x, dim.dxf.insert.y
    # tight to the dimension's own size, plus what float64 can tell apart
    # at UTM-sized coordinates (a tolerance from the coordinates alone was
    # 8 units at 8 000 000 N, wider than the dimension)
    span = (math.dist(origins[0], origins[1])
            + math.dist((p.x, p.y), (origins[0].x, origins[0].y)))
    tol = 1e-6 * max(span, 1e-3) + 1e-9 * max(1.0, abs(p.x), abs(p.y))

    def off_line(q, ax, ay, ux, uy) -> float:
        return abs((q.x - ax) * uy - (q.y - ay) * ux)

    for line in block:
        if line.dxftype() != "LINE":
            continue
        a, b = line.dxf.start, line.dxf.end
        ax, ay = a.x + ox, a.y + oy
        ux, uy = b.x - a.x, b.y - a.y
        length = math.hypot(ux, uy)
        if length < tol:
            continue
        ux, uy = ux / length, uy / length
        if off_line(p, ax, ay, ux, uy) > tol:
            continue
        if any(off_line(q, ax, ay, ux, uy) <= tol for q in origins):
            continue                        # an extension line
        return math.degrees(math.atan2(uy, ux)) % 180.0
    return None


def _mtext_entities(doc):
    """Every MTEXT in the document — model space, layouts and blocks."""
    for layout in doc.layouts:
        for entity in layout:
            if entity.dxftype() == "MTEXT":
                yield entity
    for block in doc.blocks:
        for entity in block:
            if entity.dxftype() == "MTEXT":
                yield entity


# -- FIELD objects, R2007+ -> R2000 ---------------------------------------------
# ezdxf does not know FIELD and keeps its tags verbatim, so a drawing read
# from an R2007+ DWG carries the R2007+ layout of every FIELD into the R2000
# intermediate. There each value is ``90 type, payload``; R2007+ adds ``93``
# format flags before it and ``94``/``300``/``302`` after, and drops the
# payload when flag 1 is set. LibreDWG, reading an R2000 DXF, took the
# leading 93 for the child count and aborted the WHOLE save ("No class for
# FIELD"): 34 of the first 266 corpus drawings. The R2000 form below is what
# LibreDWG writes and reads for R2000 (the field's own value first, then the
# children), with the value groups of ODA's R2000 output.

#: Payload of a value by data type, for when R2007+ left it out.
_FIELD_DEFAULT_PAYLOAD = {
    0: ((91, 0),), 1: ((91, 0),), 2: ((140, 0.0),), 4: ((1, ""),),
    8: ((92, 0),), 16: ((11, 0.0), (21, 0.0)),
    32: ((11, 0.0), (21, 0.0), (31, 0.0)), 64: ((330, "0"),),
}
_FIELD_PAYLOAD_CODES = frozenset({91, 140, 1, 92, 310, 11, 21, 31, 330})
_FIELD_R2007_ONLY = frozenset({94, 300, 302, 304})


def _r2000_field_value(tags, i):
    """Read one value starting at ``tags[i]``; return (R2000 tags, next i)."""
    from ezdxf.lldxf.types import DXFTag

    if i < len(tags) and tags[i].code == 93:
        i += 1                                   # format flags: R2007+ only
    if i >= len(tags) or tags[i].code != 90:
        return None, i
    data_type = int(tags[i].value)
    out = [tags[i]]
    i += 1
    payload = []
    while i < len(tags) and tags[i].code in _FIELD_PAYLOAD_CODES:
        payload.append(tags[i])
        i += 1
    if not payload:
        payload = [DXFTag(code, value) for code, value in
                   _FIELD_DEFAULT_PAYLOAD.get(data_type, ((91, 0),))]
        if data_type not in _FIELD_DEFAULT_PAYLOAD:
            out = [DXFTag(90, 0)]                # no R2000 spelling: unknown
    out += payload
    while i < len(tags) and tags[i].code in _FIELD_R2007_ONLY:
        i += 1
    return out, i


def _r2000_field_tags(tags):
    """The AcDbField subclass of an R2007+ FIELD, in its R2000 layout, or
    None when it does not look like one (left alone, then)."""
    from ezdxf.lldxf.types import DXFTag

    codes = [t.code for t in tags]
    try:
        start = codes.index(300, codes.index(96)) + 1   # evaluation error msg
    except ValueError:
        return None
    out = list(tags[:start])
    # The field's own value stands first (as R2000 has it) or, as R2007+
    # files have it, after the children under the key ACFD_FIELD_VALUE.
    after = tags[start + 1].code if start + 1 < len(tags) else 0
    own_last = tags[start].code == 93 and after in (6, 7)
    own, i = None, start
    if not own_last:
        own, i = _r2000_field_value(tags, start)
        if own is None:
            return None
    if i >= len(tags) or tags[i].code != 93:
        return None
    count = int(tags[i].value)
    children = [tags[i]]
    i += 1
    for _ in range(count):
        if i >= len(tags) or tags[i].code != 6:
            return None
        children.append(tags[i])
        child, i = _r2000_field_value(tags, i + 1)
        if child is None:
            return None
        children += child
    if own_last:
        if i >= len(tags) or tags[i].code != 7:
            return None
        own, i = _r2000_field_value(tags, i + 1)
        if own is None:
            return None
    out += own + children
    out += [t for t in tags[i:] if t.code in (301, 9, 98)] or \
        [DXFTag(301, ""), DXFTag(98, 0)]
    return out


def _downgrade_fields(doc) -> list:
    """Rewrite every FIELD to R2000 in place; return what undoes it."""
    if doc.dxfversion < "AC1021":
        return []
    undo = []
    for obj in doc.objects:
        if obj.dxftype() != "FIELD" or not hasattr(obj, "xtags"):
            continue
        for sub in obj.xtags.subclasses:
            if sub and sub[0].value == "AcDbField":
                new = _r2000_field_tags(sub)
                if new is not None:
                    undo.append((sub, list(sub)))
                    sub[:] = new
    return undo


# -- class versions an R2000 file states apart from the object ------------------
#: Object type -> (APPID, XDATA) an R2000 drawing carries on each object of
#: that type. Later formats keep the version inside the object, or do not
#: need one, so a drawing that comes from them has no such XDATA; written
#: to R2000 without it, the classic CAD reads the object by another layout,
#: finds it "improperly read" (its error 67) and offers to recover the
#: whole drawing, discarding these objects -- and the layer groups with them.
_R2000_CLASS_VERSION = {
    "VISUALSTYLE": ("ACAD", [(1000, "AcDbSavedByObjectVersion"), (1070, 0)]),
    "MLEADERSTYLE": ("ACAD_MLEADERVER", [(1070, 2)]),
    # (a leader without it is worse: the classic CAD never finishes opening)
    "MULTILEADER": ("ACAD_MLEADERVER", [(1070, 2)]),
    "MLEADER": ("ACAD_MLEADERVER", [(1070, 2)]),
}


def _state_class_versions(doc) -> tuple[list, list]:
    """Give every object of :data:`_R2000_CLASS_VERSION` the XDATA that
    states its version, where it has none. Returns ``(objects, appids)`` to
    hand to :func:`_withdraw_class_versions`."""
    marked, registered = [], []
    for entity in list(doc.entitydb.values()):
        if not entity.is_alive:
            continue
        spec = _R2000_CLASS_VERSION.get(entity.dxftype())
        if spec is None:
            continue
        appid, tags = spec
        if entity.has_xdata(appid):
            continue
        if appid not in doc.appids:
            doc.appids.new(appid)
            registered.append(appid)
        entity.set_xdata(appid, tags)
        marked.append((entity, appid))
    return marked, registered


def _declare_leaders(doc) -> list:
    """A multileader drawn in a drawing that never had one. The type is not
    one of the fixed ones: a DWG names it in its CLASSES or loses the object,
    and ezdxf does not know to declare it."""
    from ezdxf.entities.dxfclass import DXFClass

    key = ("MULTILEADER", "AcDbMLeader")
    kinds = doc.entitydb.dxf_types_in_use()
    if key in doc.classes.classes or not kinds & {"MULTILEADER", "MLEADER"}:
        return []
    cls = DXFClass.new(doc=doc)
    cls.update_dxf_attribs({
        "name": key[0], "cpp_class_name": key[1],
        "app_name": "ACDB_MLEADER_CLASS", "flags": 1025,
        "was_a_proxy": 0, "is_an_entity": 1})
    doc.classes.register(cls)
    return [(doc.classes.classes.pop, key, None)]


def _write_whole_mleader(self, tagwriter, _export=None) -> None:
    """A multileader with its last fields. ezdxf leaves them out below R2007,
    but an R2000 DWG has them, and a scale that is not there becomes 0."""
    _export(self, tagwriter)
    if tagwriter.dxfversion >= "AC1021":
        return
    d = self.dxf
    self.export_arrow_heads(tagwriter)
    self.export_block_attribs(tagwriter)
    tagwriter.write_tag2(294, d.is_text_direction_negative)
    tagwriter.write_tag2(178, d.text_IPE_align)
    tagwriter.write_tag2(179, d.text_attachment_point)
    tagwriter.write_tag2(45, d.scale)


def _withdraw_class_versions(doc, marked: list, registered: list) -> None:
    for entity, appid in marked:
        entity.discard_xdata(appid)
    for appid in registered:
        doc.appids.remove(appid)


# -- what an R2000 file cannot carry ------------------------------------------
#: Parametric constraints (2010 and later) reach the model with most of
#: their content missing: LibreDWG knows only the start of these objects.
#: Written back, one such stump makes the classic CAD refuse the WHOLE
#: drawing. An R2000 has no constraints anyway, so they stay out of the file.
_LEFT_OUT_OF_R2000 = "ACDBASSOC"


def _left_by_lost_solids(doc, space) -> set[str]:
    """Handles of what hangs from a solid that cannot be written.

    A solid of 2013 or later arrives without its shape and ezdxf skips it. Its
    history (ACSH_HISTORY_CLASS, the graph and the steps under it) would stay
    in the file owned by nothing, and the classic CAD refuses the drawing."""
    lost = set()
    for obj in space:
        owner = obj.is_alive and doc.entitydb.get(obj.dxf.get("owner"))
        if isinstance(owner, Body) and not owner.sat:
            lost.add(obj.dxf.handle)
    found = bool(lost)
    while found:
        below = {obj.dxf.handle for obj in space
                 if obj.is_alive and obj.dxf.get("owner") in lost}
        found = not below <= lost
        lost |= below
    return lost


def _leave_out_constraints(doc) -> list:
    """Take the constraint objects, the history of the solids that are lost
    and what points at either out of what is written; return the calls that
    put everything back."""
    space = doc.objects._entity_space
    gone = {obj.dxf.handle for obj in space
            if obj.is_alive and obj.dxftype().startswith(_LEFT_OUT_OF_R2000)}
    gone |= _left_by_lost_solids(doc, space)
    if not gone:
        return []
    dictionaries = [obj for obj in space
                    if obj.is_alive and obj.dxftype() == "DICTIONARY"]
    inner = {obj.dxf.handle for obj in dictionaries}

    def handle_of(value):
        if isinstance(value, str):
            return value
        return value.dxf.get("handle") if value.is_alive else None

    # a dictionary that held nothing but constraints goes with them, and so
    # does the one that held only that dictionary
    keep, found = {}, True
    while found:
        found = False
        for dictionary in dictionaries:
            handle = dictionary.dxf.handle
            if handle in gone:
                continue
            data = keep.get(handle, dictionary._data)
            left = {k: v for k, v in data.items() if handle_of(v) not in gone}
            if len(left) == len(data):
                continue
            found = True
            keep[handle] = left
            # (an entity's own dictionary stays: the entity names it)
            if (not left and set(dictionary._data) == {"ACAD_ASSOCNETWORK"}
                    and dictionary.dxf.owner in inner):
                gone.add(handle)
    undo = []
    for dictionary in dictionaries:
        if dictionary.dxf.handle in keep:
            undo.append((setattr, dictionary, "_data", dictionary._data))
            dictionary._data = keep[dictionary.dxf.handle]
    undo.append((setattr, space, "entities", space.entities))
    space.entities = [o for o in space.entities
                      if not o.is_alive or o.dxf.handle not in gone]
    for entity in doc.entitydb.values():
        reactors = entity.reactors if entity.is_alive else None
        if reactors is not None and not gone.isdisjoint(reactors.reactors):
            undo.append((setattr, reactors, "reactors", reactors.reactors))
            reactors.reactors = type(reactors.reactors)(
                h for h in reactors.reactors if h not in gone)
    return undo


def _give_layers_a_colour(doc) -> list:
    """An R2000 layer has a colour of the palette and nothing else. One with a
    true colour comes with 256, "by layer", which no layer can be."""
    from core.plotstyles import nearest_aci

    undo = []
    for layer in doc.layers:
        colour = layer.dxf.get("color", 7)
        if 0 < abs(colour) < 256 or not layer.dxf.hasattr("true_color"):
            continue
        # (set() would correct 256 to 7: what came is what goes back)
        undo.append((layer.dxf.unprotected_set, "color", colour))
        layer.dxf.set("color", nearest_aci(layer.rgb) * (-1 if colour < 0 else 1))
    return undo


@contextmanager
def _as_r2000(doc):
    """The drawing as R2000 while it is written, then exactly as it was."""
    old_version = doc.dxfversion
    fields = _downgrade_fields(doc)
    marked, registered = _state_class_versions(doc)
    changed = (_give_layers_a_colour(doc) + _leave_out_constraints(doc)
               + _declare_leaders(doc))
    try:
        doc.dxfversion = INTERMEDIATE_DXF_VERSION
        yield
    finally:
        doc.dxfversion = old_version
        for call, *arguments in changed:
            call(*arguments)
        for sub, original in fields:
            sub[:] = original
        _withdraw_class_versions(doc, marked, registered)


def write_dxf_2000(doc, dxf_path: Path) -> None:
    """Write a DXF R2000 (AC1015) whatever the drawing's own version is
    (#147). What R2000 has no group for -- true colours, transparency,
    objects of later formats -- is simplified in the file only."""
    with _as_r2000(doc):
        doc.saveas(dxf_path)


def write_dwg_intermediate(doc, dxf_path: Path) -> None:
    """Write the DXF that ``dxf2dwg`` will convert.

    Every optional group is written EXPLICITLY, defaults included. DXF says
    "absent means default", and ezdxf therefore omits a group whose value
    equals its default — but LibreDWG's DXF importer stores a missing group
    as ZERO instead of applying the default. Marco caught the visible case:
    an MTEXT with the default line spacing came back from Save as DWG with
    ``line_spacing_factor 1.0 -> 0.0`` (plus flow_direction and spacing
    style 1 -> 0), which stacks every line of the paragraph on top of the
    first one. Writing the groups out closes the whole family, not just
    MTEXT — the same pattern was LibreDWG's MINSERT bug (upstream #1385).

    The document is restored to exactly its previous state afterwards: the
    caller's drawing must not notice that this happened.
    """
    from ezdxf.entities.mleader import MultiLeader
    from ezdxf.lldxf.tagwriter import TagWriter

    # force_optional only writes optional groups whose VALUE exists; an
    # MTEXT drawn in IngeCAD never had them set, so materialize the three
    # spacing defaults first (and restore after: the caller's drawing must
    # not notice). The synthetic round-trip test caught this hole.
    materialized = []
    for entity in _mtext_entities(doc):
        d = entity.dxf
        for name, default in (("line_spacing_factor", 1.0),
                              ("line_spacing_style", 1),
                              ("flow_direction", 1)):
            if not d.hasattr(name):
                d.set(name, default)
                materialized.append((d, name))

    original_init = TagWriter.__init__

    def forced_init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        # Instance attribute, set in __init__ — a class attribute would be
        # shadowed, which is why this wraps the constructor.
        self.force_optional = True

    export = MultiLeader.export_entity
    try:
        with _as_r2000(doc):
            TagWriter.__init__ = forced_init
            MultiLeader.export_entity = partialmethod(
                _write_whole_mleader, _export=export)
            doc.saveas(dxf_path)
    finally:
        MultiLeader.export_entity = export
        TagWriter.__init__ = original_init
        for namespace, name in materialized:
            namespace.discard(name)
