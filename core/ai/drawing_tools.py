# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The catalogue beyond lines and layers: blocks, hatches, paragraphs,
sheets and their viewports, the selection, external references, files and
the handoff to IngeTrazo. Registered into core.ai.tools, under its rules.

Where a tool means the same as one of IngeTrazo's, it has its name:
document_info, get_object_info, set_layer_visibility, select, screenshot,
save_document, import_file, export_file.
"""
from __future__ import annotations

from pathlib import Path

from core.ai import documents
from core.ai.tools import (COLOR, HANDLES, POINT, QUERY_LIMIT, TOOLS,
                           ToolError, _absolute, _bbox, _entities, _execute,
                           _overwrite_question, _pt, _r, _space, _tool, _xy,
                           describe, get_drawing_info)

NAMES = {"type": "array", "items": {"type": "string"}, "minItems": 1}
POSITIVE = {"type": "number", "exclusiveMinimum": 0}


def _any_entity(host, handle):
    entity = host.document.doc.entitydb.get(str(handle).upper())
    if entity is None or not entity.is_alive:
        raise ToolError(f"no such entity: {handle}")
    return entity


# -- the document ------------------------------------------------------------------

@_tool("document_info",
       "The drawing: document_id, file, unsaved changes, units, current "
       "layer, space and layout, counts, extents, georeference, revision.")
def document_info(host):
    from core import georef, layouts
    from core.handoff import INGETRAZO_UNITS

    document = host.document
    info = get_drawing_info(host)
    geo = georef.read_georef(document.doc)
    info.update(
        document_id=documents.document_id(host), path=info["file"],
        modified=info["unsaved_changes"],
        unit=INGETRAZO_UNITS.get(info["units"]),
        layout=host._active_layout,
        layouts=layouts.layout_names(document),
        layer_count=len(document.doc.layers),
        georeference=geo.label() if geo is not None else None,
        selected=len(host.tools.selection))
    return info


@_tool("get_object_info",
       "One object by handle, wherever it is: geometry, layer, space, "
       "bounding box, linetype, and a block reference's attribute values.",
       {"id": {"type": "string", "description": "The handle"}}, ["id"])
def get_object_info(host, id):               # noqa: A002 -- the sibling's word
    entity = _any_entity(host, id)
    out = describe(entity)
    box = _bbox(entity)
    if box is not None:
        out["box"] = [_pt(box.extmin), _pt(box.extmax)]
    out["linetype"] = entity.dxf.get("linetype", "BYLAYER")
    if entity.dxftype() == "INSERT":
        out["attributes"] = {a.dxf.tag: a.dxf.text for a in entity.attribs}
    layout = entity.get_layout() if hasattr(entity, "get_layout") else None
    out["space"] = getattr(layout, "name", None)
    return out


@_tool("set_layer_visibility", "Turn layers on or off.",
       {"layers": NAMES, "visible": {"type": "boolean"}},
       ["layers", "visible"], mutates=True)
def set_layer_visibility(host, layers, visible):
    from core import layers as layer_ops

    table = host.document.doc.layers
    missing = [n for n in layers if n not in table]
    if missing:
        raise ToolError("no such layer: " + ", ".join(missing))
    for name in layers:
        host.history.execute(layer_ops.LayerPropertyCommand(
            name, "on", bool(visible)))
    _after_layers(host)
    return {"layers": list(layers), "visible": bool(visible)}


def _after_layers(host) -> None:
    panel = getattr(host, "_layers_panel", None)
    if panel is not None:
        panel.refresh()
    host._refresh_props_toolbar()
    host.regen_in_memory()


# -- the selection -----------------------------------------------------------------

@_tool("get_selection", "What the user has selected, with its geometry.",
       {"limit": {"type": "integer", "minimum": 1, "maximum": QUERY_LIMIT}})
def get_selection(host, limit=100):
    entities = host.tools.selected_entities()
    limit = max(1, min(int(limit), QUERY_LIMIT))
    return {"count": len(entities),
            "entities": [describe(e) for e in entities[:limit]]}


@_tool("select",
       "Select objects by handle, so the user sees them with their grips, "
       "or clear the selection. What is on a locked layer stays out.",
       {"handles": HANDLES, "clear": {"type": "boolean"},
        "mode": {"type": "string",
                 "enum": ["replace", "add", "remove", "toggle"]}})
def select(host, handles=None, clear=False, mode="replace"):
    documents.refuse_if_busy(host)
    tools = host.tools
    if clear:
        tools.clear_selection()
        return {"selected": []}
    if not handles:
        raise ToolError("give handles, or clear=true")
    if mode not in ("replace", "add", "remove", "toggle"):
        raise ToolError("mode is replace, add, remove or toggle")
    space = _space(host)
    wanted = set()
    for handle in handles:
        entity = _any_entity(host, handle)
        if entity.dxf.get("owner") != space.layout_key:
            raise ToolError(f"not in the current space: {handle}")
        wanted.add(entity.dxf.handle)
    now = set(tools.selection)
    chosen = {"replace": wanted, "add": now | wanted, "remove": now - wanted,
              "toggle": now ^ wanted}[mode]
    db = host.document.doc.entitydb
    tools.select_entities([db[h] for h in chosen if db.get(h) is not None])
    return {"selected": sorted(tools.selection)}


# -- blocks ------------------------------------------------------------------------

@_tool("list_blocks",
       "The block definitions: name, how many references and objects, "
       "attribute tags, and whether it is an external reference.")
def list_blocks(host):
    from core import attributes, xrefs

    doc = host.document.doc
    counts = xrefs._insert_counts(doc)
    blocks = []
    for block in doc.blocks:
        if block.name.startswith("*"):
            continue
        blocks.append({"name": block.name,
                       "references": counts.get(block.name, 0),
                       "objects": len(block),
                       "base": _pt(block.block.dxf.base_point),
                       "attributes": [a.dxf.tag for a in
                                      attributes.attdefs_of(doc, block.name)],
                       "xref": xrefs.is_xref_block(block)})
    return {"blocks": blocks}


@_tool("get_block", "What a block definition is made of.",
       {"name": {"type": "string"},
        "limit": {"type": "integer", "minimum": 1, "maximum": QUERY_LIMIT}},
       ["name"])
def get_block(host, name, limit=100):
    doc = host.document.doc
    if name not in doc.blocks:
        raise ToolError(f"no block {name!r} (list_blocks)")
    block = doc.blocks.get(name)
    limit = max(1, min(int(limit), QUERY_LIMIT))
    entities = list(block)
    return {"name": block.name, "base": _pt(block.block.dxf.base_point),
            "entities": [describe(e) for e in entities[:limit]],
            "truncated": len(entities) > limit}


@_tool("insert_block",
       "Place a block that the drawing has, on the current layer. "
       "`attributes` gives values by tag; the rest keep their default. "
       "(A block from a file: import_file.)",
       {"name": {"type": "string"}, "insert": POINT, "scale": POSITIVE,
        "yscale": POSITIVE, "rotation": {"type": "number"},
        "attributes": {"type": "object",
                       "additionalProperties": {"type": "string"}}},
       ["name", "insert"], mutates=True)
def insert_block(host, name, insert, scale=1.0, yscale=None, rotation=0.0,
                 attributes=None):
    from core import attributes as att

    doc = host.document.doc
    if name not in doc.blocks or name.startswith("*"):
        raise ToolError(f"no block {name!r} (list_blocks)")
    if getattr(host.document, "edit_block", None) is not None:
        raise ToolError("the Block Editor is open: a block in itself would "
                        "never end")
    tags = {a.dxf.tag for a in att.attdefs_of(doc, name)}
    values = {str(k).upper(): str(v) for k, v in (attributes or {}).items()}
    unknown = sorted(set(values) - {t.upper() for t in tags})
    if unknown:
        raise ToolError("the block has no attribute " + ", ".join(unknown))
    by_tag = {t: values[t.upper()] for t in tags if t.upper() in values}
    return {"created": _execute(host, att.insert_block_with_attribs(
        doc.blocks.get(name).name, _xy(insert), float(scale),
        None if yscale is None else float(yscale), float(rotation), by_tag))}


# -- hatch and paragraph -------------------------------------------------------------

@_tool("draw_hatch",
       "A hatch inside closed boundaries: `points` (a list of loops, each a "
       "list of points) and/or `handles` of closed polylines, circles or "
       "ellipses. `islands` are loops left empty. Pattern SOLID or a "
       "predefined one (ANSI31, ...).",
       {"points": {"type": "array", "items": {
           "type": "array", "items": POINT, "minItems": 3}},
        "handles": HANDLES,
        "islands": {"type": "array", "items": {
            "type": "array", "items": POINT, "minItems": 3}},
        "pattern": {"type": "string"}, "scale": POSITIVE,
        "angle": {"type": "number"}, "color": COLOR}, mutates=True)
def draw_hatch(host, points=None, handles=None, islands=None,
               pattern="SOLID", scale=1.0, angle=0.0, color=256):
    from core import actions
    from core.hatch_boundary import boundary_polygon

    def loops(value):
        out = [[_xy(p) for p in loop] for loop in value or ()]
        if any(len(loop) < 3 for loop in out):
            raise ToolError("a loop needs three points")
        return out

    bounds = loops(points)
    for handle in handles or ():
        entity = _any_entity(host, handle)
        if not boundary_polygon(entity):
            raise ToolError(f"{handle} is not a closed boundary")
        bounds.append(entity)
    if not bounds:
        raise ToolError("give points or handles")
    pattern = str(pattern).upper()
    if pattern != "SOLID" and pattern not in actions.hatch_pattern_names():
        raise ToolError(f"no pattern {pattern!r}; some are SOLID, "
                        + ", ".join(actions.hatch_pattern_names()[:20]))
    if actions.hatch_too_dense(bounds, pattern, float(scale), float(angle)):
        raise ToolError(actions.too_dense_message())
    return {"created": _execute(host, actions.add_hatch(
        bounds, pattern, float(scale), float(angle), int(color),
        islands=loops(islands)))}


_ATTACH = ("top_left", "top_center", "top_right", "middle_left",
           "middle_center", "middle_right", "bottom_left", "bottom_center",
           "bottom_right")


@_tool("draw_mtext",
       "A paragraph (MTEXT) of `width`, in the current text style. A line "
       "break in the text starts a new line; `insert` is the box's "
       "`attachment` point.",
       {"insert": POINT, "text": {"type": "string", "minLength": 1},
        "height": POSITIVE, "width": POSITIVE,
        "attachment": {"type": "string", "enum": list(_ATTACH)}},
       ["insert", "text", "height", "width"], mutates=True)
def draw_mtext(host, insert, text, height, width, attachment="top_left"):
    from core import actions

    if attachment not in _ATTACH:
        raise ToolError("attachment is one of " + ", ".join(_ATTACH))
    number = _ATTACH.index(attachment) + 1
    x, y = _xy(insert)
    width = float(width)
    x0 = x - width * ((number - 1) % 3) / 2.0
    content = str(text).replace("\r\n", "\n").replace("\n", "\\P")
    return {"created": _execute(host, actions.add_mtext(
        (x0, y), (x0 + width, y), content, float(height),
        attachment=number))}


# -- sheets and viewports -------------------------------------------------------------

def _layout(host, name):
    from core import layouts

    for own in layouts.layout_names(host.document):
        if own.casefold() == str(name).casefold():
            return own
    raise ToolError(f"no layout {name!r} (list_layouts)")


def _viewport_info(vp) -> dict:
    from core import layouts

    cx, cy = layouts.view_centre_wcs(vp)
    return {"handle": vp.dxf.handle, "center": _pt(vp.dxf.center),
            "size": [_r(vp.dxf.width), _r(vp.dxf.height)],
            "view_center": [_r(cx), _r(cy)],
            "scale": layouts.viewport_scale(vp),
            "locked": layouts.is_viewport_locked(vp),
            "layer": vp.dxf.get("layer", "0")}


@_tool("list_layouts",
       "The sheets: name, which is current, paper size (mm), and their "
       "viewports with what each shows. A viewport's `scale` is paper units "
       "per drawing unit.")
def list_layouts(host):
    from core import layouts
    from formats import pdf_out

    doc = host.document.doc
    out = []
    for name in layouts.layout_names(host.document):
        entry = {"name": name, "current": name == host._active_layout}
        if name.casefold() != "model":
            (width, height), sheet = pdf_out.layout_sheet(host.document, name)
            entry["paper_mm"] = [_r(width), _r(height)]
            entry["sheet"] = [[_r(sheet[0]), _r(sheet[1])],
                              [_r(sheet[2]), _r(sheet[3])]]
            entry["viewports"] = [
                _viewport_info(vp)
                for vp in layouts.visible_viewports(doc.layouts.get(name))]
        out.append(entry)
    return {"layouts": out}


@_tool("create_layout", "A new sheet (it does not come to the front).",
       {"name": {"type": "string", "minLength": 1}}, ["name"], mutates=True)
def create_layout(host, name):
    from core import layouts

    problem = layouts.validate_new_name(host.document, name)
    if problem:
        raise ToolError(problem)
    host.history.execute(layouts.NewLayoutCommand(name.strip()))
    host._sync_layout_tabs()
    return {"created_layout": name.strip()}


@_tool("set_current_layout",
       "Show a sheet, or Model. What is drawn next goes there.",
       {"name": {"type": "string"}}, ["name"], mutates=True)
def set_current_layout(host, name):
    documents.refuse_if_busy(host)
    name = _layout(host, name)
    host.switch_layout(name)
    if host._active_layout != name:
        raise ToolError("the Block Editor is open: the sheet cannot change")
    return {"layout": name}


def _set_view(vp, scale, view_center) -> dict:
    """The view fields of a viewport for a scale and a model point."""
    from core import layouts

    height = None
    if scale is not None:
        if float(scale) <= 0:
            raise ToolError("the scale must be positive")
        height = float(vp.dxf.height) / float(scale)
    centre = None
    if view_center is not None:
        centre = layouts.dcs_view_center(vp, _xy(view_center))
    return {"view_center": centre, "view_height": height}


@_tool("create_viewport",
       "A viewport on a sheet, from two paper corners, showing the whole "
       "model unless told: `scale` in paper units per drawing unit (paper in "
       "mm and a drawing in metres: 1:100 is 10), `view_center` a model "
       "point.",
       {"layout": {"type": "string"}, "corner1": POINT, "corner2": POINT,
        "scale": POSITIVE, "view_center": POINT},
       ["layout", "corner1", "corner2"], mutates=True)
def create_viewport(host, layout, corner1, corner2, scale=None,
                    view_center=None):
    from core import layouts

    name = _layout(host, layout)
    if name.casefold() == "model":
        raise ToolError("viewports go on a sheet, not on Model")
    # on the sheet, as MVIEW does: the overlay and the picks are its own
    command = layouts.viewport_from_corners(host.document, name,
                                            _xy(corner1), _xy(corner2))
    if command is None:
        raise ToolError("the corners make no rectangle")
    host.document.uninitialized_layouts.discard(name)
    host.tools._execute(command)
    vp = command.entity
    if scale is not None or view_center is not None:
        host.tools._execute(layouts.SetViewportViewCommand(
            vp, **_set_view(vp, scale, view_center)))
    return {"viewport": _viewport_info(vp)}


@_tool("set_viewport",
       "Change what a viewport shows (`scale`, `view_center`), or lock it. "
       "A locked one refuses a new view until unlocked.",
       {"handle": {"type": "string"}, "scale": POSITIVE, "view_center": POINT,
        "locked": {"type": "boolean"}}, ["handle"], mutates=True)
def set_viewport(host, handle, scale=None, view_center=None, locked=None):
    from core import layouts

    vp = _any_entity(host, handle)
    if vp.dxftype() != "VIEWPORT":
        raise ToolError(f"{handle} is not a viewport (list_layouts)")
    if scale is None and view_center is None and locked is None:
        raise ToolError("say a scale, a view_center or locked")
    if locked is False:
        host.tools._execute(layouts.SetViewportLockCommand(vp, False))
    if scale is not None or view_center is not None:
        if layouts.is_viewport_locked(vp):
            raise ToolError("the viewport is locked")
        host.tools._execute(layouts.SetViewportViewCommand(
            vp, **_set_view(vp, scale, view_center)))
    if locked:
        host.tools._execute(layouts.SetViewportLockCommand(vp, True))
    return {"viewport": _viewport_info(vp)}


# -- external references ----------------------------------------------------------------

@_tool("list_xrefs", "The external references: drawings, images and PDFs.")
def list_xrefs(host):
    from core import xrefs

    refs = xrefs.references(host.document) + xrefs.image_references(host.document)
    return {"xrefs": [{"name": r.name, "path": r.path, "kind": r.kind,
                       "status": r.status, "overlay": r.overlay,
                       "inserts": r.inserts,
                       "found_at": str(r.resolved) if r.resolved else None}
                      for r in refs]}


@_tool("attach_xref",
       "Attach a .dxf or .dwg (absolute path) as an external reference.",
       {"path": {"type": "string"}, "insert": POINT, "scale": POSITIVE,
        "rotation": {"type": "number"}, "overlay": {"type": "boolean"},
        "path_type": {"type": "string",
                      "enum": ["Relative", "Full", "No path"]}},
       ["path"], mutates=True)
def attach_xref(host, path, insert=(0, 0), scale=1.0, rotation=0.0,
                overlay=False, path_type="Relative"):
    from core import xrefs

    target = _drawing_file(path)
    own = host.document.path
    if own is not None and Path(own).resolve() == target.resolve():
        raise ToolError("a drawing cannot reference itself")
    if xrefs.load(target.resolve()) is None:
        raise ToolError(f"cannot read {target}")
    name = xrefs.unique_name(host.document.doc, target.stem)
    command = xrefs.AttachXrefCommand(
        name, xrefs.saved_path_for(own, target, path_type), _xy(insert),
        float(scale), None, float(rotation), bool(overlay))
    created = _execute(host, command)
    host.xrefs_changed()
    return {"name": name, "created": created}


def _xref_names(host, names) -> list[str]:
    from core import xrefs

    own = {b.name.casefold(): b.name for b in xrefs.xref_blocks(host.document.doc)}
    missing = [n for n in names if str(n).casefold() not in own]
    if missing:
        raise ToolError("no such external reference: " + ", ".join(missing))
    return [own[str(n).casefold()] for n in names]


@_tool("reload_xrefs", "Read external references again from their files.",
       {"names": NAMES}, ["names"])
def reload_xrefs(host, names):
    from core import xrefs

    names = _xref_names(host, names)
    xrefs.reload(host.document, names)
    host.xrefs_changed()
    return {"reloaded": names}


@_tool("unload_xrefs", "Stop showing external references (reload_xrefs "
       "shows them again).", {"names": NAMES}, ["names"])
def unload_xrefs(host, names):
    from core import xrefs

    names = _xref_names(host, names)
    xrefs.unload(host.document, names)
    host.xrefs_changed()
    return {"unloaded": names}


@_tool("detach_xrefs", "Remove external references from the drawing (their "
       "files stay).", {"names": NAMES}, ["names"], mutates=True)
def detach_xrefs(host, names):
    from core import xrefs

    names = _xref_names(host, names)
    for name in names:
        host.tools._execute(xrefs.DetachXrefCommand(name))
    host.xrefs_changed()
    return {"detached": names}


# -- files ----------------------------------------------------------------------------

def _drawing_file(path) -> Path:
    target = _absolute(path)
    if target.suffix.lower() not in (".dxf", ".dwg"):
        raise ToolError("a .dxf or .dwg, please")
    if not target.is_file():
        raise ToolError(f"no such file: {target}")
    return target


def _units_factor(host, source_doc) -> float:
    """Drawing units of the host in one of the file's, when both say."""
    from core.units import MM_PER_INSUNIT, insunits

    here, there = insunits(host.document.doc), insunits(source_doc)
    if here and there and here in MM_PER_INSUNIT and there in MM_PER_INSUNIT:
        return MM_PER_INSUNIT[there] / MM_PER_INSUNIT[here]
    return 1.0


