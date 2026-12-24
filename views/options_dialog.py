# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""OPTIONS — the program settings, in one window laid out as IngeTrazo's.

A list of categories on the left and the chosen one on the right, in
sections that fold away; a search box on top filters every category at
once. The categories keep the classic CAD's names (Files, Open and Save,
Display, Drafting, User Preferences, Selection), so a setting is where the
muscle memory expects it; Interface holds what is IngeCAD's own (theme,
accent, language), and the AI assistant and each plugin that has a page
come after them.

Every change applies as it is made and is stored through ``QSettings``:
there is no OK nor Cancel, only Close. Smoothing and the screen refresh are
fixed when the canvas is created, and a note says so next to them. A
plugin's page is applied at Close: its ``apply()`` was written to run once.
The drawing itself is never touched.
"""
from __future__ import annotations

import unicodedata

from PySide6.QtCore import QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon
from PySide6.QtWidgets import (
    QAbstractButton,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from core.prefs import bool_pref as _bool_setting
from views import theme
from render import backend
from views import apertures, file_dialogs, icons
from views import viewport as viewport_prefs

#: Right-click in the drawing area with nothing selected and no command
#: running: AutoCAD lets it be either the shortcut menu or Enter, and a great
#: many drafters set it to Enter to repeat the last command.
SETTING_RIGHT_CLICK = "input/right_click"
RIGHT_CLICK_MENU = "menu"
RIGHT_CLICK_ENTER = "enter"

#: Persisted display toggles that were session-only before.
SETTING_LWT = "display/lineweight"
SETTING_GRID = "display/grid"
#: Wait for the vertical refresh before showing a frame. On costs a frame of
#: latency and cannot tear; off is the other way round.
SETTING_VSYNC = "display/vsync"
#: Line smoothing = multisampling in the widget's own framebuffer. Fixed
#: when the canvas is created, so it takes effect on the next start.
SETTING_MSAA = "display/msaa"


#: The same choice with objects selected (the Edit mode of classic CAD's
#: Right-click Customization): Enter then repeats the last command on them.
SETTING_RIGHT_CLICK_EDIT = "input/right_click_edit"


def right_click_mode(edit: bool = False) -> str:
    """What the right button does on a canvas with no command running:
    nothing selected (Default mode), or objects selected (``edit``)."""
    key = SETTING_RIGHT_CLICK_EDIT if edit else SETTING_RIGHT_CLICK
    value = str(QSettings().value(key, RIGHT_CLICK_MENU))
    return value if value in (RIGHT_CLICK_MENU, RIGHT_CLICK_ENTER) \
        else RIGHT_CLICK_MENU


#: The format Save As starts on: one of the keys of
#: MainWindow._save_formats.
SETTING_SAVE_FORMAT = "files/save_format"
SAVE_FORMATS = ("dwg", "dxf", "dxf2000")


def save_format() -> str:
    value = str(QSettings().value(SETTING_SAVE_FORMAT, SAVE_FORMATS[0]))
    return value if value in SAVE_FORMATS else SAVE_FORMATS[0]


def _int_setting(key: str, default: int) -> int:
    try:
        return int(QSettings().value(key, default))
    except (TypeError, ValueError):
        return default


#: The categories down the left: (key, English name, the drawn icon beside
#: it -- None for a letter of its own).
CATEGORIES = (
    ("interface", "Interface", "MATCHPROP"),
    ("files", "Files", "OPEN"),
    ("open_save", "Open and Save", "SAVE"),
    ("display", "Display", "ZOOM_EXTENTS"),
    ("drafting", "Drafting", "POINT"),
    ("user", "User Preferences", "PAN"),
    ("selection", "Selection", "MOVE"),
    ("ai", "AI Assistant", None),
)

_SIZE_KEY = "options/size"
_OPEN_SIZE = QSize(860, 640)

#: What a control applies when it changes, in the order they run when all of
#: them do. The language goes last: it rebuilds the menus and this window.
_SECTION_ORDER = ("files", "save", "autosave", "startup", "theme", "accent",
                  "icon_size", "canvas", "restart", "crosshair", "selection",
                  "viewres", "osnap", "right_click", "ai", "language")

_DEFAULTS_NOTE = (
    "Puts the settings of this window back to how IngeCAD comes. The "
    "language, the window colors, the AI assistant and the plugins' pages "
    "stay as they are.")


def fold_text(text: str) -> str:
    """``text`` for a search: no accents, no case."""
    plain = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(c for c in plain if not unicodedata.combining(c)).casefold()


def _words(widget: QWidget) -> str:
    """What a search reads in a widget: labels, buttons, tooltips."""
    parts = []
    for w in [widget, *widget.findChildren(QWidget)]:
        if isinstance(w, (QLabel, QAbstractButton)):
            parts.append(w.text())
        parts.append(w.toolTip())
    return " ".join(parts)


def _item_widgets(item) -> list:
    """The widgets an item of a form row holds."""
    if item.widget() is not None:
        return [item.widget()]
    layout, out = item.layout(), []
    if layout is not None:
        for i in range(layout.count()):
            out.extend(_item_widgets(layout.itemAt(i)))
    return out


def _row_widgets(form: QFormLayout, row: int) -> list:
    out = []
    for role in (QFormLayout.LabelRole, QFormLayout.FieldRole,
                 QFormLayout.SpanningRole):
        item = form.itemAt(row, role)
        if item is not None:
            out.extend(_item_widgets(item))
    return out


class _ScrollingPage(QScrollArea):
    """A page that scrolls when the window is shorter than it."""

    def __init__(self, page: QWidget) -> None:
        super().__init__()
        self.setWidget(page)
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.NoFrame)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(320, 120)


def _letter_icon(name: str) -> QIcon:
    """The initial of a category with no drawing, in the icons' ink."""
    letter = (name.strip() or "?")[0].upper()

    def paint():
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QPainter, QPen

        pixmap = theme.mark_pixmap(20)
        p = QPainter(pixmap)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(theme.color("icon_accent"), 1.4))
        p.drawRoundedRect(QRectF(2, 2, 16, 16), 4, 4)
        font = p.font()
        font.setPixelSize(11)
        font.setBold(True)
        p.setFont(font)
        p.setPen(theme.color("icon"))
        p.drawText(QRectF(2, 2, 16, 16), Qt.AlignCenter, letter)
        p.end()
        return pixmap

    return theme.themed_icon(("letter", letter), paint)


