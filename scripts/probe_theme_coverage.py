"""Capture both released Qt workspaces and flag Graphite rendering regressions.

Run once per theme with TRACELAB_THEME and a fresh --output-dir. Use --cocoa
for native grabs and --reference-dir for per-scene differences against a
previous run on the same platform. Reports, images and scratch projects stay
outside docs/. No acquisition hardware is required.
"""
from __future__ import annotations

import argparse
import hashlib
from itertools import combinations
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import zipfile

import numpy as np
from scipy import ndimage

REPO = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(REPO))

from scripts.capture_qss_offscreen_baseline import _capture, _refuse_tracked_docs
from scripts.probe_ui_chrome import _stepper_ink_pixels

_LUMINANCE_WEIGHTS = np.array([0.2126, 0.7152, 0.0722])
_SRGB = np.arange(256) / 255
_LINEAR = np.where(_SRGB <= 0.04045, _SRGB / 12.92, ((_SRGB + 0.055) / 1.055) ** 2.4)
_BRIGHT = 0.85
_LIGHT_SURFACE = 0.16


def image_pixels(image):
    from PyQt5.QtGui import QImage

    if image.isNull():
        raise ValueError("empty Qt image")
    image = image.convertToFormat(QImage.Format_RGBA8888)
    size = image.sizeInBytes()
    return np.frombuffer(image.constBits().asstring(size), dtype=np.uint8).reshape(
        image.height(), image.width(), 4)


def _luminance(rgb):
    return (_LINEAR[rgb] * _LUMINANCE_WEIGHTS).sum(axis=-1)


def contrast(first, second):
    first, second = _luminance(np.array([first, second]))
    return (max(first, second) + 0.05) / (min(first, second) + 0.05)


def _contains(outer, inner):
    x, y, w, h = outer
    ix, iy, iw, ih = inner
    return x <= ix and y <= iy and ix + iw <= x + w and iy + ih <= y + h


def _widget_at(rect, widgets):
    owners = [widget for widget in widgets if _contains(widget["rect"], rect)]
    if not owners:
        return None
    return min(owners, key=lambda widget: widget["rect"][2] * widget["rect"][3])


def _allowance(rect, widgets, content, dpr, family, component_rgb):
    for region in content:
        if not _contains(region["rect"], rect):
            continue
        if "rgb" in region:
            # AA can blend two overlapping strokes as well as a stroke and
            # the plot background. Accept only mixtures of these known inks.
            colors = set(map(tuple, [region["background_rgb"], *region["rgb"]]))
            if len(colors) < 2:
                continue
            ends = np.asarray(list(combinations(sorted(colors), 2)), dtype=float)
            starts, stops = ends[:, 0], ends[:, 1]
            segments = stops - starts
            measured = component_rgb[:, None, :] - starts
            fraction = (measured * segments).sum(axis=2) / (segments**2).sum(axis=1)
            projected = fraction.clip(0, 1)[..., None] * segments
            distance = np.abs(measured - projected).max(axis=2).min(axis=1)
            if (distance <= 20).mean() < 0.9:
                continue
        return region["reason"]
    # A bounded glyph cluster is eligible only inside a documented text host.
    # This never exempts the surrounding button or panel as a light surface.
    _, _, width, height = rect
    for widget in widgets:
        if not _contains(widget["rect"], rect):
            continue
        if widget["class"] == "_LogoLabel":
            return "existing brand asset; dark-background legibility tracked separately"
        if widget.get("role") == "primary":
            if family == "bright" and height <= 18 * dpr and width <= 32 * dpr:
                return "primary button white lettering"
            if family == "light-surface":
                return "filled primary button; checked separately for role and contrast"
        if family == "light-surface" and height <= 21 * dpr:
            if widget["class"] in {"QLabel", "QPushButton"} and max(width, height) <= 14 * dpr:
                return "small letterform or status glyph inside a text label"
            if widget["name"] == "importNoticeIcon" and max(width, height) <= 18 * dpr:
                return "import notice status symbol"
            if widget["class"] == "QCheckBox" and widget.get("checked") and width <= 20 * dpr:
                return "neutral checked indicator"
            if widget["class"] == "PillSwitch" and width <= 46 * dpr:
                return "neutral switch track or thumb"
    return None


