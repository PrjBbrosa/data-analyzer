"""Time-range rows and the X-axis card of the Inspector."""
import pytest
from PyQt5.QtCore import QPoint, QRect, Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QFormLayout, QLabel, QMainWindow, QToolButton

from mf4_analyzer.ui.inspector import Inspector
from mf4_analyzer.ui.main_window.analysis_time_range import TimeRangeIntent
from mf4_analyzer.ui.time_xaxis import (
    CHANNEL_MODE,
    EXACT_SOURCE,
    PER_SOURCE_NAME,
    CustomXAxisSpec,
)

from tests.ui.test_inspector_first_show_layout import _stable_paints

MODES = ("time", "fft", "fft_time", "order", "frf")
ANALYSIS = MODES[1:]


@pytest.fixture
def pane(qtbot, qapp):
    from mf4_analyzer.ui_kit import load_stylesheet

    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    win = QMainWindow()
    qtbot.addWidget(win)
    inspector = Inspector(win)
    win.setCentralWidget(inspector)
    win.resize(320, 900)
    win.show()
    qtbot.waitExposed(win)
    inspector.top.set_range_limits(0, 1000)
    inspector.top.set_range_values(2, 8)
    return win, inspector


def _rect(inspector, widget):
    return QRect(widget.mapTo(inspector, QPoint()), widget.size())


def _click(top, index):
    QTest.mouseClick(top.choice_range.buttons()[index], Qt.LeftButton)


def _type(top, text, *, spin="spin_start"):
    edit = getattr(top, spin)
    edit.setFocus()
    edit.selectAll()
    QTest.keyClicks(edit.lineEdit(), text)


# -- R8: X-axis card ---------------------------------------------------------

def test_xaxis_card_is_last_and_never_folds(pane, qapp):
    _win, inspector = pane
    top, xaxis_card = inspector.top, inspector._xaxis_card
    middle = _rect(inspector, top.filter_card())
    assert _rect(inspector, xaxis_card).top() > middle.bottom()
    assert middle.top() > _rect(inspector, top.range_card()).bottom()
    assert top.applied_xaxis_text() == "自动(时间)"
    assert top.findChildren(QToolButton, "inspectorCollapser") == []
    for mode in ("time", "fft", "time"):
        inspector.set_mode(mode)
    qapp.processEvents()
    for control in (top.choice_xaxis, top.edit_xlabel, top.btn_apply_xaxis):
        assert control.isVisible()
        assert _rect(inspector, xaxis_card).contains(_rect(inspector, control))


def test_long_xaxis_name_does_not_widen_the_page(pane, qapp):
    _win, inspector = pane
    name = "Rte_MotPlan_ActMotorTorqEst_gdf32_" * 6
    width = inspector._xaxis_card.width()
    inspector.top.set_applied_xaxis(name)
    qapp.processEvents()
    assert inspector._xaxis_card.width() == width
    assert inspector._scroll.horizontalScrollBar().maximum() == 0
    label = inspector.top._applied_xaxis_label
    assert inspector.top.applied_xaxis_text() == name and label.toolTip() == name
    title = inspector._xaxis_card.findChild(QLabel, "inspectorGroupTitle")
    assert title.text() == "横坐标" and title.width() >= title.sizeHint().width()


def test_xaxis_summary_names_the_applied_axis_not_the_draft(pane):
    top = pane[1].top
    top.set_xaxis_candidates([("speed · 1/1", (PER_SOURCE_NAME, None, "speed"))])
    top.set_xaxis_mode("channel")
    assert top.applied_xaxis_text() == "自动(时间)"
    top.set_applied_xaxis("speed")
    assert top.applied_xaxis_text() == "speed"
    top.set_curve_bound_xaxis_summary("文件内绑定 · 2 条曲线")
    assert top.applied_xaxis_text() == "曲线自带"
    top.set_curve_bound_xaxis_summary()
    assert top.applied_xaxis_text() == "speed"
    top.set_applied_xaxis(None)
    assert top.applied_xaxis_text() == "自动(时间)"


