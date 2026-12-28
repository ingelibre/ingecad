# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The double-clicked drawing prepared by another process (core/ahead.py).

The fork is taken before anything is imported, so each test runs a fresh
interpreter, as the program does. Windows has no fork and spawns the helper;
that kind is tested on Linux too.
"""
import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import ezdxf
import pytest

from formats import dwg_bridge

LINUX = sys.platform.startswith("linux")
pytestmark = pytest.mark.skipif(not LINUX and sys.platform != "win32",
                                reason="no helper there")
needs_linux = pytest.mark.skipif(
    not LINUX, reason="looks in /proc, or replaces a file being read")

ROOT = Path(__file__).resolve().parent.parent
HEAD = """
import json, os, sys, time
from pathlib import Path
from core import ahead
ahead.MIN_CORES = 1
ahead.GRACE_S = 60.0
if os.environ.get("SPAWNED"):               # as on Windows, which has no fork
    ahead._can_fork = lambda: False
    ahead.sys = type("sys", (), dict(vars(sys), platform="win32"))
path = Path(sys.argv[1])
ahead.start(sys.argv[1:])
assert ahead.running()
pid = ahead._helper._pid
"""
LOAD = """
from core.document import Document
from formats import dwg_bridge
def load():
    if path.suffix == ".dwg":
        return dwg_bridge.load_dwg(path)
    return Document.load(path)
