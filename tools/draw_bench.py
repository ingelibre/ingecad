# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Measure DRAWING on a large plan: this tree against a base tag.

tools/release_bench.py times the everyday edits (select, erase, copy,
undo, save); this one times what a person does most -- drawing over a
large plan with object snaps on. Each step is timed through the real
window until its frame is on the screen (grabFramebuffer), and the freeze
is the longest gap of a 10 ms event-loop timer, as in release_bench.

    tools/draw_bench.py compare [--base v0.8.0] [--runs 3] PLAN.dwg ...

What is measured:

- the mouse moving over the plan with LINE running and every object snap
  on (real mouse events to the viewport, each frame forced): per move;
- each click of LINE, PLINE, CIRCLE, RECTANG, ARC; HATCH by a point inside
  the rectangle just drawn; OFFSET, TRIM, DIMLINEAR; each one's undo.

Needs a display: DISPLAY=:0 QT_QPA_PLATFORM=xcb. TMPDIR on disk.

    tools/draw_bench.py run PLAN.dwg OUT.jsonl TREE   (one child run)
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FREEZE_LIMIT = 0.25          # a drawing click must not hold the GUI longer
SLOWER, SLOWER_ABS = 1.25, 0.05


def run_one(src: Path, out: Path, tree: str) -> dict:
    import faulthandler
    import random

    sys.setswitchinterval(0.001)
    faulthandler.dump_traceback_later(600, exit=True,
                                      file=open(str(out) + ".stack", "w"))
    from PySide6.QtCore import QCoreApplication, QPoint, QPointF, Qt, QTimer
    QCoreApplication.setOrganizationName("IngeCAD-bench")
    QCoreApplication.setApplicationName("IngeCAD-bench")
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication, QMessageBox
    app = QApplication([])
    from views.main_window import MainWindow

    res: dict = {"tree": tree, "file": src.name}
    win = MainWindow()
    win.resize(1400, 900)
    win.show()
    win.maybe_save_changes = lambda: True
    QMessageBox.warning = staticmethod(lambda *a, **k: None)
    tc, vp = win.tools, win.viewport
    gap = {"last": None, "worst": 0.0}

    def tick():
        now = time.monotonic()
        if gap["last"] is not None:
            gap["worst"] = max(gap["worst"], now - gap["last"])
        gap["last"] = now

    timer = QTimer()
    timer.setInterval(10)
    timer.timeout.connect(tick)
    timer.start()

    def idle() -> bool:
        return (win._open_thread is None
                and getattr(win, "_regen_worker", None) is None
                and not getattr(tc, "_warmers", None))

    def settle(timeout=300.0):
        t = time.monotonic()
        while time.monotonic() - t < timeout:
            app.processEvents()
            if idle():
                break
        app.processEvents()
        vp.grabFramebuffer()

    for _ in range(20):
        app.processEvents()
    win.open_path(src)
    settle()
    res["entities"] = len(win.document.modelspace())
    vp.zoom_extents()
    settle()
    # every object snap on, as a surveyor works
    tc.osnap_on = True
    from core import osnap as osnap_modes
    tc.osnap_modes = set(osnap_modes.from_bits(0x3FFF))
    w, h = vp.width(), vp.height()

    def world(fx, fy):
        return vp.view.screen_to_world(w * fx, h * fy)

    steps: dict[str, list] = {}

    def timed(key, fn):
        gap["last"], gap["worst"] = time.monotonic(), 0.0
        before = len(win.document.current_space())
        t = time.monotonic()
        try:
            fn()
            settle()
            row = {"total": round(time.monotonic() - t, 3),
                   "freeze": round(gap["worst"], 3),
                   "added": len(win.document.current_space()) - before}
        except Exception as exc:  # noqa: BLE001 - a failure IS a result
            row = f"FAIL {type(exc).__name__}: {str(exc)[:80]}"
            settle()
        steps.setdefault(key, []).append(row)

    def type_(text):
        win._on_command_submitted(text)

    def click(fx, fy):
        wx, wy = world(fx, fy)
        tc.on_click(wx, wy)

    def ms(xs):
        xs = sorted(xs)
        return {"med": round(statistics.median(xs), 1),
                "p95": round(xs[max(0, int(len(xs) * .95) - 1)], 1),
                "max": round(xs[-1], 1)}

    # -- the mouse over the plan, LINE running, all snaps -----------------------
    random.seed(1)
    type_("LINE")
    click(0.5, 0.5)
    moves = []
    for _ in range(150):
        pos = QPointF(random.uniform(20, w - 20), random.uniform(20, h - 20))
        event = QMouseEvent(QMouseEvent.MouseMove, pos, vp.mapToGlobal(pos),
                            Qt.NoButton, Qt.NoButton, Qt.NoModifier)
        t = time.perf_counter()
        app.sendEvent(vp, event)
        app.processEvents()
        vp.grabFramebuffer()
        moves.append((time.perf_counter() - t) * 1000)
    res["move_ms"] = ms(moves)
    tc.cancel()
    settle()

    # -- drawing, step by step, each undone -----------------------------------
    def undo(key):
        timed(key + "_undo", win._cmd_undo)

    def line():
        type_("LINE")
        for i, (fx, fy) in enumerate(((.30, .30), (.45, .32), (.47, .45),
                                      (.33, .47), (.31, .31))):
            timed("line_click", lambda fx=fx, fy=fy: click(fx, fy))
        timed("line_end", lambda: type_(""))

    line()
    undo("line")
    type_("PLINE")
    for i in range(12):
        timed("pline_click", lambda i=i: click(.3 + .03 * i, .55 + .03 * (i % 2)))
    timed("pline_end", lambda: type_(""))
    undo("pline")
    type_("CIRCLE")
    click(.6, .4)
    timed("circle", lambda: click(.65, .4))
    undo("circle")
    type_("ARC")
    click(.6, .6)
    click(.65, .65)
    timed("arc", lambda: click(.7, .6))
    undo("arc")
    # a rectangle that stays, for HATCH, OFFSET and TRIM
    type_("RECTANG")
    click(.40, .40)
    timed("rectang", lambda: click(.55, .55))
    rect = [e for e in win.document.modelspace()][-1]
    cx, cy = world(.475, .475)
    timed("hatch", lambda: (type_("-HATCH"), tc.on_click(cx, cy), type_("")))
    undo("hatch")
    x0, _ = world(.40, .40)
    x1, _ = world(.55, .55)
    dist = abs(x1 - x0) * 0.1

    def offset():
        type_("OFFSET")
        type_(f"{dist:.6f}")
        tc.on_click(*world(.40, .475))
        tc.on_click(*world(.30, .475))
        type_("")

    timed("offset", offset)
    # a line across the rectangle, then TRIM its part outside
    type_("LINE")
    click(.35, .47)
    click(.60, .47)
    type_("")

    def trim():
        type_("TRIM")
        type_("")
        tc.on_click(*world(.58, .47))
        type_("")

    timed("trim", trim)
    undo("trim")

    def dim():
        type_("DIMLINEAR")
        tc.on_click(*world(.40, .40))
        tc.on_click(*world(.55, .40))
        tc.on_click(*world(.47, .35))

    timed("dimlinear", dim)
    undo("dimlinear")
    del rect

    for key, rows in steps.items():
        good = [r for r in rows if isinstance(r, dict)]
        if not good:
            res[key] = rows[0]
            continue
        res[key] = {"total": round(statistics.median(r["total"] for r in good), 3),
                    "freeze": round(max(r["freeze"] for r in good), 3),
                    "n": len(good),
                    "added": sum(r["added"] for r in good)}
    with open(out, "a") as fh:
        fh.write(json.dumps(res) + "\n")
    print(json.dumps(res), flush=True)
    win.document.dirty = False
    os._exit(0)


