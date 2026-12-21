"""A retained analysis pane must still own its accepted result and display."""
from dataclasses import replace

import numpy as np
import pytest
from PyQt5.QtCore import QEvent, QObject, Qt
from PyQt5.QtWidgets import QApplication

from mf4_analyzer.ui.analysis_result_state import bind_result, snapshot_request
from tests.ui.test_analysis_multiview_integration import (
    _seed_active_analysis_attachments, _seed_heatmap_cache, two_file_win,
)
from tests.ui.test_analysis_view_comparison import _arm_compute_spies, _pair, _stamp


def _pair_with_results(win, section, panes=1, *, shared=False, fft_db=False):
    win.resize(1536, 824)
    win.show()
    win.toolbar._set_mode(section)
    _seed_active_analysis_attachments(win)
    QApplication.processEvents()
    _, host, peer = _pair(win, section)
    if section != 'fft':
        _, sample, _ = _seed_heatmap_cache(win, section)
    for view_idx, state in enumerate((host, peer)):
        if section == 'fft':
            _stamp(win, section, state, amp_y='dB' if fft_db else 'Linear')
            if fft_db:
                state.params.update(
                    db_reference_mode='auto' if view_idx else 'manual', db_reference=2.0,
                )
        else:
            state.params = dict(host.params)
        state.attached_file_ids = list(win.files)
        if panes == 2:
            state.add_pane()
        for i, pane in enumerate(state.panes):
            fid = state.attached_file_ids[0 if shared else view_idx]
            pane.sources = [(fid, 'torque' if section == 'order' else 'speed')]
            if section == 'order':
                pane.rpm_source = (fid, 'speed')
            marker = 1 + view_idx * panes + i
            result = (
                (np.arange(8.), np.full(8, float(marker)), np.ones(8))
                if section == 'fft' else replace(sample, amplitude=sample.amplitude * marker)
            )
            key = win.analysis_caches[section].make_key(fid, pane.sources[0][1], {'i': i})
            win._store_analysis_result(section, state.view_id, i, key, result)
            assert bind_result(pane, snapshot_request(state, pane), (key,))
    win._on_analysis_view_switched(section, 0)
    assert win.open_comparison(section, host.view_id, peer.view_id)
    QApplication.processEvents()
    return host, peer


def _return(win, section):
    win.toolbar._set_mode('time')
    QApplication.processEvents()
    win.toolbar._set_mode(section)
    QApplication.processEvents()


def test_fft_tab_switch_paints_the_destination_without_an_empty_frame(
    two_file_win, qtbot,
):
    win = two_file_win
    _pair_with_results(win, 'fft')
    page = win._analysis_page('fft')
    tabs = page.tabbar.tabBar()
    frames = []
    qtbot.waitUntil(lambda: page.isVisible() and page.updatesEnabled())

    class PaintObserver(QObject):
        def eventFilter(self, obj, event):
            if event.type() == QEvent.Paint:
                canvases = [page.pane_canvas(0)] + [card.canvas for card in page.peer_cards()]
                frames.append((
                    tabs.currentIndex(),
                    page._compare_row.geometry().bottom(),
                    [c._entries[0]['fid'] for c in canvases if c.isVisible() and c.has_result()],
                ))
            return False

    observer = PaintObserver()
    page.installEventFilter(observer)
    host, peer = list(win.files)
    expected = {0: [host, peer], 1: [peer]}
    for idx in (1, 0):
        frames.clear()
        qtbot.mouseClick(tabs, Qt.LeftButton, pos=tabs.tabRect(idx).center())
        # Flush the backing store before queued show/layout callbacks can
        # hide an intermediate empty frame from an eventual-state assertion.
        page.update()
        QApplication.sendPostedEvents(win, QEvent.UpdateRequest)
        QApplication.processEvents()
        assert page.manager.active == idx
        # Cocoa repaints the pressed tab before selecting it on release.
        # Check that frame too, and forbid a return to the old tab after selection.
        assert frames and frames[-1][0] == idx
        selected = False
        for current, bottom, sources in frames:
            if selected:
                assert current == idx
            selected = current == idx
            assert bottom == page.rect().bottom()
            assert sources == expected[current]


