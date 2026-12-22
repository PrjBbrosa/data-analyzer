"""Analysis capture boundaries, including aliases taken before a deferred call."""
import ast
from collections import Counter
from pathlib import Path
from textwrap import indent

import pytest

pytestmark = pytest.mark.static_source
_ROOT = Path(__file__).resolve().parents[2] / "mf4_analyzer/ui/main_window"
_ENTRY = "_capture_active_analysis_view"
_READ_BACK = "_read_back_active_analysis_view"
_SOURCES = "_capture_analysis_sources"
_RANGE = "_capture_analysis_time_range"
_VIEWPORTS = "_capture_analysis_xy_viewports"
_FRF = "_capture_frf_canvas_ranges"
_CURSOR = "_capture_frequency_cursor_controls"
_OVERLAY = "_capture_analysis_overlay"
_FRF_SOURCES = "_capture_frf_sources"
_PARAMS = "capture_params_to_state"
_WRITES = {_ENTRY, _READ_BACK, _SOURCES, _RANGE, _VIEWPORTS, _FRF, _CURSOR, _OVERLAY, _FRF_SOURCES,
           _PARAMS}

# Freeze counts as well as locations. Removing a call retires its permission.
_MIXIN = ("_analysis_mixin.py", "AnalysisMixin")
_ACTIVE_CALLERS = [
    (*_MIXIN, name) for name in (
        "_on_analysis_switch", "_on_analysis_new", "_on_analysis_delete",
        "_on_analysis_close_others", "_on_analysis_duplicate", "_on_cross_view_compare",
        "close_comparison", "_on_analysis_split", "open_comparison", "open_comparison",
        "_on_analysis_view_switched",
    )
] + [
    ("_frf_mixin.py", "FrfMixin", "do_frf"),
    ("_fft_mixin.py", "FFTMixin", "do_fft"),
    ("_order_mixin.py", "OrderMixin", "do_order_time"),
    ("_fft_time_mixin.py", "FFTTimeMixin", "do_fft_time"),
    ("heatmap_selection.py", "HeatmapSelection", "_prepare"),
    ("window.py", "MainWindow", "_on_mode_changed"),
    ("_project_io_mixin.py", "ProjectIOMixin", "save_project"),
    ("_channel_scope_mixin.py", "ChannelScopeMixin", "_detach_files_from_active_analysis_view"),
]
# These still copy the parameter controls onto the View before capturing it.
_READ_BACK_CALLERS = {
    "_on_analysis_switch", "_on_analysis_new", "_on_analysis_view_switched", "_on_mode_changed",
    "save_project",
    "do_frf", "do_fft", "do_order_time", "do_fft_time", "_prepare",
    "_on_analysis_delete", "_on_analysis_close_others", "_on_analysis_duplicate",
    "_on_cross_view_compare", "open_comparison", "close_comparison", "_on_analysis_split",
    "_detach_files_from_active_analysis_view",
}
_ALLOWED = Counter(
    (*caller, _READ_BACK if caller[-1] in _READ_BACK_CALLERS else _ENTRY)
    for caller in _ACTIVE_CALLERS
)
_ALLOWED.update([(*_MIXIN, _READ_BACK, _ENTRY)])
_ALLOWED.update([
    (*_MIXIN, _ENTRY, method)
    for method in (_SOURCES, _RANGE, _VIEWPORTS, _FRF, _CURSOR, _OVERLAY)
])
_ALLOWED.update([(*_MIXIN, _SOURCES, _FRF_SOURCES)])
# Four existing exceptions: the outgoing peer and pane must be captured before
# focus moves. A live source edit and FFT entry only commit the source role.
_ALLOWED.update([
    (*_MIXIN, "focus_comparison", method)
    for method in (_SOURCES, _RANGE, _VIEWPORTS, _FRF, _OVERLAY)
])
_ALLOWED.update([
    (*_MIXIN, "_on_analysis_focus_changed", _SOURCES),
    (*_MIXIN, "_on_analysis_focus_changed", _RANGE),
    (*_MIXIN, "_commit_live_analysis_sources", _SOURCES),
    ("window.py", "MainWindow", "_enter_fft_mode", _SOURCES),
])
# Reading the controls back over saved parameters: two captures and two preset
# commits, each an import plus one call.
_ALLOWED.update({
    (*_MIXIN, _READ_BACK, _PARAMS): 2,
    (*_MIXIN, "focus_comparison", _PARAMS): 2,
    (*_MIXIN, "_on_preset_committed", _PARAMS): 1,
    (*_MIXIN, "_on_preset_committed", "sync", _PARAMS): 1,
    ("analysis_context.py", "AnalysisContext", "sync_committed_preset", _PARAMS): 2,
})


def _references(path, source):
    def walk(node, scope):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = (*scope, node.name)
        elif isinstance(node, ast.Lambda):
            scope = (*scope, "<lambda>")
        if isinstance(node, ast.Attribute) and node.attr in _WRITES:
            yield (*scope, node.attr)
        if isinstance(node, (ast.Name, ast.alias)):
            name = node.id if isinstance(node, ast.Name) else node.name
            if name in _WRITES:
                yield (*scope, name)
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "getattr" and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant) and node.args[1].value in _WRITES):
            yield (*scope, node.args[1].value)
        for child in ast.iter_child_nodes(node):
            yield from walk(child, scope)

    yield from walk(ast.parse(source, filename=path), (path,))


def test_analysis_capture_sites_only_shrink():
    actual = Counter(
        site for path in _ROOT.rglob("*.py")
        for site in _references(path.relative_to(_ROOT).as_posix(), path.read_text(encoding="utf-8"))
    )
    assert actual == _ALLOWED


@pytest.mark.parametrize("body", [
    "self._capture_analysis_sources(section, state)",
    "write = self._capture_analysis_time_range\nwrite(section, state)",
    "getattr(w, '_capture_analysis_overlay')(section, state)",
    "later = lambda: self._capture_frf_canvas_ranges(state)",
    "from elsewhere import _capture_active_analysis_view as capture",
    "from ..analysis_view_bridge import capture_params_to_state as write\nwrite(ctx, state)",
])
def test_bypass_even_in_namesake_method(body):
    source = "class AnalysisMixin:\n    def focus_comparison(self):\n" + indent(body, "        ")
    assert Counter(_references("other.py", source)) - _ALLOWED
