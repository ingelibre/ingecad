# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""OPTIONS laid out as IngeTrazo's preferences: categories on the left,
folding sections, a search over all of it, and every change applied as it
is made."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from core import i18n
from render import backend
from views import apertures, icons, theme
from views import options_dialog as options


@pytest.fixture
def dialog(qapp):
    from views.main_window import MainWindow

    settings = QSettings()
    before = {key: settings.value(key) for key in settings.allKeys()}
    language = i18n.current_language()
    win = MainWindow()
    win.new_document("mm")
    win.show()
    dlg = options.OptionsDialog(win)
    dlg.show()
    qapp.processEvents()
    yield dlg
    dlg._viewres_timer.stop()
    dlg.hide()
    win._set_language(language)
    win.document.dirty = False
    win.close()
    settings.clear()
    for key, value in before.items():
        settings.setValue(key, value)
    theme.choose(theme.choice())
    theme.choose_accent(theme.accent())


def test_a_change_applies_without_any_button(dialog):
    win = dialog.window
    grid = win.viewport.grid_on
    dialog.nav.setCurrentRow(dialog.page_names().index("Display"))
    QTest.mouseClick(dialog.show_grid, Qt.LeftButton, pos=QPoint(8, 8))
    assert win.viewport.grid_on is not grid
    dialog.pickbox.setValue(17)
    assert apertures.pickbox() == 17
    dialog.toolbar_icons.setCurrentIndex(dialog.toolbar_icons.findData(48))
    assert win.iconSize().width() == icons.toolbar_icon_size() == 48
    end = dialog.osnap_panel._boxes["endpoint"] \
        if "endpoint" in dialog.osnap_panel._boxes \
        else next(iter(dialog.osnap_panel._boxes.values()))
    end.setChecked(not end.isChecked())
    assert win.tools.osnap_modes == dialog.osnap_panel.modes()


def test_text_being_typed_and_a_settling_number_are_kept_at_close(dialog):
    from core import templates
    from views.startup_dialog import SETTING_TEMPLATE_FILE

    regens = []
    dialog.window.refresh_curve_tolerance = lambda: regens.append(1)
    dialog.template.setCurrentIndex(
        dialog.template.findData(templates.FILE_TEMPLATE))
    dialog.nav.setCurrentRow(dialog.page_names().index("Files"))
    dialog.template_file.setFocus()
    QTest.keyClicks(dialog.template_file, "a.dwg")
    for n in (2000, 3000, 4000):
        dialog.viewres.setValue(n)
    assert not regens                       # not a regen per click
    QTest.keyClick(dialog, Qt.Key_Escape)   # Esc closes, and loses nothing
    assert not dialog.isVisible()
    assert QSettings().value(SETTING_TEMPLATE_FILE) == "a.dwg"
    assert backend.viewres() == 4000 and regens == [1]


def test_the_search_goes_over_every_page(dialog):
    dialog.search.setText("vsync-nothing")
    assert dialog.matching_pages() == [] and dialog.no_match.isVisible()
    dialog.search.setText("PICKBOX")
    assert dialog.matching_pages() == ["Selection"]
    assert dialog.nav.currentItem().text() == "Selection"
    assert dialog.pickbox.isVisible()
    assert not dialog.gripobjlimit.isVisible()
    dialog.search.setText("epsg")                       # a plugin's page
    assert dialog.matching_pages() == ["Terrain"]
    dialog.search.clear()
    assert dialog.matching_pages() == dialog.page_names()
    dialog.nav.setCurrentRow(dialog.page_names().index("Selection"))
    assert dialog.gripobjlimit.isVisible()


def test_a_fold_is_remembered_and_a_search_does_not_touch_it(dialog):
    _cat, section, _form = next(
        f for f in dialog._forms if f[1].title() == "Crosshair")
    dialog.nav.setCurrentRow(dialog.page_names().index("Display"))
    section.header.click()
    assert not dialog.cursorsize.isVisible()
    dialog.search.setText("crosshair")
    assert dialog.cursorsize.isVisible()
    dialog.search.clear()
    assert not dialog.cursorsize.isVisible()
    again = options.OptionsDialog(dialog.window)
    section = next(f[1] for f in again._forms if f[1].title() == "Crosshair")
    assert not section.header.isChecked()
    again.deleteLater()


def test_the_language_reaches_the_open_window(dialog, qapp):
    dialog.language.setCurrentIndex(dialog.language.findData("es"))
    qapp.processEvents()
    assert dialog.windowTitle() == "Opciones"
    assert dialog.page_names()[0] == "Interfaz"
    assert dialog.language.currentData() == "es"
    dialog.search.setText("LINEAS DE LOS EJES")          # no accents needed
    assert dialog.matching_pages() == ["Pantalla"]
    dialog.show_axes.setChecked(not dialog.show_axes.isChecked())
    assert dialog.window.viewport.axes_on == dialog.show_axes.isChecked()


def test_what_waits_for_a_restart_says_so(dialog):
    dialog.nav.setCurrentRow(dialog.page_names().index("Display"))
    assert not dialog.restart_note.isVisible()
    was = dialog.vsync.isChecked()
    dialog.vsync.setChecked(not was)
    assert dialog.restart_note.isVisible()
    dialog.vsync.setChecked(was)
    assert not dialog.restart_note.isVisible()


def test_restore_defaults(dialog):
    win = dialog.window
    dialog.theme.setCurrentIndex(dialog.theme.findData(theme.LIGHT))
    dialog.accent.setCurrentIndex(dialog.accent.findData("orange"))
    dialog.pickbox.setValue(30)
    dialog.show_lwt.setChecked(False)
    assert not theme.is_dark() and theme.accent() == "orange"
    dialog.restore_defaults()
    assert theme.is_dark() and theme.accent() == theme.GREEN
    assert apertures.pickbox() == apertures.PICKBOX_DEFAULT
    assert win.viewport.lwt_on is True


def test_the_wheel_scrolls_the_page_and_changes_no_field(dialog, qapp):
    dialog.nav.setCurrentRow(dialog.page_names().index("Display"))
    dialog.search.setFocus()
    field = dialog.cursorsize
    before = field.value()

    def notch():
        at = QPointF(field.rect().center())
        qapp.sendEvent(field, QWheelEvent(
            at, QPointF(field.mapToGlobal(at.toPoint())), QPoint(),
            QPoint(0, -120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase,
            False))

    notch()
    assert field.value() == before
    field.setFocus()
    if QApplication.focusWidget() is field:     # needs an active window
        notch()
        assert field.value() != before


def test_it_can_be_made_smaller_than_its_pages(dialog):
    dialog.resize(560, 360)
    assert dialog.width() <= 640 and dialog.height() == 360
