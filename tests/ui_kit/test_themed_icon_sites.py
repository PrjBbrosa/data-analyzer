"""Icons built from theme colors must rebuild when the theme changes.

An icon factory call that bakes a color at construction keeps the old theme
after a hot switch (2026-12-14: chart toolbar, search field and UltraView card
icons stayed Precision Light on Graphite). A call site is live when it is the
argument of ``themed_icon(...)``, sits in a function handed to ``themed_icon``
(directly or through ``partial``) or in a ``refresh_theme`` method, or is an
``Icons.<name>()`` call without a color (``Icons`` wraps those itself).
Everything else is listed in ``BAKED`` with a reason, and the list only
shrinks.
"""
import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2] / "mf4_analyzer"
SKIPPED_PARTS = {"themes", "batch_render_qt"}
SKIPPED_FILES = {"ui_kit/icons.py", "ui_kit/themed_icon.py"}
REFRESH_METHODS = {"refresh_theme", "_refresh_theme"}

# path:enclosing function -> reason. Pixmap snapshots are refreshed by their
# owner; the rest are rebuilt on every state change that can follow a switch.
BAKED = {
    "ui/widgets/import_diagnostics.py:__init__":
        "modal dialog; the theme button is unreachable while it is open",
    "ui/widgets/import_notice.py:_paint_tone_icon":
        "pixmap the fold animation lifts off; ImportNoticeCard.refresh_theme repaints it",
}


def _icon_call(node):
    name = ast.unparse(node.func)
    if name in {"qta.icon", "qtawesome.icon"}:
        return True
    if name.startswith("Icons."):
        colored = node.args or any(keyword.arg == "color" for keyword in node.keywords)
        return bool(colored)
    return False


def _themed_factories(tree):
    """Names of functions handed to ``themed_icon`` directly or via ``partial``."""
    names = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and ast.unparse(node.func) == "themed_icon" and node.args):
            continue
        factory = node.args[0]
        if isinstance(factory, ast.Call) and ast.unparse(factory.func) == "partial" and factory.args:
            factory = factory.args[0]
        if isinstance(factory, ast.Name):
            names.add(factory.id)
        elif isinstance(factory, ast.Attribute):
            names.add(factory.attr)
    return names


def _baked_sites():
    for path in sorted(PACKAGE.rglob("*.py")):
        relative = path.relative_to(PACKAGE).as_posix()
        if relative in SKIPPED_FILES or SKIPPED_PARTS & set(path.relative_to(PACKAGE).parts):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        factories = _themed_factories(tree)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and _icon_call(node)):
                continue
            current, live, function = node, False, "<module>"
            while current in parents:
                current = parents[current]
                if isinstance(current, ast.Call) and ast.unparse(current.func) == "themed_icon":
                    live = True
                if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if function == "<module>":
                        function = current.name
                    if current.name in REFRESH_METHODS or current.name in factories:
                        live = True
            if not live:
                yield f"{relative}:{function}", node.lineno


def test_theme_colored_icons_rebuild_on_theme_change():
    found = {}
    for key, line in _baked_sites():
        found.setdefault(key, []).append(line)
    unexpected = {key: lines for key, lines in found.items() if key not in BAKED}
    assert not unexpected, (
        "wrap the factory in themed_icon(...) so the colors are read at paint time: "
        f"{unexpected}"
    )
    resolved = set(BAKED) - set(found)
    assert not resolved, f"remove resolved entries from BAKED: {sorted(resolved)}"


_PROBE = """
import sys
from PyQt5.QtWidgets import QApplication
from PyQt5.QtGui import QIcon, QColor
app = QApplication([])
import qtawesome as qta
from mf4_analyzer.ui_kit.icons import Icons
from mf4_analyzer.ui_kit.themed_icon import themed_icon
from mf4_analyzer.ui_kit.themes import active
from mf4_analyzer import theme_choice

def ink(icon, mode=QIcon.Normal):
    image = icon.pixmap(32, 32, mode).toImage()
    best = None
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            if color.alpha() > 200 and (best is None or color.alpha() > best.alpha()):
                best = color
    return best.name()

plain = Icons.search()
colored = themed_icon(lambda: qta.icon("mdi.eraser", color=active.WORKSPACE_COLORS["WORKSPACE_CHART_TOOL_ICON"]))
eye = Icons.eye_open()
close = Icons.close_file()
focused = Icons.close_file(active=True)

def snapshot():
    normal = ink(close)
    hover = ink(close, QIcon.Active)
    assert normal == QColor(active.CONTROL_ICON_COLORS["ICON_CLOSE_QUIET"]).name()
    assert hover == QColor(active.CONTROL_ICON_COLORS["ICON_CLOSE_ACTIVE"]).name()
    assert hover == ink(focused) != normal
    return ink(plain), ink(colored), normal, hover, ink(eye)

before = snapshot()
assert before[2:] == ("#a3aebb", "#c0392b", "#3a4a5e")
active._load("graphite"); theme_choice.set_current_theme("graphite")
after = snapshot()
assert after[-1] == active.SURFACE_COLORS["SURFACE_CAPTION_TEXT"].lower()
active._load("precision_light"); theme_choice.set_current_theme("precision_light")
again = snapshot()
assert all(a != b for a, b in zip(before, after)), (before, after)
assert again == before, (before, again)
"""


def _run_probe(source, tmp_path):
    import os
    import subprocess
    import sys

    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", TRACELAB_THEME="precision_light",
               PYTHONPATH=str(PACKAGE.parent))
    result = subprocess.run([sys.executable, "-c", source], env=env, cwd=tmp_path,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


def test_themed_icons_repaint_in_the_new_theme(tmp_path):
    _run_probe(_PROBE, tmp_path)


_DISABLED_PROBE = """
from PyQt5.QtCore import QSize
from PyQt5.QtGui import QColor, QIcon, QPalette
from PyQt5.QtWidgets import QApplication
app = QApplication([])
app.setStyle("Fusion")
from mf4_analyzer.ui_kit import load_stylesheet
from mf4_analyzer.ui_kit.themed_icon import themed_qta
from mf4_analyzer.ui_kit.themes import active
load_stylesheet(app)
# What macOS still reports while a Graphite window turns light.
palette = QPalette(app.palette())
palette.setColor(QPalette.Disabled, QPalette.Text, QColor(255, 255, 255, 63))
app.setPalette(palette)
icon = themed_qta("mdi.tune-vertical", lambda: active.WORKSPACE_COLORS["WORKSPACE_CHART_TOOL_ICON"])
image = icon.pixmap(QSize(32, 32), QIcon.Disabled).toImage()
inks = [image.pixelColor(x, y) for x in range(image.width()) for y in range(image.height())]
ink = max(inks, key=lambda color: color.alpha())
expected = QColor(active.SURFACE_COLORS["SURFACE_DISABLED_TEXT"])
assert ink.getRgb() == expected.getRgb(), (ink.name(QColor.HexArgb), expected.name())
"""


def test_disabled_glyph_ignores_a_stale_dark_palette(tmp_path):
    _run_probe(_DISABLED_PROBE, tmp_path)
