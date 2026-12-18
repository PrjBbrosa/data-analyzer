"""Cocoa appearance probe for widget chrome that offscreen cannot judge.

Plan: docs/analyzer/plans/2026-12-12-ui-chrome-native-subcontrol-and-hover-placement-plan.md
Task 6. Offscreen draws, but it is not the product's platform, so this probe
refuses to run there: a visual verdict must come from the real platform.

It builds real product widgets under the production style stack (Fusion +
``load_stylesheet`` + glass tooltips, like ``mf4_analyzer.app.main``) and
judges them automatically, so nobody has to eyeball a checklist:

``menu-buttons``  every ``QToolButton`` that carries a menu, found in the real
                  hosts. Each is grabbed with its menu and again with the menu
                  detached; the differing pixels are the menu indicator. A
                  button that should show no caret must differ by 0 pixels; a
                  caret button's difference must sit at the right edge and be
                  vertically centred. Caret glyphs typed into the text fail.
``tooltip``       a real MainWindow filling the work area; the glass tooltip of
                  status-bar and toolbar controls must not contain the cursor
                  point and must let mouse input through.
``subcontrols``   UltraView board-tab scroll buttons and acquisition settings
                  spin boxes: scroll buttons stay inside the tab bar without
                  overlapping, spin steppers paint visible arrows.
``layout``        check the tooltip proxy's actual base style, compact option
                  rows and the target policy / RPM fields in BatchSheet.

Run the SAME script against two trees back to back (``PYTHONPATH`` picks the
tree) and compare the JSON verdicts; PNGs and sha256 go to ``--out``::

    TMPDIR=/tmp PYTHONPATH=<tree> .venv/bin/python scripts/probe_ui_chrome.py \
        all --out .state/ui-chrome-probe-<date>/<label>
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

CARET_GLYPHS = ("▾", "▼", "⌄")
# Expected caret per menu button (objectName → True shows a caret). Buttons
# missing here are reported as "unlisted" and fail, so a new menu button
# forces a decision instead of slipping through.
EXPECTED_CARET = {
    "channelConfigHtmlExport": True,
    "ultraViewExportButton": True,
    "ultraViewDisplayButton": True,
    "analysisCompareToggle": True,
    "markupStyleButton": False,
    "cockpitToolbarOverflow": False,
    "DbcChoiceCardMore": False,
    "DbcLibraryRule": True,
    "fileRowDbc": False,
}
_DIFF_TOLERANCE = 24
_CARET_EDGE_PX = 26
_CARET_CENTRE_SLACK_PX = 3
_CARET_TEXT_GAP_PX = 2


def _fail_offscreen(app) -> None:
    if app.platformName() == "offscreen" or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        print("probe_ui_chrome: refusing to run on the offscreen platform; "
              "a visual verdict needs the real platform (cocoa).", file=sys.stderr)
        sys.exit(2)


def _make_app():
    import qtawesome  # noqa: F401  production registers its font first
    from mf4_analyzer.qt_app_support import configure_high_dpi

    configure_high_dpi()
    from PyQt5.QtWidgets import QApplication

    from mf4_analyzer.ui_kit import load_stylesheet, setup_chinese_font
    from mf4_analyzer.ui_kit.glass_tooltip import install_glass_tooltips

    setup_chinese_font()
    app = QApplication(sys.argv[:1])
    _fail_offscreen(app)
    from mf4_analyzer.ui.pg_canvas.fonts import apply_global_chart_font

    apply_global_chart_font(app)
    app.setStyle("Fusion")
    load_stylesheet(app)
    install_glass_tooltips(app)
    return app


def _pump(app, n=6):
    for _ in range(n):
        app.processEvents()


def _save(image, path: Path) -> str:
    if image.isNull() or not image.save(str(path)):
        raise RuntimeError(f"could not render {path.name}: empty grab")
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------- hosts


def _host_channel_config(tmp):
    from mf4_analyzer.ui.channel_config import ChannelConfigPreview, ChannelSelectionConfig
    from mf4_analyzer.ui.widgets.channel_config_manager import ChannelConfigManagerDialog

    config = ChannelSelectionConfig.create(
        "c1", "EPS 默认", ["Torque", "MotorSpeed"], now="2026-12-12T10:00:00+00:00",
        channel_unit_hints={"Torque": "Nm"},
    )
    preview = ChannelConfigPreview(
        target_file_count=1, available_names=frozenset({"Torque"}),
        unit_hints=(("Torque", "Nm"),), inconsistent_unit_names=frozenset(),
    )
    dialog = ChannelConfigManagerDialog(
        [config], selected_id="c1", preview=preview,
        checked_channel_hints={"Torque": "Nm"}, id_factory=iter(("n1", "n2")).__next__,
    )
    dialog._confirm_discard_changes = lambda: True
    return dialog


def _host_board_toolbar(tmp):
    from mf4_analyzer.ui.chart_stack.ultraview.board_toolbar import BoardToolbar

    bar = BoardToolbar()
    bar.resize(900, bar.sizeHint().height())
    return bar


def _host_markup(tmp):
    from PyQt5.QtGui import QColor, QPixmap

    from mf4_analyzer.ui.markup.editor import MarkupEditor

    pix = QPixmap(200, 160)
    pix.fill(QColor("#f7f7f7"))
    return MarkupEditor(pix)


def _host_cockpit(tmp):
    from mf4_analyzer.acquisition_ui.main_window import CockpitMainWindow

    window = CockpitMainWindow()
    window.resize(1000, 640)
    overflow = getattr(window, "_overflow_btn", None)
    if overflow is not None:
        overflow.setVisible(True)
    return window


def _host_dbc(tmp):
    from datetime import datetime as _dt

    from mf4_analyzer.blf_dbc_candidates import dbc_candidate_identity
    from mf4_analyzer.blf_dbc_choice import SOURCE_LIBRARY, build_candidate_views
    from mf4_analyzer.blf_dbc_library import DbcLibrary
    from mf4_analyzer.ui.widgets.dbc_choice_dialog import DbcChoiceDialog

    class _Settings(dict):
        def value(self, key, default=None):
            return self.get(key, default)

        def setValue(self, key, value):
            self[key] = value

    settings = _Settings()
    library = DbcLibrary.load(lambda: settings, now=_dt.now)
    path = Path(tmp) / "vehicle.dbc"
    path.write_text('VERSION ""\n', encoding="ascii")
    record = library.remember([str(path)])
    library.add_rule(record.id, Path(tmp) / "logs")
    probe = SimpleNamespace(strength="strong", is_match=True, sampling_complete=True,
                            total_frame_count=100, matched_frame_count=100,
                            matched_frame_id_count=3, signal_names=("A",),
                            sample_decode_success_ratio=1.0)
    paths = [str(path)]
    candidate = dict(paths=paths, identity=dbc_candidate_identity(paths),
                     sources={SOURCE_LIBRARY}, probe=probe, failure=None,
                     probe_attempted=True, missing=[], recent_rank=0)
    dialog = DbcChoiceDialog(
        "log.blf", "100 帧 · 3 个 ID",
        lambda: build_candidate_views([candidate], library, folder=None),
        library=library, folder=None, note="", pick_files=lambda: [],
    )
    return dialog


def _host_dbc_manage(tmp):
    dialog = _host_dbc(tmp)
    dialog._show_manage()
    return dialog


def _host_file_navigator(tmp, *, metadata=None):
    from mf4_analyzer.ui.file_navigator import FileNavigator

    class _Fd:
        def __init__(self, filepath):
            self.filename = Path(filepath).name
            self.short_name = Path(filepath).stem
            self.filepath = Path(filepath)
            self.label_suffix = ""
            self.fs = 1000.0
            self.source_metadata = {
                "dbc_paths": [str(Path(tmp) / "vehicle.dbc")],
                **(metadata or {}),
            }

        @property
        def data(self):
            return [0] * 100

        @property
        def time_array(self):
            import numpy as np

            return np.linspace(0.0, 5.0, 100)

        def get_signal_channels(self):
            return ["MotorSpeed", "Torque"]

        def get_color_palette(self):
            return ["#1f77b4", "#ff7f0e"]

        @property
        def channel_units(self):
            return {}

    nav = FileNavigator()
    nav.resize(nav.default_expanded_width(), 400)
    nav.add_file("can", _Fd(Path(tmp) / "a.blf"))
    return nav


def _host_main_window_compare(tmp):
    from mf4_analyzer.ui.main_window import MainWindow

    window = MainWindow()
    window.resize(1400, 800)
    return window


HOSTS = (
    ("channel_config", _host_channel_config),
    ("board_toolbar", _host_board_toolbar),
    ("markup", _host_markup),
    ("cockpit", _host_cockpit),
    ("dbc_choose", _host_dbc),
    ("dbc_manage", _host_dbc_manage),
    ("file_navigator", _host_file_navigator),
    ("main_window", _host_main_window_compare),
)


# ---------------------------------------------------------- menu buttons


def _diff_bbox(a, b):
    from PyQt5.QtGui import QColor

    if a.size() != b.size():
        return None, -1
    w, h = a.width(), a.height()
    xs, ys, count = [], [], 0
    for y in range(h):
        for x in range(w):
            ca, cb = QColor(a.pixel(x, y)), QColor(b.pixel(x, y))
            if (abs(ca.red() - cb.red()) > _DIFF_TOLERANCE
                    or abs(ca.green() - cb.green()) > _DIFF_TOLERANCE
                    or abs(ca.blue() - cb.blue()) > _DIFF_TOLERANCE):
                xs.append(x)
                ys.append(y)
                count += 1
    if not count:
        return None, 0
    return (min(xs), min(ys), max(xs), max(ys)), count


def _text_ink_right(label, blank) -> int:
    """Rightmost text pixel in two otherwise identical button renders."""
    bbox, count = _diff_bbox(label, blank)
    if count < 0:
        raise ValueError("text and blank grabs must have the same size")
    return -1 if bbox is None else bbox[2]


def _stepper_ink_pixels(image, rect) -> int:
    """Count pixels contrasting with the modal fill inside one stepper."""
    from PyQt5.QtCore import QRect

    dpr = image.devicePixelRatio()
    inner = rect.adjusted(3, 3, -3, -3)
    bounds = QRect(round(inner.x() * dpr), round(inner.y() * dpr),
                   round(inner.width() * dpr), round(inner.height() * dpr))
    bounds = bounds.intersected(image.rect())
    colors = Counter(
        (color.red(), color.green(), color.blue())
        for y in range(bounds.top(), bounds.bottom() + 1)
        for x in range(bounds.left(), bounds.right() + 1)
        if (color := image.pixelColor(x, y)).alpha() > 128
    )
    if not colors:
        return 0
    background = colors.most_common(1)[0][0]
    return sum(count for rgb, count in colors.items()
               if max(abs(a - b) for a, b in zip(rgb, background)) > _DIFF_TOLERANCE)


def _judge_button(button, out: Path, key: str, dpr: float) -> dict:
    from PyQt5.QtWidgets import QToolButton

    name = button.objectName() or "<unnamed>"
    menu = button.menu()
    # Detaching the menu re-runs the parent layout; freeze the geometry so
    # both grabs see the same button and only the indicator differs.
    min_size, max_size = button.minimumSize(), button.maximumSize()
    button.setFixedSize(button.size())
    with_menu = button.grab().toImage()
    mode = button.popupMode()
    button.setMenu(None)
    button.setPopupMode(QToolButton.DelayedPopup)
    without_menu = button.grab().toImage()
    text = button.text()
    text_right = -1
    if EXPECTED_CARET.get(name) and text:
        # A blank string can recenter the icon. Hide only the label ink so
        # both grabs keep the original content layout and all other painting.
        sheet = button.styleSheet()
        button.setStyleSheet(sheet + "\nQToolButton { color: transparent; }")
        blank = button.grab().toImage()
        button.setStyleSheet(sheet)
        text_right = _text_ink_right(without_menu, blank)
    button.setMenu(menu)
    button.setPopupMode(mode)
    button.setMinimumSize(min_size)
    button.setMaximumSize(max_size)
    sha_with = _save(with_menu, out / f"menu_{key}_{name}.png")
    _save(without_menu, out / f"menu_{key}_{name}_nomenu.png")
    bbox, count = _diff_bbox(with_menu, without_menu)
    expected = EXPECTED_CARET.get(name)
    record = {
        "host": key, "object_name": name, "text": text,
        "size": [button.width(), button.height()],
        "expected_caret": expected, "diff_pixels": count,
        "diff_bbox_logical": None if bbox is None else [round(v / dpr, 1) for v in bbox],
        "menu_caret_property": button.property("menuCaret"),
        "sha256": sha_with,
    }
    reasons = []
    if expected is None:
        reasons.append("unlisted menu button: add it to EXPECTED_CARET")
    if any(glyph in text for glyph in CARET_GLYPHS):
        reasons.append("caret glyph typed into the button text")
    if count < 0:
        reasons.append("grab size changed when the menu was detached")
    elif expected is False and count:
        reasons.append("indicator painted on a no-caret button")
    elif expected is True:
        if not count:
            reasons.append("caret button paints no caret")
        else:
            x0, y0, x1, y1 = (v / dpr for v in bbox)
            width_l, height_l = button.width(), button.height()
            if x0 < width_l - _CARET_EDGE_PX:
                reasons.append(f"caret starts {x0:.1f}px from the left, not at the right edge")
            centre = (y0 + y1) / 2.0
            if abs(centre - height_l / 2.0) > _CARET_CENTRE_SLACK_PX:
                reasons.append(f"caret centre y={centre:.1f} vs button centre {height_l / 2.0:.1f}")
            if y1 >= height_l - 1 or x1 >= width_l - 1:
                reasons.append("caret touches or leaves the button edge")
            text_right /= dpr
            record["text_right_logical"] = round(text_right, 1)
            if text and text_right < 0:
                reasons.append("button paints no visible label")
            if text_right >= 0 and x0 - text_right < _CARET_TEXT_GAP_PX:
                reasons.append(f"caret starts {x0 - text_right:.1f}px after the text (< {_CARET_TEXT_GAP_PX})")
    record["pass"] = not reasons
    record["reasons"] = reasons
    return record


def run_menu_buttons(app, out: Path) -> dict:
    from PyQt5.QtWidgets import QToolButton, QWidget

    dpr = app.primaryScreen().devicePixelRatio()
    results, keep = [], []
    tmp = tempfile.mkdtemp(prefix="probe-ui-chrome-")
    for key, factory in HOSTS:
        host = factory(tmp)
        keep.append(host)
        host.show()
        _pump(app)
        if key == "dbc_manage":
            # _show_manage before show() leaves the page unlaid; repeat.
            host._show_manage()
            _pump(app)
        if key == "main_window":
            # The compare row only shows in comparison mode, and 对比选项
            # only in its compact form (the toggles collapse into it).
            # Reproduce that: toggles hidden, the menu button shown, and a
            # row wide enough for its size hint.
            for row in host.findChildren(QWidget, "analysisCompareRow"):
                row.setVisible(True)
                for child in row.findChildren(QToolButton):
                    child.setVisible(child.menu() is not None)
                row.resize(max(row.width(), 600), max(row.height(), 30))
                if row.layout() is not None:
                    row.layout().activate()
            _pump(app)
        scope = [host]
        if key == "main_window":
            # Other menu buttons in MainWindow belong to hosts probed on
            # their own (UltraView board toolbar); judge the compare row only.
            scope = host.findChildren(QWidget, "analysisCompareRow")
        buttons = [b for root in scope for b in root.findChildren(QToolButton)]
        for button in buttons:
            if button.menu() is None:
                continue
            if not button.isVisibleTo(host) or button.width() <= 1:
                # Hidden until a layout state (compare row compact mode)
                # shows it: lay it out at its own size hint, as it would be.
                button.setVisible(True)
                hint = button.sizeHint()
                button.resize(max(button.width(), hint.width()), hint.height())
                _pump(app, 2)
            results.append(_judge_button(button, out, key, dpr))
        host.hide()
    seen = {r["object_name"] for r in results}
    missing = sorted(set(EXPECTED_CARET) - seen)
    return {
        "buttons": results,
        "not_found": missing,
        "pass": bool(results) and all(r["pass"] for r in results),
    }


# -------------------------------------------------------------- tooltip


def run_tooltip(app, out: Path) -> dict:
    from PyQt5.QtCore import QEvent, QPoint, QRect, Qt
    from PyQt5.QtGui import QHelpEvent
    from PyQt5.QtWidgets import QApplication

    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui_kit import glass_tooltip

    window = MainWindow()
    available = app.primaryScreen().availableGeometry()
    window.setGeometry(available)
    window.show()
    _pump(app, 10)
    samples = []
    for name in ("_help_btn", "_update_btn"):
        widget = getattr(window, name, None)
        if widget is not None:
            samples.append((name, widget))
    from PyQt5.QtWidgets import QToolButton

    top = [b for b in window.findChildren(QToolButton)
           if b.isVisible() and b.toolTip() and b.mapTo(window, QPoint()).y() < 120]
    if top:
        samples.append(("top_toolbar:" + (top[0].objectName() or top[0].text()), top[0]))
    results = []
    for label, widget in samples:
        centre = widget.rect().center()
        global_centre = widget.mapToGlobal(centre)
        event = QHelpEvent(QEvent.ToolTip, centre, global_centre)
        QApplication.sendEvent(widget, event)
        _pump(app)
        popup = glass_tooltip._GlassTooltipPopup.existing()
        if popup is None or not popup.isVisible():
            results.append({"widget": label, "pass": False, "reasons": ["tooltip not shown"]})
            continue
        frame = popup.frameGeometry()
        trigger = QRect(widget.mapToGlobal(QPoint(0, 0)), widget.size())
        transparent = bool(popup.windowFlags() & Qt.WindowTransparentForInput) or popup.testAttribute(
            Qt.WA_TransparentForMouseEvents)
        reasons = []
        if frame.contains(global_centre):
            reasons.append("tooltip contains the cursor point")
        if not transparent:
            reasons.append("tooltip intercepts mouse input")
        sha = _save(popup.grab().toImage(), out / f"tooltip_{label.replace(':', '_')}.png")
        results.append({
            "widget": label,
            "trigger": [trigger.x(), trigger.y(), trigger.width(), trigger.height()],
            "popup": [frame.x(), frame.y(), frame.width(), frame.height()],
            "cursor": [global_centre.x(), global_centre.y()],
            "intersects_trigger": frame.intersects(trigger),
            "transparent_for_input": transparent,
            "sha256": sha, "pass": not reasons, "reasons": reasons,
        })
        popup.hide()
        _pump(app)
    window.close()
    return {
        "available": [available.x(), available.y(), available.width(), available.height()],
        "samples": results,
        "pass": bool(results) and all(r["pass"] for r in results),
    }


# ----------------------------------------------------------- subcontrols


def run_subcontrols(app, out: Path) -> dict:
    from PyQt5.QtCore import QPoint, QRect
    from PyQt5.QtWidgets import (
        QAbstractSpinBox, QStyle, QStyleOptionSpinBox, QTabBar, QToolButton,
    )

    from mf4_analyzer.acquisition_ui.settings_dialog import SettingsDialog
    from mf4_analyzer.ui.chart_stack.ultraview.board_switcher import BoardSwitcher

    report = {}

    switcher = BoardSwitcher()
    boards = [SimpleNamespace(board_id=f"b{i}", name=f"Board {i + 1}") for i in range(14)]
    switcher.set_boards(boards, "b0")
    switcher.resize(420, switcher.sizeHint().height())
    switcher.show()
    _pump(app)
    tabbar = switcher.findChild(QTabBar)
    scroll_buttons = [b for b in tabbar.findChildren(QToolButton) if b.isVisible()]
    bar_rect = QRect(QPoint(0, 0), tabbar.size())
    rects = [QRect(b.pos(), b.size()) for b in scroll_buttons]
    reasons = []
    if len(rects) != 2:
        reasons.append(f"expected 2 visible scroll buttons, found {len(rects)}")
    for r in rects:
        if not bar_rect.contains(r):
            reasons.append(f"scroll button {r.getRect()} leaves the tab bar {bar_rect.getRect()}")
    # Qt lays the two arrows PM_TabBar_ScrollButtonOverlap px over each
    # other on purpose (a shared edge); more than that is a defect.
    allowed = tabbar.style().pixelMetric(QStyle.PM_TabBar_ScrollButtonOverlap, None, tabbar)
    if len(rects) == 2:
        shared = rects[0].intersected(rects[1])
        if not shared.isEmpty() and shared.width() > max(allowed, 0):
            reasons.append(f"scroll buttons overlap by {shared.width()}px (Qt allows {allowed})")
    sha = _save(switcher.grab().toImage(), out / "subcontrol_board_tabs.png")
    report["board_tab_scroll"] = {
        "tabbar": [bar_rect.width(), bar_rect.height()],
        "buttons": [list(r.getRect()) for r in rects],
        "sha256": sha, "pass": not reasons, "reasons": reasons,
    }

    tmp = Path(tempfile.mkdtemp(prefix="probe-ui-chrome-")) / "settings.json"
    dialog = SettingsDialog(settings_path=tmp)
    dialog.show()
    _pump(app)
    from PyQt5.QtWidgets import QTabWidget

    spins, seen = [], set()
    tabs = dialog.findChildren(QTabWidget)
    pages = [(tw, i) for tw in tabs for i in range(tw.count())] or [(None, 0)]
    for tw, index in pages:
        if tw is not None:
            tw.setCurrentIndex(index)
            _pump(app)
        for spin in dialog.findChildren(QAbstractSpinBox):
            if (id(spin) not in seen and spin.isVisible()
                    and spin.buttonSymbols() != QAbstractSpinBox.NoButtons):
                seen.add(id(spin))
                spins.append((spin, spin.grab().toImage()))
    spin_results = []
    for idx, (spin, image) in enumerate(spins):
        opt = QStyleOptionSpinBox()
        opt.initFrom(spin)
        opt.subControls = QStyle.SC_SpinBoxUp | QStyle.SC_SpinBoxDown | QStyle.SC_SpinBoxFrame
        opt.buttonSymbols = spin.buttonSymbols()
        opt.stepEnabled = QAbstractSpinBox.StepUpEnabled | QAbstractSpinBox.StepDownEnabled
        up = spin.style().subControlRect(QStyle.CC_SpinBox, opt, QStyle.SC_SpinBoxUp, spin)
        down = spin.style().subControlRect(QStyle.CC_SpinBox, opt, QStyle.SC_SpinBoxDown, spin)
        arrow_ink = {name: _stepper_ink_pixels(image, rect)
                     for name, rect in (("up", up), ("down", down))}
        reasons = []
        if up.width() <= 4 or down.width() <= 4:
            reasons.append("stepper gutter collapsed")
        for name, count in arrow_ink.items():
            if count < 3:
                reasons.append(f"{name} stepper paints no visible arrow")
        if up.intersects(down):
            reasons.append("up/down steppers overlap")
        name = spin.objectName() or f"spin{idx}"
        sha = _save(image, out / f"subcontrol_spin_{idx}_{name}.png")
        spin_results.append({
            "spin": name, "up": list(up.getRect()), "down": list(down.getRect()),
            "arrow_pixels": arrow_ink, "sha256": sha, "pass": not reasons, "reasons": reasons,
        })
    report["settings_spinboxes"] = spin_results
    report["pass"] = report["board_tab_scroll"]["pass"] and bool(spin_results) and all(
        r["pass"] for r in spin_results)
    dialog.close()
    switcher.close()
    return report


def run_layout(app, out: Path) -> dict:
    from PyQt5.QtCore import QCoreApplication, QEvent, QPoint, Qt, qVersion
    from PyQt5.QtTest import QSignalSpy, QTest
    from PyQt5.QtWidgets import QScrollArea, QStyle

    from mf4_analyzer.theme_choice import active_theme_name
    from mf4_analyzer.ui.chart_stack.cursor_display import CursorDisplayPopover
    from mf4_analyzer.ui.dialogs.channel_editor import ChannelEditorDialog
    from mf4_analyzer.ui.drawers.batch.chart_statistics_panel import ChartStatisticsPanel
    from mf4_analyzer.ui.drawers.batch.filter_panel import BatchFilterPanel
    from mf4_analyzer.ui_kit import glass_tooltip
    from scripts.capture_qss_offscreen_baseline import _batch_sheet

    base = glass_tooltip._tooltip_wake_style.baseStyle().metaObject().className()
    delay = app.style().styleHint(QStyle.SH_ToolTip_WakeUpDelay)
    reasons, gaps, fields, images = [], {}, {}, {}
    if app.platformName() == "cocoa" and base != "QFusionStyle":
        reasons.append(f"Cocoa lost Fusion under QSS ({base})")
    if delay != 350:
        reasons.append(f"unexpected tooltip delay {delay}")

    def measure(name, checks, expected, *, vertical=False):
        parent = checks[0].parentWidget()
        while parent is not None:
            if isinstance(parent, QScrollArea):
                parent.ensureWidgetVisible(checks[-1])
                _pump(app)
                break
            parent = parent.parentWidget()
        rects = [check.geometry() for check in checks]
        gaps[name] = [
            b.top() - a.bottom() - 1 if vertical else b.left() - a.right() - 1
            for a, b in zip(rects, rects[1:])
        ]
        if any(check.visibleRegion().isEmpty() for check in checks):
            reasons.append(f"{name} has an invisible option")
        if any(gap < expected for gap in gaps[name]):
            reasons.append(f"{name} gaps {gaps[name]} below {expected}")
        images[name] = _save(checks[0].parentWidget().grab(), out / f"layout_{name}.png")
        for check in checks:
            # Use the indicator rather than the centre of a stretching row.
            pos = QPoint(9, check.rect().center().y())
            host = check.window()
            if host.childAt(check.mapTo(host, pos)) is not check:
                reasons.append(f"{name} {check.text()} hit the wrong widget")
                continue
            before = [item.isChecked() for item in checks]
            spy = QSignalSpy(check.toggled)
            QTest.mouseClick(check, Qt.LeftButton, pos=pos)
            if len(spy) != 1 or [item.isChecked() for item in checks] != [
                    state ^ (item is check) for item, state in zip(checks, before)]:
                reasons.append(f"{name} {check.text()} click failed")
            QTest.keyClick(check, Qt.Key_Space)
            if len(spy) != 2 or [item.isChecked() for item in checks] != before:
                reasons.append(f"{name} {check.text()} keyboard toggle failed")

    cursor = CursorDisplayPopover()
    cursor.set_cursor_mode("dual")
    cursor.show()
    _pump(app)
    checks = [cursor.checkbox(name) for name, _, _ in cursor._LABELS]
    measure("markers", checks[:2], 4)
    measure("readings", checks[2:], 4)
    cursor.close()

    editor = ChannelEditorDialog(None, {}, None)
    editor.resize(500, 715)
    editor.show()
    _pump(app)
    measure("export", [editor.chk_export_time, editor.chk_export_range], 0, vertical=True)
    editor.close()

    with tempfile.TemporaryDirectory(prefix="probe-batch-") as tmp:
        sheet = _batch_sheet(Path(tmp))
        sheet.show()
        panel = sheet._input_panel
        stats = sheet.findChild(ChartStatisticsPanel)
        filters = sheet.findChild(BatchFilterPanel)
        stats.enabled.setChecked(True)
        filters._enable_switch.setChecked(True)
        _pump(app)
        measure("statistics", [stats.maximum, stats.minimum, stats.mean], 6)
        measure("filter", [filters.chk_show_original, filters.chk_show_filtered], 10)
        for method in ("time", "fft", "fft_time", "order_time", "frf"):
            sheet.apply_method(method)
            _pump(app)
            policy = panel._target_policy_choice
            controls = [policy, panel._target_stack]
            if method == "order_time":
                controls.extend((panel._rpm_picker, panel._rpm_factor_spin))
            fields[method] = [w.width() for w in controls]
            if (len(set(fields[method])) != 1 or
                    any(w.visibleRegion().isEmpty() for w in [*controls, *policy.buttons()])):
                reasons.append(f"{method} hidden or misaligned fields {fields[method]}")
            images[method] = _save(policy.parentWidget().grab(), out / f"layout_{method}.png")
        sheet.close()
        for host in (cursor, editor, sheet):
            host.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    return {"theme": active_theme_name(), "qt": qVersion(),
            "outer": app.style().metaObject().className(), "base": base,
            "delay": delay, "gaps": gaps,
            "fields": fields, "sha256": images, "pass": not reasons, "reasons": reasons}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    runners = {"menu-buttons": run_menu_buttons, "tooltip": run_tooltip,
               "subcontrols": run_subcontrols, "layout": run_layout}
    parser.add_argument("command", choices=(*runners, "all"))
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        _fail_offscreen(SimpleNamespace(platformName=lambda: "offscreen"))
    app = _make_app()
    from scripts.capture_qss_offscreen_baseline import _isolate_qsettings

    settings = tempfile.TemporaryDirectory(prefix="probe-settings-")
    _isolate_qsettings(Path(settings.name))
    args.out.mkdir(parents=True, exist_ok=True)
    import mf4_analyzer

    report = {
        "generated": datetime.now().isoformat(timespec="seconds"),
        "platform": app.platformName(), "style": app.style().objectName(),
        "dpr": app.primaryScreen().devicePixelRatio(),
        "tree": str(Path(mf4_analyzer.__file__).resolve().parents[1]),
    }
    commands = tuple(runners) if args.command == "all" else (args.command,)
    for command in commands:
        report[command] = runners[command](app, args.out)
    report["pass"] = all(report[c]["pass"] for c in commands)
    (args.out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
