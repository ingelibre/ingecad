# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""run_command: through the window's own prompt, and what it refuses."""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

from core.ai import run_command as rc
from core.ai import tools as ai


@pytest.fixture
def win(qapp, clean_settings):
    from views.main_window import MainWindow

    window = MainWindow()
    window.resize(900, 600)
    window.show()
    window.new_document()
    yield window
    window.tools.cancel()
    window.document.dirty = False
    window.close()


def run(win, command, *inputs, handles=(), confirm=None):
    with ai.Turn(win):
        return ai.call(win, "run_command", {
            "command": command, "inputs": list(inputs),
            "handles": list(handles)}, confirm=confirm)


def refused(win, command, *inputs, **more):
    before = {e.dxf.handle for e in win.document.modelspace()}
    depth, dyn = win.history.depth, win.tools.dyn_on
    answer = run(win, command, *inputs, **more)
    assert "error" in answer, answer
    assert {e.dxf.handle for e in win.document.modelspace()} == before
    assert win.history.depth == depth and not win.history.can_redo
    assert win.tools.tool is None and win.dispatcher.pending_prompt is None
    assert QApplication.activeModalWidget() is None
    assert win.tools.dyn_on == dyn
    assert not set(rc._DOORS) & set(win.tools.__dict__)
    return answer["error"]


def test_line_is_one_undo_step(win):
    win.tools.dyn_on = True          # relative by default for a user: not here
    answer = run(win, "L", "0,0", "10,0", "10,5", "@0,5", "")
    assert len(answer["created"]) == 3 and "error" not in answer
    ends = [tuple(e.dxf.end)[:2] for e in win.document.modelspace()]
    assert ends == [(10, 0), (10, 5), (10, 10)]
    assert win.tools.dyn_on is True and win.history.depth == 1
    win._on_command_submitted("U")
    assert not len(win.document.modelspace())


def test_handles_then_move(win):
    made = run(win, "CIRCLE", "0,0", "2")["created"]
    assert "error" not in run(win, "MOVE", "0,0", "500000,8200000",
                              handles=made)
    (circle,) = win.document.modelspace()
    assert tuple(circle.dxf.center)[:2] == (500000, 8200000)
    assert not win.tools.selection


def test_pick_offset_and_trim(win):
    run(win, "LINE", "0,0", "100,0", "")
    run(win, "LINE", "50,-20", "50,20", "")
    win.viewport.zoom_extents()
    answer = run(win, "TRIM", "", {"pick": [75, 0]}, "")
    assert "error" not in answer, answer
    xs = sorted(p.x for e in win.document.modelspace()
                for p in (e.dxf.start, e.dxf.end) if p.y == 0)
    assert xs == [0, 50]


def test_text_and_block_by_prompt(win):
    answer = run(win, "TEXT", "0,0", "2.5", "0", "PREDIO 1", "MZ A", "")
    assert "error" not in answer, answer
    assert [t.dxf.text for t in win.document.modelspace()] \
        == ["PREDIO 1", "MZ A"]
    answer = run(win, "-BLOCK", "ROTULO", "0,0", "ALL", "")
    assert "error" not in answer and "ROTULO" in win.document.doc.blocks
    answer = run(win, "-INSERT", "ROTULO", "5,5", "", "", "")
    assert "error" not in answer, answer
    assert "output" in answer


@pytest.mark.parametrize("command", [
    "SCRIPT", "APPLOAD", "OPTIONS", "PLUGINS", "MCPSTART", "MCPSTOP", "AI",
    "OPEN", "SAVE", "SAVEAS", "QSAVE", "QUIT", "CLOSE", "DXFOUT", "PLOT",
    "PUBLISH", "WBLOCK", "-WBLOCK", "XATTACH", "IMAGEATTACH", "PDFATTACH",
    "U", "UNDO", "REDO", "MULTIPLE", "PURGE", "-PURGE", "SETVAR", "ATTREQ",
    "UCS", "MTEXT", "HATCH", "INSERT", "BLOCK", "TABLE", "LAYOUT", "_SCRIPT",
    "!rm", "NOTACOMMAND", "LINE 0,0", "'LINE", ""])
def test_not_allowed(win, command):
    refused(win, command)


