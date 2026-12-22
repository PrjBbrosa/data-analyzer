"""Freeze the broad exception handlers per file. The numbers may only shrink.

A handler counts when it catches ``Exception``, ``BaseException`` or everything.
Most of them sit in the canvas layer, where a swallowed programming error shows
up later as a stale picture. Name the expected exception, or log the failure.
Spec: docs/analyzer/specs/2026-12-22-stability-consolidation-spec.md section 6.
"""
import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.static_source
_PACKAGE = Path(__file__).resolve().parents[1] / "mf4_analyzer"
_BROAD = {"Exception", "BaseException"}

# path: (broad handlers, of which the whole body is ``pass``)
_BASELINE = {
    "acquisition/preflight.py": (1, 0),
    "acquisition_capture/__init__.py": (1, 0),
    "acquisition_capture/__main__.py": (4, 0),
    "acquisition_capture/backends.py": (7, 0),
    "acquisition_capture/controller.py": (3, 0),
    "acquisition_capture/pyxcp_runtime.py": (2, 0),
    "acquisition_capture/runtime_smoke.py": (4, 0),
    "acquisition_capture/vector_hw_probe.py": (8, 1),
    "acquisition_capture/writer.py": (1, 0),
    "acquisition_capture/xcp_auth.py": (2, 0),
    "acquisition_capture/xcp_daq_session.py": (5, 2),
    "acquisition_ui/__main__.py": (1, 0),
    "acquisition_ui/history_tab.py": (2, 0),
    "acquisition_ui/main_window/_capture_session_mixin.py": (3, 0),
    "acquisition_ui/main_window/_connection_mixin.py": (3, 0),
    "acquisition_ui/main_window/_polling_mixin.py": (3, 1),
    "acquisition_ui/main_window/_settings_mixin.py": (9, 0),
    "acquisition_ui/main_window/window.py": (7, 3),
    "acquisition_ui/review_modal.py": (1, 0),
    "app.py": (6, 0),
    "batch.py": (20, 0),
    "batch_compute.py": (1, 0),
    "batch_output.py": (3, 0),
    "batch_render_qt/_builder.py": (11, 2),
    "batch_render_qt/_dispatch.py": (1, 0),
    "batch_render_smoke.py": (1, 0),
    "batch_series_spool.py": (2, 0),
    "batch_time_group_acceptance.py": (1, 0),
    "diagnostics.py": (12, 9),
    "extensions/locking.py": (1, 0),
    "extensions/probe.py": (2, 0),
    "extensions/runtime.py": (2, 0),
    "frozen_batch_acceptance.py": (1, 0),
    "io/asc_can_format.py": (4, 1),
    "io/blf_format.py": (3, 0),
    "io/can_columns.py": (1, 0),
    "io/import_process.py": (2, 0),
    "io/import_transport.py": (1, 0),
    "io/import_worker.py": (1, 0),
    "io/importer_runtime_smoke.py": (1, 0),
    "io/loader.py": (7, 0),
    "io/mat_format.py": (3, 0),
    "io/mdf_reader.py": (2, 0),
    "io/source_adapters.py": (2, 2),
    "qt_plot_helpers.py": (4, 1),
    "startup_feedback.py": (5, 0),
    "startup_handover.py": (4, 0),
    "startup_native_feedback.py": (2, 0),
    "startup_splash_child.py": (3, 0),
    "ui/_axis_handle.py": (23, 12),
    "ui/_color_utils.py": (1, 0),
    "ui/analysis_jobs.py": (2, 0),
    "ui/analysis_section_page.py": (12, 9),
    "ui/analysis_worker.py": (1, 0),
    "ui/batch_settings.py": (4, 0),
    "ui/channel_config.py": (2, 1),
    "ui/chart_stack/_helpers.py": (2, 1),
    "ui/chart_stack/cards.py": (5, 0),
    "ui/chart_stack/stack.py": (8, 1),
    "ui/chart_stack/toolbar.py": (19, 0),
    "ui/dialogs/_expression_check.py": (1, 0),
    "ui/drawers/batch/input_panel.py": (5, 0),
    "ui/drawers/batch/runner_thread.py": (2, 0),
    "ui/drawers/batch/sheet.py": (7, 3),
    "ui/drawers/channel_editor_drawer.py": (2, 2),
    "ui/drawers/ultraview/sheet.py": (1, 0),
    "ui/expression_help.py": (1, 0),
    "ui/file_navigator.py": (3, 0),
    "ui/heatmap_color_coordinator.py": (1, 0),
    "ui/inspector_sections/collapsible.py": (1, 1),
    "ui/inspector_sections/contextual_order.py": (1, 0),
    "ui/inspector_sections/persistent_top.py": (3, 2),
    "ui/inspector_sections/presets.py": (6, 0),
    "ui/main_window/_analysis_mixin.py": (2, 0),
    "ui/main_window/_fft_mixin.py": (2, 0),
    "ui/main_window/_fft_time_mixin.py": (1, 0),
    "ui/main_window/_frf_mixin.py": (1, 0),
    "ui/main_window/_order_mixin.py": (2, 0),
    "ui/main_window/_project_io_mixin.py": (11, 0),
    "ui/main_window/analysis_context.py": (1, 0),
    "ui/main_window/import_coordinator.py": (4, 0),
    "ui/main_window/startup_coordinator.py": (5, 3),
    "ui/main_window/window.py": (25, 5),
    "ui/pg_canvas/_perf_probe.py": (8, 2),
    "ui/pg_canvas/_split_mixin.py": (8, 5),
    "ui/pg_canvas/analysis_axes.py": (13, 7),
    "ui/pg_canvas/annotations.py": (12, 2),
    "ui/pg_canvas/canvas.py": (104, 62),
    "ui/pg_canvas/context_menu.py": (26, 22),
    "ui/pg_canvas/cursor.py": (21, 9),
    "ui/pg_canvas/dense_raster.py": (20, 8),
    "ui/pg_canvas/empty_hint.py": (3, 3),
    "ui/pg_canvas/heatmap_canvas.py": (17, 12),
    "ui/pg_canvas/line_canvas.py": (78, 44),
    "ui/pg_canvas/overlay_axes.py": (77, 48),
    "ui/pg_canvas/quality.py": (34, 15),
    "ui/pg_canvas/remarks.py": (13, 6),
    "ui/pg_canvas/renderer.py": (15, 2),
    "ui/pg_canvas/slice_panel.py": (4, 2),
    "ui/pg_canvas/tick_density.py": (8, 4),
    "ui/pg_canvas/viewbox.py": (12, 8),
    "ui/project_io.py": (1, 0),
    "ui/quickref_panel.py": (2, 2),
    "ui/recent_files.py": (1, 0),
    "ui/view_tabbar.py": (1, 0),
    "ui/widgets/channel_tree.py": (4, 0),
    "ui/widgets/toast.py": (1, 0),
    "ui_kit/axis_metrics.py": (7, 3),
    "ui_kit/theme_runtime.py": (3, 0),
    "ui_kit/ticks_math.py": (5, 0),
}


