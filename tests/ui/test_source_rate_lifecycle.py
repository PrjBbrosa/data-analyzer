"""Keep analysis clocks tied to the selected source through unrelated closes."""
import json

import numpy as np
import pandas as pd
import pytest
from PyQt5.QtCore import Qt

from mf4_analyzer.ui.main_window import MainWindow
from tests._helpers.analysis_views import assert_controls_show_view
from tests._helpers.import_tasks import wait_for_imports


def _loaded(qtbot, tmp_path, section, *, jitter=False):
    win = MainWindow()
    qtbot.addWidget(win)
    win.show()
    qtbot.waitExposed(win)
    tone = 10 if section == "fft" else 100
    for name, rate in zip("ABC", (10 * tone, 20 * tone, 40 * tone)):
        path = tmp_path / f"{name}.csv"
        t = np.arange(9001) / rate
        if name == "B" and jitter:
            t[1::2] += 0.0001
        pd.DataFrame({
            "time": t, "speed": np.sin(2 * np.pi * tone * t), "rpm": 1200.,
        }).to_csv(path, index=False)
        win.load_file(str(path))
        wait_for_imports(win)
    win.toolbar._set_mode(section)
    win._attach_files_to_active_context(list(win.files))
    win.navigator.set_active(next(iter(win.files)))
    return win


def _select(combo, target):
    combo.setCurrentIndex(next(i for i in range(combo.count()) if combo.itemData(i) == target))


def _compute_heatmap(win, qtbot, section):
    ctx = win._analysis_ctx(section)
    (ctx.btn_ot if section == "order" else ctx.btn_compute).click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy(section))
    key, = win.analysis_managers[section].get(0).panes[0].result_binding.keys
    return win.analysis_caches[section].get(key).amplitude


def _compute_order(win, qtbot):
    win.inspector.order_ctx.btn_ot.click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("order"))
    state = win.analysis_managers["order"].get(0)
    key, = state.panes[0].result_binding.keys
    result = win.analysis_caches["order"].get(key)
    assert result.orders[np.argmax(result.amplitude.mean(axis=0))] == pytest.approx(5.)
    assert result.params.fs == pytest.approx(2000.)
    return result.times


@pytest.mark.parametrize("jitter", [False, True])
def test_close_unrelated_preserves_order_peak_and_project(qtbot, tmp_path, monkeypatch, jitter):
    win = _loaded(qtbot, tmp_path, "order", jitter=jitter)
    a, b, c = win.files
    ctx = win.inspector.order_ctx
    _select(ctx.combo_rpm, (b, "rpm"))
    win.channel_list._channel_item_for(b, "speed").setCheckState(0, Qt.Checked)
    times = _compute_order(win, qtbot)
    assert win._active == a
    monkeypatch.setattr(win, "_confirm_global_file_close", lambda *a, **k: True)
    win.navigator.file_group_close_requested.emit([c])
    assert c not in win.files
    assert ctx.fs() == pytest.approx(2000.)
    if jitter:
        np.testing.assert_array_equal(_compute_order(win, qtbot), times)
    path = tmp_path / "after.tlproj"
    assert win.save_project(path)
    saved = json.loads(path.read_text(encoding="utf-8"))["analysis_views"]["order"]["views"][0]
    assert saved["params"]["fs"] == pytest.approx(2000.)
    np.testing.assert_array_equal(_compute_order(win, qtbot), times)
    win.close_project(already_confirmed=True)
    win.open_project(path)
    wait_for_imports(win)
    assert ctx.fs() == pytest.approx(2000.)
    np.testing.assert_array_equal(_compute_order(win, qtbot), times)


