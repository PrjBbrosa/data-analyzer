from unittest.mock import Mock

import numpy as np
import pytest
from PyQt5.QtCore import Qt

from mf4_analyzer.ui.main_window import MainWindow
from mf4_analyzer.ui.main_window import window as window_mod
from mf4_analyzer.ui.main_window.window import TimePlotBuildResult
from mf4_analyzer.ui.plot_risk import PlotRisk, PlotRiskLevel
from mf4_analyzer.ui_kit import load_stylesheet
from tests._helpers.import_tasks import wait_for_imports
from tests.ui.test_view_switch_integration import _make_loaded_window


def _assert_clear(win):
    label = win._plot_risk_label
    assert not label.isVisible()
    assert not label.text() and not label.toolTip()
    assert not label.property("riskLevel")


def _plot_overlay(w, count=5):
    fid = next(iter(w.files))
    w.navigator.set_checked_channels([(fid, f"ch{i}") for i in range(count)])
    w.chart_stack._time_card.btn_overlay.click()
    assert w.canvas_time.has_plotted_result()
    assert w._plot_risk_label.isVisible()
    assert w._plot_risk_label.toolTip()


@pytest.fixture
def overlay_win(qapp, qtbot, tmp_path):
    path = tmp_path / "overlay.csv"
    data = np.arange(1000)
    np.savetxt(path, np.column_stack([data] + [data % i for i in range(2, 12)]),
               delimiter=",", fmt="%d", comments="",
               header="time," + ",".join(f"ch{i}" for i in range(10)))
    return _make_loaded_window(qtbot, qapp, str(path))


def test_close_project_retires_two_million_point_warning(qapp, qtbot, tmp_path):
    path = tmp_path / "dense.csv"
    with path.open("w") as stream:
        stream.write("time,ch0,ch1\n")
        stream.writelines(f"{i},{i % 10},{i % 7}\n" for i in range(1_015_500))
    w = _make_loaded_window(qtbot, qapp, str(path))
    _plot_overlay(w, 2)
    assert "203.1 万点" in w._plot_risk_label.text()
    assert w.close_project(already_confirmed=True)
    qapp.processEvents()
    assert not w.files and not w.navigator.get_checked_channels()
    _assert_clear(w)
    path.write_text("time,ch0,ch1\n0,1,2\n1,2,3\n2,3,4\n")
    w.load_file(str(path))
    wait_for_imports(w)
    qapp.processEvents()
    assert w.files
    _assert_clear(w)


@pytest.mark.parametrize("action", ["uncheck", "empty_view", "hide", "close", "no_data"])
def test_empty_time_picture_retires_warning(overlay_win, qapp, monkeypatch, action):
    w = overlay_win
    _plot_overlay(w)
    if action == "uncheck":
        w.channel_list.btn_none.click()
    elif action == "empty_view":
        w._on_view_new()
    elif action == "hide":
        w.channel_list.set_hidden_channels([r[:2] for r in w.navigator.get_checked_channels()])
        w.plot_time()
    elif action == "close":
        w._close(next(iter(w.files)), force=True)
    else:
        monkeypatch.setattr(w, "_build_time_plot_data", lambda *a, **k: TimePlotBuildResult(rows=[]))
        w.plot_time()
    qapp.processEvents()
    _assert_clear(w)


def test_group_close_cancel_preserves_warning_until_final_source_removed(
    overlay_win, tmp_path, qapp, monkeypatch,
):
    w = overlay_win
    path = tmp_path / "other.csv"
    path.write_text("time,speed\n0,1\n1,2\n2,3\n")
    w.load_file(str(path))
    wait_for_imports(w)
    qapp.processEvents()
    fids = list(w.files)
    assert len(fids) == 2
    _plot_overlay(w)
    prior = w._plot_risk_label.text()
    actions = iter(["abort", "remove"])
    monkeypatch.setattr(w, "_decide_source_removal", lambda *_: next(actions))
    w._close_files(fids)
    qapp.processEvents()
    assert list(w.files) == fids and w._plot_risk_label.text() == prior
    w._close_files(fids)
    qapp.processEvents()
    assert not w.files
    _assert_clear(w)


