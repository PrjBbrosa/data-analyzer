"""Selected clocks belong to the visible source, not the last spinbox value."""
from dataclasses import replace

import numpy as np
import pytest

from mf4_analyzer.io.file_data import FileData
from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore
from mf4_analyzer.ui.time_xaxis import native_catalog_line
from tests.ui.test_heatmap_multichannel_views import _register_tf_sources, win  # noqa: F401
from tests.ui.test_heatmap_tree_selection import _check, _tree


def _setup(win, section):
    _register_tf_sources(win)
    k = np.arange(16001)
    t = 3.25 + k / 500 + (k % 2) * .0003
    # Same overall rate, different selected mean.
    t += np.minimum(k, 16000 - k) * .0001
    store = NativeSignalStore.build(
        "record",
        (AxisSpec("a", "a", "time", "s", t), AxisSpec("b", "b", "time", "s", [1.])),
        (ChannelSpec(0, 1, "tone", "a", np.sin(2*np.pi*40*k/500)),
         ChannelSpec(1, 1, "once", "b", [1.])),
    )
    win.files["record"] = FileData.from_native_store("record.mf4", store)
    win.toolbar._set_mode(section)
    win.chart_stack.ensure_analysis_page_ready(section)
    state = win.analysis_managers[section].get(0)
    state.attached_file_ids = list(win.files)
    _tree(win, section)
    return win._analysis_ctx(section)


@pytest.mark.parametrize("section", ["fft", "fft_time", "order"])
def test_selected_rate_updates_and_does_not_leak_to_batch(win, section):
    ctx = _setup(win, section)
    if section == "order":
        ctx.set_rpm_mode("manual")
        ctx.apply_params({"manual_rpm": 1200.})
    key = ("record", "tone")
    _check(win, [key])
    field = ctx.spin_fs if section == "fft" else ctx.pending_fs_label
    assert "约" in field.text() and "500" in field.text()
    win._on_time_range_enabled_changed(True)
    win._apply_user_range_commit((3.25, 11.65))
    assert "476.19" in field.text()
    win._on_time_range_enabled_changed(False)
    _check(win, [("record", "once")])
    assert "单点" in field.text()
    _check(win, [key])
    if section != "fft":
        win._heatmap_multi.selection.prepare(section)
    assert ctx.spin_fs.isReadOnly()
    assert "按该通道时间戳计算" in ctx.spin_fs.toolTip()
    preset = win._build_current_batch_preset()
    assert preset.signal == key and "fs" not in preset.params
    _check(win, [("src_a", "Acc_X")])
    if section != "fft":
        win._heatmap_multi.selection.prepare(section)
    assert not ctx.spin_fs.isReadOnly()


def test_current_fft_batch_never_inherits_1000_hz(win, tmp_path):
    import pandas as pd
    from mf4_analyzer.batch import BatchRunner, BatchOutput

    ctx = _setup(win, "fft")
    _check(win, [("src_a", "Acc_X")])
    ctx.set_fs(1000.)
    _check(win, [("record", "tone")])
    assert "多采样率" in native_catalog_line(win.files["record"])
    ctx.btn_fft.click()
    pane = win.analysis_managers["fft"].get(0).panes[0]
    key, = pane.result_binding.keys
    result = win.analysis_caches["fft"].get(key)
    frequency, amplitude, _ = result
    preset = win._build_current_batch_preset()
    assert preset.signal == ("record", "tone") and "fs" not in preset.params
    preset = replace(preset, outputs=BatchOutput(export_data=True, export_image=False))
    item, = BatchRunner(win.files).run(preset, tmp_path).items
    assert item.status == "done", item.message
    frame = pd.read_csv(item.data_path)
    peak = frame.frequency_hz[frame.amplitude.idxmax()]
    assert item.effective_params["fs"] == pytest.approx(result.effective.fs)
    assert peak == pytest.approx(40., abs=.13)
    assert peak == pytest.approx(frequency[amplitude.argmax()], abs=.13)


