# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Layer state and operations, AutoCAD/BricsCAD semantics.

The current layer is where new entities land. Layer 0 is the special base
layer (cannot be renamed or deleted). Standard states: on/off, freeze/thaw,
lock/unlock, plus color and linetype. Everything routes through ezdxf's
layer table so the round-trip stays conservative.

Layer edits go through Commands (undoable), except selecting the current
layer, which is view state, not a document mutation.
"""
from __future__ import annotations

from dataclasses import dataclass

from core.commands import Command
from core.i18n import keywords, tr


# Standard AutoCAD lineweights, hundredths of a millimetre. -3 = Default
# (uses the drawing's default weight), -1 = ByLayer (not valid on a layer).
LINEWEIGHTS = [-3, 0, 5, 9, 13, 15, 18, 20, 25, 30, 35, 40, 50, 53, 60, 70,
               80, 90, 100, 106, 120, 140, 158, 200, 211]


def lineweight_label(value: int) -> str:
    """A lineweight as the interface shows it, translated (the Layers
    panel showed "Default" in English)."""
    if value == -3:
        return tr("Default")
    if value == -2:
        return tr("ByBlock")
    if value == -1:
        return tr("ByLayer")
    return f"{value / 100:.2f} mm"


@dataclass
class LayerInfo:
    name: str
    color: int          # ACI (AutoCAD Color Index)
    linetype: str
    lineweight: int     # hundredths of mm, or -3 Default
    is_on: bool
    is_frozen: bool
    is_locked: bool
    is_current: bool
    plot: bool = True           # no-plot layers still display (official)
    description: str = ""
    in_use: bool = False        # any entity anywhere references it


def placed_entities(document):
    """Every graphic entity the drawing holds: model space, every layout and
    every block definition, plus the ATTRIBs and POLYLINE vertices that live
    on their parent. Not the entity database: an erased entity stays alive
    there for the undo, so "in use" questions asked of it never let go of a
    layer or style emptied by ERASE (#64)."""
    from ezdxf.entities import DXFGraphic

    for block in document.doc.blocks:
        for e in block:
            if not isinstance(e, DXFGraphic):
                continue
            yield e
            kind = e.dxftype()
            if kind == "INSERT":
                yield from e.attribs
            elif kind == "POLYLINE":
                yield from e.vertices


def layers_in_use(document) -> set[str]:
    """Layer names referenced by any entity — every layout AND every block
    definition (AutoCAD's delete guard counts those as referenced too)."""
    # A full walk (~20 ms on a real plan) that the properties toolbar used
    # to repeat on every selection change. Nothing but an EDIT can change
    # the answer, and every edit bumps the revision.
    cached = getattr(document, "_layers_in_use_cache", None)
    if cached is not None and cached[0] == document.revision:
        return cached[1]
    used = {e.dxf.get("layer", "0") for e in placed_entities(document)}
    try:
        document._layers_in_use_cache = (document.revision, used)
    except Exception:
        pass
    return used


def layers_inside_blocks(document) -> set[str]:
    """Layer names carried by entities INSIDE block definitions.

    Turning a layer off can be shown without a regen -- zero the alpha of
    the vertices that belong to that layer's entities -- but only for
    geometry the scene attributes to those entities. What an INSERT draws
    belongs to the INSERT's handle (that is how block content is owned
    since v0.1.3), so a layer that also lives inside a block needs the real
    rebuild to vanish. One cached walk answers which case a layer is.
    """
    from ezdxf.entities import DXFGraphic

    cached = getattr(document, "_layers_in_blocks_cache", None)
    if cached is not None and cached[0] == document.revision:
        return cached[1]
    inside: set[str] = set()
    for block in document.doc.blocks:
        if block.name.lower().startswith(("*model_space", "*paper_space")):
            continue        # a layout's own entities, not block content
        for e in block:
            if e.is_alive and isinstance(e, DXFGraphic):
                name = e.dxf.get("layer", None)
                if name:
                    inside.add(name)
    try:
        document._layers_in_blocks_cache = (document.revision, inside)
    except Exception:
        pass
    return inside


def layer_names_and_colors(document) -> list[tuple[str, int]]:
    """(name, ACI) of every layer, in ``layer_list`` order, WITHOUT the
    in-use scan. The properties toolbar rebuilds its layer control on every
    edit and only draws the name and the colour chip; asking for the full
    snapshot made each edit walk the whole entity database (~130 ms on a
    10 000-entity plan) to compute a flag nothing on that control shows."""
    names = [(layer.dxf.name, abs(layer.dxf.color))
             for layer in document.doc.layers]
    names.sort(key=lambda pair: (pair[0] != "0", pair[0].lower()))
    return names


def layer_list(document) -> list[LayerInfo]:
    """Snapshot of all layers, layer 0 first then alphabetical."""
    current = current_layer_name(document)
    used = layers_in_use(document)
    infos = []
    for layer in document.doc.layers:
        infos.append(LayerInfo(
            name=layer.dxf.name,
            color=abs(layer.dxf.color),      # negative color = layer off
            linetype=layer.dxf.linetype,
            lineweight=layer.dxf.get("lineweight", -3),
            is_on=layer.is_on(),
            is_frozen=layer.is_frozen(),
            is_locked=layer.is_locked(),
            is_current=(layer.dxf.name == current),
            plot=bool(layer.dxf.get("plot", 1)),
            description=layer.description,
            in_use=layer.dxf.name in used,
        ))
    infos.sort(key=lambda i: (i.name != "0", i.name.lower()))
    return infos


def available_linetypes(document) -> list[str]:
    """Linetype names loaded in the document (Continuous always first)."""
    names = [lt.dxf.name for lt in document.doc.linetypes
             if lt.dxf.name not in ("ByBlock", "ByLayer")]
    names.sort(key=lambda n: (n != "Continuous", n.lower()))
    return names


def current_layer_name(document) -> str:
    return document.doc.header.get("$CLAYER", "0")


# -- the current properties new entities are drawn with ------------------------
#
# AutoCAD keeps one of each in the header, and the Properties bar sets them
# when nothing is selected: $CECOLOR (256 = ByLayer), $CELTYPE ("ByLayer"),
# $CELWEIGHT (-1 = ByLayer). Drawing with ByLayer everywhere is the habit the
# layer system rewards, so those are the defaults.
CURRENT_VARS = {"color": "$CECOLOR", "linetype": "$CELTYPE",
                "lineweight": "$CELWEIGHT"}
CURRENT_DEFAULTS = {"color": 256, "linetype": "ByLayer", "lineweight": -1}


def current_property(document, prop: str):
    var = CURRENT_VARS[prop]
    try:
        return document.doc.header[var]
    except Exception:
        return CURRENT_DEFAULTS[prop]


def set_current_property(document, prop: str, value) -> None:
    document.doc.header[CURRENT_VARS[prop]] = value
    document.dirty = True


def set_current_layer(document, name: str) -> None:
    if name in document.doc.layers:
        document.doc.header["$CLAYER"] = name


def unique_layer_name(document, base: str = tr("Layer")) -> str:
    existing = {layer.dxf.name for layer in document.doc.layers}
    i = 1
    while f"{base}{i}" in existing:
        i += 1
    return f"{base}{i}"


# -- commands ------------------------------------------------------------------

class NewLayerCommand(Command):
    """Create a layer. The panel passes the SELECTED layer's properties so
    the new one inherits them (official New Layer behavior)."""

    name = "new layer"

    def __init__(self, layer_name: str, color: int = 7,
                 linetype: str = "Continuous", lineweight: int = -3) -> None:
        self.layer_name = layer_name
        self.color = color
        self.linetype = linetype
        self.lineweight = lineweight

    def do(self, document) -> None:
        if self.layer_name not in document.doc.layers:
            document.doc.layers.add(
                self.layer_name, color=self.color, linetype=self.linetype,
                lineweight=self.lineweight)
        document.dirty = True

    def undo(self, document) -> None:
        if self.layer_name in document.doc.layers:
            document.doc.layers.remove(self.layer_name)
        document.dirty = True


def _owned_objects(entity) -> list:
    """The OBJECTS an entity owns: its extension dictionary and everything
    under it (an AutoCAD layer carries ADSK_XREC_LAYER_RECONCILED there)."""
    found = []
    xdict = getattr(entity, "extension_dict", None)
    if xdict is None or not xdict.has_valid_dictionary:
        return found
    pending = [xdict.dictionary]
    while pending:
        obj = pending.pop()
        found.append(obj)
        if obj.dxftype() == "DICTIONARY":
            pending.extend(v for _key, v in obj.items()
                           if hasattr(v, "dxf") and v.is_alive
                           and v.dxf.get("owner") == obj.dxf.handle)
        nested = getattr(obj, "extension_dict", None)
        if nested is not None and nested.has_valid_dictionary:
            pending.append(nested.dictionary)
    return found


def unhook_table_entry(doc, table, entry) -> list:
    """Take an entry out of its table without destroying it, so that undo
    hooks back the very same object (handle and properties included).
    What it owns leaves the OBJECTS section with it: left behind, it was
    saved as an orphan with an owner that no longer exists. Answers what
    ``rehook_table_entry`` needs. (ezdxf's ``discard`` forgets the handle,
    so each one is kept here: re-added without it, the layer came back as
    another handle, and the groups that listed it lost it.)"""
    owned = [(obj, obj.dxf.handle) for obj in _owned_objects(entry)]
    space = doc.objects.get_entity_space()
    for obj, _handle in owned:
        space.remove(obj)
        doc.entitydb.discard(obj)
    owned.append((entry, entry.dxf.handle))
    table.discard(entry.dxf.name)
    doc.entitydb.discard(entry)
    return owned


def rehook_table_entry(doc, table, entry, owned) -> None:
    space = doc.objects.get_entity_space()
    for obj, handle in owned:         # before the entry: its bind skips them
        obj.dxf.handle = handle
        if obj is entry:
            continue
        doc.entitydb.add(obj)
        space.add(obj)
    if not table.has_entry(entry.dxf.name):
        table.add_entry(entry)


class DeleteLayerCommand(Command):
    name = "delete layer"

    def __init__(self, layer_name: str) -> None:
        self.layer_name = layer_name
        self._layer = None
        self._owned: list = []
        self._groups: list = []

    def do(self, document) -> None:
        # Unhooked, not destroyed (as PURGE does): undo hooks back the very
        # same layer, handle and every property included. A new one lost
        # its lineweight, plot flag and description, and its handle --
        # which is how the layer groups that listed it know it.
        from core.layer_filters import unlist_layers

        table = document.doc.layers
        self._layer = table.get(self.layer_name)
        self._groups = unlist_layers(document, [self._layer.dxf.handle])
        self._owned = unhook_table_entry(document.doc, table, self._layer)
        document.dirty = True

    def undo(self, document) -> None:
        from core.layer_filters import relist_layers

        rehook_table_entry(document.doc, document.doc.layers, self._layer,
                           self._owned)
        relist_layers(document, self._groups)
        document.dirty = True


class RenameLayerCommand(Command):
    name = "rename layer"

    def __init__(self, old_name: str, new_name: str) -> None:
        self.old_name = old_name
        self.new_name = new_name

    def do(self, document) -> None:
        document.doc.layers.get(self.old_name).rename(self.new_name)
        if current_layer_name(document) == self.old_name:
            set_current_layer(document, self.new_name)
        document.layer_names_revision = getattr(
            document, "layer_names_revision", 0) + 1    # what keeps names
        document.dirty = True

    def undo(self, document) -> None:
        document.doc.layers.get(self.new_name).rename(self.old_name)
        if current_layer_name(document) == self.new_name:
            set_current_layer(document, self.old_name)
        document.layer_names_revision = getattr(
            document, "layer_names_revision", 0) + 1    # what keeps names
        document.dirty = True


class LayerPropertyCommand(Command):
    """Set one property (color/linetype/on/frozen/locked) with exact undo."""

    name = "layer property"

    def __init__(self, layer_name: str, prop: str, value) -> None:
        self.layer_name = layer_name
        self.prop = prop
        self.value = value
        self._old = None

    def _apply(self, document, value):
        layer = document.doc.layers.get(self.layer_name)
        if self.prop == "color":
            old = abs(layer.dxf.color)
            layer.color = value          # keeps on/off sign via ezdxf
            return old
        if self.prop == "linetype":
            old = layer.dxf.linetype
            layer.dxf.linetype = value
            return old
        if self.prop == "lineweight":
            old = layer.dxf.get("lineweight", -3)
            layer.dxf.lineweight = value
            return old
        if self.prop == "on":
            old = layer.is_on()
            layer.on() if value else layer.off()
            return old
        if self.prop == "frozen":
            old = layer.is_frozen()
            layer.freeze() if value else layer.thaw()
            return old
        if self.prop == "locked":
            old = layer.is_locked()
            layer.lock() if value else layer.unlock()
            return old
        if self.prop == "plot":
            old = bool(layer.dxf.get("plot", 1))
            layer.dxf.plot = 1 if value else 0
            return old
        if self.prop == "description":
            old = layer.description
            layer.description = value or ""
            return old
        return None

    def do(self, document) -> None:
        self._old = self._apply(document, self.value)
        document.dirty = True

    def undo(self, document) -> None:
        self._apply(document, self._old)
        document.dirty = True


# -- the -LAYER command-line variant (official option set, v0.2 subset) --------

# Accepted spellings per keyword, AutoCAD's capitalization rules
# (Ltype = L, LWeight = LW, LOck = LO, Unlock = U, Description = D).
_LAYER_KEYWORDS = {
    "?": "?",
    "M": "make", "MAKE": "make",
    "S": "set", "SET": "set",
    "N": "new", "NEW": "new",
    "R": "rename", "RENAME": "rename",
    "ON": "on", "OFF": "off",
    "C": "color", "COLOR": "color", "COLOUR": "color",
    "L": "ltype", "LT": "ltype", "LTYPE": "ltype",
    "LW": "lweight", "LWEIGHT": "lweight",
    "P": "plot", "PLOT": "plot",
    "F": "freeze", "FREEZE": "freeze",
    "T": "thaw", "THAW": "thaw",
    "LO": "lock", "LOCK": "lock",
    "U": "unlock", "UNLOCK": "unlock",
    "D": "description", "DESCRIPTION": "description",
}

_COLOR_NAMES = {"RED": 1, "YELLOW": 2, "GREEN": 3, "CYAN": 4, "BLUE": 5,
                "MAGENTA": 6, "WHITE": 7}


def name_matches(name: str, pattern: str) -> bool:
    """One AutoCAD layer-name pattern: ``*``/``?`` wildcards, any case."""
    import fnmatch

    return fnmatch.fnmatchcase(name.lower(), pattern.lower())


def match_layers(document, spec: str) -> list[str]:
    """Resolve an AutoCAD name list: comma-separated, ``*``/``?`` wildcards,
    case-insensitive. Empty spec -> the current layer (the official default)."""
    all_names = [layer.dxf.name for layer in document.doc.layers]
    patterns = [p.strip() for p in spec.split(",") if p.strip()]
    if not patterns:
        return [current_layer_name(document)]
    result: list[str] = []
    for pattern in patterns:
        hits = [n for n in all_names if name_matches(n, pattern)]
        for n in hits:
            if n not in result:
                result.append(n)
    return result


def snap_lineweight(value_mm: float) -> int:
    """Invalid lineweights snap to the nearest fixed value (official)."""
    target = value_mm * 100.0
    return min((w for w in LINEWEIGHTS if w >= 0),
               key=lambda w: abs(w - target))


def make_current(document, name: str, *, execute, echo) -> bool:
    """Make ``name`` the current layer, as -LAYER Set and CLAYER do.

    Refuses a layer that does not exist or is frozen; an off layer is
    turned back on first. Returns whether the current layer changed.
    """
    if name not in document.doc.layers:
        echo(tr('Cannot find layer "{name}".', name=name))
        return False
    layer = document.doc.layers.get(name)
    if layer.is_frozen():
        echo(tr("Cannot make a frozen layer current."))
        return False
    if not layer.is_on():
        execute([LayerPropertyCommand(name, "on", True)])
    set_current_layer(document, name)
    return True


def clayer_command(document, history, *, echo, refresh, args=()):
    """CLAYER: show the current layer and set a new one by name.

    ``CLAYER MUROS`` answers on the same line; bare ``CLAYER`` asks,
    with the current layer as the default (Enter keeps it).
    """
    from core.actions import Prompt

    def execute(commands) -> None:
        for command in commands:
            history.execute(command)

    def on_value(text: str) -> None:
        name = text.strip().strip('"')
        if not name or name == current_layer_name(document):
            return
        if make_current(document, name, execute=execute, echo=echo):
            refresh()

    if args and str(args[0]).strip():
        return on_value(" ".join(str(a) for a in args))
    return Prompt(tr('Enter new value for CLAYER <"{name}">:',
                     name=current_layer_name(document)), on_value)


def layer_command(document, history, *, echo, refresh, args=()):
    """The -LAYER command: official keywords and prompt loop.

    ``refresh`` is the UI callback after edits (panel + viewport). Typed
    arguments ("-LA OFF muros") are consumed as answers to the prompts.
    """
    from core.actions import Prompt
    from core.commands import CompositeCommand

    queue = list(args)

    def step(text, handler):
        if queue:
            return handler(queue.pop(0))
        return Prompt(text, handler)

    def execute(commands) -> None:
        commands = [c for c in commands if c is not None]
        if not commands:
            return
        if len(commands) == 1:
            history.execute(commands[0])
        else:
            history.execute(CompositeCommand("LAYER", commands))
        refresh()

    # The English source is kept, not just its translation: the keyword
    # resolver reads the option list out of it and its rendering, so the
    # Spanish "Inutilizar" answers Freeze exactly as "F" does.
    option_source = ("Enter an option "
                     "[?/Make/Set/New/Rename/ON/OFF/Color/Ltype/LWeight/Plot/"
                     "Freeze/Thaw/LOck/Unlock/Description]:")
    option_text = tr(option_source)

    def loop():
        return step(option_text, on_option)

    def list_layers(_text: str = "") -> None:
        for info in layer_list(document):
            states = []
            states.append(tr("On") if info.is_on else tr("Off"))
            if info.is_frozen:
                states.append(tr("Frozen"))
            if info.is_locked:
                states.append(tr("Locked"))
            echo(f'  "{info.name}"  {"/".join(states)}  '
                 f"{tr('color')} {info.color}  {info.linetype}  "
                 f"{lineweight_label(info.lineweight)}")

    def on_make(text: str):
        name = text.strip()
        if not name:
            return loop()
        if name in document.doc.layers:
            layer = document.doc.layers.get(name)
            if not layer.is_on():
                execute([LayerPropertyCommand(name, "on", True)])
        else:
            execute([NewLayerCommand(name)])
        set_current_layer(document, name)
        refresh()
        return loop()

    def on_set(text: str):
        name = text.strip() or current_layer_name(document)
        if make_current(document, name, execute=execute, echo=echo):
            refresh()
        return loop()

    def on_new(text: str):
        names = [n.strip() for n in text.split(",") if n.strip()]
        execute([NewLayerCommand(n) for n in names
                 if n not in document.doc.layers])
        return loop()

    def on_rename_old(text: str):
        old = text.strip()
        if old not in document.doc.layers:
            echo(tr('Cannot find layer "{name}".', name=old))
            return loop()
        if old == "0":
            echo(tr("Layer 0 cannot be renamed."))
            return loop()

        def on_rename_new(text2: str):
            new = text2.strip()
            if not new or new == old:
                return loop()
            if new in document.doc.layers:
                echo(tr("Layer {name} already exists.", name=new))
                return loop()
            history.execute(RenameLayerCommand(old, new))
            refresh()
            return loop()
        return step(tr("Enter new layer name:"), on_rename_new)

    def state_setter(prop, value, verbing):
        def on_names(text: str):
            commands = []
            for name in match_layers(document, text):
                if name not in document.doc.layers:
                    echo(tr('Cannot find layer "{name}".', name=name))
                    continue
                if prop == "frozen" and value \
                        and name == current_layer_name(document):
                    echo(tr("Cannot freeze the current layer."))
                    continue
                if prop == "on" and not value \
                        and name == current_layer_name(document):
                    echo(tr("The current layer is now off."))
                commands.append(LayerPropertyCommand(name, prop, value))
            execute(commands)
            return loop()
        return step(tr("Enter name list of layer(s) to {verb} <current>:",
                       verb=verbing), on_names)

    def on_color(text: str):
        raw = text.strip()
        if not raw:
            return loop()
        turn_off = raw.startswith("-")
        if turn_off:
            raw = raw[1:].strip()
        aci = _COLOR_NAMES.get(raw.upper())
        if aci is None:
            try:
                aci = int(raw)
            except ValueError:
                aci = None
        if aci is None or not 1 <= aci <= 255:
            echo(tr("Invalid color."))
            return loop()

        def on_names(text2: str):
            commands = []
            for name in match_layers(document, text2):
                if name not in document.doc.layers:
                    echo(tr('Cannot find layer "{name}".', name=name))
                    continue
                commands.append(LayerPropertyCommand(name, "color", aci))
                if turn_off:
                    commands.append(LayerPropertyCommand(name, "on", False))
            execute(commands)
            return loop()
        return step(
            tr("Enter name list of layer(s) for color {n} <current>:", n=aci),
            on_names)

    def on_ltype(text: str):
        lt = text.strip() or "Continuous"
        real = next((n for n in available_linetypes(document)
                     if n.lower() == lt.lower()), None)
        if real is None:
            echo(tr('Linetype "{name}" is not loaded.', name=lt))
            return loop()

        def on_names(text2: str):
            execute([LayerPropertyCommand(n, "linetype", real)
                     for n in match_layers(document, text2)
                     if n in document.doc.layers])
            return loop()
        return step(
            tr("Enter name list of layer(s) for linetype {lt} <current>:",
               lt=real), on_names)

    def on_lweight(text: str):
        raw = text.strip()
        try:
            weight = -3 if not raw else snap_lineweight(float(raw))
        except ValueError:
            echo(tr("Invalid lineweight."))
            return loop()

        def on_names(text2: str):
            execute([LayerPropertyCommand(n, "lineweight", weight)
                     for n in match_layers(document, text2)
                     if n in document.doc.layers])
            return loop()
        return step(
            tr("Enter name list of layer(s) for lineweight {lw} <current>:",
               lw=lineweight_label(weight)), on_names)

    PLOT_PROMPT = "Enter a plotting preference [Plot/No plot] <Plot>:"

    def on_plot(text: str):
        # "No trazar" answers exactly as "N" does.
        key = keywords.match(text, PLOT_PROMPT) or text.strip().upper()
        plot = not (key in ("N", "NO", "NO PLOT", "NOPLOT"))

        def on_names(text2: str):
            execute([LayerPropertyCommand(n, "plot", plot)
                     for n in match_layers(document, text2)
                     if n in document.doc.layers])
            return loop()
        return step(tr("Enter name list of layer(s) <current>:"), on_names)

    def on_description(text: str):
        description = text

        def on_names(text2: str):
            execute([LayerPropertyCommand(n, "description", description)
                     for n in match_layers(document, text2)
                     if n in document.doc.layers])
            return loop()
        return step(tr("Enter name list of layer(s) <current>:"), on_names)

    def on_option(text: str):
        key = text.strip()
        if not key:
            return None                     # Enter exits (official)
        option = _LAYER_KEYWORDS.get(
            keywords.match(key, option_source) or key.upper())
        if option is None:
            echo(tr("Invalid option keyword."))
            return loop()
        if option == "?":
            list_layers()
            return loop()
        if option == "make":
            return step(tr("Enter name for new layer (becomes the current "
                           "layer):"), on_make)
        if option == "set":
            return step(tr("Enter layer name to make current <{name}>:",
                           name=current_layer_name(document)), on_set)
        if option == "new":
            return step(tr("Enter name list for new layer(s):"), on_new)
        if option == "rename":
            return step(tr("Enter layer name to rename:"), on_rename_old)
        if option == "on":
            return state_setter("on", True, tr("turn on"))
        if option == "off":
            return state_setter("on", False, tr("turn off"))
        if option == "freeze":
            return state_setter("frozen", True, tr("freeze"))
        if option == "thaw":
            return state_setter("frozen", False, tr("thaw"))
        if option == "lock":
            return state_setter("locked", True, tr("lock"))
        if option == "unlock":
            return state_setter("locked", False, tr("unlock"))
        if option == "color":
            return step(tr("Enter color name or number (1-255):"), on_color)
        if option == "ltype":
            return step(tr("Enter loaded linetype name <Continuous>:"),
                        on_ltype)
        if option == "lweight":
            return step(tr("Enter lineweight in mm (0.00 - 2.11):"),
                        on_lweight)
        if option == "plot":
            return step(tr(PLOT_PROMPT), on_plot)
        if option == "description":
            return step(tr("Enter description for the layer(s):"),
                        on_description)
        return loop()

    echo(tr('Current layer: "{name}"', name=current_layer_name(document)))
    return loop()
