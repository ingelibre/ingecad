# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""A double-clicked drawing is prepared while the program itself starts.

Loading the modules and building the window take most of a second, and the
drawing had to wait for them: Python runs one thread at a time, so a thread
could not have helped. A fork of the process can. Taken before anything is
imported, it converts the DWG, reads it and draws it, and hands over two
things as they are done:

- the converted DXF, which this process reads for the document it edits;
- the picture (the :class:`render.batches.Scene`), which spares it the regen.

The document itself is never handed over: it is read here, as always. The
picture is used only if both processes read the same file into the same
number of objects under the same display settings.

Nothing here is ever an error. No fork (Windows), few cores, a helper that
fails, falls behind or dies: the drawing is opened the usual way, which also
reports what is wrong with it. ``INGECAD_NO_AHEAD=1`` always does that.

Only the standard library is imported at the top: this runs first.
"""
from __future__ import annotations

import atexit
import os
import select
import shutil
import signal
import struct
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

#: With fewer cores the helper would take the window's.
MIN_CORES = 4
#: The helper holds a second copy of the drawing for a moment.
MAX_BYTES = 60_000_000
#: How long the window waits for a helper that has not begun to draw when
#: the document is ready: it started earlier, so it is about to, or stuck.
GRACE_S = 0.3
#: ... and for the DXF and the picture.
TIMEOUT_S = 120.0

_HEAD = struct.Struct("<cQ")
_DXF, _DRAWING, _SCENE = b"x", b"d", b"s"

_helper: Optional["_Helper"] = None


def start(args: list[str]) -> None:
    """Prepare the first drawing among the program's arguments."""
    global _helper
    if _helper is not None or not _worth_it() or {"--check", "--mcp"} & set(args):
        return
    for arg in args:
        path = Path(arg)
        if not arg.startswith("-") and path.suffix.lower() in (".dwg", ".dxf"):
            try:
                if path.is_file():
                    if path.stat().st_size <= MAX_BYTES:
                        _helper = _Helper(path.resolve())
                    return
            except OSError:
                return


def _worth_it() -> bool:
    if (not sys.platform.startswith("linux")
            or os.environ.get("INGECAD_NO_AHEAD", "") in ("1", "true")):
        return False
    return len(os.sched_getaffinity(0)) >= MIN_CORES


def running() -> bool:
    return _helper is not None


def converted(dwg_path: Path) -> Optional[Path]:
    """The DXF of this very DWG, ready to be read, or None."""
    helper = _helper
    if helper is None or not helper.is_for(dwg_path):
        return None
    found = helper.wait(_DXF, TIMEOUT_S)
    if found is None:
        drop()
        return None
    return Path(os.fsdecode(found))


def scene(document):
    """The picture of ``document``, just read, or None: draw it yourself.
    Either way the helper is done."""
    helper = _helper
    if helper is None or document.path is None or not helper.is_for(document.path):
        return None
    try:
        if helper.wait(_DRAWING, GRACE_S) is None:
            return None
        found = helper.wait(_SCENE, TIMEOUT_S)
        if found is None:
            return None
        import pickle

        seen, picture = pickle.loads(found)
        if seen != _circumstances(document):
            return None
        from core import ole

        ole.find_pictures(document, picture)
        # what the regen would have left read: the referenced drawings
        from core import xrefs

        xrefs.preload(document)
        return picture
    except Exception:                         # noqa: BLE001 - never an error
        return None
    finally:
        drop()


def owns(path: Path) -> bool:
    """Is this file the helper's? It may still be reading it, and its folder
    goes with it."""
    return _helper is not None and Path(_helper.folder) in Path(path).parents


def drop() -> None:
    """Stop the helper and forget it."""
    global _helper
    helper, _helper = _helper, None
    if helper is not None:
        helper.stop()


def _identity(path: Path) -> tuple:
    stat = path.stat()
    return str(path.resolve()), stat.st_mtime_ns, stat.st_size


def _circumstances(document) -> tuple:
    """What the picture depends on besides the file."""
    from core import window_colors
    from render.backend import viewres

    db = document.doc.entitydb
    return (len(db), str(db.handles),
            window_colors.background("model"), window_colors.background("sheet"),
            viewres(), os.environ.get("INGECAD_NO_INSTANCING", ""))


