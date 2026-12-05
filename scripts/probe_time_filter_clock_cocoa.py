"""Cocoa acceptance shots for the time-filter clock admission (plan
docs/analyzer/plans/2026-12-05-mf4-time-filter-clock-admission-plan.md T2).

Usage (real machine only; screencapture needs Screen Recording permission)::

    TMPDIR=/tmp PYTHONPATH=. .venv/bin/python scripts/probe_time_filter_clock_cocoa.py \
        OUT_DIR FILE.mf4 [FILE.mf4 ...]

Each file opens in a real MainWindow with QSettings redirected to a temp INI
(the developer's MF4Analyzer/DataAnalyzer store is never touched), plots the
torque channel with a 100 Hz 4th-order high-pass as the 绘图 button does, and
captures the on-screen window (file card Fs included) with ``screencapture`` (``QWidget.grab`` paints
translucent panels black). A curve that filtered also gets a 1 s zoom shot.
``OUT_DIR/report.json`` records companions, issues, notes and status text.
"""
import json, os, sys, tempfile, time, faulthandler; faulthandler.dump_traceback_later(120, exit=True)
from pathlib import Path
assert os.environ.get("QT_QPA_PLATFORM") != "offscreen"
out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
files = sys.argv[2:]

from PyQt5.QtCore import QSettings, QCoreApplication
from PyQt5.QtWidgets import QApplication
app = QApplication([])
tmp = tempfile.mkdtemp(prefix="qs-")
ini = os.path.join(tmp, "qsettings.ini")
def _temp(*_a, **_k): return QSettings(ini, QSettings.IniFormat)
import mf4_analyzer.ui.batch_settings as bs
import mf4_analyzer.ui.recent_files as rf
import mf4_analyzer.ui.inspector_sections as pkg
import mf4_analyzer.ui.inspector_sections._helpers as h
import mf4_analyzer.ui.inspector_sections.collapsible as c
import mf4_analyzer.ui.inspector_sections.presets as p
import mf4_analyzer.ui.inspector_sections.persistent_top as pt
for mod in (pkg, h, c, p, pt):
    if hasattr(mod, "_preset_settings"): mod._preset_settings = _temp
bs._default_settings = _temp; rf._default_settings = _temp
QSettings.setDefaultFormat(QSettings.IniFormat)
QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, tmp)
QSettings.setPath(QSettings.IniFormat, QSettings.SystemScope, tmp)

from tests._helpers.import_tasks import wait_for_imports
from mf4_analyzer.ui.main_window import MainWindow
from mf4_analyzer.ui.file_navigator import _FileRow

def pump(sec):
    end = time.time() + sec
    while time.time() < end:
        QCoreApplication.processEvents(); time.sleep(0.02)

report = {"platform": app.platformName(), "runs": []}
for idx, fp in enumerate(files):
    win = MainWindow(); win.resize(1600, 1000); win.show(); pump(1.0)
    win.chart_stack.set_mode("time")
    win._load_one(fp); wait_for_imports(win); pump(0.5)
    fid, fd = next(iter(win.files.items()))
    cols = [c for c in fd.data.columns if "mLimMotorTorque_xds16" in c and "Sum" not in c] \
        or [c for c in fd.data.columns if c.lower() != "time"]
    ch = cols[0]
    win.navigator.set_checked_channels([(fid, ch)])
    panel = win.inspector.filter_panel
    panel.set_kind("高通"); panel.set_cutoff(100.0); panel.set_order(4); panel.set_enabled(True)
    result = win.plot_time(user_initiated=True); pump(0.8)
    name = f"{idx+1}-{Path(fp).stem[:24]}.png".replace(" ", "_")
    import subprocess
    win.raise_(); win.activateWindow(); pump(1.0)
    g = win.frameGeometry()
    rc = subprocess.run(["screencapture", "-x", "-R", f"{g.x()},{g.y()},{g.width()},{g.height()}",
                         str(out / name)], capture_output=True, text=True)
    if rc.returncode != 0:
        print("screencapture failed", rc.stderr)
    zoom_name = None
    if any(len(r) >= 8 and isinstance(r[7], dict) and r[7].get("companion_of") for r in result.rows):
        canvas = win.chart_stack.focused_canvas()
        t_arr = fd.time_array
        lo = min(100.0, float(t_arr[0] + t_arr[-1]) / 2.0)
        canvas.set_xlim(lo, lo + 1.0); pump(1.5)
        zoom_name = name.replace(".png", f"-zoom-{lo:.0f}s.png")
        g = win.frameGeometry()
        subprocess.run(["screencapture", "-x", "-R", f"{g.x()},{g.y()},{g.width()},{g.height()}",
                        str(out / zoom_name)])
    report["runs"].append({
        "file": Path(fp).name, "channel": ch, "file_fs": float(fd.fs),
        "file_card": [row._lbl_meta.text() for row in win.navigator.findChildren(_FileRow)],
        "companions": sum(1 for r in result.rows if len(r) >= 8 and isinstance(r[7], dict) and r[7].get("companion_of")),
        "issues": [i.detail for i in result.issues],
        "filter_notes": [n.text() for n in result.filter_notes], "zoom_shot": zoom_name,
        "status_bar": win.statusBar.currentMessage(),
        "shot": name,
    })
    win.hide(); pump(0.3)
(out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
print(json.dumps(report, ensure_ascii=False, indent=2))
