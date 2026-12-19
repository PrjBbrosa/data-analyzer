"""Batch method accents belong to the sheet, including after a preset or theme switch."""
import os
from pathlib import Path
import subprocess
import sys


def test_batch_page_colors(tmp_path):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", TRACELAB_THEME="graphite",
               PYTHONPATH=str(Path(__file__).resolve().parents[2]), PYTHONUTF8="1")
    result = subprocess.run([sys.executable, __file__, str(tmp_path)], env=env,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


def _probe(root):
    from PyQt5.QtCore import QEvent
    from PyQt5.QtWidgets import QApplication
    from mf4_analyzer.batch import AnalysisPreset
    from mf4_analyzer.ui_kit.motion import POLICY_OFF
    from mf4_analyzer.ui_kit.stylesheet import load_stylesheet
    from mf4_analyzer.ui_kit.theme_runtime import switch_theme
    from scripts.capture_qss_offscreen_baseline import _batch_sheet, _isolate_qsettings

    app = QApplication([])
    app.setStyle("Fusion")
    _isolate_qsettings(root)
    load_stylesheet(app)

    def pixel(button, x=7, y=10):
        # Include the moving indicator behind the transparent checked button.
        image = button.parentWidget().grab(button.geometry()).toImage()
        ratio = image.devicePixelRatio()
        return image.pixelColor(int(x * ratio), int(y * ratio)).name()

    first = _batch_sheet(root)
    second = _batch_sheet(root)
    for sheet in (first, second):
        sheet._input_panel._file_list.add_loaded_file(0, "a.mf4", frozenset({"sig"}))
        sheet._input_panel._signal_picker.set_selected(("sig",))
        sheet._output_panel.apply_directory(str(root / "out"))
        sheet.show()
        sheet.setFixedSize(1200, 810)
    app.processEvents()
    first._recompute_pipeline_status()
    second._recompute_pipeline_status()
    assert second._btn_run.isEnabled()
    group = first._analysis_panel._method_group
    run = first._btn_run
    assert run.isEnabled()
    size = run.size()
    assert pixel(group._buttons["time"]) == pixel(run) == "#343f3c"
    assert pixel(first._input_panel._target_policy_choice.buttons()[0]) == "#333c3a"
    assert pixel(first._output_panel._chk_open_folder, 3, 8) == "#86a497"
    assert pixel(first._btn_preview) == "#36373b"
    cards = first._analysis_panel._param_form._grouping_cards
    assert pixel(cards._buttons["none"], 5, 7) == "#333c3a"
    stats = first._analysis_panel._chart_statistics
    stats.enabled.setChecked(True)
    app.processEvents()
    assert pixel(stats._range_mode_choice.buttons()[0]) == "#333c3a"
    stats.enabled.setChecked(False)

    group.set_motion_policy(POLICY_OFF)
    slice_fills = {"order_time": "#423837", "fft_time": "#403e39"}
    for method, fill in (("order_time", "#483b38"), ("frf", "#3f3c48"), ("fft_time", "#46433a")):
        button = group._buttons[method]
        button.click()
        app.processEvents()
        assert first.method() == method
        assert pixel(button) == fill, method
        if method in slice_fills:
            slices = first._analysis_panel._slice
            slices._enable_switch.setChecked(True)
            app.processEvents()
            assert pixel(slices._axis_choice.buttons()[0]) == slice_fills[method]
            slices._enable_switch.setChecked(False)
    first.apply_preset(AnalysisPreset.free_config(
        name="restore", method="fft", target_signals=("sig",), params={},
    ))
    app.processEvents()
    first._recompute_pipeline_status()
    assert first.method() == "fft" and run.isEnabled()
    assert pixel(run) == "#333e48"
    assert pixel(second._btn_run) == "#343f3c"
    assert switch_theme(app, "precision_light")
    assert pixel(run) != "#333e48"
    assert switch_theme(app, "graphite")
    app.processEvents()
    assert pixel(run) == "#333e48"
    assert pixel(second._btn_run) == "#343f3c"
    assert run.size() == size
    for sheet in (first, second):
        sheet.close()
        sheet.deleteLater()
    app.sendPostedEvents(None, QEvent.DeferredDelete)


if __name__ == "__main__":
    _probe(Path(sys.argv[1]))
