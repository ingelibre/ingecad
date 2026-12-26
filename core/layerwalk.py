# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""LAYWALK without a window: show some layers, hide the rest, put it back.

Walking through the layers is looking, not editing. The states change on
the layer table, because that is what rendering, picking and snapping read,
but they are borrowed: ``restore`` returns every layer to what it was and
the drawing to clean if it was clean. Only a walk the user chooses to keep
becomes a Command, one undo step from the state before the walk.
"""
from __future__ import annotations

from typing import Iterable

from core.commands import CompositeCommand
from core.i18n import tr
from core.layers import LayerPropertyCommand


class LayerWalk:
    def __init__(self, document) -> None:
        self.document = document
        self.clean = not document.dirty
        self._saved = {layer.dxf.name: (layer.is_on(), layer.is_frozen())
                       for layer in document.doc.layers}

    # -- asking ------------------------------------------------------------
    def names(self) -> list[str]:
        return sorted((layer.dxf.name for layer in self.document.doc.layers),
                      key=str.lower)

    def visible(self) -> set[str]:
        """The layers on screen now: on and thawed."""
        return {layer.dxf.name for layer in self.document.doc.layers
                if layer.is_on() and not layer.is_frozen()}

    def object_count(self, names: Iterable[str]) -> int:
        wanted = {n.lower() for n in names}
        return sum(1 for layout in self.document.doc.layouts for e in layout
                   if str(e.dxf.get("layer", "0")).lower() in wanted)

    def unreferenced(self) -> list[str]:
        from core import cleanup

        return cleanup.unreferenced_layers(self.document.doc)

    # -- showing -----------------------------------------------------------
    def show(self, names: Iterable[str]) -> dict[str, bool]:
        """Leave only ``names`` on screen: they are turned on and thawed, the
        others turned off. Answers what changed: {layer: visible now}."""
        wanted = set(names)
        return self._set({name: (True, False) if name in wanted
                          else (False, frozen)
                          for name, (_on, frozen) in self._saved.items()})

    def restore(self) -> dict[str, bool]:
        """Every layer as it was before the walk."""
        return self._set(self._saved)

    def forget(self, names: Iterable[str]) -> None:
        """These layers are about to be purged. Each leaves with its own
        state, not the walk's: undoing the purge brings that back."""
        self._set({n: self._saved[n] for n in names if n in self._saved})
        for name in names:
            self._saved.pop(name, None)
        self.clean = False

    def _set(self, states: dict[str, tuple[bool, bool]]) -> dict[str, bool]:
        layers = self.document.doc.layers
        shown: dict[str, bool] = {}
        touched = False
        for name, (on, frozen) in states.items():
            if name not in layers:
                continue
            layer = layers.get(name)
            was = layer.is_on(), layer.is_frozen()
            if was == (on, frozen):
                continue
            touched = True
            if was[0] != on:
                layer.on() if on else layer.off()
            if was[1] != frozen:
                layer.freeze() if frozen else layer.thaw()
            if (was[0] and not was[1]) != (on and not frozen):
                shown[name] = on and not frozen
        if touched:
            self.document.dirty = True          # the revision scenes key on
            if self.clean:
                self.document.dirty = False
        return shown

    # -- keeping -----------------------------------------------------------
    def keep_command(self):
        """What makes the present states permanent, to run once the walk is
        restored; None when they are the ones it started from."""
        commands = []
        for layer in self.document.doc.layers:
            name = layer.dxf.name
            if name not in self._saved:
                continue
            on, frozen = self._saved[name]
            if layer.is_on() != on:
                commands.append(LayerPropertyCommand(name, "on", layer.is_on()))
            if layer.is_frozen() != frozen:
                commands.append(
                    LayerPropertyCommand(name, "frozen", layer.is_frozen()))
        return CompositeCommand(tr("layer walk"), commands) if commands else None
