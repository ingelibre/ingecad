# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""LAYWALK: the LayerWalk dialog (acad_acr p. 1029).

A list of every layer; the drawing shows the selected ones and no others.
The window stays open while the user looks around the drawing, so it is not
modal to Qt: zoom and pan reach the canvas, and everything else is held back
(:meth:`eventFilter`), because an edit made meanwhile would be made on
borrowed layer states.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox,
                               QDialog, QHBoxLayout, QLineEdit, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox,
                               QPushButton, QVBoxLayout, QWidget)

from core.i18n import tr
from core.layers import match_layers
from core.layerwalk import LayerWalk

_MOUSE = {QEvent.MouseButtonPress, QEvent.MouseButtonRelease,
          QEvent.MouseButtonDblClick, QEvent.MouseMove}
_INPUT = _MOUSE | {QEvent.Wheel, QEvent.KeyPress, QEvent.KeyRelease,
                   QEvent.ShortcutOverride, QEvent.Shortcut,
                   QEvent.ContextMenu, QEvent.DragEnter, QEvent.Drop,
                   QEvent.TabletPress, QEvent.TouchBegin}


class LayerWalkDialog(QDialog):
    def __init__(self, window) -> None:
        super().__init__(window)
        self.window_ = window
        self.walk = LayerWalk(window.document)
        self.held: set[str] = set()
        self.own_edit = False       # the purge is ours: it does not end us
        self._done = False
        self._picking = False

        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.filter_on = QCheckBox(tr("Filter"), self)
        self.filter_on.setEnabled(False)
        self.filter_on.toggled.connect(self._apply_filter)
        self.pattern = QLineEdit(self)
        self.pattern.setPlaceholderText("*")
        self.pattern.setToolTip(tr("Type a name with * or ? and press Enter."))
        self.pattern.returnPressed.connect(self._pattern_entered)
        row.addWidget(self.filter_on)
        row.addWidget(self.pattern, 1)
        layout.addLayout(row)

        self.list = QListWidget(self)
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list.setUniformItemSizes(True)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._context_menu)
        self.list.itemDoubleClicked.connect(self._double_clicked)
        layout.addWidget(self.list, 1)

        row = QHBoxLayout()
        self.pick_button = QPushButton(tr("Select Objects"), self)
        self.pick_button.setCheckable(True)
        self.pick_button.setToolTip(
            tr("Click an object in the drawing to show only its layer. "
               "With Ctrl, its layer is added."))
        self.pick_button.toggled.connect(self._set_picking)
        self.purge_button = QPushButton(tr("Purge"), self)
        self.purge_button.setToolTip(
            tr("Removes the selected layers that nothing uses."))
        self.purge_button.clicked.connect(self.purge_selected)
        row.addWidget(self.pick_button)
        row.addWidget(self.purge_button)
        layout.addLayout(row)

        row = QHBoxLayout()
        self.restore_box = QCheckBox(tr("Restore on exit"), self)
        self.restore_box.setChecked(True)
        self.close_button = QPushButton(tr("Close"), self)
        self.close_button.clicked.connect(self.reject)
        row.addWidget(self.restore_box, 1)
        row.addWidget(self.close_button)
        layout.addLayout(row)
        for button in (self.pick_button, self.purge_button, self.close_button):
            button.setAutoDefault(False)     # Enter belongs to the filter

        self._later = QTimer(self)           # a drag selects row after row
        self._later.setSingleShot(True)
        self._later.setInterval(0)
        self._later.timeout.connect(self._show_selected)
        self._fill(self.walk.visible())
        self.list.itemSelectionChanged.connect(self._later.start)
        self.resize(300, 460)
        QApplication.instance().installEventFilter(self)

    # -- the list ------------------------------------------------------------
    def _fill(self, selected) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for name in self.walk.names():
            item = QListWidgetItem()
            item.setData(Qt.UserRole, name)
            self.list.addItem(item)
            item.setSelected(name in selected)
            self._label(item)
        self.list.blockSignals(False)
        self.setWindowTitle(tr("LayerWalk - Number of layers: {n}",
                               n=self.list.count()))

    def _label(self, item) -> None:
        name = item.data(Qt.UserRole)
        item.setText(("* " if name in self.held else "   ") + name)

    def _items(self) -> list:
        return [self.list.item(i) for i in range(self.list.count())]

    def selected_names(self) -> list[str]:
        return [i.data(Qt.UserRole) for i in self._items()
                if i.isSelected() and not i.isHidden()]

    def select(self, names) -> None:
        """Select exactly these layers in the list, and show them."""
        wanted = set(names)
        self.list.blockSignals(True)
        for item in self._items():
            item.setSelected(item.data(Qt.UserRole) in wanted)
        self.list.blockSignals(False)
        self.list.viewport().update()
        self._show_selected()

    def _show_selected(self) -> None:
        if self._done:
            return
        self._later.stop()
        self.window_.show_layer_walk(
            self.walk.show(self.held.union(self.selected_names())))

    def _hold(self, names, on: bool) -> None:
        self.held = self.held | set(names) if on else self.held - set(names)
        for item in self._items():
            self._label(item)
        self._show_selected()

    def _double_clicked(self, item) -> None:
        name = item.data(Qt.UserRole)
        self._hold([name], name not in self.held)

    # -- the filter ----------------------------------------------------------
    def _pattern_entered(self) -> None:
        self.filter_on.setEnabled(bool(self.pattern.text().strip()))
        if not self.filter_on.isEnabled():
            self.filter_on.setChecked(False)
        elif self.filter_on.isChecked():
            self._apply_filter(True)
        else:
            self.filter_on.setChecked(True)

    def _apply_filter(self, on: bool) -> None:
        """On: only the layers that match are listed, all of them selected."""
        spec = self.pattern.text().strip()
        matching = (set(match_layers(self.walk.document, spec))
                    if on and spec else None)
        for item in self._items():
            item.setHidden(matching is not None
                           and item.data(Qt.UserRole) not in matching)
        if matching is not None:
            self.select(matching)

    # -- the shortcut menu ---------------------------------------------------
    def _context_menu(self, pos) -> None:
        self._menu().exec(self.list.viewport().mapToGlobal(pos))

    def _menu(self) -> QMenu:
        menu = QMenu(self)
        listed = [i.data(Qt.UserRole) for i in self._items() if not i.isHidden()]
        chosen = self.selected_names()

        def add(label, slot, enabled=True):
            menu.addAction(label, slot).setEnabled(bool(enabled))

        add(tr("Hold Selection"), lambda: self._hold(chosen, True), chosen)
        add(tr("Release Selection"), lambda: self._hold(chosen, False), chosen)
        add(tr("Release All"), lambda: self._hold(self.held, False), self.held)
        menu.addSeparator()
        add(tr("Select All"), lambda: self.select(listed))
        add(tr("Clear All"), lambda: self.select(()))
        add(tr("Invert Selection"),
            lambda: self.select(set(listed) - set(chosen)))
        add(tr("Select Unreferenced"),
            lambda: self.select(self.walk.unreferenced()))
        menu.addSeparator()
        add(tr("Inspect..."), self._inspect)
        add(tr("Copy as Filter"), lambda: self.pattern.setText(chosen[0]),
            len(chosen) == 1)
        return menu

    def inspect_text(self) -> str:
        chosen = self.selected_names()
        return "\n".join((
            tr("Number of layers: {n}", n=self.list.count()),
            tr("Layers selected: {n}", n=len(chosen)),
            tr("Objects on the selected layers: {n}",
               n=self.walk.object_count(chosen))))

    def _inspect(self) -> None:
        QMessageBox.information(self, tr("Inspect"), self.inspect_text())

    def purge_selected(self) -> None:
        unused = set(self.walk.unreferenced())
        names = [n for n in self.selected_names() if n in unused]
        if not names:
            self.window_.command_line.echo(
                tr("None of the selected layers can be purged: they are in use."))
            return
        self.walk.forget(names)
        self.held -= set(names)
        self.own_edit = True
        try:
            self.window_.apply_purge({"layers": names})
        finally:
            self.own_edit = False
        filtered = self.filter_on.isChecked()
        self._fill(self.walk.visible())
        self._apply_filter(filtered)

    # -- picking a layer by one of its objects ---------------------------------
    def _set_picking(self, on: bool) -> None:
        self._picking = on
        self.window_.viewport.setFocus() if on else self.list.setFocus()

    def _pick(self, event) -> None:
        window = self.window_
        pos = event.position()
        point = window.viewport.view.screen_to_world(pos.x(), pos.y())
        window.tools.reset_pick_cycle()
        entity = window.tools.pick_entity(point)
        window.tools.reset_pick_cycle()
        if entity is None:
            return
        names = {entity.dxf.get("layer", "0")}
        if event.modifiers() & Qt.ControlModifier:
            names |= set(self.selected_names())
        self.pick_button.setChecked(False)
        self.select(names)

    # -- the rest of the program waits -----------------------------------------
    def _is_ours(self, obj) -> bool:
        while obj is not None:
            if obj is self:
                return True
            obj = obj.parent()
        return False

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 - Qt override
        kind = event.type()
        if self._done or kind not in _INPUT:
            return False
        if not isinstance(obj, QWidget) and kind != QEvent.Shortcut:
            return False                     # the window's copy; ours comes next
        if self._is_ours(obj):
            return False
        if obj is self.window_.viewport:
            if kind == QEvent.Wheel:
                return False
            if kind in _MOUSE:
                if Qt.MiddleButton in (event.button(), ) or (
                        event.buttons() & Qt.MiddleButton):
                    return False             # wheel button: pan, zoom extents
                if kind == QEvent.MouseMove and not event.buttons():
                    return False             # the crosshair goes on following
                if (kind == QEvent.MouseButtonPress and self._picking
                        and event.button() == Qt.LeftButton):
                    self._pick(event)
                return True
        if kind == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            if self._picking:
                self.pick_button.setChecked(False)
            else:
                self.reject()
        if kind == QEvent.ShortcutOverride:
            event.accept()                   # a key, then, not a shortcut
        return True

    # -- leaving -------------------------------------------------------------
    def finish(self, restore: bool) -> None:
        """End the walk once: put the layers back, or keep them so."""
        if self._done:
            return
        self._done = True
        self._later.stop()
        QApplication.instance().removeEventFilter(self)
        command = None if restore else self.walk.keep_command()
        changes = self.walk.restore()
        self.window_.end_layer_walk(changes, command)

    def done(self, result: int) -> None:
        self.finish(self.restore_box.isChecked())
        super().done(result)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        self.finish(self.restore_box.isChecked())
        super().closeEvent(event)