def test_fft_tree_uses_checked_clocks(qtbot, tmp_path):
    win = _loaded(qtbot, tmp_path, "fft")
    a, b, c = win.files
    ctx = win.inspector.fft_ctx
    win.channel_list._channel_item_for(b, "speed").setCheckState(0, Qt.Checked)
    assert ctx.fs() == pytest.approx(200.)
    win.navigator.set_active(c)
    assert ctx.fs() == pytest.approx(200.)
    win.channel_list._channel_item_for(c, "speed").setCheckState(0, Qt.Checked)
    assert ctx.spin_fs.text() == "多采样率"
    assert ctx.fs() is None
    preset = win._build_current_batch_preset()
    assert preset.signal == (b, "speed")
    assert preset.params["fs"] == pytest.approx(200.)
    win.do_fft()
    canvas = win.chart_stack.page_fft.pane_canvas(0)
    assert [row["fid"] for row in canvas._entries] == [b, c]
    for row in canvas._entries:
        assert row["freq"][np.argmax(row["amp"])] == pytest.approx(10., abs=.05)
    win.channel_list._channel_item_for(c, "speed").setCheckState(0, Qt.Unchecked)
    assert ctx.fs() == pytest.approx(200.)
    win.channel_list.btn_none.click()
    assert ctx.fs() is None
    assert "未选" in ctx.spin_fs.text()


def test_fft_combo_and_manual_rate_survive_unrelated_close(qtbot, tmp_path):
    win = _loaded(qtbot, tmp_path, "fft")
    a, b, c = win.files
    ctx = win.inspector.fft_ctx
    _select(ctx.combo_sig, (b, "speed"))
    assert ctx.fs() == pytest.approx(200.)
    ctx.spin_fs.setValue(150.)
    win._close(c, force=True)
    assert ctx.current_signal() == (b, "speed")
    assert ctx.fs() == pytest.approx(150.)
    assert win._build_current_batch_preset().params["fs"] == pytest.approx(150.)
    _select(ctx.combo_sig, (a, "speed"))
    assert ctx.fs() == pytest.approx(100.)


def test_fft_split_restores_equal_and_mixed_selection_rates(qtbot, tmp_path):
    win = _loaded(qtbot, tmp_path, "fft")
    a, b, c = win.files
    ctx = win.inspector.fft_ctx
    win.navigator.set_checked_channels([(b, "speed"), (b, "rpm")])
    win.navigator.channels_changed.emit()
    assert ctx.fs() == pytest.approx(200.)
    win._on_analysis_split("fft", True)
    page = win.chart_stack.page_fft
    page.set_focused_index(1)
    win.navigator.set_checked_channels([(b, "speed"), (c, "speed")])
    win.navigator.channels_changed.emit()
    assert ctx.fs() is None
    win._close(a, force=True)
    page.set_focused_index(0)
    assert ctx.fs() == pytest.approx(200.)
    page.set_focused_index(1)
    assert ctx.spin_fs.text() == "多采样率"
    assert "400 Hz" in ctx.spin_fs.toolTip()
    win._close(c, force=True)
    assert ctx.fs() == pytest.approx(200.)


def test_unrelated_close_preserves_range_specific_native_clock(qtbot, tmp_path):
    from tests._helpers.mf4_factory import write_signal_groups_mf4

    win = _loaded(qtbot, tmp_path, "fft")
    a, b, c = win.files
    k = np.arange(16001)
    t = 3.25 + k / 500 + (k % 2) * .0003 + np.minimum(k, 16000 - k) * .0001
    path = write_signal_groups_mf4(tmp_path / "drift.mf4", [
        [("tone", np.sin(2*np.pi*40*k/500), t, "Nm")],
    ])
    win.request_explicit_native_import(path)
    wait_for_imports(win)
    fid = next(reversed(win.files))
    win._attach_files_to_active_context([fid])
    win.navigator.set_checked_channels([(fid, "tone")])
    win.navigator.channels_changed.emit()
    win._on_time_range_enabled_changed(True)
    win._apply_user_range_commit((3.25, 11.65))
    ctx = win.inspector.fft_ctx
    assert ctx.fs() == pytest.approx(1 / .0021)
    win.navigator.set_active(a)
    win._close(c, force=True)
    assert ctx.fs() == pytest.approx(1 / .0021)
    assert ctx.spin_fs.isReadOnly()
    assert "fs" not in win._build_current_batch_preset().params