def test_unchecking_one_by_one_clears_warning_before_last_curve(overlay_win, qapp):
    w = overlay_win
    _plot_overlay(w)
    for fid, channel, _ in w.navigator.get_checked_channels():
        w.channel_list._channel_item_for(fid, channel).setCheckState(0, Qt.Unchecked)
        qapp.processEvents()
        _assert_clear(w)
    assert not w.navigator.get_checked_channels()


def test_failed_rebuild_retires_the_cleared_picture(overlay_win, monkeypatch):
    w = overlay_win
    _plot_overlay(w)

    def fail(*args, **kwargs):
        w.canvas_time.clear()
        raise RuntimeError("render failed")

    monkeypatch.setattr(w.canvas_time, "plot_channels", fail)
    monkeypatch.setattr(w.canvas_time, "try_apply_selection_delta", lambda *a, **k: {})
    with pytest.raises(RuntimeError, match="render failed"):
        w.plot_time()
    _assert_clear(w)


def test_risk_follows_visible_section_and_split_focus(overlay_win, qapp):
    w = overlay_win
    _plot_overlay(w)
    prior = w._plot_risk_label.text()
    w.open_ultraview()
    qapp.processEvents()
    assert w._plot_risk_label.text() == prior
    w._ultraview_sheet.close()
    qapp.processEvents()
    assert w._plot_risk_label.text() == prior
    for section in ("fft", "fft_time", "order", "frf"):
        w.toolbar._set_mode(section)
        qapp.processEvents()
        _assert_clear(w)
    w.toolbar._set_mode("time")
    qapp.processEvents()
    assert w._plot_risk_label.text() == prior
    w._on_view_new()
    qapp.processEvents()
    w.view_manager.set_split(0)
    stack = w.chart_stack
    _assert_clear(w)
    stack.set_focused_card(stack._secondary_card)
    assert w._plot_risk_label.text() == prior
    w._render_view_to_canvas(1, w.canvas_time, update_primary_ui=True)
    assert w._plot_risk_label.text() == prior
    w.toolbar._set_mode("fft")
    qapp.processEvents()
    _assert_clear(w)
    w.toolbar._set_mode("time")
    qapp.processEvents()
    assert w._plot_risk_label.text() == prior
    stack.set_focused_card(stack._time_card)
    _assert_clear(w)
    stack.set_focused_card(stack._secondary_card)
    assert w._plot_risk_label.text() == prior
    w.view_manager.set_split(None)
    qapp.processEvents()
    _assert_clear(w)


def test_dangerous_request_does_not_replace_last_picture_on_cancel(overlay_win, monkeypatch):
    w = overlay_win
    _plot_overlay(w)
    prior = w._plot_risk_label.text()
    monkeypatch.setattr(w, "_confirm_overlay_risk", lambda risk: False)
    risk = _risk(PlotRiskLevel.DANGER)
    monkeypatch.setattr(w, "_estimate_current_time_overlay_risk", lambda *a, **k: risk)
    for _ in range(2):
        assert w.plot_time(user_initiated=True) is False
        assert w._plot_risk_label.text() == prior


@pytest.mark.parametrize("count, level, prompts", [(5, "warning", 0), (10, "danger", 1)])
def test_return_to_accepted_picture_does_not_rebuild_or_prompt_again(
    overlay_win, qapp, monkeypatch, count, level, prompts,
):
    w = overlay_win
    questions = []
    monkeypatch.setattr(w, "_confirm_overlay_risk", lambda risk: questions.append(risk) or True)
    _plot_overlay(w, count)
    build = Mock(wraps=w._build_time_plot_data)
    monkeypatch.setattr(w, "_build_time_plot_data", build)
    revision = w.canvas_time.cursor_data_revision()
    assert len(questions) == prompts
    w.toolbar._set_mode("fft")
    qapp.processEvents()
    w.toolbar._set_mode("time")
    qapp.processEvents()
    assert len(questions) == prompts
    assert w.canvas_time.cursor_data_revision() == revision
    build.assert_not_called()
    assert w._plot_risk_label.isVisible()
    assert w._plot_risk_label.property("riskLevel") == level
    w.plot_time(user_initiated=True)
    assert len(questions) == 2 * prompts


