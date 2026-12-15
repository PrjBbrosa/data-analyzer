"""Main-window startup must not reparent an already populated pane."""
from PyQt5.QtCore import QEvent, QObject

from mf4_analyzer.ui.main_window import MainWindow


def test_populated_panes_keep_their_owner_through_first_show(
    qapp, qtbot, monkeypatch,
):
    from mf4_analyzer.ui.chart_stack import ChartStack
    from mf4_analyzer.ui.file_navigator import FileNavigator
    from mf4_analyzer.ui.inspector import (
        FFTContextual, FFTTimeContextual, FrfContextual, Inspector, OrderContextual,
    )
    from mf4_analyzer.ui.toolbar import Toolbar

    changed = []

    class Watch(QObject):
        def eventFilter(self, obj, event):
            if event.type() == QEvent.ParentChange:
                changed.append(type(obj).__name__)
            return False

    watcher = Watch()

    def watch_after_build(cls):
        init = cls.__init__

        def build(widget, *args, **kwargs):
            init(widget, *args, **kwargs)
            widget.installEventFilter(watcher)

        monkeypatch.setattr(cls, "__init__", build)

    for cls in (Toolbar, FileNavigator, ChartStack, Inspector, FFTContextual,
                FFTTimeContextual, FrfContextual, OrderContextual):
        watch_after_build(cls)

    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qapp.processEvents()
    assert not changed
    panes = window.splitter
    assert [panes.widget(i) for i in range(panes.count())] == [
        window.navigator, window.chart_stack, window.inspector,
    ]
    widths = panes.sizes()
    assert all(width > 0 for width in widths)
    assert window.inspector.width() == widths[2]
    window._on_mode_changed("fft")
    qapp.processEvents()
    assert window.inspector.contextual_stack.currentWidget() is window.inspector.fft_ctx
    assert panes.sizes() == widths
