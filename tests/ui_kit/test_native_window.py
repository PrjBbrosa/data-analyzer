"""The OS-drawn window frame follows the application theme."""
import gc
import logging

import pytest
from PyQt5.QtCore import QEvent, Qt
from PyQt5.QtGui import QColor, QHideEvent, QPaintEvent, QPalette, QShowEvent
from PyQt5.QtWidgets import QColorDialog, QDialog, QFileDialog, QMainWindow, QWidget

from mf4_analyzer.ui_kit import native_window
from mf4_analyzer.ui_kit.native_window import (
    DWMWA_BORDER_COLOR,
    DWMWA_CAPTION_COLOR,
    DWMWA_CLOAK,
    DWM_USE_SYSTEM_DEFAULT,
    DWMWA_TEXT_COLOR,
    DWMWA_USE_IMMERSIVE_DARK_MODE,
    DWMWA_USE_IMMERSIVE_DARK_MODE_LEGACY,
    apply_frame_to_hwnd,
    apply_native_frame,
    colorref,
    has_native_frame,
)
from mf4_analyzer.ui_kit.themes import graphite, precision_light

GRAPHITE = graphite.NATIVE_FRAME
LIGHT = precision_light.NATIVE_FRAME


class FakeApi:
    def __init__(self, failing=()):
        self.calls = []
        self.refreshed = []
        self._failing = set(failing)
        self.cloaked = set()

    def is_cloaked(self, hwnd):
        return hwnd in self.cloaked

    def set_attribute(self, hwnd, attribute, value):
        self.calls.append((hwnd, attribute, value))
        if attribute in self._failing:
            return -2147024809  # E_INVALIDARG
        if attribute == DWMWA_CLOAK:
            (self.cloaked.add if value else self.cloaked.discard)(hwnd)
        return 0

    def cloak_calls(self):
        return [value for _, attribute, value in self.calls if attribute == DWMWA_CLOAK]

    def refresh_frame(self, hwnd):
        self.refreshed.append(hwnd)

    def attributes(self, hwnd):
        return {attribute: value for target, attribute, value in self.calls if target == hwnd}


def test_colorref_is_blue_green_red():
    assert colorref("#26272A") == 0x2A2726
    assert colorref("#ff0080") == 0x8000FF


def test_graphite_sets_a_dark_caption_in_its_own_colors():
    api = FakeApi()
    assert apply_frame_to_hwnd(api, 7, GRAPHITE)
    assert api.attributes(7) == {
        DWMWA_USE_IMMERSIVE_DARK_MODE: 1,
        DWMWA_CAPTION_COLOR: colorref(GRAPHITE["caption"]),
        DWMWA_TEXT_COLOR: colorref(GRAPHITE["text"]),
        DWMWA_BORDER_COLOR: colorref(GRAPHITE["border"]),
    }


def test_precision_light_restores_the_system_caption():
    api = FakeApi()
    assert apply_frame_to_hwnd(api, 7, LIGHT)
    assert api.attributes(7) == {
        DWMWA_USE_IMMERSIVE_DARK_MODE: 0,
        DWMWA_CAPTION_COLOR: DWM_USE_SYSTEM_DEFAULT,
        DWMWA_TEXT_COLOR: DWM_USE_SYSTEM_DEFAULT,
        DWMWA_BORDER_COLOR: DWM_USE_SYSTEM_DEFAULT,
    }


def test_early_windows_10_falls_back_to_the_legacy_attribute():
    api = FakeApi(failing={DWMWA_USE_IMMERSIVE_DARK_MODE})
    assert apply_frame_to_hwnd(api, 7, GRAPHITE)
    assert (7, DWMWA_USE_IMMERSIVE_DARK_MODE_LEGACY, 1) in api.calls


def test_windows_10_rejecting_caption_colors_still_counts_as_dark():
    api = FakeApi(failing={DWMWA_CAPTION_COLOR, DWMWA_TEXT_COLOR, DWMWA_BORDER_COLOR})
    assert apply_frame_to_hwnd(api, 7, GRAPHITE)


def test_windows_without_dark_captions_logs_once_and_sets_no_colors(caplog, monkeypatch):
    monkeypatch.setattr(native_window, "_unsupported_logged", [])
    api = FakeApi(failing={DWMWA_USE_IMMERSIVE_DARK_MODE, DWMWA_USE_IMMERSIVE_DARK_MODE_LEGACY})
    with caplog.at_level(logging.WARNING, logger="mf4_analyzer.diagnostics"):
        assert not apply_frame_to_hwnd(api, 7, GRAPHITE)
        assert not apply_frame_to_hwnd(api, 8, GRAPHITE)
    assert len([r for r in caplog.records if "dark caption unsupported" in r.message]) == 1
    assert {attribute for _, attribute, _ in api.calls} == {
        DWMWA_USE_IMMERSIVE_DARK_MODE, DWMWA_USE_IMMERSIVE_DARK_MODE_LEGACY}


