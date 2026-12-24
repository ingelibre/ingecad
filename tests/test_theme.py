# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""The interface theme (#48) and the icons that read on both (#49)."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import (QAction, QColor, QIcon, QImage, QPainter, QPalette,
                           QPixmap)

from views import theme

VIEWS = Path(__file__).resolve().parents[1] / "views"


@pytest.fixture
def themes(qapp, clean_settings):
    """Switch freely; the application is given back as it was found."""
    palette = QPalette(qapp.palette())
    style = qapp.style().objectName()
    yield theme
    theme.choose(theme.DARK)
    from PySide6.QtCore import Qt

    qapp.styleHints().setColorScheme(Qt.ColorScheme.Unknown)
    qapp.setStyle(style)
    qapp.setPalette(palette)


@pytest.fixture
def window(themes, qapp):
    from views.main_window import MainWindow

    qapp.setStyle("Fusion")
    themes.choose(theme.DARK)
    win = MainWindow()
    win.show()
    win.new_document()
    win.document.doc.layers.add("WALLS")
    win._layers_panel.refresh()
    yield win
    win.document.dirty = False
    win.close()


def _lightness(icon: QIcon) -> float:
    """Mean lightness of what an icon draws, 0 to 1."""
    image = icon.pixmap(24, 24).toImage()
    total = weight = 0.0
    for y in range(image.height()):
        for x in range(image.width()):
            c = image.pixelColor(x, y)
            total += c.lightnessF() * c.alphaF()
            weight += c.alphaF()
    return total / weight


