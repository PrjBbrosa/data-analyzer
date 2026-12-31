"""Cursor shadows are screen-only siblings, never capture inputs."""
from hashlib import sha256

import pytest
from PyQt5 import sip
from PyQt5.QtCore import QEvent, Qt
from PyQt5.QtGui import QImage
from PyQt5.QtWidgets import QWidget

from mf4_analyzer.ui.chart_stack.cursor_pill import CursorPill
from mf4_analyzer.ui.chart_stack.pill_shadow import PillShadow, _shadow_image
from mf4_analyzer.ui_kit import load_stylesheet, theme_runtime
from mf4_analyzer.ui_kit.themes.active import SURFACE_COLORS, theme_id
from tests.ui.test_pinned_cursor_capture import _pin
from tests.ui.test_pinned_cursor_panels import _make_stack, _prepare_time_split, _show_single_at


@pytest.fixture(autouse=True)
def light_theme(qapp, monkeypatch):
    original = theme_id()
    previous = qapp.styleSheet()
    load_stylesheet(qapp)
    monkeypatch.setattr(theme_runtime.theme_choice, "write_theme_preference", lambda name: True)
    monkeypatch.setattr(theme_runtime.windows_shortcuts, "request_sync", lambda name: None)
    theme_runtime.switch_theme(qapp, "precision_light")
    yield
    theme_runtime.switch_theme(qapp, original)
    qapp.setStyleSheet(previous)


@pytest.fixture
def host(qtbot):
    root = QWidget()
    qtbot.addWidget(root)
    root.resize(700, 460)
    root.show()
    return root


def _card(host, *, pinned=False):
    pill = CursorPill(host)
    if pinned:
        pill.set_pin_role("pinned")
    pill.set_primary("t=2.5042s")
    pill.move(100, 80)
    pill.show()
    return pill


def _assert_shadow(pill):
    shadow = pill._shadow
    assert isinstance(shadow, PillShadow)
    assert shadow.parentWidget() is pill.parentWidget()
    assert shadow.isVisible() and pill.isVisible()
    assert shadow.geometry() == pill.geometry().adjusted(-26, -21, 26, 31)
    siblings = [w for w in pill.parentWidget().children() if isinstance(w, QWidget)]
    assert siblings.index(shadow) + 1 == siblings.index(pill)
    return shadow


def test_shadow_follows_immediately_and_ignores_input(host):
    pill = _card(host)
    shadow = _assert_shadow(pill)
    assert shadow.testAttribute(Qt.WA_TransparentForMouseEvents)
    assert shadow.focusPolicy() == Qt.NoFocus
    assert not shadow.graphicsEffect() and not pill.graphicsEffect()
    pill.move(201, 170)
    _assert_shadow(pill)
    pill.resize(330, 98)
    _assert_shadow(pill)
    pill.hide()
    assert not shadow.isVisible()
    pill.move(90, 120)
    pill.show()
    _assert_shadow(pill)


def test_overlapping_pins_keep_their_own_shadows_below_them(host):
    first = _card(host, pinned=True)
    second = _card(host, pinned=True)
    second.move(first.x() + 12, first.y() + 8)
    for upper in (first, second, first):
        upper.raise_()
        _assert_shadow(first)
        _assert_shadow(second)
        hit = host.childAt(upper.geometry().center())
        assert hit is upper or upper.isAncestorOf(hit)
    first.stackUnder(second)
    _assert_shadow(first)
    _assert_shadow(second)


def test_reparent_and_destroy_leave_no_visible_sibling(host, qapp):
    pill = _card(host, pinned=True)
    _assert_shadow(pill)
    pane = QWidget(host)
    pane.resize(host.size())
    pane.show()
    pill.setParent(pane)
    pill.show()
    shadow = _assert_shadow(pill)
    assert not any(isinstance(w, PillShadow) and w.isVisible() for w in host.children())
    pill.deleteLater()
    qapp.sendPostedEvents(None, QEvent.DeferredDelete)
    assert sip.isdeleted(shadow) or not shadow.isVisible()
    qapp.sendPostedEvents(None, QEvent.DeferredDelete)
    assert not host.findChildren(PillShadow)


