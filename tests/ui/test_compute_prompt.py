"""The pinned button is colored only while pressing it would change something."""
import pytest

from tests.ui.test_frf_overlay_window import H_2F, H_HALF, _select, frf_win  # noqa: F401
from tests.ui.test_time_overview_linkage import add_file, long_recording, time_page, type_range  # noqa: F401


def lit(button):
    return button._page_accent.role == "primary"


def test_time_button_waits_for_the_filter(time_page, qapp):  # noqa: F811
    win = time_page
    button, panel = win.inspector.time_ctx.btn_plot, win.inspector.filter_panel
    assert not lit(button)
    neutral = button.styleSheet()
    panel.set_enabled(True)
    assert lit(button) and button.styleSheet() != neutral
    panel.set_enabled(False)  # back to what is drawn
    assert not lit(button)
    panel.set_enabled(True)
    button.click()
    assert not lit(button)
    panel.set_cutoff(12.5)
    assert lit(button)
    button.click()
    assert not lit(button)
    # These two act on the chart at once.
    panel.chk_orig.click()
    assert not lit(button)


def test_time_button_waits_for_the_range(time_page, qapp):  # noqa: F811
    win = time_page
    top, button = win.inspector.top, win.inspector.time_ctx.btn_plot

    def zoom(lo, hi):
        win.canvas_time.set_xlim(lo, hi)
        qapp.processEvents()

    zoom(20, 100)
    assert not lit(button)
    top.choice_range.buttons()[1].click()
    assert lit(button)
    top.choice_range.buttons()[0].click()
    assert not lit(button)
    top.choice_range.buttons()[1].click()
    button.click()
    qapp.processEvents()
    assert not lit(button)

    zoom(40, 60)  # all of it is drawn
    assert top.range_values() == pytest.approx((40, 60))
    assert not lit(button)
    zoom(10, 60)  # 10 to 20 s is not
    assert lit(button)
    zoom(40, 60)
    assert not lit(button)
    type_range(top, 45, 55)
    top.spin_start.lineEdit().textEdited.emit("45 s")
    top.spin_end.lineEdit().textEdited.emit("55 s")
    top.flush_pending_range_edit()
    qapp.processEvents()
    assert lit(button)
    button.click()
    qapp.processEvents()
    assert not lit(button)
    top.choice_range.buttons()[0].click()
    assert lit(button)


def test_ticking_a_channel_leaves_the_time_button_alone(time_page, qapp):  # noqa: F811
    win = time_page
    button = win.inspector.time_ctx.btn_plot
    win.navigator.set_checked_channels([(win.fid, "torque")])
    win._ch_changed()
    qapp.processEvents()
    assert not lit(button)


def test_time_button_follows_the_view(time_page, qapp):  # noqa: F811
    win = time_page
    button = win.inspector.time_ctx.btn_plot
    win.inspector.filter_panel.set_enabled(True)
    assert lit(button)
    win.view_manager.new_view()
    qapp.processEvents()
    assert lit(button)  # nothing drawn there yet
    # Going back draws the View with its own filter.
    win.view_manager.set_active(0)
    qapp.processEvents()
    assert win.inspector.filter_panel.is_enabled() and not lit(button)


def _compute_edit(ctx):
    ctx.combo_win.setCurrentIndex(1 if ctx.combo_win.currentIndex() != 1 else 2)


@pytest.mark.parametrize("section", ["fft", "fft_time", "order"])
def test_analysis_button_waits_for_new_parameters(qtbot, qapp, section):
    win, fid = long_recording(qtbot, qapp, section)
    ctx = win._analysis_ctx(section)
    button = ctx._compute_button

    def compute():
        button.click()
        qtbot.waitUntil(lambda: not lit(button), timeout=20000)

    assert button.isEnabled() and lit(button)
    compute()
    # Display only.
    ctx.chk_y_auto.click() if hasattr(ctx, "chk_y_auto") else ctx.combo_cmap.setCurrentIndex(1)
    qapp.processEvents()
    assert not lit(button)
    _compute_edit(ctx) if section != "order" else ctx.spin_order_res.stepUp()
    qapp.processEvents()
    assert lit(button)
    compute()
    win.navigator.set_checked_channels([(fid, "other")])
    win._ch_changed()
    qapp.processEvents()
    assert lit(button)
    win.inspector.top.choice_range.buttons()[1].click()
    qapp.processEvents()
    assert lit(button)
    compute()
    win.toolbar._set_mode("time")
    win.toolbar._set_mode(section)
    qapp.processEvents()
    assert not lit(button)


def test_refused_run_is_not_a_result(qtbot):
    from mf4_analyzer.ui.inspector import Inspector

    inspector = Inspector()
    qtbot.addWidget(inspector)
    ctx = inspector.fft_ctx
    ctx.set_effective_facts_groups([("a", None, ["NFFT 太大"])])
    assert lit(ctx.btn_fft)
    ctx.set_effective_facts({"fs": 100.0})
    assert not lit(ctx.btn_fft)
    ctx.mark_effective_facts_stale()
    assert lit(ctx.btn_fft)


def test_heatmap_button_is_colored_for_unsubmitted_channels(qtbot):
    from mf4_analyzer.ui.inspector import Inspector

    inspector = Inspector()
    qtbot.addWidget(inspector)
    for ctx in (inspector.fft_time_ctx, inspector.order_ctx):
        ctx.set_effective_facts({"fs": 100.0})
        assert not lit(ctx._compute_button)
        ctx.set_pending_preview(2, None, None)
        assert lit(ctx._compute_button)
        ctx.set_pending_preview(0, None, None)
        assert not lit(ctx._compute_button)


def test_frf_button_waits_for_new_parameters(frf_win, qtbot, qapp):  # noqa: F811
    win, state = frf_win
    ctx = win.inspector.frf_ctx
    button = ctx.btn_compute

    def compute():
        assert button.isEnabled()
        button.click()
        qtbot.waitUntil(lambda: not lit(button), timeout=20000)

    _select(win, state, [H_2F])
    assert lit(button)
    compute()
    ctx.spin_coherence_threshold.stepDown()  # display only
    qapp.processEvents()
    assert not lit(button)
    ctx.combo_estimator.setCurrentIndex(1)
    qapp.processEvents()
    assert lit(button)
    compute()
    _select(win, state, [H_HALF])
    win._on_frf_pair_changed(ctx.input_source(), H_HALF)
    qapp.processEvents()
    assert lit(button)


def test_time_button_describes_the_focused_half_of_a_split(time_page, qapp):  # noqa: F811
    win = time_page
    button, panel = win.inspector.time_ctx.btn_plot, win.inspector.filter_panel
    win.view_manager.new_view(activate=False)
    other = win.view_manager.get(1)
    other.attached_file_ids, other.checked = [win.fid], [(win.fid, "angle")]
    win.view_manager.set_split(1)
    qapp.processEvents()
    win.chart_stack.set_focused_card(win.chart_stack._time_card)
    qapp.processEvents()
    panel.set_enabled(True)
    assert lit(button)
    win.chart_stack.set_focused_card(win.chart_stack._secondary_card)
    qapp.processEvents()
    assert not panel.is_enabled() and not lit(button)
