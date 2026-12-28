# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The three stalls Marco reported on 0.4.1, pinned as behaviour.

He described them as feel ("se queda pegado", "tarda unos segundos"), and
each turned out to be a different piece of work done per frame or per edit
that did not need doing. Timings make flaky tests, so what is pinned here is
the *structural* property behind each fix -- revert any of them and one of
these fails.

Measured before and after on his own plans, for the record:

============================== =========== ==========
                                    before      after
============================== =========== ==========
frame with 3000 objects picked     20.6 ms     6.7 ms
releasing a big window              95 ms      31 ms
grabbing a dimension grip          3392 ms     34 ms
dropping a dimension grip          3081 ms    100 ms
drawing a dimension                 163 ms     25 ms
============================== =========== ==========
"""
import pytest

from core import actions


@pytest.fixture
def win(qapp):
    from views.main_window import MainWindow

    window = MainWindow()
    window.new_document("mm")
    yield window
    window.close()


# -- 1. grips past GRIPOBJLIMIT (p.2339) ---------------------------------------
def test_grips_are_suppressed_past_the_object_limit(win):
    """AutoCAD suppresses them ENTIRELY past the limit -- it does not thin
    them. We used to keep the first 200 entities, which on a cadastre meant
    thousands of squares repainted every frame (8.8 ms of a 20 ms frame)."""
    from views.tool_controller import gripobjlimit

    msp = win.document.modelspace()
    lines = [msp.add_line((i, 0), (i, 1)) for i in range(gripobjlimit() + 5)]
    win.tools._invalidate_geometry()

    win.tools.selection = {e.dxf.handle for e in lines[:10]}
    win.tools._grips_cache = None
    assert win.tools.grip_points(), "a small selection must still show grips"

    win.tools.selection = {e.dxf.handle for e in lines}
    win.tools._grips_cache = None
    assert win.tools.grip_points() == []


def test_the_limit_is_a_setting_the_user_can_lift(win):
    from PySide6.QtCore import QSettings
    from views.tool_controller import SETTING_GRIPOBJLIMIT, gripobjlimit

    settings = QSettings()
    previous = settings.value(SETTING_GRIPOBJLIMIT, None)
    try:
        settings.setValue(SETTING_GRIPOBJLIMIT, 0)   # 0 = always show
        msp = win.document.modelspace()
        lines = [msp.add_line((i, 0), (i, 1)) for i in range(120)]
        win.tools._invalidate_geometry()
        win.tools.selection = {e.dxf.handle for e in lines}
        win.tools._grips_cache = None
        assert win.tools.grip_points(), "0 must mean 'never suppress'"
        assert gripobjlimit() == 0
    finally:
        if previous is None:
            settings.remove(SETTING_GRIPOBJLIMIT)
        else:
            settings.setValue(SETTING_GRIPOBJLIMIT, previous)


# -- 2. editing a dimension goes through the overlay, not a full regen ----------
@pytest.mark.parametrize("name", ["DimGripCommand", "DimTextTranslateCommand",
                                  "DimTextEditCommand"])
def test_dimension_edits_do_not_demand_a_full_regen(name):
    """``needs_regen`` re-tessellates the WHOLE drawing on the spot: ~3 s on
    a 10 000-entity plan, for one dimension. The overlay can draw a
    dimension (see test_dimension_display), so the surgical path -- hide the
    stale copy, draw the new one -- is enough, exactly as for MATCHPROP."""
    command = getattr(actions, name)
    assert command.needs_regen is False
    assert "entities" in dir(command), \
        "the display paths find the touched entity through .entities"


def test_a_dimension_grip_edit_exposes_the_dimension_it_touched(win):
    msp = win.document.modelspace()
    dim = msp.add_linear_dim(base=(0, 5), p1=(0, 0), p2=(10, 0))
    dim.render()
    command = actions.DimGripCommand(dim.dimension, "defpoint", (0, 8))
    assert [e.dxf.handle for e in command.entities] == \
        [dim.dimension.dxf.handle]


# -- 3. one edit must not queue a rebuild of the whole drawing ------------------
def test_a_small_edit_schedules_no_background_rebuild(win):
    """The merge exists to bound the overlay's growth, so below the
    threshold nothing is scheduled. It used to fire after EVERY edit, and
    the rebuild -- nominally in a worker, but a pure-Python one holds the
    GIL -- froze the UI 2.5 s later, right as the user grabbed the next
    grip. That was the "a veces se queda pegado"."""
    tools = win.tools
    msp = win.document.modelspace()
    a = msp.add_line((0, 0), (10, 0))
    tools._invalidate_geometry()
    tools._merge_timer.stop()

    tools._execute(actions.move_entities([a], 1.0, 1.0))
    assert not tools._merge_timer.isActive(), \
        "one MOVE queued a full re-tessellation of the drawing"


def test_a_big_overlay_still_gets_merged(win):
    """The other half: the guard must not disable the merge altogether, or
    the overlay grows without bound."""
    from views.tool_controller import MERGE_THRESHOLD

    tools = win.tools
    msp = win.document.modelspace()
    lines = [msp.add_line((i, 0), (i, 1)) for i in range(MERGE_THRESHOLD + 20)]
    tools._invalidate_geometry()
    tools._merge_timer.stop()
    tools._pending_render = list(lines)      # a session's worth of drawing

    tools._execute(actions.move_entities(lines[:1], 1.0, 1.0))
    assert tools._merge_timer.isActive()


def test_a_small_undo_schedules_no_background_rebuild(win):
    """The same rule for U: undoing one circle scheduled a full regen, 3 s
    on Plaza Yanque, which landed as the user drew the next thing (the
    drawing bench caught it as a HATCH freezing 3 s after an undo)."""
    tools = win.tools
    win._on_command_submitted("CIRCLE")
    tools.on_click(0.0, 0.0)
    tools.on_click(5.0, 0.0)
    tools._merge_timer.stop()
    tools._regen_timer.stop()
    win._cmd_undo()
    assert not win.document.modelspace().query("CIRCLE")
    assert not tools._merge_timer.isActive(), \
        "one undo queued a full re-tessellation of the drawing"
    assert not tools._regen_timer.isActive()


def test_a_big_overlay_still_gets_merged_after_an_undo(win):
    from views.tool_controller import MERGE_THRESHOLD

    tools = win.tools
    msp = win.document.modelspace()
    lines = [msp.add_line((i, 0), (i, 1)) for i in range(MERGE_THRESHOLD + 20)]
    tools._invalidate_geometry()
    tools._execute(actions.move_entities(lines[:1], 1.0, 1.0))
    tools._merge_timer.stop()
    tools._pending_render = list(lines)
    win._cmd_undo()
    assert tools._merge_timer.isActive()


# -- 4. the dimension magnet stops walking the drawing per mouse move -----------
def test_the_dimension_magnet_reuses_its_candidates_within_a_drag(win):
    """It ran ``query("DIMENSION")`` over the whole modelspace on every
    mouse move of a dimension-line grip."""
    from views.tool_controller import _dim_line_candidates

    msp = win.document.modelspace()
    for i in range(3):
        msp.add_linear_dim(base=(0, 5 + i), p1=(0, 0), p2=(10, 0)).render()
    first = _dim_line_candidates(win.document)
    assert _dim_line_candidates(win.document) is first, "recomputed per move"

    msp.add_linear_dim(base=(0, 20), p1=(0, 0), p2=(10, 0)).render()
    win.document.dirty = True                # any edit invalidates it
    assert _dim_line_candidates(win.document) is not first


# -- 5. the properties chrome stops rebuilding on every selection change --------
def test_the_layer_control_is_not_rebuilt_for_a_selection_change(win):
    """Rebuilding four combo boxes (an icon rendered per row) cost ~39 ms of
    the stall on releasing a big selection window."""
    msp = win.document.modelspace()
    win.document.doc.layers.add("MUROS", color=1)
    a = msp.add_line((0, 0), (10, 0), dxfattribs={"layer": "MUROS"})
    b = msp.add_line((0, 5), (10, 5))
    win.tools._invalidate_geometry()
    win._refresh_props_toolbar()

    calls = []
    original = win._layer_combo.clear
    win._layer_combo.clear = lambda: (calls.append(1), original())[1]
    try:
        win.tools.selection = {a.dxf.handle}
        win._refresh_props_toolbar()
        win.tools.selection = {b.dxf.handle}
        win._refresh_props_toolbar()
        assert calls == [], "the layer list was rebuilt for a mere selection"
        assert win._layer_combo.currentText() == "0"

        # ...but a NEW layer must still appear, even though adding one
        # through the table bumps no revision
        win.document.doc.layers.add("EJES", color=5)
        win._refresh_props_toolbar()
        assert calls, "a new layer never reached the control"
        assert win._layer_combo.findText("EJES") >= 0
    finally:
        win._layer_combo.clear = original


# -- 6. an edit whose scope is known must never dirty the pick index -----------
def test_matchprop_leaves_the_pick_index_usable(win):
    """The one Marco reported twice, finally caught.

    MATCHPROP keeps painting until Enter, so the click AFTER the first one
    is the ordinary case. It used to cost 2.76 s on a 10 084-entity plan,
    because two conditions that had to agree did not: the display branch
    patched the caches for anything carrying ``.targets``, while the
    invalidation above only knew a list of classes -- and patching a dirty
    index is a documented no-op, so the caches were thrown away and the
    next pick rebuilt everything from scratch.
    """
    from core import modify

    msp = win.document.modelspace()
    a = msp.add_line((0, 0), (10, 0), dxfattribs={"color": 1})
    b = msp.add_line((0, 5), (10, 5), dxfattribs={"color": 3})
    c = msp.add_line((0, 9), (10, 9), dxfattribs={"color": 5})
    win.tools._invalidate_geometry()
    win.tools.index.pick((5, 0), 1.0)          # force both caches to build
    win.tools.snap_engine.find((5.0, 0.0), 1.0)
    assert win.tools.index._dirty is False and win.tools.snap_engine._dirty is False

    win.tools._execute(modify.match_properties(a, [b]))
    assert win.tools.index._dirty is False, \
        "MATCHPROP threw the index away; the next pick pays a full rebuild"
    assert win.tools.snap_engine._dirty is False
    assert b.dxf.color == 1

    win.tools._execute(modify.match_properties(a, [c]))   # keeps painting
    assert win.tools.index._dirty is False
    assert c.dxf.color == 1


@pytest.mark.parametrize("build", [
    lambda m, e: actions.move_entities([e[0]], 1.0, 1.0),
    lambda m, e: actions.EraseCommand(e[:1]),
    lambda m, e: actions.SetPropertyCommand(e[:1], "color", 4),
])
def test_ordinary_edits_leave_the_pick_index_usable(win, build):
    """The same invariant for the everyday commands -- one predicate now
    answers for both the invalidation and the patch, so they cannot drift
    apart again."""
    msp = win.document.modelspace()
    ents = [msp.add_line((0, i), (10, i)) for i in range(3)]
    win.tools._invalidate_geometry()
    win.tools.index.pick((5, 0), 1.0)
    assert win.tools.index._dirty is False

    win.tools._execute(build(msp, ents))
    assert win.tools.index._dirty is False


def test_hovering_while_the_caches_warm_never_builds_them(win, monkeypatch):
    """Right after an open the snap cache is built by a background warmer.
    A mouse move in between built it again on the GUI thread: the first
    move on a big plan froze (135 ms measured on a 10 084-entity sheet)."""
    import views.tool_controller as tc_mod

    monkeypatch.setattr(tc_mod, "WARM_GUARD", 10)     # "a big plan", scaled down
    msp = win.document.modelspace()
    for i in range(50):
        msp.add_line((i, 0), (i, 10))
    tools = win.tools
    import time

    from PySide6.QtWidgets import QApplication
    deadline = time.monotonic() + 20
    while tools._warming() and time.monotonic() < deadline:
        QApplication.processEvents()                  # the open's own warmer
    tools._invalidate_geometry()
    tools.start_tool("LINE")
    sentinel = object()
    tools._warmers.add(sentinel)                      # a warmer in flight
    try:
        assert tools.caches_warming()
        tools.on_hover(0.1, 0.1, threshold_world=1.0)
        assert tools.snap_engine is None or tools.snap_engine._dirty
        assert tools.snap_hit is None
    finally:
        tools._warmers.discard(sentinel)
    tools.on_hover(0.1, 0.1, threshold_world=1.0)     # warm or not: snaps back
    assert tools.snap_hit is not None
    tools.cancel()


# -- big undo/redo: shown by a background regen, never re-drawn one by one ----

def _big_selection(win, monkeypatch, count=12):
    import views.tool_controller as tc_mod

    monkeypatch.setattr(tc_mod, "BIG_EDIT", 5)       # "thousands", scaled down
    monkeypatch.setattr(tc_mod, "WARM_GUARD", 5)
    msp = win.document.modelspace()
    ents = [msp.add_line((i, 0), (i, 10)) for i in range(count)]
    win.tools._invalidate_geometry()
    return ents


def _drain_warmers(win):
    import time

    from PySide6.QtWidgets import QApplication
    deadline = time.monotonic() + 20
    while win.tools._warming() and time.monotonic() < deadline:
        QApplication.processEvents()


def test_undoing_a_big_colour_change_redraws_nothing_on_the_gui_thread(
        win, monkeypatch):
    """Undo of a colour change over a whole 10 084-entity sheet froze the
    window 6.9 s: every object re-drawn through the overlay, the pick index
    rebuilt while the selection's highlight asked for it."""
    ents = _big_selection(win, monkeypatch)
    _drain_warmers(win)
    tools = win.tools
    tools.index._build() if tools.index is not None else None
    win.history.execute(actions.SetPropertyCommand(ents, "color", 1))
    regens = []
    monkeypatch.setattr(win, "regen_in_background", lambda: regens.append(1))
    command = win.history.undo()
    tools.after_history_change(command)
    assert regens == [1]                              # a background regen
    assert tools._pending_render == []                # no overlay re-draw
    assert tools.index is None or not tools.index._dirty   # geometry kept


