# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The Windows installer (packaging/windows/ingecad.iss) speaks every
language it lists.

Inno Setup compiles a [Languages] entry whose [CustomMessages] miss a key,
and the wizard then shows that language an empty task label. ISCC only
runs in the Windows CI job, so this checks the script's text instead.
"""
from __future__ import annotations

import re
from pathlib import Path

ISS = (Path(__file__).resolve().parent.parent
       / "packaging" / "windows" / "ingecad.iss")


def _sections(text: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current = None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(";"):
            continue
        m = re.fullmatch(r"\[(\w+)\]", line)
        if m:
            current = sections.setdefault(m.group(1), [])
        elif current is not None:
            current.append(line)
    return sections


def _languages(sections) -> list[str]:
    return [re.match(r'Name:\s*"(\w+)"', line).group(1)
            for line in sections["Languages"]]


def _custom_messages(sections) -> dict[str, dict[str, str]]:
    messages: dict[str, dict[str, str]] = {}
    for line in sections["CustomMessages"]:
        key, _, value = line.partition("=")
        language, _, name = key.partition(".")
        messages.setdefault(language, {})[name] = value
    return messages


def test_the_script_is_utf8_with_a_bom():
    # without the BOM Inno Setup reads the script in the ANSI codepage and
    # every non-ASCII message (accents, Hangul) comes out garbled
    assert ISS.read_bytes().startswith(b"\xef\xbb\xbf")


def test_every_language_has_every_custom_message():
    sections = _sections(ISS.read_text(encoding="utf-8-sig"))
    languages = _languages(sections)
    messages = _custom_messages(sections)
    assert set(messages) == set(languages)
    keys = set(messages["english"])
    for language in languages:
        assert set(messages[language]) == keys, language
        assert all(value.strip() for value in messages[language].values()), language


def test_the_installer_speaks_korean():
    sections = _sections(ISS.read_text(encoding="utf-8-sig"))
    assert "korean" in _languages(sections)
    assert any(r"Languages\Korean.isl" in line for line in sections["Languages"])
