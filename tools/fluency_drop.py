"""Drop files on a window with real mouse input, the way Explorer does.

The driver keeps this running and writes one JSON line per drop:
  {"paths": [...], "x": X, "y": Y, "hover": SECONDS}
X Y are physical screen coordinates inside the target. A small topmost square
next to them is the drag source. "hover" is the time from leaving that square to
releasing the button. The answer is one JSON line:
  attempts   how often the button was pressed on the square
  misses     what was under the pointer when a press did not start a drag
  released   release time in seconds since the epoch; absent if nothing was dropped
  accepted   whether the target took the files
  returned   False if the target did not answer; then start a new process

The pointer only leaves the square after the drag has begun. A press that never
arrives is therefore released on the square itself, drops nothing, and is safe
to repeat once.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
import json
import sys
import threading
import time

from PyQt5.QtCore import QMimeData, QObject, Qt, QUrl, pyqtSignal
from PyQt5.QtGui import QDrag
from PyQt5.QtWidgets import QApplication, QLabel

user32 = ctypes.WinDLL("user32", use_last_error=True)
ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
user32.WindowFromPoint.restype = wt.HWND
user32.WindowFromPoint.argtypes = [wt.POINT]
user32.GetForegroundWindow.restype = wt.HWND
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]


class Source(QLabel):
    def __init__(self):
        super().__init__("文件")
        self.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAlignment(Qt.AlignCenter)
        self.setFixedSize(48, 48)
        self.paths = []
        self.armed = False
        self.accepted = False
        self.started = threading.Event()
        self.returned = threading.Event()

    def mousePressEvent(self, _event):
        if not self.armed:  # A press that arrived after we gave up on it.
            return
        self.armed = False
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(path) for path in self.paths])
        drag = QDrag(self)
        drag.setMimeData(data)
        self.started.set()
        self.accepted = drag.exec_(Qt.CopyAction) == Qt.CopyAction
        self.returned.set()


def describe(handle):
    owner = wt.DWORD()
    user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
    name = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(handle, name, len(name))
    return {"pid": owner.value, "class": name.value}


def drop(source, handle, x, y, hover):
    result = {"attempts": 0, "misses": []}
    for _ in range(2):
        result["attempts"] += 1
        user32.SetWindowPos(wt.HWND(handle), wt.HWND(-1), x-200, y-200, 0, 0, 0x0041)  # NOSIZE, SHOW
        rect = wt.RECT()
        user32.GetWindowRect(wt.HWND(handle), ctypes.byref(rect))
        left, top = (rect.left+rect.right)//2, (rect.top+rect.bottom)//2
        user32.SetCursorPos(left, top)
        time.sleep(.1)
        pressed = user32.WindowFromPoint(wt.POINT(left, top)) == handle
        if pressed:
            source.armed = True
            user32.mouse_event(2, 0, 0, 0, 0)
            if source.started.wait(1):
                break
            source.armed = False
        cursor = wt.POINT()
        user32.GetCursorPos(ctypes.byref(cursor))
        result["misses"].append({
            "pressed": pressed, "pointer_moved": (cursor.x, cursor.y) != (left, top),
            "button_down": bool(user32.GetAsyncKeyState(1) & 0x8000),
            "under_pointer": describe(user32.WindowFromPoint(cursor)),
            "foreground": describe(user32.GetForegroundWindow())})
        if pressed:
            user32.mouse_event(4, 0, 0, 0, 0)
        time.sleep(.4)
        if source.started.is_set():  # It arrived in the last moment and ended on the square.
            source.returned.wait(5)
            source.started.clear()
            source.returned.clear()
    else:
        return result
    try:
        time.sleep(.08)
        for step in range(1, 11):
            user32.SetCursorPos(left+(x-left)*step//10, top+(y-top)*step//10)
            if step == 4:
                entered = time.perf_counter()
            time.sleep(.012)
        while time.perf_counter()-entered < hover:
            # OLE reports movement only, so keep the pointer alive.
            user32.mouse_event(1, 1, 0, 0, 0)
            time.sleep(.02)
            user32.mouse_event(1, -1 & 0xFFFFFFFF, 0, 0, 0)
            time.sleep(.02)
    finally:
        result["released"] = time.time()
        user32.mouse_event(4, 0, 0, 0, 0)
    result["returned"] = source.returned.wait(30)
    result["accepted"] = source.accepted
    return result


class Server(QObject):
    prepare = pyqtSignal(object)
    done = pyqtSignal()

    def __init__(self, source):
        super().__init__()
        self.source = source
        self.ready = threading.Event()
        self.prepare.connect(self.show_source)
        self.done.connect(source.hide)

    def show_source(self, paths):
        source = self.source
        source.paths, source.accepted = paths, False
        source.started.clear()
        source.returned.clear()
        source.show()
        self.ready.set()

    def serve(self):
        for line in sys.stdin:
            request = json.loads(line)
            self.ready.clear()
            self.prepare.emit(request["paths"])
            self.ready.wait(10)
            result = drop(self.source, self.handle, request["x"], request["y"], request["hover"])
            self.done.emit()
            print(json.dumps(result), flush=True)
        QApplication.quit()


def main():
    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    source = Source()
    server = Server(source)
    server.handle = int(source.winId())
    print(json.dumps({"ready": True}), flush=True)
    threading.Thread(target=server.serve, daemon=True).start()
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
