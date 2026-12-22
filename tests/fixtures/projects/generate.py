"""Write one synthetic project with whichever TraceLab version is importable.

The committed ``v*.tlproj`` files come from the old versions listed in
README.md, so they hold what those versions really wrote. Regenerate only to
add a new format version, never to make a failing test pass.

    PYTHONPATH=<checkout of the old version> python generate.py <format> <dir>
"""
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
RATES = {"left": 1000, "right": 2000}


def write_sources(folder):
    import numpy as np
    import pandas as pd
    from asammdf import MDF, Signal

    for name, rate in RATES.items():
        t = np.arange(rate) / rate
        phase = 2 * np.pi * 20 * t
        pd.DataFrame({
            "time": t, "speed": np.round((1 if name == "left" else 2) * np.sin(phase), 6),
            "torque": np.round(np.cos(phase), 6), "rpm": 1200.0,
        }).to_csv(folder / f"{name}.csv", index=False)
    mdf = MDF(version="4.10")
    for name, step in (("fast", 0.002), ("slow", 0.01)):
        t = np.arange(0, 1, step)
        mdf.append([Signal(np.sin(2 * np.pi * 5 * t), t, name=name, unit="Nm")])
    mdf.save(folder / "multi.mf4", overwrite=True)
    mdf.close()


