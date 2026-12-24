"""Transient tree selection. Committed sources and result bindings stay on PaneState."""
from __future__ import annotations

from dataclasses import dataclass, replace
from functools import partial
from weakref import ref

from ...db_reference import format_reference_editor
from ..dialogs.heatmap_targets import SelectionRow
from ..view_state import default_view_tab_color
from .analysis_time_range import TimeRangeIntent, common_range, envelope_of_ranges, parse_span
from .heatmap_targets import (
    FS_DEFERRED, FS_UNKNOWN, HEATMAP_SECTIONS, TARGET_AUTO_AXES, capacity_error, format_range, range_blocker,
    rpm_blockers, rpm_text, unique_target_names,
)


@dataclass
class _Selection:
    owner: ref
    keys: tuple
    tokens: dict
    blank: bool
    enabled: bool = False
    span: tuple | None = None
    valid: bool = True
    extent: tuple | None = None
    errors: tuple = ()
    invalid: bool = False
    reuse_shown: bool = False
    original_display: tuple | None = None
    seeded: bool = False  # ``span`` was filled in by us, not chosen by the user

    def seed(self, infos):
        """Fill in a range that every checked channel recorded."""
        shared = common_range(infos[k].extent for k in self.keys if k in infos)
        self.span = (shared if parse_span(shared)[1] else self.extent) or (0., 0.)
        self.seeded = True

    def intent(self):
        if self.errors or not self.valid:
            kind = "invalid"
        elif self.enabled:
            kind = "enabled"
        else:
            kind = "draft" if self.span is not None else "full"
        return TimeRangeIntent(
            kind, range=self.span, display_range=self.extent or (0., 0.),
            errors=self.errors, needs_review=bool(self.errors),
            notes=("待计算信号",),
        )


