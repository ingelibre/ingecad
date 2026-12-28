# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""DWG <-> DXF bridge through a satellite process: LibreDWG.

DWG is never parsed inside the app (architectural principle #2): the
LibreDWG command-line tools run as external converters, the same satellite
pattern IngeTrazo uses for skp2dae. The user double-clicks a ``.dwg`` and
never sees the intermediate DXF.

Search order for the tools: the bundle shipped with IngeCAD
(``vendor/libredwg/bin``), then the system PATH. IngeCAD ships a patched
LibreDWG that reads DWG up to r2018 and writes r2000; r2013/r2018 write
support arrives with LibreDWG Track L progress (no proprietary satellite).
"""
from __future__ import annotations

import atexit
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from core import paths
from core.paths import app_root

_VENDOR_BIN = app_root() / "vendor" / "libredwg" / "bin"
_TIMEOUT = 300  # seconds; big real-world DWGs convert in well under this


class DwgBridgeError(Exception):
    """A DWG conversion failed or no converter is available."""


def _find_tool(name: str) -> Optional[Path]:
    # Windows: the converters are dwg2dxf.exe and so on (#28)
    exe = name + ".exe" if paths.on_windows() else name
    bundled = _VENDOR_BIN / exe
    if bundled.is_file():
        return bundled
    system = shutil.which(name)
    return Path(system) if system else None


def quiet_process() -> dict:
    """subprocess keywords for a console program run from the GUI: on
    Windows, without CREATE_NO_WINDOW every conversion flashes a black
    terminal window (#28). Nothing elsewhere."""
    if paths.on_windows():
        # the constant only exists in Windows' subprocess; its documented value
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def find_dwg2dxf() -> Optional[Path]:
    return _find_tool("dwg2dxf")


def find_dxf2dwg() -> Optional[Path]:
    return _find_tool("dxf2dwg")


def converter_path(name: str) -> Optional[Path]:
    """Any LibreDWG tool we ship, by name (``dwgbmp`` for thumbnails)."""
    return _find_tool(name)


def have_dwg_support() -> bool:
    """Can we read a DWG at all (LibreDWG's dwg2dxf)."""
    return find_dwg2dxf() is not None


def dwg_write_engine(version: str = "r2000") -> str:
    """Which satellite writes DWG *version*: ``"libredwg"`` (bundled), or
    ``""`` when it is missing."""
    return "libredwg" if find_dxf2dwg() is not None else ""


def converters_status() -> list[tuple[str, Optional[Path]]]:
    """Every DWG satellite and where it was found (``--check``, About)."""
    return [("LibreDWG dwg2dxf", find_dwg2dxf()),
            ("LibreDWG dxf2dwg", find_dxf2dwg())]


def _run(cmd: list[str], out_path: Path) -> str:
    """Run a converter; return its stderr so callers can inspect warnings."""
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            # The converter echoes names from the drawing into its warnings,
            # and those are in the file's own codepage, not UTF-8: a layer
            # called CAÑERÍAS made the decode raise and took the whole save
            # down with it. Its log is diagnostics — never a reason to fail.
            encoding="utf-8",
            errors="replace",
            timeout=_TIMEOUT,
            check=False,
            **quiet_process(),
        )
    except subprocess.TimeoutExpired as exc:
        raise DwgBridgeError(f"converter timed out: {' '.join(cmd)}") from exc
    # LibreDWG often exits non-zero on recoverable warnings while still
    # writing a usable file — the output's existence is the real verdict.
    if not out_path.is_file() or out_path.stat().st_size == 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
        raise DwgBridgeError(
            "conversion produced no output: " + (" | ".join(tail) or f"rc={proc.returncode}")
        )
    return proc.stderr or ""


#: Sections whose objects carry a handle in group 5. HEADER is excluded on
#: purpose: there group 5 is the *value* of $HANDSEED, not an object handle.
_HANDLE_SECTIONS = frozenset({b"TABLES", b"BLOCKS", b"ENTITIES", b"OBJECTS"})

#: Handles above this are already corrupt (real ones stay far below), so they
#: must not drag the fresh-handle counter into nonsense.
_MAX_SANE_HANDLE = 1 << 32


def _repair_handles(dxf_path: Path) -> tuple[int, int]:
    r"""Drop null handles and renumber repeated ones in the DXF LibreDWG
    wrote; returns how many of each.

    Null: LibreDWG 0.14 emits ENDBLK entities with handle 0 ("Empty ENDBLK"
    warning), which ezdxf rejects even in recover mode; with the pair gone,
    it assigns a fresh handle.

    Repeated: LibreDWG emits some objects (LAYOUT, GROUP,
    ACDBPLACEHOLDER...) with a handle that already belongs to a table record.
    ezdxf resolves a handle to whichever object it read *last*, and one
    collision is enough to lose the whole drawing: when handle 2 (the
    ``*Model_Space`` BLOCK_RECORD) is stolen, ezdxf reports either
    ``expected BLOCK_RECORD(#2) for layout 'Model'`` or
    ``Invalid DXF attribute "paperspace" for entity LAYOUT`` and refuses the
    file. The first user of a handle keeps it -- table records are written
    before the OBJECTS section, so the first one is the legitimate owner --
    and later claimants are renumbered above every handle in the file.
    Anything that referenced a renumbered object was already ambiguous, so
    nothing that resolved before stops resolving. Reported upstream as
    LibreDWG#1356.

    One read, one pass and at most one write for both: every DWG opened waits
    for this. The file is a strict stream of code/value line pairs, so only
    the pairs of four group codes are looked at, and numpy finds them without
    splitting the file into millions of strings. Lines end at "\n" alone:
    text would also break on \x0b, \x1c or \x85, which real drawings carry,
    and every pair after the first phantom line would be off by one.
    """
    import numpy as np

    data = dxf_path.read_bytes()
    chars = np.frombuffer(data, np.uint8)
    ends = np.append(np.flatnonzero(chars == 10), len(data))
    starts = np.concatenate(([0], ends[:-1] + 1))
    pairs = len(ends) // 2
    # a one-digit code: its last character, alone or after the padding
    first, last = starts[0:2 * pairs:2], ends[0:2 * pairs:2] - 1
    last = last - ((last > first) & (chars[last] == 13))       # "\r\n"
    marks = np.flatnonzero(
        (last >= first) & np.isin(chars[last], np.frombuffer(b"0259", np.uint8))
        & ((last == first) | (chars[last - 1] == 32)))
    codes = chars[last[marks]].tobytes().decode("ascii")

    null: list[int] = []               # pairs to drop
    spots: list[tuple[int, str]] = []  # (pair, handle)
    seed_at: Optional[int] = None
    section: Optional[bytes] = None
    expecting = False  # a 0/NAME was just seen, its group 5 is still pending
    seeding = False    # the pair before was 9/$HANDSEED
    value_from = starts[2 * marks + 1].tolist()
    value_to = ends[2 * marks + 1].tolist()
    for pair, code, begin, end in zip(marks.tolist(), codes, value_from, value_to):
        value = data[begin:end].strip()
        if code == "5":
            if value == b"0":
                null.append(pair)
            elif seeding:
                seed_at = pair
            elif expecting and section in _HANDLE_SECTIONS:
                spots.append((pair, value.decode("latin-1")))
                expecting = False
        elif code == "0":
            if value == b"ENDSEC":
                section = None
            expecting = value not in (b"SECTION", b"ENDSEC", b"EOF")
        elif code == "2" and section is None:
            section = value  # the 2/<name> right after 0/SECTION
        seeding = code == "9" and value == b"$HANDSEED"

    # keep the first claimant, renumber the rest
    seen: set[str] = set()
    collisions: list[int] = []
    for pair, handle in spots:
        if handle in seen:
            collisions.append(pair)
        else:
            seen.add(handle)
    if not null and not collisions:
        return 0, 0
    # (from, to, what goes there instead)
    edits = [(starts[2 * pair], ends[2 * pair + 1] + 1, b"") for pair in null]
    if collisions:
        sane = []
        for handle in seen:
            try:
                number = int(handle, 16)
            except ValueError:
                continue
            if number < _MAX_SANE_HANDLE:
                sane.append(number)
        nxt = max(sane, default=0) + 1

        def replace(pair: int, number: int) -> None:
            edits.append((starts[2 * pair + 1], ends[2 * pair + 1], b"%X" % number))

        for pair in collisions:
            while format(nxt, "X") in seen:
                nxt += 1
            replace(pair, nxt)
            nxt += 1
        # $HANDSEED above everything handed out, or a later writer collides
        if seed_at is not None:
            replace(seed_at, nxt)
    out, done = [], 0
    for begin, end, text in sorted(edits):
        out += (data[done:begin], text)
        done = end
    out.append(data[done:])
    dxf_path.write_bytes(b"".join(out))
    return len(null), len(collisions)


def dwg_to_dxf(dwg_path: Path) -> Path:
    """Convert a DWG to a temporary DXF; returns the DXF path.

    The temp file lands in a fresh ASCII-only directory: satellite argv
    encoding is a known gotcha family (skp2dae), so the *output* side stays
    plain even when the input drawing name carries accents.
    """
    from core import ahead

    out_dxf = ahead.converted(dwg_path)
    if out_dxf is not None:
        return out_dxf                        # handles and all
    out_dxf = _converted_ahead(dwg_path) or _convert_dwg(dwg_path)
    _repair_handles(out_dxf)
    return out_dxf


#: The conversion started before anything asked for it: (what the DWG was
#: then, the process, its DXF), or None.
_ahead: Optional[tuple] = None


def _identity(path: Path) -> tuple:
    stat = path.stat()
    return str(path.resolve()), stat.st_mtime_ns, stat.st_size


def convert_ahead(dwg_path: Path) -> None:
    """Start converting a DWG that is about to be opened, and return.

    A double-clicked drawing waits for the window to be built before it is
    opened, and the converter is another process: it can work meanwhile.
    :func:`dwg_to_dxf` picks the result up if the file is still the same.
    Never an error: whatever goes wrong here, the usual conversion follows
    and reports it. A bare process, no thread: a collection in a Python
    thread may destroy Qt objects off the GUI's (core.gc_guard).
    """
    global _ahead
    tool = find_dwg2dxf()
    if tool is None or _ahead is not None:
        return
    folder = None
    try:
        identity = _identity(Path(dwg_path))
        folder = Path(tempfile.mkdtemp(prefix="ingecad-dwg-"))
        out_dxf = folder / "converted.dxf"
        process = subprocess.Popen(
            [str(tool), "-y", "-o", str(out_dxf), str(dwg_path)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, **quiet_process())
    except OSError:
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)
        return
    _ahead = identity, process, out_dxf
    atexit.register(_drop_ahead)


def _drop_ahead() -> None:
    """Stop and forget a conversion nobody collected."""
    global _ahead
    if _ahead is None:
        return
    _identity_then, process, out_dxf = _ahead
    _ahead = None
    if process.poll() is None:
        process.kill()
        process.wait()
    _discard_temp_dxf(out_dxf)


def _converted_ahead(dwg_path: Path) -> Optional[Path]:
    """The DXF :func:`convert_ahead` made of this very file, once done; None
    if it did not, it failed, or the file changed since."""
    global _ahead
    if _ahead is None:
        return None
    identity, process, out_dxf = _ahead
    try:
        if _identity(Path(dwg_path)) != identity:
            return None                       # another drawing: it may be next
        process.wait(timeout=_TIMEOUT)
        # a non-zero exit is no verdict (see _run); a killed process is
        if process.returncode >= 0 and out_dxf.stat().st_size > 0:
            _ahead = None
            return out_dxf
    except (OSError, subprocess.TimeoutExpired):
        pass
    _drop_ahead()
    return None


def _convert_dwg(dwg_path: Path) -> Path:
    """dwg2dxf into a fresh temporary folder, as LibreDWG writes it: the
    fix-ups ezdxf needs to parse it are :func:`dwg_to_dxf`'s."""
    tool = find_dwg2dxf()
    dwg_path = Path(dwg_path)
    out_dir = Path(tempfile.mkdtemp(prefix="ingecad-dwg-"))
    out_dxf = out_dir / "converted.dxf"
    if tool is None:
        raise DwgBridgeError("no DWG converter available (LibreDWG dwg2dxf)")
    _run([str(tool), "-y", "-o", str(out_dxf), str(dwg_path)], out_dxf)
    return out_dxf


def _discard_temp_dxf(dxf_path: Path) -> None:
    """Remove a directory ``dwg_to_dxf`` made, once its DXF has been read.

    ``ezdxf.readfile`` loads the whole document into memory, so the DXF is
    disposable the moment it returns — and on most desktops ``/tmp`` is a
    tmpfs, which makes a leaked 50 MB DXF per opened drawing 50 MB of RAM that
    never comes back. Recognised by prefix and no other way: tests monkeypatch
    ``dwg_to_dxf`` to hand back fixture paths that must survive.
    """
    from core import ahead

    if ahead.owns(dxf_path):
        return
    parent = dxf_path.parent
    if parent.name.startswith("ingecad-dwg-"):
        shutil.rmtree(parent, ignore_errors=True)


def load_dwg(dwg_path: Path, progress=None, dxf_path: Optional[Path] = None):
    """Open a DWG as a Document via LibreDWG.

    ``dxf_path`` is its conversion when the caller has it (from
    :func:`dwg_to_dxf`), and stays the caller's.

    LibreDWG reads up to r2018. Output is validated — for some r2013+
    drawings (AcDs segments) it can emit structurally broken DXF where
    recover salvages the entity database but modelspace comes out empty.
    A published sheet with content only in a paperspace layout is a
    legitimate empty-modelspace case (the renderer falls back to it).
    """
    from core.document import Document

    from core.encoding import (decode_escapes_in_document, repair_dimension_rotation,
                               repair_dimstyle_defaults, repair_invalid_defaults)

    dwg_path = Path(dwg_path)
    ours = dxf_path is None
    if ours:
        dxf_path = dwg_to_dxf(dwg_path)
    from core import times

    times.mark("DWG converted")
    if progress is not None:
        progress("Reading the drawing...")     # the DWG is now a DXF
    try:
        document = Document.load(dxf_path)
    finally:
        if ours:
            _discard_temp_dxf(dxf_path)
    # \U+xxxx is what AutoCAD writes for a character its codepage cannot
    # hold — and what we write ourselves on save (see core.encoding). ezdxf
    # does not decode it, so without this the canvas shows the raw code.
    decode_escapes_in_document(document.doc)
    # DWGs IngeCAD saved before v0.4.5 carry zeroed MTEXT spacing (the
    # missing-group-becomes-zero bug this same module now writes around):
    # normalize them so those files render right again.
    repair_invalid_defaults(document.doc)
    # LibreDWG leaves a DIMSTYLE's zeros implicit; ezdxf would read some of
    # them as its own non-zero defaults (DIMZIN 8 dropped trailing zeros).
    repair_dimstyle_defaults(document.doc)
    # DWGs IngeCAD saved before 2026-10-28 lost every dimension's rotation
    # (a LibreDWG import bug, now patched): the block still shows it.
    repair_dimension_rotation(document.doc)
    # The viewport numbers a DWG does not store are Document.load's business
    # (core.layouts.repair_viewports): it must see them before anything else.
    document.path = dwg_path
    if len(document.doc.modelspace()) > 0:
        return document
    # Empty modelspace is legitimate for published sheets (ArchiCAD etc.):
    # the content lives in a paperspace layout and the renderer falls back
    # to it. Only a big entitydb with NO layout content anywhere means the
    # conversion salvaged structure but lost the drawing.
    if any(len(layout) > 0 for layout in document.doc.layouts
           if layout.name != "Model"):
        return document
    if len(document.doc.entitydb) <= 100:
        return document
    from core.i18n import tr

    raise DwgBridgeError(
        tr("LibreDWG could not fully convert this DWG. The file may be "
           "damaged or use an unsupported AutoCAD feature.")
    )


def _converter_errors(stderr: str) -> list[str]:
    """Genuinely fatal-looking lines the LibreDWG writer emitted.

    NOTE: "Duplicate handle ..." is deliberately excluded — LibreDWG logs it
    from a relative-handle optimisation even for files that open perfectly, so
    it is noise here, not a verdict. The reliable net is the entity-count
    re-read below; this only flags other, rarer hard errors.
    """
    hits: list[str] = []
    for line in (stderr or "").splitlines():
        s = line.strip()
        if not s or "Duplicate handle" in s:
            continue
        if (s.startswith("ERROR")
                or "can't be cast" in s
                or "improperly read" in s
                or "out of memory" in s.lower()):
            hits.append(s)
    return hits


#: Entities that belong to the one before them, not to the space.
_SUBENTITIES = frozenset((b"VERTEX", b"SEQEND", b"ATTRIB"))


def _modelspace_count(dxf_path: Path) -> int:
    """Count model-space entities in a DXF, read as a stream of tag pairs.

    The ENTITIES section's entities minus paper space (67=1) and the
    sub-entities of a POLYLINE or an INSERT: what ``len(doc.modelspace())``
    says, without building the document. The verification of every DWG
    save used to load the whole plan twice with ezdxf just for this -- 5 of
    the 13 s Ctrl+S took on Plaza Yanque, holding the GIL long enough to
    freeze the window. Same count on 42 real plans, 17x faster, and it
    reads a file ezdxf would reject, which recover used to salvage.
    """
    count = 0
    in_entities = False
    counting = False          # the entity being read counts unless 67=1
    with open(dxf_path, "rb") as fh:
        lines = iter(fh)
        for code in lines:
            code = code.strip()
            value = next(lines, b"").strip()
            if code == b"0":
                if counting:
                    count += 1
                    counting = False
                if value == b"SECTION":
                    in_entities = (next(lines, b"").strip() == b"2"
                                   and next(lines, b"").strip() == b"ENTITIES")
                elif value == b"ENDSEC":
                    in_entities = False
                elif in_entities and value not in _SUBENTITIES:
                    counting = True
            elif code == b"67" and value == b"1":
                counting = False      # paper space
    return count


_UNREADABLE = "could not re-open the saved DWG to verify it"


def verify_dwg(source_dxf: Path, dwg_path: Path, stderr: str = "",
               count=None) -> list[str]:
    """Check a just-written DWG and return human-readable warnings (empty = OK).

    Two cheap checks that need no proprietary tool:
    1. Did the LibreDWG writer raise any error while packing the file?
    2. Re-open the DWG and confirm the model-space entity count survived.

    This is a safety net, not a guarantee: a bug LibreDWG both writes AND
    reads the same wrong way (a "mirror" bug a strict parser would still
    reject) can slip through. The developer bench (ODA/BricsCAD) covers those.
    ``count()`` gives the source's count, if someone else is taking it.
    """
    from core.i18n import tr

    warnings: list[str] = []
    errors = _converter_errors(stderr)
    if errors:
        warnings.append(
            tr("the DWG writer reported internal errors while packing the "
               "file: {detail}", detail=_error_detail(errors)))
    try:
        n_src = count() if count is not None else _modelspace_count(source_dxf)
        back_dxf = _convert_dwg(dwg_path)     # counted raw: no ezdxf fix-ups
        try:
            n_back = _modelspace_count(back_dxf)
        finally:
            _discard_temp_dxf(back_dxf)
        # A drop means geometry was lost. Allow tiny bookkeeping deltas.
        if n_src and n_back < n_src:
            warnings.append(
                tr("some drawing objects did not survive the save "
                   "({before} → {after})", before=n_src, after=n_back))
    except Exception:
        warnings.append(tr(_UNREADABLE))
    return warnings


def _error_detail(errors: list[str], most: int = 3) -> str:
    """The writer's errors as the user reads them: the most frequent few,
    each once with its count, and how many other kinds there were."""
    from collections import Counter

    from core.i18n import tr

    counts = Counter(e.removeprefix("ERROR:").strip() for e in errors)
    shown = [f"«{text}» (×{n})" if n > 1 else f"«{text}»"
             for text, n in counts.most_common(most)]
    detail = "; ".join(shown)
    if len(counts) > most:
        detail += tr(" and {count} more", count=len(counts) - most)
    return detail


def write_dwg(dxf_path: Path, dwg_path: Path, version: str = "r2000") -> list[str]:
    """Write a DWG from a DXF through LibreDWG (bundled), then verify it.

    IngeCAD ships a patched LibreDWG and writes AutoCAD r2000 (opens in every
    AutoCAD/BricsCAD since 2000). r2000 is an older container, so paper-space
    layout settings and a few r2013+ display features are simplified on the
    way out; the geometry, layers, blocks, text and hatches round-trip
    faithfully. Returns verification warnings (empty list = clean save).

    ``dwg_path`` is replaced only by a finished DWG that reads back: if the
    converter fails, or writes something nobody can open, this raises and
    the file that was there stays as it was (core.safe_save).
    """
    from core.i18n import tr
    from core.safe_save import replacing

    dwg_path = Path(dwg_path)
    # the source's objects are counted while the converter, a process of its
    # own, reads the same file
    with ThreadPoolExecutor(1, thread_name_prefix="count") as counter, \
            replacing(dwg_path) as staged:
        counted = counter.submit(_modelspace_count, Path(dxf_path))
        stderr = dxf_to_dwg(dxf_path, staged, version)
        warnings = verify_dwg(Path(dxf_path), staged, stderr, counted.result)
        # without the reader nothing can be told either way: only warn
        if (find_dwg2dxf() is not None
                and tr(_UNREADABLE) in warnings):
            raise DwgBridgeError(
                tr("the DWG written could not be opened again, so the file "
                   "on disk was not changed. Save as DXF instead."))
    return warnings


def dxf_to_dwg(dxf_path: Path, dwg_path: Path, version: str = "r2000") -> str:
    """Convert a DXF to DWG with LibreDWG; return the converter's stderr."""
    engine = dwg_write_engine(version)
    dwg_path = Path(dwg_path)
    if engine == "libredwg":
        tool = find_dxf2dwg()
        return _run(
            [str(tool), "-y", "--as", version, "-o", str(dwg_path), str(Path(dxf_path))],
            dwg_path,
        )
    raise DwgBridgeError("no DWG writer available (LibreDWG dxf2dwg)")
