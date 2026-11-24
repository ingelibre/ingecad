# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""Layer manager panel (LA), classic AutoCAD-style table.

Columns: current, name, on, freeze, lock, color. Toolbar: new / delete /
set-current. Double-click a row makes it current; the name cell renames.
Every change routes through the layer Commands so undo/redo is exact.

Above the table, when the drawing carries any, the layer filters AutoCAD
saved with it (groups and property filters, ``core.layer_filters``): a
click shows that filter's layers, a right-click turns them on, off, frozen
or locked in one undo step, and makes, renames or deletes a group. Layers
join a group dragged onto it or from their own right-click menu.
"""
from __future__ import annotations

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core import layer_filters
from core import layers as layer_ops
from core.i18n import tr, tr_context
from views.color_dialog import (BYBLOCK, BYLAYER, STANDARD_ACIS, aci_label,
                                aci_qcolor, swatch_icon)
from views import theme
from views.icons import layer_state_icon


# Dash patterns for the previews, by the family a standard linetype's name
# starts with. The drawing carries the real definitions; this only has to
# make the list recognisable at a glance, the way AutoCAD's preview does.
_LINETYPE_DASHES = (
    ("CENTER", [9, 3, 3, 3]),
    ("DASHDOT", [8, 3, 1, 3]),
    ("DASHED", [7, 4]),
    ("DIVIDE", [8, 3, 1, 3, 1, 3]),
    ("DOT", [1, 4]),
    ("PHANTOM", [10, 3, 2, 3, 2, 3]),
    ("HIDDEN", [5, 3]),
)


def linetype_icon(name: str, document=None, width: int = 58, height: int = 12):
    """A short sample of the linetype, as the AutoCAD combo shows."""
    upper = (name or "").upper()
    dashes = next((tuple(d) for prefix, d in _LINETYPE_DASHES
                   if upper.startswith(prefix)), ())
    return theme.themed_icon(
        ("linetype", dashes, width, height),
        lambda: _line_sample(width, height, 1.3, dashes))


def _line_sample(width: int, height: int, thickness: float, dashes=()):
    """A line across a small tile, in the theme's ink."""
    from PySide6.QtGui import QPainter, QPen

    pm = QPixmap(width, height)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    pen = QPen(theme.color("sample"), thickness)
    if dashes:
        pen.setDashPattern(list(dashes))
    p.setPen(pen)
    p.drawLine(2, height // 2, width - 2, height // 2)
    p.end()
    return pm


def lineweight_icon(value: int, width: int = 34, height: int = 12):
    """A line drawn at the weight it names (ByLayer/ByBlock stay hairlines)."""
    # 0.00 mm is a hairline; 2.11 mm is the thickest AutoCAD offers. Five
    # pixels of range is enough to tell them apart in a combo.
    thickness = 1.0 if value < 0 else 1.0 + min(value, 211) / 211.0 * 4.0
    return theme.themed_icon(
        ("lineweight", thickness, width, height),
        lambda: _line_sample(width, height, thickness))


_PICK_COLOR = -999


def fill_color_combo(combo, include_bylayer: bool = True) -> None:
    """Populate a color combo with swatches (not "Color N" text).

    The last entry opens the Select Color dialog (the full ACI palette);
    the picked color joins the combo as a normal item and the consumer's
    activated/currentIndexChanged flow fires as if it had been listed all
    along — so every color combo in the app gains the palette for free.
    """
    if include_bylayer:
        combo.addItem(tr("ByLayer"), BYLAYER)
        combo.addItem(tr("ByBlock"), BYBLOCK)
    for aci in STANDARD_ACIS:
        combo.addItem(swatch_icon(aci), aci_label(aci), aci)
    combo.addItem(tr("Select Color..."), _PICK_COLOR)

    state = {"last": 0}

    def on_activated(index: int) -> None:
        if combo.itemData(index) != _PICK_COLOR:
            state["last"] = index
            return
        from views.color_dialog import SelectColorDialog

        dialog = SelectColorDialog(combo.window(),
                                   include_bylayer=include_bylayer)
        if not dialog.exec():
            combo.setCurrentIndex(state["last"])
            return
        aci = dialog.result_aci()
        found = combo.findData(aci)
        if found < 0:
            found = combo.count() - 1     # insert before "Select Color..."
            combo.insertItem(found, swatch_icon(aci), aci_label(aci), aci)
        combo.setCurrentIndex(found)
        combo.activated.emit(found)

    combo.activated.connect(on_activated)


COLLAPSED_WIDTH = 22

#: Where a state cell keeps its state (on, thawed, unlocked, plots)
_STATE_ROLE = Qt.UserRole + 1

#: The two filters every drawing has, ahead of the drawing's own (which
#: are numbered from 0 in the tree's item data).
_ALL_LAYERS = -1
_USED_LAYERS = -2

_PANEL_STYLE = """
LayersPanel { background: @panel; }
LayersPanel QTableWidget { font-size: 11px; background: @well;
    alternate-background-color: @well_alt; }
LayersPanel QHeaderView::section { background: @header; padding: 1px;
    border: none; font-size: 11px; }
LayersPanel QToolButton { border: none; color: @text_side; padding: 2px 5px;
    font-size: 11px; }
LayersPanel QToolButton:hover { background: @hover; }
LayersPanel #sideLabel { color: @side_label; font-weight: bold; }
LayersPanel QTreeWidget { font-size: 11px; background: @well; }
"""


class _FilterTree(QTreeWidget):
    """The filter tree, a drop target for layers dragged from the table:
    dropped on a group, they join it (AutoCAD's way of filling a group)."""

    def __init__(self, panel) -> None:
        super().__init__(panel)
        self.panel = panel
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)

    def _group_at(self, event):
        if event.source() is not self.panel.table:
            return None
        row = self.panel._row_of(self.itemAt(event.position().toPoint()))
        if row is None or row.layer_filter.kind != layer_filters.GROUP:
            return None
        return row

    def dragEnterEvent(self, event) -> None:
        if event.source() is self.panel.table:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if self._group_at(event) is not None:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        row = self._group_at(event)
        if row is None:
            event.ignore()
            return
        event.acceptProposedAction()
        self.panel.group_layers(row.layer_filter.path,
                                self.panel.selected_layers(), True)


