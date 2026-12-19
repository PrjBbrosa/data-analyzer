"""MainWindow collaborator: multichannel heatmap Views (plan T2-T4, spec S2/S3/S7).

Owns everything a "多通道计算到新 View…" / "计算已有 View…" submission needs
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
from dataclasses import dataclass
from functools import partial

import numpy as np
from PyQt5.QtCore import QObject, QTimer, pyqtSignal

from ...io.signal_access import has_independent_time
from ..analysis_run_ledger import (
    CANCELLED,
    COMPUTED,
    FAILED,
    HIT,
    SKIPPED,
    STALE,
    AnalysisRunLedger,
)
from ..view_state import default_view_tab_color
from . import view_activation
from .analysis_source_scope import analysis_scope_fids
from .analysis_time_range import axis_extent
from .heatmap_targets import (
    FS_DEFERRED,
    format_range,
    FS_KNOWN,
    FS_UNKNOWN,
    HEATMAP_SECTIONS,
    HeatmapSourceInfo,
    HeatmapTemplate,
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


def _fs_text(info) -> str:
    if info.fs_status == FS_KNOWN and info.fs:
        return f"{info.fs:g} Hz"
    if info.fs_status == FS_DEFERRED:
        return "计算前检查"
    return "未知"


def _run_tag(ctx):
    if not isinstance(ctx, Mapping):
        return None
    tag = ctx.get("heatmap_run")
    if not isinstance(tag, tuple) or len(tag) != 2:
        return None
    return int(tag[0]), str(tag[1])


def _cancel_matches(run_id, view_id, ctx) -> bool:
    tag = _run_tag(ctx)
    return tag is not None and tag[0] == run_id and (view_id is None or tag[1] == view_id)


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
        # (section, view_id, origin_view_id) awaiting a deferred activation.
        self._pending_activation: tuple[str, str, str] | None = None
        self._ledgers = {section: AnalysisRunLedger() for section in HEATMAP_SECTIONS}
        # Latest run object per section; kept after completion for the UI.
        self._runs: dict[str, object] = {}
        self._batches: dict[tuple[str, int], int] = {}
        self._reasons: dict[tuple[str, int, str], str] = {}
        self._status_dialogs: dict[str, object] = {}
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

    def template_state(self, section):
        """Focused View and pane (comparison focus wins), as the button uses."""
        window = self._window
        state = window._analysis_state_for_dispatch(section)
        pane_idx = window._dispatch_focus_index(section, state)
        return state, int(pane_idx)

    def source_infos(self, section, state=None) -> dict:
        """Cheap per-signal metadata for the template View's attached sources.

        In-memory sources expose their clock and Fs directly.  Native
        independent-clock channels are *not* read here (spec S2-4): their Fs
        and coverage are checked when the target is computed.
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
            token = getattr(fd, "source_instance_token", None)
            if token is None:
                token = id(fd)
            for channel in fd.get_signal_channels():
                key = (str(fid), str(channel))
                unit = str(units.get(channel, "") or "")
                if has_independent_time(fd, channel):
                    out[key] = HeatmapSourceInfo(
                        fid=key[0], channel=key[1], source_label=label, unit=unit,
                        fs=None, fs_status=FS_DEFERRED, extent=None, token=token,
                    )
                    continue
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
                    extent=axis_extent(getattr(fd, "time_array", None)),
                    token=(token, getattr(fd, "time_axis_revision", None)),
                )
        return out

    def default_selection(self, section, state, pane_idx) -> tuple:
        """The template's current effective signal is checked by default.

        A pane that has not been computed yet has no saved source; the
        Inspector's signal picker (read only) is then the effective one.
        """
        pane = state.panes[pane_idx]
        if pane.sources:
            return (tuple(pane.sources[0]),)
        ctx = self._window._analysis_ctx(section)
        current = ctx.current_signal() if hasattr(ctx, "current_signal") else None
        if isinstance(current, tuple) and len(current) == 2:
            return (tuple(current),)
        return ()

    def build_template(self, section, state, pane_idx, time_range) -> HeatmapTemplate:
        window = self._window
        pane = state.panes[pane_idx]
        params = copy.deepcopy(dict(state.params or {}))
        rpm_source = tuple(pane.rpm_source) if pane.rpm_source else None
        rpm_label = ""
        rpm_available = True
        if rpm_source is not None:
            fd = window.files.get(rpm_source[0])
            rpm_available = fd is not None
            if fd is not None:
                rpm_label = f"{getattr(fd, 'short_name', rpm_source[0])} / {rpm_source[1]}"
        rpm_mode = None
        if section == "order":
            rpm_mode = "manual" if params.get("rpm_mode") == "manual" else "channel"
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
                id(pane),
                tuple(tuple(item) for item in pane.sources or ()),
                pane.time_range,
            ),
        )

    # -- planning -----------------------------------------------------------

    def plan_new(self, section, selected_keys, time_range, *, template=None) -> NewTargetPlan:
        """Plan from the *current* template; no widget, View or array is touched."""
        if section not in HEATMAP_SECTIONS:
            raise ValueError(f"not a heatmap section: {section!r}")
        state, pane_idx = self.template_state(section)
        if template is None:
            template = self.build_template(section, state, pane_idx, time_range)
        manager = self._manager(section)
        return plan_new_heatmap_views(
            template,
            selected_keys,
            self.source_infos(section, state),
            view_count=len(manager.views),
            max_views=int(manager.max_views),
            existing_names=[view.name for view in manager.views],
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
        drafts = []
        for state in manager.views:
            for idx, pane in enumerate(state.panes):
                draft = ctrl.draft_for(section, state.view_id, idx)
                if draft is None:
                    continue
                signature = window._analysis_source_signature_for_pane(section, pane, state)
                if draft.source_signature == signature:
                    drafts.append(state.view_id)
        return plan_existing_heatmap_views(
            section, list(manager.views), infos,
            loaded_fids=list(window.files), draft_view_ids=drafts,
        )

    # -- submission ---------------------------------------------------------

    def submit_new(self, section, plan: NewTargetPlan, *, time_range=None) -> SubmitResult:
        """Re-check, publish atomically, activate the first target.

        Zero Views are created unless every check passes: the plan still
        matches a fresh re-plan (template, candidates, params, capacity), no
        selected row is blocked and the section is not computing.
        """
        window = self._window
        if plan is None or not plan.rows:
            return SubmitResult(False, "未选择任何信号")
        jobs = getattr(window, "_analysis_jobs", None)
        if jobs is not None and jobs.is_busy(section):
            return SubmitResult(False, "该分析区正在计算，请等待完成或取消后再提交", plan=plan)
        fresh = self.plan_new(section, [row.key for row in plan.rows], time_range)
        if fresh.fingerprint != plan.fingerprint:
            return SubmitResult(False, "模板、来源或参数已变化，预览已刷新，请核对后再提交", plan=fresh)
        if fresh.capacity_error:
            return SubmitResult(False, fresh.capacity_error, plan=fresh)
        if fresh.blocked_rows:
            first = fresh.blocked_rows[0]
            return SubmitResult(
                False, f"{first.full_label}：{first.blockers[0]}", plan=fresh,
            )
        created = self.publish(section, fresh.states)
        if created is None:
            return SubmitResult(False, "无法创建 View（容量或身份校验未通过）", plan=fresh)
        dispatched = self.compute_targets(section, created)
        return SubmitResult(
            True, f"已新建 {len(created)} 个 View",
            created=created, run_id=dispatched.run_id, plan=fresh,
        )

    def publish(self, section, states) -> tuple[str, ...] | None:
        """One ``views_changed`` for the whole group, then a safe activation."""
        manager = self._manager(section)
        origin = manager.get(manager.active).view_id if manager.views else ""
        indexes = manager.append_states_atomic(states, validate=_heatmap_state_errors)
        if indexes is None:
            return None
        created = tuple(str(state.view_id) for state in states)
        if not created:
            return created
        first = created[0]
        if view_activation.defer_new_view_activation_after_pointer_release():
            self._pending_activation = (section, first, str(origin))
            QTimer.singleShot(0, partial(self._activate_deferred, section, first, str(origin)))
        else:
            self._activate(section, first)
        return created

    def _activate(self, section, view_id) -> bool:
        manager = self._manager(section)
        for idx, state in enumerate(manager.views):
            if str(state.view_id) == str(view_id):
                self._window._on_analysis_switch(section, idx)
                return True
        return False

    def _activate_deferred(self, section, view_id, origin):
        pending = self._pending_activation
        self._pending_activation = None
        if pending != (section, view_id, origin):
            return
        manager = self._manager(section)
        if not manager.views:
            return
        # The user switched pages while the activation waited: respect that.
        if str(manager.get(manager.active).view_id) != str(origin):
            return
        self._activate(section, view_id)

    # -- user entry (T4) ----------------------------------------------------

    def open_picker(self, section, kind) -> SubmitResult | None:
        """Menu entry: 「多通道计算到新 View…」 (``new``) or 「计算已有 View…」."""
        if section not in HEATMAP_SECTIONS:
            return None
        window = self._window
        if window._analysis_jobs.is_busy(section):
            window.toast("该分析区正在计算，请等待完成或取消后再提交", "warning")
            return None
        # Settle the focused View's legal Inspector edits first (same as the
        # primary button); the picker itself never writes back.
        window._capture_active_analysis_view(section)
        if kind == "existing":
            return self._open_existing(section)
        return self._open_new(section)

    def _exec_dialog(self, dialog) -> int:
        """Test seam: run a picker modally."""
        return dialog.exec_()

    def _open_new(self, section):
        from ..dialogs.heatmap_targets import CandidateRow, HeatmapNewTargetsDialog

        window = self._window
        state, pane_idx = self.template_state(section)
        ok, time_range = window._resolve_analysis_time_range_without_commit(
            section, pane_idx,
        )
        if not ok:
            return None
        template = self.build_template(section, state, pane_idx, time_range)
        infos = self.source_infos(section, state)
        candidates = [
            CandidateRow(
                key=key, signal=info.channel, source=info.source_label,
                unit=info.unit, fs_text=_fs_text(info),
            )
            for key, info in infos.items()
        ]
        dialog = HeatmapNewTargetsDialog(
            window,
            section_label=_SECTION_LABELS[section],
            header_lines=self.template_header(section, template),
            candidates=candidates,
            selected=self.default_selection(section, state, pane_idx),
            planner=partial(self._plan_keys, section, time_range),
            submitter=partial(self._submit_new_from_dialog, section, time_range),
        )
        try:
            self._exec_dialog(dialog)
            return dialog.result_value
        finally:
            dialog.deleteLater()

    def _open_existing(self, section):
        from ..dialogs.heatmap_targets import HeatmapExistingTargetsDialog

        window = self._window
        # The focused page's pending range draft is handled by the usual
        # confirm (spec S3); other pages with drafts are marked unselectable.
        if not window._offer_analysis_time_range_before_compute(section):
            return None
        dialog = HeatmapExistingTargetsDialog(
            window,
            section_label=_SECTION_LABELS[section],
            rows=self.plan_existing(section),
            submitter=partial(self._submit_existing_from_dialog, section),
        )
        try:
            self._exec_dialog(dialog)
            return dialog.result_value
        finally:
            dialog.deleteLater()

    def template_header(self, section, template) -> list[str]:
        manager = self._manager(section)
        pane_text = ""
        state = self._window._analysis_state_by_id(section, template.view_id)
        if state is not None and len(state.panes) > 1:
            pane_text = f" · 窗格 {template.pane_index + 1}"
        lines = [
            f"模板  {template.view_name}{pane_text}",
            f"区间  {format_range(template.time_range)}",
        ]
        if section == "order":
            if template.rpm_mode == "manual":
                rpm = template.params.get("manual_rpm")
                lines.append(f"转速  手动 {rpm} rpm")
            else:
                factor = template.params.get("rpm_factor", 1.0)
                lines.append(f"转速  {template.rpm_label or '未指定'} × {factor}")
        lines.append(
            f"参数  按当前设置 · 当前 {len(manager.views)} / {int(manager.max_views)} 个 View"
        )
        return lines

    def _plan_keys(self, section, time_range, keys):
        return self.plan_new(section, keys, time_range)

    def _submit_new_from_dialog(self, section, time_range, plan):
        result = self.submit_new(section, plan, time_range=time_range)
        if result.accepted:
            self._after_dispatch(section, result.run_id)
        return result

    def _submit_existing_from_dialog(self, section, view_ids):
        result = self.compute_targets(section, view_ids)
        if result.accepted:
            self._after_dispatch(section, result.run_id)
        return result

    def _after_dispatch(self, section, run_id):
        """Status bar always; the per-target window only when there is more to say."""
        run = self._runs.get(section)
        if run is None or run.run_id != run_id:
            return
        counts = run.counts()
        if not run.is_complete or counts[FAILED] or counts[SKIPPED] or counts[STALE]:
            self.show_run_status(section)
        elif run.is_complete:
            self._window.statusBar.showMessage(self.summary_text(section, run))

    def show_run_status(self, section):
        from ..dialogs.heatmap_targets import HeatmapRunStatusDialog

        dialog = self._status_dialogs.get(section)
        if dialog is None:
            dialog = HeatmapRunStatusDialog(
                self._window, title=f"多通道{_SECTION_LABELS[section]} · 运行状态",
            )
            dialog.cancel_requested.connect(partial(self._cancel_latest, section))
            self._status_dialogs[section] = dialog
        run = self._runs.get(section)
        if run is not None:
            self._refresh_status(section, run.run_id)
        dialog.show()
        return dialog

    def status_dialog(self, section):
        return self._status_dialogs.get(section)

    def _cancel_latest(self, section):
        run = self._runs.get(section)
        if run is not None and not run.is_complete:
            self.cancel_run(section, run.run_id)

    def _refresh_status(self, section, run_id):
        dialog = self._status_dialogs.get(section)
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
        if batch_id:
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
        view_id = str(view_id)
        for run in self._ledgers[section].active_runs():
            if view_id not in run.targets or run.outcome(view_id) is not None:
                continue
            self._settle(section, run.run_id, view_id, STALE, "目标 View 已关闭")
            self._window._analysis_jobs.cancel_where(
                section, partial(_cancel_matches, run.run_id, view_id),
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
        if tag is not None and section in self._ledgers:
            self._reasons[(section, tag[0], tag[1])] = str(message)

    def _on_job_settled(self, section, ctx, outcome):
        tag = _run_tag(ctx)
        if tag is None or section not in self._ledgers:
            return
        run_id, view_id = tag
        reason = self._reasons.pop((section, run_id, view_id), "")
        if outcome == "finished":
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

    def _hit_outcome(self, section, view_id):
        state = self._window._analysis_state_by_id(section, view_id)
        if state is None or not state.panes:
            return STALE, "目标 View 已关闭"
        binding = state.panes[0].result_binding
        if binding is not None and not binding.stale and binding.keys:
            return HIT, ""
        return STALE, "结果未采用（请求已更新）"

    def _finished_outcome(self, section, ctx):
        view_id = str(ctx.get("view_id"))
        key = ctx.get("analysis_key")
        status, reason = self._binding_state(section, view_id, key)
        if status == "bound":
            return COMPUTED, ""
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
        if level == "warning":
            self._window.toast(f"{text}，详情见运行状态", level)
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
        for key in (COMPUTED, HIT, FAILED, SKIPPED, CANCELLED, STALE):
            if counts[key]:
                parts.append(f"{_OUTCOME_LABELS[key]} {counts[key]}")
        return " · ".join(parts)


__all__ = ["HeatmapMultichannelController", "SubmitResult"]
