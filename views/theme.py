# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The interface theme: the one place a chrome colour is written (#48, #49).

Options > Display chooses Dark (the default), Light, the system's, or one of
``views/theme_schemes.py``, whose colours are worked out from a few shades.
Every widget, style sheet and painted icon asks here:

* ``color("note")`` -- a ``QColor`` of the theme in use.
* ``style(widget, "QLabel { color: @note; }")`` -- a style sheet written with
  ``@token`` names. The template stays on the widget, so a change of theme
  styles it again.
* ``themed_icon(key, painter)`` / ``file_icon(path)`` -- icons that a change
  of theme paints again, wherever an action, a button, a combo or a table
  header shows them.
* a widget with a ``theme_changed()`` method has it called after a change,
  for whatever it painted itself (item colours, HTML, pixmaps).

The drawing is not chrome: the canvas, its cursor, its previews and the
text box of the in-place editor follow the drawing's background, which is
its own setting (Options > Display > Colors), and no theme touches them.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QRect, QRectF, QSettings, QSize, Qt
from PySide6.QtGui import (QAction, QColor, QIcon, QImage, QPainter, QPalette,
                           QPen, QPixmap)
from PySide6.QtWidgets import (QMenuBar, QProxyStyle, QStyle, QToolBar,
                               QToolButton)

from views import theme_schemes as schemes
from views.theme_schemes import contrast, mix

SETTING = "display/theme"
DARK, LIGHT, SYSTEM = "dark", "light", "system"
#: what the user can choose, and how each is called
LABELS = {DARK: "Dark", LIGHT: "Light",
          **{key: label for key, (label, *_) in schemes.SCHEMES.items()},
          SYSTEM: "Follow the system"}
CHOICES = tuple(LABELS)
THEMES = tuple(key for key in CHOICES if key != SYSTEM)

#: The accent: the second object of every icon, the handles and the outline
#: of what is on. Green is IngeCAD's; Options > Display offers the others.
#: key: (label, on dark, on light) -- each reads on its own ground.
SETTING_ACCENT = "display/accent"
GREEN = "green"
ACCENTS: dict[str, tuple[str, str, str]] = {
    GREEN: ("IngeCAD green", "#8bd450", "#33780f"),
    "blue": ("Blue", "#8fb8d8", "#2a74b0"),
    "orange": ("Orange", "#f3843f", "#c2540f"),
    "red": ("Red", "#f0716c", "#c4262e"),
    "purple": ("Purple", "#c08ad8", "#8436a0"),
    "yellow": ("Yellow", "#f0c040", "#8a6400"),
    "grey": ("Light grey", "#b8bcc2", "#6a7078"),
    SYSTEM: ("Follow the system", "", ""),
}
#: Tokens painted in the accent.
_ACCENTED = ("icon_accent", "handle_hover", "toggle_border",
             "menu_button_border")
#: Grounds tinted with the accent: (the token under it, how much accent on
#: a dark theme, on a light one).
_TINTED = {
    "selected": ("panel", 0.28, 0.20),        # a chosen item, a pressed toggle
    "menu_button_hover": ("menu_button", 0.20, 0.18),
    "menu_button_pressed": ("menu_button", 0.36, 0.32),
    "edit_button_hover": ("edit_button", 0.14, 0.12),
    "edit_button_on": ("edit_button", 0.36, 0.32),
}

