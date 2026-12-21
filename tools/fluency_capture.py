"""Sample a physical screen region and WM_NULL latency without touching focus.

The Windows driver owns DPI awareness, target selection and semantic checks.
A stable set of pixels alone cannot confirm that the requested view is ready.
"""
from __future__ import annotations

import ctypes as ct
import math
import sys
import threading
import time
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as wt

import numpy as np


class _BitmapInfoHeader(ct.Structure):
    _fields_ = [
        ("size", wt.DWORD), ("width", wt.LONG), ("height", wt.LONG),
        ("planes", wt.WORD), ("bits", wt.WORD), ("compression", wt.DWORD),
        ("size_image", wt.DWORD), ("x_res", wt.LONG), ("y_res", wt.LONG),
        ("colors", wt.DWORD), ("important", wt.DWORD),
    ]


@contextmanager
def _grid(box, *, size=128):
    """Capture BGR pixels. Pass size=None to retain native glyph geometry."""
    if sys.platform != "win32":
        raise OSError("Live foreground capture requires Windows")
    user = ct.WinDLL("user32", use_last_error=True)
    gdi = ct.WinDLL("gdi32", use_last_error=True)

    def api(dll, name, result, *args):
        fn = getattr(dll, name)
        fn.restype, fn.argtypes = result, args
        return fn

    def checked(value):
        if not value:
            raise ct.WinError(ct.get_last_error())
        return value

    get_dc = api(user, "GetDC", wt.HDC, wt.HWND)
    release_dc = api(user, "ReleaseDC", ct.c_int, wt.HWND, wt.HDC)
    create_dc = api(gdi, "CreateCompatibleDC", wt.HDC, wt.HDC)
    delete_dc = api(gdi, "DeleteDC", wt.BOOL, wt.HDC)
    delete = api(gdi, "DeleteObject", wt.BOOL, wt.HANDLE)
    select = api(gdi, "SelectObject", wt.HANDLE, wt.HDC, wt.HANDLE)
    set_mode = api(gdi, "SetStretchBltMode", ct.c_int, wt.HDC, ct.c_int)
    rect = (ct.c_int,) * 4
    stretch = api(gdi, "StretchBlt", wt.BOOL, wt.HDC, *rect, wt.HDC, *rect, wt.DWORD)
    dib = api(gdi, "CreateDIBSection", wt.HANDLE, wt.HDC, ct.c_void_p,
              wt.UINT, ct.POINTER(ct.c_void_p), wt.HANDLE, wt.DWORD)
    flush = api(gdi, "GdiFlush", wt.BOOL)
    send = api(user, "SendMessageTimeoutW", wt.LPARAM, wt.HWND, wt.UINT, wt.WPARAM,
               wt.LPARAM, wt.UINT, wt.UINT, ct.POINTER(ct.c_size_t))

    left, top, right, bottom = box
    width, height = (right - left, bottom - top) if size is None else (size, size)
    with ExitStack() as cleanup:
        screen = checked(get_dc(0))
        cleanup.callback(release_dc, 0, screen)
        memory = checked(create_dc(screen))
        cleanup.callback(delete_dc, memory)
        header = _BitmapInfoHeader(ct.sizeof(_BitmapInfoHeader), width, -height, 1, 32)
        bits = ct.c_void_p()
        bitmap = checked(dib(memory, ct.byref(header), 0, ct.byref(bits), 0, 0))
        cleanup.callback(delete, bitmap)
        old = checked(select(memory, bitmap))
        cleanup.callback(select, memory, old)
        checked(set_mode(memory, 3))  # COLORONCOLOR
        data = (ct.c_ubyte * (width * height * 4)).from_address(checked(bits.value))
        pixels = np.frombuffer(data, dtype=np.uint8).reshape(height, width, 4)

        def frame():
            checked(stretch(memory, 0, 0, width, height, screen, left, top,
                            right - left, bottom - top, 0x00CC0020))  # SRCCOPY
            checked(flush())
            return pixels[:, :, :3].copy()  # BGR, ignore unused alpha

        def ping(hwnd):
            out = ct.c_size_t()
            return bool(send(hwnd, 0, 0, 0, 2, 5000, ct.byref(out)))

        yield frame, ping


def _measure(initial, frames, times):
    def difference(a, b):
        delta = np.abs(np.subtract(a, b, dtype=np.int16))
        return int(np.count_nonzero(np.max(delta, axis=2) > 14))

    changed = difference(initial, frames[-1]) if frames else 0
    threshold = max(3, changed * 0.05)
    first = None
    streak = stable = 0
    for i, frame in enumerate(frames):
        streak = streak + 1 if difference(frame, initial) > threshold else 0
        if streak == 3:
            first = times[i - 2]
            break
    if changed > threshold:
        for frame in reversed(frames):
            if difference(frame, frames[-1]) > threshold:
                break
            stable += 1
    elapsed = times[-stable] if stable >= 3 else None
    gaps = np.diff(times)
    return {
        "ms": elapsed, "first_ms": first, "changed": changed, "stable_frames": stable,
        "samples": len(times), "window_ms": times[-1] if times else 0,
        "sample_p95_ms": float(np.percentile(gaps, 95)) if gaps.size else None,
        "sample_max_ms": float(gaps.max()) if gaps.size else None,
    }


def capture(hwnd: int, box: tuple[int, int, int, int], trigger, seconds: float) -> dict:
    """Call trigger once and sample until the observation window ends."""
    if not hwnd or not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("Expected a target HWND and positive duration")
    if box[0] >= box[2] or box[1] >= box[3]:
        raise ValueError("Expected physical left, top, right, bottom")
    frames, times, pings = [], [], []
    stop = threading.Event()
    clock = time.perf_counter
    with _grid(box) as (frame, ping):
        def heartbeat():
            while not stop.is_set():
                t = clock()
                ok = ping(hwnd)
                pings.append((t, (clock() - t) * 1000, ok))
                stop.wait(0.008)

        initial = frame()
        thread = threading.Thread(target=heartbeat, daemon=True)
        thread.start()
        try:
            start = clock()
            trigger()
            while clock() - start < seconds:
                frames.append(frame())
                times.append((clock() - start) * 1000)
                time.sleep(0.007)
        finally:
            stop.set()
            thread.join(5.1)
    if thread.is_alive():
        raise TimeoutError("Foreground heartbeat did not stop")
    durations = [ms for t, ms, _ in pings if t >= start]
    return {
        **_measure(initial, frames, times), "clock": "perf_counter",
        "ping_ms": durations, "maxping_ms": max(durations, default=None),
        "timeouts": sum(not ok for t, _, ok in pings if t >= start),
    }
