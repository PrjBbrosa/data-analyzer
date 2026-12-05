"""The cursor controller delegates grid searches to cursor_sampling."""

import ast
from pathlib import Path


def test_cursor_has_no_local_grid_search_or_interpolation():
    source = Path(__file__).resolve().parents[2] / "mf4_analyzer/ui/pg_canvas/cursor.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    forbidden = {"searchsorted", "_interp_cursor_value"}
    calls = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", None))
            if name in forbidden:
                calls.append((node.lineno, name))
    assert not calls
