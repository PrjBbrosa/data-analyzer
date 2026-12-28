"""Make the OS-drawn window frame follow the application theme.

QSS styles only the client area. The title bar and the window border belong
to the platform: Windows needs a DWM attribute on every top-level window, and
macOS takes one appearance on ``NSApp`` for all windows and system panels.
Other platforms (offscreen tests, X11) are left alone.

Plan: docs/analyzer/plans/2026-12-14-theme-switch-feedback-and-native-frame-plan.md
"""
from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QObject, Qt, QTimer
from PyQt5.QtGui import QGuiApplication, QPlatformSurfaceEvent
from PyQt5.QtWidgets import QColorDialog, QDialog, QFileDialog, QFontDialog, QMessageBox

from .application_events import install_application_event_filter
from .themes import active

_LOGGER = logging.getLogger("mf4_analyzer.diagnostics")

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
# Windows 10 1809–1909 shipped the same switch under this number.
DWMWA_USE_IMMERSIVE_DARK_MODE_LEGACY = 19
# Windows 11 only; Windows 10 rejects them and keeps the dark caption above.
DWMWA_BORDER_COLOR = 34
DWMWA_CAPTION_COLOR = 35
DWMWA_TEXT_COLOR = 36
DWMWA_CLOAK = 13
DWMWA_CLOAKED = 14
# SDK name DWMWA_COLOR_DEFAULT: a sentinel that hands the attribute back to
# the system, not a color value.
DWM_USE_SYSTEM_DEFAULT = 0xFFFFFFFF

# NOSIZE|NOMOVE|NOZORDER|NOACTIVATE|FRAMECHANGED. Windows 10 can retain
# patches of the previous caption even after this frame recalculation.
_SWP_REFRESH_FRAME = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020
_RDW_INVALIDATE_FRAME = 0x0001 | 0x0400  # RDW_INVALIDATE | RDW_FRAME
_FRAMED_TYPES = (Qt.Window, Qt.Dialog, Qt.Sheet, Qt.Drawer, Qt.Tool)
_EPOCH_PROPERTY = "_tracelabNativeFrameEpoch"
_WM_WINDOWPOSCHANGED = 0x0047
_WM_WINDOWPOSCHANGING = 0x0046
_WM_SIZING = 0x0214
_WM_ENTERSIZEMOVE = 0x0231
_WM_EXITSIZEMOVE = 0x0232
_WM_CANCELMODE = 0x001F
_WM_CAPTURECHANGED = 0x0215
_SWP_NOSIZE = 0x0001
_SWP_FRAMECHANGED = 0x0020
_SWP_NOCOPYBITS = 0x0100
_WM_DPICHANGED = 0x02E0

_filter_ref = []
_unsupported_logged = []


class _WindowPos(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND), ("hwndInsertAfter", wintypes.HWND),
        ("x", ctypes.c_int), ("y", ctypes.c_int),
        ("cx", ctypes.c_int), ("cy", ctypes.c_int), ("flags", wintypes.UINT),
    ]


def in_live_resize(widget) -> bool:
    tracker = getattr(widget.window(), "_live_resize_tracker", None)
    return tracker is not None and tracker.active


def in_native_resize(window) -> bool:
    """Whether macOS is tracking a border drag. Qt has no signal for it."""
    if QGuiApplication.platformName() != "cocoa" or window.windowHandle() is None:
        return False  # winId() would force an unshown window to go native.
    from ..qt_panel_cocoa import _send

    return bool(_send(int(window.winId()), "inLiveResize", ctypes.c_bool))