def test_every_allowed_command_is_one_of_ours(win):
    known = set(win.dispatcher._commands)
    assert rc.ALLOWED <= known
    assert all(win.dispatcher.resolve_name(n) == n for n in rc.ALLOWED)


def test_a_plugin_command_or_a_hijacked_name_is_refused(win):
    ran = []
    win.dispatcher.register("XPLUGIN", lambda *a: ran.append(1))
    assert "cannot be typed" in refused(win, "XPLUGIN")
    win.dispatcher.aliases["LINE"] = "XPLUGIN"
    try:
        refused(win, "L")
        refused(win, "LINE")
    finally:
        del win.dispatcher.aliases["LINE"]
    assert not ran


def test_an_answer_never_becomes_a_command(win):
    ran = []
    win.dispatcher.register("XBAD", lambda *a: ran.append(1))
    error = refused(win, "CIRCLE", "0,0", "2", "XBAD")
    assert "ended before input 3" in error and not ran
    assert "transparent" in refused(win, "LINE", "0,0", "'XBAD", "")
    refused(win, "LINE", "0,0\nXBAD")
    assert not ran


def test_a_command_left_waiting_is_undone(win):
    error = refused(win, "LINE", "0,0", "10,0")
    assert "still waits" in error and "next point" in error


def test_undo_inside_stops_at_the_start_of_the_call(win, monkeypatch):
    first = run(win, "CIRCLE", "0,0", "2")["created"]
    # LINE counts its own segments; a command that does not must stop too
    monkeypatch.setitem(
        win.dispatcher._commands, "REGEN",
        type(win.dispatcher._commands["REGEN"])(lambda *a: win._cmd_undo()))
    run(win, "REGEN")
    assert first[0] in {e.dxf.handle for e in win.document.modelspace()}
    assert "_cmd_undo" not in win.__dict__


def test_a_dialog_or_an_editor_is_refused(win, monkeypatch):
    from PySide6.QtWidgets import QMessageBox


    def handler(*args):
        QMessageBox(QMessageBox.Warning, "x", "no", QMessageBox.Ok, win).exec()
    monkeypatch.setitem(win.dispatcher._commands, "REGEN",
                        type(win.dispatcher._commands["REGEN"])(handler))
    assert "dialog" in refused(win, "REGEN")


def test_every_door_ends_the_call(win, monkeypatch):
    for door in rc._DOORS:
        def handler(*args, door=door):
            try:
                getattr(win.tools, door)()
            except Exception:                # a command that swallows it
                pass
        monkeypatch.setitem(win.dispatcher._commands, "REGEN",
                            type(win.dispatcher._commands["REGEN"])(handler))
        assert "dialog" in refused(win, "REGEN"), door


def test_erasing_many_asks(win):
    points = [f"{i},{i % 2}" for i in range(31)]
    run(win, "LINE", *points, "")
    asked = []
    error = refused(win, "ERASE", "ALL", "",
                    confirm=lambda q: asked.append(q) or False)
    assert "declined" in error and "30" in asked[0]
    refused(win, "ERASE", "ALL", "")              # nobody to ask
    assert len(win.document.modelspace()) == 30
    assert "error" not in run(win, "ERASE", "ALL", "", confirm=lambda q: True)
    assert not len(win.document.modelspace())


def test_the_users_command_is_not_disturbed(win):
    win._on_command_submitted("PLINE")
    answer = run(win, "LINE", "0,0", "1,1", "")
    assert "in the middle of PLINE" in answer["error"]
    assert win.tools.tool.name == "PLINE"


def test_enter_repeats_the_users_last_command_not_the_assistants(win):
    run_first = win.dispatcher.last_command
    run(win, "CIRCLE", "0,0", "2")
    assert win.dispatcher.last_command == run_first


def test_locked_layers_and_unknown_handles(win):
    made = run(win, "CIRCLE", "0,0", "2")["created"]
    win.document.doc.layers.get("0").lock()
    refused(win, "ERASE", handles=made)
    refused(win, "ERASE", handles=["FFFFF"])


def test_expected_revision(win):
    answer = ai.call(win, "run_command", {
        "command": "CIRCLE", "inputs": ["0,0", "1"],
        "expected_revision": 999})
    assert "changed since" in answer["error"]
    assert not len(win.document.modelspace())
