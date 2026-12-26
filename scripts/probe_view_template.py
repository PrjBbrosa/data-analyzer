"""Exercise the time View template UI with isolated settings and synthetic CSVs.

Run with PYTHONPATH=. QT_QPA_PLATFORM=cocoa and TRACELAB_THEME set to
precision_light or graphite. Only the two menu clicks are counted after
opening the second file. The old ten-step estimate is not a measurement.
"""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
from pathlib import Path
import tempfile
from time import monotonic
from unittest.mock import patch

import numpy as np

from scripts.capture_qss_offscreen_baseline import _isolate_qsettings
from scripts.probe_ui_chrome import _make_app, _pump, _save


def exercise(app, root, out):
    from PyQt5.QtCore import QTimer, Qt
    from PyQt5.QtTest import QTest
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.time_xaxis import CustomXAxisSpec, CHANNEL_MODE, PER_SOURCE_NAME
    from mf4_analyzer.ui.view_template import CHANNELS_ONLY, TemplateChannel, compare, project_template
    from mf4_analyzer.ui.widgets.view_template_dialogs import ViewTemplateSaveDialog
    from mf4_analyzer.ui.widgets.view_template_manager import ViewTemplateManagerDialog
    from mf4_analyzer.ui.widgets.view_template_popups import ViewTemplateMenu
    from mf4_analyzer.ui_kit.themes.active import theme_id

    window = MainWindow()
    window.resize(1350, 790)
    window.show()
    _pump(app)
    c = window._view_templates
    bar = c.bar
    report = {"platform": app.platformName(), "theme": theme_id(), "frames": {}}
    clicks = []

    def shoot(widget, name):
        _pump(app)
        assert widget.isVisible(), name
        report["frames"][name] = list(widget.geometry().getRect())
        _save(widget.grab(), out / f"{name}.png")

    def load(index):
        path = root / f"run-{index}.csv"
        t = np.linspace(0, 2, 2001)
        values = [t, 800 + 300 * t, np.sin(index * t), np.cos(index * t)]
        np.savetxt(path, np.column_stack(values), delimiter=",",
                   header="time,MotorSpeed,SteeringTorque,MotorTorque", comments="")
        window.load_file(str(path))
        end = monotonic() + 20
        while window._imports.busy:
            if monotonic() > end:
                raise TimeoutError("CSV import")
            QTest.qWait(10)
        _pump(app)
        assert len(window.files) == index
        return next(reversed(window.files))

    def capture_dialog(command, name):
        def accept():
            dialog = app.activeModalWidget()
            shoot(dialog, name)
            dialog.reject()

        QTimer.singleShot(100, accept)
        command()

    def rail(name):
        _pump(app)
        for suffix, size in (("normal", 320), ("narrow", window.navigator.expanded_minimum_width())):
            window.splitter.setSizes([size, window.width() - size - 300, 300])
            shoot(bar, name + "-" + suffix)
            button = bar.status_button
            assert bar.height() == 28 and bar.rect().contains(button.geometry())
            assert button.fontMetrics().horizontalAdvance(button.text()) <= button.width()

    try:
        fid = load(1)
        state = window.view_manager.get(0)
        state.checked = [(fid, name) for name in ("SteeringTorque", "MotorTorque")]
        state.axis_opts["x_axis"] = CustomXAxisSpec(
            mode=CHANNEL_MODE, resolver=PER_SOURCE_NAME, channel="MotorSpeed", label="转速",
        ).to_axis_opts()
        state.plot_mode = "overlay"
        state.time_filter["enabled"] = True
        state.time_filter["spec"]["cutoff"] = 10.
        window._replot_canvas_for_view(0, window.canvas_time, preserve_xlim=False)
        window.channel_list.merge_axis_group(state.checked)
        rail("save")

        def enter_name():
            dialog = app.activeModalWidget()
            assert isinstance(dialog, ViewTemplateSaveDialog)
            dialog.name_edit.setText("转向扫频")
            shoot(dialog, "save-dialog")
            dialog.save_button.click()

        QTimer.singleShot(100, enter_name)
        assert c.save()
        template, = c.store.list()
        assert template.layout.axis_groups and template.filter["enabled"]
        assert template.x.name == "MotorSpeed" and template.layout.plot_mode == "overlay"
        window._on_view_new()
        _pump(app)
        second = load(2)
        target = window.view_manager.get(window.view_manager.active)
        assert target is not state
        with patch.object(window, "_plot_time_on_canvas", wraps=window._plot_time_on_canvas) as plot:
            QTest.mouseClick(bar.menu_button, Qt.LeftButton)
            clicks.append("menu")
            menu = app.activePopupWidget()
            assert isinstance(menu, ViewTemplateMenu)
            shoot(menu, "menu")
            QTest.mouseClick(menu.rows.viewport(), Qt.LeftButton,
                             pos=menu.rows.visualItemRect(menu.rows.item(0)).center())
            clicks.append("row")
            _pump(app)
            report.update(clicks=len(clicks), plots=plot.call_count)
            assert plot.call_count == 1
        live = window._snapshot_focused_view_readonly()
        status = compare(live, project_template(template, live.attached_file_ids, window.files))
        assert not status.differences and not status.missing, status
        assert live.template_link["id"] == template.id
        assert len(window.canvas_time.axes_list) == 1
        report.update(channels=[name for _, name in live.checked], x=live.axis_opts["x_axis"],
                      filter=live.time_filter, layout=live.plot_mode, axes=len(window.canvas_time.axes_list))
        rail("same")
        shoot(window, "applied")
        assert "一致" in bar.status_button.text()
        window.navigator.set_checked_channels(target.checked[:1])
        window.navigator.channels_changed.emit()
        rail("different")
        assert "不同" in bar.status_button.text()
        bar.status_button.click()
        shoot(app.activePopupWidget(), "differences")
        report["difference"] = app.activePopupWidget().rows.item(0).text()
        assert "少了 MotorTorque" in report["difference"] and "run-2.csv" not in report["difference"]
        app.activePopupWidget().close()
        extra = replace(template, channels=(*template.channels, TemplateChannel("RackForce", "N")))
        assert c.commit([extra], None)
        rail("missing")
        assert "缺" in bar.status_button.text()
        bar.status_button.click()
        shoot(app.activePopupWidget(), "missing-popup")
        app.activePopupWidget().close()
        capture_dialog(c.manage, "manager")
        capture_dialog(c.show_multi, "multi")

        # Use the same two files to contrast a per-file selection with a
        # template that would match both channel names in both files.
        mixed = replace(live, attached_file_ids=[fid, second],
                        checked=[(fid, "SteeringTorque"), (second, "MotorTorque")])
        save = ViewTemplateSaveDialog([], mixed, window.files, window)
        save.show()
        shoot(save, "mixed-selection")
        save.reject()
        save.deleteLater()

        legacy = replace(template, keep=CHANNELS_ONLY, x=None, filter=None, layout=None)
        manager = ViewTemplateManagerDialog([legacy], None, live, window.files, window)
        manager.show()
        shoot(manager, "legacy")
        for key in ("x", "filter", "layout"):
            manager.checks[key].click()
            assert manager.checks[key].isChecked()
        shoot(manager, "upgraded")
        manager.mark_saved()
        manager.accept()
        manager.deleteLater()

        alias = replace(template, channels=(template.channels[0], TemplateChannel("T")),
                        layout=replace(template.layout, axis_groups=(("SteeringTorque", "T"),)))
        assert c.commit([alias], None) and c.apply(alias.id)
        _pump(app)
        bar.status_button.click()
        _pump(app)
        combo = app.activePopupWidget().replacement
        index = combo.findData("MotorTorque")
        assert index >= 0
        with patch.object(window, "_plot_time_on_canvas", wraps=window._plot_time_on_canvas) as plot:
            combo.setCurrentIndex(index)
            combo.activated.emit(index)
            _pump(app)
            report.update(replacement_plots=plot.call_count, replacement_axes=len(window.canvas_time.axes_list))
            assert plot.call_count == 1 and len(window.canvas_time.axes_list) == 1
        assert "一致" in bar.status_button.text()
        assert c.undo()
        _pump(app)
        assert "缺" in bar.status_button.text()
        assert c.commit([template], template.id)
        with patch.object(window, "_plot_time_on_canvas", wraps=window._plot_time_on_canvas) as plot:
            start = len(clicks)
            fid = load(3)
            auto = window.view_manager.get(window.view_manager.active)
            assert auto.attached_file_ids == [fid] and auto.template_link["id"] == template.id
            assert plot.call_count == 1
            report.update(auto_clicks=len(clicks) - start, auto_plots=plot.call_count)
    finally:
        window.hide()
        window.close()
        window.deleteLater()
        _pump(app)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    app = _make_app()
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        _isolate_qsettings(root)
        result = exercise(app, root, args.out)
        data = json.dumps(result, ensure_ascii=False, indent=2)
        (args.out / "report.json").write_text(data, encoding="utf-8")
        print(data)


if __name__ == "__main__":
    main()
