"""Real-platform probe: do OS-drawn title bars follow the TraceLab theme?

Plan: docs/analyzer/plans/2026-12-14-theme-switch-feedback-and-native-frame-plan.md

Builds a real MainWindow plus a plain dialog under the production style stack,
switches to each theme through ``switch_theme`` and judges the native frame:

* Windows: grabs the screen pixels of each caption strip (between the frame
  top and the client top, middle 40% to skip icon and buttons) and measures
  mean luminance. Graphite must be dark (< 0.30). Precision Light is reported
  only: Windows may tint light captions with the user's accent color.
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


def _caption_luminance(app, widget, path):
    frame, client = widget.frameGeometry(), widget.geometry()
    height = client.top() - frame.top()
    if height <= 2:
        return None
    left = frame.left() + frame.width() * 3 // 10
    width = frame.width() * 4 // 10
    screen = widget.screen() or app.primaryScreen()
    pixmap = screen.grabWindow(0, left, frame.top() + 1, width, height - 2)
    pixmap.save(str(path))
    image = pixmap.toImage()
    total = count = 0
    for y in range(0, image.height(), 2):
        for x in range(0, image.width(), 4):
            color = image.pixelColor(x, y)
            total += 0.2126 * color.redF() + 0.7152 * color.greenF() + 0.0722 * color.blueF()
            count += 1
    return round(total / count, 3) if count else None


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
    from mf4_analyzer.ui_kit.theme_runtime import switch_theme
    from mf4_analyzer.ui_kit.themes.active import theme_id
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
    passed = True
    start_theme = theme_id()
    for name in ("graphite", "precision_light", "graphite", start_theme):
        if theme_id() != name:
            switch_theme(app, name)
        _pump(app, 0.8)
        entry = {}
        for label, widget in (("main", window), ("dialog", dialog)):
            item = {}
            if platform == "windows":
                lum = _caption_luminance(app, widget, args.out / f"{name}-{label}.png")
                item["caption_luminance"] = lum
                if name == "graphite":
                    item["pass"] = lum is not None and lum < DARK_CAPTION_MAX
            else:
                appearance = _cocoa_appearance(widget)
                item["appearance"] = appearance
                expected = "NSAppearanceNameDarkAqua" if name == "graphite" else "NSAppearanceNameAqua"
                item["pass"] = appearance == expected
            passed = passed and item.get("pass", True)
            entry[label] = item
        if platform == "cocoa":
            entry["application"] = _cocoa_appearance()
        report["themes"].setdefault(name, []).append(entry)
    report["pass"] = passed
    (args.out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    dialog.close()
    window.close()
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
