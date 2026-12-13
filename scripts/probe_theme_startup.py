"""Run the Analyzer and standalone Cockpit GUI entry points with isolated preferences."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

LIGHT = "precision_light"
DARK = "graphite"
EXPECTED_PANEL = {
    "analyzer": {LIGHT: "#fbfcff", DARK: "#313235"},
    "cockpit": {LIGHT: "#ffffff", DARK: "#2d2e31"},
}


def _isolated_settings(path):
    from PyQt5 import QtCore

    real_settings = QtCore.QSettings

    class IsolatedSettings(real_settings):
        def __init__(self, *args):
            if len(args) == 2 and args[1] == real_settings.IniFormat:
                super().__init__(*args)
            else:
                super().__init__(str(path), real_settings.IniFormat)

    QtCore.QSettings = IsolatedSettings


def _child(args):
    _isolated_settings(args.preferences)
    from PyQt5.QtCore import QPoint, QTimer
    from PyQt5.QtWidgets import QApplication, QLabel, QMainWindow, QToolButton, QWidget

    original_exec = QApplication.exec_

    def run_event_loop(*_):
        app = QApplication.instance()
        deadline = time.monotonic() + 20

        def capture():
            from mf4_analyzer.theme_choice import active_theme_name, read_theme_preference
            from mf4_analyzer.ui_kit.themes.active import THEME_ID

            windows = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
            if not windows:
                if time.monotonic() >= deadline:
                    app.exit(2)
                else:
                    QTimer.singleShot(35, capture)
                return
            window, = windows
            name = "surfaceTopBar" if args.entry == "analyzer" else "cockpitToolbarBand"
            band = window.findChild(QWidget, name)
            image = band.grab().toImage()
            # Use the dominant fill in the inner toolbar center, avoiding
            # rounded corners and borders. Sample the actual painted widget.
            dpr = image.devicePixelRatio()
            y = round(6 * dpr)
            fill = Counter(image.pixelColor(x, y).name()
                           for x in range(image.width() // 4, 3 * image.width() // 4)).most_common(1)[0][0]
            report = {"theme": THEME_ID, "platform": app.platformName(), "dpr": dpr,
                      "panel_pixel": fill, "saved_before": read_theme_preference()}
            if args.selection:
                button = window.findChild(QToolButton, "surfaceAppearanceSettings")
                menu = button.menu()
                action = next(a for a in menu.actions() if a.data() == args.selection)
                before = app.styleSheet()
                action.trigger()
                report.update(saved_after=read_theme_preference(), same_sheet=before == app.styleSheet(),
                              same_theme=THEME_ID == active_theme_name(),
                              summary=menu.findChild(QLabel, "appearanceThemeSummary").text().splitlines())
                menu.popup(button.mapToGlobal(QPoint(0, 0)))
                app.processEvents()
                menu_path = args.output_dir / f"{args.case}-menu.png"
                if not menu.isVisible() or not menu.grab().save(str(menu_path)):
                    app.exit(3)
                    return
                menu.hide()
            output = args.output_dir
            capture_path = output / f"{args.case}-{args.entry}.png"
            if not window.grab().save(str(capture_path)):
                app.exit(3)
                return
            (output / f"{args.case}-{args.entry}.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            app.quit()

        QTimer.singleShot(0, capture)
        return original_exec()

    QApplication.exec_ = staticmethod(run_event_loop)
    sys.argv = [sys.argv[0]]
    if args.entry == "analyzer":
        from mf4_analyzer.app import main
        main()
    else:
        from mf4_analyzer.acquisition_ui.__main__ import main
        return main(["--demo"])


def _matrix(args):
    from PyQt5.QtCore import QSettings
    from mf4_analyzer.theme_choice import SETTINGS_KEY

    cases = (
        ("default", None, LIGHT, None),
        ("save-graphite", None, LIGHT, DARK),
        ("graphite-restart", None, DARK, None),
        ("environment-override", LIGHT, LIGHT, None),
        ("invalid-env-keeps-graphite", "invalid", DARK, None),
        ("save-light", None, DARK, LIGHT),
        ("light-restart", None, LIGHT, None),
        ("invalid-saved", None, LIGHT, None),
    )
    results = []
    args.output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tracelab-theme-startup-") as tmp:
        prefs = Path(tmp) / "tracelab.ini"
        env = dict(os.environ, TRACELAB_STARTUP_SPLASH="0")
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
        for case, override, expected, selection in cases:
            if case == "invalid-saved":
                settings = QSettings(str(prefs), QSettings.IniFormat)
                settings.setValue(SETTINGS_KEY, "invalid")
                settings.sync()
            if override is None:
                env.pop("TRACELAB_THEME", None)
            else:
                env["TRACELAB_THEME"] = override
            entries = ("analyzer",) if selection else ("analyzer", "cockpit")
            for entry in entries:
                command = [sys.executable, str(Path(__file__).resolve()), "--output-dir", str(args.output_dir),
                           "--preferences", str(prefs), "--entry", entry, "--case", case]
                if selection:
                    command.extend(("--selection", selection))
                log = args.output_dir / f"{case}-{entry}.log"
                with log.open("w", encoding="utf-8") as handle:
                    subprocess.run(command, cwd=REPO, env=env, stdout=handle,
                                   stderr=subprocess.STDOUT, check=True, timeout=60)
                data = json.loads((args.output_dir / f"{case}-{entry}.json").read_text(encoding="utf-8"))
                assert data["theme"] == expected, (case, entry, data)
                assert data["panel_pixel"] == EXPECTED_PANEL[entry][expected], (case, entry, data)
                if selection:
                    assert data["saved_after"] == selection and data["same_sheet"] and data["same_theme"], data
                results.append({"case": case, "entry": entry, **data})
    (args.output_dir / "report.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(results)} GUI startup checks passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--preferences", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--entry", choices=("analyzer", "cockpit"), help=argparse.SUPPRESS)
    parser.add_argument("--case", help=argparse.SUPPRESS)
    parser.add_argument("--selection", choices=(LIGHT, DARK), help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.output_dir = args.output_dir.resolve()
    if args.entry:
        return _child(args)
    return _matrix(args)


if __name__ == "__main__":
    raise SystemExit(main())
