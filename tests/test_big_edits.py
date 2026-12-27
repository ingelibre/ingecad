# SPDX-License-Identifier: GPL-3.0-or-later
"""Edits of thousands of objects are shown at once, and shown right."""
import math
import time

import numpy as np
import pytest
from ezdxf.math import Matrix44

from core import actions, aside
from views.big_edits import similarity

N = 2100          # past BIG_EDIT


def _settle(qapp, win, timeout=60.0):
    tools = win.tools
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        qapp.processEvents()
        if not (win._regen_worker or tools._warmers
                or tools.big_edits.warming_soon() or win.viewport._scene is None
                or tools._regen_timer.isActive() or tools._merge_timer.isActive()):
            return
        time.sleep(0.002)
    raise AssertionError("never settled")


@pytest.fixture
def plan(qapp, monkeypatch):
    from views.main_window import MainWindow

    win = MainWindow()
    monkeypatch.setattr(win, "maybe_save_changes", lambda: True)
    win.show()
    win.new_document()
    msp = win.document.modelspace()
    for i in range(N):
        msp.add_line((i % 60, i // 60), (i % 60 + 0.5, i // 60 + 0.3),
                     dxfattribs={"lineweight": 50 if i % 7 == 0 else -1})
    dim = msp.add_linear_dim(base=(0, -5), p1=(0, 0), p2=(20, 0))
    dim.render()
    win.regen_in_memory()
    _settle(qapp, win)
    # drawn behind the window's back: what the caches know predates it
    win.tools.index.invalidate()
    win.tools.snap_engine.invalidate()
    win.tools.index.pick((0, 0), 1.0)
    win.tools.snap_engine.find((0, 0), 1.0)
    # counted: a full regen or a one-by-one redraw is what must not happen
    calls = []
    monkeypatch.setattr(win, "regen_in_background",
                        lambda *a, **k: calls.append("background"))
    monkeypatch.setattr(win, "regen_in_memory",
                        lambda *a, **k: calls.append("memory"))
    win.regens = calls
    yield win
    win.close()


def _entities(win):
    return list(win.document.doc.modelspace())


def _shown(viewport):
    """Every visible vertex of the canvas in drawing coordinates, sorted."""
    rows = []

    def add(scene, place=(0.0, 0.0, 0.0, 1.0)):
        if scene is None:
            return
        dx, dy, angle, factor = place
        c = math.cos(math.radians(angle)) * factor
        s = math.sin(math.radians(angle)) * factor
        for name in ("lines", "thick", "triangles", "points"):
            data = getattr(scene, name).data
            pos = data["pos"][data["rgba"][:, 3] > 0].astype(float)
            rows.append(np.c_[pos[:, 0] * c - pos[:, 1] * s + dx + scene.origin[0],
                              pos[:, 0] * s + pos[:, 1] * c + dy + scene.origin[1]])

    add(viewport._scene)
    for group in viewport._stamps:
        for place in group["offsets"].values():
            add(group["scene"], place)
    add(viewport._overlay_scene)
    points = np.vstack(rows)
    return points


def _same_picture(win):
    from render.backend import build_scene

    shown = _shown(win.viewport)

    class Fresh:
        _scene = build_scene(win.document, "Model")
        _stamps = ()
        _overlay_scene = None

    fresh = _shown(Fresh)
    assert len(shown) == len(fresh)
    if not len(fresh):
        return
    # every vertex of either has one of the other beside it
    def cells(points, a=0, b=0):
        cell = np.floor(points / 0.02).astype(np.int64) + (a, b)
        return cell[:, 0] * 1_000_003 + cell[:, 1]
    for one, other in ((shown, fresh), (fresh, shown)):
        near = np.concatenate([cells(other, a, b)
                               for a in (-1, 0, 1) for b in (-1, 0, 1)])
        assert np.isin(cells(one), near).all()


def _commands(win):
    everything = _entities(win)
    return {
        "erase": lambda: actions.EraseCommand(everything),
        "move": lambda: actions.TransformCommand(
            "MOVE", everything, Matrix44.translate(30, 7, 0)),
        "rotate": lambda: actions.rotate_entities(everything, (10.0, 4.0), 33.0),
        "scale": lambda: actions.scale_entities(everything, (10.0, 4.0), 1.5),
        "copy": lambda: actions.CopyEntitiesCommand(
            everything, Matrix44.translate(100, 7, 0)),
    }


@pytest.mark.parametrize("name", ["erase", "move", "rotate", "scale", "copy"])
def test_a_big_edit_its_undo_and_redo_show_at_once(qapp, plan, name):
    win = plan
    win.tools._execute(_commands(win)[name]())
    _same_picture(win)
    for step in (win._cmd_undo, win._cmd_redo, win._cmd_undo):
        step()
        _same_picture(win)
    assert win.regens == []


@pytest.mark.parametrize("name", ["erase", "move", "rotate", "copy"])
def test_undo_shows_at_once_after_the_scene_was_redrawn(
        qapp, plan, name, monkeypatch):
    win = plan
    win.tools._execute(_commands(win)[name]())
    with monkeypatch.context() as real:
        real.delattr(win, "regen_in_memory")      # the merge, for real
        win.regen_in_memory()
        _settle(qapp, win)
    _same_picture(win)
    for step in (win._cmd_undo, win._cmd_redo, win._cmd_undo):
        step()
        _same_picture(win)
    assert "background" not in win.regens


def test_the_caches_follow_a_turn_and_an_undone_erase(qapp, plan):
    win, tools = plan, plan.tools
    line = _entities(win)[0]
    handle = line.dxf.handle
    tools._execute(actions.EraseCommand(_entities(win)))
    assert tools.index.pick((0.25, 0.15), 0.05) is None
    win._cmd_undo()
    assert not tools.index._dirty and not tools.snap_engine._dirty
    assert tools.index.pick((0.25, 0.15), 0.05) == handle
    assert tools.snap_engine.find((0.01, 0.01), 0.1) is not None
    tools._execute(actions.rotate_entities(_entities(win), (0.0, 0.0), 90.0))
    _settle(qapp, win)
    assert tools.index.pick((-0.15, 0.25), 0.05) == handle


def test_the_cursor_waits_for_the_caches_of_a_turn(qapp, plan, monkeypatch):
    """From the edit to the new caches nothing builds them on the GUI thread."""
    monkeypatch.setattr("views.tool_controller.WARM_GUARD", 100)
    tools = plan.tools
    tools._execute(_commands(plan)["rotate"]())
    assert not tools._warmers and tools.caches_warming()
    _settle(qapp, plan)
    assert not tools.caches_warming() and not tools.snap_engine._dirty


def test_a_typed_move_never_empties_the_canvas(qapp, plan):
    """The base copies hide; their picture must be there the same instant,
    without waiting for the drag's worker."""
    win, tools = plan, plan.tools
    tools._execute(_commands(win)["move"]())
    assert win.viewport._stamps and not tools._pending_stamps
    assert not tools._ghost_workers


def test_a_drag_starts_with_its_picture(qapp, plan):
    tools = plan.tools
    tools.selection = {e.dxf.handle for e in _entities(plan)}
    tools.start_tool("MOVE")
    tools.on_click(0, 0)
    tools.on_hover(5, 5, 0.01)
    assert tools._ghost_on and not tools._ghost_workers
    tools.on_click(50, 0)
    _same_picture(plan)


def test_an_edit_after_a_big_turn_is_shown_right(qapp, plan):
    win, tools = plan, plan.tools
    tools._execute(_commands(win)["rotate"]())
    victim = _entities(win)[3]
    tools._execute(actions.EraseCommand([victim]))
    _same_picture(win)
    win._cmd_undo()
    _same_picture(win)


def test_a_rotation_checks_the_dimension_blocks_once(qapp, plan, monkeypatch):
    msp = plan.document.modelspace()
    for i in range(6):
        msp.add_linear_dim(base=(0, -9 - i), p1=(0, 0), p2=(9, 0)).render()
    seen = []
    real = actions.drop_unreferenced_dim_blocks
    monkeypatch.setattr(actions, "drop_unreferenced_dim_blocks",
                        lambda doc, names: (seen.append(set(names)),
                                            real(doc, names))[1])
    before = {e.dxf.geometry for e in msp.query("DIMENSION")}
    actions.rotate_entities(_entities(plan), (0, 0), 30.0).do(plan.document)
    assert len(seen) == 1
    after = {e.dxf.geometry for e in msp.query("DIMENSION")}
    blocks = plan.document.doc.blocks
    assert all(name in blocks for name in after)
    assert not any(name in blocks for name in before - after)


def test_similarity_tells_a_turn_from_a_mirror():
    assert similarity(Matrix44.translate(3, 4, 0)) == (1.0, 0.0, 3.0, 4.0)
    assert similarity(Matrix44.z_rotate(1.0)) is not None
    assert similarity(Matrix44.scale(-1, 1, 1)) is None
    assert similarity(Matrix44.scale(2, 1, 1)) is None


def test_rows_put_aside_are_refused_after_a_rebuild(qapp, plan):
    index = plan.tools.index
    handles = [e.dxf.handle for e in _entities(plan)[:5]]
    rows = len(index._segs)
    taken = aside.take(index, handles)
    assert len(index._segs) < rows
    assert aside.put(index, taken) and len(index._segs) == rows
    taken = aside.take(index, handles)
    index.invalidate()
    index.pick((0, 0), 1.0)
    assert not aside.put(index, taken)


def test_a_big_mirror_is_drawn_in_the_background(qapp, plan):
    """No stamp shows a mirror; drawing it object by object froze the window."""
    tools = plan.tools
    tools._execute(actions.mirror_entities(
        _entities(plan), (0.0, 0.0), (0.0, 1.0), keep_source=False))
    assert plan.regens == ["background"] and not tools._pending_render