def test_undoing_a_big_erase_rebuilds_the_caches_in_the_background(
        win, monkeypatch):
    ents = _big_selection(win, monkeypatch)
    win.history.execute(actions.EraseCommand(ents))
    regens, warmers = [], []
    monkeypatch.setattr(win, "regen_in_background", lambda: regens.append(1))
    monkeypatch.setattr(win.tools, "_start_warmer",
                        lambda document: warmers.append(document))
    command = win.history.undo()
    win.tools.after_history_change(command)
    assert regens == [1] and warmers == [win.document]
    assert win.tools._pending_render == []


def test_a_few_objects_with_a_big_block_count_as_a_big_edit(win, monkeypatch):
    """Undo of an ERASE of 1 000 objects froze Plaza Yanque 2.3 s
    (2026-10-28): six of them were references to blocks of 54 000 pieces,
    all re-drawn and re-filed on the GUI thread, because the edit was
    counted in objects. It is counted in work now."""
    import views.tool_controller as tc_mod

    doc = win.document.doc
    block = doc.blocks.new("BIG")
    for i in range(tc_mod.BIG_EDIT_COST + 100):
        block.add_line((i, 0), (i, 1))
    msp = win.document.modelspace()
    ents = [msp.add_blockref("BIG", (0, 0))] + [
        msp.add_line((0, i), (5, i)) for i in range(3)]
    assert len(ents) < tc_mod.BIG_EDIT
    win.tools._invalidate_geometry()
    win.history.execute(actions.EraseCommand(ents))
    regens = []
    monkeypatch.setattr(win, "regen_in_background", lambda: regens.append(1))
    monkeypatch.setattr(win.tools, "_start_warmer", lambda document: None)
    win._cmd_undo()
    assert regens == [1]                              # a background regen
    assert win.tools._pending_render == []            # no overlay re-draw


def test_the_highlight_never_builds_the_index_while_it_warms(win, monkeypatch):
    ents = _big_selection(win, monkeypatch)
    tools = win.tools
    _drain_warmers(win)
    tools.selection = {e.dxf.handle for e in ents}
    tools._invalidate_geometry()
    sentinel = object()
    tools._warmers.add(sentinel)
    try:
        tools._highlight_cache = None
        segs, _c, _b = tools.highlight_geometry()
        assert tools.index._dirty and len(segs) == 0
    finally:
        tools._warmers.discard(sentinel)
