# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""A drawing to IngeTrazo, the 3D sibling, and back (docs/ai.md, "To
IngeTrazo and back").

The bridge between the two is DXF, with a JSON **manifest** beside it
saying what DXF cannot: which point of the drawing the file's origin is,
the unit it was really drawn in, and the true names of the layers.

* **Origin.** IngeTrazo keeps positions in single precision, which at a
  UTM northing of 8 200 000 m only tells half metres apart. So the file is
  moved near the origin here, in double precision, by whole metres, and
  the manifest keeps the shift. (Left to itself IngeTrazo recentres a far
  drawing too, but the offset is only shown for a moment.)
* **Unit.** Coordinates are not scaled. The header declares the unit and
  the manifest says what to pass to IngeTrazo's ``import_file``, whose own
  guess can overrule the header.
* **Layers** keep their names going out. IngeTrazo's DXF of a view comes
  back with them in capitals, spaces as ``_`` and accents as ``?``: the
  manifest puts the names back.

The drawing itself is never touched by an export; an import is one
Command.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from core.commands import Command

FORMAT = "ingecad-ingetrazo-handoff"
VERSION = 1
#: the units IngeTrazo's import_file takes, by $INSUNITS
INGETRAZO_UNITS = {1: "in", 2: "ft", 4: "mm", 5: "cm", 6: "m"}
_CODES = {name: code for code, name in INGETRAZO_UNITS.items()}
#: farther than this from the origin (metres), the file is moved
SHIFT_BEYOND_M = 1000.0
#: kinds without an extent of their own
_ENDLESS = ("XLINE", "RAY")


class HandoffError(ValueError):
    """Said to whoever asked for the handoff."""


def manifest_path(dxf: Path | str) -> Path:
    """``plan.dxf`` -> ``plan.handoff.json``, beside it."""
    return Path(dxf).with_suffix(".handoff.json")


def metres_per_unit(code: int) -> float:
    from core.units import MM_PER_INSUNIT

    return MM_PER_INSUNIT[code] / 1000.0


def ingetrazo_layer(name: str) -> str:
    """The name IngeTrazo's DXF export gives a layer."""
    out = name.strip().upper().replace(" ", "_")
    return out.encode("ascii", "replace").decode("ascii")


def _unit_code(doc, unit: Optional[str]) -> int:
    from core.units import insunits

    if unit is not None:
        if unit not in _CODES:
            raise HandoffError("the unit is one of " + ", ".join(_CODES))
        return _CODES[unit]
    code = insunits(doc)
    if code not in INGETRAZO_UNITS:
        raise HandoffError(
            "the drawing does not say a unit IngeTrazo takes (its unit code "
            f"is {code}): say which one it is drawn in: " + ", ".join(_CODES))
    return code


def _extents(entities):
    from ezdxf import bbox

    box = bbox.extents([e for e in entities if e.dxftype() not in _ENDLESS],
                       fast=True)
    if not box.has_data:
        return None
    return ((box.extmin.x, box.extmin.y), (box.extmax.x, box.extmax.y))


def _hidden_layers(doc) -> set[str]:
    return {layer.dxf.name.casefold() for layer in doc.layers
            if layer.is_off() or layer.is_frozen()}


def _own_copy(doc):
    """The drawing read back from its own text: handles, blocks and styles
    are the same, and nothing done to it reaches the original."""
    import ezdxf

    stream = io.StringIO()
    doc.write(stream)
    stream.seek(0)
    return ezdxf.read(stream)