@pytest.mark.parametrize('section', ['fft', 'fft_time', 'order'])
@pytest.mark.parametrize('panes', [1, 2])
def test_unchanged_split_and_unrelated_result_keep_each_picture(
    two_file_win, monkeypatch, section, panes,
):
    win = two_file_win
    host, peer = _pair_with_results(win, section, panes)
    jobs = _arm_compute_spies(monkeypatch, win)
    canvases = [win._canvas_for_view_pane(section, view, i)
                for view in (host, peer) for i in range(panes)]
    assert all(c.has_result() for c in canvases)
    calls = []
    method = dict(fft='plot_spectra', order='plot_or_update_heatmap', fft_time='plot_result')[section]
    for i, canvas in enumerate(canvases):
        def record(*a, _index=i, _plot=getattr(canvas, method), **kw):
            calls.append(_index)
            return _plot(*a, **kw)
        monkeypatch.setattr(canvas, method, record)
    key = peer.panes[-1].result_binding.keys[0]
    old = win.analysis_caches[section].get(key)
    changed = ((old[0], old[1] * 2, old[2]) if section == 'fft'
               else replace(old, amplitude=old.amplitude * 2))
    win._store_analysis_result(section, 'hidden', 0, ('hidden', 'speed', '1'), changed)
    _return(win, section)
    assert calls == []
    assert all(c.has_result() for c in canvases)
    win._store_analysis_result(section, peer.view_id, panes - 1, key, changed)
    _return(win, section)
    assert calls == [2 * panes - 1]
    assert jobs == []


@pytest.mark.parametrize('section', ['fft', 'fft_time', 'order'])
def test_shared_result_replacement_and_detach_only_revoke_the_peer(
    two_file_win, monkeypatch, section,
):
    from mf4_analyzer.ui.main_window.analysis_source_scope import detach_analysis_files

    win = two_file_win
    host, peer = _pair_with_results(win, section, shared=True)
    jobs = _arm_compute_spies(monkeypatch, win)
    a, b = [win._canvas_for_view_pane(section, view, 0) for view in (host, peer)]
    pane = peer.panes[0]
    request, (key,) = pane.result_binding.request, pane.result_binding.keys
    assert host.panes[0].result_binding.keys == (key,)
    old = win.analysis_caches[section].get(key)
    changed = ((old[0], old[1] * 4, old[2]) if section == 'fft'
               else replace(old, amplitude=old.amplitude * 4))
    win._store_analysis_result(section, host.view_id, 0, key, changed)
    _return(win, section)
    for canvas in (a, b):
        if section == 'fft':
            assert canvas._entries[0]['amp_for_xlim'] is changed[1]
        else:
            assert canvas._tracelab_heatmap_picture[1] == win._heatmap_reveal.result_identity(changed)
    win.toolbar._set_mode('time')
    QApplication.processEvents()
    removed, retained = list(win.files)
    pane.sources = [(retained, 'speed')]
    detach_analysis_files(peer, [removed])
    assert not bind_result(pane, request, (key,))
    win.toolbar._set_mode(section)
    QApplication.processEvents()
    assert a.has_result() and not b.has_result()
    assert win.analysis_caches[section].get(key) is changed
    assert pane.sources == [(retained, 'speed')] and pane.result_binding is None
    assert jobs == []


def test_nonfocused_fft_auto_source_and_catalog_changes_leave_manual_plot_intact(
    two_file_win, monkeypatch,
):
    win = two_file_win
    fid = list(win.files)[1]
    win.files[fid].channel_metadata = {
        'speed': {'quantity': 'acceleration', 'unit': 'm/s²', 'db_reference': '5e-6'},
    }
    host, peer = _pair_with_results(win, 'fft', fft_db=True)
    assert win.focus_comparison('fft', host.view_id, 0)
    a, b = [win._canvas_for_view_pane('fft', view, 0) for view in (host, peer)]
    manual, auto = a._amp_curves[0], b._amp_curves[0]
    jobs = _arm_compute_spies(monkeypatch, win)
    assert b._entries[0]['db_reference_resolution'].value == pytest.approx(5e-6)
    win.files[fid].channel_metadata['speed']['db_reference'] = '9e-6'
    _return(win, 'fft')
    assert a._amp_curves[0] is manual
    assert b._amp_curves[0] is not auto
    assert b._entries[0]['db_reference_resolution'].value == pytest.approx(9e-6)
    np.testing.assert_allclose(b._entries[0]['amp'], 20 * np.log10(2 / 9e-6))
    auto = b._amp_curves[0]
    store = win.db_reference_store
    assert store.save(overrides=[], custom=[], hidden_builtin_ids=[],
                      prefer_channel_metadata=True).ok
    _return(win, 'fft')
    assert a._amp_curves[0] is manual and b._amp_curves[0] is not auto
    assert jobs == []