def test_applied_axis_row_shows_only_while_the_draft_differs(pane, qapp):
    top = pane[1].top
    row = top._applied_xaxis_row
    assert row.isHidden() and top.choice_xaxis.parent() is top._xaxis_header
    top.set_xaxis_candidates([
        (name, (PER_SOURCE_NAME, None, name)) for name in ("speed", "torque")])
    top.choice_xaxis.buttons()[1].click()
    assert not row.isHidden() and top.applied_xaxis_text() == "自动(时间)"
    top.set_applied_xaxis("speed")
    assert row.isHidden()
    top.set_xaxis_channel_data((PER_SOURCE_NAME, None, "torque"))
    assert not row.isHidden() and top.applied_xaxis_text() == "speed"
    top.set_curve_bound_xaxis_summary("文件内绑定 · 2 条曲线")
    assert row.isHidden()


def test_xaxis_summary_follows_apply_drop_views_and_source_loss(qtbot, qapp, loaded_csv):
    from tests.ui.test_split_focus_routing import _enter_split
    from tests.ui.test_view_switch_integration import _fid, _make_loaded_window, _set_checked

    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    fid = _fid(w)
    _set_checked(w, "speed")
    w.plot_time()
    top = w.inspector.top

    # Draft in the controls, then 应用.
    top.choice_xaxis.buttons()[1].click()
    top.set_xaxis_channel_data((PER_SOURCE_NAME, None, "torque"))
    assert top.applied_xaxis_text() == "自动(时间)"
    top.btn_apply_xaxis.click()
    assert top.applied_xaxis_text() == "torque"

    # A second View starts on time; each View brings its own axis back.
    w.view_manager.new_view()
    qapp.processEvents()
    w.view_manager.set_active(1)
    qapp.processEvents()
    second = top.applied_xaxis_text()
    w.apply_time_xaxis_spec(CustomXAxisSpec())
    assert top.applied_xaxis_text() == "自动(时间)"
    w.view_manager.set_active(0)
    qapp.processEvents()
    assert top.applied_xaxis_text() == "torque", second
    _enter_split(w, qapp)
    assert top.applied_xaxis_text() == "torque"
    w.chart_stack.set_focused_card(w.chart_stack.focused_card())

    # Dropping a channel on the X band applies at once.
    w._on_time_channel_drop(w.chart_stack.focused_canvas(), (fid, "speed"), "xaxis")
    assert top.applied_xaxis_text() == "speed"

    # An exact source that is gone falls back to time.
    w.apply_time_xaxis_spec(CustomXAxisSpec(
        mode=CHANNEL_MODE, resolver=EXACT_SOURCE, source_fid=fid, channel="speed"))
    assert top.applied_xaxis_text() == "speed"
    w._custom_xaxis_spec = CustomXAxisSpec(
        mode=CHANNEL_MODE, resolver=EXACT_SOURCE, source_fid="gone", channel="speed")
    w._refresh_channel_dependent_controls()
    assert top.applied_xaxis_text() == "自动(时间)"


def test_xaxis_summary_after_project_restore_and_last_close(
    qtbot, qapp, loaded_csv, tmp_path,
):
    from mf4_analyzer.ui.main_window import MainWindow
    from tests.ui.test_view_switch_integration import _fid, _make_loaded_window, _set_checked

    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    _set_checked(w, "speed")
    w._on_time_channel_drop(w.canvas_time, (_fid(w), "torque"), "xaxis")
    project = tmp_path / "x.tlproj"
    assert w.save_project(project) is True
    w._reset_plot_state(scope="file")
    assert w.inspector.top.applied_xaxis_text() == "torque"

    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.show()
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    qapp.processEvents()
    top = restored.inspector.top
    assert top.applied_xaxis_text() == "torque"
    restored._confirm_last_source_removal = lambda *_a, **_k: "close"
    restored._close(_fid(restored))
    qapp.processEvents()
    assert not restored.files
    assert top.applied_xaxis_text() == "自动(时间)"