def export_for_ingetrazo(document, path: Path | str, handles=None,
                         unit: Optional[str] = None,
                         include_hidden: bool = False) -> dict:
    """Write ``path`` (.dxf) and its manifest; returns the manifest.

    What goes is the model space: all of it, or ``handles``; what is on a
    layer off or frozen stays unless ``include_hidden``.
    """
    from ezdxf.math import Matrix44

    from core import georef, xrefs
    from core.actions import can_transform, transform_entity
    from core.version import __version__

    path = Path(path)
    doc = document.doc
    code = _unit_code(doc, unit)
    mpu = metres_per_unit(code)
    copy = _own_copy(doc)
    msp = copy.modelspace()
    hidden = set() if include_hidden else _hidden_layers(copy)
    wanted = None if handles is None else {str(h).upper() for h in handles}
    left_out: dict[str, int] = {}
    keep = []

    def leave(entity, why: str) -> None:
        left_out[why] = left_out.get(why, 0) + 1
        msp.delete_entity(entity)

    for entity in list(msp):
        if wanted is not None and entity.dxf.handle not in wanted:
            msp.delete_entity(entity)
        elif entity.dxf.get("layer", "0").casefold() in hidden:
            leave(entity, "on a layer off or frozen")
        elif xrefs.is_xref_insert(entity):
            leave(entity, "external reference")
        elif entity.dxftype() == "VIEWPORT" \
                or not can_transform(entity, Matrix44()):
            leave(entity, entity.dxftype())
        else:
            keep.append(entity)
    if not keep:
        raise HandoffError("nothing to export")
    extents = _extents(keep)
    origin = (0.0, 0.0)
    if extents is not None:
        far = max(abs(c) for corner in extents for c in corner) * mpu
        if far > SHIFT_BEYOND_M:
            origin = tuple(math.floor(c * mpu) / mpu for c in extents[0])
            if code == 4:                    # whole metres are exact in mm
                origin = tuple(float(round(c)) for c in origin)
    matrix = Matrix44.translate(-origin[0], -origin[1], 0.0)
    for entity in keep:
        try:
            transform_entity(entity, matrix)
        except Exception:                    # noqa: BLE001 -- it stays behind
            leave(entity, entity.dxftype())
    kept = [e for e in keep if e.is_alive]
    if not kept:
        raise HandoffError("nothing to export")
    # the sheets look at the model where it was: they mean nothing here
    for layout in copy.layouts:
        if layout.name != "Model":
            for entity in list(layout):
                layout.delete_entity(entity)
    copy.header["$INSUNITS"] = code
    copy.header["$TILEMODE"] = 1
    copy.saveas(path)

    layers: dict[str, dict] = {}
    for entity in kept:
        name = entity.dxf.get("layer", "0")
        entry = layers.get(name)
        if entry is None:
            table = doc.layers.get(name) if name in doc.layers else None
            entry = layers[name] = {
                "name": name, "ingetrazo_name": ingetrazo_layer(name),
                "color": abs(table.color) if table is not None else 7,
                "linetype": (table.dxf.get("linetype", "Continuous")
                             if table is not None else "Continuous"),
                "entities": 0}
        entry["entities"] += 1
    geo = georef.read_georef(doc)
    manifest = {
        "format": FORMAT, "version": VERSION,
        "generator": f"IngeCAD {__version__}",
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dxf": {"file": path.name,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest()},
        "source": {"name": document.name,
                   "guid": str(doc.header.get("$FINGERPRINTGUID", "")),
                   "revision": document.revision},
        "unit": {"name": INGETRAZO_UNITS[code], "insunits": code,
                 "metres_per_unit": mpu},
        "origin": {"drawing_units": list(origin),
                   "metres": [origin[0] * mpu, origin[1] * mpu]},
        "georeference": geo.label() if geo is not None else None,
        "extents": [list(c) for c in extents] if extents else None,
        "entities": len(kept),
        "layers": list(layers.values()),
        "left_out": left_out,
        "import_in_ingetrazo": {
            "tool": "import_file",
            "arguments": {"path": str(path.resolve()),
                          "unit": INGETRAZO_UNITS[code]}},
        "return_from_ingetrazo": (
            "set_camera with view top and projection parallel, and note the "
            "target it answers; export_file to a .dxf; then IngeCAD's "
            "import_from_ingetrazo with that file, this manifest and "
            "view_center = the target's x and y (metres): the lines of a "
            "view are written from the camera's axis."),
    }
    manifest_path(path).write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    return manifest


