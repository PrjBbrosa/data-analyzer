"""FFT averaging overlap keeps a draft separate from the committed percentage."""
import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QLabel

from mf4_analyzer.ui.inspector_sections import FFTContextual
from .test_analysis_view_comparison_regressions import prep, win
from .test_inspector_first_show_layout import shown_inspector


@pytest.fixture
def ctx(qtbot):
    widget = FFTContextual()
    qtbot.addWidget(widget)
    widget._fft_section.set_expanded(True)
    widget.combo_avg_mode.setCurrentText("线性平均")
    widget.show()
    qtbot.waitExposed(widget)
    return widget


def _type(ctx, qtbot, text):
    spin = ctx.spin_avg_overlap
    spin.setFocus()
    spin.selectAll()
    qtbot.keyClicks(spin, text)
    return spin


@pytest.mark.parametrize("text", ["99", "-1", "7.5"])
def test_invalid_overlap_survives_enter_blur_and_compute_until_escape(ctx, qtbot, text):
    changes, requests = [], []
    ctx.compute_params_changed.connect(changes.append)
    ctx.fft_requested.connect(lambda: requests.append(True))
    spin = _type(ctx, qtbot, text)
    qtbot.keyClick(spin, Qt.Key_Return)
    qtbot.keyClick(spin, Qt.Key_Tab)
    assert not spin.hasFocus()
    assert spin.cleanText() == text
    assert ctx.compute_params()["avg_overlap"] == ctx._collect_preset()["avg_overlap"] == 50
    warning = next(label for label in ctx.findChildren(QLabel)
                   if "请输入 0–95 的整数" in label.text())
    assert warning.isVisible() and warning.height() >= warning.fontMetrics().height()
    qtbot.mouseClick(ctx.btn_fft, Qt.LeftButton)
    assert spin.hasFocus() and spin.cleanText() == text
    qtbot.keyClick(spin, Qt.Key_Escape)
    assert spin.cleanText() == "50"
    assert not warning.isVisible()
    assert not changes and not requests


@pytest.mark.parametrize("commit", ["enter", "tab", "button"])
def test_valid_overlap_commits_once_and_never_publishes_prefix(ctx, qtbot, commit):
    changes, requests = [], []
    ctx.compute_params_changed.connect(changes.append)
    ctx.fft_requested.connect(lambda: requests.append(ctx.compute_params()["avg_overlap"]))
    spin = _type(ctx, qtbot, "75")
    assert not changes
    if commit == "enter":
        qtbot.keyClick(spin, Qt.Key_Return)
    elif commit == "tab":
        qtbot.keyClick(spin, Qt.Key_Tab)
    ctx.btn_fft.click()
    spin.clearFocus()
    qtbot.keyClick(_type(ctx, qtbot, "75"), Qt.Key_Return)
    assert [p["avg_overlap"] for p in changes] == [75]
    assert requests == [75]


def test_paste_invalid_overlap_blocks_direct_compute_then_correction_works(
    win, qtbot, monkeypatch, qapp,
):
    _page, manager, state, _peer = prep(win, "fft")
    win._on_analysis_view_switched("fft", manager.active, render=False)
    ctx = win.inspector.fft_ctx
    ctx.combo_avg_mode.setCurrentText("峰值保持")
    calls = []
    compute = win._fft_compute_arrays

    def record(signal, fs, params, **kwargs):
        calls.append(params["avg_overlap"])
        return compute(signal, fs, params, **kwargs)

    monkeypatch.setattr(win, "_fft_compute_arrays", record)
    spin = ctx.spin_avg_overlap
    spin.selectAll()
    if qapp.platformName() == "offscreen":
        qapp.clipboard().setText("99")
        spin.lineEdit().paste()
    else:
        spin.lineEdit().insert("99")  # don't overwrite the system clipboard
    qtbot.keyClick(spin, Qt.Key_Return, Qt.ControlModifier)
    win.do_fft()
    assert not calls and state.panes[0].result_binding is None
    assert spin.cleanText() == "99"
    _type(ctx, qtbot, "1")
    ctx.btn_fft.click()
    assert calls == [1]
    assert state.params["avg_overlap"] == 1


def test_single_frame_and_restored_view_do_not_inherit_invalid_overlap(ctx, qtbot):
    spin = _type(ctx, qtbot, "99")
    ctx.combo_avg_mode.setCurrentText("单帧")
    requests = []
    ctx.fft_requested.connect(lambda: requests.append(True))
    ctx.btn_fft.click()
    assert requests == [True]
    assert spin.cleanText() == "50"
    ctx.combo_avg_mode.setCurrentText("线性平均")
    _type(ctx, qtbot, "99")
    ctx.apply_params({"avg_mode": "峰值保持", "avg_overlap": 50})
    assert spin.cleanText() == "50"
    ctx.btn_fft.click()
    assert requests == [True, True]


def test_invalid_overlap_survives_folding_and_refocuses_under_qss(shown_inspector, qtbot):
    _window, inspector = shown_inspector
    inspector.set_mode("fft")
    ctx = inspector.fft_ctx
    ctx._fft_section.set_expanded(True)
    ctx.combo_avg_mode.setCurrentText("线性平均")
    spin = _type(ctx, qtbot, "99")
    ctx._fft_section.set_expanded(False)
    qtbot.waitUntil(lambda: not spin.isVisible())
    ctx.btn_fft.click()
    qtbot.waitUntil(spin.hasFocus)
    assert spin.cleanText() == "99"
    warning = ctx._overlap_error
    assert warning.isVisible()
    assert warning.height() >= warning.fontMetrics().height()
    assert warning.mapTo(ctx, warning.rect().topLeft()).y() > spin.mapTo(ctx, spin.rect().bottomLeft()).y()
    qtbot.keyClick(spin, Qt.Key_Escape)
    assert not warning.isVisible()
