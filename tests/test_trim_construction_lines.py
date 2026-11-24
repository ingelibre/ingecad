# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""TRIM and EXTEND with construction lines, from a tester's video.

He offsets an XLINE to lay out a perpendicular, then trims the infinite
lines at their crossings -- and TRIM answered "supports LINE, PLINE,
CIRCLE, ARC and ELLIPSE for now". Classic CAD trims an XLINE into rays
(and a piece cut at both ends into a line), and both kinds cut and bound
like any other edge.
"""
from __future__ import annotations

import pytest


@pytest.fixture
def win(qapp):
    from views.main_window import MainWindow

    w = MainWindow()
    w.show()
    w.new_document()
    w.tools.osnap_on = False
    yield w
    w.document.dirty = False
    w.close()


def _pick(win, x, y):
    t = win.tools
    t.on_hover(x, y, threshold_world=0.3)
    t.on_click(x, y)


def _kinds(win):
    return sorted(e.dxftype() for e in win.document.modelspace())


def test_trim_an_xline_at_another_leaves_a_ray(win):
    from core import actions

    t = win.tools
    t._execute(actions.add_xline((0, 0), 90.0))      # vertical
    t._execute(actions.add_xline((0, 0), 0.0))       # horizontal
    win._on_command_submitted("TRIM")
    win._on_command_submitted("")                    # every object is an edge
    _pick(win, 0, -5)                                # the part below y = 0
    t.cancel()
    rays = [e for e in win.document.modelspace() if e.dxftype() == "RAY"]
    assert _kinds(win) == ["RAY", "XLINE"]
    ray = rays[0]
    assert (ray.dxf.start.x, ray.dxf.start.y) == pytest.approx((0, 0), abs=1e-6)
    assert ray.dxf.unit_vector.y == pytest.approx(1.0)


def test_trim_a_ray_between_two_cutters_leaves_a_line_and_a_ray(win):
    from core import actions

    t = win.tools
    t._execute(actions.add_ray((0, 0), 0.0))
    t._execute(actions.add_line((10, -5), (10, 5)))
    t._execute(actions.add_line((20, -5), (20, 5)))
    win._on_command_submitted("TRIM")
    win._on_command_submitted("")
    _pick(win, 15, 0)
    t.cancel()
    ms = win.document.modelspace()
    kept = [e for e in ms if e.dxftype() == "LINE" and e.dxf.start.y == 0]
    assert len(kept) == 1
    assert (kept[0].dxf.start.x, kept[0].dxf.end.x) == pytest.approx((0, 10))
    ray = next(e for e in ms if e.dxftype() == "RAY")
    assert ray.dxf.start.x == pytest.approx(20.0)


def test_an_xline_cuts_a_line(win):
    from core import actions

    t = win.tools
    t._execute(actions.add_xline((5, 0), 90.0))
    t._execute(actions.add_line((0, 0), (10, 0)))
    win._on_command_submitted("TRIM")
    win._on_command_submitted("")
    _pick(win, 8, 0)
    t.cancel()
    line = next(e for e in win.document.modelspace() if e.dxftype() == "LINE")
    assert (line.dxf.start.x, line.dxf.end.x) == pytest.approx((0, 5))


def test_extend_a_line_to_an_xline(win):
    from core import actions

    t = win.tools
    t._execute(actions.add_xline((50, 0), 90.0))
    t._execute(actions.add_line((0, 0), (10, 0)))
    win._on_command_submitted("EXTEND")
    win._on_command_submitted("")
    _pick(win, 9, 0)
    t.cancel()
    line = next(e for e in win.document.modelspace() if e.dxftype() == "LINE")
    assert line.dxf.end.x == pytest.approx(50.0)


def test_a_hidden_xline_does_not_cut(win):
    from core import actions

    t = win.tools
    for text in ("-LAYER", "M", "Aux", ""):
        win._on_command_submitted(text)
    t._execute(actions.add_xline((5, 0), 90.0))
    win._on_command_submitted("CLAYER")
    win._on_command_submitted("0")
    t._execute(actions.add_line((0, 0), (10, 0)))
    for text in ("-LAYER", "OFF", "Aux", ""):
        win._on_command_submitted(text)
    win._on_command_submitted("TRIM")
    win._on_command_submitted("")
    _pick(win, 8, 0)
    t.cancel()
    line = next(e for e in win.document.modelspace() if e.dxftype() == "LINE")
    assert (line.dxf.start.x, line.dxf.end.x) == (0, 10)


# -- crossing, fence, sheets, far coordinates ----------------------------------

def _grid(win, x0=0.0, y0=0.0):
    """Two horizontal lines as cutting edges, 10 apart."""
    from core import actions

    for dy in (0, 10):
        win.tools._execute(actions.add_line((x0 - 50, y0 + dy), (x0 + 50, y0 + dy)))


def _rays(space):
    return sorted((e for e in space if e.dxftype() == "RAY"),
                  key=lambda e: e.dxf.start.y)


def test_trim_xlines_with_a_crossing_window(win):
    from core import actions

    _grid(win)
    for x in (-3, 3):
        win.tools._execute(actions.add_xline((x, 0), 90.0))
    win._on_command_submitted("TRIM")
    if win.tools.tool.wants_selection:
        win._on_command_submitted("")
    win._on_command_submitted("C")
    win.tools.on_click(5, 7)
    win.tools.on_click(-5, 3)
    win.tools.cancel()
    rays = _rays(win.document.modelspace())
    assert [(r.dxf.start.y, r.dxf.unit_vector.y) for r in rays] == [
        pytest.approx((0, -1)), pytest.approx((0, -1)),
        pytest.approx((10, 1)), pytest.approx((10, 1))]


def test_trim_an_xline_and_a_ray_with_a_fence(win):
    from core import actions

    _grid(win)
    win.tools._execute(actions.add_xline((-3, 0), 90.0))
    win.tools._execute(actions.add_ray((3, -5), 90.0))
    win._on_command_submitted("TRIM")
    if win.tools.tool.wants_selection:
        win._on_command_submitted("")
    win._on_command_submitted("F")
    win.tools.on_click(-8, 5)
    win.tools.on_click(8, 5)
    win._on_command_submitted("")
    win.tools.cancel()
    space = win.document.modelspace()
    assert [r.dxf.start.y for r in _rays(space)] == pytest.approx([0, 10, 10])
    stub = [e for e in space if e.dxftype() == "LINE" and e.dxf.start.x == 3]
    assert len(stub) == 1                 # from the ray's base to the first cut
    assert sorted((stub[0].dxf.start.y, stub[0].dxf.end.y)) == \
        pytest.approx([-5, 0])


@pytest.mark.parametrize("base", [(0.0, 0.0), (1e6 / 3, 8.2e6 / 7)])
def test_the_cut_of_a_diagonal_xline_lies_on_the_edge(win, base):
    """The pick chord is 2e6 long: a cut rounded along it landed up to a
    micron off, so the ray left did not start on its cutting edge."""
    from core import actions

    x, y = base
    _grid(win, x, y)
    win.tools._execute(actions.add_xline((x + 0.123, y + 0.77), 37.3))
    win._on_command_submitted("TRIM")
    win._on_command_submitted("")
    import math
    k = math.tan(math.radians(37.3))
    _pick(win, x + 0.123 + (5 - 0.77) / k, y + 5)
    win.tools.cancel()
    rays = _rays(win.document.modelspace())
    assert len(rays) == 2
    for ray, dy in zip(rays, (0, 10)):
        assert ray.dxf.start.y == pytest.approx(y + dy, abs=5e-9)
        assert ray.dxf.start.x == pytest.approx(
            x + 0.123 + (dy - 0.77) / k, abs=5e-9)


def test_trim_an_xline_on_a_sheet(win, qapp):
    sheet = win.document.doc.layouts.get("Layout1")
    sheet.add_line((600, 50), (700, 50))
    sheet.add_xline((650, 0), (0, 1, 0))
    win.switch_layout("Layout1")
    win._on_command_submitted("TRIM")
    if win.tools.tool.wants_selection:
        win._on_command_submitted("")
    _pick(win, 650, 30)
    win.tools.cancel()
    rays = [e for e in sheet if e.dxftype() == "RAY"]
    assert len(rays) == 1
    assert (rays[0].dxf.start.x, rays[0].dxf.start.y) == \
        pytest.approx((650, 50))


# -- EXTEND takes a ray (#150) -------------------------------------------------

def _extend(win, x, y):
    win._on_command_submitted("EXTEND")
    if win.tools.tool.wants_selection:
        win._on_command_submitted("")
    _pick(win, x, y)
    win.tools.cancel()


def _boundary_line(actions, add):
    add(actions.add_line((-20, -5), (-20, 5)))


def _boundary_xline(actions, add):
    add(actions.add_xline((-20, 0), 90.0))


def _boundary_ray(actions, add):
    add(actions.add_ray((-20, -5), 90.0))


def _boundary_circle(actions, add):
    add(actions.add_circle((-25, 0), 5))


@pytest.mark.parametrize("boundary", [
    _boundary_line, _boundary_xline, _boundary_ray, _boundary_circle])
@pytest.mark.parametrize("pick", [1.0, 80.0])
def test_extend_a_ray_takes_its_base_back_to_the_boundary(win, boundary, pick):
    from core import actions

    t = win.tools
    boundary(actions, t._execute)
    t._execute(actions.add_line((50, -5), (50, 5)))      # ahead: no end there
    t._execute(actions.add_ray((0, 0), 0.0))
    old = _ray_at(win, 0.0).dxf.handle
    _extend(win, pick, 0)
    ray = next(e for e in win.document.modelspace() if e.dxftype() == "RAY"
               and e.dxf.unit_vector.x > 0.5)
    assert (ray.dxf.start.x, ray.dxf.start.y) == pytest.approx((-20, 0))
    assert (ray.dxf.unit_vector.x, ray.dxf.unit_vector.y) == \
        pytest.approx((1, 0))
    win._on_command_submitted("U")
    ray = _ray_at(win, 0.0)
    assert ray is not None and ray.dxf.handle == old


def _ray_at(win, x):
    return next((e for e in win.document.modelspace() if e.dxftype() == "RAY"
                 and abs(e.dxf.start.x - x) < 1e-9
                 and e.dxf.unit_vector.x > 0.5), None)


def test_extend_a_ray_keeps_its_layer_and_stops_at_the_nearest(win):
    from core import actions

    t = win.tools
    for x in (-40, -20):
        t._execute(actions.add_line((x, -5), (x, 5)))
    t._execute(actions.add_ray((0, 0), 0.0))
    ray = _ray_at(win, 0.0)
    ray.dxf.color = 3
    _extend(win, 5, 0)
    ray = next(e for e in win.document.modelspace() if e.dxftype() == "RAY")
    assert ray.dxf.start.x == pytest.approx(-20) and ray.dxf.color == 3


def test_extend_a_ray_with_nothing_behind_changes_nothing(win):
    from core import actions

    t = win.tools
    t._execute(actions.add_line((50, -5), (50, 5)))
    t._execute(actions.add_ray((0, 0), 0.0))
    revision = win.document.revision
    _extend(win, 5, 0)
    assert win.document.revision == revision
    assert _ray_at(win, 0.0) is not None


@pytest.mark.parametrize("how", ["C", "F"])
def test_extend_rays_by_crossing_and_by_fence(win, how):
    from core import actions

    t = win.tools
    t._execute(actions.add_line((-20, -50), (-20, 50)))
    for y in (0, 4):
        t._execute(actions.add_ray((0, y), 0.0))
    win._on_command_submitted("EXTEND")
    if t.tool.wants_selection:
        win._on_command_submitted("")
    win._on_command_submitted(how)
    t.on_click(8, 6)
    t.on_click(6, -2)
    if how == "F":
        win._on_command_submitted("")
    t.cancel()
    starts = [e.dxf.start.x for e in win.document.modelspace()
              if e.dxftype() == "RAY"]
    assert starts == pytest.approx([-20, -20])