def track_live_resize(window, message):
    """Keep the old client pixels out of an interactive Windows resize."""
    # Qt can deliver messages during construction, before _init_ui.
    tracker = getattr(window, "_live_resize_tracker", None)
    if tracker is None:
        return
    msg = wintypes.MSG.from_address(int(message))
    if msg.message == _WM_SIZING:
        # A caption move enters the same modal loop, but never sends SIZING.
        tracker.sizing()
    elif msg.message in (_WM_ENTERSIZEMOVE, _WM_EXITSIZEMOVE,
                         _WM_CANCELMODE, _WM_CAPTURECHANGED, _WM_DPICHANGED):
        tracker.finish(cancelled=msg.message != _WM_EXITSIZEMOVE)
    elif (msg.message == _WM_WINDOWPOSCHANGING and msg.lParam
          and tracker.active):
        # WINDOWPOS is writable only for the duration of this message. Leave
        # move-only and native frame refreshes (including theme changes) alone.
        pos = _WindowPos.from_address(msg.lParam)
        if not pos.flags & (_SWP_NOSIZE | _SWP_FRAMECHANGED):
            pos.flags |= _SWP_NOCOPYBITS


def colorref(hex_color: str) -> int:
    """``#RRGGBB`` as a Win32 COLORREF (0x00BBGGRR)."""
    value = hex_color.lstrip("#")
    red, green, blue = (int(value[index:index + 2], 16) for index in range(0, 6, 2))
    return red | (green << 8) | (blue << 16)


def has_native_frame(widget) -> bool:
    """A top-level window whose caption and border the OS draws."""
    if not widget.isWindow() or widget.windowFlags() & Qt.FramelessWindowHint:
        return False
    return widget.windowType() in _FRAMED_TYPES


def _platform(platform):
    return platform if platform is not None else QGuiApplication.platformName()


class _WindowsApi:
    """DWM attributes and the visible frame refresh, separate from Qt layout."""

    def __init__(self):
        self.build = sys.getwindowsversion().build
        self._rejected = set()
        dwm = ctypes.windll.dwmapi  # type: ignore[attr-defined]
        # HWND is pointer-sized; ctypes' implicit int truncates it on Win64.
        dwm.DwmSetWindowAttribute.argtypes = (
            wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long
        dwm.DwmGetWindowAttribute.argtypes = dwm.DwmSetWindowAttribute.argtypes
        dwm.DwmGetWindowAttribute.restype = ctypes.c_long
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.SetWindowPos.argtypes = (
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, wintypes.UINT)
        user32.SetWindowPos.restype = wintypes.BOOL
        user32.RedrawWindow.argtypes = (
            wintypes.HWND, ctypes.POINTER(wintypes.RECT), wintypes.HRGN, wintypes.UINT)
        user32.RedrawWindow.restype = wintypes.BOOL
        self._dwm = dwm
        self._user32 = user32

    def is_cloaked(self, hwnd: int) -> bool:
        flags = wintypes.DWORD()
        result = self._dwm.DwmGetWindowAttribute(
            hwnd, DWMWA_CLOAKED, ctypes.byref(flags), ctypes.sizeof(flags))
        # Leave an existing shell/owner cloak alone. If the query is not
        # supported either, do not take ownership of the window's visibility.
        if result and (DWMWA_CLOAKED, result) not in self._rejected:
            self._rejected.add((DWMWA_CLOAKED, result))
            _LOGGER.info("DWM cloak query unavailable (HRESULT 0x%08X)", result & 0xFFFFFFFF)
        return bool(result or flags.value)

    def set_attribute(self, hwnd: int, attribute: int, value: int) -> int:
        # BOOL and COLORREF are both 32-bit.
        data = ctypes.c_uint32(value)
        result = int(self._dwm.DwmSetWindowAttribute(
            hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data)))
        if result and (attribute, result) not in self._rejected:
            self._rejected.add((attribute, result))
            # Win10 normally rejects the three optional Win11 colors.
            _LOGGER.info("DwmSetWindowAttribute(%d) on build %d returned HRESULT 0x%08X",
                         attribute, self.build, result & 0xFFFFFFFF)
        return result

    def refresh_frame(self, hwnd: int) -> bool:
        ok = self._user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, _SWP_REFRESH_FRAME)
        if not ok:
            _LOGGER.warning("SetWindowPos returned 0 on build %d (error %d)",
                            self.build, ctypes.get_last_error())
        if 10240 <= self.build < 22000:
            # Let DWM repaint on the next dispatch. No synchronous Qt re-entry.
            if not self._user32.RedrawWindow(hwnd, None, None, _RDW_INVALIDATE_FRAME):
                _LOGGER.warning("RedrawWindow returned 0 on build %d (error %d)",
                                self.build, ctypes.get_last_error())
                return False
        return bool(ok)


