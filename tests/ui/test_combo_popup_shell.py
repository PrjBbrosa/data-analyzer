"""Every QComboBox dropdown must get the rounded-popup translucent shell.

Regression guard for the "矩形框叠在圆角框后面" bug: the QSS rounds the
inner list, but without WA_TranslucentBackground + frameless / no-shadow
flags on the popup *window*, the square container + native rectangular
shadow leak behind the rounded corners. The shell is applied centrally by
an application event filter (install_combo_popup_shell), so this asserts
the central mechanism covers plain QComboBox AND SearchableComboBox
without any per-call-site opt-in.
"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QComboBox

from mf4_analyzer.ui_kit.combo_popup_shell import (
    install_combo_popup_shell,
    prepare_combo_popup,
    _apply_shell,
)
from mf4_analyzer.ui_kit.popup_shell import apply_popup_shell
from mf4_analyzer.ui_kit.widgets.searchable_combo import SearchableComboBox
from tests.ui_kit._qss_parse import load_rendered_light_qss, load_style_qss


def _assert_shell(window):
    assert window.testAttribute(Qt.WA_TranslucentBackground), (
        "combo popup window needs WA_TranslucentBackground, else the "
        "square container fill shows behind the rounded list"
    )
    flags = window.windowFlags()
    assert bool(flags & Qt.NoDropShadowWindowHint), (
        "combo popup window needs NoDropShadowWindowHint to drop the "
        "native rectangular shadow"
    )
    assert bool(flags & Qt.FramelessWindowHint), (
        "combo popup window needs FramelessWindowHint so the platform "
        "frame does not draw a square edge"
    )
    ss = window.styleSheet().lower()
    assert "border" in ss and "none" in ss, (
        "combo popup container needs border:none, else QComboBoxPrivateContainer "
        "paints a square frame line outside the rounded list"
    )


def test_plain_combo_popup_gets_shell_on_show(qapp):
    install_combo_popup_shell(qapp)
    combo = QComboBox()
    combo.addItems(["d/dt", "∫dt", "× 系数"])
    combo.show()
    qapp.processEvents()
    try:
        _assert_shell(combo.view().window())
    finally:
        combo.deleteLater()


def test_searchable_combo_popup_gets_shell_on_show(qapp):
    install_combo_popup_shell(qapp)
    combo = SearchableComboBox()
    combo.addItems(["Speed", "Torque"])
    combo.show()
    qapp.processEvents()
    try:
        _assert_shell(combo.view().window())
    finally:
        combo.deleteLater()


def test_prepare_combo_popup_sets_first_frame_view_chrome(qapp):
    combo = QComboBox()
    combo.addItems(["first", "second"])

    prepare_combo_popup(combo)
    view = combo.view()
    viewport = view.viewport()

    _assert_shell(view.window())
    assert view.frameShape() == view.NoFrame
    assert "border: 1px solid #cbd5e1;" in view.styleSheet()
    assert "border-radius: 6px;" in view.styleSheet().split("}", 1)[0]
    assert "background-color: #ffffff" in viewport.styleSheet()
    assert viewport.palette().color(viewport.backgroundRole()).name().lower() == "#ffffff"
    combo.deleteLater()


def test_combo_popup_global_qss_draws_inner_rounded_border():
    qss = load_rendered_light_qss()
    selector = "QComboBox QAbstractItemView {"
    start = qss.index(selector)
    block = qss[start:qss.index("}", start)]

    assert "border: 1px solid #cbd5e1;" in block
    assert "border-radius: 6px;" in block


def test_prepare_combo_popup_honors_fixed_popup_width_property(qapp):
    combo = QComboBox()
    combo.setProperty("popupWidth", 260)
    combo.addItems(["short", "a much longer option"])

    prepare_combo_popup(combo)

    assert combo.view().minimumWidth() == 260
    assert combo.view().maximumWidth() == 260
    combo.deleteLater()


def test_install_is_idempotent(qapp):
    first = install_combo_popup_shell(qapp)
    second = install_combo_popup_shell(qapp)
    assert first is second, "install_combo_popup_shell must not stack filters"


def test_apply_shell_is_idempotent(qapp):
    combo = QComboBox()
    window = combo.view().window()
    assert _apply_shell(window) is True
    assert _apply_shell(window) is False, "second apply should be a no-op"
    _assert_shell(window)
    combo.deleteLater()


def test_shared_popup_shell_preserves_window_type_and_existing_hints(qapp):
    """The shared shell must add chrome flags without replacing popup identity."""
    combo = QComboBox()
    window = combo.view().window()
    window.setWindowFlags(Qt.Popup | Qt.WindowStaysOnTopHint)

    assert apply_popup_shell(window) is True
    assert apply_popup_shell(window) is False

    flags = window.windowFlags()
    assert bool(flags & Qt.Popup)
    assert bool(flags & Qt.WindowStaysOnTopHint)
    assert bool(flags & Qt.FramelessWindowHint)
    assert bool(flags & Qt.NoDropShadowWindowHint)
    assert window.testAttribute(Qt.WA_TranslucentBackground)
    combo.deleteLater()


def test_searchable_combo_completer_popup_gets_shared_shell(qapp):
    """The completer is its own popup surface, independent of combo dropdowns."""
    combo = SearchableComboBox()
    combo.addItems(["Speed", "Torque"])
    popup = combo.completer().popup().window()

    flags = popup.windowFlags()
    assert popup.testAttribute(Qt.WA_TranslucentBackground)
    assert bool(flags & Qt.FramelessWindowHint)
    assert bool(flags & Qt.NoDropShadowWindowHint)
    combo.deleteLater()


def test_dropdown_placement_is_independent_of_current_row(qapp, qtbot):
    from PyQt5.QtCore import QPoint
    from PyQt5.QtWidgets import QWidget
    from mf4_analyzer.ui_kit import load_stylesheet

    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    host = QWidget()
    qtbot.addWidget(host)
    screen = qapp.primaryScreen().availableGeometry()
    host.setGeometry(screen.center().x() - 160, screen.top() + 40, 320, 160)
    combo = QComboBox(host)
    combo.setGeometry(20, 10, 240, 32)
    combo.addItems(["first", "second", "third"])
    host.show()
    qtbot.waitExposed(host)
    for index in (0, 2):
        combo.setCurrentIndex(index)
        combo.showPopup()
        try:
            qtbot.waitUntil(combo.view().window().isVisible)
            popup = combo.view().window().frameGeometry()
            # The Fusion list and field share one pixel of border.
            assert popup.top() >= combo.mapToGlobal(QPoint(0, combo.height() - 1)).y()
            assert popup.bottom() <= screen.bottom()
        finally:
            combo.hidePopup()

    host.move(host.x(), screen.bottom() - host.frameGeometry().height() - 8)
    combo.move(20, host.height() - combo.height() - 5)
    qapp.processEvents()
    combo.showPopup()
    try:
        qtbot.waitUntil(combo.view().window().isVisible)
        assert combo.view().window().frameGeometry().bottom() <= combo.mapToGlobal(QPoint()).y()
    finally:
        combo.hidePopup()