def test_shared_clock_frf_multi_output_reuses_selection_and_rechecks_revision(win, qtbot, monkeypatch):
    from mf4_analyzer import analysis_signal_prepare as prep
    from mf4_analyzer.ui.analysis_jobs import AnalysisJobSkipped
    from tests.test_native_frf_clock import recording
    from tests.ui.test_frf_multichannel import _status, _wait_idle

    win.files["record"] = recording()
    win.toolbar._set_mode("frf")
    manager = win.analysis_managers["frf"]
    state = manager.get(manager.active)
    state.attached_file_ids = ["record"]
    win._refresh_analysis_candidates("frf")
    pane = state.panes[0]
    pane.input_source = ("record", "x")
    pane.set_output_sources([("record", "y"), ("record", "other"), ("record", "bad")])
    win._apply_frf_sources(state, pane_idx=0)
    rebuild = prep.rebuild_native_time_axis
    grids = []

    def count_grids(*args, **kwargs):
        grids.append(rebuild(*args, **kwargs))
        return grids[-1]

    monkeypatch.setattr(prep, "rebuild_native_time_axis", count_grids)
    assert win.do_frf()
    _wait_idle(win, qtbot)
    status = _status(win, state)
    assert status[("record", "y")][0] == "computed"
    assert "无法确认相位" in status[("record", "other")][1]
    assert "失效" in status[("record", "bad")][1]
    key, = win.frf_bound_pair_keys(pane)
    result = win.analysis_caches["frf"].get(key)
    assert result.effective.fs == 500.
    assert "原值保留" in win._frf_pair_detail("y", result)
    job = win._frf_group_candidates(state, 0)[0]["job"]
    assert len(grids) == 1
    win.files["record"] = recording(phase=.25)
    with pytest.raises(AnalysisJobSkipped, match="排队期间已变化"):
        job.prepare()


def test_native_split_selection_restored_from_original_stamps(win, tmp_path, qtbot):
    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers.mf4_factory import write_signal_groups_mf4

    k = np.arange(16001)
    t = 3.25 + k / 500 + (k % 2) * .0003 + np.minimum(k, 16000 - k) * .0001
    path = write_signal_groups_mf4(tmp_path / "drift.mf4", [
        [("tone", np.sin(2*np.pi*40*k/500), t, "Nm")],
    ])
    win.request_explicit_native_import(path)
    qtbot.waitUntil(lambda: not win._imports.busy, timeout=20000)
    fid, = win.files
    win.toolbar._set_mode("fft")
    win.chart_stack.ensure_analysis_page_ready("fft")
    win._attach_files_to_active_context([fid])
    win.navigator.set_checked_channels([(fid, "tone")])
    win.navigator.channels_changed.emit()
    win._on_analysis_split("fft", True)
    state = win.analysis_managers["fft"].get(0)
    page = win.chart_stack.page_fft
    for idx, span in enumerate(((3.25, 11.65), (20.05, 27.65))):
        page.set_focused_index(idx)
        win.navigator.set_checked_channels([(fid, "tone")])
        win.navigator.channels_changed.emit()
        win._on_time_range_enabled_changed(True)
        win._apply_user_range_commit(span)
        assert state.panes[idx].time_range == span

    def assert_pane_rates(window):
        window.toolbar._set_mode("fft")
        page = window.chart_stack.page_fft
        for idx, rate in ((0, 1/.0021), (1, 1/.0019), (0, 1/.0021)):
            page.set_focused_index(idx)
            ctx = window.inspector.fft_ctx
            assert ctx.spin_fs.isReadOnly()
            assert ctx.fs() == pytest.approx(rate)

    assert_pane_rates(win)
    project = tmp_path / "clock.tlproj"
    assert win.save_project(project)
    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=20000)
    assert_pane_rates(restored)