"""


@pytest.fixture(params=["forked", "spawned"] if LINUX else ["spawned"])
def run(request, tmp_path):
    temp = tmp_path / "temp"
    temp.mkdir()
    spawned = "1" if request.param == "spawned" else ""

    def go(body, path, **env):
        code = HEAD + LOAD + textwrap.dedent(body)
        done = subprocess.run(
            [sys.executable, "-c", code, str(path)], cwd=ROOT,
            capture_output=True, text=True, timeout=120,
            env={**os.environ, "TMPDIR": str(temp), "TEMP": str(temp),
                 "TMP": str(temp), "PYTHONPATH": str(ROOT),
                 "INGECAD_NO_AHEAD": "", "SPAWNED": spawned,
                 "XDG_CONFIG_HOME": str(tmp_path / "config"), **env})
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout.splitlines()[-1])

    go.temp, go.spawned = temp, spawned
    return go


def _drawing(path, lines=5):
    doc = ezdxf.new("R2000", setup=True)
    for i in range(lines):
        doc.modelspace().add_line((i, 0), (i, 10))
    doc.modelspace().add_text("PLANTA").set_placement((0, 12))
    doc.saveas(path)
    return path


@pytest.fixture(params=["dxf", "dwg"])
def drawing(request, tmp_path):
    dxf = _drawing(tmp_path / "plan.dxf")
    if request.param == "dxf":
        return dxf
    if not dwg_bridge.find_dwg2dxf() or not dwg_bridge.find_dxf2dwg():
        pytest.skip("LibreDWG not available")
    dwg_bridge.dxf_to_dwg(dxf, tmp_path / "plan.dwg")
    return tmp_path / "plan.dwg"


def _left(run):
    return [p.name for p in run.temp.iterdir()]


def test_the_picture_is_the_one_the_regen_makes(run, drawing):
    found = run("""
        dwg_bridge._convert_dwg = lambda p: sys.exit("converted twice")
        document = load()
        picture = ahead.scene(document)
        from render.backend import build_scene
        own = build_scene(document)
        print(json.dumps([
            picture.lines.data.tobytes() == own.lines.data.tobytes(),
            picture.triangles.data.tobytes() == own.triangles.data.tobytes(),
            picture.extents == own.extents, own.lines.vertex_count,
            picture.handle_ranges == own.handle_ranges, ahead.running()]))
        """, drawing)
    assert found[3] >= 10
    assert found[:3] + found[4:] == [True, True, True, True, False]
    assert _left(run) == []


def test_other_display_settings_draw_it_again(run, drawing):
    assert run("""
        document = load()
        from core import window_colors
        window_colors.background = lambda context: "#FFFFFF"
        print(json.dumps(ahead.scene(document) is None))
        """, drawing) is True
    assert _left(run) == []


def test_a_document_that_is_not_the_same_draws_it_again(run, drawing):
    assert run("""
        document = load()
        document.doc.modelspace().add_line((0, 0), (1, 1))
        print(json.dumps(ahead.scene(document) is None))
        """, drawing) is True


@needs_linux
def test_a_file_changed_meanwhile_is_read_as_it_is_now(run, drawing, tmp_path):
    other = _drawing(tmp_path / "other.dxf", lines=9)
    if drawing.suffix == ".dwg":
        dwg_bridge.dxf_to_dwg(other, tmp_path / "other.dwg")
        other = tmp_path / "other.dwg"
    found = run(f"""
        os.replace({str(other)!r}, path)
        document = load()
        print(json.dumps([len(document.doc.modelspace()),
                          ahead.scene(document) is None]))
        """, drawing)
    assert found == [10, True]
    assert _left(run) == []


def test_a_helper_that_dies_leaves_the_usual_way(run, drawing):
    found = run("""
        import signal
        os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))
        document = load()
        print(json.dumps([len(document.doc.modelspace()),
                          ahead.scene(document) is None]))
        """, drawing)
    assert found == [6, True]
    assert _left(run) == []


def test_a_damaged_file_is_reported_by_the_program(run, tmp_path):
    bad = tmp_path / "bad.dxf"
    bad.write_text("this is no drawing")
    assert run("""
        from core.document import DocumentError
        try:
            load()
        except DocumentError:
            print(json.dumps("reported"))
        """, bad) == "reported"
    assert _left(run) == []


@needs_linux
def test_leaving_at_once_leaves_nothing(run, drawing):
    pid = run("print(json.dumps(pid))", drawing)
    assert not Path(f"/proc/{pid}").exists()
    assert _left(run) == []


@needs_linux
def test_a_killed_program_takes_the_helper_along(run, drawing):
    body = HEAD + "print(pid, flush=True); time.sleep(0.3); os.kill(os.getpid(), 9)"
    done = subprocess.run(
        [sys.executable, "-c", body, str(drawing)], cwd=ROOT, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60,
        env={**os.environ, "TMPDIR": str(run.temp), "INGECAD_NO_AHEAD": "",
             "SPAWNED": run.spawned})
    pid = int(done.stdout)
    until = time.monotonic() + 10
    while time.monotonic() < until and (Path(f"/proc/{pid}").exists()
                                        or _left(run)):
        time.sleep(0.05)
    assert not Path(f"/proc/{pid}").exists()
    assert _left(run) == []


def test_when_there_is_nothing_to_prepare(monkeypatch, tmp_path):
    from core import ahead

    monkeypatch.setattr(ahead, "_Helper",
                        lambda path: pytest.fail("forked for nothing"))
    monkeypatch.setattr(ahead, "_Spawned", ahead._Helper)
    monkeypatch.setattr(ahead, "MIN_CORES", 1)
    monkeypatch.setenv("INGECAD_NO_AHEAD", "")
    plan = _drawing(tmp_path / "plan.dxf")
    ahead.start([])
    ahead.start([str(tmp_path / "gone.dwg"), "--verbose"])
    ahead.start(["--mcp", str(plan)])
    monkeypatch.setattr(ahead, "MAX_BYTES", 10)
    ahead.start([str(plan)])
    monkeypatch.setattr(ahead, "MAX_BYTES", 10**9)
    monkeypatch.setenv("INGECAD_NO_AHEAD", "1")
    ahead.start([str(plan)])
    assert not ahead.running()


def test_the_program_starts_it_before_its_imports():
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    assert source.index("ahead.serve(") < source.index("ahead.start(")
    assert source.index("ahead.start(") < source.index("from PySide6")
