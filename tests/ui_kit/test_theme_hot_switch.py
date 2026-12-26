"""Exercise real theme changes in fresh Qt processes."""
from pathlib import Path
import os
import subprocess
import sys

import pytest


def _run_case(initial, tmp_path, *args):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", TRACELAB_THEME=initial,
               PYTHONPATH=str(Path(__file__).resolve().parents[2]))
    result = subprocess.run([sys.executable, __file__, str(tmp_path), *args], env=env,
                            capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("initial", ["precision_light", "graphite"])
def test_hot_switch_is_reversible_without_replotting(initial, tmp_path):
    _run_case("precision_light", tmp_path, "cold-light")
    _run_case(initial, tmp_path)


@pytest.mark.parametrize("initial", ["precision_light", "graphite"])
def test_first_visit_to_preloaded_fft_after_switch(initial, tmp_path):
    _run_case(initial, tmp_path, "first-visit")


def _check_first_visit(app, window):
    from PyQt5.QtCore import QEvent, QPoint
    from PyQt5.QtGui import QColor
    from PyQt5.QtWidgets import QToolButton
    from mf4_analyzer.ui_kit.motion import POLICY_OFF
    from mf4_analyzer.ui_kit.themes.active import CONTROL_COLORS, theme_id

    stack = window.chart_stack
    stack.set_page_transition_motion_policy(POLICY_OFF)
    # Do not retain widgetForAction() results here. A test-owned button
    # wrapper would keep the Python theme binding alive across the switch.
    modes = ("fft", "fft_time", "order", "frf")
    for mode in modes:
        stack.ensure_analysis_page_ready(mode)
    card = stack.peek_analysis_card("fft")
    unit = window.inspector.fft_ctx.choice_amp_y
    assert not card.isVisible() and not unit.isVisible()
    initial = theme_id()
    window.findChild(QToolButton, "toolbarThemeToggle").click()
    assert theme_id() != initial
    light = theme_id() == "precision_light"

    def check_pan(tools, dark_fill, light_fill):
        pan = tools.widgetForAction(tools._actions_by_key["pan"])
        assert pan.isVisible() and pan.property("navActive") is True
        image = tools.grab().toImage()
        point = pan.mapTo(tools, QPoint(4, pan.height() // 2))
        actual = image.pixelColor(point * image.devicePixelRatio())
        target = QColor(light_fill if light else dark_fill)
        assert max(abs(x - y) for x, y in zip(actual.getRgb(), target.getRgb())) <= 2, (
            tools.property("chartMode"), actual.name(), target.name()
        )

    check_pan(stack._time_card.toolbar, "#333c3a", "#eff3f2")
    window.toolbar._set_mode("fft")
    window.inspector.fft_ctx._axis_section.set_expanded(True)
    app.processEvents()
    check_pan(card.toolbar, "#323b43", "#eff2f5")

    # Sample the composite, where a transparent checked button sits above
    # the moving plate. The button palette alone misses a stale plate.
    neutral = CONTROL_COLORS["CONTROL_SURFACE_TOP"]
    # Cursor off stays neutral. The preloaded unit switch takes the FFT tint.
    unit_fill = "#eff2f5" if light else "#323b43"
    for host, button, fill in ((card.toolbar, card._cursor_buttons["off"], neutral),
                               (unit, unit.buttons()[0], unit_fill)):
        assert button.isVisible() and button.isChecked()
        image = host.grab().toImage()
        point = button.mapTo(host, QPoint(8, button.height() // 2))
        actual = image.pixelColor(point * image.devicePixelRatio())
        if host is unit and light:
            # A vertical gradient samples a slightly different point at 1x and 2x.
            assert max(abs(x - y) for x, y in zip(actual.getRgb(), QColor(fill).getRgb())) <= 2, actual.name()
            upper = button.mapTo(host, QPoint(8, 5))
            lower = button.mapTo(host, QPoint(8, button.height() - 6))
            assert (image.pixelColor(upper * image.devicePixelRatio()).lightness()
                    > image.pixelColor(lower * image.devicePixelRatio()).lightness())
        else:
            assert actual == QColor(fill)

    for mode, dark, pale in (
        ("fft_time", "#403e39", "#f4f2ef"),
        ("order", "#423837", "#f5f1f0"),
        ("frf", "#3b3943", "#f3f2f5"),
    ):
        window.toolbar._set_mode(mode)
        app.processEvents()
        check_pan(stack.peek_analysis_card(mode).toolbar, dark, pale)
    window.close()
    window.deleteLater()
    app.sendPostedEvents(None, QEvent.DeferredDelete)


def _run(root):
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
    from mf4_analyzer.ui_kit.motion import POLICY_OFF
    from mf4_analyzer.ui_kit.stylesheet import load_stylesheet
    from mf4_analyzer.ui_kit.theme_runtime import switch_theme
    from mf4_analyzer.ui_kit.themes.active import decorative_effects, theme_id
    from scripts.capture_qss_offscreen_baseline import _isolate_qsettings
    from scripts.probe_ui_chrome import _host_cockpit

    app = QApplication([])
    app.setStyle("Fusion")
    _isolate_qsettings(root)
    fusion = QPalette(app.palette())
    load_stylesheet(app)
    cold_light = root / "cold-light.qss"
    if "cold-light" in sys.argv:
        assert theme_id() == "precision_light" and app.styleSheet()
        cold_light.write_bytes(app.styleSheet().encode())
        return

    window = MainWindow()
    window.resize(1260, 810)
    window.show()
    window.toolbar.set_motion_policy(POLICY_OFF)
    if "first-visit" in sys.argv:
        return _check_first_visit(app, window)
    time = np.arange(400) / 100
    for index in range(2):
        path = root / f"source-{index}.csv"
        channels = ["Torque"]
        if index == 0:
            channels.extend([f"Aux{i}" for i in range(2, 50)] + ["Fiftieth"])
        samples = [np.sin(time + index + slot) for slot in range(len(channels))]
        np.savetxt(path, np.column_stack((time, *samples)), delimiter=",",
                   header=",".join(["time", *channels]), comments="")
        window._load_one(str(path))
        deadline = monotonic() + 20
        while window._imports.busy and monotonic() < deadline:
            app.processEvents()
            sleep(0.01)
        assert not window._imports.busy

    keys = [(fid, "Torque") for fid in window.files]
    assert len(keys) == 2
    first_fid = keys[0][0]
    keys.extend((first_fid, channel) for channel in ("Aux9", "Fiftieth"))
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
    assert len(pen_items) == 4
    stored = [stored_curve_color(item) for item in pen_items]
    assert all(stored)
    from mf4_analyzer.ui.pg_canvas._shared import _view_state_channel_key

    def first_file_pen_colors():
        fd = window.files[first_fid]
        pens = []
        for channel in ("Torque", "Aux9", "Fiftieth"):
            key = _view_state_channel_key(first_fid, fd.get_prefixed_channel(channel))
            _, line = canvas._channel_lines[key]
            pens.append(line.plot_data_item.opts["pen"].color().name())
        return pens

    assert len(set(first_file_pen_colors())) == 3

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
        assert len(set(first_file_pen_colors())) == 3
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
    # Compare the installed sheet (including theme-specific icon paths)
    # with the same checkout started without any hot switches.
    assert app.styleSheet().encode() == cold_light.read_bytes()


if __name__ == "__main__":
    _run(Path(sys.argv[1]))
