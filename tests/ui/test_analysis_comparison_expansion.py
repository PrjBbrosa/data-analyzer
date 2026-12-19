"""D07 — focus expansion follows the selected View after its gesture."""
import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest

from mf4_analyzer.ui.analysis_section_page import _primary_vb
from .test_analysis_linked_view_restore import HEATMAPS, SECTIONS, _open_results
from .test_heatmap_color_state_integration import color_win


@pytest.mark.parametrize("section", SECTIONS)
def test_expanded_view_follows_focus_after_release(color_win, section, qtbot, qapp):
    win = color_win
    page, host, peer, _ = _open_results(win, section, qtbot)
    split = page._view_split
    split.setSizes([400, 620])
    qapp.processEvents()
    original = split.sizes()
    page.btn_view_expand.click()
    qapp.processEvents()
    left, right = split.sizes()
    assert left > right

    canvas = page.peer_cards()[0].canvas
    view = _primary_vb(canvas)
    # Focus on press, but do not move the plot or colorbar under a drag.
    pos = canvas._glw.mapFromScene(view.sceneBoundingRect().center())
    viewport = canvas._glw.viewport()
    QTest.mousePress(viewport, Qt.LeftButton, pos=pos)
    try:
        qapp.processEvents()
        assert win._comparison().focused(section) == (peer.view_id, 0)
        assert split.sizes() == [left, right]
    finally:
        QTest.mouseRelease(viewport, Qt.LeftButton, pos=pos)
    qapp.processEvents()
    assert split.sizes()[1] > split.sizes()[0]
    assert win.focus_comparison(section, host.view_id)
    qapp.processEvents()
    assert split.sizes()[0] > split.sizes()[1]

    win.resize(1640, 940)
    qapp.processEvents()
    page.btn_view_expand.click()
    qapp.processEvents()
    current = split.sizes()
    expected = sum(current) * original[0] / sum(original)
    assert current[0] == pytest.approx(expected, abs=2)


@pytest.mark.parametrize("section", HEATMAPS)
def test_expanded_heatmap_reserves_plot_width_and_forgets_closed_pair(
    color_win, section, qtbot, qapp,
):
    win = color_win
    page, host, peer, other = _open_results(win, section, qtbot, split_peer=True)
    page.btn_view_expand.click()
    qapp.processEvents()
    for card in page.peer_cards():
        assert _primary_vb(card.canvas).sceneBoundingRect().width() >= 120
    win.resize(1180, 860)
    qapp.processEvents()
    assert min(page._view_split.sizes()) > 0
    assert page.btn_compare_options.isVisible() or page.btn_view_expand.isVisible()
    assert page.tabbar.width() > 0
    win.resize(1800, 920)
    qapp.processEvents()
    assert win.focus_comparison(section, peer.view_id, 0)
    qapp.processEvents()
    assert _primary_vb(page.pane_canvas(0)).sceneBoundingRect().width() >= 120
    win.close_comparison(section)
    assert win.open_comparison(section, host.view_id, other.view_id)
    qapp.processEvents()
    left, right = page._view_split.sizes()
    assert left == pytest.approx(right, abs=2)
