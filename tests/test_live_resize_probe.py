"""Source timing must be opt-in, non-overlapping and distinct from input times."""
import json
import os
from pathlib import Path
import subprocess
import sys

from tools import live_resize_probe as probe


def test_costs_count_nested_paint_once_and_repeated_sizes_separately(monkeypatch):
    t = [0]
    monkeypatch.setattr(probe, '_ms', lambda: t[0])
    p = probe.ResizeProbe(None)
    p.begin(1, (400, 200))
    p.resize((410, 200))
    p.enter("update", "MainWindow")
    t[0] = 1
    p.enter("paint", "Widget")
    t[0] = 2
    p.enter("viewport", "QWidget", "time")
    t[0] = 3
    p.enter("scene", "TimeGraphicsLayout", "time")
    t[0] = 4
    p.leave()
    t[0] = 6
    p.leave()
    t[0] = 7
    p.leave()
    p.resize((410, 200))
    t[0] = 8
    p.leave()
    p.enter("viewport", "QWidget", "time")
    t[0] = 9
    p.leave()
    p.resize((400, 200))
    p.resize((410, 200))
    p.release()
    d = p.report()["drags"][0]
    assert len(d["steps"]) == 3
    first = d["steps"][0]
    assert first["outer_ms"] == 9
    assert first["unattributed_ms"] == 2
    assert first["canvas_ms"] == first["viewport_ms"] == 5
    assert first["counts"]["viewport"] == 2
    assert first["counts"]["scene"] == 1
    assert d["paint_classes"]["Widget"]["self_ms"] == 2
    assert d["paint_classes"]["QWidget"]["self_ms"] == 4


def test_capture_and_release_are_separate_per_canvas(monkeypatch):
    t = [0]
    monkeypatch.setattr(probe, '_ms', lambda: t[0])
    p = probe.ResizeProbe(None)
    a, b = object(), object()
    p.begin(1, (400, 200))
    p.mark("capture_begin", a)
    t[0] = 3
    p.mark("capture_end", a)
    p.mark("freeze_begin", a)
    p.mark("capture_begin", b)
    t[0] = 8
    p.mark("capture_end", b, success=False)
    p.resize((410, 200))
    p.mark("test", a)
    p.mark("test", b)
    p.release()
    p.mark("freeze_end", a)
    p.mark("settled", a)
    drag = p.report()["drags"][0]
    assert list(drag["capture_ms"].values()) == [3, 5]
    assert drag["stages"]["frozen"]["counts"]["test"] == 1
    assert drag["stages"]["drag"]["counts"]["test"] == 1
    assert drag["stages"]["release"]["counts"]["settled"] == 1


def test_probe_offscreen_real_paint_and_settle(tmp_path):
    output = tmp_path / "probe.json"
    code = r"""
import sys
import numpy as np
from tools.live_resize_probe import install
p = install(sys.argv[1])
from PyQt5 import QtCore, QtWidgets, sip
from PyQt5.QtWidgets import QApplication, QMenu
from PyQt5.QtCore import QTimer
from PyQt5.QtTest import QTest
class IsolatedSettings(QtCore.QSettings):
    def __init__(self, *args, **kwargs):
        super().__init__(sys.argv[2] + "/probe.ini", self.IniFormat)
QtCore.QSettings = IsolatedSettings
calls = []
notify = QApplication.notify
def record(self, obj, event):
    calls.append(event.type())
    return notify(self, obj, event)
QApplication.notify = record
app = QApplication([])
menu = QMenu()
from mf4_analyzer.ui.pg_canvas.canvas import TimeDomainCanvasPG
c = TimeDomainCanvasPG()
c.resize(858, 694)
c.show()
t = np.linspace(0, 2, 301)
c.plot_channels([(str(i), True, t, np.sin(t*20), "#1267da", "Nm", "file", {})
                 for i in range(7)], mode="subplot")
QTest.qWait(300)
p.begin(id(c), (858, 694))
p.mark("capture_begin", c)
c._glw.viewport().grab()
p.mark("capture_end", c)
c.resize(858, 598)
app.processEvents()
p.release()
QTest.qWait(350)
# Both the fast path and the fallback through super() cost a single
# curve event. A base-class hook alone misses the first case.
from PyQt5.QtGui import QImage, QPainter
from mf4_analyzer.ui.pg_canvas.time_tiled_aa import AnalysisPlotCurveItem
import pyqtgraph as pg
x = np.linspace(0, 600, 1200)
curve = AnalysisPlotCurveItem(x, 40 + 30 * np.sin(x), pen=pg.mkPen('b', width=1.2))
p.begin(id(c), (858, 598))
image = QImage(600, 80, QImage.Format_ARGB32_Premultiplied)
painter = QPainter(image)
for aa in (True, False):
    curve.opts["antialias"] = aa
    curve.paint(painter, None, None)
painter.end()
p.release()
c.close()
c.deleteLater()
QTimer.singleShot(0, app.quit)
app.exec_()
assert calls
calls.clear()
assert type(app) is QtWidgets.QApplication
QtCore.QCoreApplication.sendEvent(menu, QtCore.QEvent(QtCore.QEvent.User))
sip.delete(menu)
assert not calls
"""
    root = Path(__file__).resolve().parents[1]
    subprocess.run([sys.executable, "-c", code, str(output), str(tmp_path)],
                   env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(root)},
                   cwd=root, timeout=30, check=True)
    drag, analysis = json.loads(output.read_text(encoding="utf-8"))["drags"]
    assert [event["owner"] for event in analysis["events"] if event["kind"] == "curve"] == [
        "AnalysisPlotCurveItem.paint", "AnalysisPlotCurveItem.paint",
    ]
    assert len(drag["steps"]) == 1
    assert drag["steps"][0]["size"] == [858, 598]
    assert drag["stages"]["capture"]["counts"]["viewport"] == 1
    assert drag["stages"]["capture"]["counts"]["curve"] > 0
    assert next(iter(drag["capture_ms"].values())) > 0
    assert drag["stages"]["drag"]["counts"]["scene"] >= 1
    assert drag["stages"]["release"]["counts"]["settled"] == 1
    assert drag["stages"]["release"]["counts"]["resize_timer"] == 1
    assert drag["first_scene_after_release_ms"]
