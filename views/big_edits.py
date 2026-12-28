# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Edits of thousands of objects, shown at once.

What is on screen is already tessellated. Moving, turning, scaling or
copying it needs no new tessellation: its vertices are cut out of the scene
and drawn again somewhere else by the graphics card (a "stamp"), while the
base copies hide. Rotating a 10 000-object plan froze the window for nine
seconds redrawing it object by object; a MOVE typed on the keyboard left the
canvas empty for three, until its drag picture was ready.

An ERASE keeps what it took off the screen and out of the pick and snap
caches, and its undo gives it back.

The document is always edited first and for real; this is only about how
the result is shown until the next regen, which redraws everything from the
document. Where it cannot be done -- a regen under way, another space -- the
functions say so, and the caller takes the usual way.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QTimer

from core import actions, aside
from core.ole import RASTERS

#: ERASEs whose picture is kept for their undo.
KEPT_ERASES = 4


def similarity(matrix):
    """(a, b, tx, ty) of a move, a turn and/or a uniform scale in plan --
    x' = a*x - b*y + tx, y' = b*x + a*y + ty -- or None for any other."""
    v = list(matrix)
    a, b, tx, ty = v[0], v[1], v[12], v[13]
    size = math.hypot(a, b)
    near = 1e-9 * max(size, 1e-300)
    if (size <= 0.0 or not all(map(math.isfinite, (a, b, tx, ty)))
            or abs(v[5] - a) > near or abs(v[4] + b) > near
            or any(abs(v[i]) > 1e-12 for i in (2, 3, 6, 7, 8, 9, 11, 14))):
        return None
    return a, b, tx, ty


def makes_new(command) -> bool:
    """Is what the command leaves new objects? A copy takes no place in the
    draw order from its original."""
    return hasattr(command, "copies")


def _is_shift(sim) -> bool:
    return abs(sim[0] - 1.0) <= 1e-12 and abs(sim[1]) <= 1e-12


def _placement(sim, origin) -> dict:
    """The stamp placement that shows a scene as ``sim`` leaves it. About the
    scene's own origin, so that only small numbers reach the GPU (UTM)."""
    a, b, tx, ty = sim
    ox, oy = origin
    if _is_shift(sim):
        return {"dx": tx, "dy": ty, "angle": 0.0, "factor": 1.0}
    return {"dx": a * ox - b * oy + tx - ox, "dy": b * ox + a * oy + ty - oy,
            "angle": math.degrees(math.atan2(b, a)), "factor": math.hypot(a, b)}