class _Helper:
    """The forked process, seen from the program."""

    def __init__(self, path: Path) -> None:
        self._identity = _identity(path)
        #: all the helper's temporary files are in here
        self.folder = tempfile.mkdtemp(prefix="ingecad-ahead-")
        self._arrived: dict[bytes, bytes] = {}
        self._fd, theirs = os.pipe()         # closed by itself on an exec
        me = os.getpid()
        self._pid = os.fork()
        if self._pid == 0:
            os.close(self._fd)
            try:
                _prepare(path, theirs, self.folder, me)
            finally:
                os._exit(0)
        os.close(theirs)
        try:
            os.setpgid(self._pid, self._pid)  # it does too: whoever is first
        except OSError:
            pass
        atexit.register(self.stop)

    def is_for(self, path: Path) -> bool:
        try:
            return _identity(Path(path)) == self._identity
        except OSError:
            return False

    def wait(self, kind: bytes, seconds: float) -> Optional[bytes]:
        """A message of the helper's, or None: it is late, or it is gone."""
        until = time.monotonic() + seconds
        while kind not in self._arrived:
            head = self._read(_HEAD.size, until)
            if head is None:
                return None
            arrived, size = _HEAD.unpack(head)
            body = self._read(size, time.monotonic() + TIMEOUT_S)
            if body is None:
                return None
            self._arrived[arrived] = body
        return self._arrived[kind]

    def _read(self, size: int, until: float) -> Optional[bytes]:
        found = bytearray()
        while len(found) < size:
            ready, _, _ = select.select(
                [self._fd], [], [], max(0.0, until - time.monotonic()))
            if not ready:
                return None
            piece = os.read(self._fd, min(size - len(found), 1 << 20))
            if not piece:
                return None                   # it ended
            found += piece
        return bytes(found)

    def stop(self) -> None:
        if self._pid is None:
            return
        pid, self._pid = self._pid, None
        atexit.unregister(self.stop)
        for end in (lambda: os.killpg(pid, signal.SIGKILL),   # with its workers
                    lambda: os.kill(pid, signal.SIGKILL),
                    lambda: os.waitpid(pid, 0),
                    lambda: os.close(self._fd)):
            try:
                end()
            except OSError:
                pass
        shutil.rmtree(self.folder, ignore_errors=True)


# -- in the helper ------------------------------------------------------------

def _prepare(path: Path, out: int, folder: str, parent: int) -> None:
    """The helper's whole life. It ends without a word when anything fails."""
    import gc

    gc.disable()                              # it lives for a second or two
    try:
        _die_with(parent, folder)
        tempfile.tempdir = folder
        os.environ["XDG_RUNTIME_DIR"] = folder       # core.site stages there

        def send(kind: bytes, body: bytes = b"") -> None:
            for part in (_HEAD.pack(kind, len(body)), body):
                view = memoryview(part)
                while view:
                    view = view[os.write(out, view):]

        _draw(path, send)
    except BrokenPipeError:                   # nobody is listening any more
        shutil.rmtree(folder, ignore_errors=True)
    except BaseException:                     # noqa: BLE001 - see the module
        pass                                  # the program does it by itself


def _draw(path: Path, send) -> None:
    dwg = path.suffix.lower() == ".dwg"
    if dwg:
        from formats import dwg_bridge

        dwg_bridge.convert_ahead(path)        # while the modules are imported
    # the program's settings, by the names main() gives it
    from PySide6.QtCore import QCoreApplication

    QCoreApplication.setApplicationName("IngeCAD")
    QCoreApplication.setOrganizationName("IngeCAD")
    from core import site

    site.install_defaults("IngeCAD", "IngeCAD")
    from core.document import Document
    from render.backend import build_scene

    if dwg:
        dxf = dwg_bridge.dwg_to_dxf(path)
        send(_DXF, os.fsencode(dxf))
        document = dwg_bridge.load_dwg(path, dxf_path=dxf)
    else:
        document = Document.load(path)
    send(_DRAWING)
    circumstances = _circumstances(document)
    picture = build_scene(document)
    import pickle

    from core import ole

    ole.name_pictures(document, picture)
    send(_SCENE, pickle.dumps((circumstances, picture), protocol=5))


def _die_with(parent: int, folder: str) -> None:
    """Whatever ends the program ends the helper, and the regen's workers."""
    import ctypes

    os.setpgid(0, 0)

    def end(*_args) -> None:
        shutil.rmtree(folder, ignore_errors=True)
        os.killpg(0, signal.SIGKILL)

    signal.signal(signal.SIGTERM, end)
    PR_SET_PDEATHSIG = 1
    ctypes.CDLL(None).prctl(PR_SET_PDEATHSIG, int(signal.SIGTERM), 0, 0, 0)
    if os.getppid() != parent:                # it ended before we asked
        end()