#: token: (dark, light). A dark value is what the interface always had.
_TOKENS: dict[str, tuple[str, str]] = {
    # -- surfaces
    "panel": ("#222933", "#edeef0"),          # a sidebar panel
    "bar": ("#222933", "#edeef0"),            # a toolbar, in a scheme
    "well": ("#1b2028", "#fbfbfc"),           # lists, inputs, the command line
    "command_history": ("rgba(27, 32, 40, 150)", "rgba(251, 251, 252, 205)"),
    "well_alt": ("#1f252e", "#f4f5f6"),       # every other row of a list
    "header": ("#29303a", "#e5e7ea"),         # a table's header
    "strip": ("#1b2028", "#dadce0"),          # behind the drawing tabs
    "text_selected": ("#ffffff", "#12263a"),  # on "selected"
    "hover": ("#333a45", "#dadce0"),
    "border": ("#343a44", "#cccfd4"),
    "row_line": ("#29303a", "#e5e7ea"),
    "frame": ("#444444", "#b4b9c0"),          # around a preview
    # -- text
    "text_well": ("#d8d8d8", "#1f2124"),
    "text_list": ("#d0d0d0", "#1f2124"),
    "text_side": ("#c8c8c8", "#2b2d31"),      # a panel's buttons and labels
    "text_input": ("#e0e0e0", "#1f2124"),
    "text_section": ("#c0c0c0", "#2b2d31"),
    "text_label": ("#a0a0a4", "#555b63"),     # a property's name
    "text_readonly": ("#808080", "#666c74"),
    "side_label": ("#b0b0b0", "#3f444b"),
    "note": ("#9aa0a6", "#5a6169"),           # the hint under a control
    "aside": ("#8a8f98", "#5a6169"),
    "heading": ("#cfd3d7", "#2b2d31"),
    "error": ("#ff0000", "#b3261e"),
    "ai_error": ("#d9534f", "#b3261e"),
    "card_note": ("palette(mid)", "#5a6169"),
    # -- title bar
    "title_bg": ("#222933", "#edeef0"),
    "title_text": ("#c8c8c8", "#2b2d31"),
    "title_hover": ("#333a45", "#cccfd4"),
    "title_close": ("#b0343c", "#b0343c"),
    "title_close_text": ("#ffffff", "#ffffff"),
    # -- drawing and layout tabs
    "grip": ("#485462", "#c8cbd0"),           # a toolbar's grip and separators
    "active_tool": ("#5b6676", "#a7aeb8"),    # the outline of the tool in use
    "tab_bg": ("#222933", "#e5e7ea"),
    "tab_border": ("#343a44", "#cccfd4"),
    "tab_text": ("#9a9a9a", "#555b63"),
    "tab_hover": ("#d0d0d0", "#1f2124"),
    "tab_on": ("#f0f0f0", "#14161a"),
    # -- status bar
    "toggle_off": ("#7c8188", "#70767e"),
    "toggle_on": ("#e8e8e8", "#12263a"),
    "toggle_hover": ("#485462", "#b2b6bc"),
    "menu_button": ("#29303a", "#e5e7ea"),
    # -- the opening window
    "loading_bg": ("#2b2b2b", "#f7f8f9"),
    "loading_border": ("#5a5a5a", "#b4b9c0"),
    "loading_text": ("#e8e8e8", "#1f2124"),
    "loading_note": ("#a8a8a8", "#5a6169"),
    # -- thumbnails
    "thumb": ("#1e2126", "#e9ebee"),
    "thumb_line": ("#464a50", "#c3c7cd"),
    # -- the in-place text editor's toolbar and ruler
    "edit_button": ("#35424f", "#eef1f4"),
    "edit_field": ("#2a2e33", "#ffffff"),
    "edit_text": ("#e8e8e8", "#1f2124"),
    "edit_border": ("#4a5a6a", "#a9b2bc"),
    "ruler_tick": ("#6e747c", "#8a9098"),
    "ruler_stop": ("#e8c860", "#946a00"),
    "ruler_slider": ("#8fb8d8", "#2a74b0"),
    "ruler_arrow": ("#f0f4f6", "#2f343a"),
    "ruler_tab": ("#b0b6bc", "#4d545c"),
    # -- samples of a line in a list
    "sample": ("#dcdcdc", "#2b2d31"),
    "sample_table": ("#ebebeb", "#2b2d31"),
    # -- icons: the primary geometry, the second object, and the few others
    "icon": ("#d9dce1", "#2b2f36"),
    "icon_rubber": ("#e3c26e", "#d9a92f"),
    "icon_rubber_tip": ("#d86b62", "#c0483e"),
    "icon_lamp": ("#f2c94c", "#a87500"),
    "icon_dim": ("#6b6b72", "#858a92"),
    "icon_dim_fill": ("#3a3a40", "#dcdfe3"),
    "icon_ice": ("#8fc8f0", "#1f7bbd"),
    "icon_no": ("#d86b62", "#c0392b"),
    "icon_tick": ("#ffffff", "#1f2124"),
    "icon_snap": ("#ffdc00", "#946a00"),      # an object snap's marker in a list
}

