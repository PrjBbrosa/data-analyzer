"""Order computes on the period its signal and its speed channel both recorded.

Plan ``docs/analyzer/plans/2026-12-24-common-time-span-plan.md`` T2. Channels of
one MF4 start and stop at their own instants. A 10 Hz speed is a few
milliseconds shorter than a 500 Hz torque at both ends, which used to refuse
the whole picture.
"""
import numpy as np
import pytest

from mf4_analyzer.ui.main_window import MainWindow
from tests._helpers import multichannel_fixtures as fx
from tests._helpers.mf4_factory import write_signal_groups_mf4
from tests.ui.test_heatmap_multichannel_views import _wait_run
from tests.ui.test_heatmap_tree_selection import _check
from tests.ui.test_source_rate_lifecycle import _select

TORQUE = .005 + np.arange(10001) / 500          # 0.005 - 20.005 s
SPEED = .026 + np.arange(200) / 10              # 0.026 - 19.926 s


def _rpm(t):
    return 600 + 30 * np.asarray(t)


def _tone(order, t):
    return np.sin(2 * np.pi * order * (600 * t + 15 * t * t) / 60)


SPEEDS = {
    "speed": (SPEED, "rpm"),
    "late": (SPEED[50:], "rpm"),                # starts at 5.026 s
    "full": (np.arange(-1, 212) / 10, "rpm"),
    "elsewhere": (SPEED + 100, "rpm"),
    "rack": (SPEED, "mm/s"),
    "reset": (np.r_[SPEED[:120], SPEED[60:]], "rpm"),
}


@pytest.fixture
def order(qtbot, tmp_path, monkeypatch):
    path = write_signal_groups_mf4(tmp_path / "rig.mf4", [
        [("torque", _tone(3, TORQUE), TORQUE, "Nm")],
        [("torque5", _tone(5, TORQUE), TORQUE, "Nm")],
        *([(name, _rpm(t), t, unit)] for name, (t, unit) in SPEEDS.items()),
    ])
    win = MainWindow()
    qtbot.addWidget(win)
    toasts = []
    monkeypatch.setattr(win, "toast", lambda text, level="info", *a, **k: toasts.append((level, text)))
    win.request_explicit_native_import(path)
    qtbot.waitUntil(lambda: not win._imports.busy, timeout=20000)
    fid, = win.files
    assert win.files[fid].is_native
    _enter(win)
    return win, fid, toasts


def _enter(win):
    win.toolbar._set_mode("order")
    win.chart_stack.ensure_analysis_page_ready("order")
    win._attach_files_to_active_context(list(win.files))
    ctx = win.inspector.order_ctx
    ctx.set_rpm_mode("channel")
    ctx.apply_params({"rpm_factor": 1., "samples_per_rev": 64, "max_order": 10.,
                      "order_res": .05, "nfft": None, "nfft_mode": "auto"})
    win._sync_active_analysis_params("order")


def _state(win):
    manager = win.analysis_managers["order"]
    return manager.get(manager.active)


def _choose(win, signal, speed):
    ctx = win.inspector.order_ctx
    _select(ctx.combo_rpm, speed)
    ctx.combo_rpm.activated.emit(ctx.combo_rpm.currentIndex())
    _select(ctx.combo_sig, signal)


def _click(win, qtbot):
    ctx = win.inspector.order_ctx
    assert ctx.btn_ot.isEnabled(), ctx.selection_action.text()
    ctx.btn_ot.click()
    qtbot.waitUntil(lambda: not win._analysis_jobs.is_busy("order"), timeout=20000)


def _result(win, pane=0):
    binding = _state(win).panes[pane].result_binding
    if binding is None or binding.stale:
        return None
    return win.analysis_caches["order"].get(binding.keys[0])


def _period(result):
    return (result.effective.time_axis or {}).get("common_time_span")


def _peak(result):
    return result.orders[result.amplitude.mean(axis=0).argmax()]


def _assert_same(left, right):
    for name in ("times", "orders", "amplitude"):
        np.testing.assert_array_equal(getattr(left, name), getattr(right, name))
    assert left.params == right.params


def _set_range(win, span):
    win._on_time_range_enabled_changed(True)
    win._apply_user_range_commit(span)


