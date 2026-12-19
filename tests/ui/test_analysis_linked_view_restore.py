"""D01–D03: real tab changes must preserve physical axes of linked results."""

import numpy as np
import pytest
from PyQt5.QtCore import QPoint, QPointF, Qt
from PyQt5.QtGui import QWheelEvent

from mf4_analyzer.ui.analysis_result_state import bind_result, snapshot_request
from mf4_analyzer.ui.analysis_section_page import _primary_vb
from tests._helpers.import_tasks import wait_for_imports
from .test_analysis_comparison_state_contract import _click_canvas
from .test_analysis_view_comparison import _frf_result
from .test_analysis_view_comparison_regressions import prep
from .test_analysis_view_navigation_contract import _click_tab
from .test_heatmap_color_state_integration import _cache, _other, _seed, color_win

HEATMAPS = ("fft_time", "order")
SECTIONS = (*HEATMAPS, "fft", "frf")


def _open_results(win, section, qtbot, *, split_host=False, split_peer=False):
    """Use accepted cache entries, including FRF with a physical Hz axis."""
    win.resize(1760, 1000)
    win.show()
    qtbot.waitExposed(win)
    if section in HEATMAPS:
        host, result = _seed(win, section)
        peer = _other(win, section, host, result, reference=1.0)
        page = win._analysis_page(section)
        manager = win.analysis_managers[section]
    else:
        page, manager, host, peer = prep(win, section)
        if section == "fft":
            frequency = np.arange(101.0)
            result = (frequency, frequency + 1, frequency + 1)

    for state, split, fid in zip((host, peer), (split_host, split_peer), win.files):
        if split:
            first = state.panes[0]
            state.panes.append(type(first).from_dict(first.to_dict()))
        if section != "frf":
            if split or section == "fft":  # _seed and _other bind one heatmap each
                _cache(win, section, state, result)
            continue
        for pane in state.panes:
            pane.input_source = (fid, "speed")
            pane.output_source = (fid, "torque")
            pane.effective_time_range = (0.0, 0.999)
            key = win._frf_cache_key_for_pane(state, pane)
            assert key is not None
            win.analysis_caches[section].put(key, _frf_result(2.0))
            assert bind_result(pane, snapshot_request(state, pane), (key,))

    manager.new_view(activate=False)
    win._on_analysis_view_switched(section, 0)
    assert win.open_comparison(section, host.view_id, peer.view_id)
    qtbot.waitUntil(lambda: _primary_vb(page.peer_cards()[0].canvas).width() > 100)
    return page, host, peer, manager.get(2)


def _limits(canvas, section):
    if section == "frf":
        return canvas.get_xlim(), None  # physical Hz, not log10 ViewBox units
    x, y = canvas.capture_xy_viewport()
    return x, y if section in HEATMAPS else None


def _assert_ranges(page, section, expected):
    for card in page.all_cards():
        x, y = _limits(card.canvas, section)
        assert x == pytest.approx(expected[0])
        if section in HEATMAPS:
            assert y == pytest.approx(expected[1])


def _wheel(canvas, qapp, modifier=Qt.ControlModifier):
    viewport = canvas._glw.viewport()
    pos = canvas._glw.mapFromScene(_primary_vb(canvas).sceneBoundingRect().center())
    qapp.sendEvent(viewport, QWheelEvent(
        QPointF(pos), QPointF(viewport.mapToGlobal(pos)), QPoint(), QPoint(0, 120),
        Qt.NoButton, modifier, Qt.ScrollUpdate, False,
    ))
    qapp.processEvents()


def _roundtrip(page, host, other, qtbot):
    _click_tab(page, other, qtbot)
    _click_tab(page, host, qtbot)


