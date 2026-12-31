"""Exercise the time View template UI with isolated settings and synthetic CSVs.

Run with PYTHONPATH=. QT_QPA_PLATFORM=cocoa and TRACELAB_THEME set to
precision_light or graphite. Only the two menu clicks are counted after
opening the second file. Supply --baseline <T0 report.json> for the menu comparison.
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


def benchmark_preview(app):
    """Measure only preview capture, after the real canvas is populated."""
    from mf4_analyzer.ui.pg_canvas.template_preview import capture_preview
    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG
    from mf4_analyzer.ui.time_xaxis import CHANNEL_MODE, PER_SOURCE_NAME, CursorXAxisContext, CustomXAxisSpec
    from mf4_analyzer.ui.view_state import ViewState
    from mf4_analyzer.ui.view_template import TemplateChannel, TemplateXAxis, ViewTemplate

    class Source:
        def get_prefixed_channel(self, name):
            return f"[probe] {name}"

    files = {"f": Source()}
    names = ("A", "B", "C", "D")
    state = ViewState("probe", "red", ["f"], [("f", n) for n in names])
    canvas = TimeDomainCanvasPG()
    canvas.resize(820, 540)
    canvas.show()
    _pump(app)
    report = {}
    try:
        t = np.linspace(0, 12 * np.pi, 1_000_000)
        for mode in ("time", "loop"):
            x = t if mode == "time" else np.sin(t)
            axis = TemplateXAxis()
            context = CursorXAxisContext()
            if mode == "loop":
                axis = TemplateXAxis(CHANNEL_MODE, "Angle")
                context = CursorXAxisContext(CHANNEL_MODE, (None, "Angle"), "Angle")
                state.axis_opts["x_axis"] = CustomXAxisSpec(
                    CHANNEL_MODE, PER_SOURCE_NAME, "Angle").to_axis_opts()
            template = ViewTemplate("probe", "probe", tuple(TemplateChannel(n) for n in names), x=axis)
            canvas.plot_channels([
                (files["f"].get_prefixed_channel(n), True, x, np.cos(t * (i + 1)) + .03 * np.sin(100 * t),
                 "blue", "", "f", {}) for i, n in enumerate(names)
            ], xlabel=context.label or "Time (s)", x_axis_context=context)
            _pump(app)
            timings = []
            for _ in range(5):
                start = monotonic()
                preview, _ = capture_preview(canvas, state, template, files)
                timings.append(round((monotonic() - start) * 1000, 2))
                assert len(preview.curves) == 4
            report[mode] = {"ms": timings, "points": [len(c.points) // 2 for c in preview.curves]}
    finally:
        canvas.close()
        canvas.deleteLater()
        _pump(app)
    return report


def ellipse_turn():
    from mf4_analyzer.ui.view_template_preview import sample_curve

    t = np.linspace(0, 2 * np.pi, 2000)
    raw = sample_curve(np.sin(t), np.cos(t), (-1., 1.), (-1., 1.), False)
    points = np.frombuffer(raw, np.uint8).reshape(-1, 2).astype(float)
    dx, dy = np.diff(points, axis=0).T
    angles = np.unwrap(np.arctan2(dy, dx))
    turn = float(np.max(np.abs(np.degrees(np.diff(angles)))))
    assert turn <= 20, turn
    return round(turn, 2)


def exercise(app, root, out):
    from PyQt5.QtCore import QPoint, QRect, QTimer, Qt
    from PyQt5.QtGui import QColor, QImage
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QLabel, QPushButton, QToolButton, QWidget
    from mf4_analyzer.ui.data_color import display_data_color
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.pg_canvas import template_preview
    from mf4_analyzer.ui.time_xaxis import CustomXAxisSpec, CHANNEL_MODE, PER_SOURCE_NAME
    from mf4_analyzer.ui.view_template import (
        CHANNELS_ONLY, TemplateChannel, TemplateDifference, TemplateStatus, compare, project_template,
    )
    from mf4_analyzer.ui.view_template_preview_store import _key
    from mf4_analyzer.ui.view_template_transfer import merge_import, parse_transfer, serialize_transfer
    from mf4_analyzer.ui.widgets import view_template_popups
    from mf4_analyzer.ui.widgets.view_template_dialogs import ViewTemplateSaveDialog
    from mf4_analyzer.ui.widgets.view_template_manager import ViewTemplateManagerDialog
    from mf4_analyzer.ui.widgets.view_template_popups import ReplacementCombo, ViewTemplateMenu
    from mf4_analyzer.ui.widgets.view_template_thumb import TemplateLegend, TemplateThumb
    from mf4_analyzer.ui_kit import dialog_geometry, theme_runtime
    from mf4_analyzer.ui_kit.themes.active import theme_id

    window = MainWindow()
    window.resize(1350, 790)  # Match the T0 timing setup.
    window.show()
    _pump(app)
    c = window._view_templates
    bar = c.bar
    settings = window._channel_scope_settings()
    assert Path(settings.fileName()).is_relative_to(root), "refusing to use non-probe settings"
    report = {"platform": app.platformName(), "theme": theme_id(), "frames": {}}
    clicks = []
    workspace = dialog_geometry.IntRect(64, 60, 1280, 720)
    report["injected_workspace"] = list(workspace.to_qrect().getRect())

    report["ellipse_max_turn"] = ellipse_turn()
    report["button_heights"] = {}
    report["curve_pixels"] = {}

    def check_colors(panel, pixmap):
        # Check actual ink, including the menu delegate, independently of its
        # palette implementation. All four surfaces show the same two curves.
        image = pixmap.toImage().convertToFormat(QImage.Format_RGB32)
        pixels = np.frombuffer(image.constBits().asstring(image.byteCount()), dtype=np.uint32)
        counts = {channel: int((pixels == QColor(rgb).rgb()).sum())
                  for channel, rgb in report["saved_colors"].items()}
        assert len(counts) == 2 and min(counts.values()) > 10, (panel, counts)
        report["curve_pixels"][panel] = counts

    def check_toast(dialog, name):
        shoot(dialog, name)
        toast = dialog.toast
        assert toast.isVisible() and dialog.toast_action.isVisible()
        area = QRect(toast.mapTo(dialog, QPoint()), toast.size())
        assert dialog.rect().contains(area)
        for child in dialog.findChildren(QWidget):
            if (child is toast or not child.isVisible() or toast.isAncestorOf(child)
                    or child.isAncestorOf(toast) or child.isWindow()):
                continue
            # Clip contents of scrolling lists to their actual viewports.
            region = child.visibleRegion().translated(child.mapTo(dialog, QPoint()))
            assert not region.intersects(area), (name, child, area)
        dialog.toast_action.click()

    def shoot(widget, name):
        _pump(app)
        assert widget.isVisible(), name
        report["frames"][name] = list(widget.geometry().getRect())
        _save(widget.grab(), out / f"{name}.png")
        if widget is window or widget is bar:
            return
        for combo in widget.findChildren(ReplacementCombo):
            if combo.isVisible():
                assert combo.parentWidget().rect().contains(combo.geometry()), (
                    name, combo.parentWidget().rect(), combo.geometry(),
                )
        # A scrolling body can contain offscreen tools. Footer actions cannot.
        if isinstance(widget, ViewTemplateMenu):
            actions = widget.findChildren(QToolButton, "viewTemplateAction")
            assert [b.text() for b in actions] == ["套用到多个文件…", "管理模板…"]
            assert abs(actions[0].width() - actions[1].width()) <= 1
        heights = {}
        for button in widget.findChildren((QPushButton, QToolButton)):
            if not button.isVisible() or not button.text():
                continue
            if button.text() in {"取消", "保存", "替换", "恢复成模板", "另存…", "管理模板…",
                                "套用到多个文件…", "更新模板", "新建", "导入…"} or (
                    button.text().startswith("创建 ") and button.text().endswith("View")):
                rect = QRect(button.mapTo(widget, QPoint()), button.size())
                heights[button.text()] = rect.height()
                assert widget.rect().contains(rect), (name, button.text(), rect)
                assert button.width() >= button.fontMetrics().horizontalAdvance(button.text()), (
                    name, button.text(), button.size(),
                )

        if len(heights) > 1:
            expected = {widget.multi_button.height()} if isinstance(widget, ViewTemplateMenu) else {32}
            assert set(heights.values()) == expected, (name, heights)
            report["button_heights"][name] = next(iter(heights.values()))

    def load(index):
        path = root / f"run-{index}.csv"
        t = np.linspace(0, 2, 2001)
        phase = np.pi * t
        values = [t, 800 + 300 * np.sin(phase), np.cos(index * phase), np.sin(2 * phase),
                  np.sin(3 * phase)]
        torque = "MotorTorque" if index != 3 else "FallbackTorque"
        header = f"time,MotorSpeed,SteeringTorque,{torque},SteeringAngle"
        if index == 4:
            for k in range(31):
                header += f",LongChannelName_Steering_{k:02}"
                values.append(np.sin((k + 1) * phase))
        np.savetxt(path, np.column_stack(values), delimiter=",", header=header, comments="")
        window.load_file(str(path))
        end = monotonic() + 20
        while window._imports.busy:
            if monotonic() > end:
                raise TimeoutError("CSV import")
            QTest.qWait(10)
        _pump(app)
        assert len(window.files) == index
        return next(reversed(window.files))

    def visit(command, action, *, area=workspace):
        # Never let a failed probe assertion escape through a Qt timer callback.
        errors = []

        def inspect():
            dialog = app.activeModalWidget()
            try:
                assert dialog is not None
                action(dialog)
            except (AssertionError, AttributeError, IndexError, KeyError, RuntimeError, TypeError, ValueError) as exc:
                errors.append(exc)
            finally:
                if dialog is not None and dialog.isVisible():
                    if isinstance(dialog, ViewTemplateManagerDialog):
                        with patch.object(dialog, "_confirm_discard_changes", return_value=True):
                            dialog.reject()
                    else:
                        dialog.reject()

        timer = QTimer(window)
        timer.setSingleShot(True)
        timer.timeout.connect(inspect)
        timer.start(100)
        try:
            with patch.object(dialog_geometry, "resolve_available_rect", return_value=area):
                result = command()
            assert not timer.isActive(), f"Dialog did not open: {command}"
        finally:
            timer.stop()
            timer.deleteLater()
        if errors:
            raise errors[0]
        _pump(app)
        return result

    def menu_frame(name):
        _pump(app)
        with patch.object(view_template_popups, "QApplication") as screens:
            screens.screenAt.return_value.availableGeometry.return_value = workspace.to_qrect()
            QTest.mouseClick(bar.menu_button, Qt.LeftButton)
        menu = app.activePopupWidget()
        assert isinstance(menu, ViewTemplateMenu)
        shoot(menu, name)
        assert workspace.to_qrect().contains(menu.geometry()), (name, menu.geometry())
        assert menu.search.isVisible() == (len(c.store.list()) > 5)
        menu.close()
        _pump(app)

    def status_frame(name, missing):
        _pump(app)
        bar.status_button.click()
        popup = app.activePopupWidget()
        shoot(popup, name)
        assert len(popup.replacements) == missing
        if missing > 4:
            assert popup.scroll.verticalScrollBar().maximum() > 0
        if not missing:
            saved, now = popup.findChildren(TemplateThumb)
            assert saved._preview and now._preview and saved._preview != now._preview
        if name == "alias-difference":
            legend = popup.findChild(TemplateLegend)
            assert list(legend._colors) == ["SteeringTorque", "MotorTorque"]
            assert "图上是 FallbackTorque" in legend.toolTip()
        text = " ".join(label.text() for label in popup.findChildren(QLabel) if label.isVisible())
        popup.close()
        return text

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

        def enter_name(dialog):
            nonlocal shown
            assert isinstance(dialog, ViewTemplateSaveDialog)
            assert dialog.name_edit.hasFocus()
            dialog.name_edit.setText("转向扫频")
            shoot(dialog, "save-dialog")
            thumb = dialog.findChild(TemplateThumb)
            shown = thumb._preview
            assert shown is not None
            report["saved_colors"] = {row.name: display_data_color(thumb._colors[row.name])
                                      for row in thumb._template.channels}
            check_colors("save", thumb.grab())
            with patch.object(template_preview, "sample_curve", wraps=template_preview.sample_curve) as sample:
                dialog.checks["x"].click()
                shoot(dialog, "save-lines")
                assert not thumb._template.keep.x
                dialog.checks["x"].click()
                assert thumb._template.keep.x
                sample.assert_not_called()
            dialog.save_button.click()

        shown = None
        assert visit(c.save, enter_name)
        template, = c.store.list()
        assert template.layout.axis_groups and template.filter["enabled"]
        assert template.x.name == "MotorSpeed" and template.layout.plot_mode == "overlay"
        original = c.previews.get(template.id)
        assert original == shown
        assert original.x == ("channel", "MotorSpeed")
        assert [curve.name for curve in original.curves] == [row.name for row in template.channels]
        report["saved_points"] = [len(curve.points) // 2 for curve in original.curves]

        def duplicate(dialog):
            positions = [box.mapTo(dialog, QPoint()) for box in dialog.checks.values()]
            dialog.name_edit.setText(template.name)
            shoot(dialog, "save-duplicate")
            assert dialog.save_button.text() == "替换"
            assert positions == [box.mapTo(dialog, QPoint()) for box in dialog.checks.values()]

        assert not visit(c.save, duplicate)
        library = [template] + [
            replace(template, id=f"demo-{i}", name=f"样例 {i}") for i in range(1, 20)
        ]
        assert c.commit(library, template.id)
        for item in library[1:]:
            assert c.previews.put(item.id, original)
        _pump(app)
        timings = []
        for i in range(5):
            start = monotonic()
            QTest.mouseClick(bar.menu_button, Qt.LeftButton)
            menu = app.activePopupWidget()
            assert isinstance(menu, ViewTemplateMenu)
            app.processEvents()
            timings.append(round(1000 * (monotonic() - start), 2))
            if i == 0:
                shoot(menu, "menu-20")
            menu.close()
            _pump(app)
        report.update(menu_ms=timings, dpr=window.devicePixelRatioF())
        window.resize(1280, 720)
        disabled = ViewTemplateMenu([template], None, replace(state, checked=[], attached_file_ids=[]),
                                    {}, window, previews=c.previews.get)
        disabled.popup(bar.menu_button)
        shoot(disabled, "menu-disabled")
        assert not disabled.multi_button.isEnabled()
        disabled.close()
        _pump(app)
        empty_menu = ViewTemplateMenu([], None, replace(state, template_link=None), window.files, window)
        empty_menu.popup(bar.menu_button)
        shoot(empty_menu, "menu-empty")
        empty_menu.close()
        _pump(app)
        # Corrupt a non-current row so automatic fill cannot hide the fallback.
        settings.setValue(_key(library[1].id), "{bad")
        settings.sync()
        assert c.previews.get(library[1].id) is None and c.previews.get(template.id) == original
        report["isolated_corruption"] = True
        variants = [template, library[1]]
        for row, count in zip(library[2:6], (1, 4, 12, 30)):
            channels = (template.channels[0],) + tuple(
                TemplateChannel(f"RackForce_{i:02}_LongChannelName") for i in range(1, count)
            )
            variants.append(replace(row, channels=channels, layout=replace(row.layout, axis_groups=()),
                                    name=f"{count} 个通道 · " + "长名称" * 9))
        for count in (5, 6):
            assert c.commit(variants[:count], template.id)
            menu_frame(f"menu-{count}")
        assert c.commit([template], None)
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
            check_colors("menu", menu.rows.viewport().grab(QRect(0, 0, 102, 70)))
            QTest.mouseClick(menu.rows.viewport(), Qt.LeftButton,
                             pos=menu.rows.visualRect(menu.rows.model().index(0, 0)).center())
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
        assert c.previews.get(template.id) == original
        assert c.undo()
        _pump(app)
        assert target.template_link is None
        report["apply_undo"] = True

        # An upgraded local library and a freshly imported copy start without
        # points. Both should fill from run-2, without replacing run-1's shape.
        old = replace(template, id="before-previews", name="历史模板")
        incoming = parse_transfer(serialize_transfer([template])).templates
        drafts = merge_import([template, old], incoming, conflict_mode="keep",
                              id_factory=c.store.new_draft_id).drafts
        assert c.commit(drafts, None)
        menu_frame("before-fill")
        for item in drafts[1:]:
            assert c.previews.get(item.id) is None
            saved = c.store.get(item.id)
            assert c.apply(item.id)
            _pump(app)
            filled = c.previews.get(item.id)
            assert filled and filled != original and len(filled.curves) == 2
            assert c.store.get(item.id) == saved
            assert c.undo()
            _pump(app)
        menu_frame("after-fill")
        assert c.apply(template.id)
        _pump(app)
        assert window.save_project(root / "linked.tlproj")
        assert not window._project_session_is_dirty()
        assert c.previews.remove(template.id)
        c.refresh()
        assert c.previews.get(template.id) == filled
        assert not window._project_session_is_dirty()
        assert c.previews.put(template.id, original)
        report.update(fill_undo=True, fill_dirty=False)

        window.inspector.filter_panel.set_order(2)
        c.refresh()
        order = status_frame("order-only", 0)
        assert all(value in order.split() for value in ("阶数", "4", "2")), order
        report["order_difference"] = order
        window.inspector.filter_panel.set_order(4)

        # Exercise the narrow popup with long ranges independently of the
        # synthetic recording's actual axis values.
        ranges = tuple((f"Torque_{i}", "-1.235e+04 ~ 9877", "-9.877e+05 ~ 1.234e+05") for i in range(4))
        diff = TemplateDifference("纵轴范围", "", "", field="y", changes=ranges)
        popup = view_template_popups.ViewTemplateStatusPopup(
            template, TemplateStatus(differences=(diff,)), live, window.files, window,
            preview=original, current=template, now=filled,
        )
        popup.panel_width = 336
        popup.popup(bar.status_button)
        shoot(popup, "range-changes")
        labels = [label.text() for label in popup.findChildren(QLabel) if label.isVisible()]
        assert all(labels.count(value) == 3 for value in ranges[0][1:]), labels
        assert "等 4 个" in labels and "Torque_3" not in labels
        for label in popup.findChildren(QLabel):
            if label.text() in ranges[0][1:]:
                assert label.parentWidget().rect().contains(label.geometry()), label.geometry()
        assert popup.scroll.horizontalScrollBar().maximum() == 0
        popup.close()
        _pump(app)

        # Keep the actual source template for comparison, then render three
        # explicit edits on the focused View.
        target.checked = [(second, "SteeringTorque"), (second, "SteeringAngle")]
        target.axis_opts["x_axis"] = CustomXAxisSpec().to_axis_opts()
        target.time_filter["spec"]["cutoff"] = 25.
        window._replot_canvas_for_view(window.view_manager.active, window.canvas_time, preserve_xlim=False)
        c.refresh()
        rail("different")
        assert "不同" in bar.status_button.text()
        text = status_frame("differences", 0)
        report["difference"] = text
        for expected in ("− MotorTorque", "+ SteeringAngle", "横坐标", "截止频率", "10 Hz", "25 Hz"):
            assert expected in text, (expected, text)
        extra = replace(template, channels=(*template.channels, TemplateChannel("RackForce", "N")))
        assert c.commit([extra], None)
        status_frame("missing-and-different", 1)
        assert c.commit(variants, None)

        def manage(dialog):
            shoot(dialog, "manager")
            thumb = dialog.thumb
            assert thumb._preview == original and not dialog.btn_save.isEnabled()
            check_colors("manager", thumb.grab())
            blob = dialog.export_payload(current_only=True)
            assert b'"preview"' not in blob and b'"curves"' not in blob
            assert parse_transfer(blob).templates[0].channels == template.channels
            report["export_bytes"] = len(blob)

            before = thumb.grab().toImage()
            alternate = "graphite" if report["theme"] == "precision_light" else "precision_light"
            with patch.object(template_preview, "sample_curve", wraps=template_preview.sample_curve) as sample:
                theme_runtime.switch_theme(app, alternate)
                shoot(dialog, "manager-switched")
                assert before != thumb.grab().toImage() and thumb._preview == original
                theme_runtime.switch_theme(app, report["theme"])
                _pump(app)
                assert before == thumb.grab().toImage()
                sample.assert_not_called()
                report["theme_resamples"] = sample.call_count

            table = dialog.channel_table
            for name, button in (("x", dialog.values["x"]), ("filter", dialog.values["filter"]),
                                 ("y", dialog.values["y"]), ("group", table.cellWidget(0, 2)),
                                 ("range", table.cellWidget(0, 3)), ("differences", dialog.match_chip)):
                if not button.isEnabled():
                    continue
                button.click()
                _pump(app)
                editor = app.activePopupWidget()
                shoot(editor, f"editor-{name}")
                rect, area = editor.geometry(), editor.screen().availableGeometry()
                assert area.contains(rect), (name, rect, area)
                QTest.keyClick(editor, Qt.Key_Escape)
                _pump(app)
                assert app.activePopupWidget() is None and not dialog.is_dirty()

            dialog._on_config_row_clicked(variants[-1].id)
            shoot(dialog, "manager-many")
            assert dialog.channel_table.rowCount() == 30 and dialog.channel_search.isVisible()
            dialog._on_config_row_clicked(template.id)
            dialog.name_edit.setFocus()
            dialog.name_edit.setText("草稿改名")
            QTest.keyClick(dialog.name_edit, Qt.Key_Return)
            assert dialog.drafts[0].name == "草稿改名"
            dialog.checks["filter"].click()
            assert not dialog.drafts[0].keep.filter
            actions = {action.text(): action for action in dialog.btn_more.menu().actions()}
            actions["复制"].trigger()
            copied = dialog.active_config_id
            assert copied != template.id and thumb._preview == original
            actions["删除"].trigger()
            assert copied not in {item.id for item in dialog.drafts}
            check_toast(dialog, "manager-deleted")
            assert dialog.active_config_id == copied and thumb._preview == original
            dialog.btn_update.click()
            assert thumb._preview.x == ("time", "") and dialog.is_dirty()

        library_before = c._library()
        previews_before = {key: settings.value(key) for key in settings.allKeys()
                           if key.startswith("view_template/previews/")}
        visit(c.manage, manage)
        assert c._library() == library_before
        assert previews_before == {key: settings.value(key) for key in settings.allKeys()
                                   if key.startswith("view_template/previews/")}
        report["discard_unchanged"] = True
        def save_new(dialog):
            shoot(dialog, "manager-small")
            before_delete = dialog.drafts
            row = dialog.config_row_widget(variants[1].id)
            QTest.mouseClick(row, Qt.LeftButton)
            _pump(app)
            assert dialog.focusWidget() is dialog.config_row_widget(variants[1].id)
            QTest.keyClick(dialog.focusWidget(), Qt.Key_Delete)
            assert variants[1].id not in {item.id for item in dialog.drafts}
            check_toast(dialog, "manager-small-deleted")
            assert dialog.drafts == before_delete
            dialog.btn_new.click()
            assert dialog.thumb._preview.x == ("time", "")
            assert c.previews.get(dialog.active_config_id) is None
            dialog.btn_save.click()

        # A managed save publishes the new preview and only then prunes orphans.
        assert c.previews.get(library[-1].id) == original
        visit(c.manage, save_new, area=dialog_geometry.IntRect(80, 100, 720, 420))
        assert c.previews.get(c.store.list()[0].id).x == ("time", "")
        assert c.previews.get(library[-1].id) is None
        assert c.previews.get(template.id) == original
        report["manager_save_prune"] = True
        _, _, width, height = report["frames"]["manager-small"]
        assert width <= 720 and height <= 420

        # Use the same two files to contrast a per-file selection with a
        # template that would match both channel names in both files.
        mixed = replace(live, attached_file_ids=[fid, second],
                        checked=[(fid, "SteeringTorque"), (second, "MotorTorque")])
        save = ViewTemplateSaveDialog([], mixed, window.files, window)
        save.show()
        shoot(save, "mixed-selection")
        save.reject()
        save.deleteLater()

        empty = ViewTemplateManagerDialog([], None, live, window.files, window)
        empty.show()
        shoot(empty, "manager-empty")
        assert not empty.btn_add_current.isVisible()
        empty.reject()
        empty.deleteLater()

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

        assert c.commit([template], None)
        QTest.mouseClick(bar.menu_button, Qt.LeftButton)
        menu = app.activePopupWidget()
        shoot(menu, "menu-auto")
        index = menu.rows.model().index(0, 0)
        check = menu.rows.indexWidget(index)
        assert menu.rows.visualRect(index).contains(check.geometry())
        assert menu.rows.viewport().childAt(check.geometry().center()) is check
        QTest.mouseClick(check, Qt.LeftButton)
        assert c.store.default_id == template.id
        with patch.object(window, "_plot_time_on_canvas", wraps=window._plot_time_on_canvas) as plot:
            start = len(clicks)
            fid = load(3)
            auto = window.view_manager.get(window.view_manager.active)
            assert auto.attached_file_ids == [fid] and auto.template_link["id"] == template.id
            assert plot.call_count == 1
            report.update(auto_clicks=len(clicks) - start, auto_plots=plot.call_count)
        rail("missing")
        assert "缺" in bar.status_button.text()
        assert c.previews.get(template.id) == original
        more = tuple(TemplateChannel(name) for name in ("RackForce", "YawRate", "Pitch", "Speed"))
        assert c.commit([replace(template, channels=template.channels + more)], None)
        status_frame("missing-five", 5)
        assert c.commit([template], None)
        _pump(app)
        bar.status_button.click()
        popup = app.activePopupWidget()
        shoot(popup, "missing-popup")
        assert not popup.restore.isEnabled()
        combo, = popup.replacements
        index = combo.findData("FallbackTorque")
        assert index >= 0
        with patch.object(window, "_plot_time_on_canvas", wraps=window._plot_time_on_canvas) as plot:
            combo.setCurrentIndex(index)
            combo.activated.emit(index)
            _pump(app)
            report.update(replacement_plots=plot.call_count, replacement_axes=len(window.canvas_time.axes_list))
            assert plot.call_count == 1 and len(window.canvas_time.axes_list) == 1
        assert "一致" in bar.status_button.text()
        window.inspector.filter_panel.set_order(2)
        c.refresh()
        status_frame("alias-difference", 0)
        visit(c.manage, lambda dialog: shoot(dialog, "manager-alias"))
        window.inspector.filter_panel.set_order(4)
        c.refresh()
        assert c.undo()
        _pump(app)
        assert "缺" in bar.status_button.text()
        # A distinct template lets every file participate in preflight.
        batch = replace(template, id="multi", name="多文件转向扫频")
        assert c.commit([batch], None) and c.previews.put(batch.id, original)

        def multi(dialog):
            shoot(dialog, "multi")
            check_colors("multi", dialog.thumb.grab())
            assert "跳过 0" not in dialog.note.text()

        visit(c.show_multi, multi)
        window._on_view_new()
        fourth = load(4)
        many = window.view_manager.get(window.view_manager.active)
        many.checked = [(fourth, n) for n in window.files[fourth].get_signal_channels()
                        if n not in ("MotorSpeed", "SteeringAngle")]
        assert len(many.checked) == 33
        window._replot_canvas_for_view(window.view_manager.active, window.canvas_time, preserve_xlim=False)

        def save_many(dialog):
            shoot(dialog, "save-33")
            legend = dialog.legend
            assert len(legend._colors) == 33
            assert legend.visibleRegion().boundingRect() == legend.rect(), legend.geometry()
            assert legend.height() >= legend.heightForWidth(legend.width())
            assert "21 个通道没有曲线" in dialog.thumb.toolTip()

        visit(c.save, save_many)
    finally:
        window.hide()
        window.close()
        window.deleteLater()
        _pump(app)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, help="T0 report for the same theme and DPR")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    app = _make_app()
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        _isolate_qsettings(root)
        result = exercise(app, root, args.out)
        result["capture_4x1M"] = benchmark_preview(app)
        if args.baseline:
            before = json.loads(args.baseline.read_text(encoding="utf-8"))
            for key in ("platform", "theme", "dpr"):
                assert result[key] == before[key], f"Baseline mismatch: {key}"
            result["menu_delta_ms"] = {
                "first": round(result["menu_ms"][0] - before["menu_ms"][0], 2),
                "median": round(float(np.median(result["menu_ms"]) - np.median(before["menu_ms"])), 2),
            }
            for key in ("plots", "auto_plots", "replacement_plots"):
                assert result[key] == before[key]
        data = json.dumps(result, ensure_ascii=False, indent=2)
        (args.out / "report.json").write_text(data, encoding="utf-8")
        print(data)
        if args.baseline:
            assert max(result["menu_delta_ms"].values()) <= 60, result["menu_delta_ms"]
        assert all(max(run["ms"]) <= 150 for run in result["capture_4x1M"].values()), result["capture_4x1M"]


if __name__ == "__main__":
    main()