class LayersPanel(QWidget):
    changed = Signal()   # a layer edit landed: repaint the viewport

    def __init__(self, window) -> None:
        super().__init__(window)
        self.window = window
        self.setObjectName("LayersPanel")
        theme.style(self, _PANEL_STYLE)

        # Columns mirror the Layer Properties Manager (v0.2 subset): Status,
        # Name, On, Freeze, Lock, Color, Linetype, Lineweight, Plot,
        # Description. (Transparency / Plot Style / VP columns: see the
        # audit in docs/reference/layers-and-command-line.md.)
        self.table = QTableWidget(0, 10, self)
        self.table.setHorizontalHeaderItem(0, self._header_item("✓", tr("Status")))
        self.table.setHorizontalHeaderItem(1, self._header_item(tr("Name"), tr("Name")))
        self.table.setHorizontalHeaderItem(2, self._header_item(
            "", tr("On/Off"), layer_state_icon("on", True)))
        self.table.setHorizontalHeaderItem(3, self._header_item(
            "", tr("Freeze"), layer_state_icon("thaw", False)))
        self.table.setHorizontalHeaderItem(4, self._header_item(
            "", tr("Lock"), layer_state_icon("lock", True)))
        self.table.setHorizontalHeaderItem(5, self._header_item("■", tr("Color")))
        self.table.setHorizontalHeaderItem(6, self._header_item(tr("Linetype"), tr("Linetype")))
        self.table.setHorizontalHeaderItem(7, self._header_item(tr("Lineweight"), tr("Lineweight")))
        self.table.setHorizontalHeaderItem(8, self._header_item(
            "", tr("Plot"), layer_state_icon("plot", True)))
        self.table.setHorizontalHeaderItem(9, self._header_item(tr("Description"), tr("Description")))
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setDefaultSectionSize(20)  # compact rows

        #: Columns the user has resized by hand: their width is theirs.
        self._user_sized: set[int] = set()
        self._auto_sizing = False

        header = self.table.horizontalHeader()
        # Every column that carries a value sizes itself to that value. The
        # widths used to be constants, and they were too small for their own
        # content at EVERY width of the panel -- measured on a real plan:
        # Color got 40 px and needed 43, Linetype 84 of 99, Lineweight 68 of
        # 85 -- so widening the sidebar never revealed them, and what it did
        # instead was squeeze Name and Description down to 24 px.
        # Interactive, NOT ResizeToContents: that mode re-measures the whole
        # column on every setItem while the table fills, which is O(rows^2)
        # -- measured on a real plan of 82 layers, one bulb click froze the
        # UI for 16 s against 103 ms. The content width is computed once per
        # refresh instead, in _size_columns.
        for col in (0, 2, 3, 4, 5, 6, 7, 8):
            header.setSectionResizeMode(col, QHeaderView.Interactive)
        # The two that can take any width: Name keeps whatever the user
        # gives it (and remembers it), Description takes what is left.
        header.setSectionResizeMode(1, QHeaderView.Interactive)
        header.setSectionResizeMode(9, QHeaderView.Stretch)
        self.table.setColumnWidth(1, self._remembered_name_width())
        self.table.setTextElideMode(Qt.ElideRight)
        header.sectionResized.connect(self._remember_name_width_change)
        # AutoCAD's Layer Properties Manager lets you right-click the header
        # and turn columns off; in a sidebar barely 280 px wide that is the
        # difference between scrolling sideways and reading the list.
        header.setContextMenuPolicy(Qt.CustomContextMenu)
        header.customContextMenuRequested.connect(self._header_menu)
        self._restore_hidden_columns()

        self.table.cellDoubleClicked.connect(self._on_double_click)
        self.table.cellChanged.connect(self._on_cell_changed)
        self.table.cellClicked.connect(self._on_cell_clicked)

        # Compact icon-buttons instead of wide text buttons.
        new_btn = self._tool_button("＋", tr("New layer"), self._new_layer)
        del_btn = self._tool_button("🗑", tr("Delete layer"), self._delete_layer)
        cur_btn = self._tool_button("✓", tr("Set current"),
                                    self._set_current_selected)
        # The tree only shows once a drawing has filters, so the first
        # group starts here, as at the top of the manager.
        group_btn = self._tool_button("", tr("New Group Filter"),
                                      lambda: self.new_group_filter())
        from PySide6.QtWidgets import QStyle
        group_btn.setIcon(self.style().standardIcon(QStyle.SP_FileDialogNewFolder))
        buttons = QHBoxLayout()
        buttons.setContentsMargins(2, 2, 2, 0)
        buttons.setSpacing(1)
        for b in (new_btn, del_btn, cur_btn, group_btn):
            buttons.addWidget(b)
        # "Search for layer" — filters the list live, like the manager's box.
        from PySide6.QtWidgets import QLineEdit
        self.search = QLineEdit(self)
        self.search.setPlaceholderText(tr("Search for layer"))
        self.search.setClearButtonEnabled(True)
        theme.style(
            self.search,
            "QLineEdit { background: @well; border: 1px solid @border;"
            " color: @text_list; font-size: 11px; padding: 1px 4px; }")
        self.search.textChanged.connect(lambda *_: self.refresh())
        buttons.addWidget(self.search, 1)

        # The layer filters (groups and property filters) the drawing
        # carries, as the manager's tree. Hidden while there are none: in
        # a sidebar, an "All" node alone would only take the table's room.
        self.filters = _FilterTree(self)
        self.filters.setHeaderHidden(True)
        self.filters.setIndentation(12)
        self.filters.setEditTriggers(QAbstractItemView.EditKeyPressed
                                     | QAbstractItemView.SelectedClicked)
        self.filters.setContextMenuPolicy(Qt.CustomContextMenu)
        self.filters.customContextMenuRequested.connect(self._filter_menu)
        self.filters.currentItemChanged.connect(self._filter_chosen)
        self.filters.itemChanged.connect(self._filter_renamed)
        self._filter_rows: list[layer_filters.FilterRow] = []
        self._filter_signature = None
        self._chosen_path = None
        self._filters_of = None
        # Layers are dragged from the table onto a group, or put in one
        # from their right-click menu.
        self.table.setDragEnabled(True)
        self.table.setDragDropMode(QAbstractItemView.DragOnly)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._table_menu)
        splitter = QSplitter(Qt.Vertical, self)
        splitter.addWidget(self.filters)
        splitter.addWidget(self.table)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([90, 400])
        splitter.setChildrenCollapsible(False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(1)
        layout.addLayout(buttons)
        layout.addWidget(splitter)

        self._loading = False
        self.refresh()

    def _tool_button(self, text, tip, slot) -> QToolButton:
        btn = QToolButton(self)
        btn.setText(text)
        btn.setToolTip(tip)
        btn.clicked.connect(slot)
        return btn

    @staticmethod
    def _header_item(text: str, tooltip: str, icon=None) -> QTableWidgetItem:
        item = QTableWidgetItem(text)
        item.setToolTip(tooltip)
        item.setTextAlignment(Qt.AlignCenter)
        if icon is not None:
            item.setIcon(icon)
        return item

    # -- data -----------------------------------------------------------------
    @property
    def document(self):
        return self.window.document

    #: Default width of the Name column, in pixels: a real plan's layer
    #: names ("_R_COLUMNAS_...", "0018 fondo") need about this much.
    NAME_WIDTH = 150

    def _remembered_name_width(self) -> int:
        try:
            width = int(QSettings().value("layers/name_width", self.NAME_WIDTH))
        except (TypeError, ValueError):
            width = self.NAME_WIDTH
        return max(40, width)

    def _remember_name_width_change(self, index: int, _old: int,
                                    new: int) -> None:
        """The user dragged a column edge: keep it.

        Name is kept across sessions; the value columns are remembered for
        the session, so that a width the user chose is not undone by the
        next refresh's content sizing.
        """
        if self._auto_sizing or new <= 0:
            return
        self._user_sized.add(index)
        if index == 1:
            QSettings().setValue("layers/name_width", int(new))

    def _size_columns(self) -> None:
        """Content widths for the value columns, computed ONCE per refresh.

        Columns the user has dragged keep the width they were given.
        """
        self._auto_sizing = True
        try:
            for col in (0, 2, 3, 4, 5, 6, 7, 8):
                if col not in self._user_sized and not self.table.isColumnHidden(col):
                    self.table.resizeColumnToContents(col)
        finally:
            self._auto_sizing = False

    #: Columns the user can hide. Name is not one of them -- a layer list
    #: without names is not a layer list.
    HIDEABLE = (0, 2, 3, 4, 5, 6, 7, 8, 9)

    #: Hidden until the user asks for it: Description is free text almost
    #: nobody fills in, and in a sidebar it cost the room the values need
    #: (Marco, 2026-09-27). A stored choice, even "show all", wins.
    DEFAULT_HIDDEN = "9"

    def _restore_hidden_columns(self) -> None:
        stored = QSettings().value("layers/hidden_columns", self.DEFAULT_HIDDEN)
        hidden = {int(c) for c in str(stored or "").split(",") if c.strip().isdigit()}
        for col in self.HIDEABLE:
            self.table.setColumnHidden(col, col in hidden)

    def _save_hidden_columns(self) -> None:
        hidden = [str(c) for c in self.HIDEABLE if self.table.isColumnHidden(c)]
        QSettings().setValue("layers/hidden_columns", ",".join(hidden))

    def _header_menu(self, pos) -> None:
        """Right-click on the header: which columns to show, and optimize."""
        from PySide6.QtWidgets import QMenu

        menu = QMenu(self)
        for col in self.HIDEABLE:
            item = self.table.horizontalHeaderItem(col)
            action = menu.addAction(item.toolTip() if item else str(col))
            action.setCheckable(True)
            action.setChecked(not self.table.isColumnHidden(col))
            action.triggered.connect(
                lambda checked, c=col: self._toggle_column(c, checked))
        menu.addSeparator()
        menu.addAction(tr("Optimize all columns"), self._optimize_columns)
        menu.exec(self.table.horizontalHeader().mapToGlobal(pos))

    def _toggle_column(self, col: int, visible: bool) -> None:
        self.table.setColumnHidden(col, not visible)
        self._save_hidden_columns()

    def _optimize_columns(self) -> None:
        """Every column back to the width its content needs, Name included."""
        self.table.resizeColumnToContents(1)
        QSettings().setValue("layers/name_width",
                             int(self.table.columnWidth(1)))

    def refresh(self) -> None:
        if self.document is None:
            self.table.setRowCount(0)
            self._fill_filters([])
            return
        self._loading = True
        infos = layer_ops.layer_list(self.document)
        self._fill_filters(layer_filters.filter_rows(self.document, infos))
        shown = self._filter_names(infos)
        if shown is not None:
            infos = [i for i in infos if i.name in shown]
        needle = self.search.text().strip().lower() if hasattr(self, "search") else ""
        if needle:
            import fnmatch
            pattern = needle if any(c in needle for c in "*?") else f"*{needle}*"
            infos = [i for i in infos
                     if fnmatch.fnmatchcase(i.name.lower(), pattern)]
        self._rows = [i.name for i in infos]
        self.table.setRowCount(len(infos))
        for row, info in enumerate(infos):
            self._fill_row(row, info)
        self._loading = False
        self._size_columns()

    # -- layer filters ----------------------------------------------------------
    def _fill_filters(self, rows: list[layer_filters.FilterRow]) -> None:
        """Rebuild the tree when the drawing's filters changed; otherwise
        keep it. Either way the chosen filter stays chosen (by its path:
        a rename or a new group rebuilds the tree)."""
        self._filter_rows = rows
        signature = (id(self.document), tuple(
            (r.layer_filter.path, r.layer_filter.kind, r.layer_filter.name)
            for r in rows))
        if signature == self._filter_signature:
            return
        self._filter_signature = signature
        if self._filters_of != id(self.document):
            self._filters_of = id(self.document)
            self._chosen_path = None         # another drawing: back to All
        chosen = self._chosen_path
        self.filters.blockSignals(True)
        self.filters.clear()
        root = QTreeWidgetItem(self.filters, [tr_context("Layer filter|All")])
        root.setData(0, Qt.UserRole, _ALL_LAYERS)
        used = QTreeWidgetItem(root, [tr("All Used Layers")])
        used.setData(0, Qt.UserRole, _USED_LAYERS)
        current = {None: root, "used": used}.get(chosen, root)
        parents = [root]
        for index, row in enumerate(rows):
            del parents[row.depth + 1:]
            item = QTreeWidgetItem(parents[-1], [row.layer_filter.name])
            item.setData(0, Qt.UserRole, index)
            item.setFlags(item.flags() | Qt.ItemIsEditable | Qt.ItemIsDropEnabled)
            if row.layer_filter.kind == layer_filters.PROPERTY:
                item.setToolTip(0, row.layer_filter.expression)
            if row.names is None:
                item.setDisabled(True)
                item.setToolTip(0, tr(
                    "This filter's rule uses a property IngeCAD does not "
                    "read yet: {rule}", rule=row.layer_filter.expression))
            if row.layer_filter.path == chosen:
                current = item
            parents.append(item)
        self.filters.expandAll()
        self.filters.setCurrentItem(current)
        self.filters.blockSignals(False)
        self._remember_chosen()
        self.filters.setVisible(bool(rows))

    def _chosen_filter(self) -> int:
        item = self.filters.currentItem()
        if item is None or not self._filter_rows:
            return _ALL_LAYERS
        return item.data(0, Qt.UserRole)

    def _row_of(self, item) -> layer_filters.FilterRow | None:
        index = item.data(0, Qt.UserRole) if item is not None else None
        if isinstance(index, int) and 0 <= index < len(self._filter_rows):
            return self._filter_rows[index]
        return None

    def _chosen_row(self) -> layer_filters.FilterRow | None:
        return self._row_of(self.filters.currentItem())

    def _remember_chosen(self) -> None:
        row = self._chosen_row()
        if row is not None:
            self._chosen_path = row.layer_filter.path
        elif self._chosen_filter() == _USED_LAYERS:
            self._chosen_path = "used"
        else:
            self._chosen_path = None

    def _filter_names(self, infos) -> set[str] | None:
        """The layers the chosen filter shows; None for all of them."""
        chosen = self._chosen_filter()
        if chosen == _ALL_LAYERS:
            return None
        if chosen == _USED_LAYERS:
            return {i.name for i in infos if i.in_use}
        if 0 <= chosen < len(self._filter_rows):
            return set(self._filter_rows[chosen].names or ())
        return None

    def _filter_chosen(self, *_args) -> None:
        self._remember_chosen()
        self.refresh()

    def _filter_menu(self, pos) -> None:
        """Right-click on a filter, as the manager's: a new group inside
        it (only a group or All can hold one), rename, delete, and its
        layers' Visibility and Lock."""
        item = self.filters.itemAt(pos)
        if item is None or self.document is None:
            return
        self.filters.setCurrentItem(item)
        row = self._row_of(item)
        menu = QMenu(self)
        if item.data(0, Qt.UserRole) == _ALL_LAYERS or (
                row is not None and row.layer_filter.kind == layer_filters.GROUP):
            menu.addAction(tr("New Group Filter"), self.new_group_filter)
        if row is not None:
            menu.addAction(tr("Rename"), lambda: self.filters.editItem(item))
            menu.addAction(tr("Delete"), self.delete_filter)
        if not item.isDisabled():
            menu.addSeparator()
            for label, prop, value in (
                    (tr("Turn layers on"), "on", True),
                    (tr("Turn layers off"), "on", False),
                    (tr("Thaw layers"), "frozen", False),
                    (tr("Freeze layers"), "frozen", True),
                    (tr("Lock layers"), "locked", True),
                    (tr("Unlock layers"), "locked", False)):
                if prop == "locked" and value:
                    menu.addSeparator()
                menu.addAction(label, lambda p=prop, v=value: self.set_filter_state(p, v))
        menu.exec(self.filters.viewport().mapToGlobal(pos))

    def set_filter_state(self, prop: str, value: bool) -> None:
        """Put every layer of the chosen filter in one state, one undo step."""
        infos = layer_ops.layer_list(self.document)
        shown = self._filter_names(infos)
        names = [i.name for i in infos if shown is None or i.name in shown]
        command = layer_filters.set_filter_state(self.document, names, prop, value)
        if command is None:
            self.window.command_line.echo(tr("Nothing to change."))
            return
        self._execute(command)

    def new_group_filter(self) -> None:
        """A new group inside the chosen group (at the top from All or a
        property filter), its name open for typing, as AutoCAD does."""
        if self.document is None:
            self.window.new_document()
        row = self._chosen_row()
        parent = (row.layer_filter.path if row is not None
                  and row.layer_filter.kind == layer_filters.GROUP else ())
        command = layer_filters.NewGroupFilterCommand(
            parent, layer_filters.unique_filter_name(self.document))
        self._execute(command)
        self._chosen_path = command.path
        self._filter_signature = None
        self.refresh()
        item = self.filters.currentItem()
        if item is not None and self._row_of(item) is not None:
            self.filters.editItem(item)

    def delete_filter(self) -> None:
        row = self._chosen_row()
        if row is None:
            return
        self._chosen_path = None
        self._execute(layer_filters.DeleteLayerFilterCommand(row.layer_filter.path))

    def _filter_renamed(self, item, _column: int) -> None:
        row = self._row_of(item)
        if row is None or self._loading:
            return
        new_name = item.text(0).strip()
        old_name = row.layer_filter.name
        if new_name.lower() in (layer_filters.filter_names(self.document)
                                - {old_name.lower()}):
            self.window.command_line.echo(
                tr("A filter named {name} already exists.", name=new_name))
            new_name = ""
        if not new_name or new_name == old_name:
            self.filters.blockSignals(True)
            item.setText(0, old_name)
            self.filters.blockSignals(False)
            return
        self._execute(layer_filters.RenameLayerFilterCommand(
            row.layer_filter.path, new_name))

    def selected_layers(self) -> list[str]:
        rows = sorted({index.row() for index in self.table.selectedIndexes()})
        return [self._row_layer(r) for r in rows if self._row_layer(r)]

    def group_layers(self, path, names, add: bool) -> None:
        """Put layers in a group, or take them out (one undo step)."""
        if path is None or not names:
            return
        self._execute(layer_filters.GroupLayersCommand(path, names, add))

    def _table_menu(self, pos) -> None:
        """Right-click on layers: put them in a group, or take them out of
        the group being shown."""
        if self.document is None:
            return
        names = self.selected_layers()
        if not names:
            return
        menu = QMenu(self)
        groups = [r for r in self._filter_rows
                  if r.layer_filter.kind == layer_filters.GROUP]
        if groups:
            add = menu.addMenu(tr("Add to group"))
            for r in groups:
                add.addAction("    " * r.depth + r.layer_filter.name,
                              lambda p=r.layer_filter.path: self.group_layers(p, names, True))
        menu.addAction(tr("New group with these layers"),
                       lambda: self._new_group_with(names))
        chosen = self._chosen_row()
        if chosen is not None and chosen.layer_filter.kind == layer_filters.GROUP:
            menu.addAction(tr("Remove from group"), lambda: self.group_layers(
                chosen.layer_filter.path, names, False))
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _new_group_with(self, names) -> None:
        command = layer_filters.NewGroupFilterCommand(
            (), layer_filters.unique_filter_name(self.document), names)
        self._execute(command)
        self._chosen_path = command.path
        self._filter_signature = None
        self.refresh()

    def _fill_row(self, row: int, info: layer_ops.LayerInfo) -> None:
        # Status: current / in use / empty (the manager's official trio).
        status = "✓" if info.is_current else ("▪" if info.in_use else "")
        cur = QTableWidgetItem(status)
        cur.setToolTip(tr("Current layer") if info.is_current
                       else (tr("Layer in use") if info.in_use
                             else tr("Empty layer")))
        cur.setTextAlignment(Qt.AlignCenter)
        cur.setFlags(Qt.ItemIsEnabled)
        self.table.setItem(row, 0, cur)

        name = QTableWidgetItem(info.name)
        if info.name == "0":
            name.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)  # 0 locked-name
        self.table.setItem(row, 1, name)

        for col, on in ((2, info.is_on), (3, not info.is_frozen), (4, not info.is_locked)):
            item = self._state_item(col, on)
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            self.table.setItem(row, col, item)

        swatch = QTableWidgetItem(str(info.color))
        swatch.setTextAlignment(Qt.AlignCenter)
        pm = QPixmap(12, 12)
        pm.fill(aci_qcolor(info.color))
        if not theme.is_dark():             # a white chip on a white list
            from PySide6.QtGui import QPainter

            p = QPainter(pm)
            p.setPen(theme.color("frame"))
            p.drawRect(0, 0, 11, 11)
            p.end()
        swatch.setIcon(QIcon(pm))
        swatch.setToolTip(tr("ACI color {n}", n=info.color))
        swatch.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        self.table.setItem(row, 5, swatch)

        lt = QTableWidgetItem(info.linetype)
        lt.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        self.table.setItem(row, 6, lt)

        lw = QTableWidgetItem(layer_ops.lineweight_label(info.lineweight))
        lw.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        self.table.setItem(row, 7, lw)

        plot = QTableWidgetItem()
        plot.setIcon(layer_state_icon("plot", info.plot))
        plot.setData(_STATE_ROLE, info.plot)
        plot.setToolTip(tr("Plot") if info.plot else tr("Do not plot"))
        plot.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        self.table.setItem(row, 8, plot)

        descr = QTableWidgetItem(info.description)
        self.table.setItem(row, 9, descr)

    @staticmethod
    def _state_item(col: int, active: bool) -> QTableWidgetItem:
        """On (col 2), thawed (3) or unlocked (4): a painted icon, the
        state itself kept as the item's data. They were emoji, empty boxes
        on a machine without a desktop's fonts (#100)."""
        item = QTableWidgetItem()
        if col == 2:
            item.setIcon(layer_state_icon("on", active))
            item.setToolTip(tr("On") if active else tr("Off"))
        elif col == 3:
            item.setIcon(layer_state_icon("thaw", active))
            item.setToolTip(tr("Thawed") if active else tr("Frozen"))
        else:
            item.setIcon(layer_state_icon("lock", not active))
            item.setToolTip(tr("Unlocked") if active else tr("Locked"))
        item.setData(_STATE_ROLE, active)
        return item

    def _row_layer(self, row: int) -> str:
        rows = getattr(self, "_rows", [])
        if 0 <= row < len(rows):
            return rows[row]
        item = self.table.item(row, 1)
        return item.text() if item else ""

    # -- edits ----------------------------------------------------------------
    def _execute(self, command, visibility=None, appearance=None) -> None:
        """Run a layer command and put the drawing back in agreement.

        Three kinds of change, three costs:

        * ``visibility`` (the bulb, freeze) -- zero the alpha of that
          layer's vertices on the GPU: instant, nothing is re-tessellated;
        * ``appearance`` (colour, linetype, lineweight) -- re-tessellate
          THAT LAYER's entities and swap them in: the cost is the layer;
        * anything else (a new layer, a rename, a delete) -- the rebuild.

        Each path answers False when it cannot be exact -- a layer that also
        lives inside a block, geometry the scene does not carry -- and then
        the rebuild runs after all.
        """
        self.window.history.execute(command)
        done = False
        if visibility is not None:
            done = self.window.apply_layer_visibility(*visibility)
        elif appearance is not None:
            done = self.window.apply_layer_appearance(appearance)
        if not done:
            self.window.regen_in_memory()
        self.refresh()
        self.changed.emit()

    def _new_layer(self) -> None:
        if self.document is None:
            self.window.new_document()
        name = layer_ops.unique_layer_name(self.document)
        # The new layer inherits the selected layer's properties (official).
        row = self.table.currentRow()
        base = next((i for i in layer_ops.layer_list(self.document)
                     if row >= 0 and i.name == self._row_layer(row)), None)
        if base is not None:
            self._execute(layer_ops.NewLayerCommand(
                name, color=base.color, linetype=base.linetype,
                lineweight=base.lineweight))
        else:
            self._execute(layer_ops.NewLayerCommand(name))
        # The new layer is the selected row, with its name open for typing
        # (AutoCAD's Layer Properties Manager does the same). Before, the
        # highlight stayed on whatever ROW INDEX was current, and after the
        # re-sort that row was another layer -- Defpoints, typically, which
        # does not plot: a tester read its crossed-out printer as his new
        # layer's and reported "capas nuevas nacen no imprimibles".
        self._select_and_edit(name)

    def _select_and_edit(self, name: str) -> None:
        rows = getattr(self, "_rows", [])
        if name not in rows:
            return
        row = rows.index(name)
        self.table.setCurrentCell(row, 1)
        item = self.table.item(row, 1)
        if item is not None:
            self.table.editItem(item)

    def _delete_layer(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            return
        name = self._row_layer(row)
        if name in ("0", "Defpoints"):
            self.window.command_line.echo(
                tr("Layer {name} cannot be deleted.", name=name))
            return
        if name == layer_ops.current_layer_name(self.document):
            self.window.command_line.echo(tr("Cannot delete the current layer."))
            return
        # Referenced layers cannot be deleted — anywhere: every layout and
        # every block definition (official rule).
        if name in layer_ops.layers_in_use(self.document):
            self.window.command_line.echo(tr("Layer {name} is in use.", name=name))
            return
        self._execute(layer_ops.DeleteLayerCommand(name))

    def _set_current_selected(self) -> None:
        row = self.table.currentRow()
        if row >= 0:
            self._make_current(self._row_layer(row))

    def _make_current(self, name: str) -> None:
        layer_ops.set_current_layer(self.document, name)
        self.refresh()
        self.changed.emit()

    def _on_double_click(self, row: int, col: int) -> None:
        if col != 1:
            self._make_current(self._row_layer(row))

    def _on_cell_clicked(self, row: int, col: int) -> None:
        if self._loading or self.document is None:
            return
        name = self._row_layer(row)
        if col in (2, 3, 4):
            prop = {2: "on", 3: "frozen", 4: "locked"}[col]
            active = bool(self.table.item(row, col).data(_STATE_ROLE))
            # toggling: on->off, thawed->frozen, unlocked->locked
            if prop == "on":
                self._execute(
                    layer_ops.LayerPropertyCommand(name, "on", not active),
                    visibility=(name, not active))
            elif prop == "frozen":
                self._execute(
                    layer_ops.LayerPropertyCommand(name, "frozen", active),
                    visibility=(name, active))
            else:
                self._execute(layer_ops.LayerPropertyCommand(name, "locked", active))
        elif col == 5:
            # AutoCAD's Select Color, the 255-colour index palette -- a
            # layer's colour IS an ACI, and picking from a generic RGB
            # wheel could only guess the nearest one. ByLayer/ByBlock are
            # not offered: a layer cannot take its colour from itself.
            from views.color_dialog import SelectColorDialog

            info = next((i for i in layer_ops.layer_list(self.document)
                         if i.name == name), None)
            dialog = SelectColorDialog(self, current=info.color if info else 7,
                                       include_bylayer=False)
            if dialog.exec() and info is not None:
                aci = dialog.result_aci()
                if aci != info.color:
                    self._execute(layer_ops.LayerPropertyCommand(
                        name, "color", aci), appearance=name)
        elif col == 6:
            self._pick_linetype(name)
        elif col == 7:
            self._pick_lineweight(name)
        elif col == 8:
            info = next((i for i in layer_ops.layer_list(self.document)
                         if i.name == name), None)
            if info is not None:
                self._execute(layer_ops.LayerPropertyCommand(
                    name, "plot", not info.plot))

    def _pick_linetype(self, name: str) -> None:
        """AutoCAD's Select Linetype: the loaded ones with their samples,
        and a Load button for the rest of the library."""
        from views.linetype_dialog import SelectLinetypeDialog

        info = next((i for i in layer_ops.layer_list(self.document)
                     if i.name == name), None)
        dialog = SelectLinetypeDialog(
            self, self.document, current=info.linetype if info else None,
            history=getattr(self.window, "history", None))
        if not dialog.exec():
            return
        chosen = dialog.result_name()
        if chosen and (info is None or chosen != info.linetype):
            self._execute(
                layer_ops.LayerPropertyCommand(name, "linetype", chosen),
                appearance=name)

    def _pick_lineweight(self, name: str) -> None:
        from PySide6.QtGui import QCursor
        from PySide6.QtWidgets import QMenu

        menu = QMenu(self)
        for lw in layer_ops.LINEWEIGHTS:
            menu.addAction(layer_ops.lineweight_label(lw), lambda lw=lw: self._execute(
                layer_ops.LayerPropertyCommand(name, "lineweight", lw),
                appearance=name))
        menu.exec(QCursor.pos())

    def _on_cell_changed(self, row: int, col: int) -> None:
        if self._loading or self.document is None:
            return
        name = self._row_layer(row)
        if not name:
            return
        if col == 9:                      # Description (free text, undoable)
            text = self.table.item(row, 9).text()
            self._execute(layer_ops.LayerPropertyCommand(
                name, "description", text))
            return
        if col != 1:
            return
        new_name = self.table.item(row, 1).text().strip()
        names = [i.name for i in layer_ops.layer_list(self.document)]
        if not new_name or new_name == name:
            self.refresh()
            return
        if new_name in names:
            self.window.command_line.echo(
                tr("Layer {name} already exists.", name=new_name))
            self.refresh()
            return
        self._execute(layer_ops.RenameLayerCommand(name, new_name))