class BigEdits:
    def __init__(self, tools) -> None:
        self.tools = tools
        #: id(ERASE command) -> what its undo shows (the command included,
        #: which keeps the id its own)
        self._erased: dict[int, dict] = {}
        # Started at once, the warmer fought for the interpreter with the
        # drawing of the result, which took three times as long to show.
        self._warm_later = QTimer(tools)
        self._warm_later.setSingleShot(True)
        self._warm_later.timeout.connect(self._warm)

    def forget(self) -> None:
        self._erased = {}
        self._warm_later.stop()

    # -- cutting a picture out of the scene ------------------------------------
    def part(self, entities):
        """(the picture of ``entities`` as the scene has it, the ones it does
        not have because the overlay draws them), or None."""
        tools = self.tools
        window, viewport = tools.window, tools.window.viewport
        scene, document = viewport._scene, window.document
        if (scene is None or document is None or not scene.handle_ranges
                or document.edit_block is not None or tools.space_vp is not None
                or (scene.layout_name or "Model") != window._active_layout
                or window._regen_worker is not None
                or tools._regen_timer.isActive()):
            return None
        elsewhere = {e.dxf.handle for e in tools._pending_render if e.is_alive}
        for command in tools._draw_commands():
            elsewhere.update(e.dxf.handle for e in tools._command_entities(command)
                             if e.is_alive)
        elsewhere -= tools._base_handles
        elsewhere.update(viewport._hidden_rgba)
        stamped = set()
        for rec in tools._stamp_records.values():
            stamped.update(rec["shown"])
        known = document.doc.entitydb
        handles, rest = [], []
        for entity in entities:
            handle = entity.dxf.get("handle", None) if entity.is_alive else None
            if handle is None or known.get(handle) is not entity \
                    or handle in stamped:
                return None
            if handle in elsewhere:
                rest.append(entity)
            else:
                handles.append(handle)
        from render.batches import part_of

        picture = part_of(scene, handles)
        return None if picture is None else (picture, rest)

    # -- a command -----------------------------------------------------------------
    def before(self, command):
        """Asked before ``command`` runs: how to show it, or None."""
        if isinstance(command, actions.EraseCommand):
            return self._before_erase(command)
        copy = isinstance(command, actions.CopyEntitiesCommand)
        if not copy and not isinstance(command, actions.TransformCommand):
            return None
        if command.upright:
            return None                   # MIRROR: text and hatches differ
        sources = command.sources if copy else command.entities
        return self._plan(sources, command.matrix)

    def _plan(self, sources, matrix):
        from views.tool_controller import STAMP_MIN

        sim = similarity(matrix)
        if sim is None or len(sources) < STAMP_MIN:
            return None
        shift = _is_shift(sim)
        if not shift and not self.is_big(sources):
            return None
        # a turned or scaled dimension is drawn afresh (its text reads
        # upright, its number changes): the overlay does that
        redrawn = [] if shift else [
            e for e in sources if e.dxftype() in ("DIMENSION", "ARC_DIMENSION")]
        if self.is_big(redrawn):
            return None
        apart = {id(e) for e in redrawn}
        cut = self.part([e for e in sources if id(e) not in apart])
        if cut is None:
            return None
        scene, rest = cut
        if self.is_big(rest):
            return None
        return {"scene": scene, "sources": list(sources),
                "redrawn": redrawn, "rest": rest, "shift": shift,
                "place": _placement(sim, scene.origin)}

    @staticmethod
    def is_big(entities) -> bool:
        from render.parallel import edit_cost
        from views.tool_controller import BIG_EDIT, BIG_EDIT_COST

        return bool(entities) and (len(entities) > BIG_EDIT
                                   or edit_cost(entities) > BIG_EDIT_COST)

    def show(self, command, plan) -> None:
        """Show what ``command`` did, after it ran, as ``plan`` says."""
        if "erased" in plan:
            self._hide_erased(command, plan)
        elif isinstance(command, actions.CopyEntitiesCommand):
            if len(command.copies) == len(command.sources):
                self._show_copies(command, plan)
            else:                             # some could not be copied
                self._rebuild_caches()
                self.tools.window.regen_in_background()
        else:
            self._show_moved(command, plan)
        self.tools._refresh_overlay()

    def _record(self, command, plan, hidden, shown, redrawn) -> None:
        """``hidden``: base copies to bring back if this is undone;
        ``shown``: whose picture it is; ``redrawn``: dimensions whose base
        copy is good again then, and the overlay's superfluous."""
        tools = self.tools
        key = id(command)
        place = plan["place"]
        tools._stamp_records[key] = {
            "command": command, "ents": plan["sources"], "scene": plan["scene"],
            "hidden": hidden, "shown": shown, "redrawn": redrawn,
            "shift": plan["shift"], "erase": plan.get("erase", False), **place}
        tools.window.viewport.add_stamp(
            key, plan["scene"], new=makes_new(command), **place)
        tools._merge_timer.start()

    def _show_moved(self, command, plan) -> None:
        tools, viewport = self.tools, self.tools.window.viewport
        handles = [e.dxf.handle for e in plan["sources"]]
        # a base copy hidden before this has an older look: not this undo's
        ours = [h for h in handles if h not in viewport._hidden_rgba]
        viewport.hide_handles(handles)
        tools._base_handles -= set(handles)
        self._ride_overlay(plan["redrawn"] + plan["rest"])
        self._place_images(plan["sources"])
        if plan["shift"]:
            self._shift_caches(handles, plan["place"]["dx"], plan["place"]["dy"])
        else:
            self._rebuild_caches()
        self._record(command, plan, ours, handles, plan["redrawn"])

    def _show_copies(self, command, plan) -> None:
        tools = self.tools
        copies = command.copies
        apart = {id(e) for e in plan["redrawn"] + plan["rest"]}
        self._ride_overlay([c for s, c in zip(command.sources, copies)
                            if id(s) in apart])
        if any(e.dxftype() in RASTERS for e in copies):
            tools.window.regen_in_memory()    # a new raster has no quad yet
        if plan["shift"]:
            if tools.snap_engine is not None:
                tools.snap_engine.add_entities(copies)
            if tools.index is not None:
                tools._index_register_added(command, copies)
        else:
            self._rebuild_caches()
        self._record(command, plan, [], [c.dxf.handle for c in copies], [])
        self.tools._stamp_records[id(command)]["apart"] = apart

    def _ride_overlay(self, entities) -> None:
        pending = self.tools._pending_render
        there = {id(e) for e in pending}
        pending.extend(e for e in entities if id(e) not in there
                       and e.is_alive and e.dxftype() not in RASTERS)

    def _place_images(self, entities) -> None:
        tools = self.tools
        if any(e.dxftype() in RASTERS and not tools._sync_image_quad(e)
               for e in entities if e.is_alive):
            tools.window.regen_in_memory()

    # -- the pick index and the snap engine ------------------------------------------
    def _shift_caches(self, handles, dx, dy) -> None:
        for cache in (self.tools.index, self.tools.snap_engine):
            if cache is not None:
                cache.translate_handles(handles, dx, dy)

    def _rebuild_caches(self) -> None:
        """In the background: the cursor waits for them (caches_warming)."""
        self.tools._invalidate_geometry()
        self.warm_in(100)

    def warm_in(self, ms: int) -> None:
        """Start the warmer then: what is on its way to the screen first."""
        self._warm_later.start(ms)

    def warming_soon(self) -> bool:
        return self._warm_later.isActive()

    def _warm(self) -> None:
        document = self.tools.window.document
        if document is not None:
            self.tools._start_warmer(document)

    # -- ERASE ----------------------------------------------------------------------
    def _before_erase(self, command):
        if not self.is_big(command.entities):
            return None
        viewport = self.tools.window.viewport
        if viewport._scene is None:
            return None
        cut = self.part(command.entities)
        handles = [e.dxf.handle for e in command.entities if e.is_alive]
        # one already hidden was edited: the scene has its old look
        ours = [h for h in handles if h not in viewport._hidden_rgba]
        return {"erased": handles, "ours": ours, "in": viewport._scene,
                "scene": cut[0] if cut is not None and not cut[1] else None}

    def _hide_erased(self, command, plan) -> None:
        tools, viewport = self.tools, self.tools.window.viewport
        handles = plan["erased"]
        tools._drop_conflicting_stamps(handles)
        viewport.hide_handles(handles)
        tools._base_handles -= set(handles)
        plan["command"] = command
        plan["look"] = tools.window._scene_key(0)
        plan["layout"] = tools.window._active_layout
        plan["caches"] = [aside.take(cache, handles)
                          for cache in (tools.index, tools.snap_engine)]
        self._erased.pop(id(command), None)
        self._erased[id(command)] = plan
        while len(self._erased) > KEPT_ERASES:
            self._erased.pop(next(iter(self._erased)))

    def _unerase(self, command) -> bool:
        plan = self._erased.get(id(command))
        tools, window = self.tools, self.tools.window
        if plan is None or plan["layout"] != window._active_layout \
                or window.document.edit_block is not None:
            return False
        viewport = window.viewport
        if viewport._scene is plan["in"]:
            viewport.unhide_handles(plan["ours"])
        elif plan["scene"] is not None and plan["look"] == window._scene_key(0) \
                and not any(e.dxftype() in RASTERS for e in command.entities):
            # redrawn without them meanwhile
            self._record(command, {
                "scene": plan["scene"], "sources": command.entities,
                "shift": True, "erase": True,
                "place": {"dx": 0.0, "dy": 0.0, "angle": 0.0, "factor": 1.0},
            }, [], plan["erased"], [])
        else:
            return False
        back = [aside.put(cache, taken) for cache, taken in
                zip((tools.index, tools.snap_engine), plan["caches"])]
        if not all(back):
            self._rebuild_caches()
        return True

    # -- U and REDO ------------------------------------------------------------------
    def history(self, command, undone) -> bool:
        """Show an undo (``undone``) or a redo of a big edit whose stamp is
        gone, the base scene having taken it in. False: not one of these."""
        if undone is None:
            return False
        tools = self.tools
        if isinstance(command, actions.EraseCommand):
            if undone:
                if not self._unerase(command):
                    return False
            else:
                before = self._erased.get(id(command))
                plan = self._before_erase(command)
                if plan is None:
                    return False
                if plan["scene"] is None and before is not None \
                        and before["look"] == tools.window._scene_key(0):
                    plan["scene"] = before["scene"]
                    if before["in"] is not plan["in"]:
                        plan["in"] = None     # this scene never had them
                self._hide_erased(command, plan)
        elif isinstance(command, (actions.CopyEntitiesCommand,
                                  actions.PasteCommand)) and undone:
            gone = list(getattr(command, "removed_handles", None) or [])
            if not self.is_big(command.sources):
                return False
            tools._drop_conflicting_stamps(gone)
            tools.window.viewport.hide_handles(gone)
            for cache in (tools.index, tools.snap_engine):
                if cache is not None:
                    cache.remove_handles(gone)
        elif isinstance(command, (actions.TransformCommand,
                                  actions.CopyEntitiesCommand)):
            if command.upright:
                return False
            copy = isinstance(command, actions.CopyEntitiesCommand)
            sources = command.sources if copy else command.entities
            if not self.is_big(sources) or \
                    (copy and len(command.copies) != len(sources)):
                return False
            matrix = command.matrix.copy()
            if undone:
                matrix.inverse()
            plan = self._plan(sources, matrix)
            if plan is None:
                return False
            (self._show_copies if copy else self._show_moved)(command, plan)
        else:
            return False
        tools._refresh_overlay()
        return True

    def flip(self, command, rec, was_on) -> None:
        """U or REDO of a move or copy its stamp still shows: the overlay's
        share of it, and the caches of a turn (a shift's are the caller's)."""
        tools = self.tools
        if "redrawn" not in rec:
            return                            # a drag's own stamp
        if rec["hidden"]:
            if was_on:
                apart = {id(e) for e in rec["redrawn"]}
                tools._pending_render = [
                    e for e in tools._pending_render if id(e) not in apart]
            else:
                self._ride_overlay(rec["redrawn"])
            self._place_images(rec["ents"])
        elif not was_on:                      # a redone COPY has new copies
            self._ride_overlay([c for s, c in zip(command.sources, command.copies)
                                if id(s) in rec["apart"]])
        tools._refresh_overlay()
        if not rec.get("shift", True):
            self._rebuild_caches()
