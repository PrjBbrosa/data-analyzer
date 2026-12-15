"""Progress reporting never puts a theme switch at risk."""
from pathlib import Path
import os
import subprocess
import sys


def test_a_failing_progress_callback_is_logged_and_the_switch_completes(tmp_path):
    _run_subprocess(tmp_path, "progress")


def test_windows_reinstalls_the_stylesheet_and_restores_it_after_failure(tmp_path):
    _run_subprocess(tmp_path, "windows")


def _run_subprocess(tmp_path, case):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", TRACELAB_THEME="precision_light",
               PYTHONPATH=str(Path(__file__).resolve().parents[2]))
    result = subprocess.run([sys.executable, __file__, str(tmp_path), case], env=env,
                            capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr


def _run(root):
    import logging

    from PyQt5.QtWidgets import QApplication, QDialog, QLabel, QVBoxLayout

    from mf4_analyzer.ui_kit.stylesheet import load_stylesheet
    from mf4_analyzer.ui_kit.theme_runtime import switch_theme
    from mf4_analyzer.ui_kit.themes.active import theme_id
    from scripts.capture_qss_offscreen_baseline import _isolate_qsettings

    app = QApplication([])
    app.setStyle("Fusion")
    _isolate_qsettings(root)
    load_stylesheet(app)
    dialog = QDialog()
    layout = QVBoxLayout(dialog)
    for index in range(50):
        layout.addWidget(QLabel(f"row {index}"))
    dialog.show()

    records = []
    handler = logging.Handler()
    handler.emit = records.append
    logging.getLogger("mf4_analyzer.diagnostics").addHandler(handler)

    calls = []

    def failing(fraction):
        calls.append(fraction)
        raise RuntimeError("feedback surface broke")

    assert switch_theme(app, "graphite", progress=failing) is True
    assert theme_id() == "graphite"
    assert calls == [0.0], calls
    failures = [r for r in records if "progress callback failed" in r.getMessage()]
    assert len(failures) == 1 and failures[0].exc_info is not None

    seen = []
    assert switch_theme(app, "precision_light", progress=seen.append) is True
    assert seen[0] == 0.0 and seen[-1] == 1.0 and seen == sorted(seen), seen
    assert switch_theme(app, "graphite") is True


def _run_windows(root):
    from types import SimpleNamespace
    from unittest.mock import patch

    from PyQt5.QtCore import Qt, QVariantAnimation
    from PyQt5.QtGui import QPalette
    from PyQt5.QtWidgets import QApplication, QToolBar, QWidget

    from mf4_analyzer import theme_choice
    from mf4_analyzer.ui_kit import theme_runtime, theme_toggle
    from mf4_analyzer.ui_kit.layout_diagnostics import qss_identity
    from mf4_analyzer.ui_kit.stylesheet import load_stylesheet
    from mf4_analyzer.ui_kit.theme_toggle import _ThemeVeil, make_theme_toggle_button
    from mf4_analyzer.ui_kit.themes.active import theme_id
    from scripts.capture_qss_offscreen_baseline import _isolate_qsettings

    app = QApplication([])
    app.setStyle("Fusion")
    _isolate_qsettings(root)
    real_set_sheet = app.setStyleSheet
    real_set_palette = app.setPalette
    calls = []
    frames = []
    failed_target = None

    def set_sheet(sheet):
        calls.append(("sheet", sheet))
        if failed_target is not None and sheet == failed_target:
            assert app.styleSheet() == ""
            raise RuntimeError("target stylesheet failed after clearing")
        real_set_sheet(sheet)

    def set_palette(palette):
        calls.append(("palette", QPalette(palette)))
        real_set_palette(palette)

    def apply_frame(_app):
        frames.append((theme_id(), app.styleSheet()))

    with (patch.object(app, "platformName", return_value="windows") as platform,
          patch.object(app, "setStyleSheet", side_effect=set_sheet),
          patch.object(app, "setPalette", side_effect=set_palette),
          patch.object(theme_runtime, "apply_native_frame", side_effect=apply_frame)):
        load_stylesheet(app)
        light_sheet = app.styleSheet()
        assert calls == [("sheet", light_sheet)]

        window = QWidget()
        window.resize(540, 380)
        toolbar = QToolBar(window)
        button = make_theme_toggle_button(toolbar)
        toolbar.addWidget(button)
        window.show()
        calls.clear()

        progress = []
        assert theme_runtime.switch_theme(app, "graphite", progress=progress.append) is True
        graphite_sheet = app.styleSheet()
        graphite_palette = QPalette(app.palette())
        graphite_identity = qss_identity()
        assert calls == [("palette", graphite_palette), ("sheet", ""), ("sheet", graphite_sheet)]
        # The OS draws the caption at once, while the client area waits for the
        # sheet; changing it first left the title bar ahead for seconds.
        assert frames == [("graphite", graphite_sheet)]
        assert progress[0] == 0 and progress[-1] == 1 and progress == sorted(progress)

        calls.clear()
        failed_target = light_sheet
        try:
            button._switch()
        except RuntimeError as error:
            assert str(error) == "target stylesheet failed after clearing"
        else:
            raise AssertionError("Expected the stylesheet failure to propagate")
        assert calls == [("palette", app._tracelab_fusion_palette), ("sheet", ""),
                         ("sheet", light_sheet), ("palette", graphite_palette),
                         ("sheet", graphite_sheet)]
        assert theme_id() == theme_choice.active_theme_name() == "graphite"
        assert theme_choice.read_theme_preference() == "graphite"
        # A failed switch never reaches the frames, so there is nothing to undo.
        assert frames == [("graphite", graphite_sheet)]
        assert app.styleSheet() == graphite_sheet
        assert app.palette() == graphite_palette
        assert qss_identity() == graphite_identity
        assert app.overrideCursor() is None and button.isEnabled()
        assert all(not veil.isVisible() for veil in window.findChildren(_ThemeVeil))

        veil = _ThemeVeil(window, "precision_light")
        card = veil.card_rect().toAlignedRect()
        with patch.object(QApplication, "platformName", return_value="windows"):
            veil.fade()
        assert veil.geometry() == card
        assert veil._frame.isNull()
        assert not veil.testAttribute(Qt.WA_OpaquePaintEvent)
        animation = veil.findChild(QVariantAnimation)
        assert animation.duration() == 100
        assert veil.graphicsEffect() is None
        animation.stop()
        veil.hide()
        veil.deleteLater()

        failed_target = None
        calls.clear()
        toolbar.motion_policy = lambda: SimpleNamespace(interpolates=lambda: True)

        def note_presentation(widget, rect=None):
            if widget is window:
                visible_veils = [v for v in window.findChildren(_ThemeVeil) if v.isVisible()]
                assert len(visible_veils) == 1 and visible_veils[0]._frame.isNull()
                frames.append(("client", app.styleSheet()))

        with (patch.object(QApplication, "platformName", return_value="windows"),
              patch.object(theme_toggle, "present_now", side_effect=note_presentation)):
            button._switch()
        assert frames[-2:] == [("client", light_sheet), ("precision_light", light_sheet)]
        assert theme_choice.read_theme_preference() == "precision_light"

        platform.return_value = "offscreen"
        assert theme_runtime.switch_theme(app, "graphite") is True
        calls.clear()
        assert theme_runtime.switch_theme(app, "precision_light") is True
        assert calls == [("palette", app._tracelab_fusion_palette), ("sheet", light_sheet)]


if __name__ == "__main__":
    {"progress": _run, "windows": _run_windows}[sys.argv[2]](Path(sys.argv[1]))
