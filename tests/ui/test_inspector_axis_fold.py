"""坐标轴 / 显示折叠卡片，以及当前选项用不到的行。

折叠后只剩标题右侧的摘要，所以任何写值路径（包括屏蔽信号的）都必须刷新它。
"""
from dataclasses import replace

import pytest
from PyQt5.QtCore import QPoint, QRect, Qt
from PyQt5.QtWidgets import QFormLayout, QFrame, QGroupBox, QLabel, QWidget

from mf4_analyzer.ui.inspector_sections import (
    FFTContextual,
    FFTTimeContextual,
    FrfContextual,
    OrderContextual,
)
from .test_analysis_view_comparison_regressions import prep, win  # noqa: F401
from .test_heatmap_color_state_integration import _seed, color_win  # noqa: F401
from .test_inspector_action_card import SECTIONS, _last_card, pane  # noqa: F401
from .test_inspector_first_show_layout import _stable_paints, shown_inspector  # noqa: F401
from .test_project_session import _drain_analysis_restore, _write_csv

AXIS_PAGES = {
    "fft": (FFTContextual, "fftSignalCard", "fftParamsCard", "fftAxisCard", "fftFactsCard"),
    "fft_time": (FFTTimeContextual, "fftTimeSignalCard", "fftTimeParamsCard",
                 "fftTimeAxisCard", "fftTimeFactsCard"),
    "order": (OrderContextual, "orderSignalCard", "orderParamsCard", "orderAxisCard",
              "orderFactsCard"),
}
HEATMAPS = ("fft_time", "order")
AUTO = {"fft": "范围自动 · Linear", "fft_time": "范围自动 · dB", "order": "范围自动 · dB"}


def _make(qtbot, mode):
    ctx = (FrfContextual if mode == "frf" else AXIS_PAGES[mode][0])()
    qtbot.addWidget(ctx)
    return ctx


def _params(ctx, mode):
    return getattr(ctx, SECTIONS[mode])


def _summary(ctx):
    return ctx._axis_section.summary_text()


def _unit_params(ctx, text):
    if hasattr(ctx, "combo_amp_y"):
        return {"amp_y": text}
    return {"amplitude_mode": "Amplitude dB" if text == "dB" else "Amplitude"}


def _rect(owner, widget):
    return QRect(widget.mapTo(owner, QPoint()), widget.size())


# ---- 坐标轴卡片 -------------------------------------------------------------


@pytest.mark.parametrize("mode", AXIS_PAGES)
def test_axis_settings_are_a_folded_card_after_the_params(qtbot, mode):
    ctx = _make(qtbot, mode)
    root = ctx.layout()
    order = [root.indexOf(ctx.findChild(QFrame, name)) for name in AXIS_PAGES[mode][1:]]
    order.append(root.indexOf(ctx.action_card))
    assert order == sorted(order) and -1 not in order
    card = ctx.findChild(QFrame, AXIS_PAGES[mode][3])
    group = ctx.findChild(QGroupBox, "axisSettingsGroup")
    assert card.isAncestorOf(group)
    assert ctx._axis_section.btn_collapser.text() == "坐标轴设置"
    assert group.title() == ""
    assert not ctx._axis_section.is_expanded()
    assert not group.isVisibleTo(ctx)
    assert _summary(ctx) == AUTO[mode]


@pytest.mark.parametrize("mode", [*AXIS_PAGES, "frf"])
def test_fold_state_is_never_stored(qtbot, mode):
    from mf4_analyzer.ui.inspector_sections._helpers import _preset_settings

    ctx = _make(qtbot, mode)
    before = set(_preset_settings().allKeys())
    section = ctx._display_section if mode == "frf" else ctx._axis_section
    params = ctx.current_params()
    section.btn_collapser.click()
    assert section.is_expanded()
    assert ctx.current_params() == params
    assert set(_preset_settings().allKeys()) == before
    again = _make(qtbot, mode)
    assert not (again._display_section if mode == "frf" else again._axis_section).is_expanded()


def test_batch_axis_group_keeps_its_own_look(qtbot):
    from mf4_analyzer.ui.drawers.batch.output_panel import OutputPanel

    panel = OutputPanel()
    qtbot.addWidget(panel)
    assert panel._axis_group.title() == "坐标范围"
    assert panel._axis_group.objectName() == "axisSettingsGroup"
    assert not hasattr(panel, "_axis_section")
    for spin in (panel.spin_x_min, panel.spin_y_max, panel.spin_z_ceiling):
        assert spin.keyboardTracking()