def find_components(pixels, shot):
    """Find connected light pixels and near-solid, moderately bright islands."""
    rgb, alpha = pixels[:, :, :3], pixels[:, :, 3]
    luma = _luminance(rgb)
    opaque = alpha >= 245
    dpr = shot["dpr"]
    widgets = shot.get("widgets", ())
    content = shot.get("content", ())
    components = []
    # Strip text strokes and thin line art before checking for light fills.
    # The bright-pixel pass still reports every connected white component.
    kernel = np.ones((round(7 * dpr), round(7 * dpr)), dtype=bool)
    surface = ndimage.binary_opening(opaque & (luma > _LIGHT_SURFACE), structure=kernel)
    for family, mask in (
        ("bright", opaque & (luma > _BRIGHT)),
        ("light-surface", surface),
    ):
        labels, count = ndimage.label(mask, structure=np.ones((3, 3), dtype=bool))
        if not count:
            continue
        areas = np.bincount(labels.ravel())
        for index, slices in enumerate(ndimage.find_objects(labels), start=1):
            sy, sx = slices
            rect = [sx.start, sy.start, sx.stop - sx.start, sy.stop - sy.start]
            area = int(areas[index])
            if family == "light-surface":
                if area < 90 * dpr**2 or min(rect[2:]) < 8 * dpr:
                    continue
                if area < rect[2] * rect[3] * 0.55:
                    continue
            owner = _widget_at(rect, widgets)
            component_rgb = rgb[sy, sx][labels[sy, sx] == index]
            allowed = _allowance(rect, widgets, content, dpr, family, component_rgb)
            components.append({"kind": family, "rect": rect, "area_px": area,
                               "widget": owner, "allowed": allowed})
    return components


def inspect_role(pixels, expected_bg, *, foreground_minimum=None, expect_icon=False, min_alpha=245):
    """Judge the solid fill and strongest glyph pixels inside a clipped region."""
    opaque = pixels[pixels[:, :, 3] >= min_alpha, :3]
    if not opaque.size:
        return {"issues": ["no opaque rendered pixels"]}
    colors, counts = np.unique(opaque, axis=0, return_counts=True)
    background = colors[counts.argmax()]
    result = {"background": background.tolist(), "issues": []}
    if np.max(np.abs(background.astype(int) - expected_bg)) > 5:
        result["issues"].append("unexpected fill or emphasis")
    if foreground_minimum is not None or expect_icon:
        high = np.maximum(_luminance(colors), _luminance(background))
        low = np.minimum(_luminance(colors), _luminance(background))
        ratios = (high + 0.05) / (low + 0.05)
        limit = 3 if expect_icon else foreground_minimum
        qualifying = int(counts[ratios >= limit].sum())
        result.update(contrast=round(float(ratios.max()), 3), qualifying_pixels=qualifying)
        if qualifying < 3:
            result["issues"].append("missing or low-contrast icon" if expect_icon else "low-contrast text")
    return result


def _wait(app, predicate, description, *, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    raise RuntimeError(f"timed out waiting for {description}")


def _settle(app, seconds=0.25):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)


