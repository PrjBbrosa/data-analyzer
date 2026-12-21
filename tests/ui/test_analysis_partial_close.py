"""Closing a file must reconcile the painted analysis panes with their bindings."""
import pytest
from PyQt5.QtGui import QImage

from mf4_analyzer.ui.ultraview_state import PreviewMeta, UltraViewRef
from tests._helpers.import_tasks import wait_for_imports
from tests.ui.test_analysis_multiview_integration import (
    _split_fft_time_two_sources, _split_order_two_sources, two_file_win,
)
from tests.ui.test_comparison_section_reveal import _pair_with_results
from tests.ui.test_frf_multichannel import (
    H_2F, H_HALF, SHORT, _select_group, _status, _wait_idle, frf_win,
)


def _compute_split(win, section, qtbot):
    win.resize(1400, 820)
    win.show()
    qtbot.waitExposed(win)
    if section == "fft_time":
        _, page = _split_fft_time_two_sources(win)
        win.do_fft_time()
    elif section == "order":
        _, page, _ = _split_order_two_sources(win)
        win.do_order_time()
    else:
        win.toolbar._set_mode(section)
        win._attach_files_to_active_context(list(win.files))
        win._on_analysis_split(section, True)
        page = win._analysis_page(section)
        state = win.analysis_managers[section].get(0)
        for index, fid in enumerate(win.files):
            page.set_focused_index(index)
            if section == "fft":
                win.navigator.set_checked_channels([(fid, "speed")])
            else:
                pane = state.panes[index]
                pane.input_source = (fid, "speed")
                pane.set_output_sources([(fid, "torque")])
                win._apply_frf_sources(state, pane_idx=index)
                win.inspector.frf_ctx.spin_t_win.setValue(0.25)
                assert win.do_frf()
                qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy(section))
        page.set_focused_index(0)
        if section == "fft":
            win.do_fft()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy(section))
    qtbot.waitUntil(lambda: all(page.pane_canvas(i).has_result() for i in (0, 1)))
    qtbot.waitUntil(lambda: all(
        page.pane_canvas(i).capture_quality_settled() for i in (0, 1)
    ))
    return page


def _export(win):
    pixmap = win.chart_stack.capture_explicit_export_pixmap()
    assert not pixmap.isNull()
    return pixmap.toImage().convertToFormat(QImage.Format_RGB32)


@pytest.mark.parametrize("section", ["fft", "fft_time", "order", "frf"])
@pytest.mark.parametrize("closed", [1, 0])
def test_close_retires_only_the_removed_pane(
    two_file_win, section, closed, qtbot, qapp, monkeypatch, tmp_path,
):
    win = two_file_win
    page = _compute_split(win, section, qtbot)
    state = win.analysis_managers[section].get(0)
    removed, kept = page.pane_canvas(closed), page.pane_canvas(1 - closed)
    fid = list(win.files)[closed]
    binding = state.panes[1 - closed].result_binding
    assert binding is not None and state.panes[closed].result_binding is not None
    page.set_focused_index(1 - closed)
    qapp.processEvents()
    # Heatmap slice columns can give the two canvases unequal widths.
    widths = [page.pane_canvas(i).grab_pixmap(scale=2.0).width() for i in (0, 1)]

    def side(image, index):
        width = widths[index]
        return image.copy(index * (image.width() - width), 0, width, image.height())

    before = _export(win)
    if section == "fft":
        old = removed._amp_curves[0]
        old.hide()
        assert side(_export(win), closed) != side(before, closed)
        old.show()
    monkeypatch.setattr(win, "_confirm_global_file_close", lambda *a, **kw: True)
    win.navigator.file_group_close_requested.emit([fid])
    assert fid not in win.files
    assert state.panes[closed].result_binding is None
    assert state.panes[1 - closed].result_binding is binding
    assert not removed.has_result() and kept.has_result()
    after = _export(win)
    assert side(after, closed) != side(before, closed)
    assert side(after, 1 - closed) == side(before, 1 - closed)
    if section == "fft":
        assert not removed._amp_curves and kept._amp_curves
        assert not removed.has_time_preview() and kept.has_time_preview()
    elif section == "frf":
        assert not removed._pair_draws and kept._pair_draws
    else:
        assert removed._img.image is None and kept._img.image is not None

    path = str(tmp_path / "after.png")
    monkeypatch.setattr("mf4_analyzer.ui.chart_stack.QFileDialog.getSaveFileName",
                        lambda *a: (path, "PNG (*.png)"))
    page.focused_card().toolbar.save_figure()
    assert QImage(path).convertToFormat(QImage.Format_RGB32) == after
    # Read the real virtual clipboard offscreen. Avoid changing the user's
    # clipboard if this test also runs in a foreground session.
    if qapp.platformName() == "offscreen":
        monkeypatch.setattr(win._copy_thumbnail, "present", lambda pix: None)
        win.chart_stack._copy_card_image(page.focused_card())
        copied = qapp.clipboard().image()
        qapp.clipboard().clear()
    else:
        captures = []
        monkeypatch.setattr(win, "_publish_copied_pixmap", captures.append)
        win.chart_stack._copy_card_image(page.focused_card())
        copied = captures[0].toImage()
    assert copied.convertToFormat(QImage.Format_RGB32) == after
    page.set_focused_index(closed)
    qapp.processEvents()
    assert not removed.has_result() and kept.has_result()