@pytest.mark.parametrize("mode", AXIS_PAGES)
@pytest.mark.parametrize("axis", ["x", "y"])
def test_axis_bounds_commit_keyboard_input_once_but_step_immediately(qtbot, mode, axis):
    ctx = _make(qtbot, mode)
    ctx._axis_section.set_expanded(True)
    parts = ctx._axis_row_parts[axis]
    parts["checkbox"].setChecked(False)
    low, high = parts["spin_min"], parts["spin_max"]
    low.setValue(0)
    high.setValue(5)
    changes = []
    ctx.display_params_changed.connect(changes.append)
    for spin, key, text in ((low, "min", "0.25"), (high, "max", "1.75")):
        before = spin.value()
        spin.selectAll()
        qtbot.keyClicks(spin, text)
        assert not changes
        assert spin.value() == before
        qtbot.keyClick(spin, Qt.Key_Return)
        qtbot.keyClick(spin, Qt.Key_Return)
        assert [change[f"{axis}_{key}"] for change in changes] == [float(text)]
        changes.clear()

    qtbot.keyClick(high, Qt.Key_Up)
    assert [change[f"{axis}_max"] for change in changes] == [1.75 + high.singleStep()]


def test_user_edits_refresh_the_axis_summary(qtbot):
    fft = _make(qtbot, "fft")
    fft.combo_amp_y.setCurrentText("dB")
    assert _summary(fft) == "范围自动 · dB"
    fft.chk_x_auto.setChecked(False)
    fft.spin_x_max.setValue(500)
    assert _summary(fft) == "X 0–500 Hz · dB"
    fft.chk_y_auto.setChecked(False)
    fft.spin_y_min.setValue(-80.5)
    assert _summary(fft) == "X、Y 手动 · dB"
    fft.chk_x_auto.setChecked(True)
    assert _summary(fft) == "Y -80.5 – 0 · dB"
    # Changing the unit puts the amplitude range back to automatic.
    fft.combo_amp_y.setCurrentText("Linear")
    assert _summary(fft) == "范围自动 · Linear"

    order = _make(qtbot, "order")
    order.chk_y_auto.setChecked(False)
    assert _summary(order) == "Y 0–20 · dB"
    order.spin_mo.setValue(12)  # the order range is clamped to the highest order
    assert _summary(order) == "Y 0–12 · dB"
    order.chk_y_auto.setChecked(True)
    order.chk_z_auto.setChecked(False)
    assert _summary(order) == "色阶 -50 – -10 · dB"
    order.chk_x_auto.setChecked(False)
    order.spin_x_max.setValue(12.5)
    order.chk_y_auto.setChecked(False)
    assert _summary(order) == "X、Y、色阶 手动 · dB"
    order.combo_amp_unit.setCurrentText("Linear")
    assert _summary(order) == "X、Y 手动 · Linear"


@pytest.mark.parametrize("mode", AXIS_PAGES)
def test_program_writes_refresh_the_axis_summary(qtbot, mode):
    ctx = _make(qtbot, mode)
    values = {"x_auto": False, "x_min": 1.0, "x_max": 5.0, **_unit_params(ctx, "Linear")}
    unit = "Hz" if mode == "fft" else "s"
    ctx.apply_params(values)  # View switch and project restore
    assert _summary(ctx) == f"X 1–5 {unit} · Linear"
    ctx.reset_to_defaults()
    assert _summary(ctx) == AUTO[mode]
    ctx._apply_preset(values)
    assert _summary(ctx) == f"X 1–5 {unit} · Linear"
    ctx.apply_params({"x_auto": True, **_unit_params(ctx, "dB")})
    assert _summary(ctx) == "范围自动 · dB"


@pytest.mark.parametrize("mode", HEATMAPS)
def test_projected_color_levels_refresh_the_axis_summary(qtbot, mode):
    ctx = _make(qtbot, mode)
    assert ctx.project_color_levels(False, -63.25, -12.0)
    assert _summary(ctx) == "色阶 -63.25 – -12 · dB"
    assert ctx.project_color_levels(True, -63.25, -12.0)
    assert _summary(ctx) == "范围自动 · dB"


