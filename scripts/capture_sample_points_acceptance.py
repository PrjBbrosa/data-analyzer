#!/usr/bin/env python3
"""Cocoa acceptance shots for spec 2026-12-04 A1-A6 (anonymous synthetic MF4).

Usage: .venv/bin/python scripts/capture_sample_points_acceptance.py <out-dir>
Real machine only (no QT_QPA_PLATFORM=offscreen) for visual evidence.
"""
import sys, time, tempfile
from pathlib import Path
from types import SimpleNamespace
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from probe_aa_ink_budget import _qapp, _wait_window_exposed
from PyQt5.QtCore import QPointF
from asammdf import MDF, Signal

out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
app = _qapp()
tmp = Path(tempfile.mkdtemp()) / "anonymous-multirate.mf4"
mdf = MDF(version="4.10")
t1 = np.arange(0, 4, 1/1000.0)
inv = np.zeros(t1.size, dtype=np.uint8); inv[1520:1540] = 1
mdf.append([Signal(samples=20*np.sin(2*np.pi*1.5*t1), timestamps=t1, name="Steering Torque", unit="Nm", invalidation_bits=inv)])
t2 = np.arange(0, 4, 1/100.0)
mdf.append([Signal(samples=800+300*np.sin(2*np.pi*0.5*t2), timestamps=t2, name="Motor Speed", unit="rpm")])
t3 = np.concatenate([np.arange(0, 2, 1/50.0), np.arange(1.5, 4, 1/50.0)])   # clock reset
mdf.append([Signal(samples=np.concatenate([np.full(100, 2.0), np.full(125, 3.0)]) + 0.2*np.sin(t3*9), timestamps=t3, name="Motor Torque", unit="Nm")])
mdf.save(str(tmp), overwrite=True); mdf.close()

from mf4_analyzer.io.loader import DataLoader
from mf4_analyzer.ui.main_window.window import MainWindow
from mf4_analyzer.ui.chart_stack import ChartStack
from mf4_analyzer.ui.time_xaxis import CustomXAxisSpec
fd = DataLoader.load_mf4_native(str(tmp))
host = SimpleNamespace(channel_list=SimpleNamespace(get_file_data=lambda k: fd if k == "f0" else None, checked_axis_groups=lambda: {}),
                       files={"f0": fd}, _active_time_curve_bindings=lambda view_idx=None: [], _custom_xaxis_spec=CustomXAxisSpec(), navigator_order=None)
built = MainWindow._build_time_plot_data(host, checked=[("f0", n, c) for n, c in (("Steering Torque", "#1769e0"), ("Motor Speed", "#00a67d"), ("Motor Torque", "#ff5a0a"))], range_enabled=False)
stack = ChartStack(); stack.resize(1400, 820); stack.show(); _wait_window_exposed(app, stack)
canvas = stack.canvas_time
canvas.plot_channels(built.rows, mode="subplot"); app.processEvents()
def shot(name):
    for _ in range(4): app.processEvents(); time.sleep(0.03)
    stack.grab().save(str(out / name)); print("saved", name)
def zoom(lo, hi):
    canvas._primary_xaxis_ax.set_xlim(lo, hi); app.processEvents(); canvas._flush_pending_refresh(); app.processEvents()
shot("A1-full-view.png")
zoom(1.42, 1.62); shot("A1-A2-zoom-invalid-run.png")
zoom(1.40, 2.15); shot("A2-zoom-clock-reset.png")
zoom(1.45, 1.60)
stack.set_cursor_mode_for_canvas(canvas, "single"); app.processEvents()

handle = next(p[0] for ck, n, p in canvas._channel_lines.composite_items() if "Motor Speed" in str(n))
lo, hi = handle.view_box.viewRange()[1]
pos = canvas._glw.mapFromScene(handle.view_box.mapViewToScene(QPointF(1.5043, (lo+hi)/2)))
canvas._cursor._last_t = 0; canvas._cursor._handle_cursor_mouse_move(pos)
print("snapped x =", canvas._cursor._cursor_line_items[0].value())
shot("A4-A5-single-cursor-snapped.png")
stack.set_cursor_mode_for_canvas(canvas, "dual"); app.processEvents()
print("rings visible after dual:", any(m.isVisible() for m in canvas._cursor._native_sample_markers))
shot("A6-after-dual-flip.png")
stack.close(); fd.close_source()