@_tool("import_file",
       "Bring a .dxf or .dwg (absolute path) into the drawing: as one block "
       "reference (`as` block), or as loose objects on their own layers "
       "(`as` entities). `scale` is worked out from both files' units unless "
       "given.",
       {"path": {"type": "string"},
        "as": {"type": "string", "enum": ["block", "entities"]},
        "insert": POINT, "scale": POSITIVE, "rotation": {"type": "number"}},
       ["path"], mutates=True)
def import_file(host, path, insert=(0, 0), scale=None, rotation=0.0, **more):
    import math

    from ezdxf.math import Matrix44

    from core import actions, xrefs
    from core.handoff import ImportEntitiesCommand

    how = more.pop("as", "block")
    if more:
        raise ToolError("unknown argument: " + ", ".join(more))
    target = _drawing_file(path)
    try:
        source = xrefs.read_drawing(target)
    except Exception as exc:                 # noqa: BLE001 -- told to the model
        raise ToolError(f"cannot read {target}: {exc}") from None
    doc = host.document.doc
    factor = _units_factor(host, source.doc) if scale is None else float(scale)
    x, y = _xy(insert)
    if how == "block":
        name = xrefs.unique_name(doc, target.stem)
        host.tools._execute(actions.DefineBlockFromFileCommand(name, source))
        created = _execute(host, actions.insert_block(
            name, (x, y), factor, None, float(rotation)))
        return {"block": name, "created": created, "scale": factor}
    if how != "entities":
        raise ToolError("as is block or entities")
    matrix = (Matrix44.scale(factor)
              @ Matrix44.z_rotate(math.radians(float(rotation)))
              @ Matrix44.translate(x, y, 0))
    return {**_import(host, ImportEntitiesCommand(source.doc, matrix)),
            "scale": factor}


