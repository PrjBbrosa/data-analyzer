"""Capture/apply params between a section Contextual and AnalysisViewState.

Mirrors view_bridge.py's capture_view/apply_controls_from_state pattern
(spec §4). ``current_params()`` is the complete View-persistence surface when
a contextual provides it; older duck-typed contextuals still expose only
``get_params()`` / ``apply_params(d)``.
"""
from __future__ import annotations

import copy
import logging

from dataclasses import replace

from .pinned_cursor_state import PinnedCursorCollection, collection_from_dict
from .view_overlay_state import (
    normalize_cursor_placement,
    normalize_remarks,
)

logger = logging.getLogger(__name__)

# Facts re-read from the pane source or the last computation, not requests.
DERIVED_PARAMS = frozenset({"signal", "nfft_preview", "nfft_effective"})


def _copy_preset_baseline(value):
    return copy.deepcopy(value) if isinstance(value, dict) else None


def _preset_bar(ctx):
    bar = getattr(ctx, "preset_bar", None)
    return bar if bar is not None and hasattr(bar, "baseline") else None


def _read_preset_baseline(ctx):
    bar = _preset_bar(ctx)
    if bar is not None:
        return bar.baseline()
    return getattr(ctx, "preset_baseline", None)


def _write_preset_baseline(ctx, baseline) -> None:
    bar = _preset_bar(ctx)
    if bar is not None and hasattr(bar, "set_baseline"):
        bar.set_baseline(baseline)
        return
    ctx.preset_baseline = baseline


def requested_params_from_context(ctx, state) -> dict:
    """Merge non-Z controls while keeping an unedited projected request exact."""
    current_params = getattr(ctx, "current_params", None)
    params_getter = current_params if callable(current_params) else ctx.get_params
    params = dict(params_getter())
    projection = getattr(ctx, "color_policy_projection", None)
    if callable(projection) and projection() is not None:
        for key in ("z_auto", "z_floor", "z_ceiling"):
            if key in state.params:
                params[key] = state.params[key]
            else:
                params.pop(key, None)
    return params


def _captured_changes(before, after) -> list[str]:
    """Saved request keys that this capture would change or drop."""
    derived = set(DERIVED_PARAMS)
    if before.get("db_reference_mode") == after.get("db_reference_mode") == "auto":
        derived.add("db_reference")
    missing = object()
    return sorted(
        key for key, value in before.items()
        if key not in derived and after.get(key, missing) != value
    )


def capture_params_to_state(ctx, state, *, section="", user_edit=False) -> None:
    """Copy the controls onto the View.

    User edits reach the View when they happen, so any other capture should
    find it already up to date. A difference means a projection is about to
    overwrite saved parameters. Fs is the exception: a manual rate, or the
    rate of a newly picked source, still arrives here, so it is only noted.
    """
    params = requested_params_from_context(ctx, state)
    changed = [] if user_edit else _captured_changes(state.params or {}, params)
    if changed:
        only_fs = changed == ["fs"]
        logger.log(
            logging.INFO if only_fs else logging.WARNING,
            "Capture changed saved analysis parameters: section=%s keys=%s",
            section, ",".join(changed), stack_info=not only_fs,
        )
    state.params = params
    state.preset_baseline = _copy_preset_baseline(_read_preset_baseline(ctx))


def apply_params_from_state(ctx, state) -> None:
    stored = _copy_preset_baseline(getattr(state, "preset_baseline", None))
    bar = _preset_bar(ctx)
    if state.params:
        if bar is not None:
            bar.set_baseline(stored)
        else:
            ctx.preset_baseline = stored
        ctx.apply_params(dict(state.params))
        if stored is None and bar is not None:
            inferred = bar.infer_baseline_from_current()
            if inferred is not None:
                bar.set_baseline(inferred)
        return
    # Empty params mean a blank View: restore contextual defaults instead of
    # leaving the previous View's live controls in place. Construction
    # defaults that happen to equal a builtin still must not claim a baseline.
    reset = getattr(ctx, "reset_to_defaults", None)
    if callable(reset):
        reset()
    _write_preset_baseline(ctx, None)


def capture_overlay_from_canvas(canvas, pane, chart_stack=None) -> None:
    """Write live analysis remarks / frequency placement onto one pane."""
    snapshot = getattr(canvas, "snapshot_remarks", None)
    if callable(snapshot):
        pane.remarks = normalize_remarks(snapshot())
    placement = getattr(canvas, "snapshot_cursor_placement", None)
    if callable(placement):
        pane.cursor_placement = normalize_cursor_placement(
            placement(), cursor_mode=getattr(pane, "cursor_mode", "off"),
        )
    host = chart_stack if chart_stack is not None else canvas
    getter = getattr(host, "pinned_cursors_for_canvas", None)
    if callable(getter):
        pane.pinned_cursors = _adopt_live_pins(pane.pinned_cursors, getter(canvas))


def apply_overlay_to_canvas(canvas, pane, chart_stack=None) -> None:
    """Replace canvas overlay intent from the pane. Plot closeout projects."""
    restore = getattr(canvas, "restore_remarks", None)
    if callable(restore):
        restore(getattr(pane, "remarks", None) or [])
    restore_placement = getattr(canvas, "restore_cursor_placement", None)
    if callable(restore_placement):
        restore_placement(getattr(pane, "cursor_placement", None))
    host = chart_stack if chart_stack is not None else canvas
    setter = getattr(host, "set_pinned_cursors_for_canvas", None)
    if callable(setter):
        setter(canvas, getattr(pane, "pinned_cursors", None))


def _adopt_live_pins(state_collection, live):
    """Keep the pane collection when the controller has none / no records."""
    if live is None:
        return state_collection
    if not isinstance(live, PinnedCursorCollection):
        live = collection_from_dict(live)
    if not live.records:
        if not getattr(state_collection, "records", ()):
            return state_collection
        return replace(
            state_collection,
            records=(),
            next_ordinal=live.next_ordinal,
        )
    return live
