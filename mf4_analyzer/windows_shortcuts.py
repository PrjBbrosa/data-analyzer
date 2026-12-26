"""Keep this installation's Windows shortcuts on the current theme's icon.

A shortcut on the desktop, in the Start menu or pinned to the taskbar draws
its own icon, so the window icon cannot change it. The EXE resource cannot
change either while the program runs.

Only shortcuts that open this EXE are touched, and only while they show one of
our icons. An icon the user picked stays. The original theme goes back to the
EXE's own icon.
"""
from __future__ import annotations

import ctypes
import logging
import ntpath
import sys
import threading
from pathlib import Path

from .app_meta import app_shortcut_icon_path

_LOGGER = logging.getLogger("mf4_analyzer.diagnostics")

# The optional native launcher owns the public EXE name and starts this one.
_RUNTIME_SUFFIX = "-runtime.exe"

_lock = threading.Lock()
_wanted: str | None = None
_running = False


def _same(left: str, right: str) -> bool:
    def key(path):
        return ntpath.normcase(ntpath.normpath(ntpath.expandvars(path)))

    return bool(left) and bool(right) and key(left) == key(right)


def program_paths(executable: str) -> tuple[str, ...]:
    """EXE names in this folder that a shortcut to TraceLab may open."""
    if executable.lower().endswith(_RUNTIME_SUFFIX):
        return executable, executable[:-len(_RUNTIME_SUFFIX)] + ".exe"
    return (executable,)


def next_icon(target, current, programs, themed_icons, wanted):
    """``(path, index)`` to store in a shortcut, or ``None`` to leave it alone.

    ``current`` is the stored location, with an empty path for the default.
    ``wanted`` is the theme's .ico, or ``None`` for the EXE's own icon.
    """
    if not any(_same(target, program) for program in programs):
        return None
    path, index = current
    is_default = not path or (index == 0 and any(_same(path, p) for p in programs))
    if not is_default and not any(_same(path, icon) for icon in themed_icons):
        return None
    if wanted is None:
        return None if is_default else (target, 0)
    return None if _same(path, wanted) else (wanted, 0)


def sync_shortcuts(shell, links, programs, themed_icons, wanted) -> int:
    """Update the shortcuts that need it and return how many changed."""
    changed = 0
    for link in links:
        try:
            target, current = shell.read(link)
            icon = next_icon(target, current, programs, themed_icons, wanted)
            if icon is not None:
                shell.write_icon(link, *icon)
                changed += 1
        except OSError as exc:
            # A read-only or damaged shortcut must not stop the others.
            _LOGGER.warning("shortcut icon not updated for %s: %s", link, exc)
    return changed


