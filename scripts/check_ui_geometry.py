"""Capture native Qt widget geometry and compare two complete scene sets.

    python scripts/check_ui_geometry.py capture --out .state/ui-polish/M0/before
    python scripts/check_ui_geometry.py compare BEFORE AFTER [--allow rules.json]

Geometry is in logical pixels relative to the photographed widget. Each path
segment counts siblings of the same Python class and object name from zero.
Use --offscreen for drafts only. See ui_geometry_compare for rule syntax.
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from itertools import product
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from urllib.parse import quote

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import capture_qss_offscreen_baseline as baseline

THEMES = ("precision_light", "graphite")
SIZES = ("1100x760", "1440x900", "2200x1200")


def widget_rects(root) -> dict[str, list[int]]:
    """Record every visible widget in this window, including scrolled content."""
    from PyQt5.QtCore import QPoint
    from PyQt5.QtWidgets import QWidget

    rects = {}

    def key(widget):
        return f"{type(widget).__name__}#{quote(widget.objectName(), safe='-_.')}"

    def visit(widget, path):
        origin = widget.mapTo(root, QPoint())
        rects[path] = [origin.x(), origin.y(), widget.width(), widget.height()]
        counts = Counter()
        for child in widget.children():
            if not isinstance(child, QWidget) or child.isWindow():
                continue
            name = key(child)
            index = counts[name]
            counts[name] += 1
            if child.isVisible():
                visit(child, f"{path}/{name}[{index}]")

    if root.isVisible():
        visit(root, key(root) + "[0]")
    return rects


def _block_input(app):
    from PyQt5.QtCore import QEvent, QObject

    blocked = {
        QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseMove,
        QEvent.MouseButtonDblClick, QEvent.Wheel, QEvent.ContextMenu,
        QEvent.KeyPress, QEvent.KeyRelease, QEvent.Shortcut, QEvent.ShortcutOverride,
        QEvent.HoverEnter, QEvent.HoverLeave, QEvent.HoverMove, QEvent.ToolTip,
        QEvent.Enter, QEvent.Leave, QEvent.InputMethod, QEvent.NativeGesture,
    }

    class BlockInput(QObject):
        def eventFilter(self, obj, event):
            return event.type() in blocked

    blocker = BlockInput(app)
    app.installEventFilter(blocker)
    return blocker


def _shared_scenes(app, size, capture):
    from mf4_analyzer.acquisition_ui.widgets.left_pane import LeftPane
    from scripts.probe_ultraview_refined_ui import build_page

    page = build_page()
    pane = LeftPane()
    for name, widget in (("ultraview", page), ("cockpit-left", pane)):
        try:
            widget.resize(*size)
            widget.show()
            baseline._pump(app)
            if widget is page:
                page.zoom_fit()
            capture(name, widget)
        finally:
            widget.close()
            widget.deleteLater()


def _capture_group(out, theme, dimensions, tmp):
    from scripts.probe_analysis_stability import _app

    # _app redirects native two-string QSettings constructors before UI imports.
    app = _app(tmp)
    baseline._isolate_qsettings(tmp)
    baseline._disable_qt_chrome_noise(app)
    app.setCursorFlashTime(0)
    app.setQuitOnLastWindowClosed(False)
    blocker = _block_input(app)

    from PyQt5.QtCore import QEvent
    from mf4_analyzer.theme_choice import active_theme_name
    from scripts.ui_geometry_scenes import capture_scenes

    if active_theme_name() != theme:
        raise RuntimeError(f"expected {theme}, got {active_theme_name()}")
    platform = app.platformName()
    draft = platform in ("offscreen", "minimal", "minimalegl")
    group = f"{theme}-{dimensions}"
    folder = out / group
    folder.mkdir(parents=True, exist_ok=True)
    scenes = {}

    def capture(name, widget):
        baseline._pump(app)
        baseline._stop_timers_and_animations(widget)
        baseline._pump(app)
        shot = widget.grab()
        rects = widget_rects(widget)
        key = f"{group}/{name}"
        path = folder / f"{name}.png"
        if not rects or key in scenes or shot.isNull() or not shot.save(str(path)):
            raise RuntimeError(f"missing, duplicate or unwritable scene {key}")
        scenes[key] = dict(png=path.relative_to(out).as_posix(), widgets=rects,
                           dpr=shot.devicePixelRatio())

    size = tuple(map(int, dimensions.split("x")))
    capture_scenes(app, tmp, size, capture)
    _shared_scenes(app, size, capture)
    app.sendPostedEvents(None, QEvent.DeferredDelete)
    app.removeEventFilter(blocker)
    return dict(platform=platform, draft=draft, scenes=scenes)


def _capture_all(out, offscreen):
    manifest = out / "manifest.json"
    if manifest.exists():
        raise ValueError(f"{manifest} already exists, use a fresh directory")
    out.mkdir(parents=True, exist_ok=True)

    def run_group(pair):
        theme, size = pair
        env = dict(os.environ, TRACELAB_THEME=theme)
        if offscreen:
            env["QT_QPA_PLATFORM"] = "offscreen"
        command = [sys.executable, __file__, "_group", "--out", str(out), theme, size]
        subprocess.run(command, env=env, check=True, timeout=180)
        path = out / f"{theme}-{size}" / "group.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["draft"] != offscreen:
            raise ValueError("unexpected Qt platform, use --offscreen for drafts")
        print(f"{theme} {size} {data['platform']}: {len(data['scenes'])} scenes", flush=True)
        return data

    with ThreadPoolExecutor(max_workers=2) as pool:
        groups = list(pool.map(run_group, product(THEMES, SIZES)))
    platforms = {g["platform"] for g in groups}
    names = [{key.split("/", 1)[1] for key in g["scenes"]} for g in groups]
    if len(platforms) != 1 or not names[0] or any(n != names[0] for n in names):
        raise ValueError("inconsistent platforms or scenes")
    scenes = {k: v for g in groups for k, v in g["scenes"].items()}
    data = dict(platform=platforms.pop(), draft=offscreen, git=baseline._git_meta(), scenes=scenes)
    manifest.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    print(f"{len(scenes)} scenes: {manifest}", "只能当草稿" if offscreen else "")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    capture = commands.add_parser("capture")
    capture.add_argument("--out", required=True, type=Path)
    capture.add_argument("--offscreen", action="store_true")
    worker = commands.add_parser("_group")
    worker.add_argument("--out", required=True, type=Path)
    worker.add_argument("theme", choices=THEMES)
    worker.add_argument("size", choices=SIZES)
    compare_parser = commands.add_parser("compare")
    compare_parser.add_argument("before", type=Path)
    compare_parser.add_argument("after", type=Path)
    compare_parser.add_argument("--allow", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "compare":
            from scripts.ui_geometry_compare import compare

            return compare(args.before, args.after, args.allow)
        out = args.out.expanduser().resolve()
        baseline._refuse_tracked_docs(out)
        if args.command == "capture":
            _capture_all(out, args.offscreen)
        else:
            with tempfile.TemporaryDirectory() as tmp:
                data = _capture_group(out, args.theme, args.size, Path(tmp))
                path = out / f"{args.theme}-{args.size}" / "group.json"
                path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