def test_sampling_phase_at_both_ends_computes_the_common_period(order, qtbot):
    win, fid, toasts = order
    ctx = win.inspector.order_ctx
    _choose(win, (fid, "torque"), (fid, "speed"))
    previewed = win._order_preview_revs(), ctx._order_nfft_preview()
    _click(win, qtbot)
    result = _result(win)
    assert result is not None, toasts
    inside = TORQUE[(TORQUE >= SPEED[0]) & (TORQUE <= SPEED[-1])]
    period = _period(result)
    assert (period["start"], period["end"]) == (inside[0], inside[-1])
    assert not period["notable"]
    assert result.effective.n_samples == inside.size
    assert _peak(result) == pytest.approx(3., abs=.05)
    assert previewed == (pytest.approx(result.effective.revolutions, abs=1e-6), result.params.nfft)

    # The saved request stays the whole signal, and so does the cache identity.
    pane = _state(win).panes[0]
    assert pane.time_range is None and pane.result_binding.request.time_range is None
    key, = pane.result_binding.keys
    assert '"time_range": null' in key[2]
    assert win._analysis_cache_key_for_view_source(
        "order", _state(win), pane, 0, fid, "torque") == key

    row = f"实际时段：{inside[0]:.3f}–{inside[-1]:.3f} s（信号全长 0.005–20.005 s）"
    assert row in ctx.effective_facts_text().splitlines()
    assert "时段" not in ctx.effective_warnings_text()
    assert toasts[-1] == ("success", "时间-阶次完成 · 1 图")

    ctx.clear_effective_facts()
    _click(win, qtbot)
    assert _result(win) is result and "已用缓存" in toasts[-1][1]
    assert row in ctx.effective_facts_text().splitlines()

    _set_range(win, (inside[0], inside[-1]))
    _click(win, qtbot)
    chosen = _result(win)
    assert chosen is not result and _period(chosen) is None
    _assert_same(chosen, result)


def test_a_late_speed_channel_warns_once_with_both_periods(order, qtbot):
    win, fid, toasts = order
    _choose(win, (fid, "torque"), (fid, "late"))
    toasts.clear()
    _click(win, qtbot)
    result = _result(win)
    assert _period(result)["notable"] and _peak(result) == pytest.approx(3., abs=.05)
    said = [text for level, text in toasts if "共同时段" in text and level == "warning"]
    assert len(said) == 1
    # The floating message stays short enough not to cover the compute button.
    assert "5.027–19.925 s" in said[0] and "信号全长" not in said[0]
    card = win.inspector.order_ctx.effective_warnings_text()
    assert "5.027–19.925 s" in card and "信号全长 0.005–20.005 s" in card


def test_user_range_is_kept_when_the_speed_covers_part_of_it(order, qtbot):
    win, fid, _toasts = order
    _choose(win, (fid, "torque"), (fid, "late"))
    _set_range(win, (2., 15.))
    _click(win, qtbot)
    result, pane = _result(win), _state(win).panes[0]
    assert pane.time_range == pane.result_binding.request.time_range == (2., 15.)
    period = _period(result)
    assert (period["start"], period["end"]) == pytest.approx((5.027, 14.999))
    assert "所选信号 2.001–14.999 s" in win.inspector.order_ctx.effective_facts_text()
    _set_range(win, (period["start"], period["end"]))
    _click(win, qtbot)
    _assert_same(_result(win), result)

    # A range past the signal itself is still the user's to correct.
    _set_range(win, (2., 15.))
    pane.time_range = (2., 30.)
    built, reasons = win._order_build_for_target(_state(win), 0)
    assert built is None and "区间超出该信号覆盖" in reasons[0]


@pytest.mark.parametrize("speed, words", [
    ("elsewhere", ["没有共同时段", "信号 0.005–20.005 s", "转速 100.026–119.926 s"]),
    ("reset", ["严格递增"]),
])
def test_refusals_name_their_own_cause(order, qtbot, speed, words):
    win, fid, toasts = order
    _choose(win, (fid, "torque"), (fid, speed))
    _click(win, qtbot)
    assert _result(win) is None
    level, text = toasts[-1]
    assert level == "warning" and all(word in text for word in words), text
    assert speed == "elsewhere" or "共同时段" not in text


def test_full_coverage_and_manual_speed_use_every_sample(order, qtbot, monkeypatch):
    win, fid, _toasts = order
    spans = []
    load = win._order_inputs
    monkeypatch.setattr(win, "_order_inputs", lambda f, c, span, *a: spans.append(span) or load(f, c, span, *a))
    _choose(win, (fid, "torque"), (fid, "full"))
    _click(win, qtbot)
    covered = _result(win)
    assert set(spans) == {None}
    assert _peak(covered) == pytest.approx(3., abs=.05)
    _choose(win, (fid, "torque"), (fid, "late"))
    win.inspector.order_ctx.set_rpm_mode("manual")
    win.inspector.order_ctx.apply_params({"manual_rpm": 900.})
    win._sync_active_analysis_params("order")
    spans.clear()
    _click(win, qtbot)
    for result in (covered, _result(win)):
        assert _period(result) is None and result.effective.n_samples == TORQUE.size
    assert set(spans) == {None}
    assert "实际时段" not in win.inspector.order_ctx.effective_facts_text()


def test_split_panes_each_use_their_own_common_period(order, qtbot):
    win, fid, toasts = order
    page = win._analysis_page("order")
    page.tabbar.split_requested.emit(win.analysis_managers["order"].active)
    for index, (signal, speed) in enumerate([("torque", "speed"), ("torque5", "late")]):
        page.set_focused_index(index)
        _choose(win, (fid, signal), (fid, speed))
    toasts.clear()
    _click(win, qtbot)
    first, second = _result(win, 0), _result(win, 1)
    assert (_peak(first), _peak(second)) == (pytest.approx(3., abs=.05), pytest.approx(5., abs=.05))
    assert _period(first)["start"] == pytest.approx(.027)
    assert _period(second)["start"] == pytest.approx(5.027)
    assert "实际时段：5.027" in win.inspector.order_ctx.effective_facts_text()
    assert [text for _level, text in toasts if "共同时段" in text] == [toasts[-1][1]]
    assert toasts[-1][1].startswith("时间-阶次完成 · 2 图 · 转速较短，只按共同时段")


