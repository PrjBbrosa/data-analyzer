"""Inspector 分区页首开时的表单行几何回归。

首次显示某个分析分区（页 widget 一直躺在隐藏的 QStackedWidget 里）时，
show / QSS polish / 布局在同一趟里交错：上层分配高度的预算取自
polish 前的 sizeHint 链，比 polish 后的真实需求少十几像素；QFormLayout
在总高不足时把行压到 sizeHint 以下，而 `_fit_field` 的字段控件是
Fixed 垂直策略，坚持按自身 sizeHint 渲染，于是溢出行槽、吃掉 4px
行距（修复前 offscreen 实测 host=30 vs field=32、worst gap=1）。

Qt 的 QSS polish 不触发 updateGeometry。首个可见帧就要按实际目标
分配空间，字段外层 host 至少给足字段 sizeHint，相邻行间隙不小于
表单 verticalSpacing，后续布局不能让已经显示的控件发生位移。
"""
from contextlib import contextmanager

import pytest
from PyQt5.QtCore import QEvent, QObject, Qt
from PyQt5.QtWidgets import QFormLayout, QMainWindow

from mf4_analyzer.ui.inspector import Inspector


FRF_FIELD_ROWS = (
    "choice_estimator",
    "combo_window",
    "spin_t_win",
    "spin_overlap",
    "choice_nfft_mode",
    "spin_nfft",
)


@pytest.fixture
def shown_inspector(qtbot, qapp):
    # 复现产品启动路径：Fusion + 真实 QSS 先装到 app,再构建 Inspector。
    # 首开压缩 bug 的机制正是「首次 show 时 QSS polish 与布局交错」——
    # 无样式的裸 qapp 复现的是另一个度量环境。conftest 的
    # ``_isolate_app_style`` 会在测试后自动还原 app 样式。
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
    # 返回二元组以保住 window 的 Python 引用；只返回 inspector 会让
    # QMainWindow 被 GC，连带删除全部子控件。
    return win, inspector


def _compute_form_spacing(ctx, field_host):
    for form in ctx.findChildren(QFormLayout):
        for row in range(form.rowCount()):
            item = form.itemAt(row, QFormLayout.FieldRole)
            if item is not None and item.widget() is field_host:
                return form.verticalSpacing()
    raise AssertionError("field host not found in any QFormLayout")


def _frf_row_snapshot(ctx):
    rows = []
    for name in FRF_FIELD_ROWS:
        field = getattr(ctx, name)
        host = field.parentWidget()
        rows.append(
            {
                "name": name,
                "host_h": None if host is None else host.height(),
                "hint_h": field.sizeHint().height(),
                "field_h": field.height(),
            }
        )
    return rows


def _assert_frf_rows_keep_breathing_gaps(ctx):
    """Row spacing after the first page has been shown.

    Must not call layout()/updateGeometry(): forcing a second layout would
    hide the first-show budget bug this test exists to catch.
    """
    snapshot = _frf_row_snapshot(ctx)
    spacing = _compute_form_spacing(
        ctx, getattr(ctx, FRF_FIELD_ROWS[0]).parentWidget()
    )
    assert spacing >= 4, f"spacing {spacing}; last={snapshot}"
    prev_bottom = None
    for name in FRF_FIELD_ROWS:
        field = getattr(ctx, name)
        host = field.parentWidget()
        assert host is not None, f"{name}: missing host; last={snapshot}"
        assert host.height() >= field.sizeHint().height(), (
            f"{name}: row host {host.height()}px starves the Fixed-height "
            f"field ({field.sizeHint().height()}px) — first-show budget was "
            f"taken from the pre-polish hint chain; last={snapshot}"
        )
        top = field.mapTo(ctx, field.rect().topLeft()).y()
        if prev_bottom is not None:
            gap = top - prev_bottom
            assert gap >= spacing, (
                f"{name}: gap above is {gap}px, expected >= form "
                f"verticalSpacing {spacing}px — fields are overflowing "
                f"their starved rows into the breathing gap; last={snapshot}"
            )
        prev_bottom = top + field.height()


def _wait_until(qtbot, callback, *, timeout=1500):
    """Deadline-bounded settle wait; timeout keeps the last AssertionError."""
    qtbot.waitUntil(callback, timeout=timeout)


def test_frf_first_open_rows_keep_breathing_gaps(shown_inspector, qtbot):
    _win, inspector = shown_inspector
    inspector.frf_ctx._params_section.set_expanded(True)
    inspector.frf_ctx.combo_nfft_mode.setCurrentIndex(1)  # adds the NFFT row
    inspector.set_mode("frf")
    _wait_until(
        qtbot,
        lambda: _assert_frf_rows_keep_breathing_gaps(inspector.frf_ctx),
    )
    _assert_frf_rows_keep_breathing_gaps(inspector.frf_ctx)