@pytest.mark.parametrize("section", SECTIONS)
def test_linked_tab_roundtrip_and_project_keep_physical_ranges(
    color_win, section, qtbot, qapp, tmp_path,
):
    win = color_win
    page, host, peer, other = _open_results(win, section, qtbot)
    page.btn_view_link.setChecked(True)
    assert win._comparison().axis_linked(section)
    initial = _limits(page.pane_canvas(0), section)
    assert initial[0][1] > initial[0][0]
    _roundtrip(page, host, other, qtbot)
    assert win._comparison().displayed(section) == (host.view_id, peer.view_id)
    _assert_ranges(page, section, initial)

    _wheel(page.pane_canvas(0), qapp)
    expected = _limits(page.pane_canvas(0), section)
    assert expected[0] != pytest.approx(initial[0])
    _roundtrip(page, host, other, qtbot)
    _assert_ranges(page, section, expected)

    path = tmp_path / "linked.tlproj"
    assert win.save_project(path)
    win.open_project(path)
    wait_for_imports(win)
    win.toolbar._set_mode(section)
    assert win._comparison().axis_linked(section)
    pane = win.analysis_managers[section].get(0).panes[0]
    assert pane.xlim == pytest.approx(expected[0])
    if section != "frf":
        assert pane.viewport_origin["x"] == "user"
    if section in HEATMAPS:
        assert pane.ylim == pytest.approx(expected[1])


@pytest.mark.parametrize("section", (*HEATMAPS, "fft"))
def test_internal_link_keeps_data_extent_inside_and_outside_comparison(
    color_win, section, qtbot, qapp,
):
    page, _host, peer, other = _open_results(color_win, section, qtbot, split_peer=True)
    expected = _limits(page.pane_canvas(0), section)
    assert len(page.peer_cards()) == 2
    _assert_ranges(page, section, expected)
    for width in (1250, 1760):
        color_win.resize(width, 1000)
        qapp.processEvents()
        _assert_ranges(page, section, expected)
    _click_tab(page, peer, qtbot)
    assert page.pane_count() == 2 and page.is_linked()
    _assert_ranges(page, section, expected)

    # The second pane's automatic Y range must not replace manual zoom on pane 1.
    axis = 1 if section in HEATMAPS else 0
    _wheel(page.pane_canvas(0), qapp, Qt.ShiftModifier if axis else Qt.ControlModifier)
    zoomed = _limits(page.pane_canvas(0), section)
    assert zoomed[axis] != pytest.approx(expected[axis])
    _assert_ranges(page, section, zoomed)
    _roundtrip(page, peer, other, qtbot)
    _assert_ranges(page, section, zoomed)


@pytest.mark.parametrize("section", SECTIONS)
def test_linked_peer_zoom_survives_tab_roundtrip(color_win, section, qtbot, qapp):
    page, host, peer, other = _open_results(color_win, section, qtbot)
    page.btn_view_link.setChecked(True)
    canvas = page.peer_cards()[0].canvas
    _click_canvas(canvas)
    assert color_win._comparison().focused(section) == (peer.view_id, 0)
    full = _limits(canvas, section)
    _wheel(canvas, qapp)
    zoomed = _limits(canvas, section)
    assert zoomed[0] != pytest.approx(full[0])
    _assert_ranges(page, section, zoomed)
    _roundtrip(page, host, other, qtbot)
    _assert_ranges(page, section, zoomed)


@pytest.mark.parametrize("section", SECTIONS)
def test_linking_empty_host_leaves_peer_data_visible(color_win, section, qtbot, qapp):
    win = color_win
    page, host, peer, blank = _open_results(win, section, qtbot)
    full = _limits(page.peer_cards()[0].canvas, section)
    win.close_comparison(section)
    _click_tab(page, blank, qtbot)
    assert win.open_comparison(section, blank.view_id, peer.view_id)
    qapp.processEvents()
    canvas = page.peer_cards()[0].canvas
    _click_canvas(canvas)
    _wheel(canvas, qapp)
    zoomed = _limits(canvas, section)
    assert zoomed[0] != pytest.approx(full[0])
    page.btn_view_link.setChecked(True)
    assert win._comparison().axis_linked(section)
    assert _limits(canvas, section)[0] == pytest.approx(zoomed[0])
    _roundtrip(page, blank, host, qtbot)
    restored = _limits(page.peer_cards()[0].canvas, section)
    assert restored[0] == pytest.approx(zoomed[0])
    if section in HEATMAPS:
        assert restored[1] == pytest.approx(zoomed[1])