def test_multichannel_run_reports_shortened_targets_in_one_message(order, qtbot):
    win, fid, toasts = order
    _choose(win, (fid, "torque"), (fid, "late"))
    _check(win, [(fid, "torque"), (fid, "torque5")])
    toasts.clear()
    win.inspector.order_ctx.btn_ot.click()
    run = _wait_run(qtbot, win, "order")
    assert run.counts()["computed"] == 2
    assert all("5.027–19.925 s" in run.reason(view_id) for view_id in run.targets)
    said, = [item for item in toasts if "共同时段" in item[1]]
    assert said[0] == "warning" and "2 图只计算了共同时段" in said[1]


@pytest.fixture
def tables(qtbot, monkeypatch):
    win = MainWindow()
    qtbot.addWidget(win)
    toasts = []
    monkeypatch.setattr(win, "toast", lambda text, level="info", *a, **k: toasts.append((level, text)))
    series = fx.ChannelSeries
    fx.register_series_file(win, "sig", [
        series("torque", TORQUE, _tone(3, TORQUE), 500., unit="Nm"),
        series("own", TORQUE, _rpm(TORQUE), 500., unit="rpm"),
    ])
    for name, (t, unit) in SPEEDS.items():
        if name != "reset":
            fx.register_series_file(win, name, [series("n", t, _rpm(t), 10., unit=unit)])
    for fid, fd in win.files.items():
        win.navigator.add_file(fid, fd)
    _enter(win)
    return win, toasts


def test_speed_from_another_table_file(tables, qtbot):
    win, toasts = tables
    _choose(win, ("sig", "torque"), ("speed", "n"))
    revolutions = win._order_preview_revs()
    _click(win, qtbot)
    result = _result(win)
    assert result is not None, toasts
    assert _peak(result) == pytest.approx(3., abs=.05)
    assert result.effective.revolutions == pytest.approx(revolutions, abs=1e-6)
    period = _period(result)
    assert (period["start"], period["end"]) == pytest.approx((.027, 19.925))
    _click(win, qtbot)
    assert _result(win) is result
    _set_range(win, (period["start"], period["end"]))
    _click(win, qtbot)
    _assert_same(_result(win), result)


@pytest.mark.parametrize("fixture", ["order", "tables"])
def test_rack_speed_uses_the_selected_rpm_factor(request, fixture, qtbot):
    if fixture == "order":
        win, fid, toasts = request.getfixturevalue(fixture)
        _choose(win, (fid, "torque"), (fid, "rack"))
    else:
        win, toasts = request.getfixturevalue(fixture)
        _choose(win, ("sig", "torque"), ("rack", "n"))
    # The recorded linear speed is twice the motor rpm for this test rig.
    win.inspector.order_ctx.spin_rf.setValue(0.5)
    preview = win._order_preview_revs()
    _click(win, qtbot)
    result = _result(win)
    assert result is not None, toasts
    assert result.effective.revolutions == pytest.approx(preview, abs=1e-6)
    assert _peak(result) == pytest.approx(6., abs=.05)


def test_table_speed_refusals_are_no_longer_called_missing(tables, qtbot):
    win, toasts = tables
    _choose(win, ("sig", "torque"), ("elsewhere", "n"))
    _click(win, qtbot)
    assert _result(win) is None and "没有共同时段" in toasts[-1][1]
    _state(win).panes[0].rpm_source = None
    built, reasons = win._order_build_for_target(_state(win), 0)
    assert built is None and reasons == ["未选择转速通道"]


def test_time_shifted_signal_in_a_table(tables, qtbot):
    from mf4_analyzer.io.channel_edit_log import replay
    from mf4_analyzer.signal.channel_recipe import make_single

    win, toasts = tables
    applied, = replay(win.files["sig"], [
        make_single("moved", "Nm", "time_shift", "torque", 2.).to_dict()])
    assert applied.applied
    win._refresh_analysis_candidates("order")
    _choose(win, ("sig", "moved"), ("sig", "own"))
    _click(win, qtbot)
    result = _result(win)
    assert result is not None, toasts
    period = _period(result)
    assert (period["start"], period["end"]) == pytest.approx((2.005, 20.005))
    assert period["notable"] and "2.005–20.005 s" in toasts[-1][1]
    _choose(win, ("sig", "torque"), ("sig", "own"))
    _click(win, qtbot)
    assert _period(_result(win)) is None


def test_repeat_previews_do_not_compare_the_clocks_again(order, monkeypatch):
    from mf4_analyzer import analysis_signal_prepare

    win, fid, _toasts = order
    _choose(win, (fid, "torque"), (fid, "late"))
    first = win._order_preview_revs()
    monkeypatch.setattr(analysis_signal_prepare, "common_time_span",
                        lambda *a, **k: pytest.fail("the period is already known"))
    assert win._order_preview_revs() == first
