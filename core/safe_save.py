# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""A save that cannot destroy the drawing it replaces.

Writing straight over the destination truncates it first: a full disk, a
converter that dies or a power cut halfway left neither the old drawing nor
the new one. Here the new file is written in full beside the old one,
flushed to the disk, and only then takes its name in one step. What it
replaces stays next to it as ``name.bak``, as in the classic CAD.
"""
from __future__ import annotations

import errno
import os
import shutil
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

#: No point in trying another way to write: there is nowhere to put it.
_NO_ROOM = {errno.ENOSPC, errno.EROFS, getattr(errno, "EDQUOT", errno.ENOSPC)}


def backup_path(path: Path) -> Path:
    """Where the previous version of *path* goes when it is saved over."""
    return Path(os.path.realpath(path)).with_suffix(".bak")


class FileInUse(PermissionError):
    """The finished drawing could not take the old one's place: another
    program holds the file, or the user may not write to it."""


@contextmanager
def replacing(path: Path) -> Iterator[Path]:
    """Yield a path to write the new file to; when the block ends well the
    file becomes *path*. If the block raises, *path* is left untouched.

    A symbolic link is followed, a read-only file is refused, and the
    permissions of the old file pass to the new one.
    """
    target = Path(os.path.realpath(path))
    exists = target.exists()
    if exists and not os.access(target, os.W_OK):
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(path))
    staged = target.with_name(f".ingecad-{uuid.uuid4().hex[:12]}{target.suffix}")
    folder: Optional[Path] = None
    backup: Optional[Path] = None
    try:
        # created and removed: a converter must find no file of that name,
        # or a run that wrote nothing would pass for one that did
        staged.open("xb").close()
        staged.unlink()
    except OSError as exc:
        if not exists or exc.errno in _NO_ROOM:
            raise
        # A folder we may not write in, holding a file we may
        folder = Path(tempfile.mkdtemp(prefix="ingecad-save-"))
        staged = folder / f"new{target.suffix}"
    try:
        yield staged
        _flush(staged)
        if exists:
            _take_permissions(target, staged)
            backup = _copy_for_backup(target)
        if folder is not None or not _swap(staged, target):
            _overwrite(staged, target)
        if backup is not None:
            _keep_backup(backup, target)
    finally:
        _remove(staged)
        if backup is not None:
            _remove(backup)
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)


def _remove(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _flush(path: Path) -> None:
    """The bytes on the disk before the name points at them."""
    with path.open("r+b") as handle:
        os.fsync(handle.fileno())


def _take_permissions(source: Path, dest: Path) -> None:
    try:
        shutil.copymode(source, dest)
        if hasattr(os, "chown"):
            old, new = source.stat(), dest.stat()
            if (old.st_uid, old.st_gid) != (new.st_uid, new.st_gid):
                os.chown(dest, old.st_uid, old.st_gid)
                shutil.copymode(source, dest)      # chown may drop bits
    except OSError:
        pass          # a file system without them (FAT, a network share)


def _copy_for_backup(target: Path) -> Optional[Path]:
    """Copy *target* beside it, to become its .bak once the save is done:
    a save that fails must not replace the backup with a copy of the
    drawing it left in place. The save itself is safe without a backup, so
    a disk with no room for the copy does not stop it (None)."""
    part = target.with_name(f".ingecad-{uuid.uuid4().hex[:12]}.bak")
    try:
        shutil.copy2(target, part)
    except OSError:
        _remove(part)
        return None
    return part


def _keep_backup(part: Path, target: Path) -> None:
    try:
        os.replace(part, backup_path(target))
    except OSError:
        pass          # replacing() takes the copy away


def _swap(staged: Path, target: Path) -> bool:
    """Give *staged* the name of *target*, in one step. An antivirus or an
    indexer may hold the old file for an instant on Windows: insist."""
    for pause in (0.1, 0.2, 0.4, 0):
        try:
            os.replace(staged, target)
        except PermissionError:
            if os.name != "nt":
                return False
            time.sleep(pause)
        except OSError:
            return False
        else:
            _flush_folder(target.parent)
            return True
    return False


def _flush_folder(folder: Path) -> None:
    if os.name == "nt":
        return
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _overwrite(staged: Path, target: Path) -> None:
    """Last resort, where the name cannot be swapped: copy the finished
    file over *target*, with the old contents at hand to put back."""
    if not target.exists():
        shutil.copyfile(staged, target)
        return
    try:
        # Opened without truncating: a program holding the file refuses
        # every write, the one that would put the old contents back too
        target.open("r+b").close()
    except PermissionError as exc:
        raise FileInUse(exc.errno, exc.strerror, str(target)) from exc
    folder = Path(tempfile.mkdtemp(prefix="ingecad-previous-"))
    previous = folder / target.name
    try:
        shutil.copyfile(target, previous)
    except OSError as exc:
        shutil.rmtree(folder, ignore_errors=True)
        if isinstance(exc, PermissionError):
            raise FileInUse(exc.errno, exc.strerror, str(target)) from exc
        raise
    try:
        shutil.copyfile(staged, target)
        _flush(target)
    except OSError as exc:
        try:
            shutil.copyfile(previous, target)
        except OSError:
            # the only good copy left: keep it and say where it is
            raise OSError(exc.errno, f"{exc.strerror} ({previous})") from exc
        shutil.rmtree(folder, ignore_errors=True)
        if isinstance(exc, PermissionError):
            raise FileInUse(exc.errno, exc.strerror, str(target)) from exc
        raise
    shutil.rmtree(folder, ignore_errors=True)