def _is_broad(node):
    if node is None:
        return True
    if isinstance(node, ast.Tuple):
        return any(_is_broad(item) for item in node.elts)
    return getattr(node, "id", getattr(node, "attr", None)) in _BROAD


def _count(source):
    handlers = [
        node for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.ExceptHandler) and _is_broad(node.type)
    ]
    silent = sum(len(h.body) == 1 and isinstance(h.body[0], ast.Pass) for h in handlers)
    return len(handlers), silent


def test_broad_handlers_only_shrink():
    actual = {}
    for path in sorted(_PACKAGE.rglob("*.py")):
        counts = _count(path.read_text(encoding="utf-8"))
        if counts != (0, 0):
            actual[path.relative_to(_PACKAGE).as_posix()] = counts
    changed = {
        name: {"now": actual.get(name, (0, 0)), "baseline": _BASELINE.get(name, (0, 0))}
        for name in sorted(actual.keys() | _BASELINE.keys())
        if actual.get(name) != _BASELINE.get(name)
    }
    # A removed handler must also lower the baseline, so it cannot come back.
    assert not changed


@pytest.mark.parametrize("handler, expected", [
    ("except Exception:\n    pass", (1, 1)),
    ("except:\n    pass", (1, 1)),
    ("except (ValueError, builtins.BaseException) as exc:\n    log(exc)", (1, 0)),
    ("except (RuntimeError, TypeError):\n    pass", (0, 0)),
])
def test_handler_forms(handler, expected):
    assert _count("try:\n    work()\n" + handler + "\n") == expected