def test_only_os_framed_top_level_windows_qualify(qtbot):
    window = QMainWindow()
    dialog = QDialog()
    tool = QWidget(None, Qt.Tool)
    frameless = QDialog(None, Qt.Dialog | Qt.FramelessWindowHint)
    popup = QWidget(None, Qt.Popup)
    tooltip = QWidget(None, Qt.ToolTip)
    child = QWidget(window)
    for widget in (window, dialog, tool, frameless, popup, tooltip):
        qtbot.addWidget(widget)
    assert [has_native_frame(w) for w in (window, dialog, tool)] == [True] * 3
    assert [has_native_frame(w) for w in (frameless, popup, tooltip, child)] == [False] * 4


def test_switch_updates_created_windows_and_refreshes_only_visible_ones(qtbot, qapp):
    shown = QMainWindow()
    hidden = QDialog()
    never_created = QDialog()
    for widget in (shown, hidden, never_created):
        qtbot.addWidget(widget)
    shown.show()
    hidden.winId()
    api = FakeApi()
    apply_native_frame(qapp, platform="windows", api=api)
    touched = {hwnd for hwnd, _, _ in api.calls}
    assert int(shown.winId()) in touched
    assert int(hidden.winId()) in touched
    assert not never_created.testAttribute(Qt.WA_WState_Created)
    assert int(shown.winId()) in api.refreshed
    assert int(hidden.winId()) not in api.refreshed


def test_new_windows_are_themed_on_first_show_once_per_theme(qtbot, monkeypatch):
    api = FakeApi()
    filt = native_window._NativeFrameFilter(None, api)
    dialog = QDialog()
    qtbot.addWidget(dialog)
    show = QEvent(QEvent.Show)
    assert filt.eventFilter(dialog, show) is False
    assert filt.eventFilter(dialog, show) is False
    hwnd = int(dialog.winId())
    assert [attribute for target, attribute, _ in api.calls
            if target == hwnd].count(DWMWA_USE_IMMERSIVE_DARK_MODE) == 1
    assert api.refreshed == []
    # A theme change makes the next Show apply again.
    monkeypatch.setattr(native_window.active, "theme_epoch", lambda: -1)
    filt.eventFilter(dialog, show)
    assert [attribute for target, attribute, _ in api.calls
            if target == hwnd].count(DWMWA_USE_IMMERSIVE_DARK_MODE) == 2
    popup = QWidget(None, Qt.Popup)
    qtbot.addWidget(popup)
    filt.eventFilter(popup, show)
    assert int(popup.winId()) not in {target for target, _, _ in api.calls}


@pytest.mark.parametrize("frame", [GRAPHITE, LIGHT])
@pytest.mark.parametrize("kind", ["dialog", "tool", "markup"])
def test_waits_for_the_first_content_frame_on_every_show(qtbot, qapp, monkeypatch, frame, kind):
    monkeypatch.setattr(native_window.active, "native_frame", lambda: frame)
    api = FakeApi()
    filt = native_window._NativeFrameFilter(None, api)
    window = QWidget(None, Qt.Window) if kind == "markup" else QDialog()
    if kind == "markup":
        window.setProperty("tracelabDeferFirstFrame", True)
    elif kind == "tool":
        window.setWindowFlags(Qt.Window)
    qtbot.addWidget(window)
    window.installEventFilter(filt)
    changes = []

    class OpaqueBody(QWidget):
        def paintEvent(self, event):
            changes.append(api.cloak_calls())
            super().paintEvent(event)

    body = OpaqueBody(window)
    body.setAttribute(Qt.WA_OpaquePaintEvent)
    body.setGeometry(window.rect())
    for n in range(2):
        changes.clear()
        window.show()
        gc.collect()  # Qt owns the QWindow; do not rely on a cached Python wrapper.
        qtbot.waitUntil(lambda: bool(changes))
        assert changes[0] == [1, 0] * n + [1]
        qtbot.waitUntil(lambda: api.cloak_calls() == [1, 0] * (n + 1))
        window.hide()
        qapp.processEvents()


def test_hide_before_first_expose_then_reopen_cancels_the_old_reveal(qtbot, qapp):
    api = FakeApi()
    filt = native_window._NativeFrameFilter(None, api)
    dialog = QDialog()
    qtbot.addWidget(dialog)
    dialog.installEventFilter(filt)
    dialog.show()
    dialog.hide()
    assert api.cloak_calls() == [1, 0]
    dialog.show()
    qtbot.waitUntil(lambda: api.cloak_calls() == [1, 0, 1, 0])
    qapp.processEvents()
    assert not api.cloaked
    assert dialog.isVisible()


