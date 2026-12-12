"""Menu-button factory contract under the production stylesheet.

Structural assertions only (offscreen pixel diffs locate the indicator; they
are not a visual acceptance — ``scripts/probe_ui_chrome.py menu-buttons`` is,
on Cocoa). Plan: docs/analyzer/plans/
2026-12-12-ui-chrome-native-subcontrol-and-hover-placement-plan.md Task 1.
"""
from __future__ import annotations

import os

import pytest
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import QApplication, QMenu, QToolButton, QWidget

from mf4_analyzer.ui_kit import load_stylesheet
from mf4_analyzer.ui_kit.menu_button import (
    MENU_CARET_PROPERTY,
    attach_menu,
    make_menu_button,
)


@pytest.fixture(scope="session")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


@pytest.fixture
def production_stylesheet(qapp):
    previous = qapp.styleSheet()
    load_stylesheet(qapp)
    try:
        yield qapp
    finally:
        qapp.setStyleSheet(previous)


def _diff_bbox(a, b):
    assert a.size() == b.size()
    xs, ys = [], []
    for y in range(a.height()):
        for x in range(a.width()):
            ca, cb = QColor(a.pixel(x, y)), QColor(b.pixel(x, y))
            if max(abs(ca.red() - cb.red()), abs(ca.green() - cb.green()),
                   abs(ca.blue() - cb.blue())) > 24:
                xs.append(x)
                ys.append(y)
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def _indicator_bbox(button: QToolButton):
    """Pixels the menu indicator adds, in logical px (None when it adds none)."""
    button.show()
    QApplication.processEvents()
    dpr = button.devicePixelRatioF()
    with_menu = button.grab().toImage()
    menu, mode = button.menu(), button.popupMode()
    button.setMenu(None)
    button.setPopupMode(QToolButton.DelayedPopup)
    without_menu = button.grab().toImage()
    button.setMenu(menu)
    button.setPopupMode(mode)
    box = _diff_bbox(with_menu, without_menu)
    return None if box is None else tuple(v / dpr for v in box)


def _sized(button: QToolButton, width=96, height=32) -> QToolButton:
    button.setFixedSize(width, height)
    return button


def test_bare_menu_button_paints_no_indicator(production_stylesheet, qtbot):
    """The baseline QSS hides the indicator even for a button that bypasses
    the factory — the 2026-12-12 stray bottom-right "V"."""
    button = _sized(QToolButton())
    qtbot.addWidget(button)
    button.setText("导出")
    button.setPopupMode(QToolButton.InstantPopup)
    menu = QMenu(button)
    menu.addAction("x")
    button.setMenu(menu)
    assert _indicator_bbox(button) is None


def test_caret_false_paints_no_indicator(production_stylesheet, qtbot):
    menu = QMenu()
    menu.addAction("x")
    button = _sized(make_menu_button(None, "≡", menu, caret=False), 34, 34)
    qtbot.addWidget(button)
    assert button.property(MENU_CARET_PROPERTY) == "none"
    assert button.popupMode() == QToolButton.InstantPopup
    assert button.menu() is menu
    assert _indicator_bbox(button) is None


def test_caret_true_paints_a_right_aligned_vertically_centred_caret(
    production_stylesheet, qtbot,
):
    menu = QMenu()
    menu.addAction("x")
    button = _sized(make_menu_button(None, "导出", menu, caret=True))
    qtbot.addWidget(button)
    assert button.property(MENU_CARET_PROPERTY) == "true"
    box = _indicator_bbox(button)
    assert box is not None
    x0, y0, x1, y1 = box
    assert x0 >= button.width() - 26, box
    assert x1 < button.width() - 2, box
    assert abs((y0 + y1) / 2 - button.height() / 2) <= 3, box
    assert y1 - y0 <= 12, box


def test_caret_button_reserves_room_so_text_and_caret_do_not_overlap(
    production_stylesheet, qtbot,
):
    host = QWidget()
    qtbot.addWidget(host)
    plain = QToolButton(host)
    plain.setText("导出 PNG")
    caret = make_menu_button(host, "导出 PNG", QMenu(host), caret=True)
    host.show()
    QApplication.processEvents()
    assert caret.sizeHint().width() >= plain.sizeHint().width() + 12


def test_typed_caret_glyph_is_refused(production_stylesheet, qtbot):
    button = QToolButton()
    qtbot.addWidget(button)
    button.setText("导出 ▾")
    with pytest.raises(ValueError):
        attach_menu(button, QMenu(button), caret=True)


def test_attach_menu_later_keeps_the_configured_caret(production_stylesheet, qtbot):
    button = _sized(QToolButton(), 26, 26)
    qtbot.addWidget(button)
    button.setText("⋯")
    attach_menu(button, None, caret=False)
    assert button.menu() is None
    menu = QMenu(button)
    menu.addAction("x")
    attach_menu(button, menu, caret=False)
    assert button.menu() is menu
    assert _indicator_bbox(button) is None


def test_menu_gets_the_rounded_popup_shell_unless_opted_out(production_stylesheet, qtbot):
    from mf4_analyzer.ui_kit.popup_shell import POPUP_SHELL_FLAGS

    shelled = QMenu()
    button = make_menu_button(None, "显示", shelled)
    qtbot.addWidget(button)
    assert (shelled.windowFlags() & POPUP_SHELL_FLAGS) == POPUP_SHELL_FLAGS
    own = QMenu()
    other = make_menu_button(None, "样式", own, caret=False, chrome=False)
    qtbot.addWidget(other)
    assert (own.windowFlags() & POPUP_SHELL_FLAGS) != POPUP_SHELL_FLAGS


def test_caret_room_outranks_object_specific_padding(production_stylesheet, qtbot):
    """``QToolButton#x {padding: 0 5px}`` outranks the property selector; the
    caret must still get its room (the 「1 个文件夹」 overlap of 2026-12-12)."""
    host = QWidget()
    qtbot.addWidget(host)
    host.setStyleSheet("QToolButton#tightMenuButton { padding: 0px 5px; }")
    plain = QToolButton(host)
    plain.setObjectName("tightMenuButton")
    plain.setText("1 个文件夹")
    caret = make_menu_button(host, "1 个文件夹", QMenu(host), object_name="tightMenuButton")
    host.show()
    QApplication.processEvents()
    assert caret.sizeHint().width() >= plain.sizeHint().width() + 12


def test_foreign_widget_stylesheet_is_refused_not_overwritten(production_stylesheet, qtbot):
    button = QToolButton()
    qtbot.addWidget(button)
    button.setText("导出")
    button.setStyleSheet("QToolButton { color: red; }")
    with pytest.raises(ValueError):
        attach_menu(button, QMenu(button), caret=True)
    assert button.styleSheet() == "QToolButton { color: red; }"
