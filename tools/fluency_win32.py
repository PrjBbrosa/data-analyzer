"""Windows-only helpers for the foreground fluency driver.

The caller owns the test process. Select its HWND via native_windows(pid),
call focus() on each newly opened top-level window, and close the process
before leaving preserved_settings().
"""
from __future__ import annotations

from contextlib import contextmanager
import csv
import ctypes as ct
from ctypes import wintypes as wt
import subprocess
import time
import winreg


user32 = ct.WinDLL("user32", use_last_error=True)
try:
    ct.WinDLL("shcore").SetProcessDpiAwareness(2)
except OSError:
    user32.SetProcessDPIAware()


def _api(name, result, *args):
    fn = getattr(user32, name)
    fn.restype = result
    fn.argtypes = args
    return fn


_enum_proc = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
_enum_windows = _api("EnumWindows", wt.BOOL, _enum_proc, wt.LPARAM)
_window_pid = _api("GetWindowThreadProcessId", wt.DWORD, wt.HWND, ct.POINTER(wt.DWORD))
_visible = _api("IsWindowVisible", wt.BOOL, wt.HWND)
_title = _api("GetWindowTextW", ct.c_int, wt.HWND, wt.LPWSTR, ct.c_int)
_get_rect = _api("GetClientRect", wt.BOOL, wt.HWND, ct.POINTER(wt.RECT))
_to_screen = _api("ClientToScreen", wt.BOOL, wt.HWND, ct.POINTER(wt.POINT))
_window_at = _api("WindowFromPoint", wt.HWND, wt.POINT)
_ancestor = _api("GetAncestor", wt.HWND, wt.HWND, wt.UINT)
_cursor_position = _api("GetCursorPos", wt.BOOL, ct.POINTER(wt.POINT))
_move = _api("SetCursorPos", wt.BOOL, ct.c_int, ct.c_int)
_api("GetForegroundWindow", wt.HWND)
_api("SetForegroundWindow", wt.BOOL, wt.HWND)
_api("ShowWindow", wt.BOOL, wt.HWND, ct.c_int)
_api("SetWindowPos", wt.BOOL, wt.HWND, wt.HWND, ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.UINT)
_api("PostMessageW", wt.BOOL, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
_api("GetDpiForWindow", wt.UINT, wt.HWND)
_api("SendMessageTimeoutW", wt.LPARAM, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM,
     wt.UINT, wt.UINT, ct.POINTER(ct.c_size_t))


def _pid(hwnd):
    owner = wt.DWORD()
    _window_pid(hwnd, ct.byref(owner))
    return owner.value


def native_windows(pid):
    windows = []

    @_enum_proc
    def collect(hwnd, _):
        if _pid(hwnd) == pid and _visible(hwnd):
            title = ct.create_unicode_buffer(1024)
            _title(hwnd, title, len(title))
            windows.append((hwnd, title.value))
        return True

    if not _enum_windows(collect, 0):
        raise ct.WinError(ct.get_last_error())
    return windows


def wait_for(fn, timeout):
    deadline = time.perf_counter() + timeout
    while True:
        value = fn()
        if value:
            return value
        if time.perf_counter() >= deadline:
            raise TimeoutError(f"condition unmet: {fn}")
        time.sleep(0.01)


def client_box(hwnd):
    rect = wt.RECT()
    pos = wt.POINT()
    if not _get_rect(hwnd, ct.byref(rect)) or not _to_screen(hwnd, ct.byref(pos)):
        raise ct.WinError(ct.get_last_error())
    return pos.x, pos.y, pos.x + rect.right, pos.y + rect.bottom


# Only one window may own this single-threaded driver's input at a time.
_target = None


def _require_foreground(hwnd, pid):
    if not pid or user32.GetForegroundWindow() != hwnd or _pid(hwnd) != pid:
        raise RuntimeError(f"Lost foreground window {hwnd} (PID {pid})")


def focus(hwnd):
    global _target
    _target = None
    pid = _pid(hwnd)
    if not pid or not _visible(hwnd):
        raise RuntimeError(f"Window {hwnd} is not visible")
    if user32.GetForegroundWindow() != hwnd:
        user32.SetForegroundWindow(hwnd)
        wait_for(lambda: user32.GetForegroundWindow() == hwnd, 1.0)
    _require_foreground(hwnd, pid)
    _target = hwnd, pid


class _Keyboard(ct.Structure):
    _fields_ = [("vk", wt.WORD), ("scan", wt.WORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("extra", ct.c_size_t)]


class _Mouse(ct.Structure):
    _fields_ = [("x", wt.LONG), ("y", wt.LONG), ("data", wt.DWORD),
                ("flags", wt.DWORD), ("time", wt.DWORD), ("extra", ct.c_size_t)]


class _Value(ct.Union):
    _fields_ = [("keyboard", _Keyboard), ("mouse", _Mouse)]


class _Input(ct.Structure):
    _fields_ = [("kind", wt.DWORD), ("value", _Value)]


_send_input = _api("SendInput", wt.UINT, wt.UINT, ct.POINTER(_Input), ct.c_int)


def _send(events):
    if _target is None:
        raise RuntimeError("Select the test window with focus(hwnd) before sending input")
    block = (_Input * len(events))(*events)
    _require_foreground(*_target)
    if _send_input(len(block), block, ct.sizeof(_Input)) != len(block):
        raise OSError(ct.get_last_error(), "SendInput failed or accepted partial input")


def key(vk, ctrl=False):
    keys = [0x11, vk] if ctrl else [vk]
    _send([_Input(1, _Value(keyboard=_Keyboard(code, 0, flags)))
           for flags, codes in ((0, keys), (2, reversed(keys))) for code in codes])


def type_text(value):
    # KEYEVENTF_UNICODE takes one UTF-16 code unit, including surrogate pairs.
    units = str(value).encode("utf-16-le")
    if units:
        _send([_Input(1, _Value(keyboard=_Keyboard(0, unit, flags)))
               for unit in memoryview(units).cast("H") for flags in (4, 6)])


def click(hwnd, x, y):
    """Click physical screen coordinates only when that window owns the point."""
    global _target
    _target = None
    pid = _pid(hwnd)
    _require_foreground(hwnd, pid)
    point = wt.POINT(round(x), round(y))
    if not _move(point.x, point.y):
        raise ct.WinError(ct.get_last_error())
    actual = wt.POINT()
    if not _cursor_position(ct.byref(actual)) or (point.x, point.y) != (actual.x, actual.y):
        raise RuntimeError("Pointer did not reach the requested point")
    hit = _window_at(actual)
    if not hit or _pid(hit) != pid or _ancestor(hit, 2) != hwnd:  # GA_ROOT
        raise RuntimeError(f"Window {hwnd} does not own point ({x}, {y}), hit={hit}, root={_ancestor(hit, 2)}, pid={_pid(hit)}")
    _target = hwnd, pid
    _send([_Input(0, _Value(mouse=_Mouse(flags=flag))) for flag in (2, 4)])


def _snapshot(roots):
    result = {}

    def read(path):
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path)
        except FileNotFoundError:
            return
        with key:
            children, count, _ = winreg.QueryInfoKey(key)
            result[path] = {
                name: (value, kind)
                for name, value, kind in (winreg.EnumValue(key, i) for i in range(count))
            }
            for i in range(children):
                read(path + "\\" + winreg.EnumKey(key, i))

    for root in roots:
        read(root)
    return result


def _restore(roots, before):
    after = _snapshot(roots)
    for path, old in before.items():
        if after.get(path) == old:
            continue
        new = after.get(path, {})
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as key:
            for name in new.keys() - old.keys():
                winreg.DeleteValue(key, name)
            for name, (value, kind) in old.items():
                if new.get(name) != (value, kind):
                    winreg.SetValueEx(key, name, 0, kind, value)
    for path in sorted(after.keys() - before.keys(), key=len, reverse=True):
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
    if _snapshot(roots) != before:
        raise RuntimeError("TraceLab settings verification failed after restore")


def _check_idle(exe_stem):
    listing = subprocess.run(
        ["tasklist.exe", "/FO", "CSV", "/NH"], check=True, capture_output=True,
        encoding="oem", errors="replace", timeout=15, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    records = [row for row in csv.reader(listing.stdout.splitlines())
               if len(row) >= 2 and row[1].isdecimal()]
    if not records:
        raise RuntimeError("Cannot check running TraceLab processes")
    for name, pid, *_ in records:
        if (name.casefold() == exe_stem.casefold() + ".exe"
                or name.casefold().startswith("tracelabanalyzer")):
            raise RuntimeError(f"TraceLab is still running ({name}, PID {pid})")


@contextmanager
def preserved_settings(exe_stem):
    """Guard just this application's two QSettings trees for a complete run."""
    global _target
    if not exe_stem or any(c in exe_stem for c in ("\\", "/", "\0")):
        raise ValueError("Expected an executable stem, without a directory")
    roots = (r"Software\MF4Analyzer\DataAnalyzer",
             rf"Software\Unknown Organization\{exe_stem}")
    _check_idle(exe_stem)
    before = _snapshot(roots)
    _target = None
    try:
        yield
    finally:
        _target = None
        _check_idle(exe_stem)
        _restore(roots, before)


def activate_new_window(hwnd, pid):
    """Activate a newly launched top-level window via its own title bar."""
    if _pid(hwnd) != pid:
        raise RuntimeError("Test process no longer owns the new window")
    try:
        focus(hwnd)
    except TimeoutError:
        left, top, right, _ = client_box(hwnd)
        point = wt.POINT((left+right)//2, top-16)
        if not _move(point.x, point.y):
            raise ct.WinError(ct.get_last_error())
        actual = wt.POINT()
        if not _cursor_position(ct.byref(actual)) or (actual.x, actual.y) != (point.x, point.y):
            raise RuntimeError("Cannot reach title bar")
        if _window_at(actual) != hwnd or _pid(hwnd) != pid:
            raise RuntimeError("New window title bar is obscured")
        events = (_Input * 2)(*(_Input(0, _Value(mouse=_Mouse(flags=f))) for f in (2, 4)))
        if _send_input(2, events, ct.sizeof(_Input)) != 2:
            raise ct.WinError(ct.get_last_error())
        focus(hwnd)


class _GuiThreadInfo(ct.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("flags", wt.DWORD),
                ("active", wt.HWND), ("focus", wt.HWND), ("capture", wt.HWND),
                ("menu", wt.HWND), ("move_size", wt.HWND), ("caret", wt.HWND),
                ("caret_rect", wt.RECT)]


_get_gui_info = _api("GetGUIThreadInfo", wt.BOOL, wt.DWORD, ct.POINTER(_GuiThreadInfo))
_window_rect = _api("GetWindowRect", wt.BOOL, wt.HWND, ct.POINTER(wt.RECT))


def resize_owner(hwnd):
    """Get the target GUI thread's capture and modal resize owners."""
    info = _GuiThreadInfo(cbSize=ct.sizeof(_GuiThreadInfo))
    thread = _window_pid(hwnd, None)
    if not thread or not _get_gui_info(thread, ct.byref(info)):
        raise ct.WinError(ct.get_last_error())
    return info.capture, info.move_size


def resize_border(hwnd, dx, dy, expected_hit):
    """Find and verify a physical point in the requested non-client border."""
    rect = wt.RECT()
    if not _window_rect(hwnd, ct.byref(rect)):
        raise ct.WinError(ct.get_last_error())
    pid = _pid(hwnd)
    _require_foreground(hwnd, pid)
    for offset in (4, 2, 6, 1, 8, 10):
        x = (rect.left + rect.right) // 2
        y = (rect.top + rect.bottom) // 2
        if dx:
            x = rect.left + offset if dx > 0 else rect.right - offset
        if dy:
            y = rect.top + offset if dy > 0 else rect.bottom - offset
        pos = wt.POINT(x, y)
        if _ancestor(_window_at(pos), 2) != hwnd:
            continue
        hit = ct.c_size_t()
        # WM_NCHITTEST accepts signed 16-bit virtual-desktop coordinates.
        packed = ((y & 0xffff) << 16) | (x & 0xffff)
        if not user32.SendMessageTimeoutW(hwnd, 0x84, 0, packed, 2, 500, ct.byref(hit)):
            raise TimeoutError("WM_NCHITTEST timed out")
        if hit.value == expected_hit:
            return x, y
    raise RuntimeError("border-miss")


def resize_visibility(hwnd, box):
    """Screen bounds and point samples only, not a guarantee against occlusion."""
    left, top = (user32.GetSystemMetrics(i) for i in (76, 77))
    width, height = (user32.GetSystemMetrics(i) for i in (78, 79))
    x, y, right, bottom = box
    if not (left <= x < right <= left + width and top <= y < bottom <= top + height):
        return "capture-clipped"
    l, t, r, b = client_box(hwnd)
    l, t, r, b = max(l, x), max(t, y), min(r, right), min(b, bottom)
    if l >= r or t >= b:
        return "outside-client"
    for u, v in ((1, 1), (3, 1), (2, 2), (1, 3), (3, 3)):
        pt = wt.POINT(l + (r-l)*u//4, t + (b-t)*v//4)
        if _ancestor(_window_at(pt), 2) != hwnd:
            return "capture-obscured"
    return None


def move_checked(x, y):
    if not _move(x, y):
        raise ct.WinError(ct.get_last_error())
    actual = wt.POINT()
    if not _cursor_position(ct.byref(actual)) or (actual.x, actual.y) != (x, y):
        raise RuntimeError("pointer-clipped-or-redirected")


def press_resize(hwnd, point):
    if _ancestor(_window_at(wt.POINT(*point)), 2) != hwnd:
        raise RuntimeError("border-obscured")
    _send([_Input(0, _Value(mouse=_Mouse(flags=2)))])


def release_resize():
    # Balance only our own down event, even after loss of foreground/capture.
    up = _Input(0, _Value(mouse=_Mouse(flags=4)))
    if _send_input(1, ct.byref(up), ct.sizeof(_Input)) != 1:
        raise ct.WinError(ct.get_last_error())


def ping_window(hwnd):
    return bool(user32.SendMessageTimeoutW(hwnd, 0, 0, 0, 2, 5000, ct.byref(ct.c_size_t())))
