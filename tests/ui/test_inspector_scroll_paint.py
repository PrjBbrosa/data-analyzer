"""Offscreen geometry and paint isolation for Inspector's fixed chrome."""
import pytest
from PyQt5.QtCore import QPoint
from PyQt5.QtWidgets import QLabel, QPushButton

from mf4_analyzer.ui.main_window import MainWindow
from mf4_analyzer.ui_kit.stylesheet import load_stylesheet


@pytest.mark.parametrize('mode', ['fft_time', 'frf'])
def test_short_inspector_scroll_only_moves_form_content(qtbot, qapp, mode):
    old_sheet = qapp.styleSheet()
    try:
        load_stylesheet(qapp)
        window = MainWindow()
        qtbot.addWidget(window)
        window.resize(1160, 620)
        window.show()
        window.toolbar._set_mode('fft_time')
        window.toolbar._set_mode(mode)
        qapp.processEvents()
        inspector = window.inspector
        # The folded page fits this window; open one card so that it scrolls.
        fold = (inspector.fft_time_ctx._axis_section if mode == 'fft_time'
                else inspector.frf_ctx._display_section)
        fold.set_expanded(True)
        qapp.processEvents()
        scroll = inspector._scroll
        bar = scroll.verticalScrollBar()
        help_link, = inspector.findChildren(QPushButton, 'inspectorHelpLink')
        help_text, = inspector.findChildren(QLabel, 'inspectorHelpText')
        assert help_text.text() == '使用说明'
        assert help_link.isVisible()
        assert bar.maximum() > 0

        def rect(widget):
            return widget.rect().translated(widget.mapTo(window, QPoint()))

        fixed = [scroll.viewport(), help_link, window.statusBar]
        expected = [rect(widget) for widget in fixed]
        assert expected[0].bottom() < expected[1].top()
        assert expected[1].bottom() < expected[2].top()
        assert all(window.rect().contains(area) for area in expected)
        initial_host_y = rect(scroll.widget()).top() + bar.value()
        for value in (0, bar.maximum(), bar.maximum() // 2, 0):
            bar.setValue(value)
            qapp.processEvents()
            assert [rect(widget) for widget in fixed] == expected
            assert rect(scroll.widget()).top() == initial_host_y - value
    finally:
        qapp.setStyleSheet(old_sheet)