def test_changed_time_selection_still_needs_confirmation_on_return(
    overlay_win, qapp, monkeypatch,
):
    w = overlay_win
    _plot_overlay(w)
    w.toolbar._set_mode("fft")
    qapp.processEvents()
    state = w.view_manager.get(w.view_manager.active)
    state.checked = [(next(iter(w.files)), f"ch{i}") for i in range(10)]
    confirm = Mock(return_value=True)
    monkeypatch.setattr(w, "_confirm_overlay_risk", confirm)
    w.toolbar._set_mode("time")
    qapp.processEvents()
    confirm.assert_called_once()
    assert w._plot_risk_label.property("riskLevel") == "danger"


def _risk(level, *, filter_enabled=False):
    return PlotRisk(
        level=level,
        channel_count=9 if level is PlotRiskLevel.DANGER else 5,
        series_count=9 if level is PlotRiskLevel.DANGER else 5,
        sample_total=6_000_000 if level is PlotRiskLevel.DANGER else 100,
        max_channel_samples=6_000_000 if level is PlotRiskLevel.DANGER else 100,
        filter_enabled=filter_enabled,
        reasons=("测试风险",),
    )


def _checked(count):
    return [("f1", f"ch{i}", "#1f77b4") for i in range(count)]


def _fake_time_data():
    result = TimePlotBuildResult(rows=[
        (
            "ch0",
            True,
            np.array([0.0, 1.0], dtype=float),
            np.array([1.0, 2.0], dtype=float),
            "#1f77b4",
            "V",
            "f1",
        )
    ])
    result.attempted_channel_keys.add(("f1", "ch0"))
    result.successful_channel_keys.add(("f1", "ch0"))
    return result


def _make_window(qapp, qtbot, monkeypatch, *, mode, checked):
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    qapp.processEvents()

    w.files["f1"] = object()
    monkeypatch.setattr(w.channel_list, "get_checked_channels", lambda: list(checked))
    monkeypatch.setattr(w.chart_stack, "plot_mode_for_canvas", lambda _canvas: mode)
    return w


def test_warning_risk_shows_label_without_prompt(qapp, qtbot, monkeypatch):
    checked = _checked(5)
    w = _make_window(qapp, qtbot, monkeypatch, mode="overlay", checked=checked)
    monkeypatch.setattr(
        window_mod,
        "estimate_time_overlay_risk",
        lambda **_kwargs: _risk(PlotRiskLevel.WARNING),
        raising=False,
    )
    monkeypatch.setattr(w, "_build_time_plot_data", lambda *_args, **_kwargs: _fake_time_data())
    monkeypatch.setattr(w.canvas_time, "plot_channels", lambda *_args, **_kwargs: None)

    def fail_question(*_args, **_kwargs):
        raise AssertionError("warning risk must not prompt")

    monkeypatch.setattr(window_mod.QMessageBox, "question", fail_question)

    w._plot_time_on_canvas(w.canvas_time, update_primary_ui=False, user_initiated=True)

    label = w._plot_risk_label
    assert label.isVisible()
    assert label.property("riskLevel") == "warning"


def test_danger_cancel_prompts_and_skips_expensive_plot(qapp, qtbot, monkeypatch):
    checked = _checked(9)
    w = _make_window(qapp, qtbot, monkeypatch, mode="overlay", checked=checked)
    monkeypatch.setattr(
        window_mod,
        "estimate_time_overlay_risk",
        lambda **_kwargs: _risk(PlotRiskLevel.DANGER),
        raising=False,
    )
    calls = {"question": 0, "build": 0, "plot": 0}

    def fake_question(*_args, **_kwargs):
        calls["question"] += 1
        return window_mod.QMessageBox.No

    def fake_build(*_args, **_kwargs):
        calls["build"] += 1
        return _fake_time_data()

    def fake_plot(*_args, **_kwargs):
        calls["plot"] += 1

    monkeypatch.setattr(window_mod.QMessageBox, "question", fake_question)
    monkeypatch.setattr(w, "_build_time_plot_data", fake_build)
    monkeypatch.setattr(w.canvas_time, "plot_channels", fake_plot)

    w._plot_time_on_canvas(w.canvas_time, update_primary_ui=False, user_initiated=True)

    assert calls == {"question": 1, "build": 0, "plot": 0}
    _assert_clear(w)


