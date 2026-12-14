"""Progress reporting never puts a theme switch at risk."""
from pathlib import Path
import os
import subprocess
import sys


def test_a_failing_progress_callback_is_logged_and_the_switch_completes(tmp_path):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", TRACELAB_THEME="precision_light",
               PYTHONPATH=str(Path(__file__).resolve().parents[2]))
    result = subprocess.run([sys.executable, __file__, str(tmp_path)], env=env,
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


if __name__ == "__main__":
    _run(Path(sys.argv[1]))
