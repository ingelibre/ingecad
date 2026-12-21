# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Derived geometry: what a plugin draws from data of its own, and the user
edits only together with the object it comes from.

A plugin that keeps a model of its own (a wall, a road, a survey) draws its
plan from it: the outline of a wall, the jambs of a door, the symbol of a
grid line. Those lines are ordinary DXF -- any CAD opens and shows them --
but a grip dragged on one of them, or MOVE given that line alone, changes
the drawing and not the model, and the plugin's next rebuild silently puts
the line back: the user's work is lost and, until then, plan and model
disagree.

So a plugin may mark an entity as **derived**:

* ``mark_owner(entity, key)`` on the object the data lives in, and
  ``mark_derived(entity, key)`` on each line drawn from it. A derived
  entity is modified only **together with an owner of the same key**: a
  window or a pick that takes the whole set (a selectable GROUP does it) can
  MOVE, COPY, ROTATE or ERASE it; the line alone is refused, as an object on
  a locked layer is. A derived entity never shows grips.
* ``mark_derived(entity)`` without a key makes display-only geometry (a
  preview, a symbol nobody should touch): it is not picked, not taken by a
  window and never modified by the user.

The owner is found by a key the plugin chooses, not by handle: COPY, ARRAY
and paste copy the marks with the entities, so a copied set keeps its owner
and its lines together without translating handles. The plugin itself is
never restricted -- its commands run through ``ctx.execute``.

The marks are XDATA under their own APPID, so they travel with the DWG and
mean nothing to another CAD; nothing else about the entity changes.