def test_danger_cancel_reverts_overlay_segment_to_previous_mode(
    qapp, qtbot, monkeypatch
):
    checked = _checked(9)
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    qapp.processEvents()

    w.files["f1"] = object()
    monkeypatch.setattr(w.channel_list, "get_checked_channels", lambda: list(checked))
    monkeypatch.setattr(
        window_mod,
        "estimate_time_overlay_risk",
        lambda **_kwargs: _risk(PlotRiskLevel.DANGER),
        raising=False,
    )
    monkeypatch.setattr(
        window_mod.QMessageBox,
        "question",
        lambda *_args, **_kwargs: window_mod.QMessageBox.No,
    )
    monkeypatch.setattr(
        w,
        "_build_time_plot_data",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("canceling danger prompt must not build plot data")
        ),
    )
    w._last_plot_mode = "subplot"
    w.view_manager.get(w._primary_view_idx).plot_mode = "subplot"

    w.chart_stack._time_card.btn_overlay.click()
    qapp.processEvents()

    assert w.chart_stack.plot_mode() == "subplot"
    assert w.chart_stack._time_card.btn_subplot.isChecked()
    assert not w.chart_stack._time_card.btn_overlay.isChecked()
    assert w.view_manager.get(w._primary_view_idx).plot_mode == "subplot"
    _assert_clear(w)


def test_danger_confirm_allows_plotting(qapp, qtbot, monkeypatch):
    checked = _checked(9)
    w = _make_window(qapp, qtbot, monkeypatch, mode="overlay", checked=checked)
    monkeypatch.setattr(
        window_mod,
        "estimate_time_overlay_risk",
        lambda **_kwargs: _risk(PlotRiskLevel.DANGER),
        raising=False,
    )
    calls = {"question": 0, "build": 0, "plot": 0}

    def fake_question(*_args, **_kwargs):
        calls["question"] += 1
        return window_mod.QMessageBox.Yes

    def fake_build(*_args, **_kwargs):
        calls["build"] += 1
        return _fake_time_data()

    def fake_plot(*_args, **_kwargs):
        calls["plot"] += 1

    monkeypatch.setattr(window_mod.QMessageBox, "question", fake_question)
    monkeypatch.setattr(w, "_build_time_plot_data", fake_build)
    monkeypatch.setattr(w.canvas_time, "plot_channels", fake_plot)

    w._plot_time_on_canvas(w.canvas_time, update_primary_ui=False, user_initiated=True)

    assert calls == {"question": 1, "build": 1, "plot": 1}
    assert w._plot_risk_label.isVisible()
    assert w._plot_risk_label.property("riskLevel") == "danger"


def test_low_risk_non_overlay_primary_path_clears_label(qapp, qtbot, monkeypatch):
    checked = _checked(5)
    w = _make_window(qapp, qtbot, monkeypatch, mode="overlay", checked=checked)
    risks = [_risk(PlotRiskLevel.WARNING), _risk(PlotRiskLevel.OK)]
    modes = ["overlay", "subplot"]
    monkeypatch.setattr(
        window_mod,
        "estimate_time_overlay_risk",
        lambda **_kwargs: risks.pop(0),
        raising=False,
    )
    monkeypatch.setattr(
        w.chart_stack,
        "plot_mode_for_canvas",
        lambda _canvas: modes.pop(0),
    )
    monkeypatch.setattr(w, "_build_time_plot_data", lambda *_args, **_kwargs: _fake_time_data())
    monkeypatch.setattr(w.canvas_time, "plot_channels", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        window_mod.QMessageBox,
        "question",
        lambda *_args, **_kwargs: window_mod.QMessageBox.Yes,
    )

    w._plot_time_on_canvas(w.canvas_time, update_primary_ui=False, user_initiated=True)
    assert w._plot_risk_label.isVisible()

    w._plot_time_on_canvas(w.canvas_time, update_primary_ui=False, user_initiated=True)

    assert not w._plot_risk_label.isVisible()
    assert w._plot_risk_label.text() == ""