#: QPalette roles every widget without a style sheet draws with. Roles left
#: out of the dark column are the style's own, as they always were.
_ROLES: dict[str, tuple[str, str]] = {
    "Window": ("#222933", "#edeef0"),
    "WindowText": ("#dde2e8", "#14161a"),
    "Base": ("#1b2028", "#fbfbfc"),
    "AlternateBase": ("#222933", "#f4f5f6"),
    "Text": ("#dde2e8", "#14161a"),
    "PlaceholderText": ("#7d8693", "#6c7076"),
    "Button": ("#29303a", "#e5e7ea"),
    "ButtonText": ("#dde2e8", "#14161a"),
    "BrightText": ("#ff6060", "#b3261e"),
    "ToolTipBase": ("#333a45", "#f8f8f9"),
    "ToolTipText": ("#f0f3f7", "#14161a"),
    "HighlightedText": ("#ffffff", "#ffffff"),
    "Link": ("#60a6e2", "#0b62a8"),
    "Light": ("#343a44", "#f8f8f9"),
    "Midlight": ("#29303a", "#dadce0"),
    "Mid": ("#29303a", "#cccfd4"),
    "Dark": ("#1b2028", "#b2b6bc"),
    "Shadow": ("#0a0c0f", "#7a7e85"),
}
_DISABLED = ("#6c7581", "#a0a3a8")
_DISABLED_ROLES = ("WindowText", "Text", "ButtonText", "HighlightedText")

_mode = DARK
_choice = DARK
_accent = GREEN


# -- what is in use -----------------------------------------------------------

def mode() -> str:
    """The theme in use, one of THEMES."""
    return _mode


def is_dark(theme: str | None = None) -> bool:
    """Is it one of the dark ones? What only depends on that -- an accent's
    shade, the thickness of an icon's lines -- asks here."""
    name = theme or _mode
    if name in schemes.SCHEMES:
        return not schemes.SCHEMES[name][1]
    return name == DARK


def _ground(theme: str | None = None) -> str:
    """The window's colour, which toolbars and icons stand on."""
    name = theme or _mode
    if name in schemes.SCHEMES:
        return schemes.roles(name)["Window"]
    return _ROLES["Window"][0 if name == DARK else 1]


def choice() -> str:
    """What the user chose: ``"dark"``, ``"light"`` or ``"system"``."""
    chosen = str(QSettings().value(SETTING, DARK)).lower()
    return chosen if chosen in CHOICES else DARK


def accent() -> str:
    """The accent the user chose; IngeCAD's green otherwise."""
    chosen = str(QSettings().value(SETTING_ACCENT, GREEN)).lower()
    return chosen if chosen in ACCENTS else GREEN


def accent_shade(name: str, theme: str | None = None) -> str:
    """An accent as it is painted on a theme (default: the one in use)."""
    column = 1 if is_dark(theme) else 2
    if name != SYSTEM:
        return ACCENTS[name][column]
    if _desktop_accent is None:
        return ACCENTS[GREEN][column]
    # a desktop's accent is chosen for its own buttons, not for thin lines
    return schemes.readable(_desktop_accent.name(), column == 1, 3.2,
                            _ground(theme))


#: The desktop's accent, read before our own palette replaces it.
_desktop_accent: QColor | None = None
_FUSION_ACCENT = "#308cc6"


def _remember_desktop_accent(app) -> None:
    global _desktop_accent
    if _desktop_accent is not None:
        return
    found = app.palette().color(QPalette.Accent)
    if found.name() == _FUSION_ACCENT:
        # Fusion's own, not the desktop's: GNOME's comes as the highlight
        found = app.palette().color(QPalette.Highlight)
    _desktop_accent = QColor(found)


def choose_accent(new: str) -> None:
    """Remembered, and applied to what is on screen."""
    global _accent
    from PySide6.QtWidgets import QApplication

    _accent = new if new in ACCENTS else GREEN
    QSettings().setValue(SETTING_ACCENT, _accent)
    app = QApplication.instance()
    if app is not None:
        app.setPalette(palette(_mode))
        _redress(app)