def _ground(widget) -> float:
    """The median lightness the widget is painted with: its ground."""
    image = widget.grab().toImage()
    values = sorted(QColor(image.pixel(x, y)).lightnessF()
                    for y in range(image.height())
                    for x in range(0, image.width(), 3))
    return values[len(values) // 2]


# -- the choice ---------------------------------------------------------------

def test_dark_is_the_default_and_a_bad_setting_means_dark(themes):
    QSettings().remove(theme.SETTING)
    assert theme.choice() == theme.DARK
    QSettings().setValue(theme.SETTING, "pink")
    assert theme.choice() == theme.DARK


def test_the_choice_is_remembered_and_applied_at_start(themes, qapp):
    import main

    themes.choose(theme.LIGHT)
    themes._show(theme.DARK)              # another process, as it were
    main._apply_theme(qapp)
    assert not theme.is_dark()
    assert qapp.palette().color(QPalette.Window).lightnessF() > 0.9


def test_dark_is_a_blue_grey_near_black(themes, qapp):
    """IngeTrazo's shades, so the two programs look like one family."""
    themes.choose(theme.DARK)
    p = qapp.palette()
    assert p.color(QPalette.Window) == QColor("#222933")
    assert p.color(QPalette.Base) == QColor("#1b2028")
    assert p.color(QPalette.Text) == QColor("#dde2e8")


# -- the accent ---------------------------------------------------------------

@pytest.fixture
def accents(themes):
    yield theme
    theme.choose_accent(theme.GREEN)


def test_green_is_the_accent_and_a_bad_setting_means_green(accents):
    QSettings().remove(theme.SETTING_ACCENT)
    assert theme.accent() == theme.GREEN
    QSettings().setValue(theme.SETTING_ACCENT, "plaid")
    assert theme.accent() == theme.GREEN


@pytest.mark.parametrize("name", list(theme.ACCENTS))
@pytest.mark.parametrize("mode", theme.THEMES)
def test_every_accent_reads_on_every_theme(accents, name, mode):
    theme.choose_accent(name)
    ground = theme.palette(mode).color(QPalette.Window)
    assert theme.contrast(theme.color("icon_accent", mode), ground) >= 3.0


def test_options_changes_the_accent_live(window, accents):
    from views.options_dialog import OptionsDialog

    line = next(a for a in window._draw_toolbar.actions()
                if "(LINE)" in a.toolTip())

    def has(colour: str) -> bool:
        image = line.icon().pixmap(48, 48).toImage()
        return any(image.pixelColor(x, y) == QColor(colour)
                   for y in range(image.height()) for x in range(image.width()))

    theme.choose_accent(theme.GREEN)
    assert has(theme.ACCENTS["green"][1])
    dialog = OptionsDialog(window)
    dialog.accent.setCurrentIndex(dialog.accent.findData("orange"))
    dialog.apply()
    dialog.close()
    assert theme.accent() == "orange"
    assert has(theme.ACCENTS["orange"][1]) and not has(theme.ACCENTS["green"][1])


def test_following_the_system_takes_its_scheme_and_its_changes(
        themes, qapp, monkeypatch):
    desktop = [theme.LIGHT]
    monkeypatch.setattr(theme, "_resolve",
                        lambda new: desktop[0] if new == theme.SYSTEM else new)
    themes.apply(qapp)
    themes.choose(theme.SYSTEM)
    assert not theme.is_dark()
    hints = qapp.styleHints()
    desktop[0] = theme.DARK
    hints.colorSchemeChanged.emit(hints.colorScheme())
    assert theme.is_dark()
    themes.choose(theme.LIGHT)            # no longer following
    hints.colorSchemeChanged.emit(hints.colorScheme())
    assert not theme.is_dark()


def test_options_changes_the_theme_live(window):
    from views.options_dialog import OptionsDialog

    dialog = OptionsDialog(window)
    assert dialog.theme.currentData() == theme.DARK
    dialog.theme.setCurrentIndex(dialog.theme.findData(theme.LIGHT))
    dialog.apply()
    assert theme.choice() == theme.LIGHT
    assert not theme.is_dark()
    dialog.close()


# -- what is on screen --------------------------------------------------------

def test_a_change_reaches_what_is_already_on_screen(window, qapp):
    win = window
    line = next(a for a in win._draw_toolbar.actions() if "(LINE)" in a.toolTip())
    table = win._layers_panel.table

    def grounds() -> dict[str, float]:
        return {"command line": _ground(win.command_line.box),
                "drawing tabs": _ground(win._file_tabs),
                "toggle": _ground(win._mode_buttons["osnap"]),
                "search box": _ground(win._layers_panel.search),
                "layers": _ground(table.viewport()),
                "menu bar": _ground(win._menu_bar),
                "properties": _ground(win._properties_panel),
                "a combo with a sheet but no colour":
                    _ground(win._layer_combo)}

    def icons() -> dict[str, float]:
        row = win._layers_panel._rows.index("WALLS")
        return {"action": _lightness(line.icon()),
                "combo item": _lightness(win._linetype_combo.itemIcon(0)),
                "table header": _lightness(table.horizontalHeaderItem(8).icon()),
                "table cell": _lightness(table.item(row, 8).icon()),
                "button": _lightness(win._sidebar_handle.icon())}

    theme.choose(theme.DARK)
    dark = grounds(), icons()
    theme.choose(theme.LIGHT)
    qapp.processEvents()                  # some repaint on the next turn
    light = grounds(), icons()
    assert all(v < 0.4 for v in dark[0].values()), dark[0]
    assert {k: v for k, v in light[0].items() if v < 0.8} == {}
    assert all(v > 0.6 for v in dark[1].values()), dark[1]
    assert all(v < 0.45 for v in light[1].values()), light[1]
    theme.choose(theme.DARK)
    qapp.processEvents()
    assert grounds() == pytest.approx(dark[0], abs=0.03)
    assert icons() == pytest.approx(dark[1], abs=0.03)


def test_the_properties_rows_are_painted_again(window):
    from core import actions

    win = window
    win.history.execute(actions.add_line((0, 0), (10, 5)))
    win.tools.select_entities(list(win.document.doc.modelspace()))
    panel = win._properties_panel
    panel.refresh()
    for mode in (theme.DARK, theme.LIGHT):
        theme.choose(mode)
        section = panel.tree.topLevelItem(0)
        assert section.foreground(0).color() == theme.color("text_section", mode)
        assert (section.child(0).foreground(0).color()
                == theme.color("text_label", mode))


def test_the_canvas_does_not_follow_the_theme(window):
    from core import window_colors
    from views import viewport

    before = (window_colors.background("model"), viewport.crosshair_color(),
              viewport.Viewport.MARKER_COLOR.name())
    assert window.viewport._light_background() is False
    theme.choose(theme.LIGHT)
    assert window.viewport._light_background() is False
    assert before == (window_colors.background("model"),
                      viewport.crosshair_color(),
                      viewport.Viewport.MARKER_COLOR.name())


def test_the_assistant_log_is_recoloured(window):
    from views.ai_panel import AssistantPanel

    panel = AssistantPanel(window)
    panel._say("Assistant:", "no key", theme.value("ai_error"))
    assert theme.value("ai_error", theme.DARK) in panel.log.toHtml()
    theme.choose(theme.LIGHT)
    html = panel.log.toHtml()
    assert theme.value("ai_error", theme.LIGHT) in html
    assert theme.value("ai_error", theme.DARK) not in html
    assert "no key" in html
    panel.shutdown()


# -- contrast -----------------------------------------------------------------

#: (text, its ground, the least WCAG ratio): 4.5 is the one for text, 3 for
#: a control that is off and only has to be found.
_LIGHT_PAIRS = [
    ("text_well", "well", 4.5), ("text_list", "well", 4.5),
    ("text_input", "well", 4.5), ("text_side", "panel", 4.5),
    ("text_section", "panel", 4.5), ("text_label", "panel", 4.5),
    ("text_readonly", "panel", 4.5), ("side_label", "panel", 4.5),
    ("note", "panel", 4.5), ("aside", "well", 4.5),
    ("heading", "panel", 4.5), ("error", "well", 4.5),
    ("ai_error", "well", 4.5), ("card_note", "well", 4.5),
    ("title_text", "title_bg", 4.5), ("title_text", "title_hover", 4.5),
    ("title_close_text", "title_close", 4.5),
    ("tab_text", "tab_bg", 4.5), ("tab_text", "strip", 4.5),
    ("tab_hover", "tab_bg", 4.5), ("tab_on", "selected", 4.5),
    ("text_selected", "selected", 4.5), ("toggle_on", "selected", 4.5),
    ("toggle_on", "menu_button", 4.5), ("toggle_on", "menu_button_hover", 4.5),
    ("toggle_on", "menu_button_pressed", 4.5), ("toggle_off", "panel", 3.0),
    ("loading_text", "loading_bg", 4.5), ("loading_note", "loading_bg", 4.5),
    ("edit_text", "edit_button", 4.5), ("edit_text", "edit_button_hover", 4.5),
    ("edit_text", "edit_button_on", 4.5), ("edit_text", "edit_field", 4.5),
    ("ruler_stop", "edit_field", 3.0), ("ruler_slider", "edit_field", 3.0),
    ("ruler_tab", "edit_field", 3.0), ("sample", "well", 4.5),
    ("icon_tick", "well", 4.5), ("icon_snap", "well", 3.0),
]


#: Dark is not here: its shades are those the interface always had.
_CHECKED = [name for name in theme.THEMES if name != theme.DARK]


@pytest.mark.parametrize("mode", _CHECKED)
@pytest.mark.parametrize("text,ground,least", _LIGHT_PAIRS)
def test_text_reads_on_every_theme(accents, mode, text, ground, least):
    for accent in theme.ACCENTS:             # some grounds are tinted with it
        theme.choose_accent(accent)
        ratio = theme.contrast(theme.color(text, mode),
                               theme.color(ground, mode))
        assert ratio >= least, f"{accent}: {text} on {ground}: {ratio:.2f}"


@pytest.mark.parametrize("mode", _CHECKED)
def test_the_palettes_read(qapp, mode):
    p = theme.palette(mode)
    for text, ground in ((QPalette.WindowText, QPalette.Window),
                         (QPalette.Text, QPalette.Base),
                         (QPalette.Text, QPalette.AlternateBase),
                         (QPalette.ButtonText, QPalette.Button),
                         (QPalette.ToolTipText, QPalette.ToolTipBase),
                         (QPalette.HighlightedText, QPalette.Highlight),
                         (QPalette.Link, QPalette.Window),
                         (QPalette.PlaceholderText, QPalette.Base)):
        assert theme.contrast(p.color(text), p.color(ground)) >= 4.5, text


@pytest.mark.parametrize("mode", theme.THEMES)
def test_every_registered_icon_reads_on_every_theme(themes, mode):
    """The ink an icon draws -- its opaque pixels -- against the toolbar:
    no icon can ship for one theme only."""
    from views import icons

    themes.choose(mode)
    ground = theme.palette(mode).color(QPalette.Window)
    painted = {name: icons.command_icon(name) for name in icons._PAINTERS}
    painted.update({key: icons.layer_state_icon(*key)
                    for key in icons._LAYER_STATES})
    for name, icon in painted.items():
        image = icon.pixmap(24, 24).toImage()
        inks = [c for y in range(image.height()) for x in range(image.width())
                if (c := image.pixelColor(x, y)).alphaF() > 0.6]
        assert inks, name
        # the strongest tenth: a lamp that is off is grey on purpose, but
        # its outline still has to be found
        ratios = sorted((theme.contrast(QColor(c.rgb()), ground) for c in inks),
                        reverse=True)
        seen = ratios[len(ratios) // 10]
        least = 2.4 if name in (("on", False), ("plot", False)) else 3.0
        assert seen >= least, f"{name}: {seen:.2f}"


# -- a plugin's own icon ------------------------------------------------------

def _png(path: Path, *colours: str) -> Path:
    """Vertical bands of colour, full height."""
    pm = QPixmap(24, 24)
    pm.fill(QColor(0, 0, 0, 0))
    p = QPainter(pm)
    for i, c in enumerate(colours):
        p.fillRect(2 + i * 5, 2, 5, 20, QColor(c))
    p.end()
    assert pm.save(str(path))
    return path


def _pixel(icon: QIcon, x: int) -> QColor:
    return icon.pixmap(24, 24).toImage().pixelColor(x, 10)


def test_a_pale_plugin_icon_is_darkened_on_light_only(themes, qapp, tmp_path):
    path = _png(tmp_path / "a.png", "#ffffff", "#f0f0f0", "#2a74b0")
    themes.choose(theme.DARK)
    assert _pixel(theme.file_icon(path), 4) == QColor("#ffffff")
    themes.choose(theme.LIGHT)
    icon = theme.file_icon(path)
    assert _pixel(icon, 4).lightnessF() < 0.4
    assert _pixel(icon, 14) == QColor("#2a74b0")             # its colour stays


def test_a_plugin_icon_that_reads_is_left_alone(themes, qapp, tmp_path):
    # a coloured badge with a white letter: the white is part of the drawing
    path = _png(tmp_path / "b.png", "#2a74b0", "#ffffff", "#2a74b0")
    themes.choose(theme.LIGHT)
    assert _pixel(theme.file_icon(path), 9) == QColor("#ffffff")


def test_a_plugin_icon_for_light_is_taken_and_switches_live(
        themes, qapp, tmp_path):
    from PySide6.QtWidgets import QToolBar

    path = _png(tmp_path / "c.png", "#ffffff")
    _png(tmp_path / "c-light.png", "#008000")
    themes.choose(theme.DARK)
    bar = QToolBar()
    act = QAction(theme.file_icon(path), "c", bar)
    bar.addAction(act)
    themes.choose(theme.LIGHT)
    assert _pixel(act.icon(), 4) == QColor("#008000")
    themes.choose(theme.DARK)
    assert _pixel(act.icon(), 4) == QColor("#ffffff")


def test_a_plugin_toolbar_asks_for_its_icons_here(window, tmp_path):
    from core.plugins import ToolbarItem

    path = _png(tmp_path / "d.png", "#ffffff")
    bar = window._plugin_bar("d", "plugin_d", "D", (
        ToolbarItem("D", "LINE", icon=path),))
    act = bar.actions()[0]
    theme.choose(theme.LIGHT)
    assert _pixel(act.icon(), 4).lightnessF() < 0.4


# -- one question, one place --------------------------------------------------

def test_no_style_sheet_spells_a_colour_out():
    """Chrome colours live in views/theme.py; a style sheet names tokens."""
    # a swatch shows a colour of the drawing, and the in-place editor's text
    # box is the drawing's
    allowed = {("mtext_editor.py", "color: #e8e8e8"),
               ("mtext_editor.py", "border: 1px solid #6a86a8"),
               ("color_dialog.py", "border: 1px solid #333")}
    rule = re.compile(r"(?:background(?:-color)?|color|border(?:-color)?): "
                      r"(?:1px solid )?#[0-9a-fA-F]{3,6}")
    found = {(path.name, m.group(0))
             for path in VIEWS.glob("*.py") if path.name != "theme.py"
             for m in rule.finditer(path.read_text(encoding="utf-8"))}
    assert found <= allowed, found - allowed


def test_every_token_named_in_the_views_exists():
    known = (set(theme._TOKENS) | set(theme._ACCENTED)
             | set(theme._TINTED))
    sheet = re.compile(r"(?:background|color|solid):? @([a-z_]+)")
    call = re.compile(r'(?:\b_ink|theme\.(?:color|value))\("([a-z_]+)"')
    for path in VIEWS.glob("*.py"):
        if path.name == "theme.py":
            continue
        text = path.read_text(encoding="utf-8")
        for token in sheet.findall(text) + call.findall(text):
            assert token in known, (path.name, token)


def test_a_change_leaves_no_table_item_behind(themes, qapp):
    """The Python object of a header item Qt made survives its table as a
    dangling pointer: seen as a crash, and as a widget that came back from
    allWidgets() as a QTableWidgetItem."""
    import shiboken6
    from PySide6.QtCore import QEvent
    from views.main_window import MainWindow

    def items() -> int:
        return sum(type(w).__name__ == "QTableWidgetItem"
                   for w in shiboken6.getAllValidWrappers())

    before = items()
    for _ in range(3):
        win = MainWindow()
        win.new_document("mm")
        win.show()
        themes.choose(theme.LIGHT)
        themes.choose(theme.DARK)
        win.document.dirty = False
        win.close()
        qapp.sendPostedEvents(None, QEvent.DeferredDelete)
        qapp.processEvents()
        if shiboken6.isValid(win):
            shiboken6.delete(win)
        del win
    assert items() <= before


# -- the toolbars, as IngeTrazo draws them ------------------------------------

def test_the_desktops_accent_is_made_readable(accents, monkeypatch):
    for desktop in ("#000000", "#ffffff", "#e95420", "#0078d4", "#808080"):
        monkeypatch.setattr(theme, "_desktop_accent", QColor(desktop))
        theme.choose_accent(theme.SYSTEM)
        for mode in (theme.DARK, theme.LIGHT):
            ground = theme.palette(mode).color(QPalette.Window)
            shade = theme.color("icon_accent", mode)
            assert theme.contrast(shade, ground) >= 3.0, (desktop, mode)
    # one that reads as it is stays as it is
    monkeypatch.setattr(theme, "_desktop_accent", QColor("#e95420"))
    assert theme.accent_shade(theme.SYSTEM, theme.DARK) == "#e95420"


def test_the_toolbars_have_thin_lines_and_an_accented_hover(themes, qapp):
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import (QStyle, QStyleOption, QStyleOptionToolButton,
                                   QToolBar, QToolButton)

    themes.apply(qapp)
    style = qapp.style()
    bar = QToolBar()
    button = QToolButton(bar)
    bar.addWidget(button)
    loose = QToolButton()

    def painted(element, option, widget) -> QImage:
        image = QImage(30, 30, QImage.Format_ARGB32_Premultiplied)
        image.fill(0)
        option.rect = QRect(0, 0, 30, 30)
        p = QPainter(image)
        style.drawPrimitive(element, option, p, widget)
        p.end()
        return image

    grip = QStyleOption()
    grip.state = QStyle.State_Horizontal | QStyle.State_Enabled
    for element in (QStyle.PE_IndicatorToolBarHandle,
                    QStyle.PE_IndicatorToolBarSeparator):
        image = painted(element, grip, bar)
        inked = {x for x in range(30) for y in range(30)
                 if image.pixelColor(x, y).alpha()}
        assert len(inked) == 1                              # one thin line
        assert image.pixelColor(inked.pop(), 15) == theme.color("grip")

    hover = QStyleOptionToolButton()
    hover.state = (QStyle.State_Enabled | QStyle.State_MouseOver
                   | QStyle.State_AutoRaise)
    accent = theme.color("icon_accent")
    middle = painted(QStyle.PE_PanelButtonTool, hover, button).pixelColor(15, 15)
    assert 0 < middle.alpha() < 128
    assert abs(middle.hue() - accent.hue()) < 12
    active = QStyleOptionToolButton()
    active.state = QStyle.State_Enabled | QStyle.State_On
    image = painted(QStyle.PE_PanelButtonTool, active, button)
    assert image.pixelColor(15, 15).alpha() == 0            # nothing inside
    assert image.pixelColor(15, 0).alpha() > 100            # its outline
    # a button outside a toolbar is Fusion's
    assert painted(QStyle.PE_PanelButtonTool, active, loose
                   ).pixelColor(15, 15).alpha() > 0


def test_every_bundled_toolbar_button_has_a_drawing(window):
    from PySide6.QtWidgets import QToolBar, QToolButton

    from plugins import carreteras, topografia
    from core.plugins import SEPARATOR
    from views import icons

    bars = [window.findChild(QToolBar, name) for name in window._USER_TOOLBARS]
    texts = [a.text() for bar in bars for a in bar.actions()
             if a.icon().isNull() and not a.isSeparator()
             and type(bar.widgetForAction(a)) is QToolButton]
    assert texts == []
    for plugin in (carreteras, topografia):
        for entry in plugin.PLUGIN.toolbar:
            if entry != SEPARATOR:
                assert not icons.command_icon(entry.command).isNull(), entry


def test_a_plugin_icon_on_light_is_made_for_the_toolbars_size(
        themes, qapp, tmp_path):
    from views import icons

    pm = QPixmap(96, 96)
    pm.fill(QColor("#ffffff"))
    path = tmp_path / "big.png"
    assert pm.save(str(path))
    QSettings().setValue(icons.SETTING_TOOLBAR_ICON, 32)
    try:
        themes.choose(theme.LIGHT)
        sizes = {s.width() for s in theme.file_icon(path).availableSizes()}
    finally:
        QSettings().remove(icons.SETTING_TOOLBAR_ICON)
    assert {24, 32} <= sizes


def test_the_icons_are_as_plain_on_light_as_on_dark(themes, qapp):
    """Fine grey lines got lost on the light toolbars: there the ink is
    nearly black and the lines thicker."""
    from views import icons

    themes.apply(qapp)
    ink = {}
    for mode in (theme.DARK, theme.LIGHT):
        themes.choose(mode)
        ground = theme.palette(mode).color(QPalette.Window)
        assert theme.contrast(theme.color("icon", mode), ground) >= 10
        image = icons._render(icons._PAINTERS["RECTANG"], 4,
                              icons._fit_for("RECTANG",
                                             icons._PAINTERS["RECTANG"])
                              ).toImage()
        middle = image.height() // 2
        ink[mode] = sum(image.pixelColor(x, middle).alphaF()
                        for x in range(image.width()))
    assert 1.2 < ink[theme.LIGHT] / ink[theme.DARK] < 1.5


def test_what_is_on_wears_the_accent_and_no_blue(window, accents):
    """The buttons of the status bar had a blue ground under a green edge."""
    button = window._mode_buttons["osnap"]
    button.setChecked(True)
    for mode in theme.THEMES:
        theme.choose(mode)
        grounds = set()
        for accent in ("green", "orange", "blue"):
            theme.choose_accent(accent)
            image = button.grab().toImage()
            ground = image.pixelColor(5, image.height() // 2)
            assert ground == theme.color("selected"), (mode, accent)
            grounds.add(ground.name())
        assert len(grounds) == 3, mode


def test_a_scheme_dresses_the_window_and_leaves_no_trace(window, qapp):
    from PySide6.QtWidgets import QMenuBar

    theme.apply(qapp)                       # the style draws the bars

    def shades():
        bar = window._draw_toolbar.grab().toImage()
        menu = window.findChild(QMenuBar).grab().toImage()
        return (bar.pixelColor(2, bar.height() - 3).name(),
                menu.pixelColor(menu.width() - 3, 3).name())

    before = shades()
    for name, (_label, light, c) in theme.schemes.SCHEMES.items():
        theme.choose(name)
        assert theme.choice() == theme.mode() == name
        assert theme.is_dark() is not light
        assert shades() == (c["raised"], c["deep"])
        assert qapp.palette().color(QPalette.Base).name() == c["deep"]
    theme.choose(theme.DARK)
    assert shades() == before


def test_a_selection_wears_the_accent(themes, accents, qapp):
    for accent in theme.ACCENTS:
        theme.choose_accent(accent)
        for mode in theme.THEMES:
            p = theme.palette(mode)
            assert theme.contrast(p.color(QPalette.Highlight),
                                  p.color(QPalette.HighlightedText)) >= 4.5
        assert (qapp.palette().color(QPalette.Highlight).name()
                == theme.highlight())
    theme.choose_accent("orange")
    orange = QColor(theme.highlight())
    assert 10 < orange.hslHue() < 40 and orange.hslSaturation() > 150


def test_an_empty_check_box_is_seen_on_every_dark_theme(themes, qapp):
    from PySide6.QtWidgets import QCheckBox, QRadioButton

    themes.apply(qapp)
    for mode in theme.THEMES:
        theme.choose(mode)
        for kind in (QCheckBox, QRadioButton):
            box = kind()
            box.resize(40, 24)
            image = box.grab().toImage()
            ground = image.pixelColor(38, 2)
            best = max(theme.contrast(image.pixelColor(x, y), ground)
                       for x in range(24) for y in range(24))
            assert best >= (2.5 if theme.is_dark() else 1.3), (mode, kind)