def _assert_uniform_filter_editor_gaps(panel, editors):
    spacing = panel._form.verticalSpacing()
    gaps = []
    prev_bottom = None
    for editor in editors:
        host = editor.parentWidget()
        assert host.height() >= editor.sizeHint().height(), (
            f"{editor.objectName() or type(editor).__name__}: row host "
            f"{host.height()}px starves the Fixed-height field "
            f"({editor.sizeHint().height()}px)"
        )
        top = editor.mapTo(panel, editor.rect().topLeft()).y()
        if prev_bottom is not None:
            gap = top - prev_bottom
            assert gap >= spacing, (
                f"filter editor gap is {gap}px, expected >= form "
                f"verticalSpacing {spacing}px"
            )
            gaps.append(gap)
        prev_bottom = top + editor.height()
    assert gaps, "expected at least two visible filter editors"
    assert len(set(gaps)) == 1, (
        f"filter row gaps should match across kinds, got {gaps}"
    )


def test_time_filter_rows_keep_inspector_form_gaps(shown_inspector, qtbot):
    """滤波 类型/截止/阶数 must keep the same ``_configure_form`` gaps as
    横坐标 / 时间范围, not collapse into overlapping field borders."""
    _win, inspector = shown_inspector
    inspector.set_mode("time")
    panel = inspector.filter_panel
    panel.set_enabled(True)
    editors = (panel.combo_kind, panel.spin_cut, panel.combo_order)
    _wait_until(
        qtbot,
        lambda: _assert_uniform_filter_editor_gaps(panel, editors),
    )
    form = panel._form
    assert form.horizontalSpacing() == 6
    assert form.verticalSpacing() == 4
    _assert_uniform_filter_editor_gaps(panel, editors)


def test_time_filter_row_gaps_stay_uniform_for_every_kind(shown_inspector, qtbot):
    """低通/高通 hide the band editors; 带通/带阻 swap them in the same slot."""
    _win, inspector = shown_inspector
    inspector.set_mode("time")
    panel = inspector.filter_panel
    panel.set_enabled(True)
    _wait_until(
        qtbot,
        lambda: _assert_uniform_filter_editor_gaps(
            panel, (panel.combo_kind, panel.spin_cut, panel.combo_order)
        ),
    )
    for kind in ("低通", "高通", "带通", "带阻"):
        panel.set_kind(kind)
        if kind in ("带通", "带阻"):
            editors = (panel.combo_kind, panel.spin_lo, panel.combo_order)
        else:
            editors = (panel.combo_kind, panel.spin_cut, panel.combo_order)
        _wait_until(
            qtbot,
            lambda editors=editors: _assert_uniform_filter_editor_gaps(
                panel, editors
            ),
        )
        _assert_uniform_filter_editor_gaps(panel, editors)


def test_frf_reentry_stays_settled(shown_inspector, qtbot):
    """切走再切回（历史上的治愈路径）不得比首开验收更差。"""
    _win, inspector = shown_inspector
    inspector.frf_ctx._params_section.set_expanded(True)
    inspector.frf_ctx.combo_nfft_mode.setCurrentIndex(1)  # adds the NFFT row
    inspector.set_mode("frf")
    _wait_until(
        qtbot,
        lambda: _assert_frf_rows_keep_breathing_gaps(inspector.frf_ctx),
    )
    inspector.set_mode("fft")
    def _fft_page_ready():
        stack_h = inspector.contextual_stack.sizeHint().height()
        page_h = inspector.fft_ctx.sizeHint().height()
        assert stack_h == page_h, f"stack={stack_h} fft_page={page_h}"
    _wait_until(qtbot, _fft_page_ready)
    inspector.set_mode("frf")
    _wait_until(
        qtbot,
        lambda: _assert_frf_rows_keep_breathing_gaps(inspector.frf_ctx),
    )
    _assert_frf_rows_keep_breathing_gaps(inspector.frf_ctx)


