from PyQt5.QtGui import QFontMetrics
from PyQt5.QtWidgets import QSizePolicy

from mf4_analyzer.ui.compute_progress import ComputeProgressWidget
from mf4_analyzer.ui.main_window import MainWindow
from mf4_analyzer.ui.main_window import window as window_mod


def test_progress_widget_is_hidden_when_idle(qapp, qtbot):
    widget = ComputeProgressWidget()
    qtbot.addWidget(widget)

    assert not widget.isVisible()
    assert widget.objectName() == "computeProgressWidget"
    assert widget.label.objectName() == "computeProgressLabel"
    assert widget.bar.objectName() == "computeProgressBar"


def test_begin_indeterminate_shows_busy_bar(qapp, qtbot):
    widget = ComputeProgressWidget()
    qtbot.addWidget(widget)

    widget.begin("时间域绘制中")

    assert widget.isVisible()
    assert widget.label.text() == "时间域绘制中"
    assert widget.bar.minimum() == 0
    assert widget.bar.maximum() == 0


def test_update_determinate_sets_value_and_total(qapp, qtbot):
    widget = ComputeProgressWidget()
    qtbot.addWidget(widget)

    widget.begin("FFT-时间", total=100)
    widget.set_progress(25, 100)

    assert widget.isVisible()
    assert widget.bar.minimum() == 0
    assert widget.bar.maximum() == 100
    assert widget.bar.value() == 25
    assert widget.label.text() == "FFT-时间 · 25%"


def test_cancel_action_uses_its_own_width_and_stays_off_the_bar(qapp, qtbot):
    """The import cancel control is measured, keyboard-reachable, and absent for plots."""
    from PyQt5.QtCore import Qt

    widget = ComputeProgressWidget()
    qtbot.addWidget(widget)
    widget.show()
    qtbot.waitExposed(widget)

    idle = widget.sizeHint().width()
    widget.begin("加载 1/1 · 读取数据", total=0)
    assert not widget._cancel_shown
    assert widget.cancel_button.isHidden()
    assert widget.sizeHint().width() == idle or widget.sizeHint().width() >= idle

    widget.show_cancel_action("取消导入", enabled=True)
    qapp.processEvents()
    assert widget._cancel_shown
    assert widget.cancel_button.accessibleName() == "取消导入"
    assert widget.cancel_button.focusPolicy() != Qt.NoFocus
    assert widget.sizeHint().width() >= idle + widget.cancel_button.sizeHint().width()
    label_rect = widget.label.geometry()
    bar_rect = widget.bar.geometry()
    button_rect = widget.cancel_button.geometry()
    assert label_rect.right() <= bar_rect.left()
    assert bar_rect.right() <= button_rect.left()
    assert button_rect.right() <= widget.width()
    assert button_rect.width() >= widget.cancel_button.sizeHint().width() - 2

    widget.show_cancel_action("正在取消…", enabled=False)
    assert not widget.cancel_button.isEnabled()
    widget.clear_cancel_action()
    assert not widget._cancel_shown
    assert widget.cancel_button.isHidden()
    widget.finish()
    assert not widget.isVisible()


