import pytest

from mf4_analyzer.ui_kit import load_stylesheet
from mf4_analyzer.ui_kit.motion import DURATION_MS


def test_method_buttons_emit_signal(qtbot):
    from mf4_analyzer.ui.drawers.batch.method_buttons import MethodButtonGroup
    g = MethodButtonGroup()
    qtbot.addWidget(g)
    seen = []
    g.methodChanged.connect(seen.append)
    g.set_method("order_time")
    assert seen[-1] == "order_time"


def test_method_button_click_is_idempotent_but_programmatic_set_refreshes(qtbot):
    from mf4_analyzer.ui.drawers.batch.method_buttons import MethodButtonGroup

    group = MethodButtonGroup()
    qtbot.addWidget(group)
    seen = []
    group.methodChanged.connect(seen.append)

    # A user clicking the already active FFT button is a no-op for methodChanged.
    group._buttons["fft"].click()
    assert seen == []

    # Full preset application uses the programmatic setter, which remains an
    # explicit refresh boundary even when the method is unchanged.
    group.set_method("fft")
    assert seen == ["fft"]


def test_method_button_user_activation_does_not_reemit_current_method(qtbot):
    from mf4_analyzer.ui.drawers.batch.method_buttons import MethodButtonGroup

    group = MethodButtonGroup()
    qtbot.addWidget(group)
    changed = []
    activated = []
    group.methodChanged.connect(changed.append)
    group.methodActivated.connect(activated.append)

    group._buttons["fft"].click()
    assert changed == []
    assert activated == ["fft"]

    group._buttons["order_time"].click()
    assert changed == ["order_time"]
    assert activated == ["fft", "order_time"]


def test_method_buttons_arrow_keys_switch_once(qtbot):
    from PyQt5.QtCore import Qt

    from mf4_analyzer.ui.drawers.batch.method_buttons import MethodButtonGroup

    group = MethodButtonGroup()
    qtbot.addWidget(group)
    group.show()
    group._buttons["fft"].setFocus()
    seen = []
    group.methodChanged.connect(seen.append)

    qtbot.keyClick(group._buttons["fft"], Qt.Key_Right)
    assert seen == ["fft_time"]
    assert group.current_method() == "fft_time"
    qtbot.keyClick(group._buttons["fft_time"], Qt.Key_Left)
    assert seen[-1] == "fft"
    qtbot.keyClick(group._buttons["fft"], Qt.Key_Home)
    assert seen[-1] == "time"
    qtbot.keyClick(group._buttons["time"], Qt.Key_End)
    assert seen[-1] == "frf"


def test_param_form_renders_per_method(qtbot):
    from mf4_analyzer.ui.drawers.batch.method_buttons import (
        MethodButtonGroup, DynamicParamForm,
    )
    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("fft")
    assert "window" in form.visible_field_names()
    assert "nfft" in form.visible_field_names()
    assert "max_order" not in form.visible_field_names()
    form.set_method("order_time")
    # rpm_factor moved to InputPanel (Wave 2 Task 5); exclude from this set.
    assert {"max_order", "order_res", "time_res"}.issubset(
        form.visible_field_names())


def test_param_form_order_time_has_no_manual_rpm_controls(qtbot):
    """Design 2026-08-03 D-C1: batch order analysis dropped manual RPM.
    The panel must show neither the RPM-mode selector nor the manual-RPM
    spinbox, and the underlying widgets must not exist at all (not just be
    hidden) -- this is a removal, not a visibility toggle."""
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("order_time")

    assert "rpm_mode" not in form.visible_field_names()
    assert "manual_rpm" not in form.visible_field_names()
    assert "rpm_mode" not in form._widgets
    assert "manual_rpm" not in form._widgets
    assert not hasattr(form, "_w_rpm_mode")
    assert not hasattr(form, "_w_manual_rpm")
    assert not hasattr(form, "_sync_rpm_mode")


def test_param_form_no_longer_renders_rpm_factor(qtbot):
    """rpm_factor moved to the InputPanel — method_buttons must not
    render it any more (avoids two competing UI sources of the same key)."""
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm
    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("order_time")
    assert "rpm_factor" not in form.visible_field_names()


def test_batch_sheet_get_preset_includes_rpm_factor_from_input_panel(qtbot):
    from mf4_analyzer.ui.drawers.batch.sheet import BatchSheet
    sheet = BatchSheet(parent=None, files={}, current_preset=None)
    qtbot.addWidget(sheet)
    sheet._input_panel._rpm_factor_spin.setValue(1.0 / 6.0)
    sheet.apply_method("order_time")
    preset = sheet.get_preset()
    assert abs(preset.params["rpm_factor"] - 1.0 / 6.0) < 1e-9


def test_method_buttons_includes_fft_time(qtbot):
    from mf4_analyzer.ui.drawers.batch.method_buttons import MethodButtonGroup
    g = MethodButtonGroup()
    qtbot.addWidget(g)
    assert "fft_time" in g._buttons
    seen = []
    g.methodChanged.connect(seen.append)
    g.set_method("fft_time")
    assert seen[-1] == "fft_time"
    assert g.current_method() == "fft_time"


def test_param_form_fft_time_fields(qtbot):
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm
    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("fft_time")
    visible = form.visible_field_names()
    assert {
        "window", "nfft_mode", "nfft", "t_win_s", "overlap",
        "weighting",
    } == visible


def test_param_form_weighting_visible_for_all_methods(qtbot):
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)

    for method in ("fft", "fft_time", "order_time"):
        form.set_method(method)
        assert "weighting" in form.visible_field_names()


def test_param_form_weighting_round_trips(qtbot):
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("order_time")

    assert form.get_params()["weighting"] == "None"
    form.apply_params({"weighting": "A"})

    assert form.get_params()["weighting"] == "A"


def test_batch_binary_params_use_segmented_choices_without_changing_combo_state(
    qtbot,
):
    """Binary Batch params keep their combo API but render one full field slot."""
    from PyQt5.QtTest import QSignalSpy

    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm
    from mf4_analyzer.ui_kit.motion import POLICY_LIGHT

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("frf")
    form.resize(288, 900)
    form.show()
    qtbot.wait(20)

    for name in (
        "estimator", "nfft_mode", "magnitude_scale", "frequency_scale",
        "phase_mode",
    ):
        combo = getattr(form, f"_w_{name}")
        choice = getattr(form, f"_choice_{name}")
        host = form._field_hosts[name]
        assert choice.bound_combo() is combo
        assert combo.isHidden() is True
        assert choice.isVisibleTo(form) is True
        assert choice.height() == 32
        assert choice.motion_policy() == POLICY_LIGHT
        assert choice.mapTo(form, choice.rect().topLeft()).x() == (
            host.mapTo(form, host.rect().topLeft()).x()
        )
        assert choice.mapTo(form, choice.rect().topRight()).x() == (
            host.mapTo(form, host.rect().topRight()).x()
        )

    estimator_events = QSignalSpy(form.paramsChanged)
    form._choice_estimator.buttons()[1].click()
    assert len(estimator_events) == 1
    assert form._w_estimator.currentData() == "h2"
    assert form.get_params()["estimator"] == "h2"
    assert "输出端噪声" in form._choice_estimator.buttons()[0].toolTip()
    assert "输入端噪声" in form._choice_estimator.buttons()[1].toolTip()

    form._w_nfft_mode.setCurrentIndex(1)
    assert form._choice_nfft_mode.buttons()[1].isChecked()
    assert form.get_params()["nfft_mode"] == "manual"

    form.set_method("fft")
    assert [button.text() for button in form._choice_nfft_mode.buttons()] == [
        "Auto", "Fixed",
    ]
    weight_choice = form._choice_weighting
    assert form._w_weighting.isHidden() is True
    assert weight_choice.isVisibleTo(form) is True
    weight_choice.buttons()[1].click()
    assert form.get_params()["weighting"] == "A"


def test_batch_binary_choice_fields_enable_light_and_program_restore_snaps(
    qtbot, qapp,
):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QSignalSpy, QTest

    from mf4_analyzer.ui.drawers.batch.method_buttons import (
        DynamicParamForm,
        _BINARY_CHOICE_FIELDS,
    )
    from mf4_analyzer.ui_kit.motion import POLICY_LIGHT

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.resize(288, 900)
    form.show()
    qapp.processEvents()

    assert set(form._choice_widgets) == set(_BINARY_CHOICE_FIELDS)
    for name, choice in form._choice_widgets.items():
        assert choice.motion_policy() == POLICY_LIGHT, name

    form.set_method("frf")
    qapp.processEvents()
    choice = form._choice_estimator
    QTest.mouseClick(choice.buttons()[1], Qt.LeftButton)
    driver = choice._motion_driver
    assert driver is not None and driver.is_active()
    driver.clock().setCurrentTime(DURATION_MS["selection_control"])
    assert form.get_params()["estimator"] == "h2"
    assert not driver.is_active()

    spy = QSignalSpy(form.paramsChanged)
    form.apply_params({"estimator": "h1"})
    assert form.get_params()["estimator"] == "h1"
    assert choice.currentIndex() == 0
    assert not choice._motion_driver.is_active()
    assert len(spy) == 1