def _import(host, command) -> dict:
    host.tools._execute(command)
    _after_layers(host)
    added = [e.dxf.handle for e in command.added]
    out = {"count": len(added), "created": added[:QUERY_LIMIT]}
    if command.left_out:
        out["left_out"] = command.left_out
    return out


def _write_copy(host, target: Path) -> list[str]:
    """The drawing into another file; the open one keeps its own."""
    document = host.document
    reason = host.plugins.veto("save")
    if reason:
        raise ToolError(reason)
    if host._save_worker is not None:
        raise ToolError("a save is under way: try again")
    host._autosave_gate()
    keep = document.doc.filename
    try:
        _engine, warnings = host._save_off_the_ui_thread(target, "r2000")
    except Exception as exc:                 # noqa: BLE001 -- told to the model
        raise ToolError(f"could not write {target}: {exc}") from None
    finally:
        document.doc.filename = keep
    lost = document.solids_lost_in(target)
    if lost:
        warnings = [*warnings, f"{lost} 3D solids, regions or surfaces were "
                    "left out: IngeCAD cannot save them"]
    civil = document.civil_objects_lost_in(target)
    if civil:
        warnings = [*warnings, f"{civil} objects of a civil design program "
                    "are left as graphics that program cannot edit"]
    return warnings


def _not_open_here(host, target: Path) -> None:
    if host._session_for_path(target) is not None:
        raise ToolError(f"{target} is open in IngeCAD: save_document writes "
                        "an open drawing, export_file a copy")


