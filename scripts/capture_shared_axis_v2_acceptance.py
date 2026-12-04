#!/usr/bin/env python3
"""Cocoa acceptance shots for spec 2026-12-04 shared-axis v2 (Plan T7 step 2).

Usage: .venv/bin/python scripts/capture_shared_axis_v2_acceptance.py <out-dir> [w04.mf4]
Real machine only (no QT_QPA_PLATFORM=offscreen) for visual evidence.

Loads an anonymous C1-style MF4 (1 kHz steering torque recorded 0.5 s with a
single spike, 100 Hz motor speed recorded 10 s) through the real import
subprocess, then shoots: import warning toast, stats strip (measured points
only), and the dual cursor over an interval with / without measured points.
"""
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from probe_aa_ink_budget import _qapp, _wait_window_exposed  # noqa: E402

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
w04 = sys.argv[2] if len(sys.argv) > 2 else None
app = _qapp()

from tests._helpers.mf4_factory import write_signal_groups_mf4  # noqa: E402

t_slow = np.arange(0, 10.0001, 0.01)
t_fast = np.arange(0, 0.5, 0.001)
torque = 2.0 * np.sin(2 * np.pi * 3 * t_fast)
torque[123] = 50.0  # the spike v1 interpolated away
c1 = write_signal_groups_mf4(Path(tempfile.mkdtemp()) / "c1-anonymous.mf4", [
    [("Motor Speed", 800 + 300 * np.sin(2 * np.pi * 0.2 * t_slow), t_slow, "rpm")],
    [("Steering Torque", torque, t_fast, "Nm")],
])

from mf4_analyzer.ui.main_window import MainWindow  # noqa: E402

window = MainWindow()
window.resize(1500, 900)
window.show()
_wait_window_exposed(app, window)
# The default shared-axis import is what this acceptance is about. The dev
# machine may have「多采样率（仅 MF4）」on; switch it off for this window only
# (instance attribute, the saved preference is not touched).
window.navigator.mf4_multirate_enabled = lambda: False
toasts = []
_orig_toast = window.toast


def _toast(msg, level="info"):
    toasts.append((level, msg))
    return _orig_toast(msg, level)


window.toast = _toast


def pump(seconds=0.3):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def shot(name):
    pump()
    window.grab().save(str(out / name))
    print("saved", name)


def load(path):
    window._load_one(str(path))
    deadline = time.time() + 60
    while window._imports.busy and time.time() < deadline:
        pump(0.05)
    pump(0.4)
    fid = list(window.files)[-1]
    fd = window.files[fid]
    assert not getattr(fd, "is_native", False), "expected the shared-axis import"
    return fid, fd


fid, fd = load(c1)
for level, msg in toasts:
    print(f"toast[{level}]: {msg}")
shot("V1-import-warning-toast.png")

window.channel_list.set_checked_channels([(fid, "Steering Torque"), (fid, "Motor Speed")])
window.plot_time()
pump(0.8)
origin = fd.sample_origin_for("Steering Torque")
print("origin kind:", origin.kind, "measured:", 0 if origin.slots is None else origin.slots.size)
values = np.asarray(fd.data["Steering Torque"], dtype=float)
print("spike on axis as measured point:", 50.0 in values[origin.measured_slots()])
strip = window.chart_stack.stats_strip
print("stats strip:", {k: v for k, v in window._build_time_statistics(
    [(fid, "Steering Torque", "#000")], False, 0, 0).items()})
shot("V2-stats-strip-measured-only.png")

canvas = window.chart_stack.canvas_time
window.chart_stack.set_cursor_mode_for_canvas(canvas, "dual")
canvas._cursor.restore_placement({"ax": 0.10, "bx": 0.15})
pump(0.4)
print("dual 0.10–0.15:", [(c.identity, c.min_value, c.max_value, c.diagnostic)
                         for c in canvas.evaluate_dual_cursor(0.10, 0.15)])
shot("V3-dual-cursor-with-measured-points.png")
canvas._cursor.restore_placement({"ax": 0.6, "bx": 0.605})
pump(0.4)
print("dual 0.6–0.605:", [(c.identity, c.min_value, c.max_value, c.diagnostic)
                         for c in canvas.evaluate_dual_cursor(0.6, 0.605)])
shot("V4-dual-cursor-no-measured-points.png")
window.chart_stack.set_cursor_mode_for_canvas(canvas, "off")

if w04:
    toasts.clear()
    fid2, fd2 = load(w04)
    for level, msg in toasts:
        print(f"W04 toast[{level}]: {msg}")
    shot("V5-w04-import-warning-toast.png")

window.close()
pump(1.0)  # let the import prewarm worker finish before the interpreter exits