class HeatmapSelection:
    """Owned by HeatmapMultichannelController. No samples or Qt widgets in drafts."""

    def __init__(self, controller, window):
        self.controller = controller
        self.window = window
        self._pending = {}
        self._order_rpm = {}
        self._submitting = set()
        self._defaults = {}
        for section in HEATMAP_SECTIONS:
            self._defaults[section] = window._analysis_ctx(section).get_params()
            window.analysis_managers[section].views_changed.connect(
                partial(self._views_changed, section)
            )
        # activated also fires on explicit reselection of the same row.
        # Candidate refresh and View projection only set the current index.
        window._analysis_ctx("order").combo_rpm.activated.connect(self._rpm_activated)

    def clear(self):
        self._pending.clear()
        self._order_rpm.clear()

    def confirm_order_rpm(self, pane):
        """The RPM choice belongs to the pane even when no tree draft exists."""
        key = tuple(pane.rpm_source) if pane.rpm_source else None
        revision = self.controller.input_revision(key)
        if revision is None:
            self._order_rpm.pop(id(pane), None)
        else:
            self._order_rpm[id(pane)] = ref(pane), key, revision

    def _rpm_activated(self, _index):
        if self.window.chart_stack.current_mode() != "order":
            return
        state, idx = self.controller.template_state("order")
        pane = state.panes[idx]
        if self.window._analysis_ctx("order").current_rpm() == pane.rpm_source:
            self.confirm_order_rpm(pane)
            self.project("order", tree=False)

    def order_rpm_changed(self, pane):
        saved = self._order_rpm.get(id(pane))
        key = tuple(pane.rpm_source) if pane.rpm_source else None
        if not saved or saved[0]() is not pane or saved[1] != key:
            self.confirm_order_rpm(pane)
            return False
        return saved[2] != self.controller.input_revision(key)

    def order_rpm_issue(self, state, idx, *, whole_page=True):
        if state.params.get("rpm_mode") == "manual":
            return ""
        for i, pane in enumerate(state.panes):
            if i != idx and (not whole_page or not pane.sources):
                continue
            if self.order_rpm_changed(pane):
                return f"窗格 {i + 1} 转速来源已变化，请重新选择转速"
        return ""

    def forget_pane(self, section, view_id, idx, *, removed=None):
        self._pending.pop((section, view_id, idx), None)
        if section == "order" and removed is not None:
            self._order_rpm.pop(id(removed), None)

    def forget_view(self, section, view_id):
        for key in tuple(self._pending):
            if key[:2] == (section, view_id):
                self._pending.pop(key)

    def _views_changed(self, section):
        views = self.controller._manager(section).views
        current = {(v.view_id, i): p for v in views for i, p in enumerate(v.panes)}
        if section == "order":
            # New targets may never receive focus before their RPM file is
            # replaced. Remember them at publication and retire removed panes.
            live = {id(p) for p in current.values()}
            for token in self._order_rpm.keys() - live:
                del self._order_rpm[token]
            for pane in current.values():
                if id(pane) not in self._order_rpm:
                    self.confirm_order_rpm(pane)
        for key, draft in tuple(self._pending.items()):
            if key[0] == section and current.get(key[1:]) is not draft.owner():
                self._pending.pop(key)
        if views and section not in self._submitting:
            self.project(section, tree=False)

    def get(self, section, state, idx):
        draft = self._pending.get((section, state.view_id, idx))
        if draft and draft.owner() is state.panes[idx]:
            return draft
        return None

    def active(self, section):
        if self.window.chart_stack.current_mode() != section:
            return None
        return self.get(section, *self.controller.template_state(section))

    def can_reuse_blank(self, section):
        from ...ultraview_core.board_ops import all_refs

        state, idx = self.controller.template_state(section)
        mgr = self.controller._manager(section)
        if len(state.panes) != 1 or state is not mgr.get(mgr.active):
            return False
        pane = state.panes[0]
        if (pane.sources or pane.result_binding
                or pane.remarks or pane.pinned_cursors.records or pane.chart_appearances
                or pane.time_range or pane.heatmap_color_basis or pane.xlim or pane.ylim
                or pane.ylims or pane.cursor_placement or pane.cursor_mode != "off"
                or state.name != f"View {mgr.active + 1}"
                or state.tab_color != default_view_tab_color(mgr.active)
                or state.compare != {"x_linked": True, "levels_locked": True}
                or self.window._analysis_jobs.is_busy(section)):
            return False
        rels = self.window._comparison().relations_payload(section)
        if state.view_id in rels or any(row["peer"] == state.view_id for row in rels.values()):
            return False
        workspace = self.window._ultraview.workspace
        if any(r.section == section and r.view_id == state.view_id
               for board in workspace.boards for r in all_refs(board)):
            return False
        draft = self.get(section, state, idx)
        if draft and draft.keys:
            # The planner resets manual X/Y bounds. Never overwrite a page
            # whose current settings cannot survive creation of the first target.
            return draft.blank and all(state.params.get(k, True) for k in TARGET_AUTO_AXES)

        # An explicit empty selection ends the previous round. Re-evaluate
        # independent edits before the next non-empty selection.
        ctx = self.window._analysis_ctx(section)
        defaults = self._defaults[section]
        if state.params.get("weighting") == ctx.source_weighting_default():
            # An audio file sets this before a signal exists.
            defaults = dict(defaults, weighting=ctx.source_weighting_default())
        if (pane.request_revision or pane.rpm_source or state.preset_baseline is not None
                or self.window._analysis_context.time_range.draft_for(section, state.view_id, idx)
                or any(k not in defaults or defaults[k] != v
                       for k, v in state.params.items() if k != "fs")):
            return False

        # File activation fills the empty View before a signal exists.
        rates = {defaults["fs"]}
        for fid in state.attached_file_ids:
            fd = self.window.files.get(fid)
            if fd is not None and not getattr(fd, "is_native", False):
                fs = getattr(fd, "fs", None)
                if fs is not None:
                    rates.update((float(fs), round(float(fs), ctx.spin_fs.decimals())))
        return state.params.get("fs", defaults["fs"]) in rates

    def changed(self):
        w = self.window
        section = w.chart_stack.current_mode()
        if section not in HEATMAP_SECTIONS:
            return
        state, idx = self.controller.template_state(section)
        pane = state.panes[idx]
        w._flush_pending_analysis_range_edit(section, state=state, pane_idx=idx)
        keys = tuple(dict.fromkeys(tuple(row[:2]) for row in w.navigator.get_checked_channels()))
        old = self.get(section, state, idx)
        key = (section, state.view_id, idx)
        infos = self.controller.source_infos(section, state)
        original_display = old.original_display if old else w.inspector.top.range_values()
        if keys == tuple(map(tuple, pane.sources)) and keys:
            self._pending.pop(key, None)
        else:
            previous = w._analysis_context.time_range.draft_for(*key)
            span = previous.range if previous else pane.time_range
            tokens = {k: infos[k].token for k in keys if k in infos}
            if old and old.keys and keys:
                draft = replace(old, keys=keys, tokens=tokens, invalid=False)
                if draft.seeded:
                    draft.seed(infos)
            else:
                draft = _Selection(ref(pane), keys, tokens, self.can_reuse_blank(section),
                                   pane.time_range is not None, span,
                                   previous is None or previous.valid)
            draft.original_display = original_display
            self._pending[key] = draft
        pending = self.get(section, state, idx)
        self.project(section, tree=False, ranges=bool(pending and keys), infos=infos)
        if not pending or not keys:
            # Restoring the original controls is a projection. A full range
            # signature would materialize independent time axes on every clear.
            previous = w._analysis_context.time_range.draft_for(*key)
            if previous:
                intent = TimeRangeIntent("draft" if previous.valid else "invalid", range=previous.range)
            elif pane.time_range is not None:
                intent = TimeRangeIntent("enabled", range=pane.time_range)
            elif pane.sources:
                info = infos.get(tuple(pane.sources[0]))
                extent = info.extent if info else None
                intent = TimeRangeIntent("full", display_range=extent or original_display)
            else:
                intent = TimeRangeIntent("unavailable")
            w._project_top_from_time_range_intent(section, intent, enabled=pane.time_range is not None)

    def reorder(self):
        section = self.window.chart_stack.current_mode()
        if section not in HEATMAP_SECTIONS:
            return
        draft = self.active(section)
        if draft and not draft.invalid:
            self.changed()

    def toggle_range(self, section, state, idx, enabled):
        draft = self.get(section, state, idx)
        if not draft or not draft.keys:
            return False
        draft.enabled = enabled
        if not enabled:
            draft.span, draft.seeded = None, False
        elif draft.span is None:
            draft.seed(self.controller.source_infos(section, state))
        draft.valid = not enabled or parse_span(draft.span)[1]
        self.project(section, tree=False, ranges=True)
        return True

    def filter_changed(self, *_):
        section = self.window.chart_stack.current_mode()
        if section in HEATMAP_SECTIONS:
            self.project(section, tree=False)

    def _check(self, section, state, idx, draft, keys, infos):
        mgr = self.controller._manager(section)
        if not keys:
            return "请在左侧勾选通道"
        if draft:
            draft.invalid |= any(k not in infos or draft.tokens.get(k) != infos[k].token for k in keys)
            if draft.invalid:
                return "来源已变化，请重新勾选或全不后再选"
            draft.extent = envelope_of_ranges(infos[k].extent for k in keys)
            errors = []
            if not draft.valid:
                errors.append("请指定有效的起止时间")
            elif draft.span is not None:
                for key in keys:
                    issue = range_blocker(draft.span, infos[key].extent)
                    if issue:
                        errors.append(f"{infos[key].full_label} · {issue}")
            draft.errors = tuple(errors)
            if errors and draft.enabled:
                return errors[0]
        if len(keys) > 1:
            issue = capacity_error(len(mgr.views), mgr.max_views, len(keys) - int(draft.reuse_shown))
            if issue:
                return issue
        for key in keys:
            if key not in infos:
                return "来源已移除，请重新勾选"
            if infos[key].fs_status == FS_UNKNOWN:
                return f"{infos[key].full_label} · 采样率未知"
        if section == "order":
            template = self.controller.build_template(section, state, idx, None)
            issue = self.order_rpm_issue(state, idx, whole_page=len(keys) == 1)
            if issue:
                return issue
            problems = rpm_blockers(template)
            if problems:
                return problems[0]
        return ""

    def project(self, section, *, tree=True, ranges=False, infos=None):
        w = self.window
        c = self.controller
        if section not in HEATMAP_SECTIONS or w.chart_stack.current_mode() != section:
            return
        mgr = c._manager(section)
        if not mgr.views:
            return
        state, idx = c.template_state(section)
        pane = state.panes[idx]
        draft = self.get(section, state, idx)
        # Older projects may have stored spectrum-style overlays here. The
        # heatmap executor and its signal adapter consume the first source.
        keys = draft.keys if draft else tuple(map(tuple, pane.sources[:1]))
        if infos is None:
            infos = c.source_infos(section, state)
        if tree and w._projection_role() == "heatmap_sources":
            w.channel_list.set_heatmap_candidates(infos)
            w.navigator.set_checked_channels([k for k in keys if k in infos])
            if draft and len(keys) > 1:
                # A different section can reorder the shared navigator.
                ordered = tuple(tuple(row[:2]) for row in w.navigator.get_checked_channels())
                if set(ordered) == set(keys):
                    draft.keys = keys = ordered
        count = len(keys)
        if draft:
            draft.reuse_shown = count > 1 and self.can_reuse_blank(section)
        issue = self._check(section, state, idx, draft, keys, infos)
        busy = w._analysis_jobs.is_busy(section) or c.activation_pending(section)
        details = [f"{state.name} · 窗格 {idx+1}"]
        rows = []
        binding = pane.result_binding
        shown = binding.request.sources if binding else ()
        if shown:
            details.append("原图 " + " / ".join(shown[0]) + (" · 待更新" if binding.stale else ""))
        if pane.sources and (not shown or tuple(pane.sources[0]) != tuple(shown[0])):
            details.append("已配置 " + " / ".join(pane.sources[0]))
        if draft:
            details[0] += "  ·  未提交的勾选不随工程保存"
        action = ""
        preview_keys = keys[:mgr.max_views]
        hidden, filtered = w.channel_list.filtered_out_checked(preview_keys) if count else (0, set())
        if count == 0:
            summary = "请在左侧勾选通道"
        elif count == 1:
            summary = infos[keys[0]].full_label if keys[0] in infos else " / ".join(keys[0])
            where = f"窗格 {idx+1}" if len(state.panes) > 1 else "当前 View"
            if draft and pane.sources:
                action = f"替换 {where} 的信号"
            elif len(state.panes) > 1:
                action = f"更新 {where}"
            if len(state.panes) > 1:
                action += " · 计算整页"
        else:
            summary = f"已选 {count} 个通道"
            reuse = draft.reuse_shown
            added = count - int(reuse)
            action = (f"首项使用当前空页，新建 {added} 个 View" if reuse else
                      f"将新建 {added} 个 View，保留当前页")
            details[0] += f"  ·  View 数量 {len(mgr.views)} → {len(mgr.views)+added} / {mgr.max_views}"
        if hidden:
            summary += f" · 筛选外 {hidden}"
        fs = nfft = clock = None
        if count and count <= mgr.max_views and all(k in infos for k in keys):
            fs, nfft, clock = self._describe(
                details, rows, section, state, idx, keys, draft, infos,
                filtered=filtered, blocked=bool(issue),
            )
        elif count:
            # An over-limit "select all" should not lay out thousands of lines.
            for key in preview_keys:
                rows.append(self._selection_row(key, infos.get(key), filtered_out=key in filtered))
            if count > mgr.max_views:
                details.append(f"另有 {count - mgr.max_views} 项，可在左侧「已选」中查看")
        if issue and count:
            if issue not in details:
                details.append(issue)
            action = issue
        elif shown and binding.stale:
            action += " · 原图待更新" if action else "原图待更新"
        ctx = w._analysis_ctx(section)
        ctx.set_pending_preview(count if draft else 0, fs, nfft, clock=clock if draft else None)
        ctx.set_heatmap_selection(
            summary, rows, action, count, not issue and not busy,
            notes=details, hidden_count=hidden,
        )
        if ranges:
            w._apply_analysis_time_range(section, state)

    def _selection_row(self, key, info, **params):
        source = info.source_label if info else key[0]
        file = self.window.files.get(key[0])
        path = getattr(file, "filepath", source)
        unit = (info.unit or "未知") if info else "—"
        return SelectionRow(source, key[1], f"{path} [{key[0]}]", unit=unit, **params)

    def _describe(self, lines, rows, section, state, idx, keys, draft, infos, *, filtered, blocked):
        span = draft.span if draft else state.panes[idx].time_range
        description = format_range(span)
        if span and draft and not draft.enabled:
            description += "（待确认）"
        template = self.controller.build_template(section, state, idx, span)
        params = {**self._defaults[section], **template.params}
        weighting = params.get("weighting", "None")
        lines.append(f"区间 {description} · 加权 {weighting if weighting != 'None' else '无'}")
        if section == "order":
            if template.rpm_mode == "manual" or template.rpm_source:
                lines[-1] += " · 转速 " + rpm_text(template)
            else:
                lines.append(rpm_text(template))
        names = [state.name]
        if len(keys) > 1:
            names = unique_target_names(
                [(k, infos[k].source_label) for k in keys],
                [v.name for v in self.controller._manager(section).views
                 if not draft.reuse_shown or v is not state],
            )
        for i, (key, name) in enumerate(zip(keys, names)):
            if blocked:
                target_action = ""
            elif len(keys) == 1:
                target_action = f"更新窗格 {idx+1}" if len(state.panes) > 1 else "更新当前页"
            else:
                target_action = "复用空页" if i == 0 and draft.reuse_shown else "新建"
            info = infos[key]
            clock = None
            rate = info.fs
            nfft = params.get("nfft")
            if info.fs_status == FS_DEFERRED:
                from ...analysis_signal_prepare import native_channel_clock
                from ..inspector_sections._sampling_rate import clock_text

                clock = native_channel_clock(self.window.files[key[0]], key[1], span)
                fs = clock_text(clock)
                rate = clock.fs
                if section == "fft_time" and rate and not nfft and "overlap" in params:
                    nfft = self.window._resolve_fft_time_effective_params(
                        dict(params, fs=rate), clock.count,
                    )["nfft"]
            else:
                fs = f"{rate:g} Hz" if rate else "计算前检查"
            if (section == "fft_time" and not nfft and info.fs and span is None
                    and "overlap" in params and info.extent is not None):
                n = len(self.window.files[key[0]].time_array)
                nfft = self.window._resolve_fft_time_effective_params(
                    dict(params, fs=info.fs), n,
                )["nfft"]
            reference = params.get("db_reference")
            if params.get("db_reference_mode") == "auto":
                reference = self.controller._auto_db_reference(section, params, key)
            rows.append(self._selection_row(
                key, info, target=name, fs=fs, filtered_out=key in filtered,
                target_action=target_action,
                nfft=str(nfft or "计算前检查"),
                reference=format_reference_editor(reference) if reference is not None else "计算前检查",
                reference_tooltip=str(reference) if reference is not None else "",
            ))
        if draft:
            lines.extend(draft.errors)
        return (rate, nfft, clock) if len(keys) == 1 else (None, None, None)

    def prepare(self, section):
        """Return True only when the caller should execute the ordinary single View."""
        if section in self._submitting:
            return False
        self._submitting.add(section)
        try:
            return self._prepare(section)
        finally:
            self._submitting.discard(section)

    def _peer_inputs(self, section, state, idx):
        """A single selection also dispatches the other pane's committed inputs."""
        return tuple(
            (self.controller.build_template(section, state, i, pane.time_range),
             tuple(self.controller.input_revision(key) for key in pane.sources))
            for i, pane in enumerate(state.panes) if i != idx
        )

    def _prepare(self, section):
        w = self.window
        c = self.controller
        draft = self.active(section)
        if not draft or not draft.keys or w._analysis_jobs.is_busy(section) or c.activation_pending(section):
            return False
        state, idx = c.template_state(section)
        reuse = draft.reuse_shown
        w._capture_active_analysis_view(section)
        if self.active(section) is not draft:
            return False
        keys = draft.keys
        infos = c.source_infos(section, state)
        if (self._check(section, state, idx, draft, keys, infos)
                or reuse != (len(keys) > 1 and self.can_reuse_blank(section))):
            self.project(section)
            return False
        span = draft.span
        plan = c.plan_new(section, keys, span, reuse_blank=reuse)
        if not draft.enabled and (span is not None or not draft.valid):
            kind = "uncovered_draft" if draft.errors else "draft"
            if not draft.valid:
                kind = "invalid_draft"
            conflicts = [{"kind": kind,
                          "pane_idx": idx, "range": span, "errors": draft.errors}]
            peers = self._peer_inputs(section, state, idx) if len(keys) == 1 else ()
            choice = w._ask_use_local_time_range(*(span or (0., 0.)), conflicts)
            if choice not in ("local", "full") or (choice == "local" and draft.errors):
                return False
            if (self.active(section) is not draft or draft.span != span or draft.enabled
                    or draft.keys != keys or draft.invalid or w._analysis_jobs.is_busy(section)
                    or (len(keys) == 1 and self._peer_inputs(section, state, idx) != peers)
                    or c.plan_new(section, keys, span, reuse_blank=reuse).fingerprint != plan.fingerprint):
                self.project(section, tree=False)
                w.toast("目标或参数已变化，请重新核对", "warning")
                return False
            if len(keys) == 1 and not w._validate_heatmap_peer_range(section, state, idx):
                return False
            if choice == "full":
                span = None
                plan = c.plan_new(section, keys, span, reuse_blank=reuse)
        if plan.blocked_rows:
            w.toast(plan.blocked_rows[0].blockers[0], "warning")
            return False
        if len(keys) > 1:
            result = c.submit_new(section, plan, time_range=span, reuse_blank=reuse)
            if not result.accepted:
                w.toast(result.message, "warning")
                self.project(section)
                return False
            if self.get(section, state, idx) is draft:
                self.forget_pane(section, state.view_id, idx)
            c._after_dispatch(section, result.run_id)
            self.project(section, ranges=True)
            return False
        ctx = w._analysis_ctx(section)
        key = keys[0]
        if not any(ctx.combo_sig.itemData(i) == key for i in range(ctx.combo_sig.count())):
            w.toast("来源已变化，请重新勾选", "warning")
            return False
        self.forget_pane(section, state.view_id, idx)
        w._echo_combo_signal(ctx.combo_sig, key)
        pane = state.panes[idx]
        signature = w._analysis_source_signature_for_pane(section, pane, state)
        w._apply_frozen_analysis_ranges(section, state, [{
            "pane": pane, "pane_idx": idx, "signature": signature,
            "action": "enable" if span else "full", "new_range": span,
        }])
        w._note_user_project_mutation()
        self.project(section, ranges=True)
        return True