@_tool("export_file",
       "A copy of the drawing in another file, by its suffix: .dxf or .dwg "
       "(the open drawing keeps its own file), .pdf (a sheet with `layout`, "
       "else the model fitted to A4) or .png (the view). Absolute path.",
       {"path": {"type": "string"}, "layout": {"type": "string"}},
       ["path"], confirm_text=_overwrite_question)
def export_file(host, path, layout=None):
    target = _absolute(path)
    suffix = target.suffix.lower()
    if suffix == ".pdf":
        return TOOLS["export_pdf"].handler(host, path=path, layout=layout)
    if layout is not None:
        raise ToolError("layout goes with .pdf")
    if suffix in (".dxf", ".dwg"):
        _not_open_here(host, target)
        warnings = _write_copy(host, target)
        out = {"exported": str(target)}
        if warnings:
            out["warnings"] = list(warnings)
        return out
    if suffix == ".png":
        _save_png(TOOLS["capture_view"].handler(host), target)
        return {"exported": str(target)}
    raise ToolError("export_file writes .dxf, .dwg, .pdf and .png")


def _save_png(image, target: Path) -> None:
    try:
        target.write_bytes(image.png)
    except OSError as exc:
        raise ToolError(f"could not write {target}: {exc}") from None


@_tool("screenshot",
       "A picture of the drawing as the window shows it (capture_view). "
       "`fit` shows the whole drawing for this picture only; `path` (an "
       "absolute .png) keeps it there too.",
       {"fit": {"type": "boolean"}, "path": {"type": "string"}},
       confirm_text=_overwrite_question)