@pytest.mark.parametrize("rate", [499.976, 1200.])
def test_active_file_fallback_preserves_saved_order_fs(qtbot, tmp_path, rate):
    win = _loaded(qtbot, tmp_path, "order")
    a, b, c = win.files
    ctx = win.inspector.order_ctx
    _select(ctx.combo_rpm, (b, "rpm"))
    _select(ctx.combo_sig, (a, "speed"))
    if rate == 499.976:  # A rate from a project, finer than the field can type.
        state = win.analysis_managers["order"].get(0)
        state.params = dict(state.params, fs=rate)
        win._apply_analysis_params("order", state)
    else:
        ctx.spin_fs.setValue(rate)
    win.navigator.set_active(c)
    win.toolbar._set_mode("time")
    win._close(c, force=True)
    assert win._active == a
    assert ctx.fs() == rate
    path = tmp_path / "inactive.tlproj"
    assert win.save_project(path)
    saved = json.loads(path.read_text(encoding="utf-8"))["analysis_views"]["order"]["views"][0]
    assert saved["params"]["fs"] == rate
    win.close_project(already_confirmed=True)
    win.open_project(path)
    wait_for_imports(win)
    win.toolbar._set_mode("order")
    assert ctx.fs() == rate


def test_order_cancel_and_group_close_keep_signal_rate(qtbot, tmp_path, monkeypatch):
    win = _loaded(qtbot, tmp_path, "order")
    a, b, c = win.files
    ctx = win.inspector.order_ctx
    _select(ctx.combo_rpm, (b, "rpm"))
    _select(ctx.combo_sig, (b, "speed"))
    ctx.spin_fs.setValue(1700.)
    confirm = iter([False, True])
    monkeypatch.setattr(win, "_confirm_global_file_close", lambda *a, **k: next(confirm))
    win.navigator.file_group_close_requested.emit([a, c])
    assert list(win.files) == [a, b, c]
    assert ctx.fs() == 1700.
    win.navigator.file_group_close_requested.emit([a, c])
    assert list(win.files) == [b]
    assert ctx.fs() == 1700.


def test_dbc_replacement_preserves_unrelated_order_rate(qtbot, tmp_path, monkeypatch):
    pytest.importorskip("can")
    pytest.importorskip("cantools")
    from mf4_analyzer.ui.file_navigator import _FileRow
    from tests._helpers.blf_factory import write_sample_blf, write_two_message_dbc
    from tests._helpers.dbc_choice import stub_dbc_dialog

    win = _loaded(qtbot, tmp_path, "order")
    a, b, c = win.files
    ctx = win.inspector.order_ctx
    _select(ctx.combo_rpm, (b, "rpm"))
    _select(ctx.combo_sig, (b, "speed"))
    ctx.spin_fs.setValue(1750.)
    folder = tmp_path / "dbc"
    folder.mkdir()
    dbc = write_two_message_dbc(folder / "bus.dbc")
    other = write_two_message_dbc(folder / "other.dbc")
    blf = write_sample_blf(tmp_path / "test.blf", n=5)
    stub_dbc_dialog(monkeypatch, win, [dbc])
    win.load_file(str(blf))
    wait_for_imports(win)
    old = next(reversed(win.files))
    row = next(item for item in win.navigator.findChildren(_FileRow) if item.fid == old)
    stub_dbc_dialog(monkeypatch, win, [other])
    row._on_dbc_change_clicked()
    wait_for_imports(win)
    assert old not in win.files and len(win.files) == 4
    assert ctx.current_signal() == (b, "speed")
    assert ctx.fs() == 1750.


