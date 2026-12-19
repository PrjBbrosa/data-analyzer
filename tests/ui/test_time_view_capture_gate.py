"""Only the guarded time View capture and two range-only hooks may use the bridge."""
import ast
from pathlib import Path
from textwrap import indent

import pytest

pytestmark = pytest.mark.static_source
_MAIN_WINDOW = Path(__file__).resolve().parents[2] / "mf4_analyzer/ui/main_window"
_WRITES = {"capture_controls_into", "capture_canvas_ranges_into", "capture_into"}
# Shrink only. Pin the file and lexical scope so a namesake in another mixin
# (or a nested callback that runs after the guard) cannot inherit permission.
_ALLOWED = {
    ("_view_mixin.py", "ViewMixin", "_capture_time_view", "capture_controls_into"),
    ("_view_mixin.py", "ViewMixin", "_capture_time_view", "capture_canvas_ranges_into"),
    ("_view_mixin.py", "ViewMixin", "_capture_canvas_ranges_for_bound_view", "capture_canvas_ranges_into"),
    ("_view_mixin.py", "ViewMixin", "_on_canvas_chart_options_applied", "capture_canvas_ranges_into"),
}


def _references(filename, source):
    """Check references, including alias creation before any indirect call."""
    def walk(node, scope):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = (*scope, node.name)
        elif isinstance(node, ast.Lambda):
            scope = (*scope, "<lambda>")
        if isinstance(node, ast.Attribute) and node.attr in _WRITES:
            yield (*scope, node.attr)
        if isinstance(node, ast.Name) and node.id in _WRITES:
            yield (*scope, node.id)
        if isinstance(node, ast.ImportFrom):
            bridge = (node.module or "").split(".")[-1] == "view_bridge"
            for alias in node.names:
                if alias.name in _WRITES or (bridge and alias.name == "*"):
                    yield (*scope, alias.name)
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "getattr" and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant) and node.args[1].value in _WRITES):
            yield (*scope, node.args[1].value)
        for child in ast.iter_child_nodes(node):
            yield from walk(child, scope)

    yield from walk(ast.parse(source, filename=filename), (filename,))


def test_time_view_write_sites_only_shrink():
    actual = [
        site for path in sorted(_MAIN_WINDOW.glob("*.py"))
        for site in _references(path.name, path.read_text(encoding="utf-8"))
    ]
    # A removed site must also retire its permission. Duplicate calls count.
    assert sorted(actual) == sorted(_ALLOWED)


@pytest.mark.parametrize("code", [
    "self._view_bridge.capture_controls_into(state, self, canvas)",
    "bridge.capture_canvas_ranges_into(state, canvas)",
    "bridge.capture_into(state, self)",
    "from ..view_bridge import capture_into\ncapture_into(state, self)",
    "from ..view_bridge import capture_controls_into as write\nwrite(state, self, canvas)",
    "from .. import view_bridge as b\nwrite = b.capture_into\nwrite(state, self)",
    "getattr(bridge, 'capture_into')(state, self)",
])
def test_bypass_is_reported_even_in_a_namesake_method(code):
    source = "class ViewMixin:\n    def _capture_time_view(self):\n" + indent(code, "        ")
    assert set(_references("window.py", source)) - _ALLOWED
