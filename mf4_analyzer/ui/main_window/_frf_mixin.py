"""Main-window adapter for directional SISO frequency-response analysis."""
from __future__ import annotations

import copy
from dataclasses import dataclass
from functools import partial
from types import MappingProxyType
from typing import Any, ClassVar, Mapping
from weakref import ref

import numpy as np
from PyQt5.QtCore import QTimer

from ...io.signal_access import has_independent_time
from ...signal.frf import (
    FrfCancelled,
    FrfParams,
    FrfRequestValidationError,
    compute_frf,
    estimate_frf_working_set,
    frf_pair_input_bytes,
    plan_frf_request,
)
from ...signal.spectrogram import DEFAULT_TIME_JITTER_TOLERANCE
from ..time_xaxis import CHANNEL_MODE, CustomXAxisSpec
from ...spectrogram_resources import AnalysisBudgetError, spectrogram_resources
from ..analysis_jobs import AnalysisJobSkipped, DeferredAnalysisJob
from ..analysis_result_state import bind_result, mark_pending, snapshot_request
from ..analysis_view_state import pane_has_frf_pair
from ..compute_progress import ProgressTask
from ..frf_overlay_model import FrfPairEntry, frf_pair_color
from .frf_coordinator import frf_compute_cache_params
from .reveal_source import source_facts
from .ultraview_coordinator import notify_ultraview_plot


@dataclass
class FrfPreflightError(ValueError):
    """A user/data issue that must be shown without starting a worker.

    ``code`` is the structured dispatch key (NO_CAN_FRAMES_MESSAGE pattern):
    adapters branch on ``code``, never on Chinese substrings in ``message``.
    """

    message: str
    code: str = "generic"

    #: Selected-range time axis failed the uniformity gate; recoverable via
    #: one automatic rebuild pass.
    CODE_NONUNIFORM_TIME_AXIS: ClassVar[str] = "nonuniform_time_axis"

    def __str__(self) -> str:
        return self.message


@dataclass(frozen=True)
class _FrfPairIntent:
    """Frozen pane-shaped view of one directed pair (never the live pane).

    ``_frf_prepare_pair_samples`` reads ``input_source`` / ``output_source``
    / ``time_range`` from it, so a group can prepare each pair explicitly
    without temporarily rewriting the pane's outputs (plan T6).
    """

    input_source: tuple | None
    output_source: tuple | None
    time_range: tuple | None


@dataclass(frozen=True)
class _FrfStateIntent:
    """Frozen View-shaped request for queue-head preparation."""

    view_id: str
    params: Mapping[str, Any]


def _assign_single_pair_output(pane, output_source) -> None:
    """Write the single-output Inspector choice without collapsing a group.

    The Inspector's output control is single-select until multi-select
    opens (plan T7); for a multi-output pane it shows no output.  An empty
    choice, or one that already belongs to the group, is therefore not an
    edit of the output set and leaves every output in place.  Choosing an
    output outside the group is an explicit single-pair edit.
    """
    key = tuple(output_source) if output_source else None
    if pane.is_multi_output and (key is None or key in pane.output_sources):
        return
    pane.output_source = key


def _frf_applied_outputs(pane) -> tuple:
    """``(requested, drawn)`` output sets of the applied result, or ``()``."""
    binding = pane.result_binding
    if binding is None:
        return ()
    return (
        frozenset(binding.request.output_sources),
        frozenset((str(key.output_fid), str(key.output_channel)) for key in binding.keys),
    )


def _clear_frf_y_ranges(pane) -> None:
    """Let the next render fit Y to its curves; X stays as the user left it."""
    pane.ylims = {}
    pane.ylim = None


def _refit_y_if_outputs_changed(pane, before) -> None:
    """Drop the saved Y ranges when the applied result shows other outputs.

    A range zoomed for one set of outputs can leave a newly added curve off
    screen.  A recompute of the same outputs keeps the user's zoom; an output
    that failed last time and succeeds now counts as new.  ``before`` is empty
    when nothing was applied yet, e.g. a restored project's saved ranges.
    """
    if not before:
        return
    requested, drawn = _frf_applied_outputs(pane)
    if requested != before[0] or drawn - before[1]:
        _clear_frf_y_ranges(pane)