class OptionsDialog(QDialog):
    def __init__(self, window) -> None:
        super().__init__(window)
        self.window = window
        self.setMinimumWidth(440)
        #: what is fixed when the canvas is created, as it was on opening
        self._restart_at_open = (_bool_setting(SETTING_VSYNC, True),
                                 _int_setting(SETTING_MSAA, 4))
        self._quiet = True              # building, or many changes in one go
        self._pending: set[str] = set()     # text still being typed
        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(0, 0, 0, 0)
        self._root: QWidget | None = None
        #: VIEWRES regenerates the drawing: once, when the value settles
        self._viewres_timer = QTimer(self)
        self._viewres_timer.setSingleShot(True)
        self._viewres_timer.setInterval(400)
        self._viewres_timer.timeout.connect(lambda: self._run("viewres"))
        self._build()
        self._fit()

    # -- building -------------------------------------------------------------
    def _build(self) -> None:
        self._quiet = True
        self.setWindowTitle(tr("Options"))
        if self._root is not None:
            self._outer.removeWidget(self._root)
            self._root.hide()
            self._root.deleteLater()
        self._root = QWidget(self)
        self._outer.addWidget(self._root)
        root = QVBoxLayout(self._root)
        root.setSpacing(6)

        self.search = QLineEdit(self._root)
        self.search.setPlaceholderText(tr("Search settings..."))
        self.search.setClearButtonEnabled(True)
        root.addWidget(self.search)
        self.no_match = QLabel(tr("No setting matches this search."), self._root)
        self.no_match.hide()
        root.addWidget(self.no_match)

        body = QHBoxLayout()
        body.setSpacing(8)
        root.addLayout(body, 1)
        self.nav = QListWidget(self._root)
        self.nav.setIconSize(QSize(20, 20))
        self.nav.setUniformItemSizes(True)
        # the icons are drawn for the window's ground: a strong blue under
        # the chosen one would hide them on the light theme
        theme.style(self.nav, "QListWidget::item { padding: 3px 2px; }"
                              "QListWidget::item:selected { "
                              "background: @selected; color: @text_selected; }")
        body.addWidget(self.nav)
        self.stack = QStackedWidget(self._root)
        body.addWidget(self.stack, 1)

        #: (category, FoldSection, form): what a search goes over row by row
        self._forms: list = []
        self._columns: dict[str, QVBoxLayout] = {}
        self._search_hidden: set = set()
        self._plugin_pages: list = []
        builders = {"interface": self._interface_page, "files": self._files_page,
                    "open_save": self._open_save_page,
                    "display": self._display_page,
                    "drafting": self._drafting_page, "user": self._user_page,
                    "selection": self._selection_page}
        for key, name, icon in CATEGORIES:
            if key == "ai":
                from views.ai_panel import AiOptionsPage

                self._ai_page = page = AiOptionsPage(self, self.window)
            else:
                page = QWidget(self._root)
                column = QVBoxLayout(page)
                column.setContentsMargins(0, 0, 4, 0)
                column.setSpacing(8)
                self._columns[key] = column
                builders[key]()
                column.addStretch(1)
                self._even_labels(key)
            self._add_page(key, tr(name), page, icon)
        # A plugin may add a page of its own (docs/plugins.md): built with
        # (dialog, window), and its apply() runs at Close.
        manager = getattr(self.window, "plugins", None)
        for spec in (manager.active_specs() if manager is not None else []):
            if spec.options_page is None:
                continue
            page = spec.options_page(self, self.window)
            if isinstance(page.layout(), QFormLayout):
                page.layout().setRowWrapPolicy(QFormLayout.WrapLongRows)
            self._add_page(f"plugin:{spec.id}", tr(spec.name), page, None)
            self._plugin_pages.append(page)

        from views.wheel_guard import guard_wheel

        guard_wheel(self.stack)
        metrics = self.nav.fontMetrics()
        self.nav.setFixedWidth(64 + max(
            metrics.horizontalAdvance(name) for name in self.page_names()))
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)
        self.search.textChanged.connect(self._apply_search)

        # Every change is already applied: nothing to confirm nor to cancel.
        buttons = QDialogButtonBox(self._root)
        close = buttons.addButton(tr("Close"), QDialogButtonBox.AcceptRole)
        buttons.accepted.connect(self.accept)
        self.defaults_button = buttons.addButton(
            tr("Restore defaults"), QDialogButtonBox.ResetRole)
        self.defaults_button.setAutoDefault(False)
        self.defaults_button.setToolTip(tr(_DEFAULTS_NOTE))
        self.defaults_button.clicked.connect(self._ask_restore_defaults)
        root.addWidget(buttons)
        close.setDefault(True)

        self._wire()
        self._quiet = False
        self._refresh_restart_note()
        self.search.setFocus()

    def _add_page(self, key: str, name: str, page: QWidget, icon) -> None:
        self.stack.addWidget(_ScrollingPage(page))
        item = QListWidgetItem(self._category_icon(name, icon), name)
        item.setData(Qt.UserRole, key)
        item.setData(Qt.UserRole + 1, icon)
        self.nav.addItem(item)

    @staticmethod
    def _category_icon(name: str, icon) -> QIcon:
        drawn = icons.command_icon(icon) if icon else _letter_icon(name)
        # Qt tints the icon of the chosen row: give it the same drawing
        result = QIcon()
        for size in drawn.availableSizes():
            pixmap = drawn.pixmap(size, 1.0)
            result.addPixmap(pixmap, QIcon.Normal)
            result.addPixmap(pixmap, QIcon.Selected)
        return result

    def _section(self, category: str, key: str, title: str) -> QFormLayout:
        """A folding section of a page, and the form inside it."""
        from views.fold_section import FoldSection

        section = FoldSection(title, f"options/open/{key}")
        self._columns[category].addWidget(section)
        form = QFormLayout(section.body)
        form.setContentsMargins(8, 6, 8, 6)
        form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        form.setHorizontalSpacing(10)
        self._forms.append((category, section, form))
        return form

    def _even_labels(self, category: str) -> None:
        """One label column for the whole page, as in a single form."""
        labels = []
        for cat, _section, form in self._forms:
            for row in range(form.rowCount() if cat == category else 0):
                item = form.itemAt(row, QFormLayout.LabelRole)
                if item is not None and isinstance(item.widget(), QLabel):
                    labels.append(item.widget())
        width = max((label.sizeHint().width() for label in labels), default=0)
        for label in labels:
            label.setMinimumWidth(width)
            label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

    def _note(self, form: QFormLayout, text: str) -> QLabel:
        note = QLabel(text)
        note.setWordWrap(True)
        theme.style(note, "color: @note;")
        form.addRow(note)
        return note

    @staticmethod
    def _combo(choices, current) -> QComboBox:
        combo = QComboBox()
        for label, data in choices:
            combo.addItem(label, data)
        combo.setCurrentIndex(max(0, combo.findData(current)))
        return combo

    @staticmethod
    def _spin(low: int, high: int, value: int, suffix: str = "") -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(low, high)
        spin.setValue(value)
        spin.setSuffix(suffix)
        spin.setKeyboardTracking(False)     # "250" is not 2, 25 and 250
        return spin

    @staticmethod
    def _check(text: str, on: bool, tip: str = "") -> QCheckBox:
        box = QCheckBox(text)
        box.setChecked(on)
        box.setToolTip(tip)
        return box

    def _fit(self) -> None:
        """The size it was left at, never bigger than the screen."""
        saved = QSettings().value(_SIZE_KEY)
        size = saved if isinstance(saved, QSize) and saved.isValid() \
            else _OPEN_SIZE
        screen = self.screen()
        if screen is not None:
            free = screen.availableGeometry()
            size = size.boundedTo(QSize(free.width(), free.height() - 48))
        self.resize(size)

    # -- pages ----------------------------------------------------------------
    def _interface_page(self) -> None:
        from core import i18n
        from views.startup_dialog import SETTING_SHOW

        form = self._section("interface", "appearance", tr("Appearance"))
        self.theme = self._combo(
            ((tr(label), key) for key, label in theme.LABELS.items()),
            theme.choice())
        self.theme.setToolTip(
            tr("The colors of menus, toolbars, panels and dialogs. The "
               "drawing area keeps its own background: Colors..."))
        form.addRow(tr("Interface theme:"), self.theme)
        self.accent = self._combo(
            ((tr(label), key) for key, (label, *_) in theme.ACCENTS.items()),
            theme.accent())
        self._paint_accents()
        self.accent.setToolTip(
            tr("The second color of the icons, and the outline of what is on."))
        form.addRow(tr("Accent color:"), self.accent)
        self.toolbar_icons = self._combo(
            ((f"{label} ({size} px)", size) for label, size in zip(
                (tr("Small"), tr("Normal"), tr("Large"), tr("Extra large")),
                icons.TOOLBAR_SIZES)), icons.toolbar_icon_size())
        form.addRow(tr("Toolbar icon size:"), self.toolbar_icons)

        form = self._section("interface", "language", tr("Language"))
        # Each language in its own name: recognizable whichever is active.
        # The list comes from the packs in i18n/ — see core/i18n/packs.py.
        self.language = self._combo(
            ((i18n.language_name(code), code)
             for code in i18n.available_languages()), i18n.current_language())
        form.addRow(tr("Language:"), self.language)

        form = self._section("interface", "startup", tr("Startup"))
        self.show_startup = self._check(tr("Show the startup window"),
                                        _bool_setting(SETTING_SHOW, True))
        form.addRow(self.show_startup)

    def _files_page(self) -> None:
        from core import templates as templates_mod
        from views.startup_dialog import SETTING_TEMPLATE, SETTING_TEMPLATE_FILE

        form = self._section("files", "template", tr("New drawings"))
        # unset, it is the template new drawings really start from (metres):
        # showing "mm" here made a plain OK switch them to millimetres
        self.template = self._combo(
            ((tr("Millimeters"), "mm"), (tr("Centimeters"), "cm"),
             (tr("Meters"), "m"), (tr("Inches"), "in"),
             (tr("Drawing file"), templates_mod.FILE_TEMPLATE)),
            str(QSettings().value(SETTING_TEMPLATE,
                                  templates_mod.DEFAULT_TEMPLATE)))
        form.addRow(tr("New drawings start in:"), self.template)
        self.template_row = QWidget()
        row = QHBoxLayout(self.template_row)
        row.setContentsMargins(0, 0, 0, 0)
        self.template_file = QLineEdit(
            str(QSettings().value(SETTING_TEMPLATE_FILE, "") or ""))
        browse = QPushButton(tr("Browse..."))
        browse.setAutoDefault(False)
        browse.clicked.connect(self._browse_template)
        row.addWidget(self.template_file, 1)
        row.addWidget(browse)
        form.addRow(tr("Drawing file:"), self.template_row)
        self.template.currentIndexChanged.connect(self._template_changed)
        self._template_changed()
        self._note(form, tr("The template a new drawing is created from — the "
                            "same choice the startup window offers."))

    def _template_changed(self, *_args) -> None:
        from core import templates as templates_mod

        self.template_row.setEnabled(
            self.template.currentData() == templates_mod.FILE_TEMPLATE)

    def _browse_template(self) -> None:
        filename = file_dialogs.get_open_file(
            self, tr("Template for new drawings"),
            tr("Drawings (*.dwg *.dxf *.dwt);;All files (*)"),
            preferred=self.template_file.text() or None)
        if filename:
            self.template_file.setText(filename)
            self._changed("files")

    def _open_save_page(self) -> None:
        """The classic Open and Save tab, with its File Safety Precautions
        group: the automatic save and how often it runs (SAVETIME)."""
        from core import autosave

        form = self._section("open_save", "file_save", tr("File Save"))
        self.save_format = self._combo(
            ((text, key) for key, text
             in self.window._save_formats(starting="dwg")), save_format())
        form.addRow(tr("Save As starts on:"), self.save_format)

        form = self._section("open_save", "safety",
                             tr("File Safety Precautions"))
        minutes = autosave.savetime()
        self.autosave_on = self._check(tr("Automatic save"), minutes > 0)
        form.addRow(self.autosave_on)
        self.autosave_minutes = self._spin(
            1, autosave.MAX_SAVETIME, minutes or autosave.DEFAULT_SAVETIME)
        self.autosave_minutes.setEnabled(minutes > 0)
        self.autosave_on.toggled.connect(self.autosave_minutes.setEnabled)
        form.addRow(tr("Minutes between saves:"), self.autosave_minutes)
        self._note(form, tr(
            "The drawing is copied to a recovery file while you work; a "
            "real save clears it. The copy is written in the background, "
            "so it does not interrupt what you are doing. What a crash "
            "leaves behind is offered at the next start, and in File ▸ "
            "Drawing Utilities ▸ Drawing Recovery."))
        # A field and not a wrapped label: a Windows path breaks after "C:"
        # and the row showed only that
        self.autosave_path = QLineEdit(str(autosave.save_file_path()))
        self.autosave_path.setReadOnly(True)
        self.autosave_path.setCursorPosition(0)
        self.autosave_path.setToolTip(self.autosave_path.text())
        form.addRow(tr("Recovery files are kept in:"), self.autosave_path)

    def _display_page(self) -> None:
        viewport = self.window.viewport
        form = self._section("display", "elements", tr("Window Elements"))
        self.show_lwt = self._check(tr("Display lineweights"),
                                    bool(viewport.lwt_on))
        form.addRow(self.show_lwt)
        self.show_grid = self._check(tr("Display grid"), bool(viewport.grid_on))
        form.addRow(self.show_grid)
        self.show_ucsicon = self._check(
            tr("Display the UCS icon"), bool(viewport.ucsicon_on),
            tr("UCSICON: the X and Y arrows at the origin, or in the corner "
               "when the origin is out of view."))
        form.addRow(self.show_ucsicon)
        self.show_axes = self._check(tr("Display the X and Y axis lines"),
                                     bool(viewport.axes_on))
        form.addRow(self.show_axes)
        self.colors_button = QPushButton(tr("Colors..."))
        self.colors_button.setAutoDefault(False)
        self.colors_button.setToolTip(
            tr("Background of the model, sheets and the Block Editor — "
               "AutoCAD's Drawing Window Colors."))
        self.colors_button.clicked.connect(self._open_window_colors)
        row = QHBoxLayout()
        row.addWidget(self.colors_button)
        row.addStretch(1)
        form.addRow(tr("Background:"), row)

        # The classic Crosshair Size (CURSORSIZE) and the crosshair colour.
        form = self._section("display", "crosshair", tr("Crosshair"))
        self.cursorsize = self._spin(1, 100, viewport_prefs.cursorsize(), " %")
        self.cursorsize.setToolTip(
            tr("The crosshair length as a percentage of the screen, like "
               "AutoCAD's CURSORSIZE. 100 reaches every edge; AutoCAD's own "
               "default is 5."))
        form.addRow(tr("Crosshair size:"), self.cursorsize)
        self._crosshair_color = viewport_prefs.crosshair_color()
        self.crosshair_swatch = QPushButton()
        self.crosshair_swatch.setAutoDefault(False)
        self.crosshair_swatch.setMinimumWidth(70)
        self.crosshair_swatch.clicked.connect(self._pick_crosshair_color)
        self.crosshair_auto = QPushButton(tr("Automatic"))
        self.crosshair_auto.setAutoDefault(False)
        self.crosshair_auto.setToolTip(
            tr("Light over the dark model, dark over a white sheet — what "
               "the canvas did before there was a choice."))
        self.crosshair_auto.clicked.connect(self._reset_crosshair_color)
        row = QHBoxLayout()
        row.addWidget(self.crosshair_swatch)
        row.addWidget(self.crosshair_auto)
        row.addStretch(1)
        form.addRow(tr("Crosshair color:"), row)
        self._show_crosshair_swatch()

        form = self._section("display", "resolution", tr("Display resolution"))
        self.viewres = self._spin(backend.VIEWRES_MIN, backend.VIEWRES_MAX,
                                  backend.viewres())
        self.viewres.setToolTip(
            tr("VIEWRES: how many short vectors a circle or arc is drawn "
               "with. A small circle can look like a polygon when you zoom "
               "in; raising this smooths it, and may slow the regen down."))
        form.addRow(tr("Arc and circle smoothness:"), self.viewres)
        self.msaa = self._combo(((tr("Off (fastest)"), 0),
                                 (tr("Smooth (4x)"), 4),
                                 (tr("Smoothest (8x)"), 8)),
                                _int_setting(SETTING_MSAA, 4))
        self.msaa.setToolTip(
            tr("Softens the staircase on slanted lines and text. Measured on "
               "a real sheet: 4x costs about 0.7 ms of a frame, 8x about "
               "1.8 ms. Takes effect the next time IngeCAD starts."))
        form.addRow(tr("Line smoothing:"), self.msaa)
        self.vsync = self._check(
            tr("Wait for the screen refresh (no tearing)"),
            _bool_setting(SETTING_VSYNC, True),
            tr("On, a frame waits for the monitor: nothing ever tears, and "
               "the pointer runs up to one refresh ahead of the drawing. "
               "Off, the canvas answers sooner and may show a seam while "
               "panning. Takes effect the next time IngeCAD starts."))
        form.addRow(self.vsync)
        self.restart_note = self._note(
            form, tr("Restart IngeCAD to apply this change."))

    def _drafting_page(self) -> None:
        """The very list the Drafting Settings dialog shows — same widget,
        so the two can never disagree about what a snap is called."""
        from views.osnap_dialog import OsnapModesPanel

        form = self._section("drafting", "osnap", tr("Object Snap"))
        self.osnap_panel = OsnapModesPanel(None, self.window.tools.osnap_modes,
                                           self.window.tools.osnap_on)
        for button in self.osnap_panel.findChildren(QPushButton):
            button.setAutoDefault(False)
        form.addRow(self.osnap_panel)

    def _user_page(self) -> None:
        form = self._section("user", "right_click",
                             tr("Right-click Customization"))
        choices = ((tr("Show the shortcut menu"), RIGHT_CLICK_MENU),
                   (tr("Repeat the last command (Enter)"), RIGHT_CLICK_ENTER))
        self.right_click = self._combo(choices, right_click_mode())
        form.addRow(QLabel(
            tr("Right-click in the drawing area, with no command running "
               "and nothing selected:")))
        form.addRow(self.right_click)
        self.right_click_edit = self._combo(choices, right_click_mode(edit=True))
        form.addRow(QLabel(
            tr("Right-click in the drawing area, with no command running "
               "and objects selected:")))
        form.addRow(self.right_click_edit)

    def _selection_page(self) -> None:
        from views.tool_controller import gripobjlimit

        form = self._section("selection", "pickbox", tr("Pickbox"))
        self.pickbox = self._spin(1, 50, apertures.pickbox(), " px")
        self.pickbox.setToolTip(
            tr("AutoCAD's PICKBOX: the little square at the cursor that "
               "picks objects. It sets what you SEE and what actually "
               "catches, together."))
        form.addRow(tr("Pickbox size:"), self.pickbox)
        form = self._section("selection", "grips", tr("Grips"))
        self.gripobjlimit = self._spin(0, 32767, gripobjlimit())
        self.gripobjlimit.setSpecialValueText(tr("Always show grips"))
        form.addRow(tr("Object selection limit for display of grips:"),
                    self.gripobjlimit)
        self._note(form, tr(
            "Grips are hidden when the selection holds more objects than "
            "this. Drawing thousands of them costs a frame; 0 always "
            "shows them."))

    # -- colours --------------------------------------------------------------
    def _paint_accents(self) -> None:
        for i in range(self.accent.count()):
            chip = theme.mark_pixmap(14)
            chip.fill(QColor(theme.accent_shade(self.accent.itemData(i))))
            self.accent.setItemIcon(i, QIcon(chip))

    def theme_changed(self) -> None:
        """views.theme's hook: what it does not find by itself."""
        for i in range(self.nav.count()):
            item = self.nav.item(i)
            item.setIcon(self._category_icon(item.text(),
                                             item.data(Qt.UserRole + 1)))
        self._paint_accents()

    def _show_crosshair_swatch(self) -> None:
        color = self._crosshair_color
        self.crosshair_swatch.setText(tr("Automatic") if color is None else "")
        self.crosshair_swatch.setStyleSheet(
            "" if color is None else f"background-color: {color.name()};")
        self.crosshair_auto.setVisible(color is not None)

    def _open_window_colors(self) -> None:
        from views.window_colors_dialog import WindowColorsDialog

        dialog = WindowColorsDialog(self)
        if dialog.exec() != WindowColorsDialog.Accepted:
            return
        # this page's own swatch mirrors the dialog's crosshair edit
        self._crosshair_color = viewport_prefs.crosshair_color()
        self._show_crosshair_swatch()
        if dialog.changed_backgrounds():
            # ACI 7 flips and text masks refill against the new canvas:
            # only a regen re-resolves those colours.
            window = self.parent()
            if window is not None and hasattr(window, "regen_in_memory"):
                window.regen_in_memory()
                # With no drawing there is nothing to regenerate, but the
                # empty canvas wears the colour too.
                window.viewport.update()

    def _pick_crosshair_color(self) -> None:
        from PySide6.QtWidgets import QColorDialog

        start = self._crosshair_color
        chosen = QColorDialog.getColor(
            start if start is not None else QColor(215, 215, 215), self,
            tr("Crosshair color"))
        if chosen.isValid():
            self._crosshair_color = chosen
            self._show_crosshair_swatch()
            self._changed("crosshair")

    def _reset_crosshair_color(self) -> None:
        self._crosshair_color = None
        self._show_crosshair_swatch()
        self._changed("crosshair")

    # -- search ---------------------------------------------------------------
    def _apply_search(self, text: str) -> None:
        """Show only the settings whose words hold ``text``, on every page;
        a page with none is greyed in the list."""
        query = fold_text(text).strip()
        found = {}
        names = {self.nav.item(i).data(Qt.UserRole):
                 fold_text(self.nav.item(i).text())
                 for i in range(self.nav.count())}
        for category, section, form in self._forms:
            whole = query in names[category] or query in fold_text(section.title())
            any_row = False
            for row in range(form.rowCount()):
                mark = (id(form), row)
                widgets = _row_widgets(form, row)
                if mark not in self._search_hidden \
                        and all(w.isHidden() for w in widgets):
                    continue            # hidden by the dialog itself
                show = whole or query in fold_text(
                    " ".join(_words(w) for w in widgets))
                any_row = any_row or show
                if show and mark in self._search_hidden:
                    self._search_hidden.discard(mark)
                    form.setRowVisible(row, True)
                elif not show and mark not in self._search_hidden:
                    self._search_hidden.add(mark)
                    form.setRowVisible(row, False)
            section.setVisible(any_row)
            section.show_body(any_row if query else section.header.isChecked())
            found[category] = found.get(category, False) or any_row
        first = None
        for i in range(self.nav.count()):
            item = self.nav.item(i)
            key = item.data(Qt.UserRole)
            if key in found:
                on = found[key]
            else:                       # the assistant's or a plugin's page
                on = query in names[key] or query in fold_text(
                    _words(self.stack.widget(i).widget()))
            item.setFlags(item.flags() | Qt.ItemIsEnabled if on
                          else item.flags() & ~Qt.ItemIsEnabled)
            if on and first is None:
                first = i
        self.no_match.setVisible(first is None)
        current = self.nav.currentItem()
        if first is not None and not (current is not None
                                      and current.flags() & Qt.ItemIsEnabled):
            self.nav.setCurrentRow(first)

    def page_names(self) -> list[str]:
        return [self.nav.item(i).text() for i in range(self.nav.count())]

    def matching_pages(self) -> list[str]:
        """The pages the search leaves enabled, in their order."""
        return [self.nav.item(i).text() for i in range(self.nav.count())
                if self.nav.item(i).flags() & Qt.ItemIsEnabled]

    # -- live changes ---------------------------------------------------------
    def _wire(self) -> None:
        """Each control applies its part as soon as it changes."""
        ai = self._ai_page
        for section, widgets in (
                ("files", (self.template, self.template_file)),
                ("save", (self.save_format,)),
                ("autosave", (self.autosave_on, self.autosave_minutes)),
                ("startup", (self.show_startup,)),
                ("theme", (self.theme,)), ("accent", (self.accent,)),
                ("icon_size", (self.toolbar_icons,)),
                ("canvas", (self.show_lwt, self.show_grid, self.show_ucsicon,
                            self.show_axes)),
                ("restart", (self.vsync, self.msaa)),
                ("crosshair", (self.cursorsize,)),
                ("selection", (self.pickbox, self.gripobjlimit)),
                ("viewres", (self.viewres,)),
                ("osnap", self.osnap_panel.findChildren(QCheckBox)),
                ("right_click", (self.right_click, self.right_click_edit)),
                ("ai", (ai.assistant_on, ai.provider, ai.model, ai.base_url,
                        ai.key, ai.mcp_on)),
                ("language", (self.language,))):
            for widget in widgets:
                self._live(widget, section)

    def _live(self, widget, section: str) -> None:
        def changed(*_args) -> None:
            self._changed(section)

        if isinstance(widget, QCheckBox):
            widget.toggled.connect(changed)
        elif isinstance(widget, QComboBox):
            widget.currentIndexChanged.connect(changed)
        elif isinstance(widget, QSpinBox):
            widget.valueChanged.connect(changed)
        else:
            # typed text applies when the box is left; Close applies what
            # is still being typed
            widget.textEdited.connect(lambda _t: self._pending.add(section))
            widget.editingFinished.connect(
                lambda: section in self._pending and self._changed(section))

    def _changed(self, section: str) -> None:
        if self._quiet:
            return
        if section == "viewres":
            self._viewres_timer.start()
            return
        self._run(section)

    def _run(self, *sections: str) -> None:
        settings = QSettings()
        for name in _SECTION_ORDER:
            if name in sections:
                self._pending.discard(name)
                getattr(self, "_apply_" + name)(settings)
        settings.sync()
        self._refresh_restart_note()

    def _refresh_restart_note(self) -> None:
        now = (self.vsync.isChecked(), self.msaa.currentData())
        self.restart_note.setVisible(now != self._restart_at_open)

    def apply(self) -> None:
        """Everything at once, as it stands."""
        self._viewres_timer.stop()
        for page in self._plugin_pages:
            if hasattr(page, "apply"):
                page.apply()
        self._run(*_SECTION_ORDER)

    def accept(self) -> None:
        if self._viewres_timer.isActive():
            self._viewres_timer.stop()
            self._pending.add("viewres")
        for page in self._plugin_pages:
            if hasattr(page, "apply"):
                page.apply()
        self._run(*self._pending)
        super().accept()

    def reject(self) -> None:
        self.accept()       # Esc and the window's x are Close

    def done(self, result: int) -> None:
        QSettings().setValue(_SIZE_KEY, self.size())
        super().done(result)

    # -- what each part does --------------------------------------------------
    def _apply_files(self, settings) -> None:
        from core import templates as templates_mod
        from views.startup_dialog import SETTING_TEMPLATE, SETTING_TEMPLATE_FILE

        own = self.template_file.text().strip()
        settings.setValue(SETTING_TEMPLATE_FILE, own)
        if own or self.template.currentData() != templates_mod.FILE_TEMPLATE:
            settings.setValue(SETTING_TEMPLATE, self.template.currentData())

    def _apply_save(self, settings) -> None:
        settings.setValue(SETTING_SAVE_FORMAT, self.save_format.currentData())

    def _apply_autosave(self, _settings) -> None:
        from core import autosave

        autosave.set_savetime(self.autosave_minutes.value()
                              if self.autosave_on.isChecked() else 0)
        arm = getattr(self.window, "_autosave_arm", None)
        if arm is not None:
            arm()          # the new interval starts counting now

    def _apply_startup(self, settings) -> None:
        from views.startup_dialog import SETTING_SHOW

        settings.setValue(SETTING_SHOW, self.show_startup.isChecked())

    def _apply_theme(self, _settings) -> None:
        if self.theme.currentData() != theme.choice():
            theme.choose(self.theme.currentData())

    def _apply_accent(self, _settings) -> None:
        if self.accent.currentData() != theme.accent():
            theme.choose_accent(self.accent.currentData())

    def _apply_icon_size(self, settings) -> None:
        settings.setValue(icons.SETTING_TOOLBAR_ICON,
                          self.toolbar_icons.currentData())
        self.window.refresh_toolbar_icons()

    def _apply_canvas(self, settings) -> None:
        viewport = self.window.viewport
        viewport.lwt_on = self.show_lwt.isChecked()
        viewport.grid_on = self.show_grid.isChecked()
        settings.setValue(SETTING_LWT, viewport.lwt_on)
        settings.setValue(SETTING_GRID, viewport.grid_on)
        settings.setValue(viewport_prefs.SETTING_UCSICON,
                          self.show_ucsicon.isChecked())
        settings.setValue(viewport_prefs.SETTING_AXES,
                          self.show_axes.isChecked())
        viewport.refresh_ucs_prefs()
        self.window._update_mode_buttons()

    def _apply_restart(self, settings) -> None:
        settings.setValue(SETTING_VSYNC, self.vsync.isChecked())
        settings.setValue(SETTING_MSAA, self.msaa.currentData())

    def _apply_crosshair(self, settings) -> None:
        settings.setValue(viewport_prefs.SETTING_CURSORSIZE,
                          self.cursorsize.value())
        settings.setValue(viewport_prefs.SETTING_CROSSHAIR_COLOR,
                          "" if self._crosshair_color is None
                          else self._crosshair_color.name())
        self.window.viewport.refresh_cursor_prefs()

    def _apply_selection(self, settings) -> None:
        from views.tool_controller import SETTING_GRIPOBJLIMIT

        settings.setValue(apertures.SETTING_PICKBOX, self.pickbox.value())
        settings.setValue(SETTING_GRIPOBJLIMIT, self.gripobjlimit.value())
        self.window.tools._grips_cache = None   # the limit moved: re-decide
        self.window.viewport.refresh_cursor_prefs()

    def _apply_viewres(self, settings) -> None:
        if self.viewres.value() != backend.viewres():
            settings.setValue(backend.SETTING_VIEWRES, self.viewres.value())
            # "The model is regenerated" (VIEWRES, p.2049) -- the tolerance
            # is baked into the tessellation, so only a regen can show it.
            # The overlay tessellates at the same tolerance, so it has to
            # follow or a freshly drawn arc would not match the base scene.
            self.window.refresh_curve_tolerance()

    def _apply_osnap(self, _settings) -> None:
        tools = self.window.tools
        tools.osnap_modes = set(self.osnap_panel.modes())
        tools.osnap_on = self.osnap_panel.osnap_on()
        self.window._save_osnap_modes()
        self.window._update_mode_buttons()

    def _apply_right_click(self, settings) -> None:
        settings.setValue(SETTING_RIGHT_CLICK, self.right_click.currentData())
        settings.setValue(SETTING_RIGHT_CLICK_EDIT,
                          self.right_click_edit.currentData())

    def _apply_ai(self, _settings) -> None:
        self._ai_page.apply()

    def _apply_language(self, _settings) -> None:
        from core import i18n

        if self.language.currentData() != i18n.current_language():
            self.window._set_language(self.language.currentData())
            # this window too, once the list that asked has finished
            QTimer.singleShot(0, self._rebuild)

    def _rebuild(self) -> None:
        if not self.isVisible():
            return
        for page in self._plugin_pages:     # what was typed there stays
            if hasattr(page, "apply"):
                page.apply()
        self._run(*self._pending)
        row = self.nav.currentRow()
        self._build()
        self.nav.setCurrentRow(row)

    # -- defaults -------------------------------------------------------------
    def _ask_restore_defaults(self) -> None:
        answer = QMessageBox.question(
            self, tr("Restore defaults"), tr(_DEFAULTS_NOTE),
            QMessageBox.Ok | QMessageBox.Cancel, QMessageBox.Cancel)
        if answer == QMessageBox.Ok:
            self.restore_defaults()

    def restore_defaults(self) -> None:
        """Every control at the value a fresh profile gets, applied once."""
        from core import autosave, osnap as osnap_modes
        from core import templates as templates_mod
        from views.tool_controller import GRIPOBJLIMIT_DEFAULT

        def pick(combo, data) -> None:
            combo.setCurrentIndex(max(0, combo.findData(data)))

        self._quiet = True
        try:
            pick(self.theme, theme.DARK)
            pick(self.accent, theme.GREEN)
            pick(self.toolbar_icons, icons.SIZE)
            self.show_startup.setChecked(True)
            pick(self.template, templates_mod.DEFAULT_TEMPLATE)
            pick(self.save_format, SAVE_FORMATS[0])
            self.autosave_on.setChecked(True)
            self.autosave_minutes.setValue(autosave.DEFAULT_SAVETIME)
            self.show_lwt.setChecked(True)
            self.show_grid.setChecked(False)
            self.show_ucsicon.setChecked(True)
            self.show_axes.setChecked(True)
            self.vsync.setChecked(True)
            pick(self.msaa, 4)
            self.viewres.setValue(backend.VIEWRES_DEFAULT)
            self.cursorsize.setValue(viewport_prefs.CURSORSIZE_DEFAULT)
            self._crosshair_color = None
            self._show_crosshair_swatch()
            self.pickbox.setValue(apertures.PICKBOX_DEFAULT)
            self.gripobjlimit.setValue(GRIPOBJLIMIT_DEFAULT)
            pick(self.right_click, RIGHT_CLICK_MENU)
            pick(self.right_click_edit, RIGHT_CLICK_MENU)
            self.osnap_panel.set_state(
                osnap_modes.from_bits(osnap_modes.DEFAULT_BITS), True)
        finally:
            self._quiet = False
        self._run(*(s for s in _SECTION_ORDER if s not in ("ai", "language")))