def test_comparison_close_removes_peer_picture_not_host(two_file_win, qapp):
    win = two_file_win
    host, peer = _pair_with_results(win, "fft")
    page = win._analysis_page("fft")
    canvas = page.peer_cards()[0].canvas
    fid = peer.panes[0].sources[0][0]
    assert canvas.has_result()
    win._close(fid, force=True)
    qapp.processEvents()
    assert peer.panes[0].result_binding is None
    assert not canvas.has_result()
    assert host.panes[0].result_binding is not None
    assert page.pane_canvas(0).has_result()


def test_hidden_split_revokes_old_binding_even_if_draft_changed(two_file_win, qtbot, qapp):
    win = two_file_win
    page = _compute_split(win, "fft", qtbot)
    state = win.analysis_managers["fft"].get(0)
    keep, drop = win.files
    win.toolbar._set_mode("time")
    qapp.processEvents()
    state.panes[1].sources = [(keep, "speed")]
    ref = UltraViewRef("fft", state.view_id)
    image = QImage(64, 64, QImage.Format_ARGB32)
    image.fill(0xff336699)
    store = win._ultraview.store
    assert store.publish(ref, image, digest="old", meta=PreviewMeta(ref=ref, title="fft"))
    win._close(drop, force=True)
    assert state.panes[1].sources == [(keep, "speed")]
    assert state.panes[1].result_binding is None
    assert not page.pane_canvas(1).has_result()
    entry = store.get(ref)
    assert entry is None or not store.image_valid(entry.image)
    win.toolbar._set_mode("fft")
    qapp.processEvents()
    assert not page.pane_canvas(1).has_result() and page.pane_canvas(0).has_result()


@pytest.mark.parametrize("section", ["fft", "fft_time", "order", "frf"])
def test_cancel_unrelated_group_and_final_close(two_file_win, section, qtbot, tmp_path, monkeypatch):
    win = two_file_win
    page = _compute_split(win, section, qtbot)
    state = win.analysis_managers[section].get(0)
    keep, drop = win.files
    third = tmp_path / "third.csv"
    third.write_bytes((tmp_path / "sample2.csv").read_bytes())
    win._load_one(str(third))
    wait_for_imports(win)
    other, = set(win.files) - {keep, drop}
    page.set_focused_index(1)
    binding = state.panes[1].result_binding
    monkeypatch.setattr(win, "_confirm_global_file_close", lambda *a, **kw: False)
    win._close_files([other, drop])
    assert other in win.files and state.panes[1].result_binding is binding
    assert all(page.pane_canvas(i).has_result() for i in (0, 1))
    win._close(other, force=True)
    assert state.panes[1].result_binding is binding
    assert all(page.pane_canvas(i).has_result() for i in (0, 1))
    win._load_one(str(third))
    wait_for_imports(win)
    other, = set(win.files) - {keep, drop}
    monkeypatch.setattr(win, "_confirm_global_file_close", lambda *a, **kw: True)
    win._close_files([other, drop])
    assert list(win.files) == [keep]
    assert page.pane_canvas(0).has_result() and not page.pane_canvas(1).has_result()
    win._close(keep, force=True)
    assert not win.files and not page.pane_canvas(0).has_result()


