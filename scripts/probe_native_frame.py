"""Real-platform probe: do OS-drawn title bars follow the TraceLab theme?

Plan: docs/analyzer/plans/2026-12-14-theme-switch-feedback-and-native-frame-plan.md

Builds a real MainWindow plus a plain dialog under the production style stack,
switches to each theme through ``switch_theme`` and judges the native frame:

* Windows: save full title bars over ten theme changes in normal and maximized
  states. Check caption backgrounds, title and system-button contrast. Require
  the light caption to change, allowing for the user's accent color.
* macOS: reads ``effectiveAppearance`` of NSApp and of each NSWindow; Graphite
  must be DarkAqua and Precision Light Aqua, whatever the system setting.

Offscreen cannot answer either question, so the probe refuses it (exit 2).
Writes ``report.json`` and the caption PNGs to ``--out``::

    .venv/bin/python scripts/probe_native_frame.py --out .state/native-frame/<label>
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DARK_CAPTION_MAX = 0.30


def _pump(app, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)


def _caption_regions(image, dpr, main, dark):
    """Compare title and button backgrounds against the same frame's centre."""
    import numpy as np
    from scripts.probe_theme_coverage import image_pixels

    rgb = image_pixels(image)[:, :, :3]
    lum = rgb @ np.array([0.2126, 0.7152, 0.0722]) / 255
    height, width = lum.shape
    band = lum[height // 4:height * 7 // 8]
    if width < 420 * dpr or height < 12 * dpr:
        return {"pass": False, "error": "caption clipped"}
    center = float(np.median(band[:, width * 4 // 10:width * 6 // 10]))
    # The title starts next to the icon. Avoid the outer resize border. Check
    # several short spans so a stale patch needn't cover the entire title.
    title = band[:, round(32 * dpr):round(176 * dpr)]
    regions = {"title": title, "left": band[:, width // 3:width * 4 // 10],
               "right": band[:, -round(184 * dpr):-round(150 * dpr)]}
    for index, name in enumerate(("close", "maximize", "minimize") if main else ("close",)):
        middle = width - round((26 + index * 46) * dpr)
        pad = round(17 * dpr)
        regions[name] = band[:, middle - pad:middle + pad]
    checks = {}
    for name, pixels in regions.items():
        bg = float(np.median(pixels))
        contrast = float(np.max(np.abs(pixels - bg)))
        ok = abs(bg - center) < 0.15
        if name not in ("left", "right"):
            ok = ok and contrast > 0.1
        checks[name] = {"background": round(bg, 3), "contrast": round(contrast, 3),
                        "pass": ok}
    patch = max(abs(float(np.median(span)) - center) for span in np.array_split(title, 9, axis=1))
    return {"caption_luminance": round(center, 3), "regions": checks,
            "title_max_delta": round(patch, 3),
            "pass": (not dark or center < DARK_CAPTION_MAX) and patch < 0.20
                    and all(check["pass"] for check in checks.values())}


def _windows_caption(app, widget, path, main, dark):
    screen = widget.screen() or app.primaryScreen()
    # Maximized Windows frames may extend past the monitor. Only sample the
    # visible title bar. Grabbing the widget would omit the native frame.
    frame = widget.frameGeometry().intersected(screen.geometry())
    height = widget.geometry().top() - frame.top()
    if height <= 2:
        return {"pass": False, "error": "no visible title bar"}
    pixmap = screen.grabWindow(0, frame.left(), frame.top() + 1, frame.width(), height - 2)
    if pixmap.isNull() or not pixmap.save(str(path)):
        return {"pass": False, "error": "screen capture failed"}
    return _caption_regions(pixmap.toImage(), pixmap.devicePixelRatio(), main, dark)


def _windows_switches(app, window, dialog, out, report):
    from PyQt5.QtCore import QEvent, QObject
    from mf4_analyzer.ui_kit.theme_runtime import switch_theme
    from mf4_analyzer.ui_kit.themes.active import theme_id

    class PaintCount(QObject):
        paints = 0

        def eventFilter(self, obj, event):
            if event.type() == QEvent.Paint:
                self.paints += 1
            return False

    counter = PaintCount(window)
    window.installEventFilter(counter)
    report.update(build=sys.getwindowsversion().build, dpr=window.devicePixelRatioF())
    passed = True
    for state in ("normal", "maximized"):
        if state == "maximized":
            window.showMaximized()
            _pump(app, 0.8)
        previous = {}
        for step in range(10):
            name = "precision_light" if theme_id() == "graphite" else "graphite"
            focused = app.activeWindow()
            counter.paints = 0
            switch_theme(app, name)
            _pump(app, 0.8)
            entry = {"state": state, "step": step, "main_paints": counter.paints,
                     "focus_stable": focused is not None and app.activeWindow() is focused}
            passed = passed and entry["focus_stable"] and window.isMaximized() == (state == "maximized")
            for label, widget in (("main", window), ("dialog", dialog)):
                path = out / f"{state}-{step}-{name}-{label}.png"
                item = _windows_caption(app, widget, path, label == "main", name == "graphite")
                current = item.get("caption_luminance")
                if current is not None and label in previous:
                    delta = current - previous[label]
                    item["theme_delta"] = round(delta, 3)
                    item["pass"] &= delta > 0.10 if name == "precision_light" else delta < -0.10
                if current is not None:
                    previous[label] = current
                passed = passed and item["pass"]
                entry[label] = item
            report["themes"].setdefault(name, []).append(entry)
    return passed


def _cocoa_appearance(widget=None):
    from mf4_analyzer.qt_panel_cocoa import _runtime, _send

    def name(appearance):
        if not appearance:
            return None
        return ctypes.c_char_p(_send(_send(appearance, "name"), "UTF8String")).value.decode()

    if widget is None:
        target = _send(_runtime().objc_getClass(b"NSApplication"), "sharedApplication")
    else:
        target = _send(int(widget.winId()), "window")
    return name(_send(target, "effectiveAppearance"))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        print("probe_native_frame: offscreen has no native frame; run on Windows or macOS")
        return 2

    from scripts.probe_ui_chrome import _make_app

    app = _make_app()
    platform = app.platformName()
    if platform not in ("windows", "cocoa"):
        print(f"probe_native_frame: platform {platform!r} is not judged")
        return 2
    from PyQt5.QtWidgets import QDialog, QLabel, QVBoxLayout

    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui_kit.motion import POLICY_OFF
    from scripts.capture_qss_offscreen_baseline import _isolate_qsettings

    _isolate_qsettings(Path(tempfile.mkdtemp(prefix="tracelab-native-frame-")))
    args.out.mkdir(parents=True, exist_ok=True)
    window = MainWindow()
    window.toolbar.set_motion_policy(POLICY_OFF)
    window.resize(1200, 760)
    window.move(60, 60)
    window.show()
    dialog = QDialog(window)
    dialog.setWindowTitle("移除最后的数据来源")
    QVBoxLayout(dialog).addWidget(QLabel("native frame probe"))
    dialog.resize(520, 260)
    dialog.show()
    dialog.move(window.frameGeometry().center() - dialog.rect().center())
    _pump(app, 1.0)

    report = {"generated": datetime.now().isoformat(timespec="seconds"),
              "platform": platform, "themes": {}}
    if platform == "windows":
        passed = _windows_switches(app, window, dialog, args.out, report)
    else:
        passed = _cocoa_switches(app, window, dialog, report)
    report["pass"] = passed
    (args.out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    dialog.close()
    window.close()
    return 0 if passed else 1


def _cocoa_switches(app, window, dialog, report):
    from mf4_analyzer.ui_kit.theme_runtime import switch_theme
    from mf4_analyzer.ui_kit.themes.active import theme_id

    passed = True
    for name in ("graphite", "precision_light", "graphite", theme_id()):
        if theme_id() != name:
            switch_theme(app, name)
        _pump(app, 0.8)
        entry = {}
        for label, widget in (("main", window), ("dialog", dialog)):
            appearance = _cocoa_appearance(widget)
            expected = "NSAppearanceNameDarkAqua" if name == "graphite" else "NSAppearanceNameAqua"
            entry[label] = {"appearance": appearance, "pass": appearance == expected}
            passed = passed and entry[label]["pass"]
        entry["application"] = _cocoa_appearance()
        report["themes"].setdefault(name, []).append(entry)
    return passed


if __name__ == "__main__":
    sys.exit(main())