def test_switching_to_shorter_page_drops_dead_white(shown_inspector, qtbot):
    """E4: contextual_stack sizeHint follows the current page, not the tallest.

    FRF is much taller than FFT. Without a current-page sizeHint override the
    stack keeps FRF's height after switching to FFT, leaving dead white under
    the short page. ``_settle_page`` (first-show polish heal) does not address
    this direction — both must coexist.
    """
    _win, inspector = shown_inspector
    stack = inspector.contextual_stack

    inspector.set_mode("frf")
    def _tall_ready():
        tall_hint = stack.sizeHint().height()
        tall_page = inspector.frf_ctx.sizeHint().height()
        assert tall_hint == tall_page, (
            f"FRF stack hint {tall_hint} != page {tall_page}"
        )
    _wait_until(qtbot, _tall_ready)
    tall_hint = stack.sizeHint().height()
    tall_page = inspector.frf_ctx.sizeHint().height()
    assert tall_hint == tall_page

    inspector.set_mode("fft")
    def _short_ready():
        short_hint = stack.sizeHint().height()
        short_page = inspector.fft_ctx.sizeHint().height()
        assert short_hint == short_page, (
            f"FFT stack hint {short_hint} != page {short_page} "
            f"(FRF was {tall_hint})"
        )
    _wait_until(qtbot, _short_ready)
    short_hint = stack.sizeHint().height()
    short_page = inspector.fft_ctx.sizeHint().height()
    assert short_hint == short_page
    assert short_hint < tall_hint, (
        f"stack hint stayed tall after leaving FRF: "
        f"fft={short_hint} frf={tall_hint}"
    )


def _inspector_geometry(inspector, **controls):
    mode = inspector.current_mode()
    action = {
        'time': inspector.time_ctx.btn_plot,
        'fft': inspector.fft_ctx.btn_fft,
        'fft_time': inspector.fft_time_ctx.btn_compute,
        'order': inspector.order_ctx.btn_ot,
        'frf': inspector.frf_ctx.btn_compute,
    }[mode]
    scroll = inspector._scroll
    bar = scroll.verticalScrollBar()
    group = inspector.top.range_group()
    result = dict(scroll=(bar.isVisible(), bar.value(), bar.maximum()),
                  owner=group.parentWidget())
    controls = {key: widget for key, widget in controls.items() if widget.isVisible()}
    for name, widget in (('action', action), ('time', group),
                         ('viewport', scroll.viewport()), ('help', inspector._help_link),
                         *controls.items()):
        pos = widget.mapTo(inspector, widget.rect().topLeft())
        result[name] = pos.x(), pos.y(), widget.width(), widget.height()
    return result


@contextmanager
def _stable_paints(inspector, qtbot, qapp, **controls):
    """Observe native Qt paint delivery without forcing a layout or grab."""
    frames = []

    class Watch(QObject):
        def eventFilter(self, obj, event):
            if event.type() == QEvent.Paint:
                frames.append(_inspector_geometry(inspector, **controls))
            return False

    watch = Watch(inspector)
    inspector._scroll_body.installEventFilter(watch)
    try:
        # Reproduce a toolbar press queuing an update before the mode change.
        inspector.window().update()
        yield
        qtbot.waitUntil(lambda: bool(frames))
        # Include queued relayouts after the first paint in the comparison.
        for _ in range(5):
            qapp.processEvents()
        stable = _inspector_geometry(inspector, **controls)
        for frame in frames:
            assert frame == stable, inspector.current_mode()
    finally:
        inspector._scroll_body.removeEventFilter(watch)


@pytest.mark.parametrize("mode", ["fft", "fft_time", "order", "frf", "time"])
def test_inspector_fold_paints_only_final_layout(shown_inspector, qtbot, qapp, mode):
    win, inspector = shown_inspector
    inspector.set_mode(mode)
    if mode == "time":
        section = inspector.top.xaxis_section()
        button, body = section.btn_collapser, section._body
        set_expanded = section.set_expanded
        controls = {}
    else:
        section = {
            "fft": inspector.fft_ctx._fft_section,
            "fft_time": inspector.fft_time_ctx._tf_section,
            "order": inspector.order_ctx._order_section,
            "frf": inspector.frf_ctx._params_section,
        }[mode]
        page = inspector.contextual_stack.currentWidget()
        button, body = section.btn_collapser, section._body
        set_expanded = section.set_expanded
        controls = dict(preset=page.preset_bar._load_btns[1],
                        axes=(page._display_section if mode == "frf"
                              else page._axis_section).parentWidget())

    def anchored_positions():
        anchors = [button] if mode == "time" else [button, controls["preset"]]
        return [w.mapTo(inspector._scroll_body, w.rect().topLeft()) for w in anchors]

    bar = inspector._scroll.verticalScrollBar()
    for height in (780, 510, 1400):
        win.resize(320, height)
        for _ in range(5):
            qapp.processEvents()
        for _ in range(2):
            expanded = not button.isChecked()
            if height == 510:
                bar.setValue(min(40, bar.maximum()) if expanded else bar.maximum())
                qapp.processEvents()
            scroll_before = bar.value()
            before = anchored_positions()
            if height == 780:
                # The pressed button can paint before toggle. Observe release.
                qtbot.mousePress(button, Qt.LeftButton)
            with _stable_paints(inspector, qtbot, qapp, header=button, body=body, **controls):
                if height == 780:
                    qtbot.mouseRelease(button, Qt.LeftButton)
                else:
                    set_expanded(expanded)
            assert body.isVisible() == expanded
            wanted = min(scroll_before, bar.maximum())
            if expanded and mode != "time":
                # Just enough to show the opened section, never past its header.
                host = inspector._scroll.widget()
                top = section.mapTo(host, section.rect().topLeft()).y()
                over = top + section.height() + 14 - inspector._scroll.viewport().height()
                wanted = min(max(wanted, over), top)
            assert bar.value() == wanted
            assert anchored_positions() == before