@pytest.mark.parametrize("section", HEATMAPS)
def test_level_echo_after_a_repaint_refreshes_the_axis_summary(color_win, monkeypatch, section):
    win = color_win
    state, result = _seed(win, section)
    canvas = win._analysis_page(section).pane_canvas(0)
    ctx = win._analysis_ctx(section)
    assert _summary(ctx) == "色阶 -80 – 0 · dB"
    source = state.panes[0].sources[0]
    params = ctx.current_params()
    monkeypatch.setattr(win, "_analysis_canvas_updates_controls", lambda *_args: True)
    # The paint without a resolved color policy writes the shifted range back.
    if section == "order":
        inputs = win._order_render_inputs(
            canvas, result, source, params, win._order_label_resolution(source, params))
        paint = win._paint_order_heatmap
    else:
        inputs = win._fft_time_render_inputs(
            canvas, result, params, source, win._fft_time_label_resolution(source, params))
        paint = win._paint_fft_time_heatmap
    paint(canvas, result, replace(inputs, levels_are_resolved=False, db_value=10.0,
                                  previous_db_reference=1.0))
    assert ctx.spin_z_floor.value() == -100.0
    assert _summary(ctx) == "色阶 -100 – -20 · dB"


@pytest.mark.parametrize("section", AXIS_PAGES)
def test_view_switch_refreshes_the_axis_summary(win, section):
    _page, _manager, first, second = prep(win, section)
    ctx = win._analysis_ctx(section)
    first.params.update(x_auto=False, x_min=0.0, x_max=3.0, **_unit_params(ctx, "Linear"))
    second.params.update(x_auto=True, **_unit_params(ctx, "dB"))
    unit = "Hz" if section == "fft" else "s"
    ctx._axis_section.set_expanded(True)
    for index, text in ((1, "范围自动 · dB"), (0, f"X 0–3 {unit} · Linear")) * 2:
        win._on_analysis_switch(section, index)
        assert _summary(ctx) == text
        assert ctx._axis_section.is_expanded()


@pytest.mark.parametrize("mode", AXIS_PAGES)
def test_a_range_that_cannot_apply_is_named_while_folded(qtbot, mode):
    ctx = _make(qtbot, mode)
    unit = "Linear" if mode == "fft" else "dB"
    ctx.chk_x_auto.setChecked(False)
    ctx.spin_x_min.setValue(5)
    ctx.spin_x_max.setValue(5)
    assert _summary(ctx) == f"X 范围无效 · {unit}"
    assert "最小值须小于最大值" in ctx._axis_section._summary.toolTip()
    ctx.spin_x_max.setValue(9)
    assert "无效" not in _summary(ctx)
    assert ctx._axis_section._summary.toolTip() == _summary(ctx)
    if mode in HEATMAPS:
        ctx.chk_z_auto.setChecked(False)
        ctx.spin_z_floor.setValue(10)
        ctx.spin_z_ceiling.setValue(-10)
        assert _summary(ctx) == f"色阶 范围无效 · {unit}"


def test_frequency_upper_bound_zero_means_nyquist(qtbot):
    ctx = _make(qtbot, "fft_time")
    ctx.chk_y_auto.setChecked(False)
    assert _summary(ctx) == "Y 0–Nyquist · dB"
    ctx.spin_y_min.setValue(100)
    assert _summary(ctx) == "Y 100–Nyquist · dB"
    ctx.spin_y_max.setValue(50)
    assert _summary(ctx) == "Y 范围无效 · dB"


def test_long_summary_never_widens_the_pane(pane, qapp):  # noqa: F811
    _win, inspector = pane
    for mode in AXIS_PAGES:
        inspector.set_mode(mode)
        ctx = inspector._analysis_context(mode)
        ctx.apply_params({"x_auto": False, "x_min": -123456789.25, "x_max": 987654321.75})
        qapp.processEvents()
        assert inspector.width() == 288
        section = ctx._axis_section
        assert ctx.rect().contains(_rect(ctx, section._summary))
        assert section._summary.width() < section._summary.sizeHint().width()
        assert section._summary.toolTip() == section.summary_text()


@pytest.mark.parametrize("mode", [*AXIS_PAGES, "frf"])
def test_opened_fold_card_is_scrolled_into_view(pane, qapp, mode):  # noqa: F811
    _win, inspector = pane
    inspector.set_mode(mode)
    ctx = inspector._analysis_context(mode)
    section = ctx._display_section if mode == "frf" else ctx._axis_section
    section.btn_collapser.click()
    top = section.mapTo(inspector, QPoint()).y()
    assert top >= inspector._scroll.y()
    assert (top + section.height() <= ctx.action_card.mapTo(inspector, QPoint()).y()
            or top == inspector._scroll.y())