def read_manifest(path: Path | str) -> dict:
    """A manifest as written above, or a HandoffError saying what is wrong.
    It is a file from disk: only its known numbers and names are used."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise HandoffError(f"cannot read the manifest {path}: {exc}") from None
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise HandoffError(f"{path} is not a handoff manifest")
    if data.get("version") != VERSION:
        raise HandoffError(f"the manifest is version {data.get('version')}; "
                           f"this IngeCAD reads version {VERSION}")
    try:
        mpu = float(data["unit"]["metres_per_unit"])
        code = int(data["unit"]["insunits"])
        ox, oy = (float(c) for c in data["origin"]["drawing_units"])
        names = [(str(entry["name"]), str(entry["ingetrazo_name"]))
                 for entry in data["layers"]]
        source = dict(data["source"])
    except (KeyError, TypeError, ValueError):
        raise HandoffError(f"{path} is incomplete") from None
    if not all(math.isfinite(v) for v in (mpu, ox, oy)) or mpu <= 0:
        raise HandoffError(f"{path} has numbers that cannot be")
    return {"metres_per_unit": mpu, "insunits": code, "origin": (ox, oy),
            "layers": names, "source": source}


def same_drawing(document, manifest: dict) -> bool:
    """Is this the drawing the manifest was written from?"""
    guid = manifest["source"].get("guid")
    own = str(document.doc.header.get("$FINGERPRINTGUID", ""))
    if guid and own and guid == own:
        return True
    return manifest["source"].get("name") == document.name


def layer_names_back(manifest: dict) -> tuple[dict[str, str], list[str]]:
    """(IngeTrazo's name -> ours, names two of our layers share there)."""
    back: dict[str, str] = {}
    twice = set()
    for ours, theirs in manifest["layers"]:
        if back.setdefault(theirs, ours) != ours:
            twice.add(theirs)
    for name in twice:
        del back[name]
    return back, sorted(twice)


#: what IngeTrazo adds to a layer's name for its outlines and cuts
_SUFFIXES = ("-PERFIL", "-CORTE")


def _our_layer(theirs: str, back: dict[str, str]) -> Optional[str]:
    if theirs in back:
        return back[theirs]
    for suffix in _SUFFIXES:
        base = theirs[:-len(suffix)]
        if theirs.endswith(suffix) and base in back:
            return back[base] + suffix
    return None


class ImportEntitiesCommand(Command):
    """Another drawing's model space into the current space, through
    ``matrix``, with the layers, styles and blocks it needs (the drawing's
    own win). One undo step takes back the objects, and the layers and
    blocks that came with them."""

    name = "IMPORT"
    needs_regen = True
    touches_blocks = True

    def __init__(self, source_doc, matrix=None) -> None:
        self.source_doc = source_doc
        self.matrix = matrix
        self.added: list = []
        #: kinds that cannot be moved, and stayed out
        self.left_out: dict[str, int] = {}
        self._layers: list[str] = []
        self._blocks: list[str] = []

    def do(self, document) -> None:
        from ezdxf import xref

        from core.actions import can_transform, transform_entity

        doc = document.doc
        space = self.space(document)
        before = {e.dxf.handle for e in space}
        layers = {layer.dxf.name for layer in doc.layers}
        blocks = {block.name for block in doc.blocks}
        loader = xref.Loader(self.source_doc, doc,
                             conflict_policy=xref.ConflictPolicy.KEEP)
        loader.load_modelspace(target_layout=space)
        loader.execute()
        self.added, self.left_out = [], {}
        for entity in list(space):
            if entity.dxf.handle in before:
                continue
            if self.matrix is not None:
                try:
                    if not can_transform(entity, self.matrix):
                        raise NotImplementedError
                    transform_entity(entity, self.matrix)
                except Exception:            # noqa: BLE001 -- left out, counted
                    kind = entity.dxftype()
                    self.left_out[kind] = self.left_out.get(kind, 0) + 1
                    space.delete_entity(entity)
                    continue
            self.added.append(entity)
        self._layers = [layer.dxf.name for layer in doc.layers
                        if layer.dxf.name not in layers]
        self._blocks = [block.name for block in doc.blocks
                        if block.name not in blocks]
        document.dirty = True

    def undo(self, document) -> None:
        from core.actions import delete_with_dim_blocks

        doc = document.doc
        self.removed_handles = [e.dxf.handle for e in self.added if e.is_alive]
        delete_with_dim_blocks(document, self.space(document),
                               [e for e in self.added if e.is_alive])
        self.added = []
        for name in self._blocks:
            if name in doc.blocks:
                doc.blocks.delete_block(name, safe=False)
        for name in self._layers:
            if name in doc.layers:
                doc.layers.remove(name)
        self._blocks, self._layers = [], []
        document.dirty = True


def import_command(document, path: Path | str, manifest: dict,
                   view_center=(0.0, 0.0)):
    """(Command, report) that brings an IngeTrazo DXF back where it belongs.

    ``view_center`` is what the view was centred on, in metres of the 3D
    model: IngeTrazo writes a view's lines from there.
    """
    from ezdxf.math import Matrix44

    from core import xrefs
    from core.units import insunits

    if not same_drawing(document, manifest):
        raise HandoffError(
            f"the manifest is of {manifest['source'].get('name')!r}, not of "
            f"{document.name!r}: open that drawing first")
    code = insunits(document.doc)
    if code and code != manifest["insunits"] and code in INGETRAZO_UNITS:
        raise HandoffError(
            "the drawing's unit changed since it was exported (unit code "
            f"{manifest['insunits']} then, {code} now): export it again")
    try:
        source = xrefs.read_drawing(Path(path)).doc
    except Exception as exc:                 # noqa: BLE001 -- said, not raised raw
        raise HandoffError(f"cannot read {path}: {exc}") from None
    back, ambiguous = layer_names_back(manifest)
    renamed = {}
    for entity in source.modelspace():
        theirs = entity.dxf.get("layer", "0")
        ours = _our_layer(theirs, back)
        if ours is not None and ours != theirs:
            if ours not in source.layers:
                layer = source.layers.add(ours)
                if theirs in source.layers:
                    layer.dxf.color = source.layers.get(theirs).dxf.color
            entity.dxf.layer = ours
            renamed[theirs] = ours
    for theirs in renamed:
        if theirs in source.layers:
            source.layers.remove(theirs)
    # IngeTrazo writes metres and, having no header, says nothing
    factor = 1.0 / manifest["metres_per_unit"]
    ox, oy = manifest["origin"]
    matrix = Matrix44.scale(factor) @ Matrix44.translate(
        ox + float(view_center[0]) * factor,
        oy + float(view_center[1]) * factor, 0.0)
    return ImportEntitiesCommand(source, matrix), {
        "layers_renamed": renamed, "layers_ambiguous": ambiguous}