def main(version, folder):
    from PyQt5.QtCore import QSettings
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QApplication, QMessageBox

    app = QApplication([])
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(folder / "settings"))
    for name in ("warning", "critical", "information", "question"):
        setattr(QMessageBox, name, staticmethod(lambda *a, _n=name: (
            print("DIALOG", _n, a[1:3]), QMessageBox.Yes)[1]))
    from mf4_analyzer.ui.dialogs import ChannelEditorDialog
    from mf4_analyzer.ui.main_window import MainWindow

    w = MainWindow()
    w.resize(1280, 820)
    w.show()

    def pump(ready=lambda: True):
        for _ in range(1500):
            app.processEvents()
            if ready() and _ > 10:
                return
            QTest.qWait(10)
        raise SystemExit("timed out")

    def load(name):
        before = set(w.files)
        w._start_import_paths([str(folder / name)]) if name.endswith(".mf4") else (
            w._load_one(str(folder / name)))
        pump(lambda: len(w.files) > len(before)
             and not getattr(getattr(w, "_imports", None), "busy", False))
        return next(iter(set(w.files) - before))

    def derive(fid, build):
        dialog = ChannelEditorDialog(None, w.files, fid)
        build(dialog)
        entries = getattr(dialog, "_edit_log", None)
        assert entries is not None and entries.entries, "nothing was derived"
        w._apply_channel_edits(
            fid, dict(dialog.new_channels), set(dialog.removed_channels), list(entries.entries))
        name = entries.entries[-1].name
        dialog.close()
        pump()
        return name

    left, right = load("left.csv"), load("right.csv")
    extra = []
    if version >= 5:
        def scaled(dialog):
            dialog.combo_src.setCurrentText("speed")
            dialog.combo_op.setCurrentIndex(2)
            dialog.spin_p.setValue(2.5)
            dialog._create_single()
        extra.append((left, derive(left, scaled)))
    if version >= 6:
        w.navigator._act_mf4_multirate.setChecked(True)
        multi = load("multi.mf4")
        assert w.files[multi].is_native
        extra.append((multi, "slow"))
    if version >= 7:
        def crossed(dialog):
            dialog.combo_a.setCurrentText("fast")
            dialog.combo_b.setCurrentText("slow")
            box = dialog.combo_alignment
            box.setCurrentIndex(next(
                i for i in range(box.count()) if box.itemData(i) == ("linear", "zoh")))
            dialog.edit_name2.setText("sum")
            dialog._create_dual()
        extra.append((multi, derive(multi, crossed)))
    if version >= 8:
        def shifted(dialog):
            dialog.combo_src.setCurrentText("torque")
            dialog.combo_op.setCurrentIndex(dialog.combo_op.findText("时间平移（X）"))
            dialog.spin_p.setValue(-25.0)
            dialog._create_single()
        extra.append((right, derive(right, shifted)))

    # Time: two Views side by side, with a remark, both cursors and a zoom.
    w._attach_files_to_focused_view(list(w.files))
    w.navigator.set_checked_channels([(left, "speed"), *extra])
    w.navigator.set_channel_colors({(left, "speed"): "#112233"})
    w.plot_time()
    pump()
    canvas = w.canvas_time
    canvas.restore_visible_xlim((0.1, 0.6))
    canvas.restore_remarks([{"source": [left, "speed"], "x": 0.25, "y": 0.0}])
    w.chart_stack.set_cursor_mode("dual")
    canvas.restore_cursor_placement({"ax": 0.2, "bx": 0.4})
    pump()
    w._on_view_new()
    w._attach_files_to_focused_view(list(w.files))
    w.navigator.set_checked_channels([(right, "speed"), (right, "torque")])
    w.plot_time()
    pump()
    w.view_manager.get(1).name = "右侧"
    w._switch_view(0)
    w.view_tabbar.split_requested.emit(1)
    pump()

    def select(combo, target):
        combo.setCurrentIndex(next(
            i for i in range(combo.count()) if combo.itemData(i) == target))

    def compute(section):
        ctx = w._analysis_ctx(section)
        getattr(ctx, {"fft": "btn_fft", "order": "btn_ot"}.get(section, "btn_compute")).click()
        pump(lambda: not w._analysis_jobs.is_busy(section))

    # Analysis: a split in every page, a linked comparison in the FFT page.
    for section in ("fft", "fft_time", "order", "frf"):
        w.toolbar._set_mode(section)
        w._attach_files_to_active_context(list(w.files))
        pump()
        page, ctx = w._analysis_page(section), w._analysis_ctx(section)
        page.tabbar.split_requested.emit(0)
        for index, fid in enumerate((left, right)):
            page.set_focused_index(index)
            if section == "fft":
                w.navigator.set_checked_channels([(fid, "speed")])
                w.navigator.channels_changed.emit()
            elif section == "frf":
                assert ctx.set_input_source((fid, "speed"))
                outputs = [(fid, "torque")]
                if version >= 9 and fid == left:
                    outputs.append(extra[0])
                    ctx.set_output_sources(outputs)
                    ctx.outputs_changed.emit(ctx.output_sources())
                else:
                    assert ctx.set_output_source(outputs[0])
                ctx.spin_t_win.setValue(0.25)
                compute(section)
            else:
                if section == "order":
                    select(ctx.combo_rpm, (fid, "rpm"))
                else:
                    ctx.combo_nfft.setCurrentText("512")
                select(ctx.combo_sig, (fid, "speed"))
        page.set_focused_index(0)
        if section != "frf":
            compute(section)
        if section == "fft":
            spectrum = page.pane_canvas(0)
            spectrum.set_remark_enabled(True)
            spectrum.add_remark_at("amp", 20.0, 1.0)
            spectrum.set_remark_enabled(False)
            manager = w.analysis_managers[section]
            host = manager.get(0)
            w._on_analysis_new(section)
            pump()
            manager.get(1).name = "对比"
            w.navigator.set_checked_channels([(right, "torque")])
            w.navigator.channels_changed.emit()
            pump()
            assert w.open_comparison(section, host.view_id, manager.get(1).view_id)
            assert w.set_comparison_axis_linked(section, True)
        pump()

    # A pinned readout, installed the way reopening a project installs it.
    from mf4_analyzer.ui.pinned_cursor_state import empty_collection, next_record

    w.toolbar._set_mode("time")
    pump()
    w.chart_stack.set_pinned_cursors_for_canvas(canvas, next_record(empty_collection(), {
        "mode": "single", "domain": "time", "x": 0.3, "x_unit": "s",
        "bindings": [{"fid": left, "channel": "speed"}], "presentation": "full",
    })[0])
    pump()

    target = folder / f"v{version}.tlproj"
    assert w.save_project(target) is not False
    raw = json.loads(target.read_text(encoding="utf-8"))
    from mf4_analyzer.app_meta import APP_VERSION
    print("SAVED", APP_VERSION, "schema", raw["schema_version"], [r["path_rel"] for r in raw["files"]],
          "pins", len((raw["views"][0].get("pinned_cursors") or {}).get("records", [])))
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    out = Path(sys.argv[2]).resolve()
    if sys.argv[1] == "sources":
        write_sources(out)
    else:
        main(int(sys.argv[1]), out)
