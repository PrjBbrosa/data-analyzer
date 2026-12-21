"""Exercise real single- and dual-pane title geometry and chart-option readback."""
import pytest

from mf4_analyzer.ui._axis_handle import PgAxisHandle
from mf4_analyzer.ui.chart_stack import ChartStack


_LONG_TITLE = "入口 A · " + "功率谱 Station 123 " * 12 + "· 通道 42"


def _page(qtbot, qapp, section, *, split=False):
    stack = ChartStack()
    qtbot.addWidget(stack)
    stack.resize(1200 if split else 610, 550)
    stack.show()
    stack.set_mode(section)
    stack.ensure_analysis_page_ready(section)
    page = stack.page_for_mode[section]
    if split:
        page.enter_split()
    _settle(qapp, stack)
    return stack, page


def _settle(qapp, stack):
    qapp.processEvents()
    stack.grab()
    qapp.processEvents()


def _plot(canvas, role):
    return canvas._split_bottom_plot() if role == 'preview' else canvas._split_top_plot()


@pytest.mark.parametrize('section,role', [('fft', 'spectrum'), ('fft', 'preview'),
                                          ('fft_time', 'heatmap'), ('order', 'heatmap')])
def test_title_uses_plot_width_and_keeps_original(qtbot, qapp, section, role):
    stack, page = _page(qtbot, qapp, section)
    canvas = page.pane_canvas(0)
    plot = _plot(canvas, role)
    handle = PgAxisHandle(plot, owner_canvas=canvas)
    page.sync_heatmap_layouts()
    baseline = plot.vb.sceneBoundingRect()
    baseline_gutters = canvas.width() - baseline.width()
    if section == 'fft':
        canvas.apply_user_appearance({'title': _LONG_TITLE}, role=role)
    else:
        canvas.apply_user_appearance({'title': _LONG_TITLE})
    for width in (610, 920, 460, 610):
        stack.resize(width, 550)
        _settle(qapp, stack)
        label = plot.titleLabel
        view = plot.vb.sceneBoundingRect()
        assert view.right() <= canvas._glw.viewport().width()
        assert label.isVisible() and label.text == handle.get_title() == _LONG_TITLE
        shown = label.item.toPlainText()
        assert shown.startswith("入口 A") and shown.endswith("通道 42")
        assert "…" in shown
        title = label.item.sceneBoundingRect()
        assert title.center().x() == pytest.approx(view.center().x(), abs=1)
        assert title.width() <= view.width()
        assert title.bottom() <= view.top()
        assert label.toolTip() == _LONG_TITLE

    handle.set_title("短标题")
    _settle(qapp, stack)
    assert plot.titleLabel.item.toPlainText() == "短标题"
    assert plot.titleLabel.toolTip() == ""
    # The page's own toolbar minimum may clamp a top-level resize.
    gutters = canvas.width() - plot.vb.sceneBoundingRect().width()
    assert gutters == pytest.approx(baseline_gutters, abs=1)
    handle.set_title("")
    _settle(qapp, stack)
    assert handle.get_title() == ""
    assert not plot.titleLabel.isVisible()
    assert plot.vb.sceneBoundingRect().top() == pytest.approx(baseline.top(), abs=1)


@pytest.mark.parametrize('section,role', [('fft', 'spectrum'), ('fft', 'preview'),
                                          ('fft_time', 'heatmap')])
def test_split_titles_align_without_copying_text(qtbot, qapp, section, role):
    stack, page = _page(qtbot, qapp, section, split=True)
    first, second = page.pane_canvas(0), page.pane_canvas(1)
    a, b = _plot(first, role), _plot(second, role)
    left = PgAxisHandle(a, owner_canvas=first)
    right = PgAxisHandle(b, owner_canvas=second)
    top = a.vb.geometry().top()
    right.set_title(_LONG_TITLE)
    _settle(qapp, stack)
    assert a.vb.geometry().top() > top + 10
    for _ in range(2):
        page.sync_heatmap_layouts()
        assert right.get_title() == _LONG_TITLE
        assert left.get_title() == "" and not a.titleLabel.isVisible()
        assert a.vb.sceneBoundingRect().top() == pytest.approx(b.vb.sceneBoundingRect().top(), abs=1)
        assert a.vb.sceneBoundingRect().height() == pytest.approx(b.vb.sceneBoundingRect().height(), abs=1)
    if role == "preview":
        second._set_bottom_collapsed(True)
        _settle(qapp, stack)
        assert a.vb.geometry().top() == pytest.approx(top, abs=1)
        second._set_bottom_collapsed(False)
        _settle(qapp, stack)
        assert a.vb.geometry().top() == pytest.approx(b.vb.geometry().top(), abs=1)
        assert right.get_title() == _LONG_TITLE
    page.exit_split()
    _settle(qapp, stack)
    assert a.vb.geometry().top() == pytest.approx(top, abs=1)