@pytest.mark.parametrize("route", ["group", "dbc"])
def test_multi_source_fft_clears_once_and_keeps_surviving_remark(
    two_file_win, qtbot, tmp_path, monkeypatch, route,
):
    win = two_file_win
    keep, drop = win.files
    third = tmp_path / "third.csv"
    third.write_bytes((tmp_path / "sample2.csv").read_bytes())
    win._load_one(str(third))
    wait_for_imports(win)
    other, = set(win.files) - {keep, drop}
    win.toolbar._set_mode("fft")
    win._attach_files_to_active_context(list(win.files))
    win.navigator.set_checked_channels([(fid, "speed") for fid in win.files])
    win.do_fft()
    canvas = win._analysis_page("fft").pane_canvas(0)
    qtbot.waitUntil(canvas.has_result)
    canvas.set_remark_enabled(True)
    canvas.add_remark_at("amp", 10, 1)
    canvas.set_remark_enabled(False)
    remark, = canvas.snapshot_remarks()
    canvas.restore_remarks([dict(remark, source=[fid, "speed"]) for fid in win.files])
    calls = []
    reset = canvas.full_reset

    def reset_once():
        calls.append(True)
        reset()

    monkeypatch.setattr(canvas, "full_reset", reset_once)
    if route == "group":
        monkeypatch.setattr(win, "_confirm_global_file_close", lambda *a, **kw: True)
        win._close_files([drop, other])
    else:
        win._close_replaced_can_sources([drop, other], [keep])
    assert calls == [True]
    assert not canvas.has_result() and not canvas.has_time_preview()
    pane = win.analysis_managers["fft"].get(0).panes[0]
    assert pane.sources == [(keep, "speed")]
    assert [item["source"] for item in pane.remarks] == [[keep, "speed"]]
    assert canvas.snapshot_remarks() == pane.remarks


@pytest.mark.parametrize("drop", ["hammer", "short"])
def test_partial_frf_group_retires_legend_and_old_pair_status(frf_win, qtbot, drop):
    win, state = frf_win
    pane = _select_group(win, state, (H_2F, SHORT, H_HALF))
    win.do_frf()
    _wait_idle(win, qtbot)
    assert _status(win, state)[SHORT][0] == "failed"
    canvas = win.chart_stack.page_frf.pane_canvas(0)
    assert canvas.has_result()
    win._close(drop, force=True)
    assert pane.result_binding is None and not canvas.has_result()
    assert not canvas._legend.rows()
    assert not win.frf_pair_status_lines(state, 0, canvas)
    expected = [] if drop == "hammer" else [H_2F, H_HALF]
    assert list(pane.output_sources) == expected


def test_hidden_late_heatmap_does_not_return_to_reused_view(two_file_win, qapp):
    win = two_file_win
    fids, page = _split_fft_time_two_sources(win)
    win.do_fft_time()
    coordinator = win._fft_time_coordinator
    ctx = next(c for c in coordinator._pending.values() if c["fid"] == fids[1])
    win.toolbar._set_mode("time")
    win._close(fids[1], force=True)
    manager = win.analysis_managers["fft_time"]
    manager.new_view(activate=False)
    manager.reorder(0, 1)
    manager.reset_view_to_default(1, preserve_view_id=True, emit=False)
    replacement = manager.get(1)
    assert replacement.view_id == ctx["view_id"]
    replacement.attached_file_ids = [fids[0]]
    replacement.add_pane()
    replacement.panes[1].sources = [(fids[0], "speed")]
    coordinator._on_job_finished("fft_time", ctx, object())
    assert win.analysis_caches["fft_time"].get(ctx["analysis_key"]) is None
    win.toolbar._set_mode("fft_time")
    qapp.processEvents()
    assert replacement.panes[1].result_binding is None
    assert not page.pane_canvas(1).has_result()


def test_cold_analysis_pages_stay_unbuilt_when_removing_draft(two_file_win):
    win = two_file_win
    drop = next(iter(win.files))
    for section, manager in win.analysis_managers.items():
        state = manager.get(0)
        state.attached_file_ids = [drop]
        state.panes[0].sources = [(drop, "speed")]
        assert not win.chart_stack.peek_analysis_page(section).is_ready()
    win._close(drop, force=True)
    for section, manager in win.analysis_managers.items():
        assert not manager.get(0).panes[0].sources
        assert not win.chart_stack.peek_analysis_page(section).is_ready()
