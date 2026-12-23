"""Replayable graphite-theme sample scenes with data (plan T2.6, replayed in T7).

Builds the real MainWindow, loads two synthetic EPS sources that share a
channel name, and captures:

* ``time-overlay``  three overlaid curves (two same-named channels from
  different sources + motor torque), dual cursor, readout pill and one pinned
  cursor;
* ``fft``           the FFT page after a real computation, with 打开, the one
  filled primary action, a checked box and a focused input;
* component states: combo popup with a selected item, PillSwitch on/off/
  disabled, primary action enabled/disabled, motion on/off.

Then it samples named regions (solid interior pixels, not anti-aliased edges)
and writes ``manifest.json`` with PNG hashes, region colors and geometry.

The theme comes from ``TRACELAB_THEME`` exactly like a real start. Run once
per theme with the same platform, font and DPR, then compare::

    TRACELAB_THEME=precision_light .venv/bin/python scripts/probe_theme_sample.py --output-dir /tmp/s-light
    TRACELAB_THEME=graphite        .venv/bin/python scripts/probe_theme_sample.py --output-dir /tmp/s-graphite

Default platform is offscreen (layout draft only); pass ``--cocoa`` for a real
macOS render. Spec: docs/analyzer/specs/2026-12-13-graphite-dark-theme-spec.md.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
WINDOW_SIZE = (1440, 900)
# Explicit sample data colors for graphite (spec §3.3 curve anchors). The
# real per-source mapping lands in T6b; light keeps its palette defaults.
GRAPHITE_SAMPLE_CURVES = ("#8FB3D9", "#D9A066", "#8CBF8C")


def _parse():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--cocoa", action="store_true", help="render on the real macOS platform")
    return parser.parse_args()


def main() -> int:
    args = _parse()
    if not args.cocoa:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("TMPDIR", "/tmp")
    os.environ.setdefault("MPLCONFIGDIR", "/tmp")
    sys.path.insert(0, str(REPO))
    sys.path.insert(0, str(REPO / "scripts"))
    out = args.output_dir.expanduser()
    if (REPO / "docs") in out.resolve().parents:
        raise SystemExit("write samples outside docs/")
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="theme_sample_"))

    import numpy as np
    from PyQt5.QtCore import QSize, Qt
    from PyQt5.QtGui import QColor
    from PyQt5.QtWidgets import QApplication, QCheckBox, QComboBox, QLineEdit, QPushButton, QWidget

    from capture_qss_offscreen_baseline import (
        _disable_qt_chrome_noise, _isolate_qsettings, _plot_pixels,
        _scene_item_rect, _stop_timers_and_animations, _visible_widgets,
    )

    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    _disable_qt_chrome_noise(app)
    _isolate_qsettings(tmp)

    from mf4_analyzer.theme_choice import active_theme_name
    from mf4_analyzer.ui_kit.fonts import setup_chinese_font
    from mf4_analyzer.ui_kit.stylesheet import load_stylesheet
    from mf4_analyzer.ui.pg_canvas.fonts import apply_global_chart_font

    theme = active_theme_name()
    setup_chinese_font()
    apply_global_chart_font(app)
    load_stylesheet(app)

    from tests._helpers.mf4_factory import write_signal_groups_mf4
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.data_color import display_data_color
    from mf4_analyzer.ui.pinned_cursor_state import empty_collection, next_record
    from mf4_analyzer.ui.widgets.pill_switch import PillSwitch
    from mf4_analyzer.ui_kit.control_style import set_control_role
    from mf4_analyzer.ui_kit.motion import POLICY_LIGHT
    from mf4_analyzer.ui_kit.themes.active import PLOT_COLORS

    def pump(seconds=0.25):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)

    shots, regions = [], {}

    def shot(widget, name):
        _stop_timers_and_animations(widget)
        pump(0.3)
        pixmap = widget.grab()
        path = out / f"{name}.png"
        pixmap.save(str(path), "PNG")
        shots.append({"name": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                      "size": [pixmap.width(), pixmap.height()], "dpr": pixmap.devicePixelRatio(),
                      "widgets": _visible_widgets(widget, pixmap.devicePixelRatio()),
                      "content": _plot_pixels(widget, pixmap.devicePixelRatio())})
        print("[shot]", path.name)
        return pixmap.toImage()

    def sample(image, root, widget, name, *, fx=0.5, fy=0.5, dx=None, dy=None):
        """Color at a solid interior point of ``widget`` in ``root``'s grab."""
        if widget is None or not widget.isVisible():
            regions[name] = None
            return
        local_x = dx if dx is not None else widget.width() * fx
        local_y = dy if dy is not None else widget.height() * fy
        point = widget.mapTo(root, widget.rect().topLeft())
        dpr = image.devicePixelRatio() or 1.0
        x, y = int((point.x() + local_x) * dpr), int((point.y() + local_y) * dpr)
        regions[name] = {"color": image.pixelColor(x, y).name(), "at": [x, y],
                         "geometry": [point.x(), point.y(), widget.width(), widget.height()]}

    # --- data: two sources share 方向盘扭矩; A also has 电机扭矩/电机转速 ----------
    t = np.arange(0.0, 4.0, 0.001)
    torque_a = 3.0 * np.sin(2 * np.pi * 1.5 * t) + 0.4 * np.sin(2 * np.pi * 37 * t)
    torque_b = 2.4 * np.sin(2 * np.pi * 1.5 * t + 0.6) + 0.3 * np.sin(2 * np.pi * 41 * t)
    motor_torque = 1.8 * np.sin(2 * np.pi * 1.5 * t - 0.4) + 0.2 * np.sin(2 * np.pi * 120 * t)
    motor_speed = 1500 + 400 * np.sin(2 * np.pi * 0.25 * t)
    path_a = write_signal_groups_mf4(tmp / "eps-run-a.mf4", [[
        ("SteeringWheelTorque", torque_a, t, "Nm"), ("MotorTorque", motor_torque, t, "Nm"),
        ("MotorSpeed", motor_speed, t, "rpm"),
    ]])
    path_b = write_signal_groups_mf4(tmp / "eps-run-b.mf4", [[
        ("SteeringWheelTorque", torque_b, t, "Nm"),
    ]])

    window = MainWindow()
    window.resize(*WINDOW_SIZE)
    window.setFixedSize(QSize(*WINDOW_SIZE))
    window.show()
    pump(0.6)
    window.navigator.mf4_multirate_enabled = lambda: False

    def load(path):
        window._load_one(str(path))
        deadline = time.time() + 60
        while window._imports.busy and time.time() < deadline:
            pump(0.05)
        pump(0.4)
        return list(window.files)[-1]

    fid_a = load(path_a)
    fid_b = load(path_b)
    keys = [(fid_a, "SteeringWheelTorque"), (fid_b, "SteeringWheelTorque"), (fid_a, "MotorTorque")]
    if theme == "graphite":
        window.navigator.set_channel_colors(dict(zip(keys, GRAPHITE_SAMPLE_CURVES)))
    window.channel_list.set_checked_channels(keys)
    stack = window.chart_stack
    canvas = stack.canvas_time
    stack.set_plot_mode_for_canvas(canvas, "overlay")
    window.plot_time()
    pump(0.8)
    stack.set_cursor_mode_for_canvas(canvas, "dual")
    canvas._cursor.restore_placement({"ax": 1.10, "bx": 1.45})
    collection, _ = next_record(empty_collection(), {
        "mode": "single", "domain": "time", "x_unit": "s", "x": 2.60,
        "bindings": [{"fid": fid_a, "channel": "SteeringWheelTorque"}],
    })
    stack.set_pinned_cursors_for_canvas(canvas, collection)
    pump(0.3)
    for record in stack.pinned_cursors_for_canvas(canvas).records:
        stack._pinned_cursors.toggle_record_panel(canvas, record.record_id)
    pump(0.6)
    image = shot(window, "time-overlay")
    if theme == "graphite":
        bounds = _scene_item_rect(window, canvas._glw, canvas._x_master_handle.view_box,
                                  image.devicePixelRatio())
        if bounds:
            inks = [display_data_color(color) for color in GRAPHITE_SAMPLE_CURVES]
            inks.extend(PLOT_COLORS[key] for key in ("PLOT_AXIS_LINE", "PLOT_CURSOR_A", "PLOT_CURSOR_B"))
            shots[-1]["content"].append({
                "rect": bounds,
                "rgb": [QColor(color).getRgb()[:3] for color in inks],
                "background_rgb": QColor(PLOT_COLORS["PLOT_BG"]).getRgb()[:3],
                "reason": "display-mapped sample curve colors inside the plot data bounds",
            })
    sample(image, window, window, "window", dx=4, dy=window.height() - 4)
    sample(image, window, window.toolbar, "toolbar", dx=window.toolbar.width() * 0.62, dy=6)
    sample(image, window, window.toolbar.btn_add, "open_button", fx=0.15)
    sample(image, window, window.channel_list, "channel_tree", fx=0.5, fy=0.92)
    sample(image, window, canvas, "plot_area", fx=0.5, fy=0.12)
    sample(image, window, window.inspector, "inspector", fx=0.5, fy=0.97)
    sample(image, window, stack._pill, "cursor_pill", dx=6, dy=6)

    # --- FFT page: real computation, primary action, checkbox, focus ----------
    window.toolbar._set_mode("fft")
    pump(0.6)
    window._attach_files_to_active_context([fid_a, fid_b])
    pump(0.3)
    window.navigator.set_checked_channels([(fid_a, "SteeringWheelTorque")])
    pump(0.3)
    fft_canvas = window.chart_stack.page_fft.pane_canvas(0)
    if not fft_canvas._time_curves:
        window._refresh_fft_time_preview()
        pump(0.3)
    window.do_fft()
    deadline = time.time() + 20
    while not fft_canvas.has_result() and time.time() < deadline:
        pump(0.1)
    if not fft_canvas.has_result():
        raise RuntimeError("theme sample FFT never produced a result")
    pump(0.6)
    ctx = window.inspector.fft_ctx
    ctx._axis_section.set_expanded(True)  # holds the check boxes
    pump(0.4)
    checks = [box for box in window.inspector.findChildren(QCheckBox) if box.isVisible()]
    if checks:
        checks[0].setChecked(True)
    edits = [w for w in window.inspector.findChildren(QLineEdit) if w.isVisible() and w.isEnabled()]
    if edits:
        edits[0].setFocus(Qt.TabFocusReason)
    pump(0.4)
    image = shot(window, "fft")
    sample(image, window, ctx.btn_fft, "primary_button", fx=0.15)
    sample(image, window, window.toolbar.btn_add, "open_button_fft", fx=0.15)
    sample(image, window, checks[0] if checks else None, "checkbox_checked", dx=8, dy=checks[0].height() / 2 if checks else 0)
    sample(image, window, window.chart_stack, "fft_plot_area", fx=0.5, fy=0.2)

    # --- component states ------------------------------------------------------
    host = QWidget()
    host.setObjectName("themeSampleStates")
    host.resize(420, 120)
    switches = [PillSwitch(host) for _ in range(3)]
    for index, switch in enumerate(switches):
        switch.move(16 + index * 60, 16)
    switches[0].setChecked(True)
    switches[2].setChecked(True)
    switches[2].setEnabled(False)
    primary, disabled = QPushButton("计算", host), QPushButton("计算", host)
    for index, button in enumerate((primary, disabled)):
        set_control_role(button, "primary")
        button.setGeometry(220 + index * 96, 12, 88, 36)
    disabled.setEnabled(False)
    combo = QComboBox(host)
    combo.addItems(["自动", "hanning", "hamming", "flattop"])
    combo.setGeometry(16, 64, 160, 32)
    host.show()
    pump(0.4)
    image = shot(host, "states")
    sample(image, host, switches[0], "switch_on_track", dx=8, dy=12)
    sample(image, host, switches[0], "switch_on_knob", dx=32, dy=12)
    sample(image, host, switches[1], "switch_off_track", dx=34, dy=12)
    sample(image, host, primary, "primary_enabled", fx=0.12)
    sample(image, host, disabled, "primary_disabled", fx=0.12)
    combo.setCurrentIndex(1)
    combo.showPopup()
    pump(0.5)
    view = combo.view()
    popup = shot(view.window(), "combo-popup")
    rect = view.visualRect(view.model().index(1, 0))
    sample(popup, view.window(), view.viewport(), "combo_selected_item",
           dx=view.viewport().width() * 0.85, dy=rect.y() + rect.height() / 2)
    combo.hidePopup()
    pump(0.2)

    # --- motion on/off: one end state; the mid frame interpolates between
    # theme colors only (its hash is timing dependent and is not a baseline).
    moving, still = PillSwitch(host), PillSwitch(host)
    moving.set_motion_policy(POLICY_LIGHT)
    moving.move(196, 76)
    still.move(256, 76)
    for switch in (moving, still):
        switch.show()
    pump(0.3)
    moving.setChecked(True)
    still.setChecked(True)
    app.processEvents()
    time.sleep(0.07)
    app.processEvents()
    mid = host.grab()
    mid_path = out / "motion-mid.png"
    mid.save(str(mid_path), "PNG")
    shots.append({"name": mid_path.name, "sha256": None, "size": [mid.width(), mid.height()],
                  "dpr": mid.devicePixelRatio(), "note": "timing dependent"})
    sample(mid.toImage(), host, moving, "motion_on_track_mid", dx=8, dy=12)
    pump(0.6)
    image = shot(host, "motion-end")
    sample(image, host, moving, "motion_on_track_end", dx=8, dy=12)
    sample(image, host, still, "motion_off_track_end", dx=8, dy=12)
    sample(image, host, moving, "motion_on_knob_end", dx=32, dy=12)
    sample(image, host, still, "motion_off_knob_end", dx=32, dy=12)

    manifest = {
        "theme": theme,
        "platform": app.platformName(),
        "font": {"family": app.font().family(), "point_size": app.font().pointSizeF()},
        "window_size": list(WINDOW_SIZE),
        "sample_curves": list(GRAPHITE_SAMPLE_CURVES) if theme == "graphite" else "palette defaults",
        "shots": shots,
        "regions": regions,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8")
    print("[manifest]", out / "manifest.json", flush=True)
    # Closing MainWindow would prompt about the unsaved session; the probe is
    # done, so leave without running window teardown.
    os._exit(0)


if __name__ == "__main__":
    sys.exit(main())