@pytest.mark.parametrize('section,role', [('fft', 'spectrum'), ('fft_time', 'heatmap')])
def test_chart_options_keep_full_and_explicitly_cleared_titles(
        qtbot, qapp, monkeypatch, section, role):
    from PyQt5.QtWidgets import QDialog

    from mf4_analyzer.ui.dialogs.chart_options import ChartOptionsDialog
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    win.toolbar._set_mode(section)
    canvas = win._analysis_page(section).pane_canvas(0)
    pane = win._analysis_state_for_dispatch(section).panes[0]

    def apply_title(previous, value):
        def accept(dialog):
            assert dialog.edit_title.text() == previous
            dialog.edit_title.setText(value)
            dialog.apply_changes()
            dialog.accept()
            return QDialog.Accepted

        monkeypatch.setattr(ChartOptionsDialog, "exec_", accept)
        assert canvas.open_chart_options_dialog(win)
        qapp.processEvents()
        return pane.chart_appearances.get(role, {})

    assert "title" not in apply_title("", "")
    original = _LONG_TITLE + " <motor> & Torque"
    assert apply_title("", original)["title"] == original
    assert apply_title(original, original)["title"] == original
    win._analysis_page(section).sync_heatmap_layouts()
    assert apply_title(original, "")["title"] == ""
    assert apply_title("", "")["title"] == ""


def test_title_before_show_and_repeated_edits_preserve_font_and_layout(qtbot, qapp):
    from PyQt5.QtGui import QTextCursor
    from PyQt5.QtTest import QSignalSpy

    from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas

    canvas = PgLineCanvas()
    qtbot.addWidget(canvas)
    plot = canvas._plot_amp
    plot.setTitle(_LONG_TITLE, size='22pt')
    canvas.resize(610, 550)
    canvas.show()
    _settle(qapp, canvas)
    label = plot.titleLabel
    assert QTextCursor(label.item.document()).charFormat().font().pointSizeF() == 22
    assert label.item.sceneBoundingRect().bottom() <= plot.vb.sceneBoundingRect().top()
    changes = QSignalSpy(canvas.layout_geometry_changed)
    for text in ('轴 A', '轴 B', _LONG_TITLE, _LONG_TITLE.replace('42', '43')):
        plot.setTitle(text)
        _settle(qapp, canvas)
        assert label.text == text
        assert label.item.toPlainText().endswith(text[-2:])
        assert label.item.sceneBoundingRect().width() <= plot.vb.sceneBoundingRect().width()
    assert len(changes) == 0


def test_elided_title_and_explicit_clear_survive_project_reopen(
        qtbot, qapp, tmp_path, loaded_csv):
    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers.import_tasks import wait_for_imports

    win = MainWindow()
    qtbot.addWidget(win)
    win._load_one(loaded_csv)
    wait_for_imports(win)
    win.toolbar._set_mode("fft")
    win._attach_files_to_active_context(list(win.files))
    win.navigator.set_checked_channels([(next(iter(win.files)), "speed")])
    win.do_fft()
    state = win._analysis_state_for_dispatch("fft")
    state.panes[0].chart_appearances = {
        "spectrum": {"title": _LONG_TITLE},
        "preview": {"title": ""},
    }
    win._render_analysis_view_from_cache("fft", state)
    canvas = win._analysis_page("fft").pane_canvas(0)
    assert canvas._plot_amp.titleLabel.text == _LONG_TITLE
    proj = tmp_path / "titles.tlproj"
    assert win.save_project(proj)
    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(proj)
    wait_for_imports(restored)
    qapp.processEvents()
    restored.toolbar._set_mode("fft")
    reopened = restored._analysis_state_for_dispatch("fft")
    assert reopened.panes[0].chart_appearances["preview"]["title"] == ""
    assert reopened.panes[0].chart_appearances["spectrum"]["title"] == _LONG_TITLE
    restored.do_fft()
    actual = restored._analysis_page("fft").pane_canvas(0)
    assert actual._plot_amp.titleLabel.text == _LONG_TITLE
    assert not actual._plot_time.titleLabel.isVisible()
