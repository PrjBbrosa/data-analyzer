"""FRF-only control wiring and re-projection of the active live reading."""

import pytest
from PyQt5.QtCore import Qt

from mf4_analyzer.ui.chart_stack import ChartStack
from tests.ui.test_pinned_cursor_geometry import _frf_result


@pytest.fixture
def stack(qtbot, qapp):
    stack = ChartStack(defer_analysis_charts=True)
    qtbot.addWidget(stack)
    stack.resize(1200, 780)
    stack.show()
    stack.set_mode("frf")
    qapp.processEvents()
    return stack


def test_frf_button_and_options_are_independent_of_time_and_fft(stack, qtbot):
    card = stack._frf_card
    time = stack.cursor_display_options()
    fft = stack._fft_card.cursor_display_popover()
    fft_options = fft.options()
    button = card.cursor_display_settings_button()
    assert button.isVisible() and button.isEnabled()
    qtbot.keyClick(button, Qt.Key_Space)
    pop = card.cursor_display_popover()
    assert pop.isVisible()
    image = pop.grab().toImage()
    assert image.pixelColor(0, 0).alpha() < 25
    assert image.pixelColor(image.width() // 2, 8).alpha() >= 245
    for row in (("magnitude", "phase", "coherence"),
                ("delta_frequency", "delta_magnitude", "delta_phase", "delta_coherence")):
        boxes = [pop.checkbox("show_" + name).geometry() for name in row]
        assert all(a.right() < b.left() for a, b in zip(boxes, boxes[1:]))
        assert boxes[-1].right() <= pop.width() - 10
    assert pop.options().show_rings
    assert not pop.options().show_max_point
    pop.checkbox("show_magnitude").click()
    delta = pop.checkbox("show_delta_magnitude")
    assert not delta.isEnabled() and delta.isChecked()
    pop.checkbox("show_phase").click()
    assert not pop.checkbox("show_coherence").isEnabled()
    pop.checkbox("show_magnitude").click()
    assert delta.isEnabled() and delta.isChecked()
    qtbot.keyClick(pop, Qt.Key_Escape)
    assert not pop.isVisible()
    button.click()
    stack.set_mode("time")
    assert not pop.isVisible()
    assert stack.cursor_display_options() == time
    assert fft.options() == fft_options
    stack.set_mode("frf")
    assert not pop.options().show_phase
    assert card.cursor_mode() == "off"


def test_frf_settings_refresh_only_the_active_readout_from_cache(stack, qapp, monkeypatch):
    page = stack.page_frf
    card = stack._frf_card
    pop = card.cursor_display_popover()
    pop.checkbox("show_delta_frequency").click()
    page.enter_split()
    peer = page.peek_cards()[1]
    stack._connect_analysis_card_signals(peer)
    assert not peer.cursor_display_settings_button().isVisible()
    assert not peer.cursor_display_popover().options().show_delta_frequency
    for pane, b in ((card, 2.), (peer, 3.)):
        pane.canvas.set_result(_frf_result(), {"frequency_scale": "linear"}, {})
        pane.set_cursor_mode("dual")
        pane.canvas.set_dual_cursor_frequencies(1., b)
    qapp.processEvents()
    assert "B=3" in stack._pill.primary_text()
    assert "Δf" not in stack._pill.primary_text()

    def forbidden(*args, **kwargs):
        pytest.fail("Settings should not resample the cursor")

    for pane in (card, peer):
        monkeypatch.setattr(pane.canvas, "_nearest_frequency_index", forbidden)
    pop.checkbox("show_delta_frequency").click()
    pop.checkbox("show_phase").click()
    pop.checkbox("show_rings").click()
    qapp.processEvents()
    assert "Δf" in stack._pill.primary_text()
    assert "B=3" in stack._pill.primary_text()
    assert "φ" not in stack._pill.detail_text()
    assert "γ²" in stack._pill.detail_text()
    assert peer.cursor_display_popover().options() == pop.options()
    assert card.canvas.snapshot_cursor_placement()["bx"] == 2.
    assert peer.canvas.snapshot_cursor_placement()["bx"] == 3.