@pytest.mark.parametrize("mode", [*AXIS_PAGES, "frf"])
def test_fold_card_paints_only_the_final_layout(shown_inspector, qtbot, qapp, mode):  # noqa: F811
    window, inspector = shown_inspector
    inspector.set_mode(mode)
    ctx = inspector._analysis_context(mode)
    section = ctx._display_section if mode == "frf" else ctx._axis_section
    for height in (510, 1400):
        window.resize(320, height)
        for _ in range(5):
            qapp.processEvents()
        for expanded in (True, False):
            with _stable_paints(inspector, qtbot, qapp, header=section.btn_collapser):
                section.set_expanded(expanded)


def _form_columns(ctx, card):
    labels, fields = set(), set()
    for form in card.findChildren(QFormLayout):
        for row in range(form.rowCount()):
            label = form.itemAt(row, QFormLayout.LabelRole)
            field = form.itemAt(row, QFormLayout.FieldRole)
            if label is None or field is None or not label.widget().isVisible():
                continue
            labels.add(_rect(ctx, label.widget()).x())
            fields.add(_rect(ctx, field.widget()).x())
    return labels, fields


@pytest.mark.parametrize("mode", AXIS_PAGES)
def test_axis_card_lines_up_with_the_params_card(pane, qapp, mode):  # noqa: F811
    _win, inspector = pane
    inspector.set_mode(mode)
    ctx = inspector._analysis_context(mode)
    _params(ctx, mode).set_expanded(True)
    ctx._axis_section.set_expanded(True)
    qapp.processEvents()
    names = AXIS_PAGES[mode]
    labels, fields = _form_columns(ctx, ctx.findChild(QFrame, names[2]))
    assert len(labels) == len(fields) == 1
    field = _rect(ctx, ctx.choice_weighting)
    texts = [ctx._axis_row_parts[key]["label"] for key in ctx._axis_row_parts]
    texts += [host.findChild(QLabel) for host in ctx.findChildren(QWidget, "axisAuxLabelHost")]
    assert {_rect(ctx, label).x() for label in texts} == labels
    choice = ctx.choice_amp_y if mode == "fft" else ctx.choice_amp_unit
    assert {_rect(ctx, ctx.db_reference_control).x(), _rect(ctx, choice).x()} == {field.x()}
    # The 自动 column and its header start at the same line.
    cells = [ctx._axis_row_parts[key]["checkbox"].parentWidget() for key in ctx._axis_row_parts]
    header = ctx.findChild(QWidget, "axisHeaderRow").findChildren(QLabel)[0]
    assert {_rect(ctx, cell).x() for cell in [*cells, header]} == {field.x()}
    assert _rect(ctx, ctx.db_reference_control).right() == field.right()
    assert _rect(ctx, choice).right() == field.right()


def test_frf_cards_share_one_column(pane, qapp):  # noqa: F811
    _win, inspector = pane
    inspector.set_mode("frf")
    ctx = inspector.frf_ctx
    ctx._params_section.set_expanded(True)
    ctx._display_section.set_expanded(True)
    qapp.processEvents()
    # The default summary fits beside the title without being cut.
    summary = ctx._display_section._summary
    assert summary.width() >= summary.sizeHint().width()
    cards = [ctx.findChild(QFrame, name) for name in ("frfParamsCard", "frfDisplayCard")]
    assert _form_columns(ctx, cards[0]) == _form_columns(ctx, cards[1])


@pytest.mark.parametrize("mode", [*AXIS_PAGES, "frf"])
@pytest.mark.parametrize("expanded", [False, True])
def test_cards_have_no_blank_strip_at_the_bottom(pane, qapp, mode, expanded):  # noqa: F811
    _win, inspector = pane
    inspector.set_mode(mode)
    ctx = inspector._analysis_context(mode)
    if mode == "frf":
        fold, name = ctx._display_section, "frfDisplayCard"
        last = ctx.lbl_delay_retention
    else:
        fold, name = ctx._axis_section, AXIS_PAGES[mode][3]
        last = ctx._amplitude_unit_row
    fold.set_expanded(expanded)
    qapp.processEvents()
    card = ctx.findChild(QFrame, name)
    bottom = _rect(card, last if expanded else fold.btn_collapser).bottom()
    assert card.rect().bottom() - bottom <= 13
    assert _last_card(inspector, mode) is card


