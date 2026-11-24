# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""run_command: IngeCAD's own commands, typed by the assistant.

The command goes in by the prompt, as the user's does, and its answers one
by one. What keeps it safe is said here and nowhere else:

* :data:`ALLOWED` is a list of names, not of exclusions: a command that is
  not in it -- a new one, a plugin's -- cannot be typed. Nothing in it
  reads or writes a file, runs a program, or changes the program's
  settings.
* An answer is only ever an answer. If the command has ended, the next one
  is refused: it would be read as a command. Transparent commands (a
  leading ``'``) are refused.
* Nothing stays open: a command left waiting is cancelled and undone, and
  whatever would open a dialog or an editor ends the call the same way.
* It is one undo step, and one that erases many objects asks the user.
"""
from __future__ import annotations

from contextlib import contextmanager

from core.ai import documents, quiet, tools as ai
from core.ai.tools import POINT, ToolError, _entities, _space, _tool, _xy

#: every command the assistant may type, under its full English name
ALLOWED = frozenset("""
    LINE CIRCLE ARC PLINE RECTANG POLYGON SPLINE ELLIPSE POINT TEXT XLINE RAY
    DIVIDE MEASURE REVCLOUD DONUT CENTERMARK CENTERLINE -BOUNDARY -HATCH
    ERASE MOVE COPY ROTATE SCALE MIRROR OFFSET TRIM EXTEND FILLET CHAMFER
    STRETCH BREAK JOIN ARRAY ARRAYPATH MATCHPROP CHPROP PEDIT LENGTHEN ALIGN
    EXPLODE DRAWORDER SCALETEXT -OVERKILL
    -BLOCK -INSERT -LAYER LAYISO LAYOFF LAYFRZ LAYLCK LAYULK
    DIMLINEAR DIMALIGNED DIMANGULAR DIMARC DIMBASELINE DIMBREAK DIMCENTER
    DIMCONTINUE DIMDIAMETER DIMJOGGED DIMORDINATE DIMRADIUS DIMSPACE
    DIMTEDIT DIST ID AREA LIST REGEN
""".split())

MAX_INPUTS = 500
MAX_TEXT = 2000
OUTPUT_LIMIT = 6000

#: doors a command opens to the user, which no call can walk through
_DOORS = ("_ask_text", "_ask_choice", "_ask_hatch", "open_mtext_editor",
          "edit_hatch", "edit_attributes", "open_text_editor_for",
          "ask_save_file", "pick_drawing_file")


def _waiting(host) -> bool:
    return host.tools.tool is not None \
        or host.dispatcher.pending_prompt is not None


def _prompt(host) -> str:
    tools = host.tools
    if tools._selecting_for is not None:
        return tools._selection_prompt()
    return tools.current_prompt or host.dispatcher.pending_prompt or ""


def _checked(inputs) -> list:
    if len(inputs) > MAX_INPUTS:
        raise ToolError(f"at most {MAX_INPUTS} inputs")
    out = []
    for item in inputs:
        if isinstance(item, dict):
            if set(item) != {"pick"}:
                raise ToolError('an input is a text or {"pick": [x, y]}')
            out.append(_xy(item["pick"]))
            continue
        if not isinstance(item, str):
            raise ToolError('an input is a text or {"pick": [x, y]}')
        if len(item) > MAX_TEXT or any(ord(c) < 32 for c in item):
            raise ToolError("an input is one line of text")
        if item.strip().startswith("'"):
            raise ToolError("a transparent command cannot be typed")
        out.append(item)
    return out


@contextmanager
def _alone(host, mark: int):
    """The command without the user's hand: no pointer, no dynamic input,
    no dialog, and an Undo option that stops where this call began. Yields
    the list of doors it knocked on."""
    tools, knocked = host.tools, []

    def closed(name):
        def door(*args, **kwargs):
            knocked.append(name)
            raise ToolError("this would open a dialog or an editor")
        return door

    undo = host._cmd_undo

    def undo_here(*args):
        if host.history.depth > mark:
            undo(*args)
    doors = [n for n in _DOORS if hasattr(tools, n)]
    kept = {n: tools.__dict__[n] for n in doors if n in tools.__dict__}
    saved = (tools.dyn_on, tools._cursor, host.dispatcher.last_command)
    had_undo = host.__dict__.get("_cmd_undo")
    tools.dyn_on, tools._cursor, tools.snap_hit = False, None, None
    for name in doors:
        setattr(tools, name, closed(name))
    host._cmd_undo = undo_here
    try:
        with quiet.no_dialogs() as said:
            try:
                yield knocked
            finally:
                knocked.extend(said)
    finally:
        if tools.tool is not None:
            tools.cancel()
        tools.clear_selection()
        host.dispatcher._pending = None
        for name in doors:
            if name in kept:
                setattr(tools, name, kept[name])
            else:
                delattr(tools, name)
        if had_undo is None:
            del host._cmd_undo
        else:
            host._cmd_undo = had_undo
        tools.dyn_on, tools._cursor, host.dispatcher.last_command = saved


def _answer(host, item) -> None:
    tools = host.tools
    if isinstance(item, str):
        if tools.text_capturing():           # TEXT, typed in the drawing
            for char in item:
                tools.text_char(char)
            tools.text_newline()
        else:
            host._on_command_submitted(item)
        return
    tool = tools.tool
    if tool is None or not (tools.in_selection_mode() or tool.entity_picker
                            or tool.accepts_target_windows):
        raise ToolError("the command asks for no object here: type the "
                        "point as text, \"x,y\"")
    tools.on_hover(*item)                    # the pick box, at this zoom
    tools.on_click(*item)
    tools._cursor, tools.snap_hit = None, None


@_tool("run_command",
       "Type an IngeCAD command and its answers, as at the command line. "
       "`inputs` are the answers in order: text (\"0,0\", \"@5<90\", an "
       "option's letter), \"\" for Enter, or {\"pick\": [x, y]} to click an "
       "object where the command asks for one (near enough at the window's "
       "zoom). `handles` are selected "
       "beforehand, so the command takes them without asking. The command "
       "must end with the last input. Allowed: "
       + ", ".join(sorted(ALLOWED)) + ".",
       {"command": {"type": "string", "minLength": 1},
        "inputs": {"type": "array", "maxItems": MAX_INPUTS, "items": {
            "anyOf": [{"type": "string"},
                      {"type": "object", "properties": {"pick": POINT},
                       "required": ["pick"]}]}},
        "handles": {"type": "array", "items": {"type": "string"}}},
       ["command"], mutates=True)
def run_command(host, command, inputs=(), handles=()):
    from core.i18n import tr

    documents.refuse_if_busy(host)
    token = str(command).strip()
    if not token or len(token.split()) != 1 or token.startswith("'"):
        raise ToolError("command is one name; its answers go in inputs")
    name = host.dispatcher.resolve_name(token)
    # asked again under the name that will be typed: an alias may stand on it
    if name not in ALLOWED or host.dispatcher.resolve_name(name) != name:
        raise ToolError(f"{name} cannot be typed by the assistant; allowed: "
                        + ", ".join(sorted(ALLOWED)))
    inputs = _checked(list(inputs or ()))
    entities = _entities(host, handles) if handles else []
    space = _space(host)
    before = {e.dxf.handle for e in space}
    mark = host.history.depth
    host.tools.clear_selection()
    with _alone(host, mark) as knocked:
        if entities:
            host.tools.select_entities(entities)
        host._on_command_submitted(name)
        for number, item in enumerate(inputs, 1):
            if knocked:
                break
            if not _waiting(host):
                raise ToolError(f"{name} ended before input {number} "
                                f"({item!r}); nothing was done")
            _answer(host, item)
        if not knocked and _waiting(host):
            raise ToolError(f"{name} still waits for an answer: "
                            f"{_prompt(host)!r}; nothing was done")
    if knocked:
        raise ToolError(f"{name} would open a dialog ({knocked[0]}); "
                        "nothing was done")
    after = {e.dxf.handle for e in _space(host)}
    lost = len(before) - len(after)
    if lost > ai.ERASE_CONFIRM_ABOVE:
        ai.ask_user(tr("The assistant wants to erase {count} objects.",
                       count=lost))
    host.history.fold(mark, name)
    said = host.command_line.history.toPlainText().rsplit(
        tr("AI: {tool}", tool="run_command"), 1)[-1].strip()
    return {"command": name, "output": said[-OUTPUT_LIMIT:],
            "created": sorted(after - before)[:ai.QUERY_LIMIT],
            "removed": sorted(before - after)[:ai.QUERY_LIMIT]}