@pytest.mark.parametrize("section", ["fft_time", "order"])
def test_nonfocused_slice_and_manual_range_survive_without_matrix_replacement(
    two_file_win, section,
):
    win = two_file_win
    host, peer = _pair_with_results(win, section)
    assert win.focus_comparison(section, host.view_id, 0)
    a, b = [win._canvas_for_view_pane(section, view, 0) for view in (host, peer)]
    assert b._slice_curve is not None
    b.set_slice_direction('y')
    b._select_slice_at(0.15, 5.0 if section == 'order' else 40.)
    b._plot.setXRange(0.1, 0.4, padding=0.)
    b._emit_viewport_intent('user', ('x',))
    assert peer.panes[0].viewport_origin['x'] == 'user'
    assert host.panes[0].viewport_origin['x'] == 'auto'
    before = tuple(values.copy() for values in b._slice_curve.getData())
    index = b._slice_y_idx
    assert len(before[0]) > 1
    matrix = b._matrix_disp
    _return(win, section)
    assert b._slice_dir == 'y' and b._slice_y_idx == index
    assert b.capture_xy_viewport()[0] == pytest.approx((0.1, 0.4))
    for old, now in zip(before, b._slice_curve.getData()):
        np.testing.assert_allclose(old, now)
    assert b._matrix_disp is matrix
    # An actual presentation change on B must still repaint that pane.
    root_matrix = a._matrix_disp
    peer.params['db_reference'] = 7.
    _return(win, section)
    assert a._matrix_disp is root_matrix and b._matrix_disp is not matrix


def test_unsupported_preview_revision_never_materializes_a_lazy_channel():
    from types import SimpleNamespace
    from mf4_analyzer.ui.main_window.reveal_source import source_facts

    frame = SimpleNamespace(
        is_channel_frame=True, materialized_column_names=lambda: (),
        get_column=lambda _: pytest.fail("must not materialize while checking reuse"),
    )
    fd = SimpleNamespace(
        source_closed=False, logical_hidden=set(), is_native=False, time_axis_revision=1,
        data=frame, logical_channels={'unversioned': {}},
    )
    assert source_facts(fd, 'unversioned') is None
    assert source_facts(fd, 'lazy') is None


@pytest.mark.parametrize('cross_view', [False, True])
def test_real_fft_first_return_retains_spectrum_and_preview(two_file_win, cross_view):
    win = two_file_win
    win.show()
    win.toolbar._set_mode('fft')
    _seed_active_analysis_attachments(win)
    QApplication.processEvents()
    manager = win.analysis_managers['fft']
    host = manager.get(0)
    fid_a, fid_b = win.files
    host.panes[0].sources = [(fid_a, 'speed')]
    if cross_view:
        win._apply_active_analysis_context('fft')
        win.do_fft()
        manager.new_view()
        peer = manager.get(manager.active)
        peer.attached_file_ids = [fid_b]
        peer.panes[0].sources = [(fid_b, 'torque')]
        win._apply_active_analysis_context('fft')
        win.do_fft()
        manager.set_active(0)
        assert win.open_comparison('fft', host.view_id, peer.view_id)
        assert win.focus_comparison('fft', peer.view_id, 0)
        canvases = [win._canvas_for_view_pane('fft', view, 0) for view in (host, peer)]
    else:
        win._on_analysis_split('fft', True)
        host.panes[1].sources = [(fid_b, 'torque')]
        win._apply_active_analysis_context('fft')
        win.do_fft()
        canvases = [win._analysis_page('fft').pane_canvas(i) for i in range(2)]
    QApplication.processEvents()
    curves = [(c._amp_curves[0], c._time_curves[0]) for c in canvases]
    _return(win, 'fft')
    assert [(c._amp_curves[0], c._time_curves[0]) for c in canvases] == curves


@pytest.mark.parametrize('section', ['fft_time', 'order'])
def test_committed_levels_can_reuse_live_matrix_but_pending_request_cannot(
    two_file_win, monkeypatch, section,
):
    win = two_file_win
    host, peer = _pair_with_results(win, section)
    a, b = [win._canvas_for_view_pane(section, view, 0) for view in (host, peer)]
    original = tuple(a._img.getLevels())
    edit = dict(z_auto=False, z_floor=-43., z_ceiling=-11.)
    assert win._commit_heatmap_color_edit(section, b, edit, 'colorbar')
    method = 'plot_result' if section == 'fft_time' else 'plot_or_update_heatmap'
    paint = getattr(b, method)
    calls = []

    def record(*args, **kwargs):
        calls.append(1)
        return paint(*args, **kwargs)

    monkeypatch.setattr(b, method, record)
    _return(win, section)
    assert calls == []
    assert tuple(b._img.getLevels()) == pytest.approx((-43., -11.))
    assert tuple(a._img.getLevels()) == pytest.approx(original)
    # This change has not been resolved and committed to the color owner.
    peer.params['z_floor'] = -68.
    _return(win, section)
    assert calls == [1]
    assert tuple(b._img.getLevels()) == pytest.approx((-68., -11.))
