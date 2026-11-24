# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Several windows and several drawings behind one MCP server: every call
goes to the drawing it names, or nowhere.

Through the real sockets: two windows with their bridges on, and the MCP
process's own ``Server`` asking them.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from core.ai import documents
from core.ai import mcp_server
from core.ai import tools as ai

pytestmark = pytest.mark.skipif(sys.platform == "win32",
                                reason="the tests speak to a Unix socket")


@pytest.fixture
def bridge_env(monkeypatch, clean_settings):
    folder = Path(tempfile.mkdtemp(prefix="icmcp", dir="/tmp"))
    monkeypatch.setenv("INGECAD_MCP_SOCKET", str(folder / "s"))
    monkeypatch.setenv("INGECAD_MCP_TOKEN", str(folder / "t"))
    QSettings().setValue("ai/mcp", True)
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture
def windows(qapp, bridge_env):
    from views.main_window import MainWindow

    made = []

    def make():
        win = MainWindow()
        win.resize(900, 600)
        win.show()
        win.new_document()
        made.append(win)
        return win
    yield make
    for win in made:
        for session in win.document_sessions():
            session.document.dirty = False
        win.document.dirty = False
        win.close()


class Client:
    """The MCP process's side, on a thread while the windows run here."""

    def __init__(self):
        self.server = mcp_server.Server(mcp_server.BridgeClient())
        self._id = 0

    def rpc(self, method, params=None, seconds=30.0):
        self._id += 1
        box = []
        message = {"jsonrpc": "2.0", "id": self._id, "method": method,
                   "params": params or {}}
        thread = threading.Thread(
            target=lambda: box.append(self.server.handle(message)), daemon=True)
        thread.start()
        end = time.monotonic() + seconds
        while not box:
            assert time.monotonic() < end, "timed out"
            QApplication.processEvents()
            time.sleep(0.003)
        return box[0]["result"]

    def call(self, tool, **arguments):
        result = self.rpc("tools/call", {"name": tool, "arguments": arguments})
        text = result["content"][0]["text"]
        try:
            return json.loads(text)
        except ValueError:
            return {"error": text}


@pytest.fixture
def client():
    return Client()


def _lines(win):
    return len(win.document.modelspace().query("LINE"))


LINE = {"points": [[0, 0], [10, 0]]}


def test_two_windows_are_listed_and_each_call_goes_to_its_own(
        windows, client, bridge_env):
    a, b = windows(), windows()
    assert a._mcp_bridge is not None and b._mcp_bridge is not None
    listed = client.call("list_documents")["documents"]
    ids = {d["instance_id"]: d["document_id"] for d in listed}
    assert set(ids) == {documents.instance_id(a), documents.instance_id(b)}
    assert "revision" in listed[0] and "dirty" in listed[0]
    # unnamed: refused, and nothing drawn anywhere
    refused = client.call("draw_line", **LINE)
    assert "several IngeCAD windows" in refused["error"]
    assert (_lines(a), _lines(b)) == (0, 0)
    done = client.call("draw_line", document_id=ids[documents.instance_id(b)],
                       **LINE)
    assert done["document_id"] == ids[documents.instance_id(b)]
    assert (_lines(a), _lines(b)) == (0, 1)
    assert len(b.history._undo) == 1
    # the second window's token and socket are the user's alone
    folder = mcp_server.registry_dir()
    assert oct(folder.stat().st_mode & 0o777) == "0o700"
    (token,) = folder.glob("*.token")
    assert oct(token.stat().st_mode & 0o777) == "0o600"
    b._on_command_submitted("MCPSTOP")
    assert not token.exists()
    gone = client.call("draw_line", document_id=ids[documents.instance_id(b)],
                       **LINE)
    assert "list_documents" in gone["error"]
    assert (_lines(a), _lines(b)) == (0, 1)


