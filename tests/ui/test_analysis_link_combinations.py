"""D04 — an axis can be shared both within and across a comparison."""
import pytest

from mf4_analyzer.ui.analysis_section_page import _primary_vb
from .test_analysis_linked_view_restore import SECTIONS, _open_results
from .test_heatmap_color_state_integration import color_win


@pytest.mark.parametrize("section", SECTIONS)
def test_compare_link_toggle_preserves_each_regions_links(color_win, qtbot, section):
    win = color_win
    page, host, peer, _ = _open_results(
        win, section, qtbot, split_host=True, split_peer=True,
    )
    boxes = [_primary_vb(card.canvas) for card in page.all_cards()]

    def move(index, *affected):
        before = [vb.viewRange()[0] for vb in boxes]
        lo, hi = before[index]
        wanted = (lo + (hi - lo) * 0.1, hi)
        boxes[index].setXRange(*wanted, padding=0)
        for i, vb in enumerate(boxes):
            expected = wanted if i == index or i in affected else before[i]
            assert vb.viewRange()[0] == pytest.approx(expected), i

    assert host.compare["x_linked"] and peer.compare["x_linked"]
    for _ in range(2):
        page.btn_view_link.setChecked(True)
        move(3, 0, 1, 2)
        page.btn_view_link.setChecked(False)
        move(2, 3)
        move(1, 0)

    # A2 stays connected through B2 while B's local link is still on.
    page.btn_view_link.setChecked(True)
    page.btn_link.setChecked(False)
    move(1, 0, 2, 3)
    assert win.focus_comparison(section, peer.view_id)
    assert page.btn_link.isChecked()
    page.btn_link.setChecked(False)
    move(0, 2)
    move(3, 1)
    page.btn_link.setChecked(True)
    move(0, 1, 2, 3)
    page.btn_view_link.setChecked(False)
    move(3, 2)
    move(1)
    assert not host.compare["x_linked"] and peer.compare["x_linked"]
    win.close_comparison(section)
    assert boxes[1].linkedView(0) is None


@pytest.mark.parametrize("split_host", (False, True))
def test_unmatched_pane_follows_only_its_local_toggle(color_win, qtbot, split_host):
    win = color_win
    page, host, peer, _ = _open_results(
        win, "fft_time", qtbot, split_host=split_host, split_peer=not split_host,
    )
    side = host if split_host else peer
    win.focus_comparison("fft_time", side.view_id)
    page.btn_view_link.setChecked(True)
    page.btn_link.setChecked(False)
    extra = _primary_vb(page.card_for_view_pane(side.view_id, 1).canvas)
    before = extra.viewRange()[1]
    _primary_vb(page.pane_canvas(0)).setYRange(12, 32, padding=0)
    assert _primary_vb(page.peer_cards()[0].canvas).viewRange()[1] == pytest.approx((12, 32))
    assert extra.viewRange()[1] == pytest.approx(before)
    page.btn_link.setChecked(True)
    extra.setYRange(22, 29, padding=0)
    for card in page.all_cards():
        assert _primary_vb(card.canvas).viewRange()[1] == pytest.approx((22, 29))