def test_active_import_progress_blocks_nested_compute_slot(qapp, qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    token = object()
    window._import_progress_token = token
    window._begin_compute_progress(
        "加载文件", total=0, token=token, process_events=False,
    )
    window._compute_progress.show_cancel_action("取消导入", enabled=True)

    nested = window._begin_compute_progress("时间域绘制中")
    window._update_compute_progress(
        10, 1000, label="时间域绘制中", token=nested,
    )
    window._finish_compute_progress(token=nested)

    assert "加载文件" in window._compute_progress._full_label
    assert window._compute_progress._cancel_shown
    assert window._active_compute_progress_token is token

    window._import_progress_token = None
    window._finish_compute_progress(token=token)
    ordinary = window._begin_compute_progress("FFT 计算中", process_events=False)
    assert window._compute_progress._full_label == "FFT 计算中"
    assert not window._compute_progress._cancel_shown
    window._finish_compute_progress(token=ordinary)


def test_finish_hides_widget(qapp, qtbot):
    widget = ComputeProgressWidget()
    qtbot.addWidget(widget)

    widget.begin("阶次", total=10)
    widget.finish()

    assert not widget.isVisible()


def test_set_progress_clamps_value(qapp, qtbot):
    widget = ComputeProgressWidget()
    qtbot.addWidget(widget)

    widget.begin("FFT-时间", total=100)
    widget.set_progress(-5, 100)
    assert widget.bar.value() == 0

    widget.set_progress(120, 100)
    assert widget.bar.value() == 100


def test_long_load_label_does_not_overlap_or_clip_bar(qapp, qtbot):
    """Load-phase copy is longer than FFT labels; keep label/bar disjoint."""
    widget = ComputeProgressWidget()
    qtbot.addWidget(widget)
    widget.resize(320, 28)
    widget.show()
    qtbot.waitExposed(widget)
    qapp.processEvents()

    widget.begin("加载文件 0/1", total=1000)
    widget.set_progress(
        150,
        1000,
        label="加载 1/1 · 读取 CAN 帧",
    )
    qapp.processEvents()

    assert widget.maximumWidth() >= 480
    assert widget.bar.width() == widget._BAR_WIDTH
    assert "读取 CAN 帧" in widget.label.toolTip()
    assert widget.label.text().endswith("%") or widget.label.text().endswith("…")

    label_rect = widget.label.geometry()
    bar_rect = widget.bar.geometry()
    assert label_rect.right() < bar_rect.left(), (
        f"label {label_rect.getRect()} overlaps bar {bar_rect.getRect()}"
    )
    assert bar_rect.right() <= widget.width() - widget._H_MARGIN, (
        f"bar {bar_rect.getRect()} clipped by widget width {widget.width()}"
    )
    # Even when the outer widget is forced narrower than the ideal hint, the
    # fixed bar must remain fully painted (not squeezed).
    widget.resize(280, 28)
    qapp.processEvents()
    assert widget.bar.width() == widget._BAR_WIDTH
    assert widget.label.geometry().right() < widget.bar.geometry().left()


def test_status_bar_single_file_can_label_is_fully_visible_under_qss(qapp, qtbot):
    """Single-file CAN copy is short; truncation is a layout bug, not overflow.

    QSS font-weight 600 plus the progress-bar border used to make
    ``加载 1/1 · 读取 CAN 帧 · 32%`` elide to ``3…`` with empty space
    before the bar. The status-bar host must show the full string.
    """
    from mf4_analyzer.ui_kit import load_stylesheet

    old_sheet = qapp.styleSheet()
    try:
        qapp.setStyle("Fusion")
        load_stylesheet(qapp)
        window = MainWindow()
        qtbot.addWidget(window)
        window.resize(1450, 850)
        window.show()
        qtbot.waitExposed(window)
        qapp.processEvents()

        token = window._begin_compute_progress("加载 1/1 · 读取 CAN 帧", total=1000)
        window._update_compute_progress(320, 1000, token=token, flush_events=True)
        qapp.processEvents()

        widget = window._compute_progress
        expected = "加载 1/1 · 读取 CAN 帧 · 32%"
        assert widget._full_label == expected
        assert widget.label.text() == expected
        assert "…" not in widget.label.text()

        metrics = QFontMetrics(widget.label.font())
        ink_right = (
            widget.label.geometry().left()
            + metrics.horizontalAdvance(widget.label.text())
        )
        assert ink_right <= widget.bar.geometry().left(), (
            f"label ink ends at {ink_right}, bar starts at "
            f"{widget.bar.geometry().left()} (painted={widget.label.text()!r})"
        )

        window._update_compute_progress(1000, 1000, token=token, flush_events=True)
        qapp.processEvents()
        assert widget.label.text() == "加载 1/1 · 读取 CAN 帧 · 100%"

        # Horizontal clip stays; the mask must not be a tight contents-rect
        # box that shaves '%' descent (the 1px-bottom clip in the status pill).
        cr = widget.label.contentsRect()
        mask_rect = widget.label.mask().boundingRect()
        assert mask_rect.left() >= cr.left()
        assert mask_rect.right() <= cr.right()
        assert mask_rect.top() <= cr.top()
        assert mask_rect.bottom() >= cr.bottom()
        assert widget.label.height() >= metrics.height()
    finally:
        qapp.setStyleSheet(old_sheet)


def test_import_cancel_stays_inside_the_status_bar_when_the_window_is_narrow(qapp, qtbot):
    from mf4_analyzer.ui_kit import load_stylesheet

    old_sheet = qapp.styleSheet()
    try:
        qapp.setStyle("Fusion")
        load_stylesheet(qapp)
        window = MainWindow()
        qtbot.addWidget(window)
        window.resize(640, 480)
        window.show()
        qtbot.waitExposed(window)
        token = object()
        window._import_progress_token = token
        window._begin_compute_progress(
            "加载文件", total=0, token=token, process_events=False,
        )
        window._compute_progress.show_cancel_action("取消导入", enabled=True)
        window._update_compute_progress(
            0, 0, label="slow.csv · 1/1 · 读取数据", token=token,
        )
        window._commit_compute_progress_layout()
        qapp.processEvents()

        widget = window._compute_progress
        button = widget.cancel_button
        assert widget._cancel_shown and button.isVisible()
        # QSS paints a 1px border outside the 160px groove, so the laid-out
        # bar is _BAR_WIDTH + _BAR_FRAME. A squeezed bar is still a failure.
        assert widget._BAR_WIDTH <= widget.bar.width() <= widget._BAR_WIDTH + widget._BAR_FRAME
        assert widget.bar.geometry().right() <= button.geometry().left()
        assert button.geometry().right() <= widget.rect().right()
        assert button.geometry().bottom() <= widget.rect().bottom()
        assert button.width() + 1 >= button.fontMetrics().horizontalAdvance("取消导入")
    finally:
        window._import_progress_token = None
        qapp.setStyleSheet(old_sheet)


def _assert_sync_progress_phase_fully_visible(widget, expected):
    """Assert one busy-phase frame without pumping layout or resizing."""
    painted = widget.label.text()
    hint_w = widget.sizeHint().width()
    widget_w = widget.width()
    contents_w = widget.label.contentsRect().width()
    assert widget._full_label == expected, (
        f"full={widget._full_label!r} expected={expected!r} "
        f"sizeHint={hint_w} width={widget_w} contents={contents_w}"
    )
    assert "…" not in painted, (
        f"visible text is elided: painted={painted!r} full={expected!r} "
        f"sizeHint={hint_w} width={widget_w} contents={contents_w}"
    )
    assert painted == expected, (
        f"painted={painted!r} full={expected!r} "
        f"sizeHint={hint_w} width={widget_w} contents={contents_w}"
    )
    metrics = QFontMetrics(widget.label.font())
    ink_right = widget.label.geometry().left() + metrics.horizontalAdvance(painted)
    assert ink_right <= widget.bar.geometry().left(), (
        f"label ink ends at {ink_right}, bar starts at "
        f"{widget.bar.geometry().left()} (painted={painted!r} "
        f"sizeHint={hint_w} width={widget_w} contents={contents_w})"
    )


def test_sync_plot_phase_updates_keep_full_label_without_event_pump(qapp, qtbot):
    """Plot-phase updates only repaint; the new sizeHint must still be visible.

    Production ``plot_time`` begins the bar, then advances 「绘图 · 准备 /
    构建 / 应用」 with ``process_events=True`` (repaint only). Eliding against
    the *previous* slot after ``updateGeometry()`` is the failure: a wide
    window still shows 「绘图 · 构…」. Do not pump, activate layout, or pin
    width from sizeHint between these updates — that washes the bug green.
    The CAN-label test above is the *post-layout* contract (``flush_events``).
    """
    from mf4_analyzer.ui_kit import load_stylesheet

    old_sheet = qapp.styleSheet()
    try:
        qapp.setStyle("Fusion")
        load_stylesheet(qapp)
        window = MainWindow()
        qtbot.addWidget(window)
        window.resize(1450, 850)
        window.show()
        qtbot.waitExposed(window)
        qapp.processEvents()

        token = window._begin_compute_progress("绘图", total=1000)
        widget = window._compute_progress
        phases = (
            "绘图 · 准备",
            "绘图 · 构建",
            "绘图 · 应用",
        )
        for phase in phases:
            window._update_compute_progress(
                570,
                1000,
                label=phase,
                token=token,
                process_events=True,
            )
            _assert_sync_progress_phase_fully_visible(
                widget, f"{phase} · 57%",
            )
    finally:
        qapp.setStyleSheet(old_sheet)


def test_percent_ink_stays_clear_of_bar_without_resize(qapp, qtbot):
    """Regression: full label text must not overflow onto the bar when width is pinned.

    Previously ``_apply_label_text`` wrote the un-elided string and waited for
    ``resizeEvent`` to trim it.  If the status bar kept the same width,
    resize never fired and QLabel painted '%' into the progress chunk.
    """
    from PyQt5.QtWidgets import QHBoxLayout, QWidget

    host = QWidget()
    host_layout = QHBoxLayout(host)
    host_layout.setContentsMargins(0, 0, 0, 0)
    host_layout.setSpacing(0)

    widget = ComputeProgressWidget()
    narrow = widget._chrome_width() + widget._MIN_LABEL_WIDTH
    host.setFixedWidth(narrow)
    host_layout.addWidget(widget)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    qapp.processEvents()

    widget.begin("加载 1/1 · 解码信号", total=1000)
    # Same outer width as begin() — the bug path is "text changes, size does not".
    widget.set_progress(790, 1000, label="加载 1/1 · 解码信号")
    qapp.processEvents()

    assert widget.width() == narrow
    assert widget.layout().spacing() >= 12
    assert widget.sizePolicy().horizontalPolicy() == QSizePolicy.Preferred

    metrics = QFontMetrics(widget.label.font())
    painted = widget.label.text()
    ink_right = widget.label.geometry().left() + metrics.horizontalAdvance(painted)
    assert ink_right <= widget.bar.geometry().left(), (
        f"label ink ends at {ink_right}, bar starts at {widget.bar.geometry().left()} "
        f"(painted={painted!r}, full={widget._full_label!r})"
    )
    assert metrics.horizontalAdvance(painted) <= widget.label.width()
    # Full copy stays on the tooltip even when the visible label is elided.
    assert widget.label.toolTip() == "加载 1/1 · 解码信号 · 79%"


def test_main_window_compute_progress_token_guards_stale_updates(qapp, qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    qapp.processEvents()

    active = window._begin_compute_progress("FFT-时间", total=100)

    window._update_compute_progress(50, 100, token=object())
    assert window._compute_progress.bar.value() == 0

    window._update_compute_progress(60, 100, token=active)
    assert window._compute_progress.bar.value() == 60

    window._finish_compute_progress(token=object())
    assert window._compute_progress.isVisible()

    window._finish_compute_progress(token=active)
    assert not window._compute_progress.isVisible()

    window._update_compute_progress(80, 100)
    assert not window._compute_progress.isVisible()


def test_begin_compute_progress_can_skip_process_events(qapp, qtbot, monkeypatch):
    window = MainWindow()
    qtbot.addWidget(window)
    calls = []

    monkeypatch.setattr(
        window_mod.QApplication,
        "processEvents",
        lambda *args, **kwargs: calls.append("process"),
    )

    token = window._begin_compute_progress(
        "FFT-时间 1/1",
        total=1000,
        process_events=False,
    )

    assert calls == []
    assert window._active_compute_progress_token is token

    window._finish_compute_progress(token=token)
    window._begin_compute_progress("时间域绘制中")

    assert calls == ["process"]


def test_restore_progress_token_blocks_nested_process_events(
    qapp, qtbot, monkeypatch
):
    """Project restore owns the status bar; nested begins must not drain Qt."""
    window = MainWindow()
    qtbot.addWidget(window)
    calls = []

    monkeypatch.setattr(
        window_mod.QApplication,
        "processEvents",
        lambda *args, **kwargs: calls.append("process"),
    )

    token = window._begin_compute_progress(
        "正在恢复分析 0/2",
        total=2,
        process_events=False,
    )
    window._analysis_jobs.set_progress_token("restore", token)

    nested = window._begin_compute_progress("时间域绘制中")
    assert nested is token
    assert calls == []

    window._update_compute_progress(1, 2, token=token, process_events=True)
    assert calls == []

    window._finish_compute_progress(token=token)
    assert window._active_compute_progress_token is token

    window._analysis_jobs.clear_progress_token("restore")
    window._finish_compute_progress(token=token)
    assert window._active_compute_progress_token is None


def test_analysis_restore_pump_survives_closed_window(qapp, qtbot, monkeypatch):
    """A pending restore timer must not paint a deleted status-bar bar."""
    window = MainWindow()
    qtbot.addWidget(window)
    monkeypatch.setattr(
        type(window),
        "_recompute_restored_analysis_view",
        lambda self, section, view_id: None,
    )
    window._analysis_restore_pending = {("fft", "view-1")}
    window._dispatch_pending_analysis_restore()
    assert window._analysis_jobs.progress_token("restore") is not None

    window.close()
    window.deleteLater()
    qapp.processEvents()
    qapp.processEvents()


def test_progress_label_keeps_all_ink_at_requested_width(qapp, qtbot):
    """Compare actual ink with an unconstrained rendering, including the last %."""
    from PyQt5.QtWidgets import QMainWindow, QStatusBar
    from mf4_analyzer.ui_kit import load_stylesheet

    old_sheet = qapp.styleSheet()
    try:
        load_stylesheet(qapp)
        host = QMainWindow()
        qtbot.addWidget(host)
        status = QStatusBar(host)
        status.setObjectName("surfaceStatusBar")
        host.setStatusBar(status)
        widget = ComputeProgressWidget(status)
        status.addPermanentWidget(widget)
        host.resize(1000, 160)
        host.show()
        widget.begin("加载 1/1 · 快速解析", 100)
        qapp.processEvents()

        def ink_count():
            # Grab the parent so the child widget's mask participates in paint.
            image = widget.grab(widget.label.geometry()).toImage()
            return sum(
                1
                for y in range(image.height())
                for x in range(image.width())
                if (color := image.pixelColor(x, y)).alpha() > 128
                and max(color.red(), color.green(), color.blue()) < 180
            )

        for phase in ("快速解析", "读取 CAN 帧", "解码信号"):
            for percent in (0, 25, 99, 100):
                widget.set_progress(percent, 100, label=f"加载 1/1 · {phase}")
                width = widget.sizeHint().width()
                widget.setFixedWidth(width)
                qapp.processEvents()
                assert widget.label.text() == f"加载 1/1 · {phase} · {percent}%"
                constrained = ink_count()
                widget.setFixedWidth(width + 24)
                qapp.processEvents()
                reference = ink_count()
                assert reference > 0
                assert constrained == reference, (
                    phase, percent, constrained, reference
                )
    finally:
        qapp.setStyleSheet(old_sheet)

def _import_frame(kind="stage", *, name="长文件名" * 32 + ".blf", folder="/data", fraction=.64):
    from mf4_analyzer.ui_kit.import_progress_dialog import build_import_progress_snapshot

    return build_import_progress_snapshot(
        kind=kind, title="导入文件", file_name=name, full_path=f"{folder}/{name}",
        index=3, total=8, phase="读取 CAN 帧", elapsed_s=3.25, stage_fraction=fraction,
        message="请确认文件", loaded=2,
    )


def test_import_display_skips_repeated_layout_and_reserves_percent_width(qtbot, qapp):
    from unittest.mock import patch
    from mf4_analyzer.ui_kit import load_stylesheet

    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(1100, 720)
    window.show()
    qtbot.waitExposed(window)
    token = window._import_progress_token = object()
    window._begin_compute_progress("加载文件", token=token, process_events=False)
    bar = window._compute_progress
    frame = _import_frame()
    try:
        window._apply_import_snapshot(frame, token)
        qapp.processEvents()
        assert bar.label.text() == "导入 3/8 · 读取 CAN 帧 · 64%"
        assert bar.label.toolTip() == frame.full_path
        assert bar._preview.popup is None
        rect = bar.bar.geometry()
        with patch.object(window, "_commit_compute_progress_layout",
                          wraps=window._commit_compute_progress_layout) as commit, \
                patch.object(bar, "_apply_label_text", wraps=bar._apply_label_text) as apply_label, \
                patch.object(bar, "show_cancel_action", wraps=bar.show_cancel_action) as cancel:
            for _ in range(100):
                window._apply_import_snapshot(frame, token)
            assert commit.call_count == apply_label.call_count == cancel.call_count == 0
            for value in (0, 1, 25, 99, 100):
                window._apply_import_snapshot(_import_frame(fraction=value / 100), token)
                qapp.processEvents()
                assert bar.label.text().endswith(f" · {value}%")
                assert bar.bar.value() == value * 10 and bar.bar.geometry() == rect
            assert commit.call_count == cancel.call_count == 0
            assert bar._preview.popup is None
        window._apply_import_snapshot(_import_frame("reading"), token)
        assert bar.bar.maximum() == 0
        assert bar.label.text() == "导入 3/8 · 读取 CAN 帧"
        window._apply_import_snapshot(_import_frame("waiting_user"), token)
        assert "等待" in bar.label.text() and "%" not in bar.label.text()
        window._apply_import_snapshot(_import_frame("cancelling"), token)
        assert "正在取消" in bar.label.text() and "%" not in bar.label.text()
        assert not bar.cancel_button.isEnabled()
    finally:
        window._release_import_progress(token)


def test_import_preview_tracks_copy_target_and_clears_on_task_change(qtbot, qapp, monkeypatch):
    from PyQt5.QtCore import Qt
    from PyQt5.QtTest import QSignalSpy
    from mf4_analyzer.ui_kit import load_stylesheet

    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(1100, 720)
    window.show()
    qtbot.waitExposed(window)
    bar = window._compute_progress
    cancelled = QSignalSpy(bar.cancel_requested)
    copied = []
    clipboard = qapp.clipboard()
    monkeypatch.setattr(clipboard, "setText", copied.append)
    token = window._import_progress_token = object()
    window._begin_compute_progress("加载文件", token=token, process_events=False)
    first = _import_frame()
    second = _import_frame(folder="/another")
    window._apply_import_snapshot(first, token)
    qapp.processEvents()
    qtbot.mouseClick(bar.label, Qt.LeftButton)
    popup = bar._preview.popup
    assert popup.isVisible()
    copy = popup.copy_button
    window._apply_import_snapshot(second, token)
    window._apply_import_snapshot(first, object())
    assert bar.label.toolTip() == second.full_path
    qtbot.mouseClick(copy, Qt.LeftButton)
    assert copied == [second.full_path]
    qtbot.keyClick(copy, Qt.Key_Escape)
    assert not popup.isVisible() and not cancelled
    qtbot.mouseClick(bar.bar, Qt.LeftButton)
    assert popup.isVisible()
    window._apply_import_snapshot(_import_frame("success"), token)
    assert not popup.isVisible() and bar.cancel_button.isHidden()
    window._release_import_progress(token)
    other = window._begin_compute_progress("时间域绘制中", process_events=False)
    window._apply_import_snapshot(first, token)
    qtbot.mouseClick(bar.label, Qt.LeftButton)
    assert not popup.isVisible() and not cancelled
    assert bar.label.text() == "时间域绘制中"
    window._finish_compute_progress(token=other)