def test_the_schema_offers_document_id(windows, client):
    windows()
    tools = {t["name"]: t["inputSchema"]["properties"]
             for t in client.rpc("tools/list")["tools"]}
    assert "document_id" in tools["draw_line"]
    assert "instance_id" in tools["open_document"]
    assert "document_id" not in tools["list_documents"]
    # the in-app assistant works on what the user sees
    assert "document_id" not in ai.TOOLS["draw_line"].parameters["properties"]


def test_two_tabs_need_the_id_and_the_call_goes_to_the_named_one(
        windows, client):
    win = windows()
    alone = client.call("draw_line", **LINE)          # as it always worked
    assert "error" not in alone
    first = alone["document_id"]
    second = client.call("new_document")["document_id"]
    assert second != first and len(win.document_sessions()) == 2
    assert "several drawings" in client.call("draw_line", **LINE)["error"]
    assert "error" not in client.call("draw_circle", document_id=first,
                                      center=[0, 0], radius=1)
    assert documents.document_id(win) == first         # the user sees it
    assert [e.dxftype() for e in win.document.modelspace()] == ["LINE", "CIRCLE"]
    assert len(win.history._undo) == 2                 # one step per call


def test_a_stale_id_is_refused_after_the_drawing_closed(windows, client):
    win = windows()
    old = client.call("draw_line", **LINE)["document_id"]
    win.document.dirty = False
    win.close_document()
    assert _lines(win) == 0
    refused = client.call("draw_line", document_id=old, **LINE)
    assert "list_documents" in refused["error"] and _lines(win) == 0


def test_the_user_in_the_middle_of_a_command_is_not_taken_elsewhere(
        windows, client):
    win = windows()
    first = client.call("draw_line", **LINE)["document_id"]
    client.call("new_document")
    here = win.current_session()
    win._on_command_submitted("LINE")
    win._on_command_submitted("0,0")
    refused = client.call("draw_line", document_id=first, **LINE)
    assert "in the middle of LINE" in refused["error"]
    assert win.current_session() is here and win.tools.tool is not None
    assert "in the middle of" in client.call("new_document")["error"]
    win.tools.cancel()


def test_open_document_answers_when_it_is_open(windows, client, tmp_path):
    import ezdxf

    path = tmp_path / "plan.dxf"
    doc = ezdxf.new()
    doc.modelspace().add_circle((500000, 8200000), 5)
    doc.saveas(path)
    win = windows()
    opened = client.call("open_document", path=str(path))
    assert opened["opened"] == str(path)
    assert win.document.path == path
    assert opened["document_id"] == documents.document_id(win)
    found = client.call("query_entities", document_id=opened["document_id"])
    assert found["entities"][0]["center"] == [500000, 8200000]
    assert "error" in client.call("open_document", path="plan.dxf")
    assert "no such file" in client.call(
        "open_document", path=str(tmp_path / "none.dxf"))["error"]


def test_a_broken_file_answers_with_an_error_and_no_dialog(
        windows, client, tmp_path, monkeypatch):
    # the conftest answers QMessageBox.warning by itself: here the real
    # dialog opens, and has to go away without a user
    def warning(parent, title, text, *rest):
        box = QMessageBox(QMessageBox.Warning, title, text,
                          QMessageBox.Ok, parent)
        return box.exec()
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(warning))
    path = tmp_path / "broken.dxf"
    path.write_text("not a drawing")
    win = windows()
    answer = client.call("open_document", path=str(path))
    assert "could not open" in answer["error"]
    assert "broken.dxf" in answer["error"].split("IngeCAD said")[1]
    assert QApplication.activeModalWidget() is None
    assert win.document.path is None


def test_a_turn_that_opens_another_drawing_folds_each_one(windows):
    win = windows()
    first = win.current_session()
    with ai.Turn(win):
        ai.call(win, "draw_line", {"points": [[0, 0], [1, 0], [2, 0]]})
        ai.call(win, "new_document")
        ai.call(win, "draw_line", {"points": [[0, 0], [1, 0], [2, 0], [3, 0]]})
    assert win.current_session() is not first
    assert len(win.history._undo) == 1 and len(first.undo) == 1
    win._on_command_submitted("U")
    assert _lines(win) == 0


