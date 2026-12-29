"""Alignment controls project state silently and preserve user input."""
import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest

from mf4_analyzer.ui.inspector import Inspector
from mf4_analyzer.ui_kit import load_stylesheet


@pytest.fixture
def inspector(qapp, qtbot):
    load_stylesheet(qapp)
    inspector = Inspector()
    qtbot.addWidget(inspector)
    inspector.resize(288, 700)
    inspector.show()
    qapp.processEvents()
    return inspector


def _rows(shift=-1.152345678912):
    return [
        dict(fid="one", label="one", shift=0., reference=True, interval=.01),
        dict(fid="two", label="two", shift=shift, reference=False, interval=.001),
        dict(fid="three", label="three" * 14, shift=0., reference=False, interval=1.e-7),
    ]


def test_project_does_not_write_back_rounded_offsets_or_interrupt_typing(inspector, qapp):
    panel = inspector.align_panel
    changes = []
    panel.shift_requested.connect(lambda fid, value: changes.append((fid, value)))
    panel.project(_rows(), active=True)
    qapp.processEvents()
    assert set(panel.editors) == {"two", "three"}
    editor = panel.editors["two"]
    assert "-1.152" in editor.text() and "-1.1523" not in editor.text()
    assert "0.000000" in panel.editors["three"].text()
    editor.setFocus()
    QTest.keyClick(editor, Qt.Key_Return)
    assert not changes
    editor.selectAll()
    QTest.keyClicks(editor, "1.0123456789")
    panel.project(_rows(), active=True, first=("one", 1.02), reason="重新选择")
    assert editor is panel.editors["two"] and "1.0123456789" in editor.text()
    QTest.keyClick(editor, Qt.Key_Return)
    assert changes == [("two", 1.0123456789)]
    panel.project(_rows(), active=False)
    assert len(changes) == 1


@pytest.mark.parametrize("invalid", ["", "nan", "inf", "abc"])
def test_invalid_input_restores_last_projection(inspector, qapp, invalid):
    panel = inspector.align_panel
    panel.project(_rows(), active=True)
    qapp.processEvents()
    changes = []
    panel.shift_requested.connect(lambda *args: changes.append(args))
    editor = panel.editors["two"]
    before = editor.text()
    editor.setFocus()
    editor.selectAll()
    QTest.keyClick(editor, Qt.Key_Backspace)
    QTest.keyClicks(editor, invalid)
    QTest.keyClick(editor, Qt.Key_Return)
    assert editor.text() == before and not changes


def test_controls_route_user_gestures_and_fit_the_time_card(inspector, qapp, qtbot):
    panel = inspector.align_panel
    panel.project(_rows(), reason="先勾选基准 one 的一条曲线")
    assert not panel.start_button.isEnabled() and panel.reason.isVisible()
    assert panel.start_button.text() == "重新对齐"
    panel.project(_rows(), readonly=True)
    assert not panel.clear_buttons["two"].isEnabled()
    panel.project(_rows())
    with qtbot.waitSignal(panel.clear_requested) as hit:
        panel.clear_buttons["two"].click()
    assert hit.args == ["two"]
    panel.project(_rows(), active=True)
    qapp.processEvents()
    assert inspector.top.range_card().isAncestorOf(panel)
    assert inspector._scroll.horizontalScrollBar().maximum() == 0
    left, right = panel.nudge_buttons["two"]
    assert right.mapTo(panel, right.rect().topRight()).x() < panel.width()
    assert panel.editors["two"].width() >= 80
    for button, steps, modifier in [(left, -1, Qt.NoModifier), (right, 10, Qt.ShiftModifier)]:
        with qtbot.waitSignal(panel.nudge_requested) as hit:
            QTest.mouseClick(button, Qt.LeftButton, modifier)
        assert hit.args == ["two", steps]
    for mode in ("fft", "fft_time", "order", "frf"):
        inspector.set_mode(mode)
        assert not panel.isVisible()
    inspector.set_mode("time")
    assert panel.isVisible()