def test_native_dialogs_and_special_surfaces_are_left_alone(qtbot):
    transparent = QDialog()
    transparent.setAttribute(Qt.WA_TranslucentBackground)
    probe = QDialog()
    probe.setAttribute(Qt.WA_DontShowOnScreen)
    for widget in (transparent, probe, QMainWindow(), QColorDialog(), QFileDialog(), QWidget()):
        qtbot.addWidget(widget)
        assert not native_window._wait_for_content(widget)


@pytest.mark.parametrize("preexisting", [False, True])
def test_unavailable_or_existing_cloak_is_never_released(qtbot, qapp, preexisting):
    api = FakeApi(failing=() if preexisting else (DWMWA_CLOAK,))
    filt = native_window._NativeFrameFilter(None, api)
    dialog = QDialog()
    qtbot.addWidget(dialog)
    dialog.installEventFilter(filt)
    if preexisting:
        api.cloaked.add(int(dialog.winId()))
    dialog.show()
    qapp.processEvents()
    dialog.hide()
    assert api.cloak_calls() == ([] if preexisting else [1])


@pytest.mark.parametrize("failures", [1, 2])
def test_failed_reveal_retries_and_never_leaves_a_hidden_modal_window(qtbot, failures):
    class FlakyDwm(FakeApi):
        attempts = 0

        def set_attribute(self, hwnd, attribute, value):
            if attribute == DWMWA_CLOAK and value == 0:
                self.attempts += 1
                if self.attempts <= failures:
                    return -1
            return super().set_attribute(hwnd, attribute, value)

    api = FlakyDwm()
    filt = native_window._NativeFrameFilter(None, api)
    dialog = QDialog()
    qtbot.addWidget(dialog)
    dialog.installEventFilter(filt)
    dialog.setModal(True)
    dialog.show()
    qtbot.waitUntil(lambda: api.attempts == 2, timeout=1000)
    if failures == 2:
        assert not dialog.isVisible()
        assert not dialog.testAttribute(Qt.WA_WState_Created)
        dialog.show()
        qtbot.waitUntil(lambda: api.attempts == 3)
        assert DWMWA_USE_IMMERSIVE_DARK_MODE in api.attributes(int(dialog.winId()))
    assert dialog.isVisible()
    assert not api.is_cloaked(int(dialog.winId()))


def test_dark_dialog_primes_only_until_first_paint_or_hide(qtbot, monkeypatch):
    monkeypatch.setattr(native_window, "_platform", lambda platform: "windows")
    monkeypatch.setattr(native_window.active, "native_frame", lambda: GRAPHITE)
    dialog = native_window.FirstPaintDialog()
    qtbot.addWidget(dialog)
    palette = dialog.palette()
    palette.setColor(QPalette.Window, QColor("#2a2b2e"))
    dialog.setPalette(palette)
    fills = []

    class ClientBackground:
        def fill(self, hwnd, color):
            fills.append((hwnd, color))
            return True

    monkeypatch.setattr(native_window, "_windows_client_background", ClientBackground)
    msg = native_window.wintypes.MSG()
    msg.hWnd = 71
    msg.message = native_window._WM_WINDOWPOSCHANGED
    dialog.showEvent(QShowEvent())
    dialog.nativeEvent(b"windows_generic_MSG", native_window.ctypes.addressof(msg))
    dialog.paintEvent(QPaintEvent(dialog.rect()))
    dialog.nativeEvent(b"windows_generic_MSG", native_window.ctypes.addressof(msg))
    assert fills == [(71, colorref("#2a2b2e"))]

    msg.hWnd = 72
    dialog.showEvent(QShowEvent())
    dialog.nativeEvent(b"windows_generic_MSG", native_window.ctypes.addressof(msg))
    dialog.hideEvent(QHideEvent())
    monkeypatch.setattr(native_window.active, "native_frame", lambda: LIGHT)
    dialog.showEvent(QShowEvent())
    dialog.nativeEvent(b"windows_generic_MSG", native_window.ctypes.addressof(msg))
    assert fills[-1] == (72, colorref("#2a2b2e"))
    assert len(fills) == 2


def test_macos_sets_one_application_appearance(qapp, monkeypatch):
    frames = []
    monkeypatch.setattr(native_window, "_apply_cocoa", frames.append)
    assert apply_native_frame(qapp, platform="cocoa") == 1
    assert frames == [native_window.active.native_frame()]