def test_batch_sheet_weighting_options_match_main_panel(qtbot):
    from mf4_analyzer.ui.drawers.batch.sheet import BatchSheet
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    expected = [
        win.inspector.fft_ctx.combo_weighting.itemText(i)
        for i in range(win.inspector.fft_ctx.combo_weighting.count())
    ]
    sheet = BatchSheet(parent=win, files={}, current_preset=None)
    qtbot.addWidget(sheet)

    combo = sheet._analysis_panel._param_form._w_weighting
    actual = [combo.itemText(i) for i in range(combo.count())]

    assert actual == expected


def test_param_form_fft_time_overlap_ignores_legacy_remove_mean(qtbot):
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm
    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("fft_time")
    form.apply_params({"overlap": 0.75, "remove_mean": False, "nfft": 512})
    out = form.get_params()
    assert out["overlap"] == 0.75
    assert "remove_mean" not in out
    assert out["nfft"] == 512


def test_batch_sheet_pipeline_summary_uses_friendly_fft_time_label(qtbot):
    """_METHOD_LABELS in sheet.py must include fft_time so the pipeline
    ANALYSIS strip shows the product label '时频 · <window>' instead of falling
    back to the raw 'fft_time' key (codex rev-2 minor finding).

    PipelineStrip API (from pipeline_strip.py): the three cards live on
    ``strip.cards: list[PipelineCard]``; index 1 is the ANALYSIS card,
    and its visible summary text is ``cards[1].summary_label.text()``.
    """
    from mf4_analyzer.ui.drawers.batch.sheet import BatchSheet
    sheet = BatchSheet(parent=None, files={}, current_preset=None)
    qtbot.addWidget(sheet)
    sheet.apply_method("fft_time")
    # Method-button signals now coalesce into one pipeline refresh.
    qtbot.waitUntil(
        lambda: "时频" in sheet.strip.cards[1].summary_label.text(),
        timeout=1000,
    )
    summary = sheet.strip.cards[1].summary_label.text()
    assert "时频" in summary
    assert "fft_time" not in summary  # raw key must NOT leak through


def test_batch_sheet_pipeline_summary_localizes_order_rpm_issue(qtbot):
    from mf4_analyzer.ui.drawers.batch.sheet import BatchSheet

    sheet = BatchSheet(parent=None, files={}, current_preset=None)
    qtbot.addWidget(sheet)
    sheet.apply_method("order_time")

    expected_summary = "阶次 · RPM 通道未配置"
    # Wait for the debounced method-status projection.
    qtbot.waitUntil(
        lambda: sheet.strip.cards[1].summary_label.text() == expected_summary,
        timeout=1000,
    )
    summary = sheet.strip.cards[1].summary_label.text()
    assert summary == expected_summary
    assert "rpm_channel" not in summary


def test_batch_sheet_pipeline_summary_localizes_missing_outputs(qtbot):
    from mf4_analyzer.ui.drawers.batch.sheet import BatchSheet

    sheet = BatchSheet(parent=None, files={}, current_preset=None)
    qtbot.addWidget(sheet)
    sheet._output_panel._chk_data.setChecked(False)
    sheet._output_panel._chk_image.setChecked(False)

    expected_summary = "未选择导出内容"
    # Both checkbox signals share one delayed output-stage refresh.
    qtbot.waitUntil(
        lambda: sheet.strip.cards[2].summary_label.text() == expected_summary,
        timeout=1000,
    )
    summary = sheet.strip.cards[2].summary_label.text()
    assert summary == expected_summary
    assert "outputs" not in summary


def test_batch_method_buttons_include_time_and_user_labels(qtbot):
    from mf4_analyzer.ui.drawers.batch.method_buttons import MethodButtonGroup

    group = MethodButtonGroup()
    qtbot.addWidget(group)

    assert tuple(group._buttons) == (
        "time", "fft", "fft_time", "order_time", "frf",
    )
    assert tuple(button.text() for button in group._buttons.values()) == (
        "时域", "频谱", "时频", "阶次", "频响",
    )


def test_batch_method_buttons_are_compact_tabs_with_full_labels(qtbot):
    from mf4_analyzer.ui.drawers.batch.method_buttons import MethodButtonGroup

    group = MethodButtonGroup()
    qtbot.addWidget(group)
    group.show()
    qtbot.wait(20)

    hint = group.sizeHint()
    assert 300 <= hint.width() <= 340
    assert hint.height() == 40
    widths = [button.width() for button in group._buttons.values()]
    assert max(widths) - min(widths) <= 1
    for button in group._buttons.values():
        assert button.height() >= 28
        assert button.width() >= button.fontMetrics().horizontalAdvance(button.text()) + 8
        assert button.font().stretch() in {0, 100}
    assert len({button.font().stretch() for button in group._buttons.values()}) == 1


def test_batch_method_tabs_keep_compact_geometry_without_extra_markers(qtbot, qapp):
    from mf4_analyzer.ui_kit import load_stylesheet
    from mf4_analyzer.ui.drawers.batch.method_buttons import MethodButtonGroup

    old_stylesheet = qapp.styleSheet()
    try:
        qapp.setStyle("Fusion")
        load_stylesheet(qapp)
        group = MethodButtonGroup()
        qtbot.addWidget(group)
        group.show()
        qtbot.wait(20)

        assert not hasattr(group, "_mode_zone_dividers")
        assert not hasattr(group, "_mode_active_dots")
        assert group.height() == 40
        assert 300 <= group.width() <= 340
        for button in group._buttons.values():
            metrics = button.fontMetrics()
            assert button.width() >= metrics.horizontalAdvance(button.text())
            assert button.height() >= 28

        assert not hasattr(group, "_underlines")
        assert group._buttons["fft"].isChecked()
        group._buttons["frf"].click()
        assert group._buttons["frf"].isChecked()
        assert not group._buttons["fft"].isChecked()
    finally:
        group.close()
        qapp.setStyleSheet(old_stylesheet)


def _mapped_method_rect(group, button):
    from PyQt5.QtCore import QPoint, QRect

    return QRect(button.mapTo(group, QPoint(0, 0)), button.size())


def _show_method_group(qtbot, qapp):
    from mf4_analyzer.ui.drawers.batch.method_buttons import MethodButtonGroup

    group = MethodButtonGroup()
    qtbot.addWidget(group)
    group.show()
    qapp.processEvents()
    return group


def test_method_group_production_light_uses_navigation_slide_and_order_time_key(
    qtbot, qapp,
):
    import pytest
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QWidget

    from mf4_analyzer.ui_kit.motion import (
        POLICY_LIGHT,
        selection_easing,
    )

    group = _show_method_group(qtbot, qapp)
    assert group.motion_policy() == POLICY_LIGHT
    assert group.height() == 40
    assert tuple(group._buttons) == (
        "time", "fft", "fft_time", "order_time", "frf",
    )
    assert tuple(button.text() for button in group._buttons.values()) == (
        "时域", "频谱", "时频", "阶次", "频响",
    )
    assert all(button.height() == 32 for button in group._buttons.values())
    driver = group._motion_driver
    pill = group._selection_pill
    assert driver is not None and pill is not None
    assert "_motion_driver" not in group.__dict__
    assert not driver.is_active()
    assert pill.geometry() == _mapped_method_rect(group, group._buttons["fft"])
    plates = [
        child
        for child in group.findChildren(QWidget)
        if child.objectName() == "selectionIndicatorPlate"
    ]
    assert plates == [pill]
    from tests.ui_kit._qss_parse import iter_qss_rule_blocks

    radius = group._indicator._style.radius
    assert radius == 4
    selector = "QWidget#BatchMethodGroup QPushButton[batchMethod]"
    button_rule = dict(iter_qss_rule_blocks())[selector]
    assert f"border-radius: {radius}px" in button_rule
    assert not hasattr(group, "_mode_active_dots")
    assert not hasattr(group, "_underlines")
    qss = group.styleSheet()
    assert "background-color: transparent" in qss
    assert "border:" not in qss

    QTest.mouseClick(group._buttons["order_time"], Qt.LeftButton)
    assert group.current_method() == "order_time"
    assert driver.is_active()
    assert driver.clock().duration() == DURATION_MS["selection_navigation"] == 100
    used = driver.clock().easingCurve()
    assert used.valueForProgress(0.25) == pytest.approx(0.735, abs=0.005)
    assert used.valueForProgress(0.50) == pytest.approx(0.937, abs=0.005)
    assert used.valueForProgress(0.25) == pytest.approx(
        selection_easing().valueForProgress(0.25), abs=0.001
    )
    driver.clock().setCurrentTime(DURATION_MS["selection_navigation"])
    assert not driver.is_active()
    assert pill.geometry() == _mapped_method_rect(
        group, group._buttons["order_time"]
    )


def test_method_feedback_precedes_delivery_and_respects_reentrant_change(qtbot, qapp):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QSignalSpy

    group = _show_method_group(qtbot, qapp)
    driver = group._motion_driver
    activated = QSignalSpy(group.methodActivated)
    seen = []

    def redirect(method):
        seen.append((
            method, group._buttons[method].isChecked(), driver.target(),
            driver.is_active(),
        ))
        if method == "frf":
            group.set_method("time")
            group._buttons["time"].setFocus()

    group.methodChanged.connect(redirect)
    qtbot.keyClick(group._buttons["fft"], Qt.Key_End)

    target = _mapped_method_rect(group, group._buttons["time"])
    assert seen == [
        ("frf", True, _mapped_method_rect(group, group._buttons["frf"]), True),
        ("time", True, target, False),
    ]
    assert list(activated) == [["frf"]]
    assert group.current_method() == "time"
    assert group.focusWidget() is group._buttons["time"]
    assert group._selection_pill.geometry() == target
    assert not driver.is_active()