_api_ref = []


def _windows_api():
    if not _api_ref:
        _api_ref.append(_WindowsApi())
    return _api_ref[0]


def apply_frame_to_hwnd(api, hwnd: int, frame) -> bool:
    """Set the caption mode and colors on one native window."""
    dark = 1 if frame["dark"] else 0
    result = api.set_attribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, dark)
    if result != 0:
        result = api.set_attribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE_LEGACY, dark)
    if result != 0:
        if not _unsupported_logged:
            _unsupported_logged.append(True)
            _LOGGER.warning("native dark caption unsupported (HRESULT 0x%08X); "
                            "window frames keep the system look", result & 0xFFFFFFFF)
        return False
    for attribute, key in ((DWMWA_CAPTION_COLOR, "caption"),
                           (DWMWA_TEXT_COLOR, "text"),
                           (DWMWA_BORDER_COLOR, "border")):
        color = frame[key]
        # Windows 10 returns E_INVALIDARG here; its dark caption is set above.
        api.set_attribute(hwnd, attribute,
                          DWM_USE_SYSTEM_DEFAULT if color is None else colorref(color))
    return True


def _apply_widget(widget, frame, api, *, refresh: bool) -> bool:
    try:
        hwnd = int(widget.winId())
        applied = apply_frame_to_hwnd(api, hwnd, frame)
        # Older injected APIs returned None on success.
        if applied and refresh and api.refresh_frame(hwnd) is False:
            return False
    except OSError:
        # A window torn down between the Qt check and the Win32 call; the
        # next Show of a live window applies again.
        _LOGGER.exception("native frame update failed for %s", type(widget).__name__)
        return False
    widget.setProperty(_EPOCH_PROPERTY, active.theme_epoch())
    return applied


def _apply_cocoa(frame) -> None:
    from ..qt_panel_cocoa import _runtime, _send

    objc = _runtime()
    name = b"NSAppearanceNameDarkAqua" if frame["dark"] else b"NSAppearanceNameAqua"
    string = _send(objc.objc_getClass(b"NSString"), "stringWithUTF8String:",
                   types=(ctypes.c_char_p,), values=(name,))
    appearance = _send(objc.objc_getClass(b"NSAppearance"), "appearanceNamed:",
                       types=(ctypes.c_void_p,), values=(string,))
    application = _send(objc.objc_getClass(b"NSApplication"), "sharedApplication")
    _send(application, "setAppearance:", None, (ctypes.c_void_p,), (appearance,))


def apply_native_frame(app, *, platform=None, api=None) -> int:
    """Bring every existing native frame to the active theme.

    Returns the number of windows updated (1 on macOS, where one call covers
    the application).
    """
    frame = active.native_frame()
    name = _platform(platform)
    if name == "cocoa":
        _apply_cocoa(frame)
        return 1
    if name != "windows":
        return 0
    api = api or _windows_api()
    updated = 0
    for widget in app.topLevelWidgets():
        if not has_native_frame(widget) or not widget.testAttribute(Qt.WA_WState_Created):
            continue
        if _apply_widget(widget, frame, api, refresh=widget.isVisible()):
            updated += 1
    return updated