# -- the comparison ---------------------------------------------------------------
def _worktree(tag: str) -> Path:
    tmp = Path(os.environ.get("TMPDIR") or "/tmp")
    folder = tmp / f"ingecad-bench-{tag}"
    if not folder.exists():
        subprocess.run(["git", "-C", str(ROOT), "worktree", "add", "--detach",
                        str(folder), tag], check=True, capture_output=True)
    vendor = ROOT / "vendor"
    if vendor.exists() and not (folder / "vendor").exists():
        (folder / "vendor").symlink_to(vendor)
    return folder


def report(results: dict, base: str) -> int:
    keys = ["move_ms"] + sorted({k for rows in results.values() for r in rows
                                 for k, v in r.items()
                                 if isinstance(v, dict) and k != "move_ms"},
                                key=lambda k: list(next(iter(results.values()))[0]).index(k)
                                if k in next(iter(results.values()))[0] else 99)
    flags = 0
    for plan, by_tree in results.items():
        print(f"\n== {plan}")
        print(f"{'step':16} {base:>22} {'HEAD':>22}")
        for key in keys:
            cells = []
            for tree in (base, "HEAD"):
                rows = [r for r in by_tree if r["tree"] == tree]
                vals = [r.get(key) for r in rows]
                if key == "move_ms":
                    cells.append(" / ".join(
                        f"{statistics.median(v[f] for v in vals if v):.0f}"
                        for f in ("med", "p95", "max")) + " ms")
                    continue
                good = [v for v in vals if isinstance(v, dict)]
                if not good:
                    cells.append(str(vals[0])[:22] if vals else "-")
                    continue
                cells.append(f"{statistics.median(v['total'] for v in good):.2f}s"
                             f" fz {max(v['freeze'] for v in good):.2f}")
            mark = ""
            head = [r.get(key) for r in by_tree if r["tree"] == "HEAD"]
            if any(isinstance(v, dict) and v.get("freeze", 0) > FREEZE_LIMIT
                   for v in head):
                mark = "  <-- freeze"
                flags += 1
            print(f"{key:16} {cells[0]:>22} {cells[1]:>22}{mark}")
    return 1 if flags else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run")
    run.add_argument("plan", type=Path)
    run.add_argument("out", type=Path)
    run.add_argument("tree")
    cmp_ = sub.add_parser("compare")
    cmp_.add_argument("plans", type=Path, nargs="+")
    cmp_.add_argument("--base", default="v0.8.0")
    cmp_.add_argument("--runs", type=int, default=3)
    cmp_.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    if args.cmd == "run":
        run_one(args.plan, args.out, args.tree)
        return 0
    out = args.out or Path(os.environ.get("TMPDIR") or "/tmp") / "draw_bench.jsonl"
    out.unlink(missing_ok=True)
    base_dir = _worktree(args.base)
    me = Path(__file__).resolve()
    for _ in range(args.runs):
        for plan in args.plans:
            for tree, folder in ((args.base, base_dir), ("HEAD", ROOT)):
                env = dict(os.environ, PYTHONPATH=str(folder))
                env.setdefault("QT_QPA_PLATFORM", "xcb")
                subprocess.run([sys.executable, str(me), "run", str(plan.resolve()),
                                str(out), tree], cwd=folder, env=env, timeout=900)
    results: dict = {}
    for line in out.read_text().splitlines():
        row = json.loads(line)
        results.setdefault(row["file"], []).append(row)
    return report(results, args.base)


if __name__ == "__main__":
    sys.exit(main())
