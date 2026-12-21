"""Keep analysis clocks tied to the selected source through unrelated closes."""
import json

import numpy as np
import pandas as pd
import pytest
from PyQt5.QtCore import Qt

from mf4_analyzer.ui.main_window import MainWindow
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


@pytest.mark.parametrize("rate", [499.976, 1200.])
def test_active_file_fallback_preserves_saved_order_fs(qtbot, tmp_path, rate):
    win = _loaded(qtbot, tmp_path, "order")
    a, b, c = win.files
    ctx = win.inspector.order_ctx
    _select(ctx.combo_rpm, (b, "rpm"))
    _select(ctx.combo_sig, (a, "speed"))
    if rate == 499.976:
        ctx.apply_params({"fs": rate})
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
