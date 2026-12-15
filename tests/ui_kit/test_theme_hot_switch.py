"""Exercise real theme changes in fresh Qt processes."""
from pathlib import Path
import os
import subprocess
import sys

import pytest


@pytest.mark.parametrize("initial", ["precision_light", "graphite"])
def test_hot_switch_is_reversible_without_replotting(initial, tmp_path):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", TRACELAB_THEME=initial,
               PYTHONPATH=str(Path(__file__).resolve().parents[2]))
    result = subprocess.run([sys.executable, __file__, str(tmp_path)], env=env,
                            capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr


def _run(root):
    import hashlib
    from time import monotonic, sleep
    from unittest.mock import patch

    import numpy as np
    from PyQt5.QtCore import QPoint
    from PyQt5.QtGui import QPalette
    from PyQt5.QtWidgets import QApplication, QComboBox, QMenu, QToolButton

    from mf4_analyzer import theme_choice
    from mf4_analyzer.ui.data_color import display_data_color, stored_curve_color
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.ultraview_state import PreviewMeta, UltraViewRef
    from mf4_analyzer.ui_kit.combo_popup_shell import prepare_combo_popup
    from mf4_analyzer.ui_kit.icons import QSS_ICON_KEYS
    from mf4_analyzer.ui_kit.motion import POLICY_OFF
    from mf4_analyzer.ui_kit.stylesheet import load_stylesheet, read_qss_template, render_application_qss
    from mf4_analyzer.ui_kit.theme_runtime import switch_theme
    from mf4_analyzer.ui_kit.themes.active import decorative_effects, theme_id
    from scripts.capture_qss_offscreen_baseline import _isolate_qsettings
    from scripts.probe_ui_chrome import _host_cockpit

    app = QApplication([])
    app.setStyle("Fusion")
    _isolate_qsettings(root)
    fusion = QPalette(app.palette())
    load_stylesheet(app)

    window = MainWindow()
    window.resize(1260, 810)
    window.show()
    window.toolbar.set_motion_policy(POLICY_OFF)
    time = np.arange(400) / 100
    for index in range(2):
        path = root / f"source-{index}.csv"
        np.savetxt(path, np.column_stack((time, np.sin(time + index))), delimiter=",",
                   header="time,Torque", comments="")
        window._load_one(str(path))
        deadline = monotonic() + 20
        while window._imports.busy and monotonic() < deadline:
            app.processEvents()
            sleep(0.01)
        assert not window._imports.busy

    keys = [(fid, "Torque") for fid in window.files]
    assert len(keys) == 2
    window.channel_list.set_checked_channels(keys)
    stack = window.chart_stack
    canvas = stack.canvas_time
    stack.set_plot_mode_for_canvas(canvas, "overlay")
    window.plot_time()
    app.processEvents()
    canvas.restore_visible_xlim((0.4, 2.8))
    stack.set_cursor_mode_for_canvas(canvas, "dual")
    canvas.restore_cursor_placement({"ax": 0.7, "bx": 1.9})
    from mf4_analyzer.ui.pinned_cursor_state import empty_collection, next_record
    pinned, _ = next_record(empty_collection(), {
        "mode": "single", "domain": "time", "x_unit": "s", "x": 1.2,
        "bindings": [{"fid": keys[0][0], "channel": "Torque"}],
    })
    stack.set_pinned_cursors_for_canvas(canvas, pinned)
    ref = UltraViewRef("time", str(window.view_manager.get(0).view_id))
    window._ultraview.add_from_source_tab(ref.section, ref.view_id)
    window.open_ultraview()
    app.processEvents()
    assert window._ultraview.store.publish(ref, canvas.grab().toImage(), digest="old",
                                           meta=PreviewMeta(ref=ref, title="Torque"))
    cockpit = _host_cockpit(root)
    cockpit.show()
    app.processEvents()

    combo = QComboBox(window)
    combo.addItems(("First", "Second"))
    prepare_combo_popup(combo)
    from mf4_analyzer.ui.drawers.batch.sheet import BatchSheet
    batch = BatchSheet(window, files={})
    initial = theme_id()
    other = "graphite" if initial == "precision_light" else "precision_light"
    button = window.findChild(QToolButton, "toolbarThemeToggle")
    bounds = canvas.get_visible_xlim(), canvas.get_visible_ylims()
    cursor = canvas.snapshot_cursor_placement()
    aa = canvas._quality.aa_on
    checked = window.channel_list.get_checked_channels()
    dirty = window._project_dirty.is_dirty
    original_qss = app.styleSheet()
    original_palette = QPalette(app.palette())
    pen_items = [line.plot_data_item for _, _, (_, line) in canvas._channel_lines.composite_items()]
    assert len(pen_items) == 2
    stored = [stored_curve_color(item) for item in pen_items]
    assert all(stored)

    menu = QMenu(window)
    menu.addAction("temporary")
    menu.popup(window.mapToGlobal(QPoint(30, 30)))
    app.processEvents()
    assert menu.isVisible()

    real_refresh = window.toolbar.refresh_theme
    nested = []

    from PyQt5.QtCore import Qt
    from mf4_analyzer.ui_kit import theme_toggle
    progress = []
    real_set_progress = theme_toggle._ThemeVeil.set_progress

    def record_progress(veil, fraction):
        cursor = QApplication.overrideCursor()
        progress.append((veil.message, fraction, cursor.shape() if cursor else None))
        real_set_progress(veil, fraction)

    def refresh_with_nested_request():
        nested.append(switch_theme(app, initial))
        real_refresh()

    with (patch.object(app, "processEvents", side_effect=AssertionError("nested event loop")),
          patch.object(QApplication, "processEvents", side_effect=AssertionError("nested event loop")),
          patch.object(canvas, "_refresh_visible_data", side_effect=AssertionError("replot")),
          patch.object(window.toolbar, "refresh_theme", refresh_with_nested_request),
          patch.object(theme_toggle._ThemeVeil, "set_progress", record_progress)):
        button.click()
        assert nested == [None]
        # The veil reports the whole switch, monotonically, under a wait
        # cursor, including from inside the single setStyleSheet call.
        assert {message for message, _, _ in progress} == {theme_toggle.switching_message(other)}
        fractions = [fraction for _, fraction, _ in progress]
        assert fractions == sorted(fractions) and fractions[0] <= 0.1 and fractions[-1] == 1.0
        from mf4_analyzer.ui_kit.theme_runtime import _SHEET_END, _SHEET_START
        assert any(_SHEET_START < fraction < _SHEET_END for fraction in fractions), fractions
        assert {shape for _, _, shape in progress} == {Qt.WaitCursor}
        assert QApplication.overrideCursor() is None
        assert not menu.isVisible()
        assert theme_id() == other
        assert theme_choice.read_theme_preference() == other
        assert window._ultraview.store.get(ref) is None
        assert cockpit.isVisible()
        cold_combo = QComboBox(window)
        cold_combo.addItems(("First", "Second"))
        prepare_combo_popup(cold_combo)
        assert combo.view().styleSheet() == cold_combo.view().styleSheet()
        assert combo.view().viewport().palette() == cold_combo.view().viewport().palette()
        cold_batch = BatchSheet(window, files={})
        for attr in ("_input_scroll", "_analysis_scroll", "_output_scroll"):
            assert getattr(batch, attr).styleSheet() == getattr(cold_batch, attr).styleSheet()
        cold_batch.deleteLater()
        cold_combo.deleteLater()
        # The import notice shadow exists only where decorative effects are on.
        assert (window._import_notice.graphicsEffect() is not None) == decorative_effects()
        assert [stored_curve_color(item) for item in pen_items] == stored
        for item, color in zip(pen_items, stored):
            assert item.opts["pen"].color().name().lower() == display_data_color(color).lower()
        assert canvas.get_visible_xlim() == bounds[0]
        assert canvas.get_visible_ylims() == bounds[1]
        assert canvas.snapshot_cursor_placement() == cursor
        assert stack.pinned_cursors_for_canvas(canvas) == pinned
        assert canvas._quality.aa_on == aa
        assert canvas._quality.timer.interval() == 150
        assert window.channel_list.get_checked_channels() == checked
        assert window._project_dirty.is_dirty == dirty
        button.click()

    assert theme_id() == initial
    assert theme_choice.startup_theme_name() == initial
    assert theme_choice.read_theme_preference() == initial
    assert app.palette() == original_palette
    assert app.styleSheet() == original_qss
    assert window._ultraview_sheet.isVisible()
    assert (window._import_notice.graphicsEffect() is not None) == decorative_effects()
    if initial != "precision_light":
        assert switch_theme(app, "precision_light") is True
    assert app.palette() == fusion
    text = render_application_qss(read_qss_template(), {key: f"ICON/{key}" for key in QSS_ICON_KEYS})
    # Includes the text-only status bar version and the transparent message body.
    assert hashlib.sha256(text.encode()).hexdigest() == "d0020f497e510d79faa98390d968689581e7c68816f105750428421a973e41cf"


if __name__ == "__main__":
    _run(Path(sys.argv[1]))
