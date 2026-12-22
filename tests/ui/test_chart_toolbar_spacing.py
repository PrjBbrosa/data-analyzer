"""Every page's chart toolbar places its buttons like the time page's."""
import os
from pathlib import Path
import subprocess
import sys


def test_all_pages_share_the_time_toolbar_spacing(tmp_path):
    # Isolate the application palette, global sheet and persistent theme choice.
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [sys.executable, __file__, str(tmp_path)], cwd=root,
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen", TRACELAB_THEME="precision_light",
                 PYTHONPATH=str(root)),
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _run(tmp_path):
    from PyQt5.QtWidgets import QApplication

    from mf4_analyzer.ui.chart_stack import ChartStack
    from mf4_analyzer.ui_kit import load_stylesheet
    from mf4_analyzer.ui_kit.theme_runtime import switch_theme
    from scripts.capture_qss_offscreen_baseline import _isolate_qsettings

    app = QApplication([])
    app.setStyle("Fusion")
    _isolate_qsettings(tmp_path)
    load_stylesheet(app)
    stack = ChartStack()
    cards = {"time": stack._time_card}
    for mode in ("fft", "fft_time", "order", "frf"):
        cards[mode] = getattr(stack, f"page_{mode}")._cards[0]

    def check(label, spacing):
        placed = {}
        for mode, card in cards.items():
            stack.set_mode(mode)
            for _ in range(5):
                app.processEvents()
            bar = card.toolbar
            assert bar.layout().spacing() == spacing, (label, mode)
            placed[mode] = []
            for action in bar.actions():
                widget = bar.widgetForAction(action)
                if widget is not None and widget.isVisible():
                    placed[mode].append(widget.x())
                if widget is card._copy_btn:
                    break
        assert len(placed["time"]) > 8
        for mode, positions in placed.items():
            assert positions == placed["time"], (label, mode)

    stack.resize(1800, 700)
    stack.show()
    check("wide", 4)
    stack.resize(1100, 700)
    check("narrow", 1)
    stack.resize(1800, 700)
    check("wide again", 4)
    # A theme switch polishes the toolbar again and must not reset the gap.
    assert switch_theme(app, "graphite")
    check("graphite", 4)
    stack.close()


if __name__ == "__main__":
    _run(Path(sys.argv[1]))