def mark_pixmap(width: int, height: int | None = None) -> QPixmap:
    """A transparent pixmap of that many logical pixels at the density of
    the sharpest screen: a bare ``QPixmap(13, 13)`` is stretched, blurred,
    on a scaled one. Painters draw on it in logical coordinates."""
    from PySide6.QtGui import QGuiApplication

    height = width if height is None else height
    ratio = max([s.devicePixelRatio() for s in QGuiApplication.screens()]
                or [1.0])
    pixmap = QPixmap(round(width * ratio), round(height * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.transparent)
    return pixmap


def value(token: str, theme: str | None = None) -> str:
    """A token as written above, for a style sheet or HTML."""
    if token in _ACCENTED:
        return accent_shade(_accent, theme)
    if token in _TINTED:
        under, on_dark, on_light = _TINTED[token]
        return mix(value(under, theme), accent_shade(_accent, theme),
                   on_dark if is_dark(theme) else on_light)
    name = theme or _mode
    if name in schemes.SCHEMES:
        own = schemes.tokens(name)
        if token in own:
            return own[token]
    return _TOKENS[token][0 if is_dark(name) else 1]


def color(token: str, theme: str | None = None) -> QColor:
    return QColor(value(token, theme))


# -- style sheets -------------------------------------------------------------

_TOKEN_RE = re.compile(r"@([a-z_]+)")
_TEMPLATE = "ingecad_theme_qss"


def qss(template: str) -> str:
    """``template`` with every ``@token`` replaced. An unknown token is a
    KeyError: Qt would drop the whole rule in silence."""
    return _TOKEN_RE.sub(lambda m: value(m.group(1)), template)


def style(widget, template: str) -> None:
    """Style ``widget`` now and after every change of theme."""
    widget.setProperty(_TEMPLATE, template)
    widget.setStyleSheet(qss(template))


# -- icons --------------------------------------------------------------------

#: cacheKey of an icon handed out -> how to make it again. An icon keeps its
#: key through every copy Qt makes of it, so the action, button or combo that
#: shows one can be found without each of them being registered.
_issued: dict[int, Callable[[], QIcon]] = {}
_icons: dict[tuple, QIcon] = {}


def _issue(icon: QIcon, again: Callable[[], QIcon]) -> QIcon:
    if not icon.isNull():
        _issued[icon.cacheKey()] = again
    return icon


def themed_icon(key: tuple, painter: Callable[[], QPixmap | QIcon]) -> QIcon:
    """The icon ``painter`` draws in the colours of the theme in use. One
    icon per ``key`` and theme; a change of theme paints it again."""
    look = (key, _mode, _accent)
    cached = _icons.get(look)
    if cached is None:
        cached = _icons[look] = _issue(
            QIcon(painter()), lambda: themed_icon(key, painter))
    return cached


def file_icon(path) -> QIcon:
    """A plugin's own icon, readable on the theme in use (docs/plugins.md).

    Drawn for dark, which is what plugins have always been drawn for. On the
    light theme a sibling ``<name>-light.<ext>`` is taken if there is one;
    otherwise an icon that would be lost on the light toolbar has its pale
    pixels darkened, hue kept. Any other icon is left as its author drew it.
    """
    path = Path(path)

    def again() -> QIcon:
        return file_icon(path)

    if is_dark():
        return _issue(QIcon(str(path)), again)
    sibling = path.with_name(f"{path.stem}-light{path.suffix}")
    if sibling.is_file():
        return _issue(QIcon(str(sibling)), again)
    icon = QIcon(str(path))
    adapted = QIcon()
    for side in _shown_sizes():
        pixmap = icon.pixmap(QSize(side, side), 1.0)
        if pixmap.isNull():
            return _issue(icon, again)
        image = darkened_if_lost(pixmap.toImage())
        if image is None:
            return _issue(icon, again)
        adapted.addPixmap(QPixmap.fromImage(image))
    return _issue(adapted, again)


def _shown_sizes() -> list[int]:
    """The pixels a plugin's icon shows at: the toolbars' size and the
    menus', on every screen."""
    from PySide6.QtGui import QGuiApplication

    from views import icons

    ratios = {1.0} | {s.devicePixelRatio() for s in QGuiApplication.screens()}
    return sorted({round(px * ratio) for ratio in ratios
                   for px in (16, 24, icons.toolbar_icon_size())})


def refresh() -> None:
    """Issue every icon on screen again (the toolbars changed size)."""
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is not None:
        _redress(app)


def darkened_if_lost(image: QImage) -> QImage | None:
    """``image`` with its pale pixels darkened when most of what it draws
    has no contrast with a light toolbar; None when it reads as it is."""
    paper = QColor(_ROLES["Window"][1] if is_dark() else _ground())
    image = image.convertToFormat(QImage.Format_ARGB32)
    pale: list[tuple[int, int, QColor]] = []
    ink = lost = 0.0
    for y in range(image.height()):
        for x in range(image.width()):
            c = image.pixelColor(x, y)
            alpha = c.alphaF()
            if alpha <= 0.05:
                continue
            ink += alpha
            if contrast(QColor(c.red(), c.green(), c.blue()), paper) < 2.5:
                lost += alpha
                pale.append((x, y, c))
    if ink <= 0.0 or lost < ink * 0.5:
        return None
    for x, y, c in pale:
        h, s, light, a = c.getHslF()
        image.setPixelColor(x, y, QColor.fromHslF(
            max(h, 0.0), s, min(1.0 - light, 0.35), a))
    return image


def _icon_again(icon: QIcon) -> QIcon | None:
    again = _issued.get(icon.cacheKey()) if not icon.isNull() else None
    return again() if again is not None else None


# -- applying -----------------------------------------------------------------

def highlight() -> str:
    """The ground of a selected row: the accent, dark enough for white."""
    shade = (ACCENTS[_accent][2] or
             (_desktop_accent.name() if _desktop_accent else ACCENTS[GREEN][2]))
    return schemes.readable(shade, False, 4.6, "#ffffff")


def palette(theme: str) -> QPalette:
    """The application palette of a theme."""
    column = 0 if theme == DARK else 1
    result = QPalette()
    own = theme in schemes.SCHEMES
    colours = (schemes.roles(theme) if own else
               {role: values[column] for role, values in _ROLES.items()})
    off = schemes.disabled(theme) if own else _DISABLED[column]
    for role, colour in colours.items():
        result.setColor(getattr(QPalette, role), QColor(colour))
    # what is selected wears the accent, under white text on every theme
    result.setColor(QPalette.Highlight, QColor(highlight()))
    for role in _DISABLED_ROLES:
        result.setColor(QPalette.Disabled, getattr(QPalette, role),
                        QColor(off))
    return result


class _SystemWatch(QObject):
    """Hears the desktop switch between dark and light."""

    def changed(self, _scheme) -> None:
        if _choice == SYSTEM and _resolve(SYSTEM) != _mode:
            _show(SYSTEM)


_watch: _SystemWatch | None = None


class ChromeStyle(QProxyStyle):
    """Fusion with IngeTrazo's quieter toolbars: the grip and the separators
    are one thin grey line instead of dots, the tool under the pointer wears
    the accent and the active one a thin outline. Drawn by the style because
    an application style sheet makes Qt paint checked buttons in the
    desktop's accent on Windows."""

    _GRIP_EXTENT = 7
    _INSET = 6

    def pixelMetric(self, metric, option=None, widget=None):  # noqa: N802
        if metric == QStyle.PM_ToolBarHandleExtent:
            return self._GRIP_EXTENT
        return super().pixelMetric(metric, option, widget)

    def drawControl(self, element, option, painter, widget=None):  # noqa: N802
        # a scheme paints its bars in a shade of their own; Dark and Light
        # keep Fusion's
        if _mode in schemes.SCHEMES:
            if element == QStyle.CE_ToolBar:
                painter.fillRect(option.rect, color("bar"))
                return
            if element == QStyle.CE_MenuBarEmptyArea:
                painter.fillRect(option.rect, color("title_bg"))
                return
            if element == QStyle.CE_MenuBarItem and isinstance(widget, QMenuBar):
                painter.fillRect(option.rect, color("title_bg"))
                if option.state & QStyle.State_Selected:
                    painter.fillRect(option.rect, color("selected"))
                self.drawItemText(
                    painter, option.rect,
                    Qt.AlignCenter | Qt.TextShowMnemonic | Qt.TextDontClip
                    | Qt.TextSingleLine, option.palette,
                    bool(option.state & QStyle.State_Enabled), option.text,
                    QPalette.ButtonText)
                return
        super().drawControl(element, option, painter, widget)

    def drawPrimitive(self, element, option, painter, widget=None):  # noqa: N802
        if element in (QStyle.PE_IndicatorToolBarHandle,
                       QStyle.PE_IndicatorToolBarSeparator):
            r, inset = option.rect, self._INSET
            if option.state & QStyle.State_Horizontal:
                line = QRect(r.center().x(), r.top() + inset,
                             1, max(1, r.height() - 2 * inset))
            else:
                line = QRect(r.left() + inset, r.center().y(),
                             max(1, r.width() - 2 * inset), 1)
            painter.fillRect(line, color("grip"))
            return
        if element == QStyle.PE_PanelButtonTool and _in_toolbar(widget):
            state = option.state
            hot = state & QStyle.State_Enabled and state & QStyle.State_MouseOver
            down = state & QStyle.State_Sunken
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setPen(QPen(color("active_tool"), 1.0)
                           if state & QStyle.State_On else Qt.NoPen)
            if hot or down:
                fill = color("icon_accent")
                fill.setAlpha(80 if down else 45)
                painter.setBrush(fill)
            painter.drawRoundedRect(
                QRectF(option.rect).adjusted(0.5, 0.5, -0.5, -0.5), 3, 3)
            painter.restore()
            return
        super().drawPrimitive(element, option, painter, widget)
        if element in (QStyle.PE_IndicatorCheckBox,
                       QStyle.PE_IndicatorItemViewItemCheck,
                       QStyle.PE_IndicatorRadioButton) and is_dark():
            # Fusion's outline is darker than the ground: an empty box was
            # a hole nobody saw on a dark theme
            line = color("toggle_off")
            if not option.state & QStyle.State_Enabled:
                line.setAlpha(110)
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setPen(QPen(line, 1.0))
            painter.setBrush(Qt.NoBrush)
            box = QRectF(option.rect).adjusted(0.5, 0.5, -0.5, -0.5)
            if element == QStyle.PE_IndicatorRadioButton:
                painter.drawEllipse(box)
            else:
                painter.drawRoundedRect(box, 2, 2)
            painter.restore()


def _in_toolbar(widget) -> bool:
    return (isinstance(widget, QToolButton)
            and isinstance(widget.parentWidget(), QToolBar))


#: Kept: Qt does not hold the Python half of the style.
_style: ChromeStyle | None = None


def apply(app) -> None:
    """Dress the application as the setting says; called once at start."""
    global _watch, _accent, _style
    _remember_desktop_accent(app)
    _style = ChromeStyle("Fusion")
    app.setStyle(_style)
    _accent = accent()
    if _watch is None:
        _watch = _SystemWatch(app)
        app.styleHints().colorSchemeChanged.connect(_watch.changed)
    _show(choice())


def choose(new: str) -> None:
    """The user's choice: remembered, and applied to what is on screen."""
    if new not in CHOICES:
        new = DARK
    QSettings().setValue(SETTING, new)
    _show(new)


def _resolve(new: str) -> str:
    from PySide6.QtGui import QGuiApplication

    if new != SYSTEM:
        return new
    scheme = QGuiApplication.styleHints().colorScheme()
    return LIGHT if scheme == Qt.ColorScheme.Light else DARK


def _show(new: str) -> None:
    """Draw everything in ``new``. ``setColorScheme`` drives the pieces the
    platform draws (file dialogs, native menus); the palette covers every
    widget, so the look does not depend on the desktop's theme."""
    global _mode, _choice
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        return
    _choice = new
    app.styleHints().setColorScheme(
        Qt.ColorScheme.Unknown if new == SYSTEM       # Unknown: the desktop's
        else Qt.ColorScheme.Dark if is_dark(new) else Qt.ColorScheme.Light)
    _mode = _resolve(new)
    app.setPalette(palette(_mode))
    _redress(app)


def _redress(app) -> None:
    """Every widget alive, in the theme now in use."""
    import shiboken6
    from PySide6.QtWidgets import QAbstractButton, QComboBox, QTableWidget

    actions: dict[int, QAction] = {}
    hooks = []
    for widget in app.allWidgets():
        if not shiboken6.isValid(widget):
            continue
        template = widget.property(_TEMPLATE)
        if template:
            widget.setStyleSheet(qss(template))
        elif widget.styleSheet():
            # a sheet with no colours of ours still holds the palette it
            # was polished with: polish it again
            widget.setStyleSheet(widget.styleSheet())
        for action in widget.actions():
            actions[id(action)] = action
        if isinstance(widget, QAbstractButton):
            icon = _icon_again(widget.icon())
            if icon is not None:
                widget.setIcon(icon)
        elif isinstance(widget, QComboBox):
            for i in range(widget.count()):
                icon = _icon_again(widget.itemIcon(i))
                if icon is not None:
                    widget.setItemIcon(i, icon)
        elif isinstance(widget, QTableWidget):
            # through the model, never horizontalHeaderItem(): the Python
            # object of an item Qt made outlives its table and still passes
            # for valid, and the next widget born at that address comes back
            # from allWidgets() as a QTableWidgetItem -- or crashes
            model = widget.model()
            for i in range(widget.columnCount()):
                shown = model.headerData(i, Qt.Horizontal, Qt.DecorationRole)
                icon = _icon_again(shown) if isinstance(shown, QIcon) else None
                if icon is not None:
                    model.setHeaderData(i, Qt.Horizontal, icon,
                                        Qt.DecorationRole)
        if callable(getattr(type(widget), "theme_changed", None)):
            hooks.append(widget)
    for action in actions.values():
        icon = _icon_again(action.icon())
        if icon is not None:
            action.setIcon(icon)
    for widget in hooks:
        if shiboken6.isValid(widget):
            widget.theme_changed()