def test_theme_switch_releases_and_restores_visible_shadows(host, qapp):
    pill = _card(host)
    initial = pill.geometry()
    _assert_shadow(pill)
    theme_runtime.switch_theme(qapp, "graphite")
    qapp.sendPostedEvents(None, QEvent.DeferredDelete)
    assert not host.findChildren(PillShadow)
    pinned = _card(host, pinned=True)
    assert not host.findChildren(PillShadow)
    theme_runtime.switch_theme(qapp, "precision_light")
    _assert_shadow(pill)
    _assert_shadow(pinned)
    assert pill.geometry() == initial


def test_blur_fades_outward_and_reuses_bounded_dpr_cache():
    color = SURFACE_COLORS["CURSOR_PILL_SHADOW"]
    assert color.lower() == "#182738"
    for dpr in (1, 1.5, 2):
        image = _shadow_image(252, 152, dpr, 10.0, color)
        assert image.devicePixelRatio() == dpr
        assert image.width() == round(252 * dpr)
        assert image is _shadow_image(252, 152, dpr, 10.0, color)
        alpha = [image.pixelColor(round(126 * dpr), round(y * dpr)).alpha()
                 for y in (0, 9, 19, 122, 130, 144)]
        assert alpha[0] < alpha[1] < alpha[2] < alpha[4] < alpha[3] <= 60
        assert alpha[5] < alpha[4]
    assert _shadow_image.cache_info().maxsize <= 8


def test_split_merge_and_page_change_remove_hidden_pill_shadows(qtbot, qapp):
    stack, secondary = _prepare_time_split(qtbot, qapp)
    _show_single_at(secondary, 0.42, qapp)
    secondary_shadow = _assert_shadow(stack._pill_secondary)
    stack.exit_split()
    qapp.processEvents()
    assert sip.isdeleted(secondary_shadow) or not secondary_shadow.isVisible()
    _show_single_at(stack.canvas_time, 0.28, qapp)
    _assert_shadow(stack._pill)
    stack.set_mode("fft")
    qapp.processEvents()
    assert not any(w.isVisible() for w in stack.findChildren(PillShadow))


def _digest(pixmap):
    assert not pixmap.isNull()
    image = pixmap.toImage().convertToFormat(QImage.Format_RGBA8888)
    return sha256(image.constBits().asstring(image.sizeInBytes())).digest()


def test_copy_and_export_pixels_do_not_include_shadows(qtbot, qapp):
    stack = _make_stack(qtbot, qapp)
    canvas = stack.canvas_time
    _pin(stack, canvas, [0.35], expand=True)
    _show_single_at(canvas, 0.72, qapp)
    pinned, = stack._pinned_cursors.pills_for(canvas)
    shadows = [_assert_shadow(pill) for pill in (pinned, stack._pill)]

    def captures():
        return (_digest(stack.grab_presentation_pixmap(stack._time_card, scale=1)),
                _digest(stack.capture_explicit_export_pixmap(scale=2)))

    with_shadows = captures()
    screen = _digest(stack.stack.grab())
    for shadow in shadows:
        shadow.hide()
    assert _digest(stack.stack.grab()) != screen
    assert captures() == with_shadows
    assert not any(shadow.isVisible() for shadow in shadows)


def test_page_transition_frame_matches_the_screen(qtbot, qapp):
    """The compositor renders siblings one by one; a shadow must stay see-through."""
    stack = _make_stack(qtbot, qapp)
    _show_single_at(stack.canvas_time, 0.72, qapp)
    shadow = _assert_shadow(stack._pill)
    frame = stack._page_transition._capture_host_without_overlay().toImage()
    screen = stack.stack.grab().toImage()
    ratio = screen.devicePixelRatio()
    area = shadow.geometry().intersected(stack.stack.rect())
    worst = max(
        max(abs(a - b) for a, b in zip(
            frame.pixelColor(round(x * ratio), round(y * ratio)).getRgb()[:3],
            screen.pixelColor(round(x * ratio), round(y * ratio)).getRgb()[:3]))
        for x in range(area.left(), area.right(), 3) for y in range(area.top(), area.bottom(), 3)
    )
    assert worst <= 2
