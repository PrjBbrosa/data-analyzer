"""MainWindow collaborator: multichannel heatmap Views (plan T2-T4, spec S2/S3/S7).

Owns everything a channel-tree or existing View submission needs
beyond the per-section compute adapters:

* building the frozen template and cheap source metadata (no sample reads),
* the Qt-free plan (``heatmap_targets``), re-planned and compared at submit,
* publishing the new Views as one ``ViewManager`` transaction and activating
  the first one at the platform-safe moment, by ``view_id``.

State written here lives on this object only (state-ownership ratchet); the
window is reached through its existing methods.
"""
from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass, replace
from functools import partial

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import QObject, QTimer, pyqtSignal

from ...io.signal_access import channel_in_source, has_independent_time
from ...ui_kit.qt_lifecycle import on_destroyed, weak_bound
from ..analysis_cache import AnalysisResultCache
from ..analysis_run_ledger import (
    CANCELLED,
    COMPUTED,
    FAILED,
    HIT,
    SKIPPED,
    STALE,
    AnalysisRunLedger,
)
from ..compute_feedback import partial_text
from ..inspector_sections._effective_facts import common_span_warning
from ..view_state import default_view_tab_color
from . import view_activation
from .analysis_source_scope import analysis_scope_fids
from .analysis_time_range import axis_extent
from .heatmap_targets import (
    FS_DEFERRED,
    FS_KNOWN,
    FS_UNKNOWN,
    HEATMAP_SECTIONS,
    HeatmapSourceInfo,
    HeatmapTemplate,
    heatmap_source_revision,
    independent_extent,
    NewTargetPlan,
    plan_existing_heatmap_views,
    plan_new_heatmap_views,
)


@dataclass(frozen=True)
class SubmitResult:
    """What a submission did.  ``created`` is empty unless Views were published."""

    accepted: bool
    message: str = ""
    created: tuple[str, ...] = ()
    run_id: int | None = None
    plan: NewTargetPlan | None = None
    targets: tuple[str, ...] = ()


def _heatmap_state_errors(state) -> list[str]:
    errors = list(state.validate(allow_overlay=False))
    panes = list(getattr(state, "panes", None) or ())
    if len(panes) != 1 or len(panes[0].sources) != 1:
        errors.append("a new heatmap target needs exactly one pane with one signal")
    return errors


_SERVICE_OUTCOMES = {
    "failed": FAILED,
    "skipped": SKIPPED,
    "cancelled": CANCELLED,
}

_OUTCOME_LABELS = {
    HIT: "缓存命中",
    COMPUTED: "已完成",
    SKIPPED: "已跳过",
    FAILED: "失败",
    CANCELLED: "已取消",
    STALE: "已失效",
}

_PHASE_LABELS = {"waiting": "等待", "preparing": "准备", "computing": "计算中"}

_SECTION_LABELS = {"fft_time": "时频", "order": "阶次"}


def _run_tag(ctx):
    if not isinstance(ctx, Mapping):
        return None
    tag = ctx.get("heatmap_run")
    if not isinstance(tag, tuple) or len(tag) != 2:
        return None
    return int(tag[0]), str(tag[1])


