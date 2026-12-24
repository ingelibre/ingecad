# Plugins — the contract

IngeCAD's core is the classic 2D CAD. Everything a discipline adds
(topography, terrain, water and sewer networks, roads) is a **plugin**: a
folder that, when turned on, adds one menu, its commands and tools, an
optional toolbar and options page, and its own translations — and, when
turned off, removes exactly that. The test suite holds every bundled plugin
to "no trace left" (`tests/test_plugins.py`).

Bundled plugins live in `plugins/<id>/` and ship with the app, on by
default. A plugin's **toolbar is off by default** -- the menu is what a
plugin adds; the user switches the toolbar on in the **extension manager**
("Show this plugin's toolbar"), and the choice is
remembered. A user's own live in `~/.config/IngeCAD/plugins/<id>/`, off
until enabled in the same window (**Tools ▸ Manage extensions…**, command `PLUGINS`).

## The extension center

The **extension manager** (a window of its own, as in IngeTrazo) shows one
tile per plugin -- a picture of it at work, who made it, the version, what
it does and its buttons -- in as many columns as the window's width holds,
with a search box and one button per catalog category. The tiles sit in
three sections: *Included* (the bundled
plugins), *Installed* (the user's own) and *Available* (the catalog). It
reads `catalog.json` and `reviewed.toml` from
`github.com/ingelibre/ingecad-extensions` the first time the window is
opened -- never at start-up -- and keeps the last good copy beside the
plugins folder (`extension-catalog.json`) for when there is no network.
Offline, the installed and included plugins are still listed and managed.

A catalog entry (format 1, the same schema as IngeTrazo's):

```json
{"id": "curvas", "version": "0.3", "author": "...", "author_url": "https://...",
 "license": "GPL-3.0-or-later", "repository": "https://github.com/...",
 "download": "https://github.com/.../curvas-0.3.zip",
 "sha256": "<64 hex digits of the zip>", "ingecad": "0.6.9",
 "tags": ["topography"], "screenshot": null,
 "name": {"en": "...", "es": "...", "pt": "..."},
 "summary": {"en": "...", "es": "...", "pt": "..."}}
```

`ingecad` is the minimum IngeCAD version. `tags` take `topography`,
`civil`, `architecture`, `structures`, `gis`, `import-export`, `drawing`,
`annotation`, `productivity`, `education`, `other`. The `download` is an
HTTPS `.zip` holding **one folder with `__init__.py`** (a GitHub archive's
`<repo>-main/` wrapper is fine), or a single `<id>.py`; it is installed as
`plugins/<id>/` whatever the folder was called, so `PLUGIN.id` must equal
the catalog `id`. Nothing is installed unless the zip hashes to `sha256`,
and an archive with an absolute path, `..`, a drive letter or a symlink is
refused whole. `reviewed.toml` lists `[<id>] sha256 = "..."`: the card
reads **Reviewed** only while the catalog's digest is the one reviewed;
any other version reads **Community** and asks before installing. The id
of a bundled plugin cannot be taken.

The center writes `extension.json` into each folder it installs and
updates or deletes only such folders; a plugin copied by hand is listed
and can be turned on or off, never deleted. Installing turns the plugin on
at once; an update reloads it (its old modules dropped) and keeps it on or
off as it was; uninstalling turns it off, deletes the folder and forgets
its settings. `INGECAD_EXTENSIONS_BASE=file:///path/to/checkout` points
the center at a local copy of the catalog repository, for whoever
maintains it.

### The picture on the tile

A plugin declares its picture by shipping **`screenshot.jpg`** (or
`screenshot.jpeg`, `screenshot.png`; the first found wins,
`core.plugins.SCREENSHOT_FILES`) beside its `__init__.py`. A file, not a
`PluginSpec` field: it is read from disk, never fetched, it shows even when
the plugin cannot be imported, and it travels with the folder in every
package (PyInstaller ships `plugins/` whole as data, the Flatpak copies it
with `cp -a`). Keep it 16:10 and small -- the included ones are 800×500
JPEGs under 150 KB, which the suite checks; the tile shows it cut to
240×150.

A catalog entry without a picture of its own in the zip names one with
`screenshot`: a plain file name (no folder, no `..`) under `screenshots/`
in the catalog repository, fetched the first time its tile is on screen
and kept in `extension-screenshots/` beside the catalog cache, so it still
shows offline. A plugin with neither -- or with one that does not decode --
shows *Preview unavailable*.

## The smallest plugin

`plugins/ejemplo/__init__.py` (the suite's fixture is exactly this file,
under `tests/plugins_fixture/ejemplo/`):

```python
from pathlib import Path
from core.plugins import SEPARATOR, MenuItem, PluginSpec, Submenu, ToolbarItem
from tools.base import Tool


class EchoPointTool(Tool):
    def start(self):
        self.name = "ECHOPT"
        self.prompt("Specify a point to echo:")

    def on_point(self, point):
        self.ctx.echo(f"({point[0]:.3f}, {point[1]:.3f})")
        self.ctx.finish()


def hello(ctx, *args):
    ctx.echo("Hello from the sample plugin")


PLUGIN = PluginSpec(
    id="ejemplo",                      # must equal the folder name
    name="Sample",                     # menu title (translated through the pack)
    version="0.1",
    description="One command, one tool, one alias, one menu.",
    commands={"HELLO": hello},         # handler(ctx, *args)
    tools={"ECHOPT": EchoPointTool},   # a Tool gets a starter command for free
    aliases={"HQ": "HELLO"},
    menu=(MenuItem("Say hello", "HELLO"), SEPARATOR,
          Submenu("Points", (MenuItem("Echo a point", "ECHOPT"),))),
    toolbar=(ToolbarItem("Say hello", "HELLO"),),
    i18n_dir=Path(__file__).parent / "i18n",
)
```

with `i18n/es/ui.json` (`{"Say hello": "Saludar", ...}`) and, optionally,
`i18n/es/commands.json` (`{"HELLO": {"name": "HOLA"}}`).

## What each field means

| field | what the host does with it |
|---|---|
| `commands` | `Dispatcher.register(name, handler)`; the handler receives a `PluginContext` first (`ctx.document`, `ctx.execute(command)`, `ctx.start_tool(name)`, `ctx.echo(text)`), then the typed arguments |
| `tools` | joins the one registry `ToolController.start_tool` reads, counted per plugin so several windows can share it; a name the core or another plugin owns refuses the whole activation |
| `aliases` | added unless the user's `acad.pgp` or the core already answers to the token — an alias always wins over a command name, so a plugin can never take one |
| `menu` | one top-level menu per plugin, between *Modify* and *Tools*; labels go through `tr()` when the menu is built |
| `toolbar` | a `QToolBar` named `plugin_<id>_toolbar`, top area, movable; `SEPARATOR` between buttons as in a menu |
| `options_page` | `callable(dialog, window) -> QWidget` added as a page of Options after the core ones; if the widget has `apply()`, it runs when the window is closed (the core settings apply as they are changed) |
| `i18n_dir` | `<dir>/<lang>/ui.json` strings merge after the app's catalog (the app wins a clash); `<dir>/<lang>/commands.json` adds localized command names, English always kept |
| `requires` | module names; a missing one lists the plugin as *unavailable: needs X* instead of breaking start-up |
| `on_document_open` | `callable(ctx, document)` after a drawing is created or opened |
| `api_version` | the plugin contract level it was written for (default 1); see below |
| `on_regen_done` | `callable(ctx, layout)` when a regenerated drawing is on screen (level 2) |
| `on_selection_changed` | `callable(ctx)` once per new selection; `ctx.selection` has it (level 2) |
| `grip_handlers` | `{"DXFTYPE": handler}`: grips of its own for a type (level 2, below) |
| `input_filters` | `callable(ctx, text, state)` that reads typed input first (level 2, below) |
| `on_before` | `callable(ctx, event) -> str or None` for `"undo"`, `"save"` and `"close"` (a drawing or the window): a text stops it and is shown as the reason (level 2) |
| `on_double_click` | `callable(ctx, entity) -> bool`, asked before the core's own editor for that object; True means the plugin handled it (level 2) |
| `properties_sections` | `callable(ctx, entities) -> [(title, [Row, ...])]`: sections of its own in the Properties panel (level 2, below) |
| `toolbars` | `(ToolbarSpec(id, title, items), ...)`: more bars beside `toolbar`, on and off with it (level 2) |
| `on_paste` | `callable(ctx, mime) -> bool`: a paste (Ctrl+V, PASTECLIP) asks it first with the clipboard's `QMimeData`; True means the plugin placed it (level 2) |
| `on_copy` | `callable(ctx, entities, mime)`: a copy going to the system clipboard; add formats of your own to `mime` (level 2) |
| `ai_tools` | `(AiTool(name, description, handler, properties, required, mutates, confirm_text), ...)`: tools the assistant may call, in IngeCAD and through MCP (level 3, below) |
| `bar_controls` | `(BarControl(id, create, refresh, where), ...)`: controls of its own beside the current layer or on the status bar (level 3, below) |
| `reactors` | objects with `before(document)` and `react(document, state)`: keep derived objects true after any command, in its undo step (level 2, below) |

### A tool's own overlay and preview (level 2)

A plugin's `Tool` subclass may answer, besides `preview_segments(cursor)`:

- `overlay(cursor)` → `{"preview": [...], "chosen": [...], "ghost": [...],
  "points": [...]}`: segments `((x1, y1), (x2, y2))` painted dashed, in the
  selection's colour, or faint; points marked with a small cross;
- `preview_entities(cursor)` → virtual entities (made with
  `ezdxf.entities.factory.new(..., doc=ctx.document.doc)`, never added to
  the drawing) rendered through the real styles as what the click leaves;
- `suppress_selection_highlight = True` to hide the selection's highlight
  while it runs, when the tool shows what it chose itself.

### Function keys for a tool (`Tool.on_key`, level 2)

F4, F5 and F6 are not the core's (`Tool.FREE_KEYS`). While a tool runs,
pressing one calls `tool.on_key("F5")`; return True if the tool used it
(the viewport repaints). Without a running tool the keys do nothing, and
the core's keys (F1-F3, F7-F12) are never offered.

### Tab for a tool's own fields (`Tool.on_tab`)

While a tool runs, Tab and Shift+Tab -- in the command line or over the
canvas -- call `tool.on_tab(text, backwards)` first, with what is typed in
the command line so far (maybe ""). A tool with fields of its own (a
length and an angle, the distances of a temporary dimension) moves to the
next one, fixing the active one to `text` if given, as CAD dynamic input
does. Return True if it used the key: the typed text is consumed and the
preview is rebuilt. The default returns False, and Tab moves the keyboard
focus as before.

### Each step of "Select objects:" (`Tool.on_selection_step`, level 2)

A tool with `wants_selection = True` (or one that called
`ctx.services.request_selection()`) hears `on_selection_step(handles)`, a
frozenset, after every change while the user is still picking: a pick, a
window, Remove (R), Add (A), Undo (U). Enter then calls `on_selection`
as always. The plugin-wide `on_selection_changed` is for the selection
made with no command running.

### Object snaps of a tool's own (`Tool.extra_osnaps`, level 2)

`extra_osnaps()` returns snap keys (`"END"`, `"MID"`, `"INT"`... as in
`core.osnap`) added to the user's running snaps while the tool asks for a
point. A one-shot snap typed or picked (END, INT...) still replaces them
all, and OSNAP off (F3) drops them unless the tool sets
`extra_osnaps_always = True`. A key IngeCAD does not have is ignored.

`LINE` and `PLINE` answer `last_segment_direction()`: the direction in
degrees of the segment drawn last (for PLINE the tangent at the current
vertex, arcs included), or None before the first one. Every other tool
answers None.

### Reading the keyboard first (`input_filters`, level 2)

Each filter is called with what the user typed — `""` for Enter, and
`core.plugins.ESCAPE` for Esc — and an `InputState` (`tool`, the running
tool's name or `""`; `selecting`; `grip_hot`; `prompt`, as shown). It
returns `None` to leave the input alone, a new string to pass on instead
(the history keeps what was typed), or `core.plugins.CONSUMED` to take it
so nothing else runs. Filters run in plugin order; one that raises is
named at the command line and skipped.

### Grips of its own (`grip_handlers`, level 2)

A handler is any object with:

- `grips(entity)` → a list of `(x, y, role)`, or `None` to keep the core's grips;
- `move(entity, index, role, point)` → edits the entity in place and returns
  `True`, or `False` to let the core move that grip. It runs on every mouse
  move while the grip is hot and once more at the drop;
- optionally `drop(ctx, entity, index, role, point)` → a `Command` to run at
  the drop instead (its own undo); `None` keeps the core's.

The core keeps everything around it: the snapshot and the one undo step,
Esc, the object snap and tracking, typed points (`@5,0`), and the other
selected objects whose grips share the spot. The first plugin to register a
type wins; turning the plugin off gives the core's grips back.

### Keeping derived objects true (`reactors`, level 2)

A plugin whose objects depend on others (an opening on its wall, a tag on
its point) cannot own every command that moves them. A reactor is told
around each command recorded in the history, the same way the associative
dimensions are:

```python
class OpeningsFollowWalls:
    def before(self, document):
        # what to compare afterwards, or None when nothing is watched
        # (then the command costs this reactor nothing more)
        return {h: wall_geometry(document, h) for h in watched_walls(document)}

    def react(self, document, state):
        # a Command NOT yet done, or None; IngeCAD calls its do()
        changed = [h for h, g in state.items()
                   if wall_geometry(document, h) != g]
        return RebuildOpenings(changed) if changed else None

PLUGIN = PluginSpec(id="mi_disciplina", name="...",
                    reactors=(OpeningsFollowWalls(),))
```

The returned command joins the undo step of the command that caused it: one
U undoes both, REDO and a folded script (`transaction`) replay both.
`before` runs before every command, so keep it cheap: return None as soon
as the drawing has nothing of yours. A reactor that raises is logged and
skipped; the user's command still stands.

### Geometry the user edits only with its source (`ctx.mark_derived`, level 3)

A reactor keeps derived objects true after a command; it cannot stop the
user from dragging a grip on one line of a wall outline, which the
plugin's next rebuild then silently puts back. Mark that geometry as
derived (`core/derived.py`):

```python
with ctx.transaction("Wall"):
    ctx.execute(AddWall(...))                  # the object the data lives in
    ctx.mark_owner([axis], key=wall_id, plugin_id="walls")
    ctx.mark_derived(outline_lines, key=wall_id, plugin_id="walls")
    ctx.mark_derived([preview], plugin_id="walls")   # no key: display only
```

| mark | what the user can do with it |
|---|---|
| owner (`key`) | anything, as with any entity |
| derived (`key`) | MOVE, COPY, ROTATE, ERASE, Delete... only in the same set as an owner of its key (a selectable GROUP of owner and lines does it); alone it is refused like an object on a locked layer, with the reason echoed. It never shows grips |
| derived, no key | nothing: it is not picked (a click passes through), windows and Ctrl+A skip it |

The marks are XDATA under the APPID `INGECAD_DERIVED`, so they are saved
with the drawing and copied with the entities: a copied owner and its
copied lines stay together without translating handles. The plugin itself
is never restricted. Read-only commands (LIST, distances) see derived
geometry as usual, and the assistant's tools refuse it like a locked layer.
Inside a command of its own, a plugin marks the entities it creates with
`derived.mark_owner(entity, key, plugin)` and
`derived.mark_derived(entity, key, plugin)` instead.

**The marks bind only while the plugin that made them is on.** Each one
names its plugin (`plugin_id`): with that plugin off, uninstalled, or
missing in the IngeCAD that opens the drawing, the lines are ordinary ones
again, so a plugin that is off leaves nothing locked. A mark that names no
plugin binds nothing. A derived line whose owner is no longer in the
drawing (the user erased it) is free too.

Not covered yet: commands that take ONE object by a pick (TRIM, EXTEND,
BREAK, FILLET...) do not check the mark, and building a selection click by
click checks each click on its own, not the set it adds to.
### Tools for the assistant (`ai_tools`, level 3)

The assistant (docs/ai.md) reads and changes the drawing through a
catalogue of tools. A plugin adds its own, so a model can ask for what the
plugin keeps instead of guessing it from lines:

```python
from core.ai.tools import ToolError
from core.plugins import AiTool

def list_points(ctx, layer="TOPO-PUNTOS"):
    return {"points": [...]}                   # a dict, sent back as JSON

def renumber(ctx, start):
    if start < 1:
        raise ToolError("start must be 1 or more")   # the model reads it
    ctx.execute(RenumberPoints(start))         # Commands, as always
    return {"renumbered": n}

PLUGIN = PluginSpec(id="topografia", name="...", api_version=3, ai_tools=(
    AiTool("topografia_list_points", "The survey points.", list_points,
           {"layer": {"type": "string"}}),
    AiTool("topografia_renumber", "Renumber the points.", renumber,
           {"start": {"type": "integer"}}, ("start",), mutates=True),
))
```

- A name starts with the plugin's id and `_`, in lowercase letters, digits
  and underscores, and must be new; otherwise the plugin does not activate.
- The handler receives a `PluginContext` and the arguments. A tool that
  changes the drawing sets `mutates`: it gets `expected_revision` and its
  changes join the assistant's one undo step, as the core's do.
  `confirm_text(ctx, args)` returns a question for the user before
  something U cannot take back.
- Change the drawing only through `ctx.execute` (Commands, so U takes it
  back), and give `confirm_text` to anything destructive: a text inside a
  colleague's drawing can talk a model into calling a tool.
- An exception in the handler, or a result that is not a JSON object,
  reaches the model as `{"error": ...}` (and the log), never the window.
- The tools are added on activation and removed on deactivation. Through
  MCP, `tools/list` asks the open window, so a client sees them while
  IngeCAD is open with the plugin on.

### Sections in the Properties panel (`properties_sections`, level 2)

```python
from core.plugins import Row

def sections(ctx, entities):
    if not all(is_my_point(e) for e in entities):
        return []
    return [("Survey", [
        Row("Code", "str", get=my_code, apply_each=set_my_code),
        Row("Elevation", "num", get=my_z, apply=set_all_z),
        Row("Source", "ro", get=my_source),
    ])]
```

The core's sections come first, then each active plugin's, for whatever is
selected. `get(entity)` is shown once when the selection agrees and as
*varies* when not. `apply(value)` writes the whole selection; with
`apply_each(entity, value)` instead the panel calls it once per object, all
of it one undo step, which is how a row takes an operation on each
object's own value (`"*0.9"` in a `"str"` row). A `"num"` row receives a
float and accepts a decimal comma. Do not add the type's core section
again: it is already there.

### More than one toolbar (`toolbars`, level 2)

```python
from core.plugins import ToolbarItem, ToolbarSpec

PLUGIN = PluginSpec(
    id="mi_disciplina", name="...",
    toolbar=(ToolbarItem("Point", "MYPOINT"),),
    toolbars=(ToolbarSpec("data", "Survey data", (
        ToolbarItem("Import", "MYIMPORT", key="import"),
        SEPARATOR,
        ToolbarItem("Table", "MYTABLE"))),))
```

All of a plugin's bars come and go together with its toolbar setting (the
extension manager; off by default). Hiding the main bar from the
right-click list turns that setting off; hiding one of the `toolbars` hides
only that bar, and it is remembered. Each button's QAction carries the
`plugin_key` property (`key`, or the command when none is given), and
`ctx.toolbar(plugin_id)` / `ctx.toolbar(plugin_id, "data")` return the bar
on screen, or None while the bars are off. Never reach the window's own
attributes for them.

### Controls beside the current layer (`bar_controls`, level 3)

A state that qualifies the current layer -- the current level of a
building, the zone of a survey -- belongs beside it, not on a toolbar of
the plugin's own across the window. A `BarControl` puts a widget there,
or on the status bar:

```python
from PySide6.QtWidgets import QComboBox
from core.plugins import BarControl

def make_level_combo(ctx):
    combo = QComboBox()
    combo.activated.connect(lambda i: ctx.run_command("LEVEL", combo.itemText(i)))
    return combo

def show_levels(ctx, combo):
    combo.clear()
    combo.addItems(levels_of(ctx.document))     # read from the drawing

PLUGIN = PluginSpec(id="arquitectura", name="...", api_version=3, bar_controls=(
    BarControl("level", make_level_combo, show_levels),             # beside the layer
    BarControl("units", make_units_label, show_units, where="status"),
))
```

- `create(ctx)` runs once, on activation; the host owns the widget and
  deletes it on deactivation, leaving the bars as they were.
- `refresh(ctx, widget)` runs with every refresh of the Properties bar: a
  drawing opened or switched to, the selection or the layers changed, the
  language changed. Read the state from the drawing there; keep none of
  your own. A refresh that raises is logged and the bar goes on.
- Controls beside the layer line up after the current-layer combo, in the
  order plugins were activated. `ctx.bar_control(plugin_id, id)` returns a
  widget.
- A control that cannot be made, a `where` other than `"layer"` or
  `"status"`, or a repeated `id` keeps the plugin from activating, with
  nothing left behind.

### Setting up and taking down (`on_activate`, `on_deactivate`, level 3)

Everything a spec declares is registered when the plugin is turned on and
removed when it is turned off. What a plugin sets up by itself -- a class
it patches, a timer, a file watcher -- it takes down in `on_deactivate(ctx)`
and puts back in `on_activate(ctx)`: a module is imported once per
program, so set up at import time it would not come back when the plugin
is turned on again without a restart.

```python
def _on(ctx):
    MoveTool.on_point = _my_on_point

def _off(ctx):
    MoveTool.on_point = _original_on_point

PLUGIN = PluginSpec(id="walls", ..., api_version=3,
                    on_activate=_on, on_deactivate=_off)
```

They run once per program, not per window: `on_activate` when the first
window turns the plugin on (after its commands, tools and reactors are
registered), `on_deactivate` when the last one turns it off (before they
are removed). A failing `on_activate` leaves the plugin off; a failing
`on_deactivate` is reported on the command line and the rest is removed
all the same. Patching the core is still the last resort: `reactors`,
`on_before`, `input_filters`, `on_paste` and `on_copy` cover most needs
without it.

### What the context answers (level 2)

A plugin never reads the window's private attributes: they change from one
release to the next. It asks the `PluginContext` instead.

| member | answers |
|---|---|
| `ctx.run_command(*answers)` | types each answer at the command line, as the user would |
| `ctx.active_layout` | `"Model"` or the name of the layout tab in view |
| `ctx.selection` | the selected entities |
| `ctx.select(entities)` | makes them the selection through the same filter as a pick (a locked layer's stay out); returns how many |
| `ctx.pick_tolerance` | the pickbox's half-size in drawing units at the current zoom |
| `ctx.redraw(entities=None)` | shows those entities again with their current look, no regen; with none, repaints |
| `ctx.regen()` | REGEN in the background; `on_regen_done` hears when it is in view |
| `with ctx.transaction(name):` | the commands executed inside are one undo step called `name`; if the block raises, they are undone and the error goes on |
| `ctx.mark()` / `ctx.fold_since(mark, name)` / `ctx.undo_to(mark)` | the same by hand: where the history stands, fold what came after into one step, or take it all back with nothing left to redo |
| `ctx.mark_owner(entities, key, plugin_id=)` / `ctx.mark_derived(entities, key=None, plugin_id=)` / `ctx.unmark_derived(entities)` | geometry the user edits only with its source, one undo step each (level 3, above) |
| `ctx.bar_control(plugin_id, id)` | a plugin's control beside the current layer or on the status bar, or None (level 3) |

## Contract levels (`api_version`)

`core.plugins.API_VERSION` is the level of the contract this IngeCAD offers.
A plugin sets `api_version` to the level whose hooks it uses. If that is
higher than the running IngeCAD offers, the plugin is not imported half-way:
the extension center lists it as *unavailable: needs plugin API N; this
IngeCAD offers M. Update IngeCAD.* A level is never taken back, so a plugin
written for level 1 keeps working on every later IngeCAD.

| level | IngeCAD | what it added |
|---|---|---|
| 1 | 0.5 | the fields above up to `on_document_open`; `ctx.document`, `execute`, `start_tool`, `echo` |
| 2 | 0.8 | `api_version`, `on_regen_done`, `on_selection_changed`, `grip_handlers`, `input_filters`, `on_before`, `on_double_click`, `reactors`, `properties_sections` with `Row`, `toolbars` with `ToolbarSpec`, `on_paste`, `on_copy`, `ToolbarItem.key`, the tool's `overlay`, `preview_entities`, `on_key`, `extra_osnaps`, `extra_osnaps_always`, `last_segment_direction`, `on_selection_step` and `suppress_selection_highlight`, and the context's `toolbar`, `run_command`, `active_layout`, `selection`, `select`, `pick_tolerance`, `redraw`, `regen`, `transaction`, `mark`, `fold_since`, `undo_to` |
| 3 | next | `ai_tools` with `AiTool`, `bar_controls` with `BarControl`, `on_activate`, `on_deactivate`, and the context's `mark_owner`, `mark_derived`, `unmark_derived` (`core/derived.py`) and `bar_control` |

## The rules a plugin lives by

They are the project's own, not extra ones:

1. **Every mutation is a `Command`** with an exact undo, and every operation
   is a headless action (`plugins/<id>/actions.py`, same shape as
   `core/actions.py`). Tools are thin shells over actions.
2. **The ezdxf document is the model.** A plugin writes plain DXF entities
   in named layers; what it must remember (which 3DFACEs form one surface,
   which UTM zone the drawing is in) goes into XDATA. The bundled plugins
   write under the `INGECAD` APPID (`core/xdata.py`); a third-party plugin
   registers its own, `ensure_appid(doc, "MYPLUGIN")`, and never writes
   under `INGECAD`: `set_xdata` replaces everything under an APPID, so it
   would wipe the survey and terrain tags of the same entity. Drawing-wide
   data goes in the root dictionary, under the plugin's own name too (the
   `INGECAD` one holds the core's georeference). What several plugins need to agree on
   lives in the core, once: the drawing's UTM zone, hemisphere and datum (or
   its EPSG coordinate system) are
   `core/georef.py` (`read_georef`, `SetGeorefCommand`), declared by the
   Terrain plugin's GEOREF and read by Topography's reports. The drawing
   opens in any CAD without IngeCAD.
3. **Typed is English, read is translated.** Command names are English with
   additive localized names; menus and prompts go through `tr()`. The
   coverage test (`tests/test_i18n_coverage.py`) checks each bundled
   plugin's `i18n/<lang>/ui.json` against the plugin's own sources.
4. **Heavy imports are deferred** to the first command; the spec module
   itself imports nothing expensive, so start-up does not pay for a plugin.
5. **Tests live in `tests/test_<id>_*.py`**, next to everything else the
   suite runs (`pytest tests/` is what CI executes), and drive the tools
   headless the way `tests/test_topografia_points.py` does.

## The interface theme

The interface is dark unless the user chose the light theme (Options >
Display > Interface theme), and it changes live. The drawing area is not part
of it: anything a plugin draws on the canvas goes by the canvas, not by this.

- **Dialogs, pages and panels** made of ordinary widgets need nothing: they
  draw with the application palette. Do not set a fixed colour; where one is
  needed, `palette(text)`, `palette(base)`, `palette(mid)`... in a style sheet
  follow the theme by themselves.
- **Icons** (`icon=` of a menu or toolbar entry) are drawn for the dark
  toolbar. On the light one IngeCAD uses `star-light.svg` next to `star.svg`
  if you ship it; without it, an icon that would be lost there (most of it
  nearly white) gets its pale pixels darkened, and any other is shown as it
  is. A mid-tone icon with a contrast of 3:1 on both `#2d2d30` and `#f2f3f5`
  needs neither.
- **To know the theme**, `from views import theme`: `theme.is_dark()`,
  `theme.color("icon")` (the ink of the icons), `theme.color("icon_accent")`,
  `theme.color("note")`. `theme.style(widget, "QLabel { color: @note; }")`
  sets a style sheet that follows the theme. A `QWidget` subclass with a
  `theme_changed()` method has it called after each change.

## Checking an install

`ingecad --check` (or `python main.py --check`) lists the plugins found and
names any bundled one that cannot run — the same silent-loss check the
language packs get.

## Scripts: APPLOAD and SCRIPT

Not everything deserves a plugin. A one-off job -- number two hundred points,
draw a grid, rename layers -- is a **Python file** run with `APPLOAD` (alias
`AP`, Tools > Load Application...). It runs once, right away, with this in
scope:

| name | what it is |
|---|---|
| `actions` | `core.actions`: every headless command (`add_line`, `add_circle`, `TransformCommand`, ...) |
| `execute(cmd)` | run a Command through the history: undoable |
| `command("LINE")` | type something at the command line |
| `document`, `doc`, `msp` | the open drawing, its ezdxf `Drawing`, its modelspace |
| `echo(text)` | write to the command window |
| `ezdxf` | the library itself, for anything `actions` does not cover |

Everything the file executes is folded into **one undo step** named after the
file. A worked example, `grid.py`:

```python
for i in range(11):
    execute(actions.add_line((0, i * 10), (100, i * 10)))
    execute(actions.add_line((i * 10, 0), (i * 10, 100)))
echo("grid drawn")
```

If the script raises, what it did before the error stays (undoable) and the
last line of the traceback is echoed.

`SCRIPT` (alias `SCR`, Tools > Run Script...) runs an AutoCAD `.scr`: one
command-line entry per line, a blank line is Enter, `DELAY 500` waits half a
second, `RSCRIPT` repeats from the top, `;` starts a comment. The script that
worked in AutoCAD works here as long as its commands exist in IngeCAD.

## Worked examples for a plugin

**A command with prompts.** A tool is a `tools.base.Tool` subclass; its
prompts take AutoCAD's wording with the English option letters, and every
mutation goes through `ctx.execute`:

```python
from tools.base import Tool
from core import actions

class Star(Tool):
    name = "STAR"

    def on_start(self):
        self.prompt("Specify center point:")

    def on_point(self, p):
        if self.last_point is None:
            self.last_point = p
            self.prompt("Specify radius or [Points] <5>:")
        else:
            r = ((p[0] - self.last_point[0]) ** 2 + (p[1] - self.last_point[1]) ** 2) ** 0.5
            self.ctx.execute(actions.add_polygon(self.last_point, r, 5))   # one undo step
            self.ctx.finish()
```

Register it in the spec: `tools={"STAR": Star}`, `aliases={"ST": "STAR"}`.

**A menu and a toolbar.** Labels are English and translated through the
plugin's own `i18n/<lang>/ui.json`:

```python
PLUGIN = PluginSpec(
    id="stars", name="Stars", version="0.1",
    tools={"STAR": Star},
    menu=(MenuItem("Star", "STAR"), SEPARATOR,
          Submenu("More", (MenuItem("Big star", "STAR"),))),
    toolbar=(ToolbarItem("Star", "STAR", icon=Path(__file__).parent / "star.svg"),),
)
```

The toolbar is off by default (View > Toolbars turns it on); turning the
plugin off removes the menu, the toolbar, the commands and the aliases, and
`tests/test_plugins.py` holds every bundled plugin to that.