class _Guid(ctypes.Structure):
    _fields_ = [("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16),
                ("d3", ctypes.c_uint16), ("d4", ctypes.c_uint8 * 8)]

    @classmethod
    def of(cls, text):
        import uuid

        return cls.from_buffer_copy(uuid.UUID(text).bytes_le)


_CLSID_SHELL_LINK = "00021401-0000-0000-C000-000000000046"
_IID_SHELL_LINK_W = "000214F9-0000-0000-C000-000000000046"
_IID_PERSIST_FILE = "0000010B-0000-0000-C000-000000000046"
_FOLDER_DESKTOP = "B4BFCC3A-DB2C-424C-B029-7FE99A87C641"
_FOLDER_PROGRAMS = "A77F5D77-2E2B-44C3-A6A2-ABA601054A51"
_FOLDER_ROAMING = "3EB685DB-65F9-4CF6-A03A-E3EF65729F3D"
_PINNED = ("Microsoft", "Internet Explorer", "Quick Launch", "User Pinned")

# Positions in the COM method tables (shobjidl_core.h, objidl.h).
_QUERY_INTERFACE, _RELEASE = 0, 2
_LINK_GET_PATH, _LINK_GET_ICON, _LINK_SET_ICON = 3, 16, 17
_FILE_LOAD, _FILE_SAVE = 5, 6

_STGM_READWRITE = 2
_SHCNE_UPDATEITEM = 0x2000
_SHCNF_PATHW = 0x0005
_TEXT = 1024


def _check(result: int, step: str) -> None:
    if result < 0:
        raise OSError(f"{step} returned 0x{result & 0xFFFFFFFF:08X}")


def _call(pointer, slot, *args) -> int:
    """Call one method of a COM object; ``args`` are ``(ctype, value)`` pairs."""
    table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    prototype = ctypes.WINFUNCTYPE(  # type: ignore[attr-defined]
        ctypes.c_long, ctypes.c_void_p, *(kind for kind, _ in args))
    return prototype(table[slot])(pointer, *(value for _, value in args))


class _Shell:
    """IShellLink access for the thread that enters the context."""

    def __init__(self):
        self._ole32 = ctypes.WinDLL("ole32")  # type: ignore[attr-defined]
        self._shell32 = ctypes.WinDLL("shell32")  # type: ignore[attr-defined]
        self._ole32.CoInitializeEx.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        self._ole32.CoInitializeEx.restype = ctypes.c_long
        self._ole32.CoCreateInstance.argtypes = (
            ctypes.POINTER(_Guid), ctypes.c_void_p, ctypes.c_uint32,
            ctypes.POINTER(_Guid), ctypes.POINTER(ctypes.c_void_p))
        self._ole32.CoCreateInstance.restype = ctypes.c_long
        self._ole32.CoTaskMemFree.argtypes = (ctypes.c_void_p,)
        self._ole32.CoTaskMemFree.restype = None
        self._shell32.SHGetKnownFolderPath.argtypes = (
            ctypes.POINTER(_Guid), ctypes.c_uint32, ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p))
        self._shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        self._shell32.SHChangeNotify.argtypes = (
            ctypes.c_long, ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_void_p)
        self._shell32.SHChangeNotify.restype = None

    def __enter__(self):
        _check(self._ole32.CoInitializeEx(None, 2), "CoInitializeEx")  # apartment-threaded
        return self

    def __exit__(self, *_exc):
        self._ole32.CoUninitialize()

    def folder(self, folder_id) -> Path | None:
        text = ctypes.c_void_p()
        result = self._shell32.SHGetKnownFolderPath(
            ctypes.byref(_Guid.of(folder_id)), 0, None, ctypes.byref(text))
        try:
            return Path(ctypes.wstring_at(text.value)) if result >= 0 and text.value else None
        finally:
            self._ole32.CoTaskMemFree(text)

    def links(self) -> list[Path]:
        """Shortcuts on the desktop, in the Start menu and pinned to the taskbar."""
        found = []
        desktop = self.folder(_FOLDER_DESKTOP)
        if desktop is not None:
            found.extend(desktop.glob("*.lnk"))
        roaming = self.folder(_FOLDER_ROAMING)
        for root in (self.folder(_FOLDER_PROGRAMS),
                     roaming.joinpath(*_PINNED) if roaming is not None else None):
            if root is not None:
                found.extend(root.rglob("*.lnk"))
        return found

    def _open(self, path):
        link, file = ctypes.c_void_p(), ctypes.c_void_p()
        _check(self._ole32.CoCreateInstance(
            ctypes.byref(_Guid.of(_CLSID_SHELL_LINK)), None, 1,
            ctypes.byref(_Guid.of(_IID_SHELL_LINK_W)), ctypes.byref(link)), "CoCreateInstance")
        try:
            iid = _Guid.of(_IID_PERSIST_FILE)
            _check(_call(link, _QUERY_INTERFACE, (ctypes.c_void_p, ctypes.addressof(iid)),
                         (ctypes.c_void_p, ctypes.addressof(file))), "QueryInterface")
            _check(_call(file, _FILE_LOAD, (ctypes.c_wchar_p, str(path)),
                         (ctypes.c_uint32, _STGM_READWRITE)), "IPersistFile.Load")
        except OSError:
            self._close(link, file)
            raise
        return link, file

    @staticmethod
    def _close(*pointers):
        for pointer in pointers:
            if pointer.value:
                _call(pointer, _RELEASE)

    def read(self, path):
        """``(target, (icon path, icon index))`` of a shortcut."""
        link, file = self._open(path)
        try:
            text, index = ctypes.create_unicode_buffer(_TEXT), ctypes.c_int()
            address = ctypes.addressof(text)
            _check(_call(link, _LINK_GET_PATH, (ctypes.c_void_p, address), (ctypes.c_int, _TEXT),
                         (ctypes.c_void_p, None), (ctypes.c_uint32, 0)), "IShellLink.GetPath")
            target, text.value = text.value, ""
            _check(_call(link, _LINK_GET_ICON, (ctypes.c_void_p, address), (ctypes.c_int, _TEXT),
                         (ctypes.c_void_p, ctypes.addressof(index))), "IShellLink.GetIconLocation")
            return target, (text.value, index.value)
        finally:
            self._close(file, link)

    def write_icon(self, path, icon: str, index: int) -> None:
        link, file = self._open(path)
        try:
            _check(_call(link, _LINK_SET_ICON, (ctypes.c_wchar_p, str(icon)),
                         (ctypes.c_int, index)), "IShellLink.SetIconLocation")
            _check(_call(file, _FILE_SAVE, (ctypes.c_wchar_p, str(path)),
                         (ctypes.c_int, 1)), "IPersistFile.Save")
        finally:
            self._close(file, link)
        self._shell32.SHChangeNotify(_SHCNE_UPDATEITEM, _SHCNF_PATHW, str(path), None)


def _sync(theme: str) -> None:
    from .theme_choice import THEME_IDS

    icons = {name: app_shortcut_icon_path(name) for name in THEME_IDS}
    wanted = icons[theme]
    if wanted is not None and not wanted.is_file():
        _LOGGER.warning("shortcut icon file is missing: %s", wanted)
        return
    with _Shell() as shell:
        changed = sync_shortcuts(
            shell, shell.links(), program_paths(sys.executable),
            [str(icon) for icon in icons.values() if icon is not None],
            str(wanted) if wanted is not None else None)
    _LOGGER.info("shortcut icons for theme %s: %d updated", theme, changed)


def _work() -> None:
    """Apply the latest requested theme, so quick switches cannot finish out of order."""
    global _wanted, _running
    while True:
        with _lock:
            theme, _wanted = _wanted, None
            if theme is None:
                _running = False
                return
        try:
            _sync(theme)
        except (OSError, AttributeError):
            # Missing shell API or folder access. The program itself is unaffected.
            _LOGGER.exception("shortcut icons could not be updated")


def request_sync(theme: str) -> bool:
    """Update shortcuts in the background. Installed Windows builds only."""
    global _wanted, _running
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return False
    with _lock:
        _wanted = theme
        if _running:
            return True
        _running = True
    # Not a daemon: closing the program must not cut a shortcut write short.
    threading.Thread(target=_work, name="shortcut-icons").start()
    return True