@pytest.mark.parametrize("platform", ["offscreen", "xcb"])
def test_other_platforms_are_left_alone(qapp, monkeypatch, platform):
    monkeypatch.setattr(native_window, "_windows_api", lambda: pytest.fail("Win32 used"))
    monkeypatch.setattr(native_window, "_apply_cocoa", lambda _frame: pytest.fail("AppKit used"))
    monkeypatch.setattr(native_window, "_filter_ref", [])
    assert apply_native_frame(qapp, platform=platform) == 0
    assert native_window.install_native_frame(qapp, platform=platform) is None


def test_live_resize_invalidates_only_interactive_client_changes(qtbot):
    window = QMainWindow()
    qtbot.addWidget(window)
    from mf4_analyzer.ui_kit.live_resize import LiveResizeTracker

    window._live_resize_tracker = LiveResizeTracker(window)
    msg = native_window.wintypes.MSG()
    pos = native_window._WindowPos()
    pos.cx, pos.cy = 900, 700

    def send(code, flags=0x14):
        msg.message = code
        msg.lParam = native_window.ctypes.addressof(pos)
        pos.flags = flags
        native_window.track_live_resize(window, native_window.ctypes.addressof(msg))
        return pos.flags

    send(0x0231)  # WM_ENTERSIZEMOVE can also mean just moving.
    assert send(0x0046) == 0x14
    for stop in (0x0232, 0x001F, 0x0215):  # exit, cancel, capture lost
        send(0x0214)  # WM_SIZING
        assert native_window.in_live_resize(window)
        assert send(0x0046, 0x15) == 0x15  # SWP_NOSIZE
        assert send(0x0046, 0x34) == 0x34  # SWP_FRAMECHANGED
        assert send(0x0046) == 0x114  # keep original flags + SWP_NOCOPYBITS
        send(stop)
        assert not native_window.in_live_resize(window)
        assert send(0x0046) == 0x14


def _win_api(build):
    from unittest.mock import Mock

    api = native_window._WindowsApi.__new__(native_window._WindowsApi)
    api.build = build
    api._user32 = Mock()
    api.set_attribute = Mock(return_value=0)
    return api


@pytest.mark.parametrize("build", [19045, 22631])
def test_visible_theme_switch_explicitly_invalidates_frame_only_on_win10(qtbot, build):
    window = QMainWindow()
    qtbot.addWidget(window)
    window.show()
    api = _win_api(build)
    hwnd = int(window.winId())
    assert native_window._apply_widget(window, GRAPHITE, api, refresh=True)
    api._user32.SetWindowPos.assert_called_once_with(hwnd, None, 0, 0, 0, 0, 0x37)
    if build == 19045:
        api._user32.RedrawWindow.assert_called_once_with(hwnd, None, None, 0x0401)
    else:
        api._user32.RedrawWindow.assert_not_called()


@pytest.mark.parametrize("call", ["SetWindowPos", "RedrawWindow"])
def test_frame_refresh_failure_is_reported_and_can_retry(qtbot, caplog, call, monkeypatch):
    dialog = QDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    api = _win_api(19045)
    getattr(api._user32, call).return_value = 0
    monkeypatch.setattr(native_window.ctypes, "get_last_error", lambda: 1400, raising=False)
    monkeypatch.setattr(native_window.active, "theme_epoch", lambda: -1)
    with caplog.at_level(logging.WARNING, logger="mf4_analyzer.diagnostics"):
        assert not native_window._apply_widget(dialog, LIGHT, api, refresh=True)
    assert call in caplog.text and "19045" in caplog.text and "1400" in caplog.text
    assert dialog.property(native_window._EPOCH_PROPERTY) != -1
    getattr(api._user32, call).return_value = 1
    assert native_window._apply_widget(dialog, LIGHT, api, refresh=True)
    assert dialog.property(native_window._EPOCH_PROPERTY) == -1


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("dpr", [1, 1.25, 1.5, 2])
def test_caption_probe_rejects_local_stale_color_and_missing_glyph(dark, dpr):
    from PyQt5.QtGui import QImage, QPainter
    from scripts.probe_native_frame import _caption_regions

    image = QImage(round(640 * dpr), round(32 * dpr), QImage.Format_RGB32)
    image.setDevicePixelRatio(dpr)
    bg, fg = (Qt.black, Qt.white) if dark else (Qt.white, Qt.black)
    image.fill(bg)
    with QPainter(image) as painter:
        for x in (35, 520, 566, 612):
            painter.fillRect(x, 14, 8, 2, fg)
    assert _caption_regions(image, dpr, True, dark)["pass"]
    stale = image.copy()
    with QPainter(stale) as painter:
        painter.fillRect(65, 0, 16, 32, fg)
    assert not _caption_regions(stale, dpr, True, dark)["pass"]
    with QPainter(image) as painter:
        painter.fillRect(560, 0, 28, 32, bg)
    assert not _caption_regions(image, dpr, True, dark)["pass"]
