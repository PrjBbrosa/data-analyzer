"""Only the guarded time View capture and two range-only hooks may use the bridge.

The callers of that guarded capture are frozen too. Each one reads the controls
back over the saved View, so a new caller is a new way to overwrite it.
"""
import ast
from collections import Counter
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

_ENTRIES = {"_capture_time_view", "_capture_focused_view", "_capture_current_view"}
_VIEW = ("_view_mixin.py", "ViewMixin")
_WINDOW = ("window.py", "MainWindow")
_SCOPE = ("_channel_scope_mixin.py", "ChannelScopeMixin")
_PROJECT = ("_project_io_mixin.py", "ProjectIOMixin")
# Shrink only, like the write sites above.
_ENTRY_CALLERS = Counter({
    (*_SCOPE, "_apply_selected_channel_config", "_capture_focused_view"): 1,
    (*_SCOPE, "_detach_files_from_focused_view", "_capture_focused_view"): 1,
    (*_PROJECT, "_snapshot_focused_view_readonly", "_capture_time_view"): 1,
    (*_PROJECT, "save_project", "_capture_focused_view"): 1,
    (*_VIEW, "_capture_current_view", "_capture_focused_view"): 1,
    (*_VIEW, "_capture_focused_view", "_capture_time_view"): 1,
    (*_VIEW, "_capture_range_change_into_view", "_capture_time_view"): 1,
    (*_VIEW, "_delete_time_view", "_capture_current_view"): 1,
    (*_VIEW, "_on_view_clear_split", "_capture_focused_view"): 1,
    (*_VIEW, "_on_view_close_others", "_capture_current_view"): 1,
    (*_VIEW, "_on_view_duplicate", "_capture_current_view"): 1,
    (*_VIEW, "_on_view_new", "_capture_current_view"): 1,
    (*_VIEW, "_on_view_split", "_capture_focused_view"): 1,
    (*_VIEW, "_replot_secondary_preserving_xlim", "_capture_time_view"): 1,
    (*_VIEW, "_switch_view", "_capture_focused_view"): 1,
    (*_VIEW, "_time_render_scope", "_capture_time_view"): 1,
    (*_WINDOW, "_apply_channel_edits", "_capture_focused_view"): 1,
    (*_WINDOW, "_ch_changed", "_capture_time_view"): 1,
    (*_WINDOW, "_on_chart_focus_changed", "_capture_focused_view"): 1,
    (*_WINDOW, "_on_mode_changed", "_capture_focused_view"): 1,
    (*_WINDOW, "_on_plot_mode_changed", "_capture_time_view"): 1,
    (*_WINDOW, "_on_primary_channel_requested", "_capture_focused_view"): 1,
    (*_WINDOW, "_on_time_channel_visibility_changed", "_capture_time_view"): 2,
    (*_WINDOW, "_update_all_tick_density_pair", "_capture_time_view"): 1,
    (*_WINDOW, "apply_time_xaxis_spec", "_capture_time_view"): 1,
    ("wwt_import_coordinator.py", "WwtImportCoordinator", "offer_layout", "_capture_current_view"): 1,
})


def _references(filename, source, names=_WRITES):
    """Check references, including alias creation before any indirect call."""
    def walk(node, scope):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = (*scope, node.name)
        elif isinstance(node, ast.Lambda):
            scope = (*scope, "<lambda>")
        if isinstance(node, ast.Attribute) and node.attr in names:
            yield (*scope, node.attr)
        if isinstance(node, ast.Name) and node.id in names:
            yield (*scope, node.id)
        if isinstance(node, ast.ImportFrom):
            bridge = (node.module or "").split(".")[-1] == "view_bridge"
            for alias in node.names:
                if alias.name in names or (bridge and alias.name == "*"):
                    yield (*scope, alias.name)
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "getattr" and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant) and node.args[1].value in names):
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


def test_time_view_capture_callers_only_shrink():
    actual = Counter(
        site for path in sorted(_MAIN_WINDOW.rglob("*.py"))
        for site in _references(
            path.relative_to(_MAIN_WINDOW).as_posix(),
            path.read_text(encoding="utf-8"), _ENTRIES,
        )
    )
    assert actual == _ENTRY_CALLERS


def test_deferred_capture_lookup_is_reported():
    source = "def later(window):\n    getattr(window, '_capture_current_view', None)()\n"
    assert set(_references("other.py", source, _ENTRIES)) - set(_ENTRY_CALLERS)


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