@pytest.mark.parametrize("mode", ["time", "fft", "fft_time", "order", "frf"])
def test_on_demand_blocks_paint_only_final_layout(shown_inspector, qtbot, qapp, mode):
    """Filter settings / 有效事实 appear without a frame of the old page height."""
    win, inspector = shown_inspector
    inspector.set_mode(mode)
    button = (inspector.filter_panel._enable_switch if mode == "time"
              else inspector.contextual_stack.currentWidget().btn_facts)
    for height in (510, 1400):
        win.resize(320, height)
        for _ in range(5):
            qapp.processEvents()
        for _ in range(2):
            with _stable_paints(inspector, qtbot, qapp):
                button.click()


@pytest.mark.parametrize("mode", ["fft", "fft_time", "order", "frf"])
@pytest.mark.parametrize("rows", [2, 80])
def test_opened_facts_are_scrolled_into_view(shown_inspector, qtbot, qapp, mode, rows):
    win, inspector = shown_inspector
    inspector.set_mode(mode)
    ctx = inspector.contextual_stack.currentWidget()
    win.resize(320, 510)
    qapp.processEvents()

    def span(widget):
        top = widget.mapTo(inspector, widget.rect().topLeft()).y()
        return top, top + widget.height()

    bar = inspector._scroll.verticalScrollBar()
    ctx._facts_card.setMinimumHeight(rows * 18)
    ctx.btn_facts.click()
    top, bottom = span(ctx._facts_card)
    first, last = span(inspector._scroll)[0], span(ctx.action_card)[0]
    if rows == 2:
        assert top >= first and bottom <= last
    else:
        assert top == first
    # Closing must not throw the page somewhere else first.
    before = bar.value()
    ctx.btn_facts.click()
    assert bar.value() <= before


def test_each_inspector_page_keeps_first_paint_geometry(shown_inspector, qtbot, qapp):
    win, inspector = shown_inspector
    win.resize(320, 510)
    qapp.processEvents()
    for mode in ('fft', 'fft_time', 'order', 'frf', 'fft', 'fft_time', 'time'):
        with _stable_paints(inspector, qtbot, qapp):
            inspector.set_mode(mode)
            if mode != 'time':
                inspector.set_analysis_target(mode, 'View 1', 0)
        if mode == 'frf':
            bar = inspector._scroll.verticalScrollBar()
            assert bar.maximum() > 0
            bar.setValue(bar.maximum())
            qapp.processEvents()


def test_fft_restore_publishes_only_the_final_source_summary(
    qtbot, qapp, loaded_csv, monkeypatch,
):
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui_kit import load_stylesheet
    from tests._helpers.import_tasks import wait_for_imports

    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    win = MainWindow()
    qtbot.addWidget(win)
    win.resize(1450, 850)
    win.show()
    qtbot.waitExposed(win)
    win._load_one(loaded_csv)
    wait_for_imports(win)
    fid = next(iter(win.files))
    win.toolbar._set_mode('fft')
    win._attach_files_to_active_context([fid])
    channels = [(fid, 'speed'), (fid, 'torque')]
    win.navigator.set_checked_channels(channels)
    win.do_fft()
    qapp.processEvents()
    win.toolbar._set_mode('fft_time')
    qapp.processEvents()
    ctx = win.inspector.fft_ctx
    published = []
    publish = ctx.set_source_summary

    def record(labels):
        published.append(len(labels))
        publish(labels)

    monkeypatch.setattr(ctx, 'set_source_summary', record)
    with _stable_paints(win.inspector, qtbot, qapp):
        win.toolbar._set_mode('fft')
        assert published == [2]
    # Deferred mode entry can re-read live checks but must see the same two.
    assert set(published) == {2}
    assert ctx.combo_sig.isHidden()
    manager = win.analysis_managers['fft']
    for count in (1, 0, 2):
        published.clear()
        manager.get(manager.active).panes[0].sources = channels[:count]
        with _stable_paints(win.inspector, qtbot, qapp):
            win._apply_active_analysis_context('fft')
        assert published == [count]
        assert ctx.combo_sig.isHidden() == bool(count)
