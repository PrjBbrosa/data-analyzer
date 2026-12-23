"""Every launch opens each page's footer on the Ctrl / Shift + 滚轮 gesture."""
import pytest
from PyQt5.QtCore import QSettings

from mf4_analyzer.ui.chart_stack import ChartStack


@pytest.mark.parametrize("name", [
    "_time_card", "_fft_card", "_fft_time_card", "_order_card", "_frf_card",
])
def test_first_hint_is_the_wheel_gesture_on_every_launch(qapp, qtbot, tmp_path, name):
    for _launch in range(3):
        stack = ChartStack()
        qtbot.addWidget(stack)
        card = getattr(stack, name)
        card.set_hint_settings(QSettings(str(tmp_path / "h.ini"), QSettings.IniFormat))
        assert card._hint_context.full_text() == "Ctrl / Shift + 滚轮 缩放 X / Y"
        # The lap still moves on afterwards.
        card._advance_context_hint()
        assert card._hint_context.full_text() != "Ctrl / Shift + 滚轮 缩放 X / Y"