class FrfMixin:
    """Collect pair intent, validate real timebases, dispatch, and render FRF."""

    _FRF_Y_PANELS = ("magnitude", "phase", "coherence")

    def _active_frf_state(self):
        manager = self.analysis_managers["frf"]
        if self._comparison_routes("frf"):
            state = self._analysis_state_for_dispatch("frf")
            page = self._analysis_page("frf")
            pane_idx = self._dispatch_focus_index("frf", state)
            return manager, state, page, pane_idx, state.panes[pane_idx]
        state = manager.get(manager.active)
        page = self._analysis_page("frf")
        pane_idx = min(page.focused_index(), len(state.panes) - 1)
        return manager, state, page, pane_idx, state.panes[pane_idx]

    def _capture_frf_sources(self, state, pane_idx=None):
        page = self._analysis_page("frf")
        if pane_idx is None:
            pane_idx = page.focused_index()
        idx = min(int(pane_idx), len(state.panes) - 1)
        pane = state.panes[idx]
        input_source, output_source = self.inspector.frf_ctx.pair()
        pane.sources = []
        pane.input_source = tuple(input_source) if input_source else None
        _assign_single_pair_output(pane, output_source)

    def _apply_frf_sources(self, state, *, pane_idx=None, sync_effective_facts=True):
        page = self._analysis_page("frf")
        if pane_idx is None:
            pane_idx = page.focused_index()
        idx = min(int(pane_idx), len(state.panes) - 1)
        pane = state.panes[idx]
        ctx = self.inspector.frf_ctx
        old_input = ctx.combo_input.blockSignals(True)
        old_output = ctx.combo_output.blockSignals(True)
        try:
            ctx.set_input_source(pane.input_source)
            ctx.set_output_sources(pane.output_sources)
        finally:
            ctx.combo_output.blockSignals(old_output)
            ctx.combo_input.blockSignals(old_input)
        self._sync_frf_validation_context(state, idx)
        ctx._refresh_validation()
        # A focused-pane echo owns its immediate facts refresh.  The full View
        # restore has a later cache-render sync after all final source, range,
        # and canvas state is in place, so it suppresses this provisional one.
        if sync_effective_facts:
            self._sync_frf_effective_facts(state)

    def _sync_frf_validation_context(self, state, pane_idx):
        pane = state.panes[pane_idx]
        self.inspector.frf_ctx.set_validation_context((
            state.view_id, int(pane_idx),
            self._analysis_source_signature_for_pane("frf", pane, state),
            pane.time_range,
            tuple(sorted(self._frf_compute_values_for_state(state).items())),
        ))

    def _frf_focused_pane_index(self, state):
        """Focused pane index while ``state`` is the one on screen, else None."""
        if self._comparison_routes("frf"):
            comp = self._comparison()
            focus = comp.focused("frf") if comp is not None else None
            if focus is None or str(focus[0]) != str(state.view_id):
                return None
            idx = int(focus[1])
            if not (0 <= idx < len(state.panes)):
                return None
            return idx
        manager = self.analysis_managers["frf"]
        if manager.get(manager.active) is not state:
            return None
        page = self._analysis_page("frf")
        idx = page.focused_index()
        if not (0 <= idx < min(page.pane_count(), len(state.panes))):
            return None
        return idx

    def _frf_cached_result_for_pane(self, state, pane):
        key = self._frf_cache_key_for_pane(state, pane)
        if key is None:
            return None
        return self.analysis_caches["frf"].get(key)

    def _frf_bound_result_for_pane(self, state, pane):
        """Only this pane's accepted explicit request may provide its picture."""
        binding = pane.result_binding
        if binding is None or not binding.keys:
            return None
        for key in binding.keys:
            result = self.analysis_caches["frf"].get(key)
            if result is not None:
                return result
        return None

    def _frf_bound_context_for_pane(self, pane):
        binding = pane.result_binding
        if binding is None:
            return {}
        if len(binding.request.output_sources) > 1:
            # Group binding: labels come from the accepted pair's cache key,
            # never from the pane's current selection.
            return self._frf_render_context_for_key(binding.keys[0])
        return self._frf_render_context_for_pane(binding.request, include_file=True)

    def _frf_render_context_for_key(self, key):
        """Render labels for one accepted pair, rebuilt from its cache key."""
        input_source = (str(key.input_fid), str(key.input_channel))
        output_source = (str(key.output_fid), str(key.output_channel))
        return self._frf_render_context_for_pane(_FrfPairIntent(
            input_source=input_source, output_source=output_source, time_range=None,
        ))

    def frf_group_status(self, view_id, pane_idx):
        """Per-pair status of a pane's latest FRF request (T7 read surface).

        ``((input_key, output_key), phase_or_outcome, reason, cache_key), ...``
        in selection order; empty when the pane never submitted a group.
        """
        group = self._frf_coordinator.group_for(view_id, pane_idx)
        if group is None or not group.grouped:
            return ()
        return group.pair_status()

    def frf_group_in_flight(self, view_id) -> bool:
        """True while any pane of ``view_id`` has a current, unsettled group.

        Overview read surface (T8, spec S6.5): during a round the canvas may
        already show the first successes, but UltraView keeps the previous
        complete presentation until the round settles.
        """
        state = self._frf_state_by_id(view_id)
        if state is None:
            return False
        for pane_idx in range(len(state.panes)):
            group = self._frf_coordinator.group_for(state.view_id, pane_idx)
            if (
                group is not None and group.grouped and group.current
                and not group.run.is_complete
            ):
                return True
        return False

    def frf_bound_pair_keys(self, pane):
        """Accepted cache keys of ``pane``'s applied result, selection order.

        One key for a single pair; every successful pair of the applied
        group otherwise.  Each key carries its pair identity and its own
        effective range (``FrfCacheKey.effective_time_range``).
        """
        binding = pane.result_binding
        return () if binding is None else tuple(binding.keys)

    @staticmethod
    def _frf_picture_owner(state, pane_idx):
        pane = state.panes[pane_idx]
        # Keep no View, pane or retired request alive through its old canvas.
        return ref(state), pane_idx, ref(pane), ref(pane.result_binding)

    @staticmethod
    def _frf_picture_current(canvas, state, pane_idx, display):
        pane = state.panes[pane_idx]
        owner = canvas.bound_picture_owner
        return (
            owner is not None and owner[0]() is state and owner[1] == pane_idx
            and owner[2]() is pane and owner[3]() is pane.result_binding
            and canvas.state() == ("stale" if pane.result_binding.stale else "ready")
            and canvas.matches_display(display)
        )

    def _render_bound_frf_pane(self, state, pane_idx, canvas):
        pane = state.panes[pane_idx]
        # A synchronous restore supersedes the queued draw, including its
        # cover cancellation and Inspector writes.
        pending = getattr(self, "_frf_overlay_pending", None)
        if pending:
            pending.pop((str(state.view_id), pane_idx), None)
        result = self._frf_bound_result_for_pane(state, pane)
        if result is None:
            canvas.full_reset()
            self._rebind_pane_overlay(canvas, pane)
            self._replace_analysis_pane_pins("frf", state.view_id, pane_idx, ())
            if pane.input_source is not None or pane.output_sources:
                canvas.show_empty_hint("点击『计算频响』生成")
            return False
        self._replace_analysis_pane_pins(
            "frf", state.view_id, pane_idx,
            [key for key in pane.result_binding.keys
             if self.analysis_caches["frf"].get(key) is not None],
        )
        if self._frf_binding_is_group(pane):
            if not self._set_frf_overlay(state, pane_idx, canvas):
                return False
        else:
            display = self._frf_display_params_for_state(state)
            context = self._frf_bound_context_for_pane(pane)
            if not (self._frf_picture_current(canvas, state, pane_idx, display)
                    and canvas.retains_single_pair(result, context)):
                owner = self._frf_picture_owner(state, pane_idx)
                canvas.set_result(result, display_params=display, context=context)
                canvas.bound_picture_owner = owner
        self._restore_frf_canvas_ranges(canvas, pane)
        if pane.result_binding.stale:
            canvas.mark_stale()
        return True

    # -- multi-output overlay (plan T7, spec S6) --------------------------

    @staticmethod
    def _frf_binding_is_group(pane) -> bool:
        binding = pane.result_binding
        return (
            binding is not None
            and len(tuple(binding.request.output_sources)) > 1
        )

    @staticmethod
    def _frf_pair_detail(label, result) -> str:
        """Per-pair effective facts for the legend details (S5 / S6.2)."""
        effective = getattr(result, "effective", None)
        lines = [label]
        if effective is not None:
            try:
                rate = f"{float(effective.fs):g} Hz"
                if (getattr(effective, "time_axis", None) or {}).get("method") == "record_mean_rebuild":
                    rate = f"约 {rate} · 原值保留"
                lines.append(
                    f"区间 {float(effective.time_start):.3f}–"
                    f"{float(effective.time_end):.3f} s · "
                    f"Fs {rate}"
                )
                lines.append(
                    f"df {float(effective.df):g} Hz · {int(effective.segments)} 段"
                )
            except (AttributeError, TypeError, ValueError):
                pass
        for warning in tuple(getattr(result, "warnings", ()) or ())[:3]:
            lines.append(f"• {warning}")
        return "\n".join(lines)

    def _frf_overlay_entries(self, pane):
        """Accepted pairs of ``pane``'s binding, colored by selection index."""
        binding = pane.result_binding
        order = tuple(binding.request.output_sources)
        cache = self.analysis_caches["frf"]
        entries = []
        for key in binding.keys:
            result = cache.get(key)
            if result is None:
                continue
            context = self._frf_render_context_for_key(key)
            output = tuple(context["output_source"])
            index = order.index(output) if output in order else len(order)
            label = f"{context['output_label']}/{context['input_label']}"
            entries.append(FrfPairEntry(
                pair=(tuple(context["input_source"]), output),
                result=result, context=context,
                color=frf_pair_color(index),
                detail=self._frf_pair_detail(label, result),
            ))
        return entries

    def frf_overlay_status(self, view_id, pane_idx, pane):
        """``(summary, detail)`` for the legend: k/N, failures, last result."""
        binding = pane.result_binding
        if binding is None:
            return "", ""
        total = len(tuple(binding.request.output_sources))
        done = 0
        lines = []
        group = self._frf_coordinator.group_for(view_id, pane_idx)
        bound = set(binding.keys)
        failed = cancelled = 0
        if group is not None and group.grouped and bound <= set(group.keys.values()):
            for pair, phase, reason, _key in group.pair_status():
                if phase in ("hit", "computed"):
                    continue
                if phase == "cancelled":
                    cancelled += 1
                else:
                    failed += 1
                label = pair[1][1] if pair[1] else "?"
                lines.append(f"{label}: {reason or phase}")
        effective = []
        for key in binding.keys:
            result = self.analysis_caches["frf"].get(key)
            if result is None:
                lines.append(f"{key.output_channel}: 结果已失效")
                continue
            done += 1
            facts = getattr(result, "effective", None)
            if facts is not None:
                effective.append((
                    round(float(facts.time_start), 6), round(float(facts.time_end), 6),
                    round(float(facts.df), 9),
                ))
        if len(set(effective)) > 1:
            lines.append("各对有效区间或频率分辨率不同，见图例详情")
        summary = f"已完成 {done}/{total}"
        if cancelled:
            summary += f" · {cancelled} 对已取消"
        if failed:
            summary += f" · {failed} 对未完成"
        if binding.stale:
            summary = f"上次结果 · {summary}"
        return summary, "\n".join(lines)

    def _set_frf_overlay(self, state, pane_idx, canvas) -> bool:
        pane = state.panes[pane_idx]
        entries = self._frf_overlay_entries(pane)
        if not entries:
            return False
        input_source = tuple(pane.result_binding.request.input_source or entries[0].pair[0])
        input_label = entries[0].context.get("input_label") or input_source[1]
        input_unit = entries[0].context.get("input_unit") or ""
        status, detail = self.frf_overlay_status(state.view_id, pane_idx, pane)
        display = self._frf_display_params_for_state(state)
        legend = dict(
            focus_output=pane.frf_focus_output,
            hidden_outputs=pane.frf_hidden_outputs,
            input_text=f"输入 x：{input_label}" + (f" [{input_unit}]" if input_unit else ""),
            status_text=status, status_detail=detail,
        )
        if not (self._frf_picture_current(canvas, state, pane_idx, display)
                and canvas.retain_overlay(entries, **legend)):
            owner = self._frf_picture_owner(state, pane_idx)
            canvas.set_results(entries, display_params=display, **legend)
            canvas.bound_picture_owner = owner
        return True

    def _schedule_frf_overlay_render(self, view_id, pane_idx) -> None:
        """Merge consecutive pair completions (cache hits) into one redraw."""
        pending = getattr(self, "_frf_overlay_pending", None)
        if pending is None:
            pending = {}
            self._frf_overlay_pending = pending
        state = self._frf_state_by_id(view_id)
        if state is None or not (0 <= pane_idx < len(state.panes)):
            return
        pane = state.panes[pane_idx]
        token = (str(view_id), int(pane_idx))
        prior = pending.get(token)
        if prior is not None and prior[0]() is state and prior[1]() is pane:
            return
        owner = (ref(state), ref(pane))
        pending[token] = owner
        QTimer.singleShot(0, partial(self._flush_frf_overlay_render, token, owner))

    def _flush_frf_overlay_render(self, token, owner) -> None:
        if self._frf_overlay_pending.get(token) is not owner:
            return
        del self._frf_overlay_pending[token]
        view_id, pane_idx = token
        state = self._frf_state_by_id(view_id)
        if (state is None or state is not owner[0]() or not (0 <= pane_idx < len(state.panes))
                or self.chart_stack.current_mode() != "frf"):
            return
        pane = state.panes[pane_idx]
        if pane is not owner[1]() or not self._frf_binding_is_group(pane):
            return
        canvas = self._canvas_for_view_pane("frf", state, pane_idx)
        if canvas is None:
            return
        self._cancel_frf_page_transition_cover(state.view_id)
        self._render_bound_frf_pane(state, pane_idx, canvas)
        if self._frf_focused_pane_index(state) == pane_idx:
            self._sync_frf_effective_facts(state)

    def _on_frf_pair_display_changed(self, canvas, payload):
        """Persist legend visibility / focus onto exactly the owning pane.

        Display preference only: no pending mark, no recompute.
        """
        target = self._frf_pane_for_canvas(canvas)
        if target is None:
            return
        state, pane_idx = target
        pane = state.panes[pane_idx]
        payload = dict(payload or {})
        pane.frf_hidden_outputs = tuple(payload.get("hidden") or ())
        pane.frf_focus_output = payload.get("focus")
        pane.normalize_frf_preferences()
        if self._frf_focused_pane_index(state) == pane_idx:
            self._sync_frf_effective_facts(state)
        notify_ultraview_plot(self, "frf", "frf-pair-display")

    def _frf_pane_for_canvas(self, canvas):
        comp = self._comparison()
        if comp is not None:
            target = comp.target_for_canvas(canvas)
            if target is not None and target.section == "frf":
                state = self._analysis_state_by_id("frf", target.view_id)
                if state is not None and 0 <= target.pane_index < len(state.panes):
                    return state, int(target.pane_index)
        manager = self.analysis_managers["frf"]
        state = manager.get(manager.active)
        page = self._analysis_page("frf")
        for pane_idx in range(min(page.pane_count(), len(state.panes))):
            if page.pane_canvas(pane_idx) is canvas:
                return state, pane_idx
        return None

    def _frf_view_is_uncomputed(self, state) -> bool:
        """True when the View has an I/O pair but no cached FRF result."""
        panes = tuple(getattr(state, "panes", ()) or ())
        if not panes:
            return False
        pane = panes[0]
        if not pane_has_frf_pair(pane):
            return False
        return self._frf_bound_result_for_pane(state, pane) is None

    def _cancel_frf_page_transition_cover(self, view_id=None) -> None:
        """Drop a pending FRF cover before a live result or status replaces it."""
        token = getattr(self.chart_stack, "_page_transition_target", None)
        if token is None or token.section != "frf":
            return
        if view_id is not None and str(token.view_id) != str(view_id):
            return
        self.chart_stack.cancel_page_transition("frf-live-result")

    def _publish_frf_effective_facts(self, result):
        self.inspector.frf_ctx.set_effective_facts(
            result.effective, getattr(result, "warnings", ()) or ()
        )

    def _sync_frf_effective_facts(self, state):
        """Re-fill the Inspector facts card from the focused pane's result.

        The completed-result cache is the same source the canvases render
        from, so the facts card can never disagree with the curve beside it,
        and no derived copy has to be parked on PaneState to make the focus
        follow work.
        """
        idx = self._frf_focused_pane_index(state)
        canvas = None if idx is None else self._canvas_for_view_pane("frf", state, idx)
        overlay = canvas is not None and canvas.has_result() and bool(
            getattr(canvas, "overlay_mode", None) and canvas.overlay_mode()
        )
        result = (
            None if canvas is None or not canvas.has_result()
            # Multi-output: the facts card describes the CURRENT output.
            else canvas.focus_result() if overlay
            else self._frf_bound_result_for_pane(state, state.panes[idx])
        )
        self.inspector.frf_ctx.set_pair_statuses(
            () if idx is None else self.frf_pair_status_lines(state, idx, canvas),
            () if idx is None else self.frf_pair_status_lines(
                state, idx, canvas, problems_only=True),
        )
        if result is None:
            self.inspector.frf_ctx.clear_effective_facts()
            return
        self._publish_frf_effective_facts(result)
        if state.panes[idx].result_binding.stale:
            self.inspector.frf_ctx.mark_effective_facts_stale()

    _FRF_PHASE_TEXT = MappingProxyType({
        "hit": "完成（缓存）", "computed": "完成", "failed": "失败",
        "skipped": "跳过", "cancelled": "已取消", "stale": "已过期",
        "waiting": "等待", "preparing": "准备中", "computing": "计算中",
    })

    def frf_pair_status_lines(self, state, pane_idx, canvas=None, *, problems_only=False):
        """Inspector lines: per-pair outcome of the pane's latest request.

        Multi-output only.  Names the current output whose facts are shown
        above; failures carry their reason. ``problems_only`` keeps just the
        pairs that failed or were skipped.
        """
        pane = state.panes[pane_idx]
        if not pane.is_multi_output and not self._frf_binding_is_group(pane):
            return ()
        lines = []
        focus = None
        if canvas is not None and getattr(canvas, "overlay_mode", None) and canvas.overlay_mode():
            focus = canvas.focus_output()
        if focus is not None and not problems_only:
            lines.append(f"当前输出：{focus[1]}（上方为该对的有效事实）")
        for pair, phase, reason, _key in self.frf_group_status(state.view_id, pane_idx):
            if problems_only and phase not in ("failed", "skipped"):
                continue
            text = self._FRF_PHASE_TEXT.get(str(phase), str(phase))
            label = pair[1][1] if pair[1] else "?"
            if reason and reason != text and phase not in ("hit", "computed"):
                text += f" — {reason}"
            lines.append(f"{label}：{text}")
        return tuple(lines)

    def _frf_channel_meta(self, fids):
        """``{(fid, ch): (source_label, unit)}`` for the output picker."""
        meta = {}
        for fid in fids:
            fd = self.files.get(fid)
            if fd is None:
                continue
            label = str(getattr(fd, "short_name", None) or fid)
            units = getattr(fd, "channel_units", None) or {}
            for channel in fd.get_signal_channels():
                meta[(str(fid), str(channel))] = (label, str(units.get(channel, "") or ""))
        return meta

    def _on_frf_outputs_changed(self, outputs):
        """The ordered output set changed in the Inspector: a new intent.

        Marks the pane pending like any pair edit; nothing computes until
        the user clicks 计算.
        """
        if self._applying_analysis_view:
            return
        _manager, state, _page, pane_idx, pane = self._active_frf_state()
        pane.sources = []
        before = frozenset(pane.output_sources)
        pane.set_output_sources(tuple(outputs or ()))
        self._clear_unapplied_frf_y_ranges(pane, before)
        self.inspector.frf_ctx.set_validation_message("")
        self._dirty_frf_pane(state, pane_idx, clear_effective=True)
        apply_range = getattr(self, "_apply_analysis_time_range", None)
        if callable(apply_range):
            apply_range("frf", state)

    @staticmethod
    def _clear_unapplied_frf_y_ranges(pane, before) -> None:
        """Restored ranges belong to the saved outputs, not to an edited set.

        With an applied result the old curves stay on screen, so their range
        is kept until a result with other outputs replaces them.
        """
        if pane.result_binding is None and frozenset(pane.output_sources) != before:
            _clear_frf_y_ranges(pane)

    def _capture_frf_canvas_ranges(self, state):
        for pane_idx in range(len(state.panes)):
            pane = state.panes[pane_idx]
            canvas = self._canvas_for_view_pane("frf", state, pane_idx)
            if canvas is None or not canvas.has_result():
                continue
            xlim = canvas.get_xlim()
            if xlim is not None:
                pane.xlim = tuple(float(value) for value in xlim)
            applied = _frf_applied_outputs(pane)
            if applied and frozenset(canvas.pair_outputs()) != applied[1]:
                # The applied result is not drawn yet: these Y ranges still
                # belong to the previous outputs.
                continue
            pane.ylims = {
                name: tuple(float(value) for value in limits)
                for name, limits in canvas.get_ylims().items()
                if name in self._FRF_Y_PANELS
            }
            pane.ylim = pane.ylims.get("magnitude")

    def _cursor_cards_for_state(self, section, state):
        page = self._analysis_page(section)
        comp = self._comparison()
        if comp is not None and comp.is_open(section):
            cards = []
            for pane_idx in range(len(state.panes)):
                card = page.card_for_view_pane(state.view_id, pane_idx)
                if card is not None:
                    cards.append((pane_idx, card))
            if cards:
                return cards
        return [
            (pane_idx, page._cards[pane_idx])
            for pane_idx in range(min(page.pane_count(), len(state.panes)))
        ]

    def _capture_frequency_cursor_controls(self, section, state):
        """Capture the shared off/single/dual cursor state for FFT or FRF."""
        for pane_idx, card in self._cursor_cards_for_state(section, state):
            getter = getattr(card, "cursor_mode", None)
            if callable(getter):
                state.panes[pane_idx].cursor_mode = getter()

    def _apply_frequency_cursor_controls(self, section, state):
        """Restore FFT/FRF pane cursor states without emitting a user edge."""
        page = self._analysis_page(section)
        for pane_idx, card in self._cursor_cards_for_state(section, state):
            setter = getattr(card, "set_cursor_mode", None)
            if callable(setter):
                setter(
                    state.panes[pane_idx].cursor_mode,
                    notify=False,
                )
        sync = getattr(page, "_sync_frequency_cursor_control", None)
        if callable(sync):
            sync()

    def _on_analysis_cursor_mode_changed(self, section, canvas, mode):
        """Persist a frequency cursor selection onto exactly its owning pane."""
        if section not in {"fft", "frf"}:
            return
        comp = self._comparison()
        if comp is not None:
            target = comp.target_for_canvas(canvas)
            if target is not None and target.section == section:
                state = self._analysis_state_by_id(section, target.view_id)
                if state is not None and 0 <= target.pane_index < len(state.panes):
                    state.panes[target.pane_index].cursor_mode = mode
                    return
        manager = self.analysis_managers[section]
        state = manager.get(manager.active)
        page = self._analysis_page(section)
        for pane_idx in range(min(page.pane_count(), len(state.panes))):
            if page.pane_canvas(pane_idx) is canvas:
                state.panes[pane_idx].cursor_mode = mode
                break

    def _restore_frf_canvas_ranges(self, canvas, pane):
        if pane.xlim is not None:
            canvas.set_xlim(*pane.xlim)
        ylims = dict(pane.ylims or {})
        if not ylims and pane.ylim is not None:
            ylims["magnitude"] = pane.ylim
        for panel in self._FRF_Y_PANELS:
            limits = ylims.get(panel)
            if limits is not None:
                canvas.set_ylim(panel, *limits)

    def _mark_frf_pane_stale(self, state, pane_idx):
        canvas = self._canvas_for_view_pane("frf", state, int(pane_idx))
        if canvas is not None:
            canvas.mark_stale()
            pane = state.panes[int(pane_idx)]
            if (
                getattr(canvas, "overlay_mode", None) and canvas.overlay_mode()
                and pane.result_binding is not None
            ):
                # The old overlay stays readable but is labelled 上次结果.
                canvas.set_overlay_status(
                    *self.frf_overlay_status(state.view_id, int(pane_idx), pane)
                )

    def _dirty_frf_pane(self, state, pane_idx, *, clear_effective=False):
        """Invalidate one pane's in-flight generation and stale its canvas."""

        idx = int(pane_idx)
        if not (0 <= idx < len(state.panes)):
            return
        if clear_effective and state.panes[idx].result_binding is None:
            state.panes[idx].effective_time_range = None
        self._reconcile_frf_result_validity(state, pane_indices=(idx,))

    def _on_frf_pair_changed(self, input_source, output_source):
        if self._applying_analysis_view:
            return
        _manager, state, _page, pane_idx, pane = self._active_frf_state()
        pane.sources = []
        pane.input_source = tuple(input_source) if input_source else None
        before = frozenset(pane.output_sources)
        _assign_single_pair_output(pane, output_source)
        self._clear_unapplied_frf_y_ranges(pane, before)
        self.inspector.frf_ctx.set_validation_message("")
        self._dirty_frf_pane(state, pane_idx, clear_effective=True)
        apply_range = getattr(self, "_apply_analysis_time_range", None)
        if callable(apply_range):
            apply_range("frf", state)

    def _on_frf_compute_params_changed(self, params):
        if self._applying_analysis_view:
            return
        _manager, state, _page, _pane_idx, _pane = self._active_frf_state()
        state.params.update(dict(params or {}))
        self._reconcile_frf_result_validity(state)

    def _reconcile_frf_result_validity(self, state, *, pane_indices=None):
        """An intent edit marks the accepted result pending; cache is not consent."""
        focused = self._frf_focused_pane_index(state)
        indices = range(len(state.panes)) if pane_indices is None else pane_indices
        for pane_idx in indices:
            if pane_idx == focused:
                self._sync_frf_validation_context(state, pane_idx)
            self._frf_coordinator.invalidate_pane(state.view_id, pane_idx)
            mark_pending(state.panes[pane_idx])
            self._mark_frf_pane_stale(state, pane_idx)
        self._sync_frf_effective_facts(state)

    def _on_frf_display_params_changed(self, params):
        if self._applying_analysis_view:
            return
        _manager, state, page, _pane_idx, _pane = self._active_frf_state()
        state.params.update(dict(params or {}))
        self._validate_comparison_links("frf")
        for idx in range(len(state.panes)):
            canvas = self._canvas_for_view_pane("frf", state, idx)
            if canvas is not None:
                canvas.set_display_params(params)

    @staticmethod
    def _frf_validate_array_shapes(time, signal, role):
        if time.ndim != 1 or signal.ndim != 1:
            raise FrfPreflightError(f"{role}通道与时间轴必须是一维数组")
        if len(time) != len(signal):
            raise FrfPreflightError(f"{role}通道与真实时间轴长度不一致")

    @classmethod
    def _frf_validate_time_axis(cls, time, signal, fs, role):
        cls._frf_validate_array_shapes(time, signal, role)
        if len(time) < 2:
            raise FrfPreflightError(f"{role}通道样本不足")
        if not np.isfinite(time).all() or not np.isfinite(signal).all():
            raise FrfPreflightError(f"{role}通道或时间轴包含非有限值")
        differences = np.diff(time)
        if np.any(differences <= 0):
            raise FrfPreflightError(f"{role}真实时间轴必须严格递增")
        nominal_dt = 1.0 / fs
        jitter = float(np.max(np.abs(differences - nominal_dt)) / nominal_dt)
        if jitter > DEFAULT_TIME_JITTER_TOLERANCE:
            raise FrfPreflightError(
                f"{role}真实时间轴不均匀（相对抖动 {jitter:.6g}）",
                code=FrfPreflightError.CODE_NONUNIFORM_TIME_AXIS,
            )

    @staticmethod
    def _frf_relative_jitter(time, fs):
        """Return max relative jitter vs ``1/fs``, or ``None`` if undefined."""
        arr = np.asarray(time, dtype=float)
        if arr.size < 2:
            return None
        try:
            sample_rate = float(fs)
        except (TypeError, ValueError):
            return None
        if not np.isfinite(sample_rate) or sample_rate <= 0:
            return None
        differences = np.diff(arr)
        if differences.size == 0 or np.any(differences <= 0):
            return None
        nominal_dt = 1.0 / sample_rate
        return float(np.max(np.abs(differences - nominal_dt)) / nominal_dt)

    def _frf_source_time(self, source, role):
        """Time, file Fs, and unit for one endpoint. Does not read samples."""
        if source is None:
            raise FrfPreflightError(f"请选择{role}通道")
        fid, channel = (str(source[0]), str(source[1]))
        fd = self.files.get(fid)
        if fd is None or channel not in fd.data.columns:
            raise FrfPreflightError(f"{role}来源或通道已不可用")
        try:
            fs = float(fd.fs)
        except (TypeError, ValueError) as exc:
            raise FrfPreflightError(f"{role}采样率无效") from exc
        if not np.isfinite(fs) or fs <= 0:
            raise FrfPreflightError(f"{role}采样率必须大于 0")
        time_source = str(getattr(fd, "_time_source", "") or "").lower()
        time_values = getattr(fd, "time_array", None)
        if time_values is None or time_source == "generated":
            raise FrfPreflightError(
                "FRF 需要真实时间轴，不能使用缺失或自动生成的时间轴；"
                "请加载带物理时间列的来源。"
            )
        try:
            time = np.asarray(time_values, dtype=np.float64)
        except (TypeError, ValueError) as exc:
            raise FrfPreflightError(f"{role}真实时间轴必须是一维数值数组") from exc
        if getattr(time, "ndim", None) != 1:
            raise FrfPreflightError(f"{role}通道与时间轴必须是一维数组")
        unit = str((getattr(fd, "channel_units", None) or {}).get(channel, "") or "")
        return (fid, channel), fd, time, fs, unit

    def _frf_source_arrays(self, source, role):
        key, fd, time, fs, unit = self._frf_source_time(source, role)
        _fid, channel = key
        raw_signal = fd.data[channel].to_numpy(copy=False)
        if np.iscomplexobj(raw_signal) or np.issubdtype(raw_signal.dtype, np.bool_):
            raise FrfPreflightError(f"{role}通道必须是实数数值")
        try:
            signal = np.asarray(raw_signal, dtype=np.float64)
        except (TypeError, ValueError) as exc:
            raise FrfPreflightError(f"{role}通道必须是实数数值") from exc
        self._frf_validate_array_shapes(time, signal, role)
        return key, fd, time, signal, fs, unit

    def _frf_requested_range_for_pane(self, state, pane):
        """Requested range for this pane, never another view's Inspector."""
        return self._normalize_analysis_time_range(pane.time_range)

    @staticmethod
    def _frf_rebuilt_span(cropped_time, analysis_fs):
        """Endpoints of the analysis grid without allocating ``arange(n)``.

        ``prepare_analysis_time_axis`` builds ``origin + arange(n) / fs`` only
        when materializing. The last sample of that grid is this scalar, which
        is what the job stores in the cache key.
        """
        count = int(getattr(cropped_time, "size", 0) or 0)
        origin = float(cropped_time[0]) if count else 0.0
        if count <= 1:
            return (origin, origin)
        end = float(origin + np.float64(count - 1) / np.float64(analysis_fs))
        return (origin, end)

    def _frf_prepare_native_pair(self, state, pane, input_fd, output_fd, *, materialize):
        """Native pair uses each channel's clock. Cross-rate runs only after an explicit align request."""
        from ...analysis_signal_prepare import prepare_native_frf_pair
        from ...io.import_limits import active_import_budget, analysis_request_byte_limit

        if input_fd is None or output_fd is None:
            raise FrfPreflightError("输入和输出必须来自同一个逻辑来源")
        input_key = tuple(pane.input_source)
        output_key = tuple(pane.output_source)
        if input_key == output_key:
            raise FrfPreflightError("输入和输出不能是同一通道")
        if input_key[0] != output_key[0]:
            raise FrfPreflightError("输入和输出必须来自同一个逻辑来源")
        requested = self._frf_requested_range_for_pane(state, pane)
        align = bool((getattr(state, "params", None) or {}).get("align_then_compute"))
        budget = active_import_budget()
        pair = prepare_native_frf_pair(
            input_fd, input_key[1], output_fd, output_key[1],
            requested_range=requested,
            align_then_compute=align,
            materialize=materialize,
            byte_limit=analysis_request_byte_limit(budget),
            resource_budget=budget,
            left_identity=input_key[1],
            right_identity=output_key[1],
        )
        if pair.status != "ready" or pair.left is None or pair.right is None:
            raise FrfPreflightError(pair.reason)
        target_fs = pair.left.target_fs
        if (
            target_fs is None
            or pair.right.target_fs is None
            or not np.isclose(float(target_fs), float(pair.right.target_fs), rtol=1e-9, atol=0.0)
        ):
            raise FrfPreflightError("两端 prepared 采样率不一致，不能计算频响")
        facts = dict(pair.alignment_facts)
        facts["method"] = pair.method
        facts["policy"] = "native"
        values_in = pair.left.values if materialize else None
        values_out = pair.right.values if materialize else None
        return {
            "input_key": input_key,
            "output_key": output_key,
            "input_fd": input_fd,
            "output_fd": output_fd,
            "input_time": pair.left.time,
            "output_time": pair.right.time,
            "n_samples": pair.left.output_count,
            "input_values": values_in,
            "output_values": values_out,
            "input_fs": float(target_fs),
            "input_unit": str((getattr(input_fd, "channel_units", None) or {}).get(input_key[1], "") or ""),
            "output_unit": str((getattr(output_fd, "channel_units", None) or {}).get(output_key[1], "") or ""),
            "requested_range": requested,
            "effective_range": pair.left.effective_range,
            "time_axis": facts,
        }

    def _frf_prepare_pair_samples(
        self, state, pane, *, validate_selected=True, _auto_rebuilt=False,
        materialize=True,
    ):
        """Crop on original time and describe this analysis request.

        ``materialize=False`` is the lookup description: same crop, alignment,
        and planned rate as the job, but no signal copies and no rebuilt grid.
        The job path keeps ``materialize=True``. Imported sources stay unchanged.
        """

        input_fd = self.files.get(pane.input_source[0]) if pane.input_source else None
        output_fd = self.files.get(pane.output_source[0]) if pane.output_source else None
        if ((pane.input_source and has_independent_time(input_fd, pane.input_source[1])) or
                (pane.output_source and has_independent_time(output_fd, pane.output_source[1]))):
            return self._frf_prepare_native_pair(
                state, pane, input_fd, output_fd, materialize=materialize,
            )

        if materialize:
            input_key, input_fd, input_time, input_values, input_fs, input_unit = (
                self._frf_source_arrays(pane.input_source, "输入")
            )
            (
                output_key, output_fd, output_time, output_values, output_fs,
                output_unit,
            ) = self._frf_source_arrays(pane.output_source, "输出")
        else:
            input_key, input_fd, input_time, input_fs, input_unit = (
                self._frf_source_time(pane.input_source, "输入")
            )
            output_key, output_fd, output_time, output_fs, output_unit = (
                self._frf_source_time(pane.output_source, "输出")
            )
            input_values = None
            output_values = None
        if input_key == output_key:
            raise FrfPreflightError("输入和输出不能是同一通道")
        if input_key[0] != output_key[0]:
            raise FrfPreflightError("输入和输出必须来自同一个逻辑来源")
        if not np.isclose(input_fs, output_fs, rtol=1e-9, atol=0.0):
            raise FrfPreflightError("输入和输出采样率不一致")
        if len(input_time) == 0 or len(output_time) == 0:
            raise FrfPreflightError("通道没有可用样本，请重新选择输入和输出。")

        from ...analysis_signal_prepare import frf_coverage_hint

        requested_range = self._frf_requested_range_for_pane(state, pane)
        common_lo = max(float(input_time[0]), float(output_time[0]))
        common_hi = min(float(input_time[-1]), float(output_time[-1]))
        full_overlap = (common_lo, common_hi)
        if requested_range is not None:
            common_lo = max(common_lo, float(requested_range[0]))
            common_hi = min(common_hi, float(requested_range[1]))
        if common_hi < common_lo:
            raise FrfPreflightError(frf_coverage_hint(*full_overlap, requested_range))

        input_mask = (input_time >= common_lo) & (input_time <= common_hi)
        output_mask = (output_time >= common_lo) & (output_time <= common_hi)
        input_time = input_time[input_mask]
        output_time = output_time[output_mask]
        if materialize:
            input_values = input_values[input_mask]
            output_values = output_values[output_mask]
        if len(input_time) == 0 or len(output_time) == 0:
            raise FrfPreflightError(frf_coverage_hint(*full_overlap, requested_range))

        time_facts = None
        cropped_input_time = input_time
        if validate_selected:
            # Selected-data validation intentionally follows the common
            # physical mask so jitter outside an explicitly requested range
            # stays irrelevant. Lookup passes the time crop in the signal
            # slot so the same jitter gate runs without reading samples.
            try:
                if materialize:
                    self._frf_validate_time_axis(
                        input_time, input_values, input_fs, "输入"
                    )
                    self._frf_validate_time_axis(
                        output_time, output_values, output_fs, "输出"
                    )
                else:
                    self._frf_validate_time_axis(
                        input_time, input_time, input_fs, "输入"
                    )
                    self._frf_validate_time_axis(
                        output_time, output_time, output_fs, "输出"
                    )
            except FrfPreflightError as issue:
                if (
                    issue.code != FrfPreflightError.CODE_NONUNIFORM_TIME_AXIS
                    or _auto_rebuilt
                ):
                    raise
                # Prove original pair alignment before assigning a common grid;
                # rebuilding independently could conceal a true timing mismatch.
                if len(input_time) != len(output_time) or not np.allclose(
                    input_time, output_time, rtol=0,
                    atol=DEFAULT_TIME_JITTER_TOLERANCE / input_fs,
                ):
                    raise FrfPreflightError("输入和输出真实时间轴未逐点对齐")
                from ...analysis_time_axis import prepare_analysis_time_axis
                prepared_time, input_fs, time_facts = prepare_analysis_time_axis(
                    input_time, input_fs,
                    time_source=getattr(input_fd, "_time_source", "column"),
                    materialize=materialize,
                )
                if materialize:
                    input_time = prepared_time
                    output_time = input_time.copy()
                    self._frf_validate_time_axis(
                        input_time, input_values, input_fs, "输入"
                    )
                    self._frf_validate_time_axis(
                        output_time, output_values, input_fs, "输出"
                    )
            if materialize or time_facts is None:
                if len(input_time) != len(output_time):
                    raise FrfPreflightError(
                        "应用同一物理范围后输入和输出样本数不一致"
                    )
                alignment_tolerance = DEFAULT_TIME_JITTER_TOLERANCE / input_fs
                max_difference = float(np.max(np.abs(input_time - output_time)))
                if max_difference > alignment_tolerance:
                    raise FrfPreflightError("输入和输出真实时间轴未逐点对齐")

        if time_facts is None or materialize:
            effective_range = (float(input_time[0]), float(input_time[-1]))
        else:
            effective_range = self._frf_rebuilt_span(cropped_input_time, input_fs)
        return {
            "input_key": input_key,
            "output_key": output_key,
            "input_fd": input_fd,
            "output_fd": output_fd,
            "input_time": input_time,
            "output_time": output_time,
            "input_values": input_values,
            "output_values": output_values,
            "input_fs": input_fs,
            "input_unit": input_unit,
            "output_unit": output_unit,
            "requested_range": requested_range,
            "effective_range": effective_range,
            "time_axis": time_facts,
        }

    def _frf_display_params_for_state(self, state):
        values = dict(self.inspector.frf_ctx.display_params())
        values.update({
            key: state.params[key]
            for key in values
            if key in state.params
        })
        return values

    def _frf_compute_values_for_state(self, state):
        """Compute fields of this view. The Inspector only shows them."""
        stored = getattr(state, "params", None) or {}
        defaults = FrfParams()
        values = {
            "estimator": defaults.estimator,
            "t_win_s": defaults.t_win_s,
            "overlap": defaults.overlap,
            "nfft_mode": defaults.nfft_mode,
            "nfft": defaults.nfft,
            "window": defaults.window,
            "periodic_window": defaults.periodic_window,
            "detrend": defaults.detrend,
            "align_then_compute": False,
        }
        values.update({
            key: stored[key]
            for key in values
            if key in stored
        })
        return values

    def _frf_canonical_params(self, state, analysis_fs):
        """Normalized compute params plus the analysis Fs the job will store."""
        raw = dict(self._frf_compute_values_for_state(state))
        align = bool(raw.pop("align_then_compute", False))
        try:
            params = FrfParams(**raw)
        except ValueError as exc:
            raise FrfPreflightError(str(exc)) from exc
        canonical = {"fs": float(analysis_fs), **params.__dict__, "align_then_compute": align}
        return params, canonical

    def _frf_translate_plan_error(self, exc):
        """``plan_frf_request``'s stable English identifiers -> Chinese copy.

        Literal matches only; an unrecognized message (future wording change,
        or a new upstream gate) is shown verbatim rather than swallowed.
        """
        message = str(exc)
        if message == "segment length must be at least 2 samples":
            return FrfPreflightError("FRF 段长必须至少包含 2 个样本")
        if message == (
            "FRF averaging requires at least 2 complete segments; "
            "shorten the window or enlarge the time range"
        ):
            return FrfPreflightError(
                "FRF 平均至少需要 2 个完整段；请缩短段长或扩大时间范围"
            )
        if message == "nfft must be greater than or equal to segment length":
            return FrfPreflightError("NFFT 不能小于段长样本数")
        if message == (
            "temporary complex-array memory exceeds the 64 MiB ceiling; "
            "reduce nfft"
        ):
            return FrfPreflightError("临时频谱缓冲区将超过 64 MiB 上限；请减小 NFFT")
        return FrfPreflightError(message)

    def _frf_pair_intent(self, pane, output_source=None):
        """Freeze one directed pair of ``pane``.

        ``output_source=None`` is the single-pair adapter: a multi-output pane
        answers no output there, so preparation refuses instead of picking
        the first pair.
        """
        output = output_source if output_source is not None else pane.output_source
        return _FrfPairIntent(
            input_source=tuple(pane.input_source) if pane.input_source else None,
            output_source=tuple(output) if output else None,
            time_range=(
                tuple(pane.time_range) if pane.time_range is not None else None
            ),
        )

    def _build_frf_candidate(
        self, state, pane_idx, *, force=False, output_source=None,
        request_snapshot=None,
    ):
        """Validate one directed pair and describe its job (plan T6).

        Light preflight first: a cache hit is recognised from the time-only
        description and copies nothing.  Otherwise the pair is fully
        validated now (data errors stay synchronous preflight errors) but
        the prepared arrays are dropped again -- the queued job holds only
        the frozen pair, the canonical params and expected facts, and
        re-materializes at the queue head (``_frf_prepare_queued_pair``).
        """
        idx = min(int(pane_idx), len(state.panes) - 1)
        pane = state.panes[idx]
        intent = self._frf_pair_intent(pane, output_source)
        state_intent = _FrfStateIntent(
            view_id=str(state.view_id),
            params=MappingProxyType(copy.deepcopy(dict(state.params or {}))),
        )
        # A shared jittered clock has an exact count from the original
        # indices. Build its grid only once, when this pair reaches the head.
        described = self._frf_prepare_pair_samples(state, intent, materialize=False)
        rebuild = (described.get("time_axis") or {}).get("method") == "record_mean_rebuild"
        if force and not rebuild:
            described = None
        if described is not None and not rebuild:
            _params, light_canonical = self._frf_canonical_params(
                state, described["input_fs"],
            )
            self._frf_apply_prepare_facts(light_canonical, described)
            light_key = self.analysis_caches["frf"].make_key(
                described["input_key"], described["output_key"],
                frf_compute_cache_params(light_canonical),
                described["effective_range"],
            )
            if self.analysis_caches["frf"].get(light_key) is None:
                described = None
        prepared = described
        if prepared is None:
            prepared = self._frf_prepare_pair_samples(state, intent)
        input_key = prepared["input_key"]
        output_key = prepared["output_key"]
        input_fd = prepared["input_fd"]
        output_fd = prepared["output_fd"]
        input_fs = prepared["input_fs"]

        params, canonical = self._frf_canonical_params(state, input_fs)
        self._frf_apply_prepare_facts(canonical, prepared)
        if described is None or rebuild:
            # Single source of truth for nperseg/noverlap/hop/segments shape
            # and its viability gates: ``plan_frf_request`` (compute_frf
            # runs the same call again once the job dispatches).  Do not
            # re-derive those formulas here.
            try:
                plan_frf_request(
                    n_samples=prepared["n_samples"] if rebuild else len(prepared["input_values"]),
                    fs=input_fs,
                    params=params,
                )
            except FrfRequestValidationError as exc:
                raise self._frf_translate_plan_error(exc) from exc

        effective_range = tuple(float(value) for value in prepared["effective_range"])
        pair_label = f"频响 {output_key[1]}/{input_key[1]} "
        job = DeferredAnalysisJob(partial(
            self._frf_prepare_queued_pair,
            state_intent, intent, params,
            float(input_fs), effective_range, pair_label, canonical.get("prepare_policy"),
        ))
        return {
            "view_id": state.view_id,
            "pane_idx": idx,
            "request_snapshot": (
                request_snapshot if request_snapshot is not None
                else snapshot_request(state, pane)
            ),
            "request_pane": pane,
            "input_source": input_key,
            "output_source": output_key,
            "params": canonical,
            "time_range": effective_range,
            "render_params": self._frf_display_params_for_state(state),
            "input_unit": prepared["input_unit"],
            "output_unit": prepared["output_unit"],
            "input_label": self._frf_source_label(input_fd, input_key),
            "output_label": self._frf_source_label(output_fd, output_key),
            "force": bool(force),
            "job": job,
        }

    @staticmethod
    def _frf_apply_prepare_facts(canonical, prepared):
        time_axis = prepared.get("time_axis")
        if isinstance(time_axis, dict) and time_axis.get("policy") == "native":
            canonical["prepare_method"] = time_axis.get("method")
            canonical["prepare_policy"] = time_axis.get("cache_policy") or "native"

    def _frf_prepare_queued_pair(
        self, state_intent, intent, params, expected_fs, expected_range, pair_label, expected_policy=None,
    ):
        """Queue head: materialize one pair, re-verify, reserve, copy.

        Runs on the service thread (``DeferredAnalysisJob.prepare``) only when
        the previous FRF work has drained, so a waiting item never holds the
        input/output samples or time axes.  The frozen intent is re-prepared
        with the same rules; if the source changed while queued (another
        analysis Fs or span) the pair is skipped with a retry hint instead of
        computing something other than what was requested.
        """
        try:
            prepared = self._frf_prepare_pair_samples(state_intent, intent)
        except FrfPreflightError as issue:
            raise AnalysisJobSkipped(str(issue)) from issue
        effective = tuple(float(value) for value in prepared["effective_range"])
        if (
            not np.isclose(float(prepared["input_fs"]), expected_fs, rtol=1e-12, atol=0.0)
            or effective != tuple(expected_range)
            or (prepared["time_axis"] or {}).get("cache_policy") != expected_policy
        ):
            raise AnalysisJobSkipped("来源数据在排队期间已变化，请重新计算")
        n_samples = len(prepared["input_values"])
        try:
            plan = plan_frf_request(n_samples=n_samples, fs=expected_fs, params=params)
        except FrfRequestValidationError as exc:
            raise AnalysisJobSkipped(str(self._frf_translate_plan_error(exc))) from exc
        peak = (
            estimate_frf_working_set(plan, n_samples=n_samples)
            + frf_pair_input_bytes(n_samples)
        )
        # Reserve before the four float64 copies exist, in the ledger shared
        # with the other analysis sections.
        try:
            hold = spectrogram_resources.admit_peak(peak, label=pair_label)
        except AnalysisBudgetError as refused:
            raise AnalysisJobSkipped(refused.user_text) from refused
        try:
            input_copy = np.array(prepared["input_values"], dtype=np.float64, copy=True)
            output_copy = np.array(prepared["output_values"], dtype=np.float64, copy=True)
            if (prepared["time_axis"] or {}).get("method") == "record_mean_rebuild":
                input_time = output_time = prepared["input_time"]  # private, read-only
            else:
                input_time = np.array(prepared["input_time"], dtype=np.float64, copy=True)
                output_time = np.array(prepared["output_time"], dtype=np.float64, copy=True)
        except BaseException:
            hold.release()
            raise
        time_axis = prepared["time_axis"]
        del prepared

        def job(worker):
            try:
                result = compute_frf(
                    input_copy,
                    output_copy,
                    fs=expected_fs,
                    params=params,
                    input_time=input_time,
                    output_time=output_time,
                    cancel_check=worker.cancelled,
                    progress=worker.progress.emit,
                )
            except FrfCancelled:
                # The service already settled a cooperative cancellation
                # and suppresses its result. Do not log it as a worker fault.
                if not worker.cancelled():
                    raise
                return None
            if time_axis is not None:
                from dataclasses import replace
                result = replace(result, effective=replace(
                    result.effective, time_axis=time_axis))
            return result

        return job, hold.release

    def _frf_unit_issue(self, pane) -> tuple[str, str]:
        """Multi-output unit check from the data's own channel units (S5)."""
        from ..dialogs.frf_outputs import frf_output_unit_issue

        if not pane.is_multi_output:
            return "", ""

        def unit(key):
            fd = self.files.get(key[0]) if key is not None else None
            units = getattr(fd, "channel_units", None) or {}
            return str(units.get(key[1], "") or "") if key is not None else ""

        return frf_output_unit_issue(
            unit(pane.input_source),
            [(str(key[1]), unit(key)) for key in pane.output_sources],
        )

    def _frf_unit_refusal(self, pane, *, units_confirmed=False) -> str:
        """Why a multi-output submission must not start, else ``""``.

        A known conflict is always refused (no automatic conversion in the
        first release); a missing unit needs this submission's explicit
        confirmation.  The Inspector disabling its button is only the UI
        side of this gate.
        """
        kind, message = self._frf_unit_issue(pane)
        if kind == "conflict":
            return message
        if kind == "unknown" and not units_confirmed:
            return f"{message}；勾选「单位未核实，按原值绘制」后才能计算"
        return ""

    def _frf_group_candidates(
        self, state, pane_idx, *, force=False, units_confirmed=False,
    ):
        """One candidate per output of a multi-output pane, selection order.

        Every pair shares one request snapshot (the whole intent); a pair
        whose preflight fails becomes a ``preflight_error`` candidate so it
        settles with its own reason while the others proceed.  A unit
        refusal (conflict, or a missing unit without this submission's
        confirmation) fails every pair before anything is built.
        """
        pane = state.panes[pane_idx]
        request = snapshot_request(state, pane)
        candidates = []
        refusal = self._frf_unit_refusal(pane, units_confirmed=units_confirmed)
        if refusal:
            return [
                {
                    "view_id": state.view_id,
                    "pane_idx": pane_idx,
                    "request_snapshot": request,
                    "request_pane": pane,
                    "input_source": pane.input_source,
                    "output_source": output,
                    "preflight_error": FrfPreflightError(refusal),
                }
                for output in pane.output_sources
            ]
        for output in pane.output_sources:
            try:
                candidates.append(self._build_frf_candidate(
                    state, pane_idx, force=force, output_source=output,
                    request_snapshot=request,
                ))
            except FrfPreflightError as issue:
                candidates.append({
                    "view_id": state.view_id,
                    "pane_idx": pane_idx,
                    "request_snapshot": request,
                    "request_pane": pane,
                    "input_source": pane.input_source,
                    "output_source": output,
                    "preflight_error": issue,
                })
        return candidates

    def _frf_source_versions(self, pane):
        """Freeze only verifiable metadata, never the arrays behind the job."""
        if not pane_has_frf_pair(pane):
            return None
        versions = []
        for fid, channel in (pane.input_source, *pane.output_sources):
            fd = self.files.get(fid)
            stamp = source_facts(fd, channel)
            if stamp is None:
                return None
            versions.append((stamp, fd._time_source, (fd.channel_units or {}).get(channel)))
        return tuple(versions)

    def _frf_request_in_flight(self, state, pane_idx, pane, versions):
        context = self._frf_coordinator.pending_request(state.view_id, pane_idx)
        if versions is None or context is None:
            return False
        request = context.get("request_snapshot")
        # With the same source clocks, requested range and alignment policy,
        # every pair keeps its prepared Fs and effective range. Rebuilding the
        # keys from scratch would allocate full-size time masks on every click.
        return (
            context.get("request_pane") is pane
            and context.get("source_versions") == versions
            and context["request_view"]() is state
            and request is not None and request.revision == pane.request_revision
            and request.input_source == pane.input_source
            and request.output_sources == tuple(pane.output_sources)
            and request.time_range == pane.time_range
            and frf_compute_cache_params(request.params) == frf_compute_cache_params(state.params)
        )

    def do_frf(self, force=False):
        if not self._offer_analysis_time_range_before_compute("frf"):
            return False
        self._capture_active_analysis_view("frf")
        _manager, state, page, pane_idx, pane = self._active_frf_state()
        units_confirmed = False
        if pane.is_multi_output and pane.input_source is not None:
            # The unit gate is enforced here, not only by the disabled
            # button: refused before anything is superseded or submitted.
            confirmation = self.inspector.frf_ctx.consume_unit_confirmation()
            units_confirmed = confirmation == (
                pane.input_source, tuple(pane.output_sources),
            )
            refusal = self._frf_unit_refusal(pane, units_confirmed=units_confirmed)
            if refusal:
                self.inspector.frf_ctx.set_validation_message(refusal)
                self.statusBar.showMessage(f"频响未提交：{refusal}")
                return False
        versions = self._frf_source_versions(pane)
        if not force and self._frf_request_in_flight(state, pane_idx, pane, versions):
            return False
        # A retry supersedes the accepted request even when preflight fails
        # or the service suppresses terminal callbacks after cancellation.
        # Keep the coordinator's cross-pane queue/replacement policy intact.
        mark_pending(pane)
        self._mark_frf_pane_stale(state, pane_idx)
        self._sync_frf_effective_facts(state)
        if pane.is_multi_output and pane.input_source is not None:
            # One request for the focused pane: every directed pair is
            # registered at once, the generation advances once.
            candidates = self._frf_group_candidates(
                state, pane_idx, force=force, units_confirmed=units_confirmed,
            )
            for candidate in candidates:
                candidate.update(request_view=ref(state), source_versions=versions)
            self.inspector.frf_ctx.set_validation_message("")
            self._cancel_frf_page_transition_cover(state.view_id)
            canvas = self._dispatch_canvas("frf", state, pane_idx)
            if canvas is not None:
                canvas.show_progress()
            group = self._frf_coordinator.request_group(candidates)
            return group.submitted > 0
        try:
            candidate = self._build_frf_candidate(state, pane_idx, force=force)
        except FrfPreflightError as issue:
            context = {"view_id": state.view_id, "pane_idx": pane_idx}
            self._frf_coordinator.request({
                **context,
                "preflight_error": issue,
            })
            return False
        candidate.update(request_view=ref(state), source_versions=versions)
        self.inspector.frf_ctx.set_validation_message("")
        self._cancel_frf_page_transition_cover(state.view_id)
        canvas = self._dispatch_canvas("frf", state, pane_idx)
        if canvas is not None:
            canvas.show_progress()
        return self._frf_coordinator.request(candidate)

    def _recompute_restored_frf_view(self, view_id):
        """Dispatch every complete persisted pane without reading live combos."""

        state = self._frf_state_by_id(view_id)
        if state is None:
            return 0
        manager = self.analysis_managers["frf"]
        is_active = manager.get(manager.active) is state
        if is_active:
            self.chart_stack.ensure_analysis_page_ready("frf")
        page = self._analysis_page("frf")
        submitted = 0
        for pane_idx, pane in enumerate(state.panes):
            if not pane_has_frf_pair(pane):
                continue
            blocker = getattr(self, "_analysis_restore_time_range_block_reason", None)
            if callable(blocker):
                reason = blocker("frf", state, pane_idx)
                if reason:
                    self._frf_coordinator.request({
                        "view_id": state.view_id,
                        "pane_idx": pane_idx,
                        "preflight_error": FrfPreflightError(reason),
                    })
                    continue
            if pane.is_multi_output:
                if is_active and pane_idx < page.pane_count():
                    self._cancel_frf_page_transition_cover(state.view_id)
                    page.pane_canvas(pane_idx).show_progress()
                group = self._frf_coordinator.request_group(
                    self._frf_group_candidates(state, pane_idx)
                )
                submitted += group.submitted > 0
                continue
            try:
                candidate = self._build_frf_candidate(state, pane_idx)
            except FrfPreflightError as issue:
                self._frf_coordinator.request({
                    "view_id": state.view_id,
                    "pane_idx": pane_idx,
                    "preflight_error": issue,
                })
                continue
            if is_active and pane_idx < page.pane_count():
                self._cancel_frf_page_transition_cover(state.view_id)
                page.pane_canvas(pane_idx).show_progress()
            submitted += bool(self._frf_coordinator.request(candidate))
        return submitted

    def _on_frf_job_queued(self, context):
        self._refresh_frf_progress()
        state = self._frf_state_by_id(context.get("view_id"))
        if state is self.analysis_managers["frf"].get(
            self.analysis_managers["frf"].active
        ):
            pane_idx = int(context.get("pane_idx", 0))
            page = self._analysis_page("frf")
            if 0 <= pane_idx < page.pane_count():
                self._cancel_frf_page_transition_cover(state.view_id)
                page.pane_canvas(pane_idx).show_progress()

    def _cancel_frf_progress(self):
        group = self._frf_coordinator.pending_group()
        if (group is not None and group.grouped
                and group is self._active_compute_progress_token):
            self._frf_coordinator.cancel_group(group.view_id, group.pane_idx)

    def _resume_frf_progress(self):
        # A temporary import or render may have taken the shared bar.
        if (self._active_compute_progress_token is None
                and self._analysis_jobs.progress_token("frf") is not None):
            self._refresh_frf_progress()

    def _on_frf_job_settled(self, section, context, outcome):
        if section == "frf" and self._analysis_jobs.progress_token("frf") is not None:
            self._refresh_frf_progress()

    def _refresh_frf_progress(self):
        """Use the FIFO head as the progress token, independent of pane focus."""
        jobs = self._analysis_jobs
        previous = jobs.progress_token("frf")
        group = self._frf_coordinator.pending_group()
        if group is None:
            if previous is not None:
                jobs.clear_progress_token("frf")
                self._finish_compute_progress(token=previous)
            return
        jobs.set_progress_token("frf", group)
        active = self._active_compute_progress_token
        if (self._import_progress_token is not None or self._restore_progress_token() is not None
                or (active is not None and previous is not None and active is not previous)):
            return
        if active is not group:
            self._begin_compute_progress(
                "频响计算中", total=1000, token=group, process_events=False,
            )
        if group.grouped:
            run = group.run
            state = self._frf_state_by_id(group.view_id)
            name = state.name if state is not None else "View"
            pane = f"窗格 {group.pane_idx + 1}"
            self._update_compute_progress(
                run.settled_count, run.total,
                label=f"频响 已处理 {run.settled_count}/{run.total} · {pane}",
                token=group, task=ProgressTask(f"{pane} 所在视图", name),
            )

    def _on_frf_job_progress(self, done, total):
        # Section percentages include other panes and discarded work. A
        # multi-output group counts its own logical pairs on settlement.
        group = self._analysis_jobs.progress_token("frf")
        if group is not None and not group.grouped:
            self._update_compute_progress(done, total, label="频响计算中", token=group)
        if done == total and not self._analysis_jobs.is_running("frf"):
            self._finish_analysis_restore_if_idle()

    def _frf_state_by_id(self, view_id):
        target = str(view_id or "")
        for state in self.analysis_managers["frf"].views:
            if state.view_id == target:
                return state
        return None

    @staticmethod
    def _frf_source_label(file, source):
        return f"{file.short_name} · {source[1]}" if file is not None else source[1]

    def _frf_render_context_for_pane(self, pane, *, include_file=False):
        input_source = pane.input_source
        output_source = pane.output_source
        if input_source is None or output_source is None:
            return {}
        input_fd = self.files.get(input_source[0])
        output_fd = self.files.get(output_source[0])
        return {
            "input_source": input_source,
            "output_source": output_source,
            "input_unit": "" if input_fd is None else str(
                input_fd.channel_units.get(input_source[1], "") or ""
            ),
            "output_unit": "" if output_fd is None else str(
                output_fd.channel_units.get(output_source[1], "") or ""
            ),
            "input_label": self._frf_source_label(input_fd if include_file else None, input_source),
            "output_label": self._frf_source_label(output_fd if include_file else None, output_source),
        }

    def _on_frf_group_pair_ready(self, context, result, cache_hit):
        """One successful pair of a group (plan T6, spec S7).

        The binding always holds the group's successful keys so far, in
        selection order: the first success replaces the previous picture's
        keys, later ones are merged by selection order -- never overwritten
        by whichever pair finished last.  Only a current group whose request
        revision still matches the pane may bind.
        """
        group = context["frf_group"]
        state = self._frf_state_by_id(context.get("view_id"))
        pane_idx = int(context.get("pane_idx", 0))
        if state is None or not (0 <= pane_idx < len(state.panes)) or not group.current:
            self._unpublish_analysis_completion("frf", context)
            return
        pane = state.panes[pane_idx]
        request = context.get("request_snapshot")
        keys = group.successful_keys()
        if group.outputs_before is None:
            group.outputs_before = _frf_applied_outputs(pane)
        if (
            context.get("request_pane") is not pane
            or request is None or not keys
            or not bind_result(pane, request, keys)
        ):
            self._unpublish_analysis_completion("frf", context)
            return
        _refit_y_if_outputs_changed(pane, group.outputs_before)
        self._replace_analysis_pane_pins("frf", state.view_id, pane_idx, keys)
        # Each pair keeps its own effective range on its key; the pane-level
        # field describes a single pair only.
        pane.effective_time_range = None
        if not self._analysis_completion_is_visible("frf", context):
            return
        # One redraw per event turn: synchronous cache hits of a group land
        # here back to back and must not rebuild the picture N times.
        self._schedule_frf_overlay_render(state.view_id, pane_idx)

    def _on_frf_group_finished(self, group):
        """Close one group: status, zero-success error, one overview publish."""
        if not group.grouped or not group.current:
            return
        state = self._frf_state_by_id(group.view_id)
        if state is None or not (0 <= group.pane_idx < len(state.panes)):
            return
        pane = state.panes[group.pane_idx]
        run = group.run
        successes = group.successful_keys()
        total = run.total
        failures = [
            (pair, run.reason(pair)) for pair in run.targets
            if run.outcome(pair) not in ("hit", "computed")
        ]
        on_screen = (
            self.chart_stack.current_mode() == "frf"
            and self._frf_focused_pane_index(state) == group.pane_idx
        )
        cancelled = run.counts()["cancelled"]
        if cancelled and on_screen:
            self._sync_frf_effective_facts(state)
        if successes:
            canvas = self._canvas_for_view_pane("frf", state, group.pane_idx)
            if canvas is not None and getattr(canvas, "overlay_mode", None) and canvas.overlay_mode():
                canvas.set_overlay_status(
                    *self.frf_overlay_status(group.view_id, group.pane_idx, pane)
                )
            notify_ultraview_plot(self, "frf", "frf-plot")
            if on_screen:
                detail = "；".join(
                    f"{pair[1][1]}: {reason or '未完成'}" for pair, reason in failures
                )
                text = f"频响完成 {len(successes)}/{total}"
                self.statusBar.showMessage(f"{text} · {detail}" if detail else text)
                if len(failures) > cancelled:
                    self.inspector.frf_ctx.set_validation_message(
                        f"{len(failures)} 对未完成：{detail}", retryable=True,
                    )
                else:
                    self.inspector.frf_ctx.set_validation_message("")
            return
        # Zero successes: the previous group stays, explicitly stale.
        message = "；".join(
            f"{pair[1][1]}: {reason or '未完成'}" for pair, reason in failures
        ) or "频响未完成"
        if pane.result_binding is not None and not pane.result_binding.stale:
            mark_pending(pane)
        canvas = self._canvas_for_view_pane("frf", state, group.pane_idx)
        if canvas is not None:
            self._cancel_frf_page_transition_cover(state.view_id)
            if cancelled == total:
                canvas.set_state("cancelled")
            else:
                canvas.show_error(message)
        if cancelled == total:
            if on_screen:
                self.statusBar.showMessage("频响计算已取消")
            return
        if on_screen:
            self._sync_frf_validation_context(state, group.pane_idx)
            self.inspector.frf_ctx.set_validation_message(message, retryable=True)
            self.statusBar.showMessage(f"频响错误: {message}")
            self.toast(message, "error")

    def _on_frf_render_requested(self, context, result, cache_hit):
        if context.get("frf_group") is not None:
            self._on_frf_group_pair_ready(context, result, cache_hit)
            return
        state = self._frf_state_by_id(context.get("view_id"))
        if state is None:
            self._unpublish_analysis_completion("frf", context)
            return
        pane_idx = int(context.get("pane_idx", 0))
        if not (0 <= pane_idx < len(state.panes)):
            self._unpublish_analysis_completion("frf", context)
            return
        pane = state.panes[pane_idx]
        request = context.get("request_snapshot")
        key = context.get("analysis_key")
        outputs_before = _frf_applied_outputs(pane)
        if (
            context.get("request_pane") is not pane
            or request is None or key is None
            or not bind_result(pane, request, (key,))
        ):
            self._unpublish_analysis_completion("frf", context)
            return
        _refit_y_if_outputs_changed(pane, outputs_before)
        self._replace_analysis_pane_pins("frf", state.view_id, pane_idx, (key,))
        pane.effective_time_range = (
            float(result.effective.time_start),
            float(result.effective.time_end),
        )
        if not self._analysis_completion_is_visible("frf", context):
            return
        canvas = self._canvas_for_completion("frf", state.view_id, pane_idx)
        if canvas is None:
            return
        render_context = self._frf_bound_context_for_pane(pane)
        render_context.update({
            key: context[key]
            for key in (
                "input_unit", "output_unit", "input_label", "output_label"
            )
            if key in context
        })
        self._cancel_frf_page_transition_cover(state.view_id)
        owner = self._frf_picture_owner(state, pane_idx)
        canvas.set_result(
            result,
            # Presentation controls do not invalidate compute. A job may
            # complete after the user changed them, so render with the current
            # persisted View values rather than the submission snapshot.
            display_params=self._frf_display_params_for_state(state),
            context=render_context,
        )
        canvas.bound_picture_owner = owner
        self._restore_frf_canvas_ranges(canvas, pane)
        notify_ultraview_plot(self, "frf", "frf-plot")
        focus_pane = (
            self._dispatch_focus_index("frf", state)
            if self._comparison_routes("frf")
            else self._analysis_page("frf").focused_index()
        )
        if pane_idx == focus_pane and self._completion_updates_focus("frf", context):
            self.inspector.frf_ctx.set_validation_message("")
            # Both the worker completion and the synchronous cache hit land
            # here, so the resident facts are filled exactly once per render.
            self._publish_frf_effective_facts(result)
        if (
            self.chart_stack.current_mode() == "frf"
            and self._frf_focused_pane_index(state) == pane_idx
        ):
            suffix = "（缓存）" if cache_hit else ""
            self.statusBar.showMessage(
                f"频响完成{suffix} · {result.effective.segments} 段 · "
                f"df {result.effective.df:g} Hz"
            )

    def _on_frf_failed(self, context, issue):
        if context.get("frf_group") is not None:
            # One pair of a group: its status and reason live on the group
            # (``frf_group_status``).  It never advances the pane revision
            # or paints an error over the others; a group with zero
            # successes is handled once in ``_on_frf_group_finished``.
            return
        message = str(issue)
        state = self._frf_state_by_id(context.get("view_id"))
        pane_idx = int(context.get("pane_idx", 0))
        if state is None or not 0 <= pane_idx < len(state.panes):
            return
        pane = state.panes[pane_idx]
        request = context.get("request_snapshot")
        if request is not None and (
            context.get("request_pane") is not pane
            or request.revision != pane.request_revision
        ):
            return
        mark_pending(pane)
        if self._frf_focused_pane_index(state) == pane_idx:
            self._sync_frf_effective_facts(state)
        if state is not None and self._analysis_completion_is_visible("frf", context):
            pane_idx = int(context.get("pane_idx", 0))
            canvas = self._canvas_for_completion("frf", state.view_id, pane_idx)
            if canvas is not None:
                self._cancel_frf_page_transition_cover(state.view_id)
                canvas.show_error(message)
            focus_pane = (
                self._dispatch_focus_index("frf", state)
                if self._comparison_routes("frf")
                else self._analysis_page("frf").focused_index()
            )
            if pane_idx == focus_pane and self._completion_updates_focus("frf", context):
                self._sync_frf_validation_context(state, pane_idx)
                self.inspector.frf_ctx.set_validation_message(message, retryable=True)
        if (
            self.chart_stack.current_mode() == "frf"
            and self._frf_focused_pane_index(state) == pane_idx
        ):
            self.statusBar.showMessage(f"频响错误: {message}")
            self.toast(message, "error")

    def _frf_cache_key_for_pane(self, state, pane):
        """Same key the job stored: analysis Fs plus the prepared span.

        Lookup uses current intent, including before a pane has run or after
        its range/pair changed back. The light time description does not
        copy either signal or allocate the rebuilt grid.
        """
        if (
            pane.input_source is None
            or pane.output_source is None
        ):
            return None
        try:
            described = self._frf_prepare_pair_samples(
                state, pane, materialize=False,
            )
            _params, canonical = self._frf_canonical_params(
                state, described["input_fs"],
            )
            time_axis = described.get("time_axis")
            if isinstance(time_axis, dict) and time_axis.get("policy") == "native":
                canonical["prepare_method"] = time_axis.get("method")
                canonical["prepare_policy"] = time_axis.get("cache_policy") or "native"
        except FrfPreflightError:
            return None
        return self.analysis_caches["frf"].make_key(
            described["input_key"],
            described["output_key"],
            frf_compute_cache_params(canonical),
            described["effective_range"],
        )

    def _render_frf_view_from_cache(self, state):
        page = self._analysis_page("frf")
        missing = False
        for pane_idx in range(min(page.pane_count(), len(state.panes))):
            restored = self._render_bound_frf_pane(
                state, pane_idx, page.pane_canvas(pane_idx),
            )
            missing = missing or not restored
        self._sync_frf_effective_facts(state)
        notify_ultraview_plot(self, "frf", "frf-restore-plot")
        if missing:
            self.statusBar.showMessage("参数/输入输出已就绪，点击计算频响")

    def _frf_pair_effective_range(self, state, pane, *, lightweight=False):
        return self._frf_prepare_pair_samples(
            state, pane, validate_selected=not lightweight
        )["effective_range"]

    @staticmethod
    def _same_range(left, right):
        return (
            left is not None
            and right is not None
            and np.allclose(left, right, rtol=0.0, atol=1e-12)
        )

    @staticmethod
    def _frf_time_view_signature(input_source, output_source, effective_range):
        return {
            "input": [str(input_source[0]), str(input_source[1])],
            "output": [str(output_source[0]), str(output_source[1])],
            "effective_time_range": [
                float(effective_range[0]), float(effective_range[1])
            ],
        }

    def _time_view_has_frf_signature(
        self, view, input_source, output_source, effective_range
    ):
        if view.time_alignment:
            return False
        raw = (view.axis_opts or {}).get("frf_source_signature")
        if not isinstance(raw, dict):
            return False
        try:
            stored_input = tuple(str(value) for value in raw["input"])
            stored_output = tuple(str(value) for value in raw["output"])
            stored_range = tuple(float(value) for value in raw["effective_time_range"])
        except (KeyError, TypeError, ValueError):
            return False
        return (
            stored_input == tuple(str(value) for value in input_source)
            and stored_output == tuple(str(value) for value in output_source)
            and self._same_range(stored_range, effective_range)
        )

    def frf_selected_pair(self, state, pane_idx):
        """``(input, output)`` the user is looking at in one pane.

        A multi-output pane answers with its CURRENT output (the canvas's
        effective focus, else the saved focus, else the first output); a
        single-pair pane with its only pair.  ``None`` when incomplete.
        """
        pane = state.panes[pane_idx]
        outputs = tuple(pane.output_sources)
        if pane.input_source is None or not outputs:
            return None
        if len(outputs) == 1:
            return tuple(pane.input_source), tuple(outputs[0])
        focus = None
        canvas = self._canvas_for_view_pane("frf", state, pane_idx)
        if canvas is not None and getattr(canvas, "overlay_mode", None) and canvas.overlay_mode():
            focus = canvas.focus_output()
        if focus not in outputs:
            focus = pane.frf_focus_output if pane.frf_focus_output in outputs else outputs[0]
        return tuple(pane.input_source), tuple(focus)

    def _frf_selected_pair_range(self, state, pane, pair):
        """That pair's REAL effective range: its own bound key, else preflight."""
        for key in self.frf_bound_pair_keys(pane):
            if (
                (key.input_fid, key.input_channel) == tuple(pair[0])
                and (key.output_fid, key.output_channel) == tuple(pair[1])
                and key.effective_time_range is not None
            ):
                return tuple(float(value) for value in key.effective_time_range)
        single = copy.copy(pane)
        single.set_output_sources([pair[1]])
        return self._frf_pair_effective_range(state, single)

    def _view_frf_pair_in_time_domain(self):
        _manager, state, _page, pane_idx, pane = self._active_frf_state()
        pair = self.frf_selected_pair(state, pane_idx)
        if pair is None:
            self.toast("请先选择 FRF 输入和输出", "warning")
            return -1
        try:
            effective_range = self._frf_selected_pair_range(state, pane, pair)
        except FrfPreflightError as issue:
            self.toast(str(issue), "warning")
            return -1
        input_source, output_source = pair
        title = f"频响 · {output_source[1]}/{input_source[1]}"
        target = None
        for idx, view in enumerate(self.view_manager.views):
            spec = CustomXAxisSpec.from_axis_opts(
                (view.axis_opts or {}).get("x_axis")
            )
            if (
                self._time_view_has_frf_signature(
                    view, input_source, output_source, effective_range
                )
                and spec.mode != CHANNEL_MODE
            ):
                target = idx
                break
        if target is None:
            target = self.view_manager.new_view()
            if target < 0:
                cap = self.view_manager.max_views
                self.toast(
                    f"时域 View 已达 {cap} 个；请先关闭一个 View 再重试",
                    "warning",
                )
                return -1
            view = self.view_manager.get(target)
            view.name = title
            view.attached_file_ids = list(dict.fromkeys(
                [str(input_source[0]), str(output_source[0])]
            ))
            view.checked = [input_source, output_source]
            view.hidden_channels = []
            colors = self._analysis_channel_color_map()
            view.colors = {
                key: colors[key] for key in view.checked if key in colors
            }
            view.plot_mode = "overlay"
            view.xlim = tuple(effective_range)
            axis_opts = dict(view.axis_opts or {})
            axis_opts.update({
                "x_axis": CustomXAxisSpec(mode="time").to_axis_opts(),
                "range_filter": {
                    "enabled": True,
                    "start": float(effective_range[0]),
                    "end": float(effective_range[1]),
                },
                "frf_source_signature": self._frf_time_view_signature(
                    input_source, output_source, effective_range
                ),
            })
            view.axis_opts = axis_opts
            self.view_manager.views_changed.emit()
        else:
            view = self.view_manager.get(target)
            # Re-assert the dedicated contract if the user panned or temporarily
            # edited the view after it was created; the canonical signature,
            # not the presentation name, determines reuse.
            view.attached_file_ids = list(dict.fromkeys(
                [str(input_source[0]), str(output_source[0])]
            ))
            view.checked = [input_source, output_source]
            view.hidden_channels = []
            view.xlim = tuple(effective_range)
            axis_opts = dict(view.axis_opts or {})
            axis_opts["x_axis"] = CustomXAxisSpec(mode="time").to_axis_opts()
            axis_opts["range_filter"] = {
                "enabled": True,
                "start": float(effective_range[0]),
                "end": float(effective_range[1]),
            }
            view.axis_opts = axis_opts
            self.view_manager.views_changed.emit()
        if self.view_manager.active != target:
            self.view_manager.set_active(target)
        self.toolbar._set_mode("time")
        self._apply_active_view(target)
        return target


__all__ = ["FrfMixin", "FrfPreflightError"]
