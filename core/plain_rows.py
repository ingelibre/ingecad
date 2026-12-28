# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The segments of thousands of straight polylines, in one go.

What a drawing has most of. A tuple per segment for the pick index and
another for the snap engine took a second on a plan of 110 000 polylines;
their points are already packed in the entities, so they are copied whole.
"""
from __future__ import annotations

import numpy as np
from ezdxf.entities import LWPolyline

from core import ocs


class PlainPolylines:
    """Collects the polylines a build comes across; ``rows`` gives their
    segments."""

    def __init__(self) -> None:
        self._parts: list = []
        self._lengths: list = []
        self._owners: list = []
        self._closed: list = []

    def take(self, e, oid: int) -> bool:
        """True when ``e`` is one of them and is now ours."""
        if type(e) is not LWPolyline:
            return False
        try:
            values = e.lwpoints.values
            if not len(values) or values[:, 4].any() or ocs.kind(e) != "up":
                return False
            self._parts.append(values.tobytes())
            closed = bool(e.closed)
        except Exception:
            del self._parts[len(self._lengths):]
            return False
        self._lengths.append(len(values))
        self._owners.append(oid)
        self._closed.append(closed)
        return True

    def rows(self) -> tuple:
        """(segments Nx4, their owners): from each point to the next, and
        back to the first one in a closed polyline of three or more."""
        if not self._parts:
            return np.empty((0, 4)), np.empty(0, dtype=np.int32)
        points = np.frombuffer(b"".join(self._parts),
                               dtype=np.float64).reshape(-1, 5)[:, :2]
        lengths = np.array(self._lengths)
        ends = np.cumsum(lengths)
        following = np.arange(1, len(points) + 1)
        following[ends - 1] = ends - lengths
        kept = np.ones(len(points), dtype=bool)
        kept[ends - 1] = np.array(self._closed) & (lengths > 2)
        owners = np.repeat(np.array(self._owners, dtype=np.int32), lengths)
        return (np.hstack((points, points[following]))[kept], owners[kept])

    def merged(self, segs, owners) -> tuple:
        """``segs``/``owners`` as arrays with these among them, in the order
        of the drawing (owner ids grow with it): a tie between two objects
        goes to the same one as before."""
        segs = np.asarray(segs, dtype=np.float64).reshape(-1, 4)
        owners = np.asarray(owners, dtype=np.int32)
        ours, our_owners = self.rows()
        if not len(ours):
            return segs, owners
        owners = np.concatenate((owners, our_owners))
        order = np.argsort(owners, kind="stable")
        return np.vstack((segs, ours))[order], owners[order]