def test_a_call_while_a_dialog_is_open_is_refused(windows, client):
    win = windows()
    dialog = QDialog(win)
    dialog.setModal(True)
    dialog.show()
    refused = client.call("draw_line", **LINE)
    assert "dialog" in refused["error"] and _lines(win) == 0
    dialog.reject()
    assert "error" not in client.call("draw_line", **LINE)


def test_a_second_call_during_a_long_one_is_refused(windows, client):
    """A tool that runs its own event loop (opening, saving) must not be
    interrupted by another call over the same drawing."""
    from PySide6.QtCore import QEventLoop

    win = windows()
    second = Client()
    got = {}

    def slow(host):
        loop = QEventLoop()
        QTimer.singleShot(0, lambda: (
            got.update(second.call("draw_line", **LINE)), loop.quit()))
        loop.exec()
        return {"done": True}
    ai._tool("x_slow", "slow")(slow)
    try:
        assert client.call("x_slow")["done"] is True
    finally:
        del ai.TOOLS["x_slow"]
    assert "another call" in got["error"] and _lines(win) == 0


def test_a_tool_that_fails_half_way_leaves_nothing(windows, client):
    from core import actions

    win = windows()

    def half(host):
        host.tools._execute(actions.add_line((0, 0), (1, 0)))
        raise ValueError("no more")
    ai._tool("x_half", "half", mutates=True)(half)
    try:
        answer = client.call("x_half")
    finally:
        del ai.TOOLS["x_half"]
    assert "no more" in answer["error"]
    assert _lines(win) == 0 and not win.history.can_undo \
        and not win.history.can_redo


def test_an_unanswered_question_is_a_no(windows, client, monkeypatch):
    from core.ai import bridge

    monkeypatch.setattr(bridge, "CONFIRM_SECONDS", 0.2)
    win = windows()
    made = client.call("draw_line", points=[[i, i % 2] for i in range(31)])
    answer = client.call("erase_entities", handles=made["created"])
    assert "declined" in answer["error"] and _lines(win) == 30


def test_a_call_that_got_no_answer_is_not_sent_twice(bridge_env):
    """A window that dies half-way: the call may have run, so it is never
    repeated by itself."""
    import socket as sockets

    path = os.environ["INGECAD_MCP_SOCKET"]
    Path(os.environ["INGECAD_MCP_TOKEN"]).write_text("k")
    listener = sockets.socket(sockets.AF_UNIX)
    listener.bind(path)
    listener.listen(5)
    seen = []

    def window():
        while True:
            try:
                conn, _ = listener.accept()
            except OSError:                  # closed: the test is over
                return
            reader = conn.makefile("rb")
            reader.readline()
            conn.sendall(b'{"ok": true, "instance_id": "aaaaaaaa"}\n')
            line = reader.readline()
            if line:
                seen.append(json.loads(line)["call"])
            reader.close()
            conn.close()                     # no answer
    threading.Thread(target=window, daemon=True).start()
    answer = mcp_server.Server(mcp_server.BridgeClient()).handle(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
         "params": {"name": "draw_line", "arguments": LINE}})
    listener.close()
    assert answer["result"]["isError"] is True
    assert "may have run" in answer["result"]["content"][0]["text"]
    assert seen == ["draw_line"]


def test_a_folder_others_can_write_is_not_read(bridge_env, monkeypatch):
    folder = bridge_env / "open"
    folder.mkdir()
    (folder / "deadbeef.token").write_text("x")
    folder.chmod(0o777)
    monkeypatch.setenv("INGECAD_MCP_REGISTRY", str(folder))
    assert mcp_server.window_ids() == []
    folder.chmod(0o700)
    assert mcp_server.window_ids() == ["deadbeef"]
