"""D05–D06: comparison edits must reach their owner and only commit on intent."""

import pytest

from .test_analysis_comparison_interaction_contract import click_plot
from .test_analysis_linked_view_restore import HEATMAPS, _open_results, _wheel
from .test_heatmap_color_state_integration import color_win


@pytest.mark.parametrize("section", (*HEATMAPS, "fft"))
def test_peer_wheel_and_home_mark_saved_project(color_win, section, qtbot, qapp, tmp_path):
    win = color_win
    page, host, peer, _ = _open_results(win, section, qtbot)
    card = page.peer_cards()[0]
    click_plot(card)
    assert win._comparison().focused(section) == (peer.view_id, 0)
    path = tmp_path / "peer.tlproj"
    assert win.save_project(path)
    assert "*" not in win.windowTitle()

    old_xlim = card.canvas.capture_xy_viewport()[0]
    _wheel(card.canvas, qapp)
    assert peer.panes[0].xlim != pytest.approx(old_xlim)
    assert peer.panes[0].viewport_origin["x"] == "user"
    assert host.panes[0].viewport_origin["x"] == "auto"
    assert win._project_dirty.is_dirty and "*" in win.windowTitle()
    assert win.save_project(path)
    assert "*" not in win.windowTitle()

    win._applying_analysis_view = True
    try:
        card.canvas.viewport_action_committed.emit("home", ("x", "y"))
    finally:
        win._applying_analysis_view = False
    assert peer.panes[0].viewport_origin["x"] == "user"
    assert not win._project_dirty.is_dirty
    page._toolbar._actions_by_key["home"].trigger()
    assert peer.panes[0].viewport_origin["x"] == "home"
    assert win._project_dirty.is_dirty and "*" in win.windowTitle()

    canvas = card.canvas
    win.close_comparison(section)
    revision = win._project_dirty.revision
    canvas.viewport_action_committed.emit("user", ("x",))
    assert peer.panes[0].viewport_origin["x"] == "home"
    assert win._project_dirty.revision == revision


def _assert_projection(canvas, levels):
    assert tuple(canvas._img.getLevels()) == pytest.approx(levels)
    assert canvas._cbar.levels() == pytest.approx(levels)
    assert canvas._slice_plot.vb.viewRange()[1] == pytest.approx(levels)


@pytest.mark.parametrize("section", HEATMAPS)
@pytest.mark.parametrize("from_peer", [False, True])
@pytest.mark.parametrize("local_lock", [False, True])
def test_cross_view_color_preview_includes_unpaired_pane(
    color_win, section, from_peer, local_lock, qtbot,
):
    win = color_win
    page, host, peer, _ = _open_results(
        win, section, qtbot, split_host=not from_peer, split_peer=from_peer,
    )
    source_card = (page.peer_cards() if from_peer else page.peek_cards())[1]
    click_plot(source_card)
    source = source_card.canvas
    # Preview from the unpaired pane must work with either local lock setting.
    page.btn_lock_levels.setChecked(local_lock)
    page.btn_view_levels.setChecked(True)
    assert win._comparison().levels_locked(section)
    bar = source._cbar
    baseline = bar.levels()
    revision = win._project_dirty.revision
    original = [dict(state.params) for state in (host, peer)]
    handle = bar.region.lines[0]
    handle.moving = True
    try:
        for position in (80, 92):
            handle.setValue(position)
            levels = bar.levels()
            assert levels != baseline
            assert (bar.lo_prv, bar.hi_prv) == pytest.approx(baseline)
            for card in page.all_cards():
                _assert_projection(card.canvas, levels)
                assert card.canvas._rendered_levels == pytest.approx(baseline)
            assert [host.params, peer.params] == original
            assert win._project_dirty.revision == revision
    finally:
        handle.moving = False
    bar.region.lineMoveFinished()
    assert win._project_dirty.revision == revision + 1
    for state in (host, peer):
        assert (state.params["z_floor"], state.params["z_ceiling"]) == pytest.approx(levels)
    for card in page.all_cards():
        _assert_projection(card.canvas, levels)
    assert source.reset_colorbar_levels()
    for card in page.all_cards():
        _assert_projection(card.canvas, baseline)

    page.btn_view_levels.setChecked(False)
    handle.setValue(87)
    opposite = page.pane_canvas(0) if from_peer else page.peer_cards()[0].canvas
    _assert_projection(opposite, baseline)
    bar.region.lineMoveFinished()
