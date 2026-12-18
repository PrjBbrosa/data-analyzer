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
from dataclasses import dataclass
from functools import partial

import numpy as np
from PyQt5.QtCore import QObject, QTimer

from ...io.signal_access import has_independent_time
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


class HeatmapMultichannelController(QObject):
    """Plans, publishes and (from T3) dispatches multichannel heatmap targets."""

    def __init__(self, window, parent=None):
        super().__init__(parent)
        self._window = window
        # (section, view_id, origin_view_id) awaiting a deferred activation.
        self._pending_activation: tuple[str, str, str] | None = None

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
        """The template pane's current signal is checked by default."""
        pane = state.panes[pane_idx]
        return tuple(tuple(item) for item in (pane.sources or ())[:1])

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
        )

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
        return SubmitResult(True, f"已新建 {len(created)} 个 View", created=created, plan=fresh)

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


__all__ = ["HeatmapMultichannelController", "SubmitResult"]