def _build_legacy_project(app, tmp):
    """Make a real Precision Light preview, then remove the T6 metadata field."""
    from mf4_analyzer.ui.chart_stack.ultraview.preview_sidecar import MANIFEST_NAME, _canonical_json_bytes
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.ultraview_state import PreviewMeta, UltraViewRef

    t = np.arange(1024) / 100
    source = tmp / "legacy-torque.csv"
    np.savetxt(source, np.column_stack((t, np.sin(t * 4))), delimiter=",",
               header="time,Torque", comments="")
    window = MainWindow()
    window.resize(1260, 810)
    window.show()
    window._load_one(str(source))
    _wait(app, lambda: not window._imports.busy, "fixture import")
    fid, = window.files
    window.navigator.set_checked_channels([(fid, "Torque")])
    window.plot_time()
    _settle(app)
    ref = UltraViewRef("time", str(window.view_manager.get(0).view_id))
    other = UltraViewRef("fft", str(window.analysis_managers["fft"].get(0).view_id))
    uv = window._ultraview
    uv.add_from_source_tab(ref.section, ref.view_id)
    uv.add_from_source_tab(other.section, other.view_id)
    assert uv.store.publish(ref, window.chart_stack.canvas_time.grab().toImage(),
                            digest="legacy", meta=PreviewMeta(ref=ref, title="Torque"))
    project = tmp / "legacy.tlproj"
    assert window.save_project(project)
    payload = json.loads(project.read_text(encoding="utf-8"))
    descriptor = payload["ultraview"]["preview_sidecar"]
    archive_path = tmp / descriptor["path"]
    with zipfile.ZipFile(archive_path) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(entries[MANIFEST_NAME])
    for entry in manifest["entries"]:
        assert entry["meta"].pop("theme") == "precision_light"
    manifest_bytes = _canonical_json_bytes(manifest)
    entries[MANIFEST_NAME] = manifest_bytes
    descriptor["manifest_sha256"] = hashlib.sha256(manifest_bytes).hexdigest()
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    project.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _crop_widget(image, root, widget, rect=None):
    from PyQt5.QtCore import QRect

    rect = rect or widget.rect()
    point = widget.mapTo(root, rect.topLeft())
    dpr = image.devicePixelRatio()
    device_rect = QRect(*(round(v * dpr) for v in
                          (point.x(), point.y(), rect.width(), rect.height())))
    return image_pixels(image.copy(device_rect.intersected(image.rect())))