def test_status_bar_risk_progress_and_help_controls_do_not_overlap_under_qss(
    qapp, qtbot
):
    from pathlib import Path

    old_sheet = qapp.styleSheet()
    try:
        qapp.setStyle("Fusion")
        load_stylesheet(qapp)
        w = MainWindow()
        qtbot.addWidget(w)
        w.resize(1100, 640)
        w.show()
        qtbot.waitExposed(w)
        qapp.processEvents()

        w._show_plot_risk(_risk(PlotRiskLevel.DANGER, filter_enabled=True))
        token = w._begin_compute_progress("FFT-时间 1/2", total=1000)
        w._update_compute_progress(500, 1000, label="FFT-时间 1/2", token=token)
        qapp.processEvents()

        widgets = [
            w._plot_risk_label,
            w._compute_progress,
            w._help_btn,
            w._update_btn,
        ]
        rects = [(widget.objectName(), widget.geometry()) for widget in widgets]
        bar_rect = w.statusBar.rect()
        for name, rect in rects:
            assert bar_rect.contains(rect), (
                f"{name} {rect.getRect()} must stay inside status bar "
                f"{bar_rect.getRect()}"
            )

        for idx, (left_name, left_rect) in enumerate(rects):
            for right_name, right_rect in rects[idx + 1:]:
                separated = (
                    left_rect.right() < right_rect.left()
                    or right_rect.right() < left_rect.left()
                    or left_rect.bottom() < right_rect.top()
                    or right_rect.bottom() < left_rect.top()
                )
                assert separated, (
                    f"{left_name} {left_rect.getRect()} overlaps "
                    f"{right_name} {right_rect.getRect()}"
                )
    finally:
        qapp.setStyleSheet(old_sheet)


def test_estimate_overlay_risk_uses_checked_range_and_effective_filter(
    qapp, qtbot, monkeypatch
):
    w = MainWindow()
    qtbot.addWidget(w)
    checked = [("f1", "speed", "#1f77b4"), ("f2", "rpm", "#ff7f0e")]
    w.files["f1"] = object()
    w.files["f2"] = object()
    captured = []

    def fake_estimator(**kwargs):
        captured.append(kwargs)
        return _risk(PlotRiskLevel.OK, filter_enabled=kwargs["filter_enabled"])

    monkeypatch.setattr(
        window_mod,
        "estimate_time_overlay_risk",
        fake_estimator,
        raising=False,
    )
    monkeypatch.setattr(w.inspector.top, "range_enabled", lambda: True)
    monkeypatch.setattr(w.inspector.top, "range_values", lambda: (1.25, 3.5))

    config = {"enabled": True, "show_original": True, "show_filtered": True,
              "spec": {"kind": "low", "cutoff": 0.0}}
    monkeypatch.setattr(w, "_time_filter_config_for_view", lambda _idx: config)
    w._estimate_current_time_overlay_risk("overlay", checked)
    config["spec"]["cutoff"] = 12.5
    w._estimate_current_time_overlay_risk("overlay", checked)

    assert captured[0]["checked"] is checked
    assert captured[0]["files"] is w.files
    assert captured[0]["mode"] == "overlay"
    assert captured[0]["time_range"] == (1.25, 3.5)
    assert captured[0]["filter_enabled"] is False
    assert captured[0]["show_original"] is True
    assert captured[0]["show_filtered"] is True
    assert captured[1]["filter_enabled"] is True
    assert captured[1]["show_original"] is True
    assert captured[1]["show_filtered"] is True
