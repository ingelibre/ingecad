# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""A save that fails leaves the drawing on disk exactly as it was.

Reported on 2026-12-16: both formats were written straight over the file, so
a save that stopped halfway lost the old drawing as well as the new one.
"""
from __future__ import annotations

import errno
import os
import stat
import sys

import ezdxf
import pytest

from core import safe_save
from core.document import Document
from formats import dwg_bridge

needs_dwg = pytest.mark.skipif(
    dwg_bridge.find_dxf2dwg() is None or dwg_bridge.find_dwg2dxf() is None,
    reason="LibreDWG converters not built")
posix = pytest.mark.skipif(
    sys.platform == "win32" or getattr(os, "geteuid", lambda: 0)() == 0,
    reason="needs POSIX permissions, not root")


def _drawing(lines=1):
    doc = ezdxf.new("R2018", setup=True)
    for i in range(lines):
        doc.modelspace().add_line((0, i), (10, i))
    return Document(doc)


def _names(folder):
    return sorted(p.name for p in folder.iterdir())


def _disk_full_halfway(monkeypatch):
    def write(self, stream, fmt="asc"):
        stream.write("  0\nSECTION\n")
        stream.flush()
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(ezdxf.document.Drawing, "write", write)


def test_a_dxf_save_that_stops_halfway_keeps_the_old_file(tmp_path, monkeypatch):
    path = tmp_path / "plano.dxf"
    document = _drawing()
    document.save_as(path)
    before = path.read_bytes()
    document.dirty = True
    _disk_full_halfway(monkeypatch)
    with pytest.raises(OSError):
        document.save_as(path)
    assert path.read_bytes() == before
    assert document.dirty and document.doc.filename == str(path)
    assert _names(tmp_path) == ["plano.dxf"]


@pytest.mark.parametrize("suffix", [".dxf",
                                    pytest.param(".dwg", marks=needs_dwg)])
def test_the_previous_version_stays_as_bak(tmp_path, suffix):
    path = tmp_path / f"plano{suffix}"
    _drawing(1).save_as(path)
    assert _names(tmp_path) == [path.name]         # nothing to keep yet
    first = path.read_bytes()
    document = _drawing(3)
    document.save_as(path)
    assert (tmp_path / "plano.bak").read_bytes() == first
    assert path.read_bytes() != first
    assert _names(tmp_path) == ["plano.bak", path.name]
    if suffix == ".dxf":
        assert document.doc.filename == str(path)
        assert len(ezdxf.readfile(path).modelspace()) == 3


@needs_dwg
def test_a_converter_that_dies_keeps_the_old_dwg(tmp_path, monkeypatch):
    path = tmp_path / "plano.dwg"
    _drawing().save_as(path)
    before = path.read_bytes()
    # writes nothing: the old file used to pass for its output
    monkeypatch.setattr(dwg_bridge, "find_dxf2dwg", lambda: sys.executable)
    with pytest.raises(dwg_bridge.DwgBridgeError):
        _drawing(3).save_as(path)
    assert path.read_bytes() == before
    assert _names(tmp_path) == ["plano.dwg"]


@needs_dwg
def test_a_dwg_nobody_can_read_back_is_not_saved_over_the_old_one(
        tmp_path, monkeypatch):
    path = tmp_path / "plano.dwg"
    _drawing().save_as(path)
    before = path.read_bytes()

    def garbage(_dxf, dwg, _version="r2000"):
        dwg.write_bytes(b"AC1015 cut short")
        return ""
    monkeypatch.setattr(dwg_bridge, "dxf_to_dwg", garbage)
    with pytest.raises(dwg_bridge.DwgBridgeError, match="Save as DXF"):
        _drawing(3).save_as(path)
    assert path.read_bytes() == before
    assert _names(tmp_path) == ["plano.dwg"]


@posix
def test_links_and_permissions_survive(tmp_path):
    real = tmp_path / "real.dxf"
    _drawing().save_as(real)
    real.chmod(0o640)
    link = tmp_path / "link.dxf"
    link.symlink_to(real)
    _drawing(3).save_as(link)
    assert link.is_symlink()
    assert len(ezdxf.readfile(real).modelspace()) == 3
    assert stat.S_IMODE(real.stat().st_mode) == 0o640


@posix
def test_a_read_only_drawing_is_not_replaced(tmp_path):
    path = tmp_path / "plano.dxf"
    _drawing().save_as(path)
    before = path.read_bytes()
    path.chmod(0o444)
    with pytest.raises(PermissionError):
        _drawing(3).save_as(path)
    assert path.read_bytes() == before


@posix
def test_a_folder_that_takes_no_new_files_still_saves(tmp_path):
    path = tmp_path / "plano.dxf"
    _drawing().save_as(path)
    tmp_path.chmod(0o555)
    try:
        _drawing(3).save_as(path)
    finally:
        tmp_path.chmod(0o755)
    assert len(ezdxf.readfile(path).modelspace()) == 3


def test_overwriting_in_place_puts_the_old_contents_back(tmp_path, monkeypatch):
    target = tmp_path / "plano.dxf"
    target.write_bytes(b"old")
    real = safe_save.shutil.copyfile

    def copyfile(src, dst, **kw):
        if os.fspath(dst) == os.fspath(target) and "previous" not in str(src):
            target.write_bytes(b"ha")
            raise OSError(errno.EIO, "I/O error")
        return real(src, dst, **kw)
    monkeypatch.setattr(safe_save, "_swap", lambda *_: False)
    monkeypatch.setattr(safe_save.shutil, "copyfile", copyfile)
    with pytest.raises(OSError):
        with safe_save.replacing(target) as staged:
            staged.write_bytes(b"new contents")
    assert target.read_bytes() == b"old"


def _held_by_another_program(monkeypatch, target):
    """Windows, with the drawing open in a program that lets nobody write
    or rename it."""
    real = safe_save.shutil.copyfile

    def copyfile(src, dst, **kw):
        if os.fspath(target) in (os.fspath(src), os.fspath(dst)):
            raise PermissionError(errno.EACCES, "Permission denied", str(dst))
        return real(src, dst, **kw)
    monkeypatch.setattr(safe_save, "_swap", lambda *_: False)
    monkeypatch.setattr(safe_save.shutil, "copyfile", copyfile)


def test_a_save_that_fails_keeps_the_backup_there_was(tmp_path, monkeypatch):
    path = tmp_path / "plano.dxf"
    _drawing(1).save_as(path)
    first = path.read_bytes()
    _drawing(2).save_as(path)
    second = path.read_bytes()
    monkeypatch.setattr(safe_save.shutil, "copy2",
                        lambda src, dst: safe_save.Path(dst).write_bytes(
                            safe_save.Path(src).read_bytes()))
    _held_by_another_program(monkeypatch, path)
    with pytest.raises(safe_save.FileInUse) as caught:
        _drawing(3).save_as(path)
    assert path.read_bytes() == second
    assert (tmp_path / "plano.bak").read_bytes() == first
    assert _names(tmp_path) == ["plano.bak", "plano.dxf"]
    assert caught.value.filename == str(path)      # not a temporary folder


def test_a_file_in_use_is_said_so_and_save_as_names_the_tab(
        qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from views.main_window import MainWindow

    said = []
    monkeypatch.setattr(QMessageBox, "warning",
                        lambda _p, _t, text, *a: said.append(text))
    path = tmp_path / "plano.dxf"
    win = MainWindow()
    try:
        win.new_document()
        assert win._write_document(path)
        assert [b.text() for b in win._file_tabs.buttons] == ["plano.dxf"]
        monkeypatch.setattr(safe_save.shutil, "copy2",
                            lambda src, dst: safe_save.Path(dst).touch())
        _held_by_another_program(monkeypatch, path)
        assert not win._write_document(path)
        assert len(said) == 1
        assert "plano.dxf" in said[0] and str(tmp_path) not in said[0]
        assert "Errno" not in said[0]
    finally:
        win.document.dirty = False
        win.close()


def test_dxfout_that_fails_keeps_the_file_it_was_replacing(
        qapp, tmp_path, monkeypatch):
    from views.main_window import MainWindow

    out = tmp_path / "copia.dxf"
    _drawing().save_as(out)
    before = out.read_bytes()
    win = MainWindow()
    try:
        win.new_document("m")
        _disk_full_halfway(monkeypatch)
        win._cmd_dxfout(str(out))
        assert out.read_bytes() == before
    finally:
        win.document.dirty = False
        win.close()


def test_a_file_no_one_else_may_write_is_said_in_use_and_leaves_no_copy(
        tmp_path, monkeypatch):
    """A real Windows lock refuses every way of writing, the restoring copy
    included: it used to end in a path of the temporary folder."""
    import builtins
    import io

    target = tmp_path / "plan.dwg"
    target.write_bytes(b"old")
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(safe_save.tempfile, "tempdir", str(temp))
    monkeypatch.setattr(safe_save, "_swap", lambda staged, target: False)
    real = io.open

    def held(file, mode="r", *args, **kwargs):
        if str(file) == str(target) and set(mode) & set("wax+"):
            raise PermissionError(13, "Permission denied", str(file))
        return real(file, mode, *args, **kwargs)

    monkeypatch.setattr(io, "open", held)
    monkeypatch.setattr(builtins, "open", held)
    with pytest.raises(safe_save.FileInUse) as caught:
        with safe_save.replacing(target) as staged:
            staged.write_bytes(b"new")
    assert caught.value.filename == str(target)
    assert target.read_bytes() == b"old"
    assert list(temp.iterdir()) == []
    assert [p.name for p in tmp_path.iterdir() if p.is_file()] == ["plan.dwg"]