def _wait_for_content(widget):
    if (widget.testAttribute(Qt.WA_TranslucentBackground)
            or widget.testAttribute(Qt.WA_DontShowOnScreen)
            or widget.windowOpacity() != 1.0
            or type(widget).__module__.startswith("mf4_analyzer.acquisition_ui.")):
        return False
    if isinstance(widget, QDialog):
        return not isinstance(widget, (QFileDialog, QColorDialog, QFontDialog, QMessageBox))
    return widget.property("tracelabDeferFirstFrame") is True


class _FirstContentFrame(QObject):
    """Allow Qt to compose the backing store before DWM presents the window."""

    def __init__(self, widget, handle, hwnd, api):
        # QWidget keeps this Python filter alive. A transient wrapper returned
        # by windowHandle() alone can disappear before the first Expose.
        super().__init__(widget)
        self._handle = handle
        self._hwnd = hwnd
        self._api = api
        self._retrying = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._release)
        handle.installEventFilter(self)
        # Fail open even if a platform plugin never sends a usable expose.
        self._timer.start(500)

    @classmethod
    def arm(cls, widget, api):
        handle = widget.windowHandle()
        if handle is None:
            return
        hwnd = int(handle.winId())
        try:
            if api.is_cloaked(hwnd) or api.set_attribute(hwnd, DWMWA_CLOAK, 1):
                return
        except OSError:
            _LOGGER.exception("could not defer first frame for %s", type(widget).__name__)
            return
        cls(widget, handle, hwnd, api)

    def eventFilter(self, handle, event):
        if event.type() == QEvent.Expose and handle.isExposed():
            # QWidgetWindow handles Expose synchronously. Wait for it to
            # return: an opaque child can be the only widget that paints.
            self._timer.start(0)
        elif event.type() == QEvent.Hide:
            self._release(hiding=True)
        elif (event.type() == QEvent.PlatformSurface and
              event.surfaceEventType() == QPlatformSurfaceEvent.SurfaceAboutToBeDestroyed):
            # The OS drops the cloak with the HWND. Never retry on a reused ID.
            self._detach()
        return False

    def _detach(self):
        self._timer.stop()
        if not sip.isdeleted(self._handle):
            self._handle.removeEventFilter(self)
        self.deleteLater()

    def _release(self, *, hiding=False):
        widget = self.parent()
        if (widget is None or sip.isdeleted(widget) or sip.isdeleted(self._handle)
                or widget.windowHandle() is not self._handle):
            self._detach()
            return
        try:
            if not self._api.set_attribute(self._hwnd, DWMWA_CLOAK, 0):
                self._detach()
                return
        except OSError:
            _LOGGER.exception("could not reveal window %d", self._hwnd)
        if hiding or not self._retrying:
            self._retrying = True
            self._timer.start(0)
            return
        # Never trap input behind an invisible modal. Discard only the failed
        # platform surface so a cached dialog can create a fresh HWND on reuse.
        _LOGGER.error("DWM reveal failed twice, dismissing %s", type(widget).__name__)
        self._detach()
        widget.hide()
        if not sip.isdeleted(widget) and widget.windowHandle() is self._handle:
            widget.setProperty(_EPOCH_PROPERTY, None)
            widget.destroy()


class _NativeFrameFilter(QObject):
    """Theme each Windows top-level window as it first shows.

    Qt delivers ``Show`` before the native window appears, so the caption is
    already dark on its first frame.
    """

    def __init__(self, parent, api):
        super().__init__(parent)
        self._api = api

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Show and obj.isWidgetType() and has_native_frame(obj):
            if obj.property(_EPOCH_PROPERTY) != active.theme_epoch():
                _apply_widget(obj, active.native_frame(), self._api, refresh=False)
            if not event.spontaneous() and obj.isVisible() and _wait_for_content(obj):
                _FirstContentFrame.arm(obj, self._api)
        return False


def install_native_frame(app, *, platform=None, api=None):
    """Apply the active theme's frame now and to every window shown later."""
    name = _platform(platform)
    if name == "windows" and not _filter_ref:
        api = api or _windows_api()
        filt = _NativeFrameFilter(app, api)
        install_application_event_filter(app, filt, (QEvent.Show,))
        _filter_ref.append(filt)
    apply_native_frame(app, platform=name, api=api)
    return _filter_ref[0] if _filter_ref else None