def screenshot(host, fit=False, path=None):
    target = None
    if path:
        target = _absolute(path)
        if target.suffix.lower() != ".png":
            raise ToolError("the file must end in .png")
    view = host.viewport.view
    camera = (view.cx, view.cy, view.scale)
    try:
        if fit:
            host.viewport.zoom_extents()
        image = TOOLS["capture_view"].handler(host)
    finally:
        if fit:
            view.cx, view.cy, view.scale = camera
            host.viewport.update()
    if target is not None:
        _save_png(image, target)
    return image


@_tool("save_document",
       "Save the drawing: over its own file, or to `path` (.dxf or .dwg). "
       "The same as save_drawing.",
       {"path": {"type": "string"}}, confirm_text=_overwrite_question)
def save_document(host, path=None):
    return TOOLS["save_drawing"].handler(host, path=path)


# -- to IngeTrazo and back ---------------------------------------------------------------

def _handoff_question(host, args):
    from core import handoff

    question = _overwrite_question(host, args)
    if question or not args.get("path"):
        return question
    return _overwrite_question(
        host, {"path": str(handoff.manifest_path(args["path"]))})


@_tool("export_for_ingetrazo",
       "Write the model for IngeTrazo, the 3D modeller: a .dxf near the "
       "origin and a .handoff.json manifest beside it, with the unit, the "
       "shift, the layers, and what to pass to IngeTrazo's import_file. "
       "What is on layers off or frozen stays unless include_hidden.",
       {"path": {"type": "string"}, "handles": HANDLES,
        "unit": {"type": "string", "enum": ["mm", "cm", "m", "in", "ft"],
                 "description": "Only when the drawing does not say its own, "
                                "or says it wrong"},
        "include_hidden": {"type": "boolean"}},
       ["path"], confirm_text=_handoff_question)
