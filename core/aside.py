# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Take objects' rows out of a pick index or a snap engine, to put them back.

Undoing an ERASE of a whole plan extracted the geometry of every object
again, three seconds of it, when the rows had been thrown away a moment
before. Kept aside they go back as they were.

Rows name their owner by number, and a full rebuild numbers the owners
afresh: rows taken before one are refused, and the caller rebuilds.
"""
from __future__ import annotations

import numpy as np

#: (rows, owner of each row, bounds of each row or None)
_ARRAYS = (("_segs", "_seg_oidx", "_seg_bounds"),
           ("_circles", "_circle_oidx", None),
           ("_boxes", "_box_oidx", None),
           ("_pick_boxes", "_pick_box_oidx", None),
           ("_arcs", "_arc_oidx", None),
           ("_points", "_point_oidx", None),
           ("_targets", "_target_oidx", None),
           ("_lines", "_line_oidx", None),
           ("_curves", "_curve_oidx", "_curve_bounds"))


def take(cache, handles):
    """Remove ``handles`` from ``cache``; what :func:`put` needs to give
    them back, or None if the cache is not built."""
    if cache is None or cache._dirty:
        return None
    ids = cache._ids_of(handles)
    kept = {}
    for rows, owners, bounds in _ARRAYS:
        oidx = getattr(cache, owners, None)
        if oidx is None or not len(oidx):
            continue
        mask = np.isin(oidx, ids)
        if mask.any():
            for name in (rows, owners, bounds):
                if name is not None:
                    kept[name] = getattr(cache, name)[mask]
    wanted = {int(i) for i in ids}
    areas = [a for a in getattr(cache, "_areas", ()) if a[0] in wanted]
    quads = {i: q for i, q in getattr(cache, "_text_quads", {}).items()
             if i in wanted}
    cache.remove_handles(handles)
    return cache._owners, kept, areas, quads


def put(cache, taken) -> bool:
    """Give back what :func:`take` took. False: the cache was rebuilt."""
    if cache is None or taken is None or cache._dirty:
        return False
    owners, kept, areas, quads = taken
    if cache._owners is not owners:
        return False
    for name, rows in kept.items():
        setattr(cache, name, np.concatenate([getattr(cache, name), rows]))
    if areas:
        cache._areas = cache._areas + areas
    if quads:
        cache._text_quads.update(quads)
    if hasattr(cache, "version"):
        cache.version += 1
    return True