def test_method_receiver_can_destroy_group_during_activation(qapp):
    from PyQt5 import sip
    from PyQt5.QtCore import QCoreApplication, QEvent

    from mf4_analyzer.ui.drawers.batch.method_buttons import MethodButtonGroup

    group = MethodButtonGroup()

    def destroy_group(_method):
        group.deleteLater()
        QCoreApplication.sendPostedEvents(group, QEvent.DeferredDelete)

    group.methodChanged.connect(destroy_group)
    group._on_button_clicked("frf")
    assert sip.isdeleted(group)


def test_method_group_mouse_and_keys_animate_program_set_snaps(qtbot, qapp):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QSignalSpy, QTest

    group = _show_method_group(qtbot, qapp)
    driver = group._motion_driver
    pill = group._selection_pill
    changed = QSignalSpy(group.methodChanged)
    activated = QSignalSpy(group.methodActivated)

    QTest.mouseClick(group._buttons["time"], Qt.LeftButton)
    assert group.current_method() == "time"
    assert list(changed) == [["time"]]
    assert list(activated) == [["time"]]
    assert driver.is_active()
    driver.clock().setCurrentTime(DURATION_MS["selection_navigation"])
    assert not driver.is_active()

    group._buttons["time"].setFocus()
    qtbot.keyClick(group._buttons["time"], Qt.Key_Right)
    assert group.current_method() == "fft"
    assert list(changed) == [["time"], ["fft"]]
    assert driver.is_active()
    driver.clock().setCurrentTime(DURATION_MS["selection_navigation"])

    qtbot.keyClick(group._buttons["fft"], Qt.Key_End)
    assert group.current_method() == "frf"
    assert list(changed)[-1] == ["frf"]
    assert driver.is_active()
    driver.clock().setCurrentTime(DURATION_MS["selection_navigation"] // 3)
    assert driver.is_active()

    group.set_method("fft_time")
    assert group.current_method() == "fft_time"
    assert list(changed)[-1] == ["fft_time"]
    assert not driver.is_active()
    assert pill.geometry() == _mapped_method_rect(
        group, group._buttons["fft_time"]
    )

    before = list(changed)
    group.set_method("fft_time")
    assert list(changed) == before + [["fft_time"]]
    assert not driver.is_active()

    QTest.mouseClick(group._buttons["fft_time"], Qt.LeftButton)
    assert list(changed) == before + [["fft_time"]]
    assert list(activated)[-1] == ["fft_time"]
    assert not driver.is_active()

    qtbot.keyClick(group._buttons["fft_time"], Qt.Key_Home)
    assert group.current_method() == "time"
    assert driver.is_active()
    driver.clock().setCurrentTime(DURATION_MS["selection_navigation"])
    assert pill.geometry() == _mapped_method_rect(group, group._buttons["time"])


def test_method_group_plate_tracks_mapped_unequal_button_rect(qtbot, qapp):
    from PyQt5.QtCore import QRect, Qt
    from PyQt5.QtTest import QTest

    group = _show_method_group(qtbot, qapp)
    order_btn = group._buttons["order_time"]
    order_btn.setFixedWidth(order_btn.width() + 48)
    group.adjustSize()
    qapp.processEvents()

    widths = [button.width() for button in group._buttons.values()]
    assert max(widths) - min(widths) >= 48
    QTest.mouseClick(order_btn, Qt.LeftButton)
    group._motion_driver.clock().setCurrentTime(DURATION_MS["selection_navigation"])

    mapped = _mapped_method_rect(group, order_btn)
    pill = group._selection_pill
    assert pill.geometry() == mapped
    index = list(group._buttons).index("order_time")
    naive_split = QRect(
        index * (group.width() // 5),
        0,
        group.width() // 5,
        order_btn.height(),
    )
    naive_index_width = QRect(
        index * min(widths),
        order_btn.y(),
        min(widths),
        order_btn.height(),
    )
    assert pill.geometry() != naive_split
    assert pill.geometry() != naive_index_width
    assert group.current_method() == "order_time"


def test_method_group_off_restores_static_checked_chrome(qtbot, qapp):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QTest

    from mf4_analyzer.ui_kit.motion import POLICY_OFF, POLICY_REDUCED

    group = _show_method_group(qtbot, qapp)
    QTest.mouseClick(group._buttons["frf"], Qt.LeftButton)
    group._motion_driver.clock().setCurrentTime(DURATION_MS["selection_navigation"] // 3)
    assert group._motion_driver.is_active()

    group.set_motion_policy(POLICY_REDUCED)
    assert group.styleSheet() == ""
    assert group._selection_pill is None or group._selection_pill.isHidden()
    assert group._buttons["frf"].isChecked()

    group.set_motion_policy(POLICY_OFF)
    QTest.mouseClick(group._buttons["time"], Qt.LeftButton)
    assert group.current_method() == "time"
    assert group._motion_driver is None or not group._motion_driver.is_active()


def _method_fill_samples(group, button):
    from PyQt5.QtCore import QPoint
    from PyQt5.QtGui import QColor

    image = group.grab().toImage()
    dpr = float(image.devicePixelRatio() or 1.0)
    origin = button.mapTo(group, QPoint(0, 0))
    x = int(round((origin.x() + 8) * dpr))
    top_y = int(round((origin.y() + 4) * dpr))
    bottom_y = int(round((origin.y() + button.height() - 5) * dpr))
    return (
        QColor(image.pixel(x, top_y)),
        QColor(image.pixel(x, bottom_y)),
    )


def _color_distance(left, right) -> int:
    return max(
        abs(left.red() - right.red()),
        abs(left.green() - right.green()),
        abs(left.blue() - right.blue()),
    )


def test_method_group_off_and_light_rest_keep_gradient_and_checked_hover(
    qtbot, qapp,
):
    from PyQt5.QtCore import QEvent
    from PyQt5.QtGui import QColor

    from mf4_analyzer.ui_kit.control_style import CONTROL_COLORS
    from mf4_analyzer.ui_kit.motion import POLICY_OFF

    old = qapp.styleSheet()
    try:
        qapp.setStyle("Fusion")
        load_stylesheet(qapp)
        # FFT uses its own L2 gradient. Sample inside the rounded edge, not
        # at the gradient endpoints. Allow for Qt's device-pixel rounding.
        expected_top = QColor("#f2f5f7")
        expected_bottom = QColor("#e5ebef")
        hover_bottom = QColor("#dfe6eb")

        off = _show_method_group(qtbot, qapp)
        off.set_motion_policy(POLICY_OFF)
        qapp.processEvents()
        checked = off._buttons["fft"]
        off_top, off_bottom = _method_fill_samples(off, checked)
        assert _color_distance(off_top, expected_top) <= 2
        assert _color_distance(off_bottom, expected_bottom) <= 2

        light = _show_method_group(qtbot, qapp)
        qapp.processEvents()
        light_checked = light._buttons["fft"]
        light_top, light_bottom = _method_fill_samples(light, light_checked)
        assert _color_distance(light_top, off_top) <= 2
        assert _color_distance(light_bottom, off_bottom) <= 2

        qapp.sendEvent(light_checked, QEvent(QEvent.Enter))
        light._selection_pill.update()
        light._selection_pill.repaint()
        qapp.processEvents()
        hover_top, hover_fill_bottom = _method_fill_samples(light, light_checked)
        assert _color_distance(hover_fill_bottom, hover_bottom) <= 2
        assert hover_top.lightness() < light_top.lightness()
        assert hover_fill_bottom.lightness() < light_bottom.lightness()

        light.setEnabled(False)
        qapp.processEvents()
        light._selection_pill.update()
        light._selection_pill.repaint()
        disabled_top, disabled_bottom = _method_fill_samples(light, light_checked)
        disabled = QColor(CONTROL_COLORS["CONTROL_DISABLED_BG"])
        assert _color_distance(disabled_top, disabled) <= 2
        assert _color_distance(disabled_bottom, disabled) <= 2
    finally:
        qapp.setStyleSheet(old)


def test_frf_full_preset_resets_omitted_alignment_without_losing_incremental_patches(qtbot):
    from mf4_analyzer.batch import AnalysisPreset
    from mf4_analyzer.ui.drawers.batch.sheet import BatchSheet

    sheet = BatchSheet(parent=None, files={}, current_preset=None)
    qtbot.addWidget(sheet)
    sheet.apply_method("frf")
    form = sheet._analysis_panel._param_form
    box = form._w_align_then_compute
    box.setChecked(True)
    form.apply_params({"estimator": "h2"})
    assert box.isChecked() is True

    sheet.apply_preset(AnalysisPreset.free_config(
        name="saved off",
        method="frf",
        params={"estimator": "h1"},
    ))
    assert box.isChecked() is False
    assert "align_then_compute" not in sheet._merged_params()

    box.setChecked(True)
    assert sheet._merged_params()["align_then_compute"] is True
    box.setChecked(False)
    box.setChecked(True)
    assert sheet._merged_params()["align_then_compute"] is True

    sheet.apply_preset(AnalysisPreset.free_config(
        name="saved on",
        method="frf",
        params={"align_then_compute": True},
    ))
    assert box.isChecked() is True
    assert sheet._merged_params()["align_then_compute"] is True


def test_batch_frf_param_form_uses_canonical_compute_and_display_fields(qtbot):
    from mf4_analyzer.batch_recipe import normalize_batch_params
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("frf")
    assert {
        "estimator", "window", "t_win_s", "overlap", "nfft_mode", "nfft",
        "align_then_compute", "magnitude_scale",
        "frequency_scale", "phase_mode", "coherence_threshold",
        "fade_low_coherence",
    } == form.visible_field_names()

    form.apply_params({
        "estimator": "h2", "periodic_window": False,
        "nfft_mode": "manual", "nfft": 4096, "detrend": "none",
        "magnitude_scale": "linear", "frequency_scale": "linear",
        "phase_mode": "wrapped", "coherence_threshold": 0.6,
        "fade_low_coherence": False, "render_group_by": "source",
    })
    params = form.get_params()
    assert form._w_nfft_mode.currentText() == "手动"
    assert params["nfft_mode"] == "manual"
    assert params == normalize_batch_params(params, "frf")


def test_batch_frf_keeps_estimation_and_display_in_stable_columns(qtbot):
    """FRF's calculation and display controls must not interleave by row."""
    from PyQt5.QtCore import QPoint

    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("frf")
    form.resize(800, 420)
    form.show()
    qtbot.waitExposed(form)

    estimation = (
        "estimator", "window", "t_win_s", "overlap", "nfft_mode", "nfft",
        "align_then_compute",
    )
    display = (
        "magnitude_scale", "frequency_scale", "phase_mode",
        "coherence_threshold", "fade_low_coherence",
    )
    for row, name in enumerate(estimation, start=1):
        index = form._grid.indexOf(form._field_hosts[name])
        assert form._grid.getItemPosition(index) == (row, 0, 1, 1)
    for row, name in enumerate(display, start=1):
        index = form._grid.indexOf(form._field_hosts[name])
        assert form._grid.getItemPosition(index) == (row, 1, 1, 1)

    assert form._frf_estimation_title.isVisibleTo(form)
    assert form._frf_display_title.isVisibleTo(form)
    assert [button.text() for button in form._choice_phase_mode.buttons()] == [
        "展开", "±180°",
    ]
    display_lefts = [
        control.mapTo(form, QPoint(0, 0)).x()
        for control in (
            form._choice_magnitude_scale,
            form._choice_frequency_scale,
            form._choice_phase_mode,
            form._w_coherence_threshold,
            form._w_fade_low_coherence,
        )
    ]
    assert max(display_lefts) - min(display_lefts) <= 1
    assert form._w_fade_low_coherence.size().width() == 44
    assert form._w_fade_low_coherence.size().height() == 24


def test_batch_time_method_exposes_exact_sparse_render_fields(qtbot):
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)

    form.set_method("time")

    expected = {
        "render_grouping_cards", "render_layout", "x_source", "x_channel",
        "x_origin",
    }
    assert form._form.rowCount() == 5
    assert {
        name for name in expected if form._form.indexOf(form._widgets[name]) >= 0
    } == expected
    assert form.visible_field_names() == expected - {"x_channel"}
    assert form._w_render_layout.isEnabled() is False
    assert form._choice_render_layout.isEnabled() is False
    assert form._w_x_channel.isHidden() is True
    assert form._field_hosts["x_origin"].isHidden() is False
    assert form._choice_x_origin.isHidden() is False
    assert form._w_x_origin.isHidden() is True  # bound combo stays hidden
    assert form.get_params() == {}


def test_time_binary_fields_use_segmented_choice(qtbot):
    """图内布局 / X 轴来源 / 时间原点 match the Linear·dB one-click surface."""
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm
    from mf4_analyzer.ui_kit.widgets.segmented_choice import SegmentedChoice

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("time")
    form.resize(288, 320)
    form.show()
    qtbot.wait(20)

    expected = {
        "render_layout": ("叠加", "分屏"),
        "x_source": ("时间", "通道"),
        "x_origin": ("从零开始", "绝对时间"),
    }
    for name, labels in expected.items():
        choice = form._choice_widgets[name]
        assert isinstance(choice, SegmentedChoice)
        assert choice.bound_combo() is form._widgets[name]
        assert form._widgets[name].isHidden() is True
        assert choice.isVisibleTo(form) is True
        assert tuple(button.text() for button in choice.buttons()) == labels
        # Two-column Batch grid leaves each binary field ~half width; require
        # equal segments rather than full glyph advance (4-hanzi labels can
        # be 1px under at 288px offscreen).
        widths = [button.width() for button in choice.buttons()]
        assert min(widths) > 0
        assert abs(widths[0] - widths[1]) <= 1


def test_time_x_dependency_uses_one_stable_right_grid_slot(qtbot):
    """The X-source dependent editor must not jump to the left column."""
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("time")
    form.set_x_channel_candidates(("speed",), {})
    form.resize(280, 260)
    form.show()
    qtbot.wait(20)

    channel_host = form._field_hosts["x_channel"]
    origin_host = form._field_hosts["x_origin"]
    source_host = form._field_hosts["x_source"]
    layout_host = form._field_hosts["render_layout"]

    # Both semantic fields retain their adapter identities but share row 2,
    # column 1 in the visible two-column grid.
    for host in (channel_host, origin_host):
        index = form._grid.indexOf(host)
        assert index >= 0
        assert form._grid.getItemPosition(index) == (2, 1, 1, 1)

    assert origin_host.isVisibleTo(form) is True
    assert channel_host.isVisibleTo(form) is False
    time_slot = origin_host.geometry()

    form.apply_params({"x_source": "channel", "x_channel": "speed"})
    qtbot.wait(20)

    channel_slot = channel_host.geometry()
    assert channel_host.isVisibleTo(form) is True
    assert origin_host.isVisibleTo(form) is False
    assert sum(
        host.isVisibleTo(form) for host in (channel_host, origin_host)
    ) == 1
    assert channel_slot.x() == source_host.geometry().x()
    assert channel_slot.x() > layout_host.geometry().x()
    assert all(
        abs(actual - expected) <= 1
        for actual, expected in zip(
            (channel_slot.x(), channel_slot.y(), channel_slot.width(), channel_slot.height()),
            (time_slot.x(), time_slot.y(), time_slot.width(), time_slot.height()),
        )
    )


def test_batch_analysis_panel_drops_preset_source_note_widget(qtbot):
    # C3: the "从单文件预设槽 1 借名" note was redundant with the
    # "与单次分析同步" badge already shown next to the preset title. The
    # widget itself must be gone, not just emptied -- an empty QLabel would
    # still reserve a row of height in this compact layout.
    from PyQt5.QtWidgets import QLabel

    from mf4_analyzer.ui.drawers.batch.analysis_panel import AnalysisPanel

    panel = AnalysisPanel()
    qtbot.addWidget(panel)
    panel.set_method("order_time")

    assert not hasattr(panel, "_preset_source_note")
    assert panel.findChildren(QLabel, "BatchPresetSourceNote") == []
    # Only the head row (title + sync badge) and the preset-card row remain.
    assert panel._preset_host.layout().count() == 2


def test_preset_cards_use_contract_fonts_and_heights(qtbot):
    from mf4_analyzer.ui.drawers.batch.analysis_panel import AnalysisPanel, _PresetCard

    panel = AnalysisPanel()
    qtbot.addWidget(panel)

    assert _PresetCard._TITLE_POINT_SIZE == 11
    assert _PresetCard._SUMMARY_POINT_SIZE == 8
    for button in panel._preset_buttons.values():
        assert button.minimumHeight() == 66
        assert button.maximumHeight() == 66
        assert button.property("compact") is False
        assert button.property("textAlignment") == "center"
        button.set_compact_mode(True)
        assert button.minimumHeight() == 40
        assert button.maximumHeight() == 40
        assert button.property("compact") is True


@pytest.mark.parametrize(
    ("method", "params"),
    (
        ("fft", {
            "window": "flattop", "nfft_mode": "auto", "nfft": None,
            "t_win_s": 2.25, "overlap": 0.4, "avg_mode": "峰值保持",
            "avg_overlap": 75, "amplitude_definition": "rms",
            "weighting": "A",
        }),
        ("fft_time", {
            "window": "blackman", "nfft_mode": "fixed", "nfft": 4096,
            "t_win_s": 0.75, "overlap": 0.8, "weighting": "A",
        }),
        ("order_time", {
            "window": "bartlett", "nfft_mode": "fixed", "nfft": 2048,
            "max_order": 45.0, "order_res": 0.025, "time_res": 0.2,
            "samples_per_rev": 1024, "weighting": "A",
        }),
        ("time", {
            "render_group_by": "source", "render_layout": "subplot",
            "x_source": "channel", "x_channel": "speed",
        }),
    ),
)
def test_phase2_all_method_controls_round_trip(qtbot, method, params):
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method(method)
    if method == "time":
        form.set_x_channel_candidates(("speed",), {})
    form.apply_params(params)

    assert form.get_params() == params


def test_time_params_return_only_active_semantic_deviations_and_reset(qtbot):
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("time")
    form.set_x_channel_candidates(("speed",), {})

    form.apply_params({
        "render_group_by": "source",
        "render_layout": "subplot",
        "x_source": "channel",
        "x_channel": "speed",
        "x_origin": "absolute",
    })
    assert form.get_params() == {
        "render_group_by": "source",
        "render_layout": "subplot",
        "x_source": "channel",
        "x_channel": "speed",
    }

    form.apply_params({
        "render_group_by": "none",
        "x_source": "time",
        "x_origin": "zero",
    })
    assert form.get_params() == {}


def test_time_apply_params_empty_patch_remains_incremental(qtbot):
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("time")
    form.set_x_channel_candidates(("speed",), {})
    form.apply_params({
        "render_group_by": "source",
        "render_layout": "subplot",
        "x_source": "channel",
        "x_channel": "speed",
        "x_origin": "absolute",
    })

    form.apply_params({})

    assert form._w_render_group_by.currentData() == "source"
    assert form._w_render_layout.currentData() == "subplot"
    assert form._w_x_source.currentData() == "channel"
    assert form._w_x_channel.currentData() == "speed"
    assert form._w_x_origin.currentData() == "absolute"
    assert form._pending_x_channel == "speed"
    assert form.x_channel_validation_message() == ""


def test_time_params_omit_inactive_layout_channel_and_origin(qtbot):
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("time")
    form.set_x_channel_candidates(("speed",), {})

    form.apply_params({
        "render_group_by": "none",
        "render_layout": "subplot",
        "x_source": "time",
        "x_channel": "speed",
        "x_origin": "absolute",
    })
    assert form.get_params() == {"x_origin": "absolute"}

    form.apply_params({"x_source": "channel", "x_channel": "speed"})
    assert form.get_params() == {
        "x_source": "channel",
        "x_channel": "speed",
    }


def test_time_form_accepts_and_ignores_legacy_preprocess(qtbot):
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("time")

    form.apply_params({
        "time_preprocess": {
            "scale": 2.5,
            "offset": -1.25,
            "remove_mean": True,
            "sample_mode": "target_fs",
            "target_fs": 200.0,
            "decimation_factor": 3,
        },
    })

    assert form.get_params() == {}


def test_time_x_channel_candidates_show_partial_disabled_and_keep_common(qtbot):
    from PyQt5.QtCore import Qt

    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("time")
    form.set_x_channel_candidates(("speed", "rpm"), {"temperature": "(1/2)"})

    common_index = form._w_x_channel.findData("speed")
    partial_index = form._w_x_channel.findData("temperature")
    assert common_index >= 0
    assert partial_index >= 0
    assert form._w_x_channel.itemText(partial_index) == "temperature (1/2)"
    assert form._w_x_channel.model().item(common_index).flags() & Qt.ItemIsEnabled
    assert not (
        form._w_x_channel.model().item(partial_index).flags() & Qt.ItemIsEnabled
    )

    form.apply_params({"x_source": "channel", "x_channel": "speed"})
    form.set_x_channel_candidates(("rpm", "speed"), {"temperature": "(1/2)"})
    assert form.get_params() == {
        "x_source": "channel",
        "x_channel": "speed",
    }
    assert form.x_channel_validation_message() == ""


def test_time_pending_noncommon_x_channel_clears_with_one_change_signal(qtbot):
    from PyQt5.QtTest import QSignalSpy

    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("time")
    form.apply_params({"x_source": "channel", "x_channel": "stale_speed"})
    assert form.get_params() == {
        "x_source": "channel",
        "x_channel": "stale_speed",
    }

    spy = QSignalSpy(form.paramsChanged)
    form.set_x_channel_candidates(("rpm",), {"stale_speed": "(1/2)"})

    assert len(spy) == 1
    assert form.get_params() == {"x_source": "channel"}
    assert "stale_speed" in form.x_channel_validation_message()


def test_time_current_x_channel_becoming_stale_emits_once(qtbot):
    from PyQt5.QtTest import QSignalSpy

    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("time")
    form.set_x_channel_candidates(("speed", "rpm"), {})
    form.apply_params({"x_source": "channel", "x_channel": "speed"})

    spy = QSignalSpy(form.paramsChanged)
    form.set_x_channel_candidates(("rpm",), {"speed": "(1/2)"})

    assert len(spy) == 1
    assert form.get_params() == {"x_source": "channel"}
    assert "speed" in form.x_channel_validation_message()


def test_time_user_clearing_x_channel_drops_pending_and_reports_missing(qtbot):
    from PyQt5.QtTest import QSignalSpy

    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("time")
    form.set_x_channel_candidates(("speed",), {})
    form.apply_params({"x_source": "channel", "x_channel": "speed"})
    assert form.get_params() == {
        "x_source": "channel",
        "x_channel": "speed",
    }

    spy = QSignalSpy(form.paramsChanged)
    form._w_x_channel.setCurrentIndex(0)

    assert len(spy) == 1
    assert form.get_params() == {"x_source": "channel"}
    assert form._pending_x_channel == ""
    assert form.x_channel_validation_message() == "请选择 X 通道"


@pytest.mark.parametrize("method", ("fft", "fft_time", "order_time"))
def test_non_time_render_hides_both_x_dependency_rows_and_time_restores(
    qtbot, method,
):
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("time")
    form.apply_params({"x_source": "channel"})
    assert form._w_x_channel.isHidden() is False
    assert form._field_hosts["x_origin"].isHidden() is True

    form.set_method(method)

    assert form._form.indexOf(form._w_x_channel) == -1
    assert form._form.indexOf(form._w_x_origin) == -1
    assert form._w_x_channel.isHidden() is True
    assert form._field_hosts["x_origin"].isHidden() is True

    form.set_method("time")
    assert form._w_x_channel.isHidden() is False
    assert form._field_hosts["x_origin"].isHidden() is True


def test_time_dependency_rows_resync_after_method_round_trip(qtbot):
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("time")
    form.apply_params({"render_group_by": "source", "x_source": "channel"})
    form.set_method("fft")
    form.set_method("time")

    assert form._w_render_layout.isEnabled() is True
    assert form._choice_render_layout.isEnabled() is True
    assert form._w_x_channel.isHidden() is False
    assert form._field_hosts["x_origin"].isHidden() is True


def test_batch_builtin_preset_bar_uses_shared_provider_and_partial_apply(qtbot):
    from mf4_analyzer.analysis_presets import get_builtin_preset
    from mf4_analyzer.ui.drawers.batch.analysis_panel import AnalysisPanel

    panel = AnalysisPanel()
    qtbot.addWidget(panel)
    panel.set_method("order_time")
    # ``weighting`` is not declared by the order_time builtin patches, so it
    # is the field that proves "partial apply" only touches declared keys.
    panel.apply_params({"window": "kaiser", "weighting": "A"})
    emitted = []
    panel.presetApplied.connect(lambda key, patch: emitted.append((key, patch)))
    panel._preset_buttons["torque"].click()
    params = panel.get_params()

    expected = get_builtin_preset("order_time", "torque").params_copy()
    assert emitted == [("torque", expected)]
    assert params["nfft_mode"] == "auto"
    assert params["nfft"] is None
    for key in ("max_order", "order_res", "time_res", "samples_per_rev"):
        assert params[key] == expected[key]
    # C2: order_time now declares `window`, so applying the "frequency"
    # (torque) preset overwrites a previously custom window with flattop,
    # aligned with fft / fft_time. This is the deliberate behavior change.
    assert params["window"] == "flattop"
    # A field the preset patch does NOT declare stays untouched.
    assert params["weighting"] == "A"


def test_batch_time_hides_complete_preset_host_and_fft_restores_it(qtbot):
    from mf4_analyzer.ui.drawers.batch.analysis_panel import AnalysisPanel

    panel = AnalysisPanel()
    qtbot.addWidget(panel)
    panel.set_method("time")

    assert panel._preset_host.isHidden() is True
    assert panel._preset_title.parentWidget() is panel._preset_host
    assert all(
        button.parentWidget() is panel._preset_host
        for button in panel._preset_buttons.values()
    )

    panel.set_method("fft")
    assert panel._preset_host.isHidden() is False


def test_batch_method_and_preset_selectors_use_distinct_control_types(qtbot):
    from PyQt5.QtWidgets import QPushButton

    from mf4_analyzer.ui.drawers.batch.analysis_panel import AnalysisPanel

    panel = AnalysisPanel()
    qtbot.addWidget(panel)

    assert panel._method_title.text() == "分析方法"
    assert panel._preset_title.text() == "分析预设"
    assert all(
        isinstance(button, QPushButton)
        for button in panel._method_group._buttons.values()
    )
    assert all(
        isinstance(button, QPushButton)
        for button in panel._preset_buttons.values()
    )
    assert all(
        button.property("batchMethod")
        for button in panel._method_group._buttons.values()
    )
    assert not any(
        button.property("batchMethod")
        for button in panel._preset_buttons.values()
    )
    assert not any(button.isChecked() for button in panel._preset_buttons.values())


def test_batch_window_options_match_canonical_analysis_factory(qtbot):
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)

    assert {
        form._w_window.itemText(i) for i in range(form._w_window.count())
    } == {"hanning", "hamming", "blackman", "bartlett", "kaiser", "flattop"}
    assert form._w_window.findText("rectangular") == -1


def test_batch_source_interval_placeholder_and_error_omit_unit_suffix(qtbot):
    """D9: placeholder must be float()-parseable; errors steer away from units."""
    from mf4_analyzer.ui.drawers.batch.analysis_panel import AnalysisPanel

    panel = AnalysisPanel()
    qtbot.addWidget(panel)
    panel.set_method("fft")
    assert panel._source_interval_edit.placeholderText() == "0.0, 120.0"
    assert " s" not in panel._source_interval_edit.placeholderText()

    panel._source_interval_mode.setCurrentIndex(1)  # manual
    panel._source_interval_edit.setText("0.0, 120.0 s")
    err = panel.source_time_range_error()
    assert "数字不要带单位" in err
    assert panel.source_time_range() is None


def test_method_button_labels_fit_narrow_batch_column_with_production_qss(
    qapp, qtbot,
):
    from pathlib import Path

    from mf4_analyzer.ui.drawers.batch.method_buttons import MethodButtonGroup

    old_stylesheet = qapp.styleSheet()
    try:
        load_stylesheet(qapp)
        group = MethodButtonGroup()
        qtbot.addWidget(group)
        group.resize(288, group.sizeHint().height())
        group.show()
        qtbot.wait(20)

        widths = [button.width() for button in group._buttons.values()]
        assert max(widths) - min(widths) <= 1
        for button in group._buttons.values():
            text_width = button.fontMetrics().horizontalAdvance(button.text())
            assert button.width() >= text_width + 4
    finally:
        group.close()
        qapp.setStyleSheet(old_stylesheet)


def test_preset_radio_labels_fit_narrow_batch_column_with_production_qss(
    qapp, qtbot,
):
    from PyQt5.QtGui import QFont, QFontMetrics

    from mf4_analyzer.qt_chart_fonts import resolve_cjk_font
    from mf4_analyzer.ui.drawers.batch.analysis_panel import AnalysisPanel, _PresetCard

    old_stylesheet = qapp.styleSheet()
    try:
        load_stylesheet(qapp)
        panel = AnalysisPanel()
        qtbot.addWidget(panel)
        # BatchSheet enters compact mode at the supported 288 px pane width;
        # retain the centred title while hiding the second text level.
        panel.set_compact_mode(True)
        panel.resize(288, 650)
        panel.show()
        qtbot.wait(20)

        # Production QSS lists Microsoft YaHei first. Offscreen substitution of
        # that missing family can report a 1 px wider CJK advance than the
        # resolved chart face (PingFang SC here). A23 measures the known font,
        # not the sandbox alias.
        cjk = resolve_cjk_font()
        assert cjk is not None
        for button in panel._preset_buttons.values():
            title_metrics = QFontMetrics(QFont(
                cjk.family(), _PresetCard._TITLE_POINT_SIZE,
                QFont.Bold,
            ))
            assert button.width() >= title_metrics.horizontalAdvance(button.text()) + 16
            assert button.property("compact") is True
            assert button.summary_visible() is False
            assert button.property("textAlignment") == "center"
    finally:
        panel.close()
        qapp.setStyleSheet(old_stylesheet)


_RENDER_LAYOUT_NONE_HINT = "每项单独输出时，图内布局不生效；合并图片后可设置。"
_FFT_T_WIN_SINGLE_FRAME_HINT = "单帧 FFT 不使用窗长设置"
_FFT_T_WIN_FIXED_NFFT_HINT = "固定 NFFT 时，窗长由 NFFT 与采样率决定"


def test_none_grouping_puts_layout_reason_on_field_label_without_changing_value(
    qtbot,
):
    from PyQt5.QtTest import QSignalSpy

    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("time")
    form.apply_params({"render_group_by": "source", "render_layout": "subplot"})
    assert form._w_render_layout.currentData() == "subplot"
    assert form._choice_render_layout.isEnabled() is True
    assert form._field_labels["render_layout"].toolTip() == ""

    spy = QSignalSpy(form.paramsChanged)
    form._w_render_group_by.setCurrentIndex(
        form._w_render_group_by.findData("none")
    )
    assert len(spy) == 1
    assert form._w_render_layout.currentData() == "subplot"
    assert form._choice_render_layout.currentIndex() == 1
    assert form._w_render_layout.isEnabled() is False
    assert form._choice_render_layout.isEnabled() is False
    assert form._field_labels["render_layout"].toolTip() == _RENDER_LAYOUT_NONE_HINT
    driver = form._choice_render_layout._motion_driver
    assert driver is None or not driver.is_active()

    spy = QSignalSpy(form.paramsChanged)
    form._sync_render_group_by()
    assert len(spy) == 0
    assert form._w_render_layout.currentData() == "subplot"

    form._w_render_group_by.setCurrentIndex(
        form._w_render_group_by.findData("source")
    )
    assert form._w_render_layout.currentData() == "subplot"
    assert form._choice_render_layout.isEnabled() is True
    assert form._field_labels["render_layout"].toolTip() == ""
    assert form.get_params()["render_layout"] == "subplot"


def test_batch_run_lock_preserves_layout_business_disable(qtbot):
    from mf4_analyzer.ui.drawers.batch.sheet import BatchSheet

    sheet = BatchSheet(parent=None, files={}, current_preset=None)
    qtbot.addWidget(sheet)
    form = sheet._analysis_panel._param_form

    sheet.apply_method("time")
    form.apply_params({"render_group_by": "none"})
    assert form._choice_render_layout.isEnabled() is False
    assert form._w_render_layout.isEnabled() is False
    assert form._field_labels["render_layout"].toolTip() == _RENDER_LAYOUT_NONE_HINT

    sheet.lock_editing()
    assert form._choice_render_layout.isEnabled() is False
    assert form._w_render_layout.isEnabled() is False
    sheet.unlock_editing()
    assert form._choice_render_layout.isEnabled() is False
    assert form._w_render_layout.isEnabled() is False
    assert form._choice_render_layout.isEnabledTo(sheet._analysis_panel) is False
    assert form._field_labels["render_layout"].toolTip() == _RENDER_LAYOUT_NONE_HINT

    form.apply_params({"render_group_by": "source"})
    assert form._choice_render_layout.isEnabled() is True
    assert form._w_render_layout.isEnabled() is True

    sheet.lock_editing()
    assert form._choice_render_layout.isEnabled() is False
    assert form._choice_render_layout.isEnabledTo(sheet._analysis_panel) is True
    sheet.unlock_editing()
    assert form._choice_render_layout.isEnabled() is True
    assert form._w_render_layout.isEnabled() is True
    assert form._field_labels["render_layout"].toolTip() == ""


@pytest.mark.parametrize(
    ("avg_mode", "nfft_mode", "nfft_enabled", "t_win_enabled", "avg_overlap_enabled", "t_win_tip"),
    (
        ("单帧", "auto", False, False, False, _FFT_T_WIN_SINGLE_FRAME_HINT),
        ("单帧", "fixed", True, False, False, _FFT_T_WIN_SINGLE_FRAME_HINT),
        ("线性平均", "auto", False, True, True, ""),
        ("线性平均", "fixed", True, False, True, _FFT_T_WIN_FIXED_NFFT_HINT),
        ("峰值保持", "auto", False, True, True, ""),
        ("峰值保持", "fixed", True, False, True, _FFT_T_WIN_FIXED_NFFT_HINT),
    ),
)
def test_fft_field_applicability_matrix(
    qtbot, avg_mode, nfft_mode, nfft_enabled, t_win_enabled,
    avg_overlap_enabled, t_win_tip,
):
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("fft")
    # Auto mode does not write nfft; seed the widget so disablement keeps it.
    form._w_nfft.setValue(2048)
    form.apply_params({
        "avg_mode": avg_mode,
        "nfft_mode": nfft_mode,
        "nfft": 2048,
        "t_win_s": 2.25,
        "avg_overlap": 75,
        "overlap": 0.4,
    })

    assert form._w_nfft.isEnabled() is nfft_enabled
    assert form._w_t_win_s.isEnabled() is t_win_enabled
    assert form._w_avg_overlap.isEnabled() is avg_overlap_enabled
    assert form._field_labels["t_win_s"].toolTip() == t_win_tip
    assert form._w_nfft.value() == 2048
    assert form._w_t_win_s.value() == pytest.approx(2.25)
    assert form._w_avg_overlap.value() == 75
    assert form._w_overlap.value() == pytest.approx(0.4)

    form.set_method("fft_time")
    assert form._w_t_win_s.isEnabled() is True
    assert form._field_labels["t_win_s"].toolTip() == ""
    assert form._w_t_win_s.value() == pytest.approx(2.25)

    form.set_method("frf")
    assert form._w_t_win_s.isEnabled() is True
    assert form._field_labels["t_win_s"].toolTip() == ""
    assert form._w_t_win_s.value() == pytest.approx(2.25)

    form.set_method("fft")
    assert form._w_nfft.isEnabled() is nfft_enabled
    assert form._w_t_win_s.isEnabled() is t_win_enabled
    assert form._w_avg_overlap.isEnabled() is avg_overlap_enabled
    assert form._field_labels["t_win_s"].toolTip() == t_win_tip
    assert form._w_nfft.value() == 2048
    assert form._w_t_win_s.value() == pytest.approx(2.25)
    assert form._w_avg_overlap.value() == 75
    assert form._w_overlap.value() == pytest.approx(0.4)


def test_fft_window_applicability_refreshes_from_either_upstream(qtbot):
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("fft")
    form.apply_params({"avg_mode": "线性平均", "nfft_mode": "auto"})
    assert form._w_t_win_s.isEnabled() is True
    assert form._field_labels["t_win_s"].toolTip() == ""

    form._w_nfft_mode.setCurrentIndex(form._w_nfft_mode.findData("fixed"))
    assert form._w_t_win_s.isEnabled() is False
    assert form._field_labels["t_win_s"].toolTip() == _FFT_T_WIN_FIXED_NFFT_HINT
    assert form._w_avg_overlap.isEnabled() is True

    form._w_avg_mode.setCurrentText("单帧")
    assert form._w_t_win_s.isEnabled() is False
    assert form._field_labels["t_win_s"].toolTip() == _FFT_T_WIN_SINGLE_FRAME_HINT
    assert form._w_avg_overlap.isEnabled() is False
    assert form._w_nfft.isEnabled() is True

    form._w_nfft_mode.setCurrentIndex(form._w_nfft_mode.findData("auto"))
    assert form._w_t_win_s.isEnabled() is False
    assert form._field_labels["t_win_s"].toolTip() == _FFT_T_WIN_SINGLE_FRAME_HINT
    assert form._w_nfft.isEnabled() is False

    form._w_avg_mode.setCurrentText("峰值保持")
    assert form._w_t_win_s.isEnabled() is True
    assert form._field_labels["t_win_s"].toolTip() == ""
    assert form._w_avg_overlap.isEnabled() is True


def test_fft_hides_ordinary_overlap_but_round_trips_old_payload(qtbot):
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("fft")
    assert "overlap" not in form.visible_field_names()
    assert {
        "window", "nfft_mode", "nfft", "t_win_s",
        "avg_mode", "avg_overlap", "amplitude_definition", "weighting",
    } == form.visible_field_names()

    form.apply_params({
        "overlap": 0.75,
        "avg_mode": "单帧",
        "nfft_mode": "auto",
        "t_win_s": 2.25,
    })
    assert "overlap" not in form.visible_field_names()
    assert form._w_overlap.isHidden() is True
    assert form._field_hosts["overlap"].isHidden() is True
    assert form._w_overlap.value() == pytest.approx(0.75)
    assert form.get_params()["overlap"] == pytest.approx(0.75)
    assert form._w_t_win_s.value() == pytest.approx(2.25)

    form.set_method("fft_time")
    assert "overlap" in form.visible_field_names()
    assert form._w_overlap.value() == pytest.approx(0.75)
    assert form.get_params()["overlap"] == pytest.approx(0.75)

    form.set_method("fft")
    assert "overlap" not in form.visible_field_names()
    assert form._w_overlap.value() == pytest.approx(0.75)
    assert form.get_params()["overlap"] == pytest.approx(0.75)


@pytest.mark.parametrize("stored, shown", [(0, 0), (1, 1), (2, 2), (95, 95), (0.25, 25)])
def test_average_overlap_reads_back_as_whole_percent(qtbot, stored, shown):
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("fft")
    form.apply_params({"avg_mode": "线性平均", "avg_overlap": stored})
    assert form.get_params()["avg_overlap"] == shown


def test_single_frame_fft_amplitude_ignores_window_and_overlap():
    import numpy as np

    from mf4_analyzer.batch_compute import compute_fft_dataframe

    fs = 1000.0
    sig = np.sin(2.0 * np.pi * 40.0 * np.arange(2048) / fs)
    base = {
        "avg_mode": "单帧",
        "nfft_mode": "auto",
        "window": "hanning",
        "t_win_s": 1.0,
        "overlap": 0.0,
        "avg_overlap": 50,
    }
    changed = {
        **base,
        "t_win_s": 3.0,
        "overlap": 0.75,
        "avg_overlap": 10,
    }
    first = compute_fft_dataframe(sig, fs, base)
    second = compute_fft_dataframe(sig, fs, changed)
    np.testing.assert_array_equal(
        first["amplitude"].to_numpy(), second["amplitude"].to_numpy(),
    )
    np.testing.assert_array_equal(
        first["frequency_hz"].to_numpy(), second["frequency_hz"].to_numpy(),
    )


def test_grouping_cards_keep_cartesian_fallback_and_accept_snapshot(qtbot):
    from mf4_analyzer.ui.drawers.batch.method_buttons import DynamicParamForm
    from mf4_analyzer.ui.drawers.batch.sheet import GroupingCountSnapshot

    form = DynamicParamForm()
    qtbot.addWidget(form)
    form.set_method("time")
    form.set_grouping_counts(source_count=2, signal_count=2)
    cards = form._grouping_cards._buttons
    assert cards["none"].formula_text() == "2 × 2 → 4 张"

    form.set_grouping_snapshot(GroupingCountSnapshot(
        status="ready",
        task_count=2,
        groups_by_mode={"none": 2, "source": 2, "channel": 2},
        images_enabled=True,
        artifact_count=4,
    ))
    assert cards["none"].formula_text() == "2 项 → 2 张"
    assert cards["source"].formula_text() == "2 个数据源 → 2 张"
    assert cards["channel"].formula_text() == "2 个信号 → 2 张"


_ACTIVE_CARD_INKS = ("#0b73e7", "#1769e0", "#0f56bd")


def _count_exact_rgb(image, hex_color: str) -> int:
    from PyQt5.QtGui import QColor

    rgb = QColor(hex_color).rgb()
    return sum(
        image.pixel(x, y) == rgb
        for y in range(image.height())
        for x in range(image.width())
    )


def _active_ink_counts(image) -> dict[str, int]:
    return {color: _count_exact_rgb(image, color) for color in _ACTIVE_CARD_INKS}


def _send_wheel(widget, qapp) -> None:
    from PyQt5.QtCore import QPoint, QPointF, Qt
    from PyQt5.QtGui import QWheelEvent

    pos = QPoint(max(widget.width() // 2, 1), max(widget.height() // 2, 1))
    event = QWheelEvent(
        QPointF(pos),
        QPointF(widget.mapToGlobal(pos)),
        QPoint(0, 120),
        QPoint(0, 120),
        Qt.NoButton,
        Qt.NoModifier,
        Qt.NoScrollPhase,
        False,
    )
    qapp.sendEvent(widget, event)


def _show_painted_card(qtbot, qapp, card, *, width, height):
    qtbot.addWidget(card)
    card.setCheckable(True)
    card.setChecked(True)
    card.resize(width, height)
    card.show()
    qapp.processEvents()
    return card


@pytest.mark.parametrize("via", ("self", "ancestor"))
def test_disabled_checked_preset_card_does_not_paint_active_blue(qtbot, qapp, via):
    from PyQt5.QtWidgets import QWidget

    from mf4_analyzer.ui.drawers.batch.analysis_panel import _PresetCard

    old = qapp.styleSheet()
    try:
        load_stylesheet(qapp)
        host = QWidget()
        qtbot.addWidget(host)
        card = _PresetCard(host)
        card.setText("均衡")
        card.set_summary_text("hann · 1 s")
        _show_painted_card(qtbot, qapp, card, width=150, height=66)
        enabled_counts = _active_ink_counts(card.grab().toImage())
        assert enabled_counts["#0b73e7"] > 0, enabled_counts

        if via == "ancestor":
            host.setEnabled(False)
        else:
            card.setEnabled(False)
        qapp.processEvents()
        card.repaint()

        assert card.isChecked() is True
        assert card.isEnabled() is False
        assert card.text() == "均衡"
        assert card.summary_text() == "hann · 1 s"
        disabled_counts = _active_ink_counts(card.grab().toImage())
        assert disabled_counts["#0b73e7"] == 0, disabled_counts
        assert disabled_counts["#1769e0"] == 0, disabled_counts
        assert disabled_counts["#0f56bd"] == 0, disabled_counts
    finally:
        qapp.setStyleSheet(old)


@pytest.mark.parametrize("via", ("self", "ancestor"))
@pytest.mark.parametrize("mode", ("none", "source", "channel"))
def test_disabled_checked_grouping_card_mutes_title_radio_and_formula(
    qtbot, qapp, via, mode,
):
    from PyQt5.QtWidgets import QWidget

    from mf4_analyzer.ui.drawers.batch.method_buttons import _GroupingCard

    old = qapp.styleSheet()
    try:
        load_stylesheet(qapp)
        host = QWidget()
        qtbot.addWidget(host)
        card = _GroupingCard("每项单独\n每任务一张", mode, host)
        card.set_counts(2, 2)
        _show_painted_card(qtbot, qapp, card, width=220, height=140)
        enabled_counts = _active_ink_counts(card.grab().toImage())
        assert (
            enabled_counts["#1769e0"] > 0 or enabled_counts["#0f56bd"] > 0
        ), enabled_counts

        if via == "ancestor":
            host.setEnabled(False)
        else:
            card.setEnabled(False)
        qapp.processEvents()
        card.repaint()

        assert card.isChecked() is True
        assert card.isEnabled() is False
        assert "2" in card.formula_text()
        disabled_counts = _active_ink_counts(card.grab().toImage())
        assert disabled_counts["#0b73e7"] == 0, disabled_counts
        assert disabled_counts["#1769e0"] == 0, disabled_counts
        assert disabled_counts["#0f56bd"] == 0, disabled_counts
    finally:
        qapp.setStyleSheet(old)


def test_batch_sheet_parent_lock_blocks_painted_cards_without_clearing_values(
    qtbot, qapp,
):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QSignalSpy

    from mf4_analyzer.ui.drawers.batch.sheet import BatchSheet

    old = qapp.styleSheet()
    try:
        load_stylesheet(qapp)
        sheet = BatchSheet(None, files={})
        qtbot.addWidget(sheet)
        sheet.apply_method("time")
        form = sheet._analysis_panel._param_form
        form.apply_params({"render_group_by": "source", "render_layout": "subplot"})
        grouping = form._grouping_cards._buttons["source"]
        grouping.setChecked(True)
        sheet.show()
        qapp.processEvents()

        method_changed = QSignalSpy(sheet._analysis_panel.methodChanged)
        params_changed = QSignalSpy(sheet._analysis_panel.paramsChanged)
        grouping_changed = QSignalSpy(form._grouping_cards.changed)
        before_params = dict(form.get_params())
        before_method = sheet.method()

        sheet.lock_editing()
        qapp.processEvents()
        grouping.repaint()
        locked_counts = _active_ink_counts(grouping.grab().toImage())
        assert grouping.isEnabled() is False
        assert locked_counts["#1769e0"] == 0, locked_counts
        assert locked_counts["#0f56bd"] == 0, locked_counts

        qtbot.mouseClick(grouping, Qt.LeftButton)
        qtbot.mouseClick(form._grouping_cards._buttons["channel"], Qt.LeftButton)
        qtbot.keyClick(grouping, Qt.Key_Space)
        qtbot.keyClick(grouping, Qt.Key_Return)
        _send_wheel(grouping, qapp)
        qtbot.mouseClick(sheet._analysis_panel._method_group._buttons["frf"], Qt.LeftButton)
        qapp.processEvents()

        assert sheet.method() == before_method
        assert form.get_params() == before_params
        assert grouping.isChecked() is True
        assert list(method_changed) == []
        assert list(params_changed) == []
        assert list(grouping_changed) == []

        sheet.unlock_editing()
        qapp.processEvents()
        assert form._w_render_layout.isEnabled() is True
        assert form.get_params()["render_group_by"] == "source"
        assert form.get_params()["render_layout"] == "subplot"
        assert grouping.isChecked() is True
    finally:
        qapp.setStyleSheet(old)


def test_batch_sheet_parent_lock_blocks_checked_preset_card(qtbot, qapp):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QSignalSpy

    from mf4_analyzer.ui.drawers.batch.sheet import BatchSheet

    old = qapp.styleSheet()
    try:
        load_stylesheet(qapp)
        sheet = BatchSheet(None, files={})
        qtbot.addWidget(sheet)
        sheet.apply_method("fft")
        panel = sheet._analysis_panel
        panel._preset_buttons["torque"].click()
        card = panel._preset_buttons["torque"]
        sheet.show()
        qapp.processEvents()
        assert card.isChecked() is True
        applied = panel.preset_state_text()
        params = dict(panel.get_params())
        applied_spy = QSignalSpy(panel.presetApplied)
        method_spy = QSignalSpy(panel.methodChanged)

        sheet.lock_editing()
        qapp.processEvents()
        card.repaint()
        counts = _active_ink_counts(card.grab().toImage())
        assert card.isEnabled() is False
        assert counts["#0b73e7"] == 0, counts

        qtbot.mouseClick(panel._preset_buttons["vibration"], Qt.LeftButton)
        qtbot.keyClick(card, Qt.Key_Space)
        _send_wheel(card, qapp)
        qapp.processEvents()

        assert card.isChecked() is True
        assert panel.preset_state_text() == applied
        assert panel.get_params() == params
        assert list(applied_spy) == []
        assert list(method_spy) == []

        sheet.unlock_editing()
        qapp.processEvents()
        assert card.isChecked() is True
        assert panel.preset_state_text() == applied
        assert panel.get_params() == params
    finally:
        qapp.setStyleSheet(old)


@pytest.mark.parametrize("status", ("done", "cancelled", "blocked"))
def test_run_unlock_restores_only_applicable_business_locks(qtbot, status):
    from mf4_analyzer.batch import BatchOutput, BatchRunResult
    from mf4_analyzer.ui.drawers.batch.sheet import BatchSheet

    sheet = BatchSheet(None, files={})
    qtbot.addWidget(sheet)
    sheet.apply_method("fft")
    form = sheet._analysis_panel._param_form
    form._w_nfft.setValue(2048)
    form.apply_params({
        "avg_mode": "单帧",
        "nfft_mode": "auto",
        "nfft": 2048,
        "t_win_s": 2.25,
        "avg_overlap": 75,
    })
    output = sheet._output_panel
    output.combo_amp_unit.setCurrentText("Linear")
    sheet.apply_outputs(BatchOutput(export_data=True, export_image=False))
    assert form._w_nfft.isEnabled() is False
    assert form._w_t_win_s.isEnabled() is False
    assert output.db_reference_control.isEnabled() is False
    assert output._chk_image.isChecked() is False

    sheet.lock_editing()
    sheet._last_result = BatchRunResult(status=status)
    sheet._on_thread_finished()

    assert form._w_nfft.isEnabled() is False
    assert form._w_t_win_s.isEnabled() is False
    assert form._w_nfft.value() == 2048
    assert form._w_t_win_s.value() == pytest.approx(2.25)
    assert output.combo_amp_unit.currentText() == "Linear"
    assert output.db_reference_control.isEnabled() is False
    assert output._chk_image.isChecked() is False
    assert form._w_avg_mode.currentText() == "单帧"


def test_preview_finish_does_not_clear_linear_or_auto_locks(qtbot):
    from mf4_analyzer.ui.drawers.batch.sheet import BatchSheet

    sheet = BatchSheet(None, files={})
    qtbot.addWidget(sheet)
    sheet.apply_method("fft")
    form = sheet._analysis_panel._param_form
    form._w_nfft.setValue(4096)
    form.apply_params({"nfft_mode": "auto", "nfft": 4096})
    sheet._output_panel.combo_amp_unit.setCurrentText("Linear")
    sheet.lock_editing()
    sheet._running = False
    sheet._on_preview_thread_finished()
    sheet.unlock_editing()

    assert form._w_nfft.isEnabled() is False
    assert form._w_nfft.value() == 4096
    assert sheet._output_panel.combo_amp_unit.currentText() == "Linear"
    assert sheet._output_panel.db_reference_control.isEnabled() is False


def test_batch_value_only_combos_skip_unused_popups(qapp, qtbot):
    from mf4_analyzer.ui.drawers.batch.sheet import BatchSheet

    load_stylesheet(qapp)
    sheet = BatchSheet(None, files={})
    qtbot.addWidget(sheet)
    sheet.show()
    form = sheet._analysis_panel._param_form
    holders = [choice.bound_combo() for choice in form._choice_widgets.values()]
    holders.extend([
        form._w_render_group_by,
        sheet._input_panel._target_policy_combo,
        sheet._analysis_panel._chart_statistics._range_mode_combo,
        sheet._analysis_panel._slice._axis_combo,
    ])
    for method in ("time", "fft", "fft_time", "order_time", "frf"):
        sheet._analysis_panel.set_method(method)
        for combo in holders:
            assert combo.isHidden()
            assert not combo.property("_tracelabPopupPrepared")
        if method in ("fft", "frf"):
            # A real selector also starts hidden, then returns after switching.
            assert form._w_window.isVisible()
            assert form._w_window.property("_tracelabPopupPrepared")
            form._w_window.showPopup()
            assert form._w_window.view().isVisible()
            form._w_window.hidePopup()


def test_batch_method_weight_changes_without_shifting_other_tabs(qtbot, qapp):
    from PyQt5.QtGui import QFont, QFontMetrics

    from mf4_analyzer.ui.drawers.batch.method_buttons import MethodButtonGroup

    load_stylesheet(qapp)
    group = MethodButtonGroup()
    qtbot.addWidget(group)
    group.show()
    qapp.processEvents()
    buttons = tuple(group._buttons.values())
    before = [button.geometry() for button in buttons]
    for key, selected in group._buttons.items():
        if key == "time":
            group.set_method(key)
        else:
            selected.click()
        qapp.processEvents()
        assert [button.geometry() for button in buttons] == before
        for button in buttons:
            expected = QFont.Bold if button is selected else QFont.Normal
            assert button.font().weight() == expected
            font = button.font()
            font.setBold(True)
            assert QFontMetrics(font).horizontalAdvance(button.text()) + 22 <= button.width()
