# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Lightweight JSON-based UI translation (ported from IngeTrazo).

English is the *source* language: the keys passed to :func:`tr` are the English
strings themselves, so any untranslated string falls back to readable English
instead of a cryptic key. A language ships as a folder under ``i18n/`` -- see
:mod:`core.i18n.packs` for the layout and for the flat files it still reads.

⚠️ **What you read is translatable; what you type is English.** The command
line stays English in every language, so the option keys inside a prompt are
never translated away: ``[Suprimir(D)]`` keeps the ``D`` the parser wants.
``tests/test_i18n_prompt_keys.py`` enforces that on every language file.

This deliberately avoids Qt's ``.ts``/``.qm`` + Linguist toolchain to stay
dependency-free, matching the project's minimal stack.

Usage::

    from core.i18n import tr
    label = tr("File")                         # -> "Archivo" in Spanish
    msg = tr("Opened {name}", name="plan.dxf")  # interpolates after lookup
"""
from __future__ import annotations

import os
from pathlib import Path

from core.paths import app_root

from . import commands as _commands
from .packs import LanguagePack, discover

__all__ = ["tr", "set_language", "current_language", "available_languages",
           "language_packs", "language_name", "command_names", "LanguagePack",
           "i18n_dir"]

_catalog: dict[str, str] = {}
_command_names: dict[str, str] = {}
_lang = "en"
#: The last listing of the packs' folder, and the packs found in it.
_found = None


def i18n_dir() -> Path:
    """Where the language packs live (resolved late, for frozen bundles)."""
    return app_root() / "i18n"


def language_packs() -> dict[str, LanguagePack]:
    """Every installed language, keyed by code.

    Always current, so a language dropped in while the app runs shows up on
    the next menu build; the packs' own files are read again only when the
    listing of the folder says something changed (a start asks eight times).
    """
    global _found
    folder = i18n_dir()
    try:
        with os.scandir(folder) as entries:
            now = (folder, sorted((e.name, e.stat().st_mtime_ns) for e in entries))
    except OSError:
        return discover(folder)
    if _found is None or _found[0] != now:
        _found = now, discover(folder)
    return dict(_found[1])


def available_languages() -> list[str]:
    """Installed language codes, sorted (e.g. ``["en", "es"]``)."""
    return sorted(language_packs())


def language_name(code: str) -> str:
    """The language's own name, for a menu that reads in any active language."""
    pack = language_packs().get(code)
    return pack.name if pack else code


#: Extra pack roots (a plugin's ``i18n/``), merged after the app's own,
#: with how many windows registered each: the catalog is process-wide and
#: a plugin's pack leaves only when the last window lets go of it.
_pack_dirs: list[Path] = []
_pack_refs: dict[Path, int] = {}


def register_pack_dir(path: Path) -> None:
    """A plugin's ``i18n/`` joins the active language: its ``<lang>/ui.json``
    adds the strings the app's catalog does not have (the app wins a clash)
    and its ``<lang>/commands.json`` adds localized command names."""
    path = Path(path)
    _pack_refs[path] = _pack_refs.get(path, 0) + 1
    if path not in _pack_dirs:
        _pack_dirs.append(path)
        set_language(_lang)


def unregister_pack_dir(path: Path) -> None:
    path = Path(path)
    if path not in _pack_refs:
        return
    _pack_refs[path] -= 1
    if _pack_refs[path] <= 0:
        _pack_refs.pop(path, None)
        _pack_dirs.remove(path)
        set_language(_lang)


def pack_dirs() -> list[Path]:
    return list(_pack_dirs)


def extra_pack(root: Path, lang: str):
    """The pack a plugin folder holds for ``lang`` (``<root>/<lang>/``), or
    None when it ships nothing for that language."""
    from .packs import LanguagePack

    folder = Path(root) / lang
    if not folder.is_dir():
        return None
    ui = folder / "ui.json"
    commands = folder / "commands.json"
    return LanguagePack(code=lang, name=lang,
                        catalog=ui if ui.is_file() else None,
                        commands=commands if commands.is_file() else None)


def set_language(lang: str) -> None:
    """Activate ``lang`` for subsequent :func:`tr` calls.

    English, an unknown code or a broken file all load an empty catalog, so
    ``tr`` returns the source string unchanged. The packs of the active
    plugins (:func:`register_pack_dir`) are merged after the app's own.
    """
    global _catalog, _command_names, _lang
    _lang = lang or "en"
    pack = language_packs().get(_lang)
    catalog = dict(pack.load()) if pack is not None else {}
    names = dict(_commands.table(pack)) if pack is not None else {}
    for root in _pack_dirs:
        extra = extra_pack(root, _lang)
        if extra is None:
            continue
        for key, value in extra.load().items():
            catalog.setdefault(key, value)
        for token, english in _commands.table(extra).items():
            names.setdefault(token, english)
    _catalog = catalog
    _command_names = names
    _every_command_name.clear()      # packs or language changed: recompute


def current_language() -> str:
    return _lang


def catalog() -> dict[str, str]:
    """The active language's ``{English: translation}`` (a copy): what a live
    language switch reads to find the English behind a text on screen."""
    return dict(_catalog)


def command_names() -> dict[str, str]:
    """``{typed token: English command}`` for the active language.

    Empty for English, and empty for any language that ships no
    ``commands.json`` -- which is most of them, and perfectly fine.
    """
    return _command_names


def every_command_name() -> dict[str, str]:
    """``{localized name: English command}`` across every installed pack.

    What an alias target is looked up in: a Spanish AutoCAD ``acad.pgp``
    says ``DE, *DESPLAZA`` whatever language the interface is in. The
    active language comes first; no pack may shadow an English name.
    """
    if _every_command_name:
        return _every_command_name
    names = dict(_command_names)
    for code, pack in sorted(language_packs().items()):
        for token, english in _commands.table(pack).items():
            names.setdefault(token, english)
        for root in _pack_dirs:
            extra = extra_pack(root, code)
            if extra is not None:
                for token, english in _commands.table(extra).items():
                    names.setdefault(token, english)
    _every_command_name.update(names)
    return _every_command_name


#: every_command_name()'s answer, until the language or the packs change.
_every_command_name: dict[str, str] = {}


def tr_context(key: str) -> str:
    """Translate ``"context|text"``: one English word that two languages
    split, like "Dimension" -- the menu is "Acotar", the object "Cota".
    Untranslated, it reads as the text after the bar."""
    found = _catalog.get(key)
    return found if found is not None else key.split("|", 1)[-1]


def tr(text: str, /, **kwargs) -> str:
    """Translate ``text`` into the active language; interpolate ``kwargs``.

    ``.format`` runs only when keyword arguments are given, so source strings
    that contain literal braces are safe when called without kwargs.
    """
    out = _catalog.get(text, text)
    if kwargs:
        try:
            out = out.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            out = text.format(**kwargs)
    return out
