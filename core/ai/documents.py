# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Which drawing a call means.

Several IngeCAD windows may serve the bridge and each may hold several
drawings, one per tab, so a call names its drawing: ``document_id``, as
``list_documents`` gives it -- the same word the 3D sibling, IngeTrazo,
uses. The id belongs to the open drawing: saving keeps it; New and Open
make a new one, and a drawing closed and opened again is another. A call
with an id that is no longer open is refused, never sent to whatever is in
front.
"""
from __future__ import annotations

import secrets
import time
from pathlib import Path

from core.ai.tools import ToolError, _absolute, _tool, changing_drawing

#: The longest a tool waits for a drawing to open.
OPEN_SECONDS = 120.0
#: The tools a call may make without naming a drawing.
WINDOW_TOOLS = ("list_documents", "open_document", "new_document")
OPEN_SUFFIXES = (".dxf", ".dwg")

DOCUMENT_ID = {"type": "string",
               "description": "Which open drawing, as list_documents gives "
                              "it. Required when more than one is open."}


def instance_id(host) -> str:
    """This window, among every IngeCAD window of the user."""
    ident = getattr(host, "_ai_instance_id", None)
    if ident is None:
        ident = secrets.token_hex(4)
        host._ai_instance_id = ident
    return ident


def document_id(host, document=None) -> str:
    document = document if document is not None else host.document
    ident = getattr(document, "_ai_document_id", None)
    if ident is None:
        ident = secrets.token_hex(4)
        document._ai_document_id = ident
    return f"{instance_id(host)}:{ident}"


def _sessions(host) -> list:
    """(session, document) of every tab. The tab in front answers with the
    window's own document."""
    current = host.current_session()
    return [(s, host.document if s is current else s.document)
            for s in host.document_sessions()]


def count(host) -> int:
    return len(_sessions(host))


def describe_documents(host) -> list[dict]:
    current = host.current_session()
    out = []
    for session, document in _sessions(host):
        if document is None:
            continue
        out.append({"document_id": document_id(host, document),
                    "instance_id": instance_id(host),
                    "name": document.name,
                    "path": str(document.path) if document.path else None,
                    "dirty": bool(document.dirty),
                    "revision": document.revision,
                    "current": session is current})
    return out


def user_busy(host) -> str:
    """What the user is in the middle of, or ""."""
    tools = host.tools
    if tools.tool is not None:
        return tools.tool.name
    if host.dispatcher.pending_prompt is not None:
        return host.dispatcher.last_command or "a command"
    if tools.grip_hot():
        return "a grip edit"
    editor = getattr(tools, "_mtext_editor", None)
    try:
        if editor is not None and editor.isVisible():
            return "the text editor"
    except RuntimeError:                     # its C++ side is gone
        pass
    return ""


def refuse_if_busy(host) -> None:
    doing = user_busy(host)
    if doing:
        raise ToolError(f"the user is in the middle of {doing}: try again "
                        "when it has ended")


def go_to(host, ident: str) -> None:
    """Bring the drawing ``ident`` to the front of ``host``."""
    for session, document in _sessions(host):
        if document is not None and document_id(host, document) == ident:
            if session is host.current_session():
                return
            refuse_if_busy(host)
            with changing_drawing(host):
                done = host.switch_document(session)
            if not done:
                raise ToolError("that drawing could not be shown")
            return
    raise ToolError(f"no open drawing has the document_id {ident!r}: call "
                    "list_documents and choose again")


# -- the tools -------------------------------------------------------------------

@_tool("list_documents",
       "The open drawings: document_id, name, path, unsaved changes "
       "(dirty), revision, and which is in front. Through MCP, of every "
       "IngeCAD window whose bridge is on. Start here.")
def list_documents(host):
    return {"documents": describe_documents(host)}


def _wait_for_open(host) -> None:
    from PySide6.QtCore import QEventLoop, QTimer

    loop = QEventLoop()
    end = time.monotonic() + OPEN_SECONDS
    timer = QTimer()
    timer.setInterval(20)

    def look():
        if host._open_thread is None or time.monotonic() > end:
            loop.quit()
    timer.timeout.connect(look)
    timer.start()
    look()
    if host._open_thread is not None:
        loop.exec()
    timer.stop()
    if host._open_thread is not None:
        raise ToolError(f"still opening after {OPEN_SECONDS:.0f} s; "
                        "list_documents shows it when it is open")


@_tool("open_document",
       "Open a .dxf or .dwg (absolute path) in a tab of its own; one that "
       "is already open comes to the front. Returns its document_id.",
       {"path": {"type": "string"}}, ["path"])
def open_document(host, path):
    target = _absolute(path)
    if target.suffix.lower() not in OPEN_SUFFIXES:
        raise ToolError("open_document opens .dxf and .dwg")
    if not target.is_file():
        raise ToolError(f"no such file: {target}")
    refuse_if_busy(host)
    if host._open_thread is not None:
        raise ToolError("another drawing is being opened: try again")
    with changing_drawing(host):
        host.open_path(target)
        _wait_for_open(host)
    document = host.document
    if document is None or document.path is None \
            or Path(document.path).resolve() != target.resolve():
        raise ToolError(f"could not open {target}")
    return {"opened": str(target), "document_id": document_id(host)}


@_tool("new_document",
       "A new empty drawing in a tab of its own. Returns its document_id.")
def new_document(host):
    refuse_if_busy(host)
    with changing_drawing(host):
        host.new_document()
    return {"document_id": document_id(host)}