class _WindowsClientBackground:
    def __init__(self):
        self._user32 = ctypes.WinDLL("user32")
        self._gdi32 = ctypes.WinDLL("gdi32")
        for function, result, args in (
            (self._user32.IsWindowVisible, wintypes.BOOL, (wintypes.HWND,)),
            (self._user32.GetDC, wintypes.HDC, (wintypes.HWND,)),
            (self._user32.ReleaseDC, ctypes.c_int, (wintypes.HWND, wintypes.HDC)),
            (self._user32.GetClientRect, wintypes.BOOL,
             (wintypes.HWND, ctypes.POINTER(wintypes.RECT))),
            (self._user32.FillRect, ctypes.c_int,
             (wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH)),
            (self._gdi32.CreateSolidBrush, wintypes.HBRUSH, (wintypes.DWORD,)),
            (self._gdi32.DeleteObject, wintypes.BOOL, (wintypes.HGDIOBJ,)),
        ):
            function.argtypes = args
            function.restype = result

    def fill(self, hwnd, color):
        if not self._user32.IsWindowVisible(hwnd):
            return True
        rect = wintypes.RECT()
        if not self._user32.GetClientRect(hwnd, ctypes.byref(rect)):
            return False
        dc = self._user32.GetDC(hwnd)
        if not dc:
            return False
        try:
            brush = self._gdi32.CreateSolidBrush(color)
            if not brush:
                return False
            try:
                return bool(self._user32.FillRect(dc, ctypes.byref(rect), brush))
            finally:
                self._gdi32.DeleteObject(brush)
        finally:
            self._user32.ReleaseDC(hwnd, dc)


_client_background_ref = []


def _windows_client_background():
    if not _client_background_ref:
        _client_background_ref.append(_WindowsClientBackground())
    return _client_background_ref[0]


class FirstPaintDialog(QDialog):
    """Prime the client surface of an opted-in dark Windows dialog."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._first_paint_color = None

    def showEvent(self, event):
        if (not event.spontaneous() and _platform(None) == "windows"
                and active.native_frame()["dark"] and has_native_frame(self)
                and not self.testAttribute(Qt.WA_TranslucentBackground)):
            self._first_paint_color = colorref(self.palette().window().color().name())
        super().showEvent(event)

    def hideEvent(self, event):
        self._first_paint_color = None
        super().hideEvent(event)

    def paintEvent(self, event):
        self._first_paint_color = None
        super().paintEvent(event)

    def nativeEvent(self, event_type, message):
        color = self._first_paint_color
        if color is not None and event_type == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            # This arrives after the native surface exists and before Qt's
            # backing-store paint. Qt still handles the full native message.
            if (msg.message == _WM_WINDOWPOSCHANGED
                    and not self._prime_client(msg.hWnd, color)):
                self._first_paint_color = None
        return super().nativeEvent(event_type, message)

    def _prime_client(self, hwnd, color):
        try:
            if _windows_client_background().fill(hwnd, color):
                return True
        except (OSError, AttributeError):
            _LOGGER.exception("native client fill unavailable for %s", type(self).__name__)
            return False
        _LOGGER.warning("native client fill failed for %s", type(self).__name__)
        return False


def present_now(widget, rect=None) -> None:
    """Put a synchronous ``repaint()`` on screen while the GUI thread is busy.

    Windows and X11 flush the backing store straight to the window. macOS
    composes through Core Animation, which commits only when the run loop
    turns; commit the pending transaction here instead.
    """
    if rect is None:
        widget.repaint()
    else:
        widget.repaint(rect)
    if QGuiApplication.platformName() == "cocoa":
        from ..qt_panel_cocoa import _runtime, _send

        _send(_runtime().objc_getClass(b"CATransaction"), "flush", None)