class HeatmapMultichannelController(QObject):
    """Plans, publishes and dispatches multichannel heatmap targets.

    Every submitted target is registered in a per-section
    :class:`AnalysisRunLedger` *before* any cache hit can settle it.  The job
    service's ``settled`` signal (exactly once per queued item, including
    cancellations) closes each queued target; synchronous cache hits and
    preflight refusals are closed by the dispatcher's return value.
    """

    # (section, run_id): a target changed phase or reached its terminal state.
    run_updated = pyqtSignal(str, int)
    # (section, run_id): every target is terminal and the run owns progress.
    run_finished = pyqtSignal(str, int)

    def __init__(self, window, parent=None):
        super().__init__(parent)
        self._window = window
        from .heatmap_selection import HeatmapSelection
        self.selection = HeatmapSelection(self, window)
        # Preview and cache prediction share scalars only, never signal arrays.
        self.order_revolutions = AnalysisResultCache(capacity=32)
        self.order_periods = AnalysisResultCache(capacity=32)
        # One deferred activation per section. Session teardown revokes all.
        self._pending_activation: dict[str, tuple] = {}
        self._picker_session = 0
        self._ledgers = {section: AnalysisRunLedger() for section in HEATMAP_SECTIONS}
        # Latest run object per section; kept after completion for the UI.
        self._runs: dict[str, object] = {}
        self._batches: dict[tuple[str, int], int] = {}
        self._reasons: dict[tuple[str, int, str], str] = {}
        self._status_dialogs: dict[str, object] = {}
        self._status = None
        # Names captured at submit so a closed target still reads well.
        self._target_names: dict[tuple[str, str], str] = {}
        self.run_updated.connect(self._refresh_status)
        jobs = getattr(window, "_analysis_jobs", None)
        if jobs is not None:
            jobs.settled.connect(self._on_job_settled)
            jobs.failed.connect(self._on_job_reason)
            jobs.skipped.connect(self._on_job_reason)

    # -- metadata -----------------------------------------------------------

    def _manager(self, section):
        return self._window.analysis_managers[section]

    def input_revision(self, key):
        """Metadata-only identity for waiting and in-flight jobs."""
        if not key:
            return None
        fid, channel = key
        fd = self._window.files.get(fid)
        if fd is None or getattr(fd, "source_closed", False):
            return None
        # Direct order jobs can also use a frame without a navigator catalog.
        catalog = getattr(fd, "get_signal_channels", None)
        available = channel in catalog() if catalog else channel_in_source(fd, channel)
        if not available:
            return None
        return heatmap_source_revision(fd, channel)

    def template_state(self, section):
        """Focused View and pane (comparison focus wins), as the button uses."""
        window = self._window
        state = window._analysis_state_for_dispatch(section)
        pane_idx = window._dispatch_focus_index(section, state)
        return state, int(pane_idx)

    def source_infos(self, section, state=None) -> dict:
        """Cheap per-signal metadata for the template View's attached sources.

        In-memory sources expose their clock and Fs directly.  Native
        independent-clock channels expose timestamp endpoints for one
        continuous segment. Sample reads and Fs resolution stay deferred.
        """
        window = self._window
        if state is None:
            state, _pane = self.template_state(section)
        files = window.files
        out = {}
        for fid in analysis_scope_fids(state, files):
            fd = files.get(fid)
            if fd is None:
                continue
            label = str(getattr(fd, "short_name", None) or getattr(fd, "filename", fid))
            units = getattr(fd, "channel_units", None) or {}
            extent = None
            checked_extent = False
            for channel in fd.get_signal_channels():
                token = heatmap_source_revision(fd, channel)
                key = (str(fid), str(channel))
                unit = str(units.get(channel, "") or "")
                if has_independent_time(fd, channel):
                    out[key] = HeatmapSourceInfo(
                        fid=key[0], channel=key[1], source_label=label, unit=unit,
                        fs=None, fs_status=FS_DEFERRED,
                        extent=independent_extent(fd, channel), token=token,
                    )
                    continue
                if not checked_extent:
                    axis = getattr(fd, "time_array", None)
                    if axis is not None and len(axis):
                        extent = axis_extent((axis[0], axis[-1]))
                    checked_extent = True
                try:
                    fs = float(fd.fs)
                except (TypeError, ValueError, AttributeError):
                    fs = None
                status = FS_KNOWN
                if fs is None or not np.isfinite(fs) or fs <= 0:
                    fs, status = None, FS_UNKNOWN
                out[key] = HeatmapSourceInfo(
                    fid=key[0], channel=key[1], source_label=label, unit=unit,
                    fs=fs, fs_status=status,
                    extent=extent,
                    token=token,
                )
        return out

    def clear_drafts(self):
        self.selection.clear()
        self.order_revolutions.clear()
        self.order_periods.clear()

    def refresh_selection(self, section):
        self.selection.project(section)

    def can_reuse_blank(self, section):
        return self.selection.can_reuse_blank(section)

    def build_template(self, section, state, pane_idx, time_range) -> HeatmapTemplate:
        window = self._window
        pane = state.panes[pane_idx]
        params = copy.deepcopy(dict(state.params or {}))
        rpm_mode = None
        if section == "order":
            rpm_mode = "manual" if params.get("rpm_mode") == "manual" else "channel"
        rpm_source = tuple(pane.rpm_source) if rpm_mode == "channel" and pane.rpm_source else None
        rpm_revision = None
        rpm_label = ""
        rpm_available = True
        if rpm_source is not None:
            fd = window.files.get(rpm_source[0])
            rpm_revision = self.input_revision(rpm_source)
            rpm_available = rpm_revision is not None and rpm_source[0] in state.attached_file_ids
            if rpm_available:
                rpm_label = f"{getattr(fd, 'short_name', rpm_source[0])} / {rpm_source[1]}"
        return HeatmapTemplate(
            section=section,
            view_id=str(state.view_id),
            view_name=str(state.name),
            pane_index=int(pane_idx),
            params=params,
            preset_baseline=copy.deepcopy(getattr(state, "preset_baseline", None)),
            time_range=tuple(time_range) if time_range is not None else None,
            rpm_mode=rpm_mode,
            rpm_source=rpm_source,
            rpm_label=rpm_label,
            rpm_available=rpm_available,
            revision=(
                id(state), id(pane), tuple(state.attached_file_ids),
                tuple(tuple(item) for item in pane.sources or ()),
                pane.time_range,
                rpm_revision,
            ),
        )

    # -- planning -----------------------------------------------------------

    def plan_new(self, section, selected_keys, time_range, *, template=None,
                 reuse_blank=False) -> NewTargetPlan:
        """Plan from the *current* template; no widget, View or array is touched."""
        if section not in HEATMAP_SECTIONS:
            raise ValueError(f"not a heatmap section: {section!r}")
        state, pane_idx = self.template_state(section)
        if template is None:
            template = self.build_template(section, state, pane_idx, time_range)
        manager = self._manager(section)
        blank = state if reuse_blank and manager.get(manager.active) is state else None
        return plan_new_heatmap_views(
            template,
            selected_keys,
            self.source_infos(section, state),
            view_count=len(manager.views),
            max_views=int(manager.max_views),
            existing_names=[view.name for view in manager.views if view is not blank],
            blank_state=blank,
            tab_color_for=default_view_tab_color,
            auto_reference_for=partial(self._auto_db_reference, section, template.params),
        )

    def _auto_db_reference(self, section, params, key) -> float:
        return self._window._resolve_db_reference_for_source(
            section, key, params=dict(params),
        ).value

    def plan_existing(self, section):
        window = self._window
        manager = self._manager(section)
        infos = {}
        for state in manager.views:
            infos.update(self.source_infos(section, state))
        ctrl = window._analysis_context.time_range
        # Do not resolve native axes just to list a View. Only a selected
        # draft needs its signature and coverage checked before confirmation.
        rows = plan_existing_heatmap_views(
            section, list(manager.views), infos,
            loaded_fids=list(window.files), draft_view_ids=(),
        )
        return tuple(
            replace(row, range_text=row.range_text + " · 待确认")
            if row.selectable and ctrl.draft_for(section, row.view_id, 0) else row
            for row in rows
        )

    # -- submission ---------------------------------------------------------

    def submit_new(self, section, plan: NewTargetPlan, *, time_range=None,
                   reuse_blank=False) -> SubmitResult:
        """Re-check, publish atomically, activate the first target.

        Zero Views are created unless every check passes: the plan still
        matches a fresh re-plan (template, candidates, params, capacity), no
        selected row is blocked and the section is not computing.
        """
        window = self._window
        if plan is None or not plan.rows:
            return SubmitResult(False, "未选择任何信号")
        jobs = getattr(window, "_analysis_jobs", None)
        if self.activation_pending(section) or (jobs is not None and jobs.is_busy(section)):
            return SubmitResult(False, "该分析区正在计算，请等待完成或取消后再提交", plan=plan)
        fresh = self.plan_new(
            section, [row.key for row in plan.rows], time_range,
            reuse_blank=reuse_blank and self.can_reuse_blank(section),
        )
        if fresh.fingerprint != plan.fingerprint:
            return SubmitResult(False, "模板、来源或参数已变化，预览已刷新，请核对后再提交", plan=fresh)
        if fresh.capacity_error:
            return SubmitResult(False, fresh.capacity_error, plan=fresh)
        if fresh.blocked_rows:
            first = fresh.blocked_rows[0]
            return SubmitResult(
                False, f"{first.full_label}：{first.blockers[0]}", plan=fresh,
            )
        targets = self.publish(section, fresh.states, reuse_blank=fresh.reuse_blank)
        if targets is None:
            return SubmitResult(False, "无法创建 View（容量或身份校验未通过）", plan=fresh)
        dispatched = self.compute_targets(section, targets)
        return SubmitResult(
            True, f"已新建 {fresh.new_count} 个 View",
            created=fresh.created, run_id=dispatched.run_id, plan=fresh, targets=targets,
        )

    def publish(self, section, states, *, reuse_blank=False) -> tuple[str, ...] | None:
        """One ``views_changed`` for the whole group, then a safe activation."""
        manager = self._manager(section)
        origin = manager.get(manager.active)
        focus, pane_idx = self.template_state(section)
        focus_pane = focus.panes[pane_idx]
        indexes = manager.append_states_atomic(
            states, validate=_heatmap_state_errors,
            replace_first=origin if reuse_blank else None,
            before_replace=self._window._imports.transfer_target if reuse_blank else None,
        )
        if indexes is None:
            return None
        targets = tuple(str(state.view_id) for state in states)
        if not targets:
            return targets
        if reuse_blank:
            if manager.get(manager.active) is states[0] and self._window.chart_stack.current_mode() == section:
                self._window._on_analysis_view_switched(section, manager.active)
        else:
            first = targets[0]
            self._pending_activation[section] = (first, origin, focus_pane, states[0])
            activate = partial(self._activate_deferred, section, first, str(origin.view_id))
            if view_activation.defer_new_view_activation_after_pointer_release():
                QTimer.singleShot(0, activate)
            else:
                activate()
        return targets

    def activation_pending(self, section) -> bool:
        return section in self._pending_activation

    def _activate(self, section, view_id) -> bool:
        manager = self._manager(section)
        for idx, state in enumerate(manager.views):
            if str(state.view_id) == str(view_id):
                self._window._on_analysis_switch(section, idx)
                return True
        return False

    def _activate_deferred(self, section, view_id, origin):
        pending = self._pending_activation.get(section)
        if pending is None or pending[0] != view_id or str(pending[1].view_id) != origin:
            return
        del self._pending_activation[section]
        if sip.isdeleted(self) or self._window.chart_stack.current_mode() != section:
            return
        manager = self._manager(section)
        if not manager.views:
            return
        focus, pane_idx = self.template_state(section)
        if (manager.get(manager.active) is not pending[1]
                or focus.panes[pane_idx] is not pending[2]
                or not any(s is pending[3] for s in manager.views)):
            self.refresh_selection(section)
            return
        self._activate(section, view_id)

    # -- user entry (T4) ----------------------------------------------------

    def open_picker(self, section, kind="existing") -> SubmitResult | None:
        """The View tab menu targets the whole section, independent of tree selection."""
        if section not in HEATMAP_SECTIONS or kind != "existing":
            return None
        window = self._window
        if self.activation_pending(section) or window._analysis_jobs.is_busy(section):
            window.toast("该分析区正在计算，请等待完成或取消后再提交", "warning")
            return None
        # Settle the focused View's legal Inspector edits first (same as the
        # primary button); the picker itself never writes back.
        if window.chart_stack.current_mode() == section:
            window._flush_pending_analysis_param_edit(section)
            window._sync_active_analysis_params(section)
        return self._open_existing(section)

    def _exec_dialog(self, dialog) -> int:
        """Test seam: run a picker modally."""
        return dialog.exec_()

    def _open_existing(self, section):
        from ..dialogs.heatmap_targets import HeatmapExistingTargetsDialog

        window = self._window
        origin = self._existing_origin(section)
        if origin is None:
            return None
        rows = self.plan_existing(section)
        shown = self._existing_snapshot(section, rows)
        dialog = HeatmapExistingTargetsDialog(
            window,
            section_label=_SECTION_LABELS[section],
            rows=rows,
            submitter=partial(self._submit_existing_from_dialog, section, origin, shown),
        )
        try:
            self._exec_dialog(dialog)
            return dialog.result_value
        finally:
            dialog.deleteLater()

    def _existing_origin(self, section):
        """The active tab and focused pane can differ during comparison."""
        manager = self._manager(section)
        if self._window.chart_stack.current_mode() != section or not manager.views:
            return None
        focused, index = self.template_state(section)
        return (
            self._picker_session, manager.get(manager.active).view_id,
            focused.view_id, index, id(focused.panes[index]),
        )

    def _existing_snapshot(self, section, rows):
        ctrl = self._window._analysis_context.time_range
        return {
            row.view_id: (row, ctrl.draft_for(section, row.view_id, 0))
            for row in rows if row.selectable
        }

    def _submit_existing_from_dialog(self, section, origin, shown, view_ids):
        """Confirm only selected ranges, then apply all decisions together."""
        window = self._window

        def unchanged():
            if (self._existing_origin(section) != origin or self.activation_pending(section)
                    or window._analysis_jobs.is_busy(section)):
                return False
            now = self._existing_snapshot(section, self.plan_existing(section))
            return all(key in shown and shown[key] == now.get(key) for key in view_ids)

        changed = SubmitResult(False, "工作区、焦点、目标或任务状态已变化，请重新打开列表核对")
        if not view_ids or not unchanged():
            return changed
        decisions = []
        order_panes = {}
        for key in view_ids:
            state = window._analysis_state_by_id(section, key)
            pane = state.panes[0]
            if section == "order" and state.params.get("rpm_mode") != "manual":
                order_panes[key] = pane, pane.rpm_source, self.input_revision(pane.rpm_source)
            draft = shown[key][1]
            if draft is None:
                # Known range failures are disabled by the planner. Deferred
                # native bounds checks belong to each worker's queue head.
                continue
            signature = window._analysis_source_signature_for_pane(section, pane, state)
            if draft.source_signature != signature:
                return SubmitResult(False, f"{state.name} 的区间草稿来源已变化，请在该页重新核对区间")
            conflicts = window._analysis_time_range_conflicts(
                section, state, [{"pane_idx": 0, "signature": signature}],
            )
            if not conflicts:
                continue
            first = conflicts[0].get("range") or (0.0, 0.0)
            choice = window._ask_use_local_time_range(*first, conflicts)
            if choice not in ("local", "align", "full"):
                return SubmitResult(False, "已取消，未修改任何区间")
            if not unchanged():
                return changed
            candidates = window._freeze_analysis_time_range_candidates(
                section, state, conflicts, choice,
            )
            if not candidates:
                return SubmitResult(False, f"{state.name} 的区间无效，请重新核对")
            decisions.append((state, candidates))
        if decisions and not unchanged():
            return changed
        focused, _ = self.template_state(section)
        for state, candidates in decisions:
            window._apply_frozen_analysis_ranges(section, state, candidates)
        if any(state is focused for state, _ in decisions):
            window._apply_analysis_time_range(section, focused)
        result = self.compute_targets(section, view_ids)
        if result.accepted:
            # Synchronous completion can close a View or replace its input.
            for key, (pane, rpm, revision) in order_panes.items():
                state = window._analysis_state_by_id(section, key)
                if (state is not None and len(state.panes) == 1 and state.panes[0] is pane
                        and pane.rpm_source == rpm and self.input_revision(rpm) == revision):
                    self.selection.confirm_order_rpm(pane)
            self._after_dispatch(section, result.run_id)
            self.refresh_selection(section)
        return result

    def install_status(self):
        from .heatmap_run_status import HeatmapRunStatus

        self._status = HeatmapRunStatus(self._window, self)
        self._window._analysis_jobs.idle.connect(self._on_service_idle)

    def _release_outcome(self, section):
        window = self._window
        outcome = getattr(window, f"_{section}_outcome", None)
        if getattr(outcome, "summary_owner", None) == "heatmap_run":
            if section == "fft_time":
                window._finish_fft_time_outcome_feedback()
            else:
                window._finish_order_outcome_feedback()

    def _on_service_idle(self, section):
        if section in self._runs:
            self._release_outcome(section)
        if section in HEATMAP_SECTIONS:
            self.refresh_selection(section)

    def end_session(self):
        """Revoke UI ownership before cancellation emits synchronous signals."""
        self._picker_session += 1
        self._pending_activation.clear()
        self.clear_drafts()
        self._window._discard_fft_time_outcome()
        self._window._discard_order_outcome()
        self._runs.clear()
        if self._status is not None:
            self._status.refresh()
        self._reasons.clear()
        self._target_names.clear()
        for section in tuple(self._status_dialogs):
            self._drop_dialog(section)
        # Keep ledger counters monotonic even if the next project reuses IDs.
        for ledger in self._ledgers.values():
            for run in ledger.active_runs():
                ledger.settle_remaining(run.run_id, CANCELLED, "已取消")
        self._batches.clear()

    def _drop_dialog(self, section):
        dialog = self._status_dialogs.pop(section, None)
        if dialog is not None and not sip.isdeleted(dialog):
            dialog.close()
            dialog.deleteLater()

    def _after_dispatch(self, section, run_id):
        """Details are opt-in, even when a target was skipped synchronously."""
        run = self._runs.get(section)
        if run is not None and run.run_id == run_id and self._status is not None:
            self._status.refresh()

    def show_run_status(self, section, run_id=None):
        from ..dialogs.heatmap_targets import HeatmapRunStatusDialog

        run = self._runs.get(section)
        if run is None or (run_id is not None and run.run_id != run_id):
            return None
        dialog = self.status_dialog(section)
        if dialog is None:
            dialog = HeatmapRunStatusDialog(
                self._window, title=f"多通道{_SECTION_LABELS[section]} · 运行状态",
            )
            dialog.cancel_requested.connect(partial(self.cancel_run, section, run.run_id))
            on_destroyed(
                dialog, partial(weak_bound(self._dialog_destroyed), section, id(dialog)),
            )
            self._status_dialogs[section] = dialog
        self._refresh_status(section, run.run_id)
        dialog.show()
        dialog.raise_()
        return dialog

    def status_dialog(self, section):
        dialog = self._status_dialogs.get(section)
        if dialog is not None and sip.isdeleted(dialog):
            self._status_dialogs.pop(section, None)
            return None
        return dialog

    def _dialog_destroyed(self, section, identity):
        if id(self._status_dialogs.get(section)) == identity:
            self._status_dialogs.pop(section, None)

    def _refresh_status(self, section, run_id):
        dialog = self.status_dialog(section)
        run = self._runs.get(section)
        if dialog is None or run is None or run.run_id != int(run_id):
            return
        rows = []
        for view_id in run.targets:
            status, reason = self.target_status(run, view_id)
            rows.append((self.view_name(section, view_id), status, reason))
        dialog.show_rows(self.summary_text(section, run), rows, running=not run.is_complete)

    # -- compute dispatch (T3) ---------------------------------------------

    def run(self, section):
        """The section's latest run (kept after it completes), or ``None``."""
        return self._runs.get(section)

    def view_name(self, section, view_id) -> str:
        state = self._window._analysis_state_by_id(section, view_id)
        if state is not None:
            return str(state.name)
        return self._target_names.get((section, str(view_id)), str(view_id))

    def compute_targets(self, section, view_ids) -> SubmitResult:
        """Compute existing Views by stable id, each from its own saved intent."""
        window = self._window
        ordered = []
        for view_id in view_ids or ():
            view_id = str(view_id)
            if view_id not in ordered:
                ordered.append(view_id)
        if not ordered:
            return SubmitResult(False, "未选择任何 View")
        jobs = window._analysis_jobs
        if jobs.is_busy(section):
            return SubmitResult(False, "该分析区正在计算，请等待完成或取消后再提交")
        self._drop_dialog(section)
        for key in tuple(self._target_names):
            if key[0] == section:
                del self._target_names[key]
        for view_id in ordered:
            self._target_names[(section, view_id)] = self.view_name(section, view_id)
        run = self._ledgers[section].begin(
            ordered, request={"section": section, "view_ids": tuple(ordered)},
        )
        self._runs[section] = run
        self.run_updated.emit(section, run.run_id)
        if section == "fft_time":
            settled, batch_id = window._request_fft_time_targets(ordered, run.run_id)
        else:
            settled, batch_id = window._request_order_targets(ordered, run.run_id)
        if batch_id and not run.is_complete:
            self._batches[(section, run.run_id)] = int(batch_id)
        for view_id, (kind, reason) in settled.items():
            if kind == "hit":
                outcome, reason = self._hit_outcome(section, view_id)
            elif kind == "stale":
                outcome = STALE
            else:
                outcome = SKIPPED
            self._settle(section, run.run_id, view_id, outcome, reason)
        return SubmitResult(True, f"已提交 {len(ordered)} 项", run_id=run.run_id)

    def cancel_run(self, section, run_id) -> int:
        """Cancel one run only; other work in the section keeps its place.

        Queued and running items of this run settle ``cancelled`` through the
        service; targets that never reached the service settle here.
        Completed targets keep their results.
        """
        run_id = int(run_id)
        batch_id = self._batches.get((section, run_id))
        cancelled = 0
        if batch_id:
            cancelled = self._window._analysis_jobs.cancel_batch(section, batch_id)
        run = self._ledgers[section].run(run_id)
        if run is not None:
            for view_id in run.targets:
                if run.outcome(view_id) is None:
                    self._settle(section, run_id, view_id, CANCELLED, "已取消")
        return cancelled

    def forget_view(self, section, view_id) -> None:
        """A target View was closed: settle it stale and drop its queued work."""
        if section not in self._ledgers:
            return
        self.selection.forget_view(section, view_id)
        view_id = str(view_id)
        for run in self._ledgers[section].active_runs():
            if view_id not in run.targets or run.outcome(view_id) is not None:
                continue
            self._settle(section, run.run_id, view_id, STALE, "目标 View 已关闭")
        # Ordinary single/split jobs also belong to the removed View, but
        # have no run tag. Settle ledger targets as stale before cancellation.
        self._window._analysis_jobs.cancel_where(
            section, lambda ctx: isinstance(ctx, Mapping) and ctx.get("view_id") == view_id,
        )

    def note_phase(self, section, tag, phase) -> None:
        """Queue-head preparation reports ``preparing`` / ``computing``."""
        if section not in self._ledgers or tag is None:
            return
        run_id, view_id = int(tag[0]), str(tag[1])
        run = self._ledgers[section].run(run_id)
        if run is None or view_id not in run.targets:
            return
        if run.advance(view_id, phase):
            self.run_updated.emit(section, run_id)

    def _on_job_reason(self, section, ctx, message):
        tag = _run_tag(ctx)
        if tag is not None and section in self._ledgers and self._ledgers[section].run(tag[0]):
            self._reasons[(section, tag[0], tag[1])] = str(message)

    def _on_job_settled(self, section, ctx, outcome):
        tag = _run_tag(ctx)
        if tag is None or section not in self._ledgers:
            return
        run_id, view_id = tag
        if self._ledgers[section].run(run_id) is None:
            return
        reason = self._reasons.pop((section, run_id, view_id), "")
        if outcome == "empty" and ctx.get("heatmap_cache_hit"):
            mapped, reason = self._hit_outcome(section, view_id)
        elif outcome == "finished":
            mapped, reason = self._finished_outcome(section, ctx)
        elif outcome in _SERVICE_OUTCOMES:
            mapped = _SERVICE_OUTCOMES[outcome]
            if mapped == CANCELLED and not reason:
                reason = "已取消"
        else:
            return
        self._settle(section, run_id, view_id, mapped, reason)

    def _binding_state(self, section, view_id, key):
        """``bound`` / ``stale`` / ``unbound`` for one target's result key."""
        state = self._window._analysis_state_by_id(section, view_id)
        if state is None or not state.panes:
            return "stale", "目标 View 已关闭"
        binding = state.panes[0].result_binding
        if binding is not None and not binding.stale and key in binding.keys:
            return "bound", ""
        return "unbound", ""

    def _partial_note(self, section, view_id, *, brief=False) -> str:
        """Why a target's applied result covers less than its signal, or ``""``."""
        state = self._window._analysis_state_by_id(section, view_id)
        binding = state.panes[0].result_binding if state is not None and state.panes else None
        if binding is None or binding.stale or not binding.keys:
            return ""
        result = self._window.analysis_caches[section].get(binding.keys[0])
        return common_span_warning(getattr(result, "effective", None), brief=brief) or ""

    def _hit_outcome(self, section, view_id):
        state = self._window._analysis_state_by_id(section, view_id)
        if state is None or not state.panes:
            return STALE, "目标 View 已关闭"
        binding = state.panes[0].result_binding
        if binding is not None and not binding.stale and binding.keys:
            return HIT, self._partial_note(section, view_id)
        return STALE, "结果未采用（请求已更新）"

    def _finished_outcome(self, section, ctx):
        view_id = str(ctx.get("view_id"))
        key = ctx.get("analysis_key")
        status, reason = self._binding_state(section, view_id, key)
        if status == "bound":
            return COMPUTED, self._partial_note(section, view_id)
        if status == "stale":
            return STALE, reason
        state = self._window._analysis_state_by_id(section, view_id)
        request = ctx.get("request_snapshot")
        pane = state.panes[int(ctx.get("pane_idx", 0))]
        if request is not None and request.revision != pane.request_revision:
            return STALE, "结果未采用（请求已更新）"
        cache = self._window.analysis_caches[section]
        if key is not None and cache.get(key) is not None:
            return COMPUTED, "已计算，暂无法显示"
        return STALE, "结果未采用（来源已变化）"

    def _settle(self, section, run_id, view_id, outcome, reason="") -> None:
        result = self._ledgers[section].settle(run_id, view_id, outcome, reason)
        if not result.accepted:
            return
        self.run_updated.emit(section, int(run_id))
        if result.run_complete:
            self._complete(section, int(run_id), result.owns_progress)

    def _complete(self, section, run_id, owns_progress) -> None:
        self._batches.pop((section, run_id), None)
        if not owns_progress:
            return
        run = self._runs.get(section)
        if run is None or run.run_id != run_id:
            return
        counts = run.counts()
        level = "warning" if (counts[FAILED] or counts[SKIPPED] or counts[STALE]) else "info"
        text = self.summary_text(section, run)
        notes = []
        if level == "warning":
            notes.append(next((run.reason(key) for key in run.targets
                               if run.outcome(key) in (FAILED, SKIPPED, STALE) and run.reason(key)),
                              "") or "请检查目标")
        partial_notes = [note for note in (self._partial_note(section, key, brief=True) for key in run.targets
                                           if run.outcome(key) in (HIT, COMPUTED)) if note]
        if partial_notes:
            notes.append(partial_text(partial_notes))
        if notes:
            self._window.toast(f"{text} · {' · '.join(notes)}，可查看详情", "warning")
        if (self._window._import_progress_token is None
                and self._window._restore_progress_token() is None
                and self._window.chart_stack.current_mode() == section):
            self._window.statusBar.showMessage(text)
        self.run_finished.emit(section, run_id)

    @staticmethod
    def target_status(run, view_id) -> tuple[str, str]:
        """(label, reason) for one target of ``run``."""
        outcome = run.outcome(view_id)
        if outcome is not None:
            return _OUTCOME_LABELS.get(outcome, outcome), run.reason(view_id)
        return _PHASE_LABELS.get(run.phase(view_id), str(run.phase(view_id))), ""

    def summary_text(self, section, run) -> str:
        counts = run.counts()
        label = _SECTION_LABELS.get(section, section)
        done = counts[HIT] + counts[COMPUTED]
        parts = [f"多通道{label} {done}/{run.total} 完成"]
        for key in (HIT, FAILED, SKIPPED, CANCELLED, STALE):
            if counts[key]:
                parts.append(f"{_OUTCOME_LABELS[key]} {counts[key]}")
        return " · ".join(parts)


__all__ = ["HeatmapMultichannelController", "SubmitResult"]