def export_for_ingetrazo(host, path, handles=None, unit=None,
                         include_hidden=False):
    from core import handoff

    target = _absolute(path)
    if target.suffix.lower() != ".dxf":
        raise ToolError("the file must end in .dxf")
    _not_open_here(host, target)
    for handle in handles or ():
        _any_entity(host, handle)
    try:
        manifest = handoff.export_for_ingetrazo(
            host.document, target, handles, unit, bool(include_hidden))
    except (handoff.HandoffError, OSError) as exc:
        raise ToolError(str(exc)) from None
    return {"exported": str(target),
            "manifest_file": str(handoff.manifest_path(target)),
            "manifest": manifest}


@_tool("import_from_ingetrazo",
       "Bring back a .dxf of a top view exported by IngeTrazo, to the place, "
       "unit and layer names the manifest of export_for_ingetrazo keeps. "
       "`view_center` is the x and y of IngeTrazo's camera target, in metres "
       "(its set_camera answers it).",
       {"path": {"type": "string"}, "manifest": {"type": "string"},
        "view_center": POINT}, ["path", "manifest"], mutates=True)
def import_from_ingetrazo(host, path, manifest, view_center=(0, 0)):
    from core import handoff

    target = _drawing_file(path)
    if host._active_layout != "Model":
        raise ToolError("go to Model first (set_current_layout)")
    try:
        data = handoff.read_manifest(_absolute(manifest))
        command, report = handoff.import_command(
            host.document, target, data, _xy(view_center))
    except handoff.HandoffError as exc:
        raise ToolError(str(exc)) from None
    return {**_import(host, command), **report}