# ---- 频响“显示与可信度” ------------------------------------------------------


def test_frf_display_card_folds_and_its_summary_never_goes_stale(qtbot):
    ctx = _make(qtbot, "frf")
    section = ctx._display_section
    assert ctx.findChild(QFrame, "frfDisplayCard").isAncestorOf(section)
    assert section.btn_collapser.text() == "显示与可信度"
    assert "显示与可信度" not in [label.text() for label in ctx.findChildren(QLabel)]
    assert not section.is_expanded() and not ctx.choice_phase_mode.isVisibleTo(ctx)
    assert section.summary_text() == "dB · 对数 · 展开 · γ² 0.80"
    ctx.choice_phase_mode.buttons()[1].click()
    ctx.spin_coherence_threshold.setValue(0.65)
    assert section.summary_text() == "dB · 对数 · ±180° · γ² 0.65"
    ctx.apply_params({"magnitude_scale": "linear", "frequency_scale": "linear",
                      "phase_mode": "unwrapped", "coherence_threshold": 0.9})
    assert section.summary_text() == "线性 · 线性 · 展开 · γ² 0.90"
    ctx._apply_preset({"magnitude_scale": "db", "coherence_threshold": 0.7})
    assert section.summary_text() == "dB · 线性 · 展开 · γ² 0.70"
    ctx.reset_to_defaults()
    assert section.summary_text() == "dB · 对数 · 展开 · γ² 0.80"


def test_frf_view_switch_refreshes_summary_and_nfft_row(win):  # noqa: F811
    _page, _manager, first, second = prep(win, "frf")
    ctx = win.inspector.frf_ctx
    first.params.update(phase_mode="wrapped", nfft_mode="manual", nfft=4096)
    second.params.update(phase_mode="unwrapped", nfft_mode="auto", nfft=None)
    for index, phase, manual in ((1, "展开", False), (0, "±180°", True)) * 2:
        win._on_analysis_switch("frf", index)
        assert phase in ctx._display_section.summary_text()
        assert ctx.spin_nfft.isHidden() is not manual


# ---- 用不到的行 --------------------------------------------------------------


def _row_label(ctx, field):
    """The label shown for ``field``, or None while its row is absent."""
    for form in ctx.findChildren(QFormLayout):
        for row in range(form.rowCount()):
            item = form.itemAt(row, QFormLayout.FieldRole)
            label = form.itemAt(row, QFormLayout.LabelRole)
            if item is not None and item.widget().isAncestorOf(field):
                return label.widget().text() if label.widget().isVisibleTo(ctx) else None
    return None


def test_order_page_shows_one_speed_source(qtbot):
    ctx = _make(qtbot, "order")
    ctx.set_rpm_candidates([("motor", ("f", "motor"))])
    ctx.combo_rpm.setCurrentIndex(1)
    ctx.spin_rf.setValue(4.5)
    ctx.spin_manual_rpm.setValue(1500)

    def check(manual):
        assert _row_label(ctx, ctx.combo_rpm) == (None if manual else "转速:")
        assert _row_label(ctx, ctx.spin_rf) == (None if manual else "RPM系数:")
        assert _row_label(ctx, ctx.spin_manual_rpm) == ("转速:" if manual else None)
        assert ctx.spin_manual_rpm.isVisibleTo(ctx) is manual
        assert ctx.combo_rpm.isVisibleTo(ctx) is not manual
        assert ctx.spin_rf.isVisibleTo(ctx) is not manual
        assert ctx.combo_rpm.currentData() == ("f", "motor")
        params = ctx.compute_params()
        assert (params["rpm_factor"], params["manual_rpm"]) == (4.5, 1500)
        assert params["rpm_mode"] == ("manual" if manual else "channel")
        assert ctx.current_rpm() == (None if manual else ("f", "motor"))

    check(False)
    ctx.choice_rpm_mode.buttons()[1].click()
    check(True)
    ctx.choice_rpm_mode.buttons()[0].click()
    check(False)
    ctx.apply_params({"rpm_mode": "manual"})
    check(True)
    ctx.apply_params({"rpm_mode": "channel"})
    check(False)
    ctx._apply_preset({"rpm_mode": "manual"})
    check(True)
    ctx.reset_to_defaults()
    assert ctx.combo_rpm.isVisibleTo(ctx) and not ctx.spin_manual_rpm.isVisibleTo(ctx)


