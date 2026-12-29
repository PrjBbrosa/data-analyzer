"""Focused TimeDomain View file-attachment behavior."""
from __future__ import annotations

import json

from PyQt5.QtWidgets import QMessageBox

from ...ui_kit.message_box_buttons import fit_message_box_buttons_to_text
from ..time_alignment import drop_sources, expanded_alignment, rebase_coordinates
from ..time_xaxis import CustomXAxisSpec, EXACT_SOURCE
from .file_scope_follow import (
    ATTACH_ON_LOAD_KEY,
    FollowPrefs,
    load_follow_prefs,
    save_follow_prefs,
)
from .pane_sampling import forget_mixed_rate, settle_view_rate


# Compat alias — historical name used by docs / older patches.
AUTO_ATTACH_SETTINGS_KEY = ATTACH_ON_LOAD_KEY


class ChannelScopeMixin:
    """Own attachment mutations while the navigator remains a projection."""

    def _channel_scope_settings(self):
        from ..inspector_sections._helpers import _preset_settings

        return _preset_settings()

    def _init_channel_scope(self):
        # `_restoring_project` is ProjectIOMixin's guard; this mixin only reads
        # it (see `_on_source_load_finished`). Its default now lives with its
        # owner as a class attribute, so exactly one file writes it.
        prefs = load_follow_prefs(self._channel_scope_settings())
        self.navigator.set_follow_prefs(prefs)

    def _on_follow_prefs_changed(self, prefs):
        if not isinstance(prefs, FollowPrefs):
            prefs = FollowPrefs(
                attach_on_load=bool(getattr(prefs, "attach_on_load", True)),
                inherit_on_new_view=bool(
                    getattr(prefs, "inherit_on_new_view", False)
                ),
                fill_on_mode_entry=bool(
                    getattr(prefs, "fill_on_mode_entry", False)
                ),
            )
        save_follow_prefs(self._channel_scope_settings(), prefs)

    def _on_auto_attach_changed(self, enabled):
        """Item-1 shim: merge into full prefs and persist."""
        current = self.navigator.follow_prefs()
        self._on_follow_prefs_changed(
            FollowPrefs(
                attach_on_load=bool(enabled),
                inherit_on_new_view=current.inherit_on_new_view,
                fill_on_mode_entry=current.fill_on_mode_entry,
            )
        )

    def _focused_time_view_state(self):
        idx = getattr(self, "_focused_view_idx", None)
        if idx is None or not (0 <= idx < len(self.view_manager.views)):
            return None
        return idx, self.view_manager.get(idx)

    def _attach_files_to_focused_view(self, fids):
        """Time-specific compatibility seam: attach into the focused Time View."""
        resolved = self._focused_time_view_state()
        if resolved is None:
            return ()
        idx, state = resolved
        added = []
        seen = set(state.attached_file_ids)
        for value in fids or ():
            fid = str(value)
            if fid not in self.files or fid in seen:
                continue
            seen.add(fid)
            added.append(fid)
        if not added:
            return ()
        state.attached_file_ids.extend(added)
        state.time_alignment = expanded_alignment(state, self.files)
        self._project_view_controls(idx)
        return tuple(added)

    def _active_analysis_view_state(self, section=None):
        mode = section or self.chart_stack.current_mode()
        if mode not in self.analysis_managers:
            return None
        mgr = self.analysis_managers[mode]
        if not mgr.views:
            return None
        return mode, mgr, self._analysis_state_for_dispatch(mode)

    def _attach_files_to_active_analysis_view(self, section, fids):
        resolved = self._active_analysis_view_state(section)
        if resolved is None:
            return ()
        section, _mgr, state = resolved
        added = []
        seen = set(state.attached_file_ids)
        for value in fids or ():
            fid = str(value)
            if fid not in self.files or fid in seen:
                continue
            seen.add(fid)
            added.append(fid)
        if not added:
            return ()
        state.attached_file_ids.extend(added)
        if self.chart_stack.current_mode() == section:
            self._project_analysis_attachments(section, state)
        self._refresh_analysis_candidates(section)
        return tuple(added)

    def _attach_files_to_active_context(self, fids):
        mode = self.chart_stack.current_mode()
        if mode == "time":
            return self._attach_files_to_focused_view(fids)
        if mode in self.analysis_managers:
            return self._attach_files_to_active_analysis_view(mode, fids)
        return ()

    def _toast_analysis_files_attached(self, section, state, added):
        """Shared success toast for analysis-side attach (drop / load / follow)."""
        label = self._analysis_section_label(section)
        self.toast(
            f"已加入 {label} · {state.name} · {len(added)} 个文件",
            "success",
        )

    def _attach_files_from_drop(self, fids):
        mode = self.chart_stack.current_mode()
        if mode == "time":
            resolved = self._focused_time_view_state()
            if resolved is None:
                self.toast("当前没有可接收文件的 TimeDomain View", "warning")
                return ()
            idx, state = resolved
            added = self._attach_files_to_focused_view(fids)
            if not added:
                self.toast(f"文件已在当前 View 中 · {state.name}", "info")
                return ()
            role = (
                "副栏"
                if idx == getattr(self, "_secondary_view_idx", None)
                else "主栏"
            )
            self.toast(
                f"已加入{role} · {state.name} · {len(added)} 个文件",
                "success",
            )
            return added

        resolved = self._active_analysis_view_state(mode)
        if resolved is None:
            self.toast("当前没有可接收文件的分析 View", "warning")
            return ()
        section, _mgr, state = resolved
        added = self._attach_files_to_active_analysis_view(section, fids)
        label = self._analysis_section_label(section)
        if not added:
            self.toast(
                f"文件已在 {label} · {state.name} 中",
                "info",
            )
            return ()
        self._toast_analysis_files_attached(section, state, added)
        return added

    def _on_source_load_finished(self, new_fids, *, notify=True):
        if (
            not new_fids
            or getattr(self, "_restoring_project", False)
            or not self.navigator.auto_attach_enabled()
        ):
            return ()
        # Stage 1.1 item 1: attach into the active focus context (time or
        # analysis), not always the time View. See
        # docs/analyzer/specs/2026-08-11-file-scope-follow-link-menu-spec.md.
        added = self._attach_files_to_active_context(new_fids)
        mode = self.chart_stack.current_mode()
        if added and notify and mode in self.analysis_managers:
            resolved = self._active_analysis_view_state(mode)
            if resolved is not None:
                section, _mgr, state = resolved
                self._toast_analysis_files_attached(section, state, added)
        return added

    def _detach_files_from_focused_view(self, fids, label=""):
        resolved = self._focused_time_view_state()
        if resolved is None:
            return False
        idx, state = resolved
        self._capture_focused_view()
        attached = set(state.attached_file_ids)
        removing = tuple(
            fid
            for fid in dict.fromkeys(str(value) for value in (fids or ()))
            if fid in attached
        )
        if not removing:
            return False

        removed = set(removing)
        checked_count = sum(1 for fid, _channel in state.checked if fid in removed)
        if checked_count and not self._confirm_detach_files(label, checked_count):
            return False

        self._time_align.before_remove(removed)
        before = state.time_alignment
        self._filter_time_view_state_for_removed_fids(state, removed, self.files)
        self._project_view_controls(idx)
        if (checked_count or before != state.time_alignment) and self.chart_stack.current_mode() == "time":
            canvas = self._canvas_for_view_index(idx) or self.canvas_time
            self._replot_canvas_for_view(idx, canvas, preserve_xlim=before == state.time_alignment)
        shown_label = label or f"{len(removing)} 个文件"
        self.toast(f"已从当前 View 移除 {shown_label}", "info")
        return True

    def _confirm_analysis_detach(self, section, state, label, impact):
        from PyQt5.QtWidgets import QMessageBox

        if not impact.cleared_roles:
            return True
        box = QMessageBox(self)
        box.setWindowTitle("从当前分析 View 移除")
        box.setIcon(QMessageBox.Question)
        section_label = self._analysis_section_label(section)
        shown_label = label or "所选文件"
        box.setText(
            f"从 {section_label} · {state.name} 移除“{shown_label}”后，"
            f"将清除 {len(impact.cleared_roles)} 个来源角色。是否继续？"
        )
        remove = box.addButton("从当前 View 移除", QMessageBox.AcceptRole)
        cancel = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        fit_message_box_buttons_to_text(box)
        box.exec_()
        return box.clickedButton() is remove

    def _detach_files_from_active_analysis_view(self, section, fids, label=""):
        from .analysis_source_scope import detach_analysis_files

        resolved = self._active_analysis_view_state(section)
        if resolved is None:
            return False
        section, _mgr, state = resolved
        if self.chart_stack.current_mode() == section:
            self._capture_active_analysis_view(section)
        attached = set(state.attached_file_ids)
        removing = tuple(
            fid
            for fid in dict.fromkeys(str(value) for value in (fids or ()))
            if fid in attached
        )
        if not removing:
            return False

        # Probe impact on a copy first so Cancel leaves state untouched.
        from copy import deepcopy
        from ..analysis_view_state import AnalysisViewState

        probe = AnalysisViewState.from_dict(deepcopy(state.to_dict()))
        impact = detach_analysis_files(probe, removing)
        if impact.cleared_roles:
            # A modal confirmation runs a nested event loop. Retain the actual
            # objects so deleting and recreating the same index/id is detectable.
            mode = self.chart_stack.current_mode()
            pane = state.panes[self._dispatch_focus_index(section, state)]
            files = {fid: self.files.get(fid) for fid in removing}
            if not self._confirm_analysis_detach(section, state, label, impact):
                return False
            current = self._active_analysis_view_state(section)
            if (
                self.chart_stack.current_mode() != mode
                or current is None or current[2] is not state
                or state.panes[self._dispatch_focus_index(section, state)] is not pane
                or any(fid not in state.attached_file_ids or self.files.get(fid) is not fd
                       for fid, fd in files.items())
            ):
                self.toast("当前分析目标或来源已变化，请重新确认移出文件", "warning")
                return False

        if section in ("fft_time", "order"):
            forget_mixed_rate(self.files, state)
        detach_analysis_files(state, removing)
        if section in ("fft_time", "order"):
            settle_view_rate(self.files, state)
        refresh_range = getattr(
            self, "_refresh_analysis_time_range_after_source_loss", None,
        )
        if callable(refresh_range):
            refresh_range(section, state)
        if self.chart_stack.current_mode() == section:
            self._project_analysis_attachments(section, state)
            self._apply_analysis_sources(section, state)
            # Keep the visible canvas aligned with Pane state. Empty sources
            # clear the chart via the shared cache-render path; sibling Views
            # and shared per-fid caches stay untouched.
            self._render_analysis_view_from_cache(section, state)
        self._refresh_analysis_candidates(section)
        # Local detach must NOT call _invalidate_all_analysis_caches_for_fid.
        shown_label = label or f"{len(removing)} 个文件"
        section_label = self._analysis_section_label(section)
        self.toast(
            f"已从 {section_label} · {state.name} 移除 {shown_label}",
            "info",
        )
        return True

    def _detach_files_from_active_context(self, fids, label=""):
        mode = self.chart_stack.current_mode()
        if mode == "time":
            return self._detach_files_from_focused_view(fids, label=label)
        if mode in self.analysis_managers:
            return self._detach_files_from_active_analysis_view(
                mode, fids, label=label
            )
        return False

    def _confirm_detach_files(self, label, checked_count):
        box = QMessageBox(self)
        box.setWindowTitle("从当前 View 移除")
        box.setIcon(QMessageBox.Question)
        shown_label = label or "所选文件"
        box.setText(
            f"从当前 View 移除“{shown_label}”后，将取消 {checked_count} 个通道。"
            "是否继续？"
        )
        remove = box.addButton("从当前 View 移除", QMessageBox.AcceptRole)
        cancel = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        fit_message_box_buttons_to_text(box)
        box.exec_()
        return box.clickedButton() is remove

    def _time_view_ids_using_fids(self, fids):
        """View ids whose attachments or curve bindings still name these fids."""
        removed = {str(fid) for fid in fids or ()}
        if not removed:
            return ()
        found = []
        seen = set()
        for state in self.view_manager.views:
            view_id = str(getattr(state, "view_id", "") or "")
            if not view_id or view_id in seen:
                continue
            attached = {str(fid) for fid in (state.attached_file_ids or ())}
            if attached & removed:
                seen.add(view_id)
                found.append(view_id)
                continue
            for binding in getattr(state, "curve_bindings", None) or ():
                x_fid = str(getattr(getattr(binding, "x_ref", None), "fid", "") or "")
                y_fid = str(getattr(getattr(binding, "y_ref", None), "fid", "") or "")
                if x_fid in removed or y_fid in removed:
                    seen.add(view_id)
                    found.append(view_id)
                    break
        return tuple(found)

    def _remove_file_from_all_time_views(self, fid):
        self._time_shift_cache.discard(fid)
        removed = {str(fid)}
        affected_view_ids = set(self._time_view_ids_using_fids(removed))
        reset_indexes = []
        reset_empty = not any(
            getattr(self, flag, False)
            for flag in ("_restoring_project", "_opening_project", "_applying_view")
        )
        for idx, state in enumerate(list(self.view_manager.views)):
            self._filter_time_view_state_for_removed_fids(state, removed, self.files)
            if not reset_empty:
                continue
            view_id = str(getattr(state, "view_id", "") or "")
            if view_id not in affected_view_ids:
                continue
            if (
                state.attached_file_ids
                or state.checked
                or getattr(state, "curve_bindings", None)
            ):
                continue
            reset_indexes.append(idx)
        for idx in reset_indexes:
            old = self.view_manager.get(idx)
            self.view_manager.reset_view_to_default(
                idx, preserve_view_id=True, emit=False,
            )
            replacement = self.view_manager.get(idx)
            self._view_focus.transfer(old, replacement)
            self._imports.transfer_target(old, replacement)
        if reset_indexes:
            self.view_manager.views_changed.emit()

    def _remove_channels_from_all_time_views(self, fid, channels):
        """Drop deleted channel references from every persisted TimeDomain View."""
        removed = {(str(fid), str(channel)) for channel in channels or ()}
        if not removed:
            return
        for state in self.view_manager.views:
            self._filter_time_view_state_for_removed_channels(state, removed)

    def _remove_file_from_all_analysis_views(self, fid):
        self._remove_files_from_all_analysis_views((fid,))

    def _remove_files_from_all_analysis_views(self, fids):
        """Revoke a whole close group once, even in a multi-source pane."""
        from .analysis_source_scope import detach_analysis_files

        removed = tuple(fids)
        for section, manager in self.analysis_managers.items():
            for state in manager.views:
                if section in ("fft_time", "order"):
                    forget_mixed_rate(self.files, state)
                impact = detach_analysis_files(state, removed)
                if section in ("fft_time", "order"):
                    settle_view_rate(self.files, state)
                if impact.revoked_panes:
                    self._retire_closed_analysis_panes(section, state, impact)

    def _remove_channels_from_all_analysis_views(self, fid, channels):
        removed = {
            (str(fid), str(channel)) for channel in channels or ()
        }
        if not removed:
            return
        for section, manager in self.analysis_managers.items():
            for state in manager.views:
                for pane in state.panes:
                    before_signal_sources = (tuple(pane.sources), pane.rpm_source)
                    pane.sources = [
                        key for key in pane.sources
                        if (str(key[0]), str(key[1])) not in removed
                    ]
                    if pane.rpm_source and (
                        str(pane.rpm_source[0]), str(pane.rpm_source[1])
                    ) in removed:
                        pane.rpm_source = None
                    # Whole group on input loss, one output on output loss.
                    pane.drop_frf_roles(
                        lambda key: (str(key[0]), str(key[1])) in removed
                    )
                    if before_signal_sources != (tuple(pane.sources), pane.rpm_source):
                        pane.xlim = pane.ylim = None
                        pane.viewport_origin = {"x": "auto", "y": "auto"}
                if section in ("fft_time", "order"):
                    settle_view_rate(self.files, state)
        refresh_range = getattr(
            self, "_refresh_analysis_time_range_after_source_loss", None,
        )
        if callable(refresh_range):
            refresh_range()

    @staticmethod
    def _filter_time_view_state_for_removed_fids(state, removed, files=None):
        removed = {str(fid) for fid in removed}
        if state.time_alignment and removed.intersection(state.attached_file_ids):
            state.time_alignment, delta = drop_sources(state, removed, files)
            kept = [r for r in state.remarks if r["source"][0] not in removed]
            state.axis_opts, state.xlim, state.remarks = rebase_coordinates(
                state.axis_opts, state.xlim, kept, delta,
            )
        state.attached_file_ids = [
            fid for fid in state.attached_file_ids if str(fid) not in removed
        ]
        state.checked = [key for key in state.checked if str(key[0]) not in removed]
        state.hidden_channels = [
            key for key in state.hidden_channels if str(key[0]) not in removed
        ]
        state.colors = {
            key: color
            for key, color in state.colors.items()
            if str(key[0]) not in removed
        }

        def _ylim_fid(key):
            # ylims are keyed by ``_view_state_channel_key`` JSON strings, not
            # ChannelKey tuples — decode before comparing against removed fids.
            try:
                decoded = json.loads(key)
            except (TypeError, ValueError, json.JSONDecodeError):
                return None
            if isinstance(decoded, (list, tuple)) and len(decoded) == 2:
                return None if decoded[0] is None else str(decoded[0])
            return None

        state.ylims = {
            key: ylim
            for key, ylim in (state.ylims or {}).items()
            if (fid := _ylim_fid(key)) is not None and fid not in removed
        }
        if state.overlay_primary and str(state.overlay_primary[0]) in removed:
            state.overlay_primary = None
        axis_opts = dict(state.axis_opts or {})
        x_axis = dict(axis_opts.get("x_axis") or {})
        spec = CustomXAxisSpec.from_axis_opts(x_axis)
        if (
            spec.resolver == EXACT_SOURCE
            and spec.source_fid is not None
            and str(spec.source_fid) in removed
        ):
            axis_opts["x_axis"] = CustomXAxisSpec(label=spec.label).to_axis_opts()
        groups = axis_opts.get("channel_axis_groups")
        if isinstance(groups, dict):
            kept_groups = {}
            for raw_key, raw_axis_id in groups.items():
                try:
                    fid, channel = json.loads(raw_key)
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
                axis_id = str(raw_axis_id or "").strip()
                if str(fid) not in removed and str(channel) and axis_id:
                    key = json.dumps(
                        [str(fid), str(channel)], ensure_ascii=False,
                        separators=(",", ":"),
                    )
                    kept_groups[key] = axis_id
            if kept_groups:
                axis_opts["channel_axis_groups"] = kept_groups
            else:
                axis_opts.pop("channel_axis_groups", None)
        from ..time_curve_bindings import filter_curve_bindings, prune_hidden_curve_binding_ids
        state.curve_bindings = filter_curve_bindings(
            getattr(state, "curve_bindings", None) or [],
            removed_fids=removed,
        )
        state.hidden_curve_binding_ids = prune_hidden_curve_binding_ids(
            getattr(state, "hidden_curve_binding_ids", None),
            state.curve_bindings,
        )
        signature = axis_opts.get("frf_source_signature")
        if isinstance(signature, dict):
            endpoints = (signature.get("input"), signature.get("output"))
            if any(
                isinstance(source, (list, tuple))
                and len(source) == 2
                and str(source[0]) in removed
                for source in endpoints
            ):
                axis_opts.pop("frf_source_signature", None)
        state.axis_opts = axis_opts
        from ..view_state import prune_chart_appearance
        live_groups = set(
            (state.axis_opts.get("channel_axis_groups") or {}).values()
        )
        live_bindings = [
            str(getattr(binding, "binding_id", "") or "")
            for binding in (getattr(state, "curve_bindings", None) or ())
        ]
        state.chart_appearance = prune_chart_appearance(
            getattr(state, "chart_appearance", None),
            removed_fids=removed,
            live_group_ids=live_groups,
            live_binding_ids=live_bindings,
        )

    @staticmethod
    def _filter_time_view_state_for_removed_channels(state, removed):
        removed = {(str(fid), str(channel)) for fid, channel in removed}
        state.checked = [
            key for key in state.checked
            if (str(key[0]), str(key[1])) not in removed
        ]
        state.hidden_channels = [
            key for key in state.hidden_channels
            if (str(key[0]), str(key[1])) not in removed
        ]
        state.colors = {
            key: color
            for key, color in state.colors.items()
            if (str(key[0]), str(key[1])) not in removed
        }
        if state.overlay_primary and (
            str(state.overlay_primary[0]), str(state.overlay_primary[1])
        ) in removed:
            state.overlay_primary = None
        axis_opts = dict(state.axis_opts or {})
        x_axis = dict(axis_opts.get("x_axis") or {})
        spec = CustomXAxisSpec.from_axis_opts(x_axis)
        if (
            spec.resolver == EXACT_SOURCE
            and (str(spec.source_fid), str(spec.channel)) in removed
        ):
            axis_opts["x_axis"] = CustomXAxisSpec(label=spec.label).to_axis_opts()
        groups = axis_opts.get("channel_axis_groups")
        if isinstance(groups, dict):
            kept_groups = {}
            for raw_key, raw_axis_id in groups.items():
                try:
                    fid, channel = json.loads(raw_key)
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
                axis_id = str(raw_axis_id or "").strip()
                if (str(fid), str(channel)) not in removed and axis_id:
                    key = json.dumps(
                        [str(fid), str(channel)], ensure_ascii=False,
                        separators=(",", ":"),
                    )
                    kept_groups[key] = axis_id
            if kept_groups:
                axis_opts["channel_axis_groups"] = kept_groups
            else:
                axis_opts.pop("channel_axis_groups", None)
        from ..time_curve_bindings import filter_curve_bindings, prune_hidden_curve_binding_ids
        state.curve_bindings = filter_curve_bindings(
            getattr(state, "curve_bindings", None) or [],
            removed_channels=removed,
        )
        state.hidden_curve_binding_ids = prune_hidden_curve_binding_ids(
            getattr(state, "hidden_curve_binding_ids", None),
            state.curve_bindings,
        )
        signature = axis_opts.get("frf_source_signature")
        if isinstance(signature, dict):
            endpoints = (signature.get("input"), signature.get("output"))
            if any(
                isinstance(source, (list, tuple))
                and len(source) == 2
                and (str(source[0]), str(source[1])) in removed
                for source in endpoints
            ):
                axis_opts.pop("frf_source_signature", None)
        state.axis_opts = axis_opts
        from ..view_state import prune_chart_appearance
        live_groups = set(
            (state.axis_opts.get("channel_axis_groups") or {}).values()
        )
        live_bindings = [
            str(getattr(binding, "binding_id", "") or "")
            for binding in (getattr(state, "curve_bindings", None) or ())
        ]
        state.chart_appearance = prune_chart_appearance(
            getattr(state, "chart_appearance", None),
            removed_channels=removed,
            live_group_ids=live_groups,
            live_binding_ids=live_bindings,
        )