def _capture_extra(app, out, tmp):
    from PyQt5.QtCore import QPoint
    from PyQt5.QtWidgets import QMenu, QPushButton, QStyle, QStyleOptionSpinBox, QSpinBox
    from scripts.capture_qss_offscreen_baseline import _batch_sheet
    from mf4_analyzer.theme_choice import active_theme_name
    from mf4_analyzer.ui.data_color import FilePaletteColor
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.pg_canvas.canvas import TimeDomainCanvasPG
    from mf4_analyzer.ui.pg_canvas.heatmap_canvas import PgHeatmapCanvas
    from mf4_analyzer.ui.ultraview_state import UltraViewRef, membership_set
    from mf4_analyzer.ui_kit.glass_tooltip import _GlassTooltipPopup
    from mf4_analyzer.ui_kit.control_style import parse_qss_rgba
    from mf4_analyzer.ui_kit.themes.active import COCKPIT_COLORS, QSS_ALPHA_COLORS, WORKSPACE_COLORS
    from PyQt5.QtGui import QColor
    from scripts.probe_ui_chrome import _host_cockpit
    from scripts.report_graphite_data_colors import build_report

    shots, checks = [], {}
    def shot(widget, name):
        assert widget.isVisible(), name
        record = _capture(widget, out, name, app)
        shots.append(record)
        return record

    # Real dense raster, including its transparent background and mapped color.
    chart = TimeDomainCanvasPG()
    chart.resize(1100, 520)
    chart.show()
    samples = np.arange(5_727, dtype=np.float64)
    chart.plot_channels([("EPS_CRC1", True, samples / 100, samples % 256,
                          "#16a34a", "", "coverage")], mode="subplot")
    _settle(app, 0.55)
    entry = chart._dense_raster.entry_for("EPS_CRC1")
    if entry is None or not entry.item.isVisible():
        raise RuntimeError(f"dense scene did not show the raster: {chart.quality_status()}")
    shot(chart, "dense-raster")
    chart.close()

    heatmap = PgHeatmapCanvas(with_slice=True)
    heatmap.resize(1100, 650)
    x, y = np.linspace(0, 8, 84), np.linspace(0, 100, 48)
    values = np.exp(-((y[:, None] - 40 - 20 * np.sin(x)) / 9) ** 2)
    heatmap.plot_or_update_heatmap(matrix=values, x_extent=(0, 8), y_extent=(0, 100),
                                   x_label="Time (s)", y_label="Frequency (Hz)",
                                   amplitude_mode="amplitude", z_auto=True)
    heatmap.show()
    heatmap._seed_slice()
    _settle(app)
    assert heatmap._slice_curve is not None and heatmap._slice_curve.isVisible()
    shot(heatmap, "heatmap-slice")
    heatmap.close()

    # Show all four recorded close pairs on real axes, then keep the final
    # report's colors/distances beside the images for foreground comparison.
    close_pairs = (
        ("#ef4444", "#f43f5e"), ("#f87171", "#fb7185"),
        ("#f97316", "#fb923c"), ("#6d28d9", "#7c3aed"),
    )
    chart = TimeDomainCanvasPG()
    chart.resize(1100, 550)
    chart.show()
    t = np.arange(3400) / 1000
    for index, pair in enumerate(close_pairs):
        rows = [(color, True, t, np.sin(t * 10 + 0.08 * offset),
                 FilePaletteColor(color), "", f"near-{offset}")
                for offset, color in enumerate(pair)]
        chart.plot_channels(rows, mode="overlay")
        _settle(app)
        shot(chart, f"curve-pair-{index + 1}")
    chart.close()

    window = MainWindow()
    window.resize(1260, 810)
    window.show()
    window.open_project(tmp / "legacy.tlproj")
    _wait(app, lambda: not window._imports.busy and window._ultraview.board is not None,
          "legacy project")
    _settle(app, 0.55)
    ref = UltraViewRef("time", str(window.view_manager.get(0).view_id))
    uv = window._ultraview
    assert len(membership_set(uv.board)) == 2
    cached = uv.store.get(ref) is not None
    assert cached == (active_theme_name() == "precision_light"), "legacy preview crossed themes"
    window.open_ultraview()
    _settle(app)
    shot(window._ultraview_sheet, "ultraview-legacy")

    # Publish a capture from the current Qt canvas to see the full board with
    # one valid chart and one empty analysis card.
    source = window.chart_stack.canvas_time
    window.toolbar._set_mode("time")
    window.plot_time()
    _settle(app)
    from mf4_analyzer.ui.ultraview_state import PreviewMeta
    assert uv.store.publish(ref, source.grab().toImage(),
                            digest="current-theme", meta=PreviewMeta(ref=ref, title="Torque"))
    window.open_ultraview()
    _settle(app)
    shot(window._ultraview_sheet, "ultraview-board")
    window._ultraview_sheet.hide()
    window.hide()

    batch = _batch_sheet(tmp)
    batch.resize(1060, 700)
    batch.show()
    picker = batch._input_panel._signal_picker
    picker.set_available(["Torque", "MotorSpeed", "SteeringAngle", "BatteryVoltage"])
    picker.set_selected(["Torque", "MotorSpeed"])
    picker.show_popup()
    _settle(app)
    shot(picker._popup, "batch-signal-popup")
    picker.hide_popup()
    batch.close()

    cockpit = _host_cockpit(tmp)
    cockpit.show()
    live = cockpit._center
    live.set_signals([("MotSpd", "rpm", "event_10ms"), ("Torque", "Nm", "event_10ms")])
    for i in range(300):
        live.push_sample("MotSpd", i / 10, 1200 + 50 * np.sin(i / 8))
        live.push_sample("Torque", i / 10, 12 * np.cos(i / 16))
    _settle(app)
    shot(cockpit, "cockpit-live")
    for button in cockpit.findChildren(QPushButton):
        if button.isVisible() and button.property("cockpitAction") == "connect":
            pixels = _crop_widget(button.grab().toImage(), button, button,
                                  button.rect().adjusted(6, 6, -6, -6))
            checks["Cockpit connect"] = inspect_role(
                pixels, QColor(COCKPIT_COLORS["COCKPIT_TOOLBAR_CONNECT_BG"]).getRgb()[:3],
                foreground_minimum=4.5)
            break
    assert "Cockpit connect" in checks
    cockpit.hide()

    anchor = QSpinBox()
    anchor.resize(190, 38)
    anchor.setRange(0, 100)
    anchor.setValue(50)
    anchor.show()
    anchor.activateWindow()
    _settle(app)
    menu = QMenu(anchor)
    first = menu.addAction("复制图片")
    menu.addAction("图表选项").setEnabled(False)
    menu.addSeparator()
    menu.addAction("清除标记")
    menu.popup(anchor.mapToGlobal(QPoint(8, 42)))
    menu.setActiveAction(first)
    _settle(app)
    shot(menu, "menu")
    expected_menu = parse_qss_rgba(QSS_ALPHA_COLORS["MENU_ITEM_SELECTED_TINT"])[:3]
    checks["selected menu item"] = inspect_role(
        _crop_widget(menu.grab().toImage(), menu, menu, menu.actionGeometry(first).adjusted(5, 3, -5, -3)),
        expected_menu, foreground_minimum=4.5)
    menu.close()
    tooltip = _GlassTooltipPopup.instance()
    tooltip.show_for("样本：当前曲线的有效记录", anchor.mapToGlobal(QPoint(8, 42)))
    _settle(app)
    shot(tooltip, "tooltip")

    tip_image = _crop_widget(tooltip.grab().toImage(), tooltip, tooltip._label)
    checks["tooltip"] = inspect_role(tip_image, QColor(WORKSPACE_COLORS["WORKSPACE_GLASS_TOOLTIP_FILL"]).getRgb()[:3],
                                    foreground_minimum=4.5, min_alpha=225)
    tooltip.hide()
    spin_image = anchor.grab().toImage()
    opt = QStyleOptionSpinBox()
    opt.initFrom(anchor)
    opt.subControls = QStyle.SC_SpinBoxUp | QStyle.SC_SpinBoxDown | QStyle.SC_SpinBoxFrame
    opt.buttonSymbols = anchor.buttonSymbols()
    steps = {}
    for name, control in (("up", QStyle.SC_SpinBoxUp), ("down", QStyle.SC_SpinBoxDown)):
        rect = anchor.style().subControlRect(QStyle.CC_SpinBox, opt, control, anchor)
        steps[name] = _stepper_ink_pixels(spin_image, rect)
    checks["stepper"] = {"ink": steps, "issues": [f"missing {name} arrow"
                                                 for name, count in steps.items() if count < 3]}
    shot(anchor, "steppers")
    anchor.close()

    return {
        "shots": shots, "roles": checks, "legacy_preview_reused": cached,
        "dense_backend": "dense-raster", "palette_report": build_report(),
    }