def test_speed_rows_swap_in_place(pane, qapp):  # noqa: F811
    _win, inspector = pane
    inspector.set_mode("order")
    ctx = inspector.order_ctx
    group = inspector.top.range_group()

    def places(field):
        qapp.processEvents()
        return (_rect(ctx, field), _rect(ctx, ctx.spin_fs), _rect(ctx, ctx.choice_rpm_mode))

    channel = places(ctx.combo_rpm)
    gap = _rect(ctx, group).y() - _rect(ctx, ctx.spin_rf).bottom()
    ctx.choice_rpm_mode.buttons()[1].click()
    assert places(ctx.spin_manual_rpm) == channel
    # The absent RPM系数 row leaves no gap of its own.
    assert _rect(ctx, group).y() - channel[1].bottom() == gap
    ctx.choice_rpm_mode.buttons()[0].click()
    assert places(ctx.combo_rpm) == channel


@pytest.mark.parametrize("mode,field,toggle", [
    ("fft", "spin_avg_overlap", lambda ctx, on: ctx.combo_avg_mode.setCurrentIndex(int(on))),
    ("frf", "spin_nfft", lambda ctx, on: ctx.combo_nfft_mode.setCurrentIndex(int(on))),
])
def test_optional_row_leaves_the_rhythm_of_its_form(pane, qapp, mode, field, toggle):  # noqa: F811
    _win, inspector = pane
    inspector.set_mode(mode)
    ctx = inspector._analysis_context(mode)
    _params(ctx, mode).set_expanded(True)
    body = _params(ctx, mode)._body_widget

    def gaps():
        qapp.processEvents()
        form = body.layout()
        rows = [_rect(ctx, form.itemAt(row, QFormLayout.FieldRole).widget())
                for row in range(form.rowCount())]
        assert all(rect.height() == 32 for rect in rows)
        steps = {below.y() - above.y() for above, below in zip(rows, rows[1:])}
        return steps, _rect(ctx, body).bottom() - rows[-1].bottom()

    absent = gaps()
    assert len(absent[0]) == 1
    toggle(ctx, True)
    assert getattr(ctx, field).isVisible()
    assert gaps() == absent
    toggle(ctx, False)
    assert not getattr(ctx, field).isVisible()
    assert gaps() == absent


@pytest.mark.parametrize("mode,toggle", [
    ("fft", lambda ctx, on: ctx.combo_avg_mode.setCurrentIndex(int(on))),
    ("frf", lambda ctx, on: ctx.combo_nfft_mode.setCurrentIndex(int(on))),
    ("order", lambda ctx, on: ctx.combo_rpm_mode.setCurrentIndex(int(on))),
])
def test_optional_rows_paint_only_the_final_layout(shown_inspector, qtbot, qapp, mode, toggle):  # noqa: F811
    window, inspector = shown_inspector
    inspector.set_mode(mode)
    ctx = inspector._analysis_context(mode)
    _params(ctx, mode).set_expanded(True)
    for height in (510, 1400):
        window.resize(320, height)
        for _ in range(5):
            qapp.processEvents()
        for on in (True, False):
            with _stable_paints(inspector, qtbot, qapp):
                toggle(ctx, on)


def test_fft_overlap_row_exists_only_while_averaging(qtbot):
    ctx = _make(qtbot, "fft")
    spin = ctx.spin_avg_overlap

    def check(shown):
        assert (_row_label(ctx._fft_section._body_widget, spin) == "重叠率:") is shown
        assert spin.isHidden() is not shown
        assert spin.isEnabled() is shown

    check(False)
    before = ctx.compute_params()
    assert before["avg_overlap"] == 50
    ctx.combo_avg_mode.setCurrentText("线性平均")
    check(True)
    spin.setValue(75)
    ctx.combo_avg_mode.setCurrentText("单帧")
    check(False)
    assert ctx.compute_params() == {**before, "avg_overlap": 75}
    assert ctx._collect_preset()["avg_overlap"] == 75
    ctx.apply_params({"avg_mode": "峰值保持"})
    check(True)
    assert spin.value() == 75
    ctx.apply_params({"avg_mode": "单帧", "avg_overlap": 60})
    check(False)
    ctx._apply_preset({"avg_mode": "线性平均"})
    check(True)
    assert spin.value() == 60
    ctx.reset_to_defaults()
    check(False)