def test_xaxis_summary_for_curve_bound_view(qapp, qtbot, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers import wwt_factory as wwt
    from tests._helpers.import_tasks import wait_for_imports

    window = MainWindow()
    qtbot.addWidget(window)
    monkeypatch.setattr(window._wwt_import, "_ask_layout", lambda *_a, **_k: True)
    window._load_one(str(wwt.record_only_clipped_initial_view(tmp_path / "r.wwt")))
    wait_for_imports(window)
    qapp.processEvents()
    top = window.inspector.top
    assert top.applied_xaxis_text() == "曲线自带"
    state = window.view_manager.get(window.view_manager.active)
    window._capture_range_change_into_view(state, window.canvas_time)
    window.inspector.top.choice_range.buttons()[1].click()
    assert top.applied_xaxis_text() == "曲线自带"


# -- R9: ordinary rows, aligned with their card ------------------------------

def _reference_field(inspector, mode):
    """(label left, field left, field right) of another row on this page."""
    if mode == "time":
        panel = inspector.filter_panel
        label, field = panel._form.labelForField(panel.combo_kind.parentWidget()), panel.combo_kind
    elif mode == "frf":
        field = inspector.frf_ctx.combo_input
        label = field.parentWidget().findChild(QLabel, "frfInputDot")
    else:
        field = inspector._analysis_context(mode).spin_fs
        host = field
        while True:
            label = next((form.labelForField(host) for form in
                          inspector._analysis_context(mode).findChildren(QFormLayout)
                          if form.labelForField(host) is not None), None)
            if label is not None:
                break
            host = host.parentWidget()
    rect = _rect(inspector, field)
    return _rect(inspector, label).left(), rect.left(), rect.right()


@pytest.mark.parametrize("scheme", [MODES, MODES[::-1]])
def test_range_rows_share_the_columns_of_their_card(pane, qapp, scheme):
    _win, inspector = pane
    top = inspector.top
    inspector.filter_panel.set_enabled(True)
    long_values = (0.011594889123456, 38.88196341234567)
    for mode in scheme:
        inspector.set_mode(mode)
        top.set_range_values(*long_values)
        _click(top, 1)
        qapp.processEvents()
        label_left, left, right = _reference_field(inspector, mode)
        mode_label, start_label = top.range_labels()
        assert mode_label.text() == ("时间范围" if mode == "time" else "分析时间:")
        for label, field in ((mode_label, top.choice_range),
                             (start_label, top._range_row_host)):
            rect = _rect(inspector, field)
            assert _rect(inspector, label).left() == label_left, mode
            assert (rect.left(), rect.right()) == (left, right), mode
            assert label.width() >= label.fontMetrics().horizontalAdvance(label.text())
            assert abs(_rect(inspector, label).center().y() - rect.center().y()) <= 4
        choice, start = _rect(inspector, top.choice_range), _rect(inspector, top.spin_start)
        strip = _rect(inspector, top.overview)
        assert strip.top() - choice.bottom() - 1 == start.top() - strip.bottom() - 1 == 4
        assert abs(top.spin_start.width() - top.spin_end.width()) <= 1
        assert top.spin_start.width() >= 60
        for button in top.choice_range.buttons():
            text = button.fontMetrics().horizontalAdvance(button.text())
            assert text <= button.contentsRect().width()
        assert inspector._scroll.horizontalScrollBar().maximum() == 0
        assert top.range_values() == long_values


@pytest.mark.parametrize("mode", ANALYSIS)
def test_status_line_only_takes_space_with_text(pane, qtbot, qapp, mode):
    _win, inspector = pane
    top = inspector.top
    inspector.set_mode(mode)
    top.set_range_intent_status("full")
    qapp.processEvents()
    group, choice = top.range_group(), top.choice_range
    card = group.parentWidget()

    def tail():
        below = [w for w in (choice, top._range_row_host, top._range_status_host) if w.isVisible()]
        last = max(_rect(inspector, w).bottom() for w in below)
        if mode == "frf":
            return _rect(inspector, inspector.frf_ctx.btn_view_time).top() - last - 1
        return _rect(inspector, card).bottom() - last

    spare = tail()
    assert spare <= (6 if mode == "frf" else 12)
    for kind, shown in (("draft", True), ("full", False), ("unavailable", True), ("full", False)):
        with _stable_paints(inspector, qtbot, qapp):
            top.set_range_intent_status(kind)
        assert top._range_status_host.isVisible() == shown
        assert tail() == spare


def test_frf_view_in_time_button_sits_right_under_the_range(pane, qapp):
    _win, inspector = pane
    inspector.set_mode("frf")
    qapp.processEvents()
    gap = (_rect(inspector, inspector.frf_ctx.btn_view_time).top()
           - _rect(inspector, inspector.top._range_row_host).bottom() - 1)
    assert gap <= 6


# -- 开始/结束 stay on screen; 全时段 makes them read-only --------------------

@pytest.mark.parametrize("mode", MODES)
def test_start_end_are_always_shown(pane, qtbot, qapp, mode):
    _win, inspector = pane
    top = inspector.top
    inspector.set_mode(mode)
    top.set_range_values(2, 8)
    qapp.processEvents()
    place = _rect(inspector, top._range_row_host)

    def check(selected):
        for spin in (top.spin_start, top.spin_end):
            assert spin.isVisible() and spin.isReadOnly() != selected
        assert _rect(inspector, top._range_row_host) == place

    check(False)
    for index in (1, 0, 1):
        with _stable_paints(inspector, qtbot, qapp):
            top.choice_range.buttons()[index].click()
        check(bool(index))
        assert top.range_values() == (2, 8)
    # Programmatic writes keep up without the user signal.
    top.set_range_enabled(False, silent=True)
    check(False)
    top.set_range_from_span(3, 4)
    check(True)


def test_start_end_follow_each_page_on_switch(pane, qapp):
    _win, inspector = pane
    top = inspector.top
    _click(top, 1)
    for mode in (*ANALYSIS, "time"):
        inspector.set_mode(mode)
        assert top.spin_start.isVisible()
        assert top.spin_start.isReadOnly() == (mode != "time")


@pytest.mark.parametrize("kind, needs_review", [
    ("full", False), ("enabled", False), ("unavailable", False), ("draft", False),
    ("invalid", False), ("full", True), ("unavailable", True),
])
def test_status_changes_keep_the_values_visible(pane, qapp, kind, needs_review):
    _win, inspector = pane
    top = inspector.top
    inspector.set_mode("fft")
    top.set_range_intent_status(kind, needs_review=needs_review)
    qapp.processEvents()
    assert top.spin_start.isVisible() and top.spin_end.isVisible()
    # A page switch does not carry the status text along.
    top.set_range_intent_status("draft")
    inspector.set_mode("order")
    assert top.spin_start.isVisible() and top.range_intent_status_text() == ""


@pytest.mark.parametrize("text, expected", [
    ("3.5", (3.5, 8)),
    ("-", (2, 8)),
    ("9", (2, 8)),  # after the end
])
@pytest.mark.parametrize("focus_moves", [True, False])
def test_back_to_full_while_typing(pane, qapp, text, expected, focus_moves):
    """A mouse press takes the focus first; an accessibility click does not."""
    win, inspector = pane
    top = inspector.top
    _click(top, 1)
    win.activateWindow()
    qapp.processEvents()
    _type(top, text)
    edited, invalid = [], []
    top.range_edited.connect(lambda *span: edited.append(span))
    top.range_edit_invalid.connect(lambda: invalid.append(1))
    if focus_moves:
        _click(top, 0)
    else:
        top.choice_range.buttons()[0].click()
    qapp.processEvents()
    assert top.spin_start.isReadOnly()
    if not focus_moves:
        assert edited == [] and invalid == []
    assert top.range_values() == expected
    assert top.query_range_edit().status == "unchanged"
    before = len(edited), len(invalid)
    _click(top, 1)
    assert not top.spin_start.isReadOnly() and top.spin_start.hasAcceptableInput()
    assert top.range_values() == expected
    assert (len(edited), len(invalid)) == before


def test_locking_from_code_does_not_commit_the_open_editor(pane, qapp):
    win, inspector = pane
    top = inspector.top
    _click(top, 1)
    win.activateWindow()
    qapp.processEvents()
    _type(top, "5")
    if QApplication.focusWidget() is not top.spin_start:
        pytest.skip("platform did not activate the window")
    edited = []
    top.range_edited.connect(lambda *span: edited.append(span))
    top.set_range_enabled(False, silent=True)
    top.set_range_values(1, 9)
    assert edited == [] and top.range_values() == (1, 9)
    assert QApplication.focusWidget() is top.choice_range.buttons()[0]


@pytest.mark.parametrize("text", ["0.4", "-"])
def test_window_full_while_typing_ends_in_full(qtbot, qapp, loaded_csv, text):
    from tests.ui.test_view_switch_integration import _fid, _make_loaded_window

    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    fid = _fid(w)
    w.toolbar._set_mode("fft")
    w._attach_files_to_active_context([fid])
    w.navigator.set_checked_channels([(fid, "speed")])
    qapp.processEvents()
    top = w.inspector.top
    state, idx = w._analysis_range_target("fft")
    _click(top, 1)
    assert state.panes[idx].time_range is not None and not top.spin_start.isReadOnly()
    _type(top, text)
    computed = []
    w.inspector.fft_requested.connect(lambda: computed.append(1))
    _click(top, 0)
    qapp.processEvents()
    assert state.panes[idx].time_range is None
    assert not top.range_enabled() and top.spin_start.isReadOnly()
    assert top._range_intent_kind == "full" and top.range_intent_status_text() == ""
    assert w._analysis_context.time_range.draft_for("fft", state.view_id, idx) is None
    assert computed == []


def test_window_draft_shows_values_as_soon_as_its_page_opens(qtbot, qapp, loaded_csv):
    from tests.ui.test_view_switch_integration import _fid, _make_loaded_window

    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    fid = _fid(w)
    w.toolbar._set_mode("fft")
    w._attach_files_to_active_context([fid])
    w.navigator.set_checked_channels([(fid, "speed")])
    qapp.processEvents()
    top = w.inspector.top
    w._apply_user_range_commit((0.2, 0.6))
    assert top._range_intent_kind == "draft"
    assert top.range_values() == (0.2, 0.6)
    w.toolbar._set_mode("time")
    assert top.spin_start.isReadOnly()
    w.toolbar._set_mode("fft")
    assert top.range_values() == (0.2, 0.6)
    w._project_top_from_time_range_intent("fft", TimeRangeIntent("full", display_range=(0, 1)))
    assert top.spin_start.isReadOnly()


def test_time_view_switch_restores_its_own_rows(qtbot, qapp, loaded_csv):
    from tests.ui.test_view_switch_integration import _make_loaded_window, _set_checked

    w = _make_loaded_window(qtbot, qapp, loaded_csv)
    _set_checked(w, "speed")
    w.plot_time()
    top = w.inspector.top
    _click(top, 1)
    assert not top.spin_start.isReadOnly()
    w.view_manager.new_view()
    w.view_manager.set_active(1)
    top.set_range_enabled(False)
    qapp.processEvents()
    assert top.spin_start.isReadOnly()
    w.view_manager.set_active(0)
    qapp.processEvents()
    assert top.range_enabled() and not top.spin_start.isReadOnly()
    w.view_manager.set_active(1)
    qapp.processEvents()
    assert not top.range_enabled() and top.spin_start.isReadOnly()


# -- filter, keyboard --------------------------------------------------------

def test_filter_rows_scroll_into_view_only_for_the_user(pane, qapp):
    win, inspector = pane
    win.resize(320, 300)
    qapp.processEvents()
    panel, bar = inspector.filter_panel, inspector._scroll.verticalScrollBar()
    payload = dict(panel.capture_payload(), enabled=True)
    panel.restore_payload(payload)
    qapp.processEvents()
    assert panel._settings.isVisible() and bar.maximum() > 0 and bar.value() == 0
    panel.restore_payload(dict(payload, enabled=False))
    panel.set_enabled(True)
    qapp.processEvents()
    assert bar.value() == 0
    panel.set_enabled(False)
    qapp.processEvents()
    QTest.mouseClick(panel._enable_switch, Qt.LeftButton)
    qapp.processEvents()
    seen = _rect(inspector, inspector._scroll)
    rect = _rect(inspector, panel)
    assert bar.value() > 0
    assert (rect.bottom() < _rect(inspector, inspector.time_ctx.action_card).top()
            or rect.top() == seen.top())


def test_tab_order_follows_the_page(pane, qapp):
    win, inspector = pane
    top = inspector.top
    inspector.filter_panel.set_enabled(True)
    for mode in (*MODES, *MODES[::-1]):
        inspector.set_mode(mode)
        if not top.range_enabled():
            _click(top, 1)
        qapp.processEvents()
        # In an exclusive button group only the checked button is a Tab stop.
        stops, widget = [], top.choice_range.buttons()[1]
        first = widget
        while True:
            if (widget.isVisible() and widget.isEnabled() and widget.focusPolicy() & Qt.TabFocus
                    and widget.focusProxy() is None and inspector._scroll_body.isAncestorOf(widget)):
                stops.append(widget)
            widget = widget.nextInFocusChain()
            if widget is first:
                break
        at = [stops.index(w) for w in (top.spin_start, top.spin_end)]
        assert at == [1, 2], mode
        after, before = stops[3], stops[-1]
        y = _rect(inspector, top.range_group())
        assert _rect(inspector, after).top() >= y.bottom() - 1, (mode, after.objectName())
        if mode == "time":
            ys = [_rect(inspector, w).center().y() for w in stops]
            assert all(b >= a - 16 for a, b in zip(ys, ys[1:])), ys
        else:
            card = top.range_group().parentWidget()
            assert card.isAncestorOf(before) or before.isAncestorOf(card), (mode, before)
            assert _rect(inspector, before).bottom() <= y.top()