def _report_scenes(out, reference, theme):
    from PyQt5.QtGui import QImage

    failures = []
    reports = {}
    for group in ("t0", "sample", "extra"):
        manifest = json.loads((out / group / "manifest.json").read_text(encoding="utf-8"))
        if group == "sample" and theme == "graphite":
            failures.extend(_check_sample_roles(manifest["regions"]))
        for shot in manifest["shots"]:
            if shot["sha256"] is None:
                continue
            name = f"{group}/{shot['name']}"
            pixels = image_pixels(QImage(str(out / name)))
            components = find_components(pixels, shot) if theme == "graphite" else []
            report = {"dpr": shot["dpr"], "components": components}
            if reference is not None and (reference / name).is_file():
                other = image_pixels(QImage(str(reference / name)))
                report["comparison"] = (
                    {"changed_pixels": int(np.any(pixels != other, axis=2).sum())}
                    if pixels.shape == other.shape else
                    {"size_mismatch": [pixels.shape[:2], other.shape[:2]]})
            unexplained = [component for component in components if not component["allowed"]]
            if unexplained:
                failures.append({"scene": name, "unexplained_components": len(unexplained)})
            reports[name] = report
    return reports, failures


def _check_sample_roles(regions):
    from mf4_analyzer.ui_kit.themes.active import CONTROL_COLORS, CONTROL_ROLE_COLORS

    expected = {
        "open_button": CONTROL_ROLE_COLORS["CONTROL_OPEN_BG"],
        "open_button_fft": CONTROL_ROLE_COLORS["CONTROL_OPEN_BG"],
        "primary_button": CONTROL_ROLE_COLORS["CONTROL_PRIMARY_BG"],
        "primary_enabled": CONTROL_ROLE_COLORS["CONTROL_PRIMARY_BG"],
        "primary_disabled": CONTROL_COLORS["CONTROL_DISABLED_BG"],
        "combo_selected_item": CONTROL_ROLE_COLORS["CONTROL_ITEM_SELECTED_BG"],
    }
    failures = []
    for name, fill in expected.items():
        region = regions.get(name)
        observed = region["color"] if region else None
        if observed != fill.lower():
            failures.append({"role": name, "observed": observed, "expected": fill})
    return failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--reference-dir", type=Path)
    parser.add_argument("--cocoa", action="store_true")
    parser.add_argument("--legacy-fixture", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    out = args.output_dir.expanduser().resolve()
    _refuse_tracked_docs(out)
    out.mkdir(parents=True, exist_ok=True)
    os.environ["QT_QPA_PLATFORM"] = "cocoa" if args.cocoa else "offscreen"
    os.environ.setdefault("MPLCONFIGDIR", "/tmp")
    os.environ.setdefault("TRACELAB_THEME", "graphite")

    from PyQt5.QtWidgets import QApplication
    from scripts.capture_qss_offscreen_baseline import _disable_qt_chrome_noise, _isolate_qsettings
    from mf4_analyzer.theme_choice import active_theme_name
    from mf4_analyzer.ui_kit.fonts import setup_chinese_font
    from mf4_analyzer.ui_kit.stylesheet import load_stylesheet
    from mf4_analyzer.ui.pg_canvas.fonts import apply_global_chart_font

    with tempfile.TemporaryDirectory(prefix="tracelab-theme-coverage-") as working:
        tmp = Path(working)
        if not args.legacy_fixture:
            commands = (
                ("capture_qss_offscreen_baseline.py", out / "t0", []),
                ("probe_theme_sample.py", out / "sample", ["--cocoa"] if args.cocoa else []),
                (Path(__file__).name, tmp, ["--legacy-fixture", *(["--cocoa"] if args.cocoa else [])]),
            )
            for script, destination, flags in commands:
                env = os.environ.copy()
                if "--legacy-fixture" in flags:
                    env["TRACELAB_THEME"] = "precision_light"
                subprocess.run([sys.executable, str(REPO / "scripts" / script), "--output-dir",
                                str(destination), *flags], env=env, cwd=REPO, check=True)

        app = QApplication([])
        app.setStyle("Fusion")
        _disable_qt_chrome_noise(app)
        _isolate_qsettings(tmp)
        setup_chinese_font()
        apply_global_chart_font(app)
        load_stylesheet(app)
        if args.legacy_fixture:
            _build_legacy_project(app, out)
        else:
            extra = out / "extra"
            extra.mkdir(exist_ok=True)
            evidence = _capture_extra(app, extra, tmp)
            manifest = extra / "manifest.json"
            manifest.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
            theme = active_theme_name()
            reports, failures = _report_scenes(out, args.reference_dir, theme)
            failures.extend({"role": name, "issues": role["issues"]}
                            for name, role in evidence["roles"].items() if role["issues"])
            report = {"theme": theme, "platform": app.platformName(),
                      "font": [app.font().family(), app.font().pointSizeF()],
                      "scenes": reports, "failures": failures,
                      "legacy_preview_reused": evidence["legacy_preview_reused"]}
            path = out / "report.json"
            path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"{len(reports)} captures, {len(failures)} findings. {path}", flush=True)
    # MainWindow may own unsaved probe state and trigger a discard prompt.
    os._exit(0 if args.legacy_fixture or not failures else 1)


if __name__ == "__main__":
    main()