def test_frf_nfft_row_exists_only_in_manual_mode(qtbot):
    ctx = _make(qtbot, "frf")
    spin = ctx.spin_nfft

    def check(shown):
        assert (_row_label(ctx._params_section._body_widget, spin) == "NFFT:") is shown
        assert spin.isHidden() is not shown
        assert spin.isEnabled() is shown

    check(False)
    assert ctx.compute_params()["nfft"] is None
    ctx.choice_nfft_mode.buttons()[1].click()
    check(True)
    spin.setValue(8192)
    ctx.choice_nfft_mode.buttons()[0].click()
    check(False)
    assert ctx.compute_params()["nfft"] is None
    ctx.apply_params({"nfft_mode": "manual"})
    check(True)
    assert ctx.compute_params()["nfft"] == 8192
    ctx.apply_params({"nfft_mode": "auto"})
    check(False)
    ctx._apply_preset({"nfft_mode": "manual", "nfft": 1024})
    check(True)
    assert spin.value() == 1024
    ctx.reset_to_defaults()
    check(False)


@pytest.mark.parametrize("section", ["fft", "order"])
def test_view_switch_syncs_the_optional_rows(win, section):  # noqa: F811
    _page, _manager, first, second = prep(win, section)
    ctx = win._analysis_ctx(section)
    if section == "fft":
        first.params.update(avg_mode="线性平均", avg_overlap=70)
        second.params.update(avg_mode="单帧")
        shown, hidden = ctx.spin_avg_overlap, None
    else:
        first.params.update(rpm_mode="manual", manual_rpm=1800.0)
        second.params.update(rpm_mode="channel")
        shown, hidden = ctx.spin_manual_rpm, ctx.combo_rpm
    for index, on in ((1, False), (0, True)) * 2:
        win._on_analysis_switch(section, index)
        assert shown.isHidden() is not on
        if hidden is not None:
            assert hidden.isHidden() is on


def test_project_restore_syncs_summaries_and_rows(qtbot, qapp, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow

    csv_path, project = tmp_path / "a.csv", tmp_path / "folds.tlproj"
    _write_csv(csv_path, n=256)
    saved = {
        "fft": dict(x_auto=False, x_min=0.0, x_max=20.0, amp_y="dB", avg_mode="线性平均",
                    avg_overlap=70),
        "fft_time": dict(y_auto=False, y_min=5.0, y_max=30.0, freq_auto=False, freq_min=5.0,
                         freq_max=30.0),
        "order": dict(y_auto=False, y_min=0.0, y_max=8.0, rpm_mode="manual", manual_rpm=1200.0),
        "frf": dict(phase_mode="wrapped", nfft_mode="manual", nfft=4096),
    }
    first = MainWindow()
    qtbot.addWidget(first)
    first._load_one(str(csv_path))
    qtbot.waitUntil(lambda: not first._imports.busy, timeout=15000)
    fid = next(iter(first.files))
    for section, values in saved.items():
        first.toolbar._set_mode(section)
        first._attach_files_to_active_context([fid])
        state = first.analysis_managers[section].get(0)
        state.params = {**first._analysis_ctx(section).current_params(), **values}
        first._apply_analysis_params(section, state)
    first.save_project(project)

    second = MainWindow()
    qtbot.addWidget(second)
    second.open_project(project)
    qtbot.waitUntil(lambda: not second._imports.busy, timeout=15000)
    _drain_analysis_restore(qapp, second)
    for section in saved:
        second.toolbar._set_mode(section)
        qapp.processEvents()
    inspector = second.inspector
    assert _summary(inspector.fft_ctx) == "X 0–20 Hz · dB"
    assert not inspector.fft_ctx.spin_avg_overlap.isHidden()
    assert _summary(inspector.fft_time_ctx) == "Y 5–30 Hz · dB"
    assert _summary(inspector.order_ctx) == "Y 0–8 · dB"
    assert not inspector.order_ctx.spin_manual_rpm.isHidden()
    assert inspector.order_ctx.combo_rpm.isHidden()
    assert "±180°" in inspector.frf_ctx._display_section.summary_text()
    assert not inspector.frf_ctx.spin_nfft.isHidden()
