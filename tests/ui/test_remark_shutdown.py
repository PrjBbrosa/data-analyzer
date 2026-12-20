"""Run a real Qt shutdown while Python still holds the canvas wrappers."""

import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from weakref import ref

import numpy as np
import pytest
from PyQt5 import sip
from PyQt5.QtCore import QEvent, QPointF, QSettings, QTimer, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtWidgets import QApplication, QWidget


def _pending_click(canvas, vb, x, y):
    hover = canvas._curve_hover
    viewport = canvas._glw.viewport()
    p = canvas._glw.mapFromScene(vb.mapViewToScene(QPointF(x, y)))

    def send(kind, button, buttons):
        event = QMouseEvent(kind, QPointF(p), QPointF(viewport.mapToGlobal(p)),
                            button, buttons, Qt.NoModifier)
        QApplication.sendEvent(viewport, event)

    send(QEvent.MouseMove, Qt.NoButton, Qt.NoButton)
    hover.timer.stop()
    hover.refresh()
    canvas.grab()
    run = ref(hover._layout.runs[0][3])
    send(QEvent.MouseButtonPress, Qt.LeftButton, Qt.LeftButton)
    send(QEvent.MouseButtonRelease, Qt.LeftButton, Qt.NoButton)
    assert hover._pending and hover.timer.isActive()
    return run


def _exercise(exit_kind, settings_dir):
    from mf4_analyzer.ui.pg_canvas.canvas import TimeDomainCanvasPG
    from mf4_analyzer.ui.pg_canvas.frf_canvas import PgFrfCanvas
    from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas

    for fmt in (QSettings.IniFormat, QSettings.NativeFormat):
        QSettings.setPath(fmt, QSettings.UserScope, settings_dir)

    class Host(QWidget):
        veto = True

        def closeEvent(self, event):
            if self.veto:
                event.ignore()
            else:
                super().closeEvent(event)

    app = QApplication([])
    window = Host()
    app.aboutToQuit.connect(window.deleteLater)
    window.resize(830, 600)
    time, fft, frf = TimeDomainCanvasPG(window), PgLineCanvas(window), PgFrfCanvas(window)
    canvases = time, fft, frf
    for canvas in canvases:
        canvas.resize(window.size())
    window.show()
    app.processEvents()
    x = np.linspace(0., 10., 101)
    y = np.sin(x)
    time.plot_channels([("speed", True, x, y, "#138663", "rpm", "a")], mode="subplot")
    vb = time.axes_list[0].view_box
    key, _, _ = next(iter(time._channel_lines.composite_items()))
    time._annotations.add_resolved_remark(vb, key, x[20], y[20], "#138663", "rpm")
    entry = dict(label="speed", fid="a", channel="speed", color="#138663",
                 freq=x, amp=y, time=x, signal=y)
    fft.plot_spectra([entry], xlim=(0., 10.), amp_label="Amplitude", title="FFT")
    fft.set_remark_enabled(True)
    fft.add_remark_at("amp", x[20], y[20])
    fft.set_remark_enabled(False)
    frf.set_result(
        SimpleNamespace(frequencies=x, transfer=y + 1j, coherence=y**2),
        {"frequency_scale": "linear", "magnitude_scale": "linear"},
        {"output_source": ("a", "speed")},
    )
    frf.set_remark_enabled(True)
    frf.add_remark_at("magnitude", x[20])
    app.processEvents()
    for canvas in canvases:
        canvas.grab()
    labels = [marks[0]["text"] for marks in
              (time._annotations.remarks, fft._remarks, frf._remarks)]
    layouts = [ref(label.layout) for label in labels]
    fonts = [ref(label.layout.runs[0][2]) for label in labels]
    runs = [ref(label.layout.runs[0][3]) for label in labels]
    snapshots = [c.snapshot_remarks() for c in canvases]
    assert all(len(s) == 1 for s in snapshots), snapshots
    assert not window.close()
    assert all(r() is not None for r in layouts + fonts + runs)
    assert [c.snapshot_remarks() for c in canvases] == snapshots
    window.veto = False
    for canvas, box in ((time, vb), (fft, fft._plot_amp.vb)):
        runs.append(_pending_click(canvas, box, x[45], y[45]))
    QTimer.singleShot(0, window.close if exit_kind == "close" else app.quit)
    assert app.exec_() == 0
    assert all(sip.isdeleted(item) for item in [window, *canvases, *labels])
    for canvas in (time, fft):
        assert sip.isdeleted(canvas._curve_hover.timer)
        assert not canvas._curve_hover._pending
    # Only read the saved Python state once Qt has deleted the widgets.
    intents = [time._annotations._intent, fft._remark_intent.items, frf._remark_intent.items]
    assert intents == snapshots
    assert all(r() is None for r in layouts + fonts + runs)
    assert all(label._remark is None for label in labels)
    print("remark-shutdown-ok", flush=True)


@pytest.mark.parametrize("exit_kind", ["close", "quit"])
def test_retained_wrappers_drop_text_resources_and_pending_clicks(tmp_path, exit_kind):
    root = Path(__file__).resolve().parents[2]
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(root))
    result = subprocess.run(
        [sys.executable, __file__, exit_kind, str(tmp_path)], cwd=root,
        env=env, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "remark-shutdown-ok" in result.stdout


if __name__ == "__main__":
    _exercise(*sys.argv[1:])
