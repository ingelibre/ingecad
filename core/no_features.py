# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Do not let PySide read the source of every module that is imported.

After each import PySide looks for its own name in the module's source, to
know whether its optional ``snake_case`` feature may concern it: 479 modules
and 0.17 s of a start on Windows (2026-12-28). Nothing here uses the feature,
and code that does says so with an explicit ``from __feature__ import``. The
answer given is the one a module without source gets: ignore it.
"""
try:
    import PySide6.QtCore  # noqa: F401 - which brings the hook
    from shibokensupport import feature

    if callable(getattr(feature, "_mod_uses_pyside", None)):
        feature._mod_uses_pyside = lambda module: False
except ImportError:                           # another PySide: as it was
    pass