@pytest.mark.parametrize("section", ["fft_time", "order"])
def test_old_project_with_derived_values_opens_and_computes_the_same(
    qtbot, tmp_path, section,
):
    win = _loaded(qtbot, tmp_path, section)
    a, b, _c = win.files
    if section == "order":
        _select(win.inspector.order_ctx.combo_rpm, (b, "rpm"))
    win.channel_list._channel_item_for(b, "speed").setCheckState(0, Qt.Checked)
    expected = _compute_heatmap(win, qtbot, section)
    path = tmp_path / "old.tlproj"
    assert win.save_project(path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    params = payload["analysis_views"][section]["views"][0]["params"]
    assert not {"signal", "nfft_preview", "nfft_effective"} & params.keys()
    # An older version saved what its controls showed, here for another file.
    params.update(signal=[a, "rpm"], nfft_preview=64, nfft_effective=64)
    path.write_text(json.dumps(payload), encoding="utf-8")

    win.close_project(already_confirmed=True)
    win.open_project(path)
    wait_for_imports(win)
    win.toolbar._set_mode(section)
    state = win.analysis_managers[section].get(0)
    assert not {"signal", "nfft_preview", "nfft_effective"} & state.params.keys()
    source, = state.panes[0].sources
    assert win._analysis_ctx(section).current_signal() == source
    assert source[1] == "speed"
    assert_controls_show_view(win, section)
    np.testing.assert_array_equal(_compute_heatmap(win, qtbot, section), expected)


@pytest.mark.parametrize("section", ["fft_time", "order"])
def test_fractional_source_rate_is_not_rounded_by_its_field(qtbot, tmp_path, section):
    """The field shows two decimals. The calculation must use the file's rate."""
    win = _loaded(qtbot, tmp_path, section)
    path = tmp_path / "fraction.csv"
    t = np.arange(9001) / 499.9764
    pd.DataFrame({
        "time": t, "speed": np.sin(2 * np.pi * 40 * t), "rpm": 1200.,
    }).to_csv(path, index=False)
    win.load_file(str(path))
    wait_for_imports(win)
    fid = next(reversed(win.files))
    rate = win.files[fid].fs
    assert rate != round(rate, 2)
    win._attach_files_to_active_context([fid])
    ctx = win._analysis_ctx(section)
    if section == "order":
        _select(ctx.combo_rpm, (fid, "rpm"))
    win.channel_list._channel_item_for(fid, "speed").setCheckState(0, Qt.Checked)
    assert ctx.fs() == rate
    _compute_heatmap(win, qtbot, section)
    state = win.analysis_managers[section].get(0)
    assert state.params["fs"] == rate
    win.toolbar._set_mode("time")
    win.toolbar._set_mode(section)
    assert ctx.fs() == rate
    ctx.spin_fs.setValue(480.)
    assert ctx.fs() == 480.


def _picked(win, section, fid):
    """Pick speed of ``fid`` as the only signal of the section's View."""
    ctx = win._analysis_ctx(section)
    if section == "order":
        _select(ctx.combo_rpm, (fid, "rpm"))
    _select(ctx.combo_sig, (fid, "speed"))
    return ctx, win.analysis_managers[section].get(0)


def _saved_params(win, path, section, index=0):
    assert win.save_project(path)
    views = json.loads(path.read_text(encoding="utf-8"))["analysis_views"]
    return views[section]["views"][index]["params"]


@pytest.mark.parametrize("section", ["fft_time", "order"])
@pytest.mark.parametrize("after", ["save", "page", "view", "compute"])
def test_manual_rate_is_in_the_view_as_soon_as_it_is_edited(
    qtbot, tmp_path, section, after,
):
    win = _loaded(qtbot, tmp_path, section)
    a, b, _c = win.files
    ctx, state = _picked(win, section, b)
    assert state.params["fs"] == 2000.
    before = win._project_dirty.revision
    ctx.spin_fs.setValue(1900.)
    assert state.params["fs"] == 1900.
    assert win._project_dirty.revision > before
    if after == "save":
        assert _saved_params(win, tmp_path / "now.tlproj", section)["fs"] == 1900.
    elif after == "page":
        win.toolbar._set_mode("time")
        win.toolbar._set_mode(section)
    elif after == "view":
        manager = win.analysis_managers[section]
        win._on_analysis_new(section)
        qtbot.waitUntil(lambda: manager.active == 1)
        win._attach_files_to_active_context([a])
        _select(ctx.combo_sig, (a, "speed"))
        assert manager.get(1).params["fs"] == win.files[a].fs
        win._on_analysis_switch(section, 0)
    else:
        _compute_heatmap(win, qtbot, section)
        if section == "order":  # FFT vs Time computes on the file's own clock.
            key, = state.panes[0].result_binding.keys
            assert win.analysis_caches[section].get(key).params.fs == pytest.approx(1900.)
    assert state.params["fs"] == ctx.fs() == 1900.
    assert_controls_show_view(win, section)


@pytest.mark.parametrize("section", ["fft_time", "order"])
def test_a_new_source_replaces_the_manual_rate_at_once(qtbot, tmp_path, section):
    win = _loaded(qtbot, tmp_path, section)
    _a, b, c = win.files
    ctx, state = _picked(win, section, b)
    ctx.spin_fs.setValue(1900.)
    _select(ctx.combo_sig, (c, "speed"))
    assert state.params["fs"] == ctx.fs() == 4000.
    assert _saved_params(win, tmp_path / "now.tlproj", section)["fs"] == 4000.
    assert_controls_show_view(win, section)


@pytest.mark.parametrize("section", ["fft_time", "order"])
def test_manual_rate_returns_after_a_view_without_an_editable_rate(
    qtbot, tmp_path, section,
):
    """A read-only Fs field must not replace the rate of the next View."""
    from tests._helpers.mf4_factory import write_signal_groups_mf4

    win = _loaded(qtbot, tmp_path, section)
    _a, b, _c = win.files
    ctx, state = _picked(win, section, b)
    ctx.spin_fs.setValue(1900.)
    t = np.arange(4001) / 500
    win.request_explicit_native_import(write_signal_groups_mf4(
        tmp_path / "own.mf4", [[("tone", np.sin(2 * np.pi * 40 * t), t, "Nm")]],
    ))
    wait_for_imports(win)
    native = next(reversed(win.files))
    win._on_analysis_new(section)
    manager = win.analysis_managers[section]
    qtbot.waitUntil(lambda: manager.active == 1)
    win._attach_files_to_active_context([native])
    _select(ctx.combo_sig, (native, "tone"))
    assert ctx.spin_fs.isReadOnly()
    win._on_analysis_switch(section, 0)
    assert not ctx.spin_fs.isReadOnly()
    assert state.params["fs"] == ctx.fs() == 1900.


@pytest.mark.parametrize("section", ["fft_time", "order"])
def test_old_project_without_a_rate_gets_the_rate_of_its_source(qtbot, tmp_path, section):
    win = _loaded(qtbot, tmp_path, section)
    _a, b, _c = win.files
    ctx, _state = _picked(win, section, b)
    path = tmp_path / "old.tlproj"
    assert win.save_project(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["analysis_views"][section]["views"][0]["params"]["fs"]
    path.write_text(json.dumps(data), encoding="utf-8")
    ctx.spin_fs.setValue(1900.)
    win.close_project(already_confirmed=True)
    win.open_project(path)
    wait_for_imports(win)
    assert win.analysis_managers[section].get(0).params["fs"] == ctx.fs() == 2000.


@pytest.mark.parametrize("section", ["fft", "fft_time", "order"])
def test_first_reference_edit_makes_the_view_manual_at_once(qtbot, tmp_path, section):
    """The control reports the value first and turns Manual afterwards."""
    win = _loaded(qtbot, tmp_path, section)
    ctx = win._analysis_ctx(section)
    state = win._analysis_state_for_capture(section)
    assert state.params["db_reference_mode"] == "auto"
    editor = ctx.spin_db_ref
    editor.lineEdit().setText("7.5")
    editor._commit_or_revert()
    assert (state.params["db_reference_mode"], state.params["db_reference"]) == ("manual", 7.5)
    assert_controls_show_view(win, section)