Each mark names the plugin that made it, and it binds the user **only while
that plugin is on**: turned off, uninstalled, or absent from the IngeCAD
that opens a colleague's drawing, its lines are ordinary lines again (a
plugin that is off leaves no trace). A derived line whose owner is no
longer in the drawing is free as well: nothing would ever unlock it.
"""
from __future__ import annotations

from collections import Counter
from typing import Iterable, Optional

from core.commands import Command

#: The APPID of the marks. Not ``INGECAD``: ``set_xdata`` replaces all the
#: XDATA of an APPID, and the plugins' own data lives under theirs.
APPID = "INGECAD_DERIVED"
OWNER = "OWNER"
DERIVED = "DERIVED"

#: Plugins on, per process (a plugin is on in each window that activated it).
_ACTIVE: Counter = Counter()


def plugin_on(plugin_id: str) -> None:
    """A window activated ``plugin_id``: its marks bind again."""
    _ACTIVE[plugin_id] += 1


def plugin_off(plugin_id: str) -> None:
    _ACTIVE[plugin_id] -= 1
    if _ACTIVE[plugin_id] <= 0:
        del _ACTIVE[plugin_id]


def _ensure_appid(doc) -> None:
    if doc is not None and APPID not in doc.appids:
        doc.appids.add(APPID)


def _mark(entity, role: str, key: Optional[str], plugin: Optional[str]) -> None:
    tags = [(1000, role), (1000, str(key or "")[:200]),
            (1000, str(plugin or "")[:200])]
    _ensure_appid(entity.doc)
    entity.set_xdata(APPID, tags)


def mark_owner(entity, key: str, plugin: Optional[str] = None) -> None:
    """Make ``entity`` the owner of the derived entities sharing ``key``.

    Writes XDATA, so call it inside a Command (a plugin's own, or
    :class:`MarkCommand`) for undo to take it back."""
    if not key:
        raise ValueError("an owner needs a key")
    _mark(entity, OWNER, key, plugin)


def mark_derived(entity, key: Optional[str] = None,
                 plugin: Optional[str] = None) -> None:
    """Make ``entity`` derived from the owner sharing ``key``; without a key
    it is display-only. ``plugin`` is the id of the plugin that marks it:
    the mark binds only while that plugin is on. Same undo rule as
    :func:`mark_owner`."""
    _mark(entity, DERIVED, key, plugin)


def unmark(entity) -> None:
    if entity.has_xdata(APPID):
        entity.discard_xdata(APPID)


def _read(entity) -> tuple[Optional[str], Optional[str], Optional[str]]:
    try:
        if not entity.has_xdata(APPID):
            return None, None, None
        tags = [value for code, value in entity.get_xdata(APPID) if code == 1000]
    except Exception:                       # entities without XDATA support
        return None, None, None
    if not tags or tags[0] not in (OWNER, DERIVED):
        return None, None, None
    key = tags[1] if len(tags) > 1 and tags[1] else None
    if tags[0] == OWNER and key is None:
        return None, None, None
    plugin = tags[2] if len(tags) > 2 and tags[2] else None
    return tags[0], key, plugin


def mark_of(entity) -> tuple[Optional[str], Optional[str]]:
    """(role, key) of ``entity``: (None, None) when it carries no mark, and a
    key of None for display-only geometry. A mark that does not read as one
    (another program wrote it) counts as none."""
    return _read(entity)[:2]


def binding_mark(entity) -> tuple[Optional[str], Optional[str]]:
    """:func:`mark_of`, but only while the plugin that made the mark is on
    here: (None, None) otherwise, so the entity is an ordinary one."""
    role, key, plugin = _read(entity)
    if role is None or not plugin or not _ACTIVE.get(plugin):
        return None, None
    return role, key


def is_derived(entity) -> bool:
    """Derived geometry that binds now (its plugin is on): no grips."""
    return binding_mark(entity)[0] == DERIVED


def is_display_only(entity) -> bool:
    """Derived without a key: never picked, never modified by the user."""
    role, key = binding_mark(entity)
    return role == DERIVED and key is None


def _live_owner_keys(doc) -> set:
    """The keys some entity in ``doc`` still owns."""
    keys = set()
    if doc is None:
        return keys
    # what the spaces and blocks hold: ERASE keeps an erased entity alive
    # in the database for undo, so the database alone would answer wrong
    for block in doc.blocks:
        for entity in block:
            role, key = mark_of(entity)
            if role == OWNER:
                keys.add(key)
    return keys


def user_editable(entities: Iterable) -> tuple[list, list]:
    """Split ``entities`` into (kept, refused) for a command the user gives:
    a derived entity stays only when an owner of its key is in the same
    set; display-only geometry never stays."""
    entities = list(entities)
    marks = [binding_mark(entity) for entity in entities]
    owners = {key for role, key in marks if role == OWNER}
    live = None                       # read only when a line is alone
    kept, refused = [], []
    for entity, (role, key) in zip(entities, marks):
        alone = role == DERIVED and (key is None or key not in owners)
        if alone and key is not None:
            if live is None:
                live = _live_owner_keys(entity.doc)
            alone = key in live          # an orphan binds nothing
        (refused if alone else kept).append(entity)
    return kept, refused


class MarkCommand(Command):
    """Mark entities that already exist as owner, derived or display-only
    (``role`` OWNER or DERIVED, ``key`` as above), or clear their mark
    (``role`` None), with exact undo. A plugin that creates its lines in a
    command of its own marks them there instead."""

    name = "derived geometry"

    def __init__(self, entities, role: Optional[str], key: Optional[str] = None,
                 plugin: Optional[str] = None):
        if role not in (OWNER, DERIVED, None):
            raise ValueError(f"unknown role {role!r}")
        if role == OWNER and not key:
            raise ValueError("an owner needs a key")
        self.entities = list(entities)
        self.role = role
        self.key = key
        self.plugin = plugin
        self._before = []

    def do(self, document) -> None:
        self._before = []
        for entity in self.entities:
            had = entity.has_xdata(APPID)
            self._before.append(list(entity.get_xdata(APPID)) if had else None)
            if self.role is None:
                unmark(entity)
            else:
                _mark(entity, self.role, self.key, self.plugin)
        document.dirty = True

    def undo(self, document) -> None:
        for entity, before in zip(self.entities, self._before):
            if before is None:
                unmark(entity)
            else:
                entity.set_xdata(APPID, before)
        document.dirty = True
