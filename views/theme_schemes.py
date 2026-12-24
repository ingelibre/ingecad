# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The interface themes beyond Dark and Light, each a dozen shades.

The shades are IngeTrazo's, so both programs can wear the same theme:
Slate's neutral grey, Studio's near-black bars over mid-grey panels, and
three after the colour schemes of terminals (Solarized, Campbell and the
light Sand). ``views/theme.py`` asks here for every token and palette role
of such a theme: they are worked out from its shades, and any text is
strengthened until it reads on its ground. A new theme is one more entry.
"""
from __future__ import annotations

from functools import lru_cache

from PySide6.QtGui import QColor

#: key: (label, is it a light one, its shades)
#: deep: fields, lists, menu and title bars; window: panels; raised: toolbars
#: and headers; border: hairlines; edge: outlines; ink: the icons' lines.
SCHEMES: dict[str, tuple[str, bool, dict[str, str]]] = {
    "slate": ("Slate", False, {
        "deep": "#2a2b2d", "window": "#323335", "raised": "#38393b",
        "button": "#444548", "border": "#262728", "edge": "#4d4f53",
        "thumb": "#55575b", "grip": "#5a5c60", "active": "#6a6e76",
        "text": "#d6d7d9", "bright": "#eeeff1", "muted": "#9a9ca1",
        "disabled": "#707276", "ink": "#d2d3d6",
        "link": "#60a6e2", "shadow": "#0a0c0f"}),
    "studio": ("Studio", False, {
        "deep": "#1b1b1b", "window": "#404040", "raised": "#1f1f1f",
        "button": "#5c5c5c", "border": "#121212", "edge": "#585858",
        "thumb": "#646464", "grip": "#5a5a5a", "active": "#5a7fb8",
        "text": "#e6e6e6", "bright": "#ffffff", "muted": "#a0a0a0",
        "disabled": "#7a7a7a", "ink": "#d8d8d8",
        "link": "#71a8ff", "shadow": "#0a0c0f"}),
    "solarized": ("Solarized", False, {
        "deep": "#002730", "window": "#002b36", "raised": "#073642",
        "button": "#0d4452", "border": "#00202a", "edge": "#2a5561",
        "thumb": "#2f5f6b", "grip": "#3d6b76", "active": "#4f7f8c",
        "text": "#b4c0c0", "bright": "#eee8d5", "muted": "#839496",
        "disabled": "#586e75", "ink": "#c3cdcb",
        "link": "#2aa198", "shadow": "#0a0c0f"}),
    "campbell": ("Campbell", False, {
        "deep": "#0c0c0c", "window": "#161616", "raised": "#1f1f1f",
        "button": "#2d2d2d", "border": "#000000", "edge": "#3a3a3a",
        "thumb": "#3c3c3c", "grip": "#444444", "active": "#4a6fb5",
        "text": "#cccccc", "bright": "#f2f2f2", "muted": "#8a8a8a",
        "disabled": "#5a5a5a", "ink": "#cccccc",
        "link": "#61d6d6", "shadow": "#0a0c0f"}),
    "sand": ("Sand", True, {
        "deep": "#fdf6e3", "window": "#eee8d5", "raised": "#e6dfca",
        "button": "#f6f0dd", "border": "#d3cbb4", "edge": "#c5bda5",
        "thumb": "#c9c1a9", "grip": "#bdb59c", "active": "#93a1a1",
        "text": "#1f3138", "bright": "#073642", "muted": "#657b83",
        "disabled": "#a3a89a", "ink": "#26383f",
        "link": "#1d6fa5", "shadow": "#8a8470"}),
}


# -- colour arithmetic --------------------------------------------------------

def contrast(a: QColor, b: QColor) -> float:
    """The WCAG contrast ratio of two opaque colours, 1 to 21."""
    la, lb = sorted((_luminance(a), _luminance(b)))
    return (lb + 0.05) / (la + 0.05)


def _luminance(c: QColor) -> float:
    def linear(v: float) -> float:
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    return (0.2126 * linear(c.redF()) + 0.7152 * linear(c.greenF())
            + 0.0722 * linear(c.blueF()))


def mix(ground: str, over: str, share: float) -> str:
    """``over`` laid on ``ground``, letting 1 - ``share`` through."""
    a, b = QColor(ground), QColor(over)
    return QColor.fromRgbF(*(x + (y - x) * share for x, y in zip(
        a.getRgbF()[:3], b.getRgbF()[:3]))).name()


def readable(colour: str, dark: bool, least: float, *grounds: str) -> str:
    """``colour``, lightened on a dark theme and darkened on a light one
    until it has ``least`` contrast with each of ``grounds``."""
    result = QColor(colour)
    h, s, light, _a = result.getHslF()
    end = 1.0 if dark else 0.0
    while light != end and any(contrast(result, QColor(g)) < least
                               for g in grounds):
        light = min(1.0, light + 0.03) if dark else max(0.0, light - 0.03)
        result = QColor.fromHslF(max(h, 0.0), s, light)
    return result.name()


# -- a theme's colours --------------------------------------------------------

@lru_cache(maxsize=None)
def tokens(name: str) -> dict[str, str]:
    """The tokens this theme sets; the rest are Dark's or Light's."""
    _label, light, c = SCHEMES[name]
    dark = not light
    deep, window, raised = c["deep"], c["window"], c["raised"]

    def text(shade: str, *grounds: str, least: float = 4.6) -> str:
        return readable(c[shade], dark, least, *grounds)

    body = text("text", deep, window, raised, c["button"])
    muted = text("muted", deep, window)
    d = QColor(deep)
    return {
        "bar": raised,
        "panel": window, "well": deep,
        "command_history": f"rgba({d.red()}, {d.green()}, {d.blue()}, "
                           f"{205 if light else 150})",
        "well_alt": mix(deep, window, 0.4), "header": raised, "strip": deep,
        "hover": c["button"], "border": c["edge"], "row_line": c["border"],
        "frame": c["edge"],
        "text_well": body, "text_list": body, "text_side": body,
        "text_input": c["bright"], "text_section": body,
        "text_label": muted, "text_readonly": muted, "side_label": body,
        "note": muted, "aside": muted, "heading": c["bright"],
        "error": readable("#b3261e" if light else "#ff6b6b", dark, 4.6, deep),
        "ai_error": readable("#b3261e" if light else "#d9534f", dark, 4.6,
                             deep),
        "card_note": muted,
        "title_bg": deep, "title_text": body, "title_hover": c["border"]
        if light else c["button"],
        "grip": c["grip"], "active_tool": c["active"],
        "tab_bg": raised, "tab_border": c["edge"],
        "tab_text": text("muted", raised, deep), "tab_hover": body,
        "tab_on": c["bright"],
        "toggle_off": text("disabled", window, least=3.1),
        "toggle_on": c["bright"], "toggle_hover": c["thumb"],
        "menu_button": raised,
        "loading_bg": raised, "loading_border": c["edge"],
        "loading_text": body, "loading_note": text("muted", raised),
        "thumb": deep, "thumb_line": c["edge"],
        "edit_button": raised, "edit_field": deep, "edit_text": c["bright"],
        "edit_border": c["edge"],
        "ruler_tick": text("disabled", deep, least=3.1),
        "ruler_arrow": body, "ruler_tab": body,
        "sample": body, "sample_table": body,
        "icon": c["ink"], "icon_tick": c["bright"],
        "icon_dim": text("disabled", window, deep, raised, least=2.6),
        "icon_dim_fill": c["button"],
    }


@lru_cache(maxsize=None)
def roles(name: str) -> dict[str, str]:
    """The QPalette roles of this theme."""
    _label, light, c = SCHEMES[name]
    dark = not light
    body = tokens(name)["text_well"]
    return {
        "Window": c["window"], "WindowText": body, "Base": c["deep"],
        "AlternateBase": mix(c["deep"], c["window"], 0.4), "Text": body,
        "PlaceholderText": readable(c["muted"], dark, 4.6, c["deep"]),
        "Button": c["raised"], "ButtonText": body,
        "BrightText": tokens(name)["error"],
        "ToolTipBase": c["button"], "ToolTipText": c["bright"],
        "HighlightedText": "#ffffff",
        "Link": readable(c["link"], dark, 4.6, c["window"], c["deep"]),
        "Light": c["edge"], "Midlight": c["border"], "Mid": c["edge"],
        "Dark": c["border"], "Shadow": c["shadow"],
    }


def disabled(name: str) -> str:
    return SCHEMES[name][2]["disabled"]
