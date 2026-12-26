"""Behavior tests for ``mf4_analyzer.qt_panel_style`` fonts."""
from __future__ import annotations

import ast
from pathlib import Path

from PyQt5.QtGui import QFont

from mf4_analyzer import qt_panel_style as style


REPO_ROOT = Path(__file__).resolve().parents[2]


def test_module_import_avoids_heavy_deps():
    """Top-level import must stay stdlib-only; PyQt/ctypes stay function-local."""
    src = REPO_ROOT / "mf4_analyzer" / "qt_panel_style.py"
    tree = ast.parse(src.read_text(encoding="utf-8"))
    top_level = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            top_level.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            top_level.append(node.module)
    assert set(top_level) <= {"sys", "typing", "__future__"}
    forbidden_prefixes = (
        "PyQt5",
        "numpy",
        "pandas",
        "pyqtgraph",
        "mf4_analyzer.ui",
        "mf4_analyzer.ui_kit",
        "ctypes",
        "winreg",
    )
    for name in top_level:
        for prefix in forbidden_prefixes:
            assert name != prefix and not name.startswith(prefix + "."), name


def test_panel_font_roles_regular_and_bold(qapp):
    del qapp
    style.reset_panel_font_family_cache()
    family = style.resolve_panel_font_family()
    assert family

    body = style.panel_font(style.FONT_ROLE_BODY, pixel_size=13)
    bold = style.panel_font(style.FONT_ROLE_EMPHASIS, pixel_size=13, bold=True)
    assert body.pixelSize() == 13
    assert bold.pixelSize() == 13
    assert not body.bold()
    assert body.weight() <= QFont.Normal
    assert bold.bold() or bold.weight() >= QFont.DemiBold
    # Same family strategy for mixed CJK/ASCII body text.
    assert body.family() == family or body.families()
    metrics = style.panel_font_metrics(style.FONT_ROLE_BODY, pixel_size=13)
    assert metrics.horizontalAdvance("Home Pn 12") > 0
    assert metrics.horizontalAdvance("启动面板") > 0
