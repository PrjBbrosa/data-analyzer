"""ViewMixin: time-domain split-view switch / capture / render pipeline."""

import json
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from functools import partial
from math import isfinite

from PyQt5 import sip
from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QColorDialog, QMessageBox

from ...io.signal_access import channel_in_source
from ...ui_kit.message_box_buttons import fit_message_box_buttons_to_text
from ..chart_appearance_model import (
    KIND_AXIS_BINDING,
    KIND_AXIS_CHANNEL,
    KIND_COMPANION,
    KIND_GROUP,
    parse_appearance_color_key,
)
from ..time_xaxis import (
    CHANNEL_MODE,
    EXACT_SOURCE,
    LABEL_ORIGIN_AUTO,
    CustomXAxisSpec,
    channel_unit,
    selection_payload,
)
from ..chart_stack.toolbar import DEFAULT_CHART_TICK_DENSITY
from ..view_state import (
    _encode_channel_key,
    appearance_binding_key,
    appearance_channel_key,
    appearance_group_key,
    inherit_chart_appearance_for_group_change,
    normalize_chart_appearance,
)
from . import view_activation
from .._color_utils import RECORD_CURVE_FALLBACK_COLOR


_MIN_RESTORED_X_DATA_FRACTION = 0.5


class ViewMixin:
    """Domain mixin: the time-domain View system (named views + split panes).

    Covers the capture → switch → apply → render pipeline for the time
    section's cross-view pairing, plus the view tab-bar intent handlers
    (new / delete / duplicate / color).  Instance state these methods read
    (``self._primary_view_idx`` / ``_secondary_view_idx`` /
    ``_focused_view_idx`` / ``_applying_view`` / ``_view_bridge`` /
    ``view_manager`` / ``canvas_time`` / ``chart_stack``) is created in
    ``MainWindow.__init__`` / ``_init_ui``.

    Time-domain plotting (``_plot_time_on_canvas``) and the analysis-section
    switch (``_on_analysis_switch``) remain on other classes and resolve
    through the MRO via ``self.``.
    """

    _applying_view = False

    # -- render re-entrancy gate ------------------------------------------
    #
    # A time render is NOT atomic: `_begin_compute_progress` pumps the Qt
    # event loop so the status-bar bar reaches the screen, and any 0 ms timer
    # already posted (UltraView `navigate_to_view`) is delivered inside that
    # pump.  A View switch executing there re-enters this pipeline on the same
    # canvas -- the outer render then finishes on top of the inner one and the
    # tab highlight, the navigator projection and the painted curves describe
    # three different Views.  The gate below turns that into a serial replay.

    def _time_render_gate(self):
        """The window's :class:`TimeRenderGate`, or ``None`` on a bare host.

        Test doubles bind these methods onto plain namespaces that never ran
        ``MainWindow.__init__``; they get the historical unguarded behaviour.
        """
        return getattr(self, "_time_render", None)

    @contextmanager
    def _time_render_scope(self, *, projecting=False):
        """Mark a render in flight; replay a deferred switch once it unwinds."""
        gate = self._time_render_gate()
        if gate is None:
            yield
            return
        gate.enter()
        # Rebuilding curves after alignment restores the camera. Neither the
        # transient autorange nor the restored zoom is a range-field edit.
        if projecting:
            previous = self._applying_view
            self._applying_view = True
        dirty = getattr(self, "_project_dirty", None)
        if dirty is not None:
            dirty.begin_restore()
        try:
            yield
        finally:
            if projecting:
                self._applying_view = previous
            if dirty is not None:
                dirty.end_restore()
            gate.leave()
            if not gate.busy:
                prompt = getattr(self, "_plot_prompt", None)
                if prompt is not None:
                    prompt.refresh()
                pending, gate.pending_axis_capture = gate.pending_axis_capture, None
                if pending is not None and not self._project_dirty.close_teardown_started:
                    owner, reset_xlim = pending
                    focus = self._focused_time_view_state()
                    if focus is not None and focus[1] is owner:
                        state = self._capture_time_view(self._canvas_for_view_index(focus[0]))
                        if state is owner and reset_xlim:
                            state.xlim = None
                self._schedule_pending_view_switch()
                if gate.pending_section_view is not None:
                    self._schedule_time_section_entry()

    def _canvas_display_update_scope(self, canvas):
        """Canvas-owned nested display suppression, or a no-op on test doubles."""
        suppress = getattr(canvas, "suppress_display_updates", None)
        if callable(suppress):
            return suppress()
        return nullcontext()

    def _time_render_busy(self) -> bool:
        gate = self._time_render_gate()
        return gate is not None and gate.busy

    def _schedule_pending_view_switch(self) -> None:
        """Replay the parked switch on the next event-loop turn, not inline.

        Inline would land in the middle of whatever called us:
        ``_apply_active_view`` renders two panes back to back, and
        ``plot_time``'s callers keep working on the canvas after it returns.  A
        queued turn is also exactly when the real click would have been handled
        had the pump not been open.
        """
        gate = self._time_render_gate()
        if gate is None or gate.pending_view_id is None or gate.drain_scheduled:
            return
        gate.drain_scheduled = True
        QTimer.singleShot(0, self._drain_pending_view_switch)

    def _drain_pending_view_switch(self) -> None:
        gate = self._time_render_gate()
        if gate is None:
            # No gate => nothing was ever parked (bare test host).  Checked
            # before the sip probe below, which only accepts a real wrapper.
            return
        # Clear the scheduling flag FIRST: every early return below must leave
        # the gate able to schedule again, or a later parked switch would never
        # be replayed.
        gate.drain_scheduled = False
        # A queued drain can outlive the window it belongs to (close during a
        # render). Replaying there drives a full render through a widget tree
        # that is gone -- ``closeEvent`` drops the intent for an orderly close,
        # this covers a window already destroyed when the timer fires.
        if sip.isdeleted(self):
            gate.clear_pending_switch()
            return
        if gate.busy:
            # Another render started meanwhile; its scope exit re-schedules us.
            return
        requested = gate.pending_activation
        navigation = gate.pending_navigation
        created = tuple(gate.pending_new_views)
        view_id = gate.take_pending_switch()
        if view_id is None:
            return
        new_view = None
        for entry in created:
            target, fids, _name = entry
            if target is requested:
                # Activation checks the actual object, including after ID reuse.
                new_view = entry
            elif self.view_manager._index_of_state(target) >= 0:
                # A skipped tab still inherits, without projecting its controls
                # or showing a toast over the tab the user actually requested.
                target.attached_file_ids.extend(
                    fid for fid in fids
                    if fid in self.files and fid not in target.attached_file_ids
                )
        if navigation is not None:
            self._ultraview.finish_navigation(navigation)
            return
        if new_view is not None:
            self._activate_new_time_view_after_pointer_release(*new_view)
            return
        idx = next(
            (
                i
                for i, state in enumerate(self.view_manager.views)
                if str(getattr(state, "view_id", "")) == view_id
                and (requested is None or state is requested)
            ),
            None,
        )
        if idx is None:
            return
        if idx == self.view_manager.active:
            # Nothing to switch, but the tab bar moved its current index on the
            # click that got deferred; put the highlight back on the View that
            # is actually shown.
            tabbar = getattr(self, "view_tabbar", None)
            refresh = getattr(tabbar, "refresh", None)
            if callable(refresh):
                refresh()
            return
        self._switch_view(idx)

    def _connect_canvas_range_signals(self, canvas):
        anchor_changed = getattr(canvas, "subplot_anchor_changed", None)
        if anchor_changed is not None:
            anchor_changed.connect(partial(self._remember_subplot_anchor, canvas))
        visible_range_changed = getattr(canvas, 'visible_range_changed', None)
        if visible_range_changed is not None:
            visible_range_changed.connect(
                lambda c=canvas: self._capture_canvas_ranges_for_bound_view(c)
            )

    def _remember_subplot_anchor(self, canvas, anchor):
        # Capture synchronously: a tab switch can precede scroll idle, and
        # either pane can be scrolled without moving keyboard focus.
        if self._time_render_busy():
            return
        manager = self.view_manager
        idx = manager.active if canvas is self.canvas_time else manager.split_with
        if idx is not None and 0 <= idx < len(manager.views):
            self._view_focus.remember_subplot_anchor(manager.get(idx), anchor)

    def _connect_channel_color_sync(self, canvas):
        """Wire a time canvas's recolor signal back to the navigator so the
        left channel-list swatch (and the color source-of-truth used by time
        replot + FFT/order analysis) follows a 图表选项 recolor. Idempotent per
        canvas via the ``_color_sync_connected`` guard.

        One write path: ``appearance_color_changed``. The legacy
        ``channel_color_changed`` signal stays on the canvas but is not
        connected here.
        """
        if canvas is None:
            return
        if not getattr(canvas, "_color_sync_connected", False):
            sig = getattr(canvas, "appearance_color_changed", None)
            if sig is not None:
                sig.connect(self._on_canvas_appearance_color_changed)
                canvas._color_sync_connected = True
        if not getattr(canvas, "_chart_options_sync_connected", False):
            options_sig = getattr(canvas, "chart_options_applied", None)
            if options_sig is not None:
                options_sig.connect(self._on_canvas_chart_options_applied)
                canvas._chart_options_sync_connected = True

    def _on_canvas_appearance_color_changed(self, encoded_key, color):
        """A uniquely identified curve was recolored on a canvas.

        Ordinary channels write navigator + View colors. Filter companions
        have no navigator row; their color is a View-owned override keyed by
        the source ``(fid, ch)``. Unknown or ambiguous keys are ignored.
        """
        canvas = self.sender()
        parsed = parse_appearance_color_key(encoded_key)
        if parsed is None:
            return
        kind = parsed[0]
        if kind == KIND_COMPANION:
            self._store_companion_color_override(
                canvas, (parsed[1], parsed[2]), color,
            )
            return
        if kind != KIND_AXIS_CHANNEL or len(parsed) < 3:
            return
        fid, ch = parsed[1], parsed[2]
        from ..view_bridge import _canvas_owns_shared_projection
        setter = getattr(self.navigator, 'set_channel_colors', None)
        if callable(setter) and _canvas_owns_shared_projection(self, canvas):
            setter({(fid, ch): str(color)})
        idx = self._view_index_for_canvas(canvas)
        if idx is None:
            idx = getattr(self, "_focused_view_idx", None)
        if idx is None or not (0 <= idx < len(self.view_manager.views)):
            return
        state = self.view_manager.get(idx)
        updated = dict(state.colors)
        updated[(fid, ch)] = str(color)
        state.colors = updated

    def _resolve_companion_source_key(self, canvas, data_id, display_name):
        """Map a filter-companion curve to its source ``(fid, ch)``.

        Uses the canvas identity registry. Unknown or ambiguous companions
        return None; this does not guess a display-name prefix.
        """
        if canvas is None:
            return None
        resolver = getattr(canvas, "companion_source_key", None)
        if not callable(resolver):
            return None
        keys = []
        if display_name:
            data_token = None if data_id is None else str(data_id)
            keys.append(json.dumps(
                [data_token, str(display_name)],
                ensure_ascii=False,
                separators=(",", ":"),
            ))
            keys.append(str(display_name))
        seen = set()
        for key in keys:
            if not key or key in seen:
                continue
            seen.add(key)
            try:
                source = resolver(key)
            except (AttributeError, RuntimeError, TypeError):
                source = None
            if not isinstance(source, (tuple, list)) or len(source) < 2:
                continue
            fid = str(source[0] or "").strip()
            channel = str(source[1] or "").strip()
            if fid and channel:
                return (fid, channel)
        return None

    def _store_companion_color_override(self, canvas, source_key, color):
        idx = self._view_index_for_canvas(canvas)
        if idx is None:
            idx = getattr(self, "_focused_view_idx", None)
        if idx is None or not (0 <= idx < len(self.view_manager.views)):
            return
        fid, channel = source_key
        state = self.view_manager.get(idx)
        appearance = normalize_chart_appearance(
            getattr(state, "chart_appearance", None)
        )
        encoded = _encode_channel_key((str(fid), str(channel)))
        colors = dict(appearance.get("companion_colors") or {})
        colors[encoded] = str(color)
        appearance["companion_colors"] = colors
        state.chart_appearance = appearance

    def _on_canvas_chart_options_applied(self, handle, before):
        canvas = self.sender()
        if canvas is None:
            canvas = self.chart_stack.focused_canvas()
        idx = self._view_index_for_canvas(canvas)
        if idx is None or not (0 <= idx < len(self.view_manager.views)):
            return
        state = self.view_manager.get(idx)
        before = dict(before or {})
        self._capture_chart_appearance_from_handle(state, canvas, handle, before)
        self._sync_custom_x_label_from_handle(state, canvas, handle, before)
        self._view_bridge.capture_canvas_ranges_into(state, canvas)
        self._view_templates.schedule_refresh()
        self._note_user_project_mutation()

    def _capture_chart_appearance_from_handle(self, state, canvas, handle, before):
        snapshot_fn = getattr(canvas, "snapshot_chart_appearance", None)
        if not callable(snapshot_fn):
            return
        try:
            snap = snapshot_fn(handle)
        except (AttributeError, RuntimeError, TypeError):
            return
        appearance = normalize_chart_appearance(
            getattr(state, "chart_appearance", None)
        )
        after_x = getattr(snap, "x_scale", None)
        if after_x != before.get("x_scale"):
            appearance["x_scale"] = "log" if after_x == "log" else "linear"
        key = self._appearance_key_for_handle(canvas, handle, state)
        if key:
            spec = dict((appearance.get("axes") or {}).get(key) or {})
            if getattr(snap, "title", "") != before.get("title"):
                spec["title"] = str(getattr(snap, "title", "") or "")
            if getattr(snap, "y_label", "") != before.get("y_label"):
                spec["y_label"] = str(getattr(snap, "y_label", "") or "")
            if getattr(snap, "y_scale", None) != before.get("y_scale"):
                spec["y_scale"] = (
                    "log" if getattr(snap, "y_scale", None) == "log" else "linear"
                )
            if bool(getattr(snap, "grid", False)) != bool(before.get("grid")):
                spec["grid"] = bool(getattr(snap, "grid", False))
            axes = dict(appearance.get("axes") or {})
            if spec:
                axes[key] = spec
            appearance["axes"] = axes
        state.chart_appearance = appearance

    def _sync_custom_x_label_from_handle(self, state, canvas, handle, before):
        snapshot_fn = getattr(canvas, "snapshot_chart_appearance", None)
        if not callable(snapshot_fn):
            return
        try:
            snap = snapshot_fn(handle)
        except (AttributeError, RuntimeError, TypeError):
            return
        if not getattr(snap, "owns_xlabel", False):
            return
        xlabel = str(getattr(snap, "xlabel", "") or "")
        if xlabel == str(before.get("xlabel") or ""):
            return
        label = self._strip_rendered_xaxis_label(xlabel)
        axis_opts = dict(state.axis_opts or {})
        spec = CustomXAxisSpec.from_axis_opts(axis_opts.get("x_axis"))
        spec = replace(spec, label=label)
        axis_opts["x_axis"] = spec.to_axis_opts()
        state.axis_opts = axis_opts
        from ..view_bridge import _canvas_owns_shared_projection
        if not _canvas_owns_shared_projection(self, canvas):
            return
        holder = getattr(self, "_custom_xaxis", None)
        if holder is not None:
            holder.xlabel = label or None
            holder.spec = replace(
                getattr(holder, "spec", None) or CustomXAxisSpec(),
                label=label,
            )
        top = getattr(getattr(self, "inspector", None), "top", None)
        setter = getattr(top, "set_xaxis_label", None)
        if callable(setter):
            old = None
            blocker = getattr(getattr(top, "edit_xlabel", None), "blockSignals", None)
            if callable(blocker):
                old = blocker(True)
            try:
                setter(label)
            finally:
                if callable(blocker):
                    blocker(old)

    def _strip_rendered_xaxis_label(self, label):
        text = str(label or "").strip()
        applied = getattr(self, "_custom_xaxis_spec", CustomXAxisSpec())
        if applied.mode != CHANNEL_MODE or not applied.channel:
            return text
        unit = ""
        if applied.resolver == EXACT_SOURCE:
            fd = self.files.get(applied.source_fid)
            unit = channel_unit(fd, applied.channel) if fd is not None else ""
        else:
            unit = next((
                channel_unit(fd, applied.channel)
                for fd in self.files.values()
                if channel_in_source(fd, applied.channel)
            ), "")
        unit = str(unit).strip()
        token = f"({unit})"
        if unit and text.endswith(token):
            return text[: -len(token)].rstrip()
        return text

    def _appearance_key_for_handle(self, canvas, handle, state):
        target_fn = getattr(canvas, "appearance_target_for_handle", None)
        if not callable(target_fn):
            return ""
        try:
            target = target_fn(handle)
        except (AttributeError, RuntimeError, TypeError):
            return ""
        if not getattr(target, "available", False):
            return ""
        kind = str(getattr(target, "kind", "") or "")
        if kind == KIND_GROUP:
            return appearance_group_key(getattr(target, "group_id", "") or "")
        if kind == KIND_AXIS_CHANNEL:
            fid = str(getattr(target, "fid", "") or "").strip()
            channel = str(getattr(target, "channel", "") or "").strip()
            if fid and channel:
                return appearance_channel_key(fid, channel)
            return ""
        if kind == KIND_AXIS_BINDING:
            return appearance_binding_key(getattr(target, "binding_id", "") or "")
        return str(getattr(target, "encoded_key", "") or "")

    def _apply_view_chart_appearance(self, state, canvas):
        if canvas is None or state is None:
            return
        apply_fn = getattr(canvas, "apply_chart_appearance", None)
        if not callable(apply_fn):
            return
        appearance = normalize_chart_appearance(
            getattr(state, "chart_appearance", None)
        )
        axes_specs = appearance.get("axes") or {}
        resolved = []
        for handle in list(getattr(canvas, "axes_list", None) or []):
            key = self._appearance_key_for_handle(canvas, handle, state)
            spec = dict(axes_specs.get(key) or {}) if key else {}
            if "y_scale" not in spec:
                spec["y_scale"] = "linear"
            resolved.append({"handle": handle, **spec})
        apply_fn({
            "x_scale": appearance.get("x_scale") or "linear",
            "axes": resolved,
        })

    def _repair_log_axis_ranges(self, state, canvas):
        if canvas is None or state is None:
            return
        repair_fn = getattr(canvas, "repair_chart_appearance_ranges", None)
        if not callable(repair_fn):
            return
        appearance = normalize_chart_appearance(
            getattr(state, "chart_appearance", None)
        )
        axes_specs = appearance.get("axes") or {}
        resolved = []
        for handle in list(getattr(canvas, "axes_list", None) or []):
            key = self._appearance_key_for_handle(canvas, handle, state)
            spec = dict(axes_specs.get(key) or {}) if key else {}
            resolved.append({"handle": handle, **spec})
        repair_fn({
            "x_scale": appearance.get("x_scale"),
            "axes": resolved,
        })

    def _inherit_chart_appearance_after_groups_changed(
        self, state, prev_groups, new_groups,
    ):
        state.chart_appearance = inherit_chart_appearance_for_group_change(
            getattr(state, "chart_appearance", None),
            prev_groups,
            new_groups,
        )

    def _resolve_navigator_channel_key(self, data_id, display_name):
        """Invert ``fd.get_prefixed_channel(ch) == display_name`` to recover the
        raw ``(fid, ch)`` navigator key. ``data_id`` narrows the search to the
        exact file (multi-file same-display-name collision class); compare via
        ``str`` because the composite key may have stringified the fid."""
        if not display_name:
            return None
        for fid, fd in self.files.items():
            if data_id is not None and str(fid) != str(data_id):
                continue
            columns = getattr(getattr(fd, 'data', None), 'columns', None)
            if columns is None:
                continue
            for ch in columns:
                if fd.get_prefixed_channel(ch) == display_name:
                    return (fid, ch)
        return None

    def _ensure_secondary_range_signal_connected(self):
        canvas = self.chart_stack.secondary_canvas()
        if canvas is None or getattr(canvas, '_view_range_connected', False):
            return
        self._connect_canvas_range_signals(canvas)
        self._connect_channel_color_sync(canvas)
        xrange_changed = getattr(canvas, 'xrange_changed', None)
        if xrange_changed is not None:
            xrange_changed.connect(self._on_secondary_canvas_xrange_changed)
        self._time_overview.watch(canvas)
        self._time_align.watch(canvas)
        canvas._view_range_connected = True

    def _capture_current_view(self):
        self._capture_focused_view()

    def _sync_pane_bindings_from_manager(self):
        self._view_focus.bind(
            active=self.view_manager.active,
            partner=self.view_manager.split_with,
        )

    def _view_index_for_canvas(self, canvas):
        if canvas is self.canvas_time:
            return self._primary_view_idx
        secondary = self.chart_stack.secondary_canvas()
        if secondary is not None and canvas is secondary:
            return self._secondary_view_idx
        return None

    def _canvas_for_view_index(self, idx):
        if idx == self._primary_view_idx:
            return self.canvas_time
        if idx == self._secondary_view_idx:
            return self.chart_stack.secondary_canvas()
        return None

    def _capture_canvas_ranges_for_bound_view(self, canvas):
        if getattr(self, '_applying_view', False):
            return
        idx = self._view_index_for_canvas(canvas)
        if idx is None or not (0 <= idx < len(self.view_manager.views)):
            return
        state = self.view_manager.get(idx)
        self._view_bridge.capture_canvas_ranges_into(state, canvas)
        if state.template_link and idx == self._focused_view_idx:
            self._view_templates.ranges_changed(state)

    def _prepare_time_panes_for_close(self, fids):
        """Resolve plotted dependencies before removal prunes the View records."""
        from .analysis_source_scope import collect_source_uses

        self._time_align.before_remove(fids)
        targets = []
        for canvas in (self.canvas_time, self.chart_stack.secondary_canvas()):
            idx = self._view_index_for_canvas(canvas)
            if idx is None:
                continue
            state = self.view_manager.get(idx)
            affected = [
                fid for fid in fids
                if fid == state.time_alignment.get("reference")
                or fid in state.time_alignment.get("shifts", {})
                or any(use.role != "attachment"
                       for use in collect_source_uses(fid, time_views=(state,)))
            ]
            if not affected:
                continue
            # Both invalidators also drop cursor geometry. Leave an unrelated
            # picture and its readouts untouched, including on the second card.
            for fid in affected:
                canvas.invalidate_envelope_cache("file closed", data_id=fid)
            canvas.invalidate_monotonicity_cache()
            targets.append((canvas, state))
        return targets

    def _refresh_time_panes_after_close(self, targets):
        """A hidden Time pane cannot borrow the active analysis navigator."""
        for canvas, previous in targets:
            idx = self._view_index_for_canvas(canvas)
            if idx is None:
                continue
            state = self.view_manager.get(idx)
            if state is not previous and (state.checked or state.curve_bindings):
                # A different live picture may already own this slot.
                continue
            self._last_time_render_context_by_canvas.pop(id(canvas), None)
            if self.chart_stack.current_mode() != "time":
                canvas.full_reset()
                self._set_time_plot_diagnostics(canvas)
                continue
            self._render_view_to_canvas(
                idx, canvas, update_primary_ui=(idx == self._focused_view_idx),
            )

    def _capture_time_view(self, canvas, *, controls=True, ranges=False, into=None):
        """Capture only a stable time projection into its owner or a copy.

        During a render the navigator and canvas can describe different Views.
        Outside time the navigator belongs to the analysis section instead.
        """
        if (
            canvas is None or self.chart_stack.current_mode() != "time"
            or self._applying_view or self._time_render_busy()
        ):
            return None
        idx = self._view_index_for_canvas(canvas)
        if idx is None:
            return None
        state = self.view_manager.get(idx) if into is None else into
        # Capture before the eye toggle replaces hidden_channels, so a
        # previously hidden subplot can recover its saved Y window.
        if ranges:
            self._view_bridge.capture_canvas_ranges_into(state, canvas)
        if controls:
            self._view_bridge.capture_controls_into(state, self, canvas)
        return state

    def _capture_focused_view(self):
        # The chart stack already reports the incoming focus when a user
        # clicks the other pane. Capture the leaving projection by its owner.
        idx = self._focused_view_idx
        if idx is not None:
            self._capture_time_view(self._canvas_for_view_index(idx), ranges=True)

    def _editable_time_focus(self):
        """Resolve the last time focus even when analysis hides the split."""
        if self._applying_view or self._time_render_busy():
            return None
        return self._focused_time_view_state()

    def _project_view_controls(self, idx):
        if idx is None or not (0 <= idx < len(self.view_manager.views)):
            return
        invalidate = getattr(self.navigator, "invalidate_channel_filter_context", None)
        if callable(invalidate):
            invalidate()
        canvas = self._canvas_for_view_index(idx) or self.canvas_time
        old_applying_view = getattr(self, '_applying_view', False)
        self._applying_view = True
        dirty = getattr(self, "_project_dirty", None)
        if dirty is not None:
            dirty.begin_restore()
        try:
            self._view_bridge.apply_controls_from_state(
                self.view_manager.get(idx), self, canvas
            )
        finally:
            self._applying_view = old_applying_view
            if dirty is not None:
                dirty.end_restore()
        # Analysis pickers follow each analysis View's own attachments
        # (Stage 1 source isolation). Time View projection must not rebuild
        # analysis candidates — that would re-couple the two scopes.
        state = self.view_manager.get(idx)
        set_attachment_context = getattr(
            self.navigator, "set_attachment_context", None,
        )
        if callable(set_attachment_context):
            pane_role = None
            if self.chart_stack.split_active():
                pane_role = (
                    "副栏" if idx == self._secondary_view_idx else "主栏"
                )
            set_attachment_context(
                section_label="时域",
                view_name=state.name,
                pane_role=pane_role,
            )
        empty = getattr(self.navigator, 'set_empty_state_context', None)
        if callable(empty):
            empty(section_label='时域', view_name=state.name)
        self._sync_record_curve_tree(state)
        self._view_templates.schedule_refresh()
        self._time_align.schedule()

    def _sync_focus_accent(self):
        idx = self._focused_view_idx
        color = None
        if idx is not None and 0 <= idx < len(self.view_manager.views):
            color = self.view_manager.get(idx).tab_color
        setter = getattr(self.chart_stack, 'set_focus_accent', None)
        if callable(setter):
            setter(color)

    def _hint_focused_pane(self, action_label):
        if not self.chart_stack.split_active():
            return False
        idx = self._focused_view_idx
        if idx is None or not (0 <= idx < len(self.view_manager.views)):
            return False
        role = "主栏" if idx == self._primary_view_idx else "副栏"
        name = self.view_manager.get(idx).name
        self.toast(f"{action_label} 作用于 {role} · {name} · 点另一栏可改", "info")
        return True

    def _install_view_shortcuts(self):
        from PyQt5.QtWidgets import QShortcut
        from PyQt5.QtGui import QKeySequence
        from PyQt5.QtCore import Qt
        from ..command_registry import CommandId, bindings_for

        self._view_shortcuts = []
        for i in range(9):
            sc = QShortcut(QKeySequence(f"Alt+{i + 1}"), self)
            sc.setContext(Qt.ApplicationShortcut)
            idx = i
            sc.activated.connect(
                lambda bound=idx: self._switch_view_for_active_section(bound))
            self._view_shortcuts.append(sc)

        for command_id, delta in (
            (CommandId.NEXT_VIEW, 1),
            (CommandId.PREVIOUS_VIEW, -1),
        ):
            for sequence in bindings_for(command_id):
                shortcut = QShortcut(sequence, self)
                shortcut.setContext(Qt.WindowShortcut)
                shortcut.activated.connect(
                    partial(self._cycle_view_for_active_section, delta)
                )
                self._view_shortcuts.append(shortcut)

    def _active_view_surface(self):
        """Return ``(mode, tabbar, manager)`` for the shown chart section."""
        chart_stack = getattr(self, "chart_stack", None)
        if chart_stack is None or sip.isdeleted(chart_stack):
            return None
        if not chart_stack.isVisible():
            return None
        mode = chart_stack.current_mode()
        if mode in ("fft", "fft_time", "frf", "order"):
            page = getattr(chart_stack, f"page_{mode}", None)
            managers = getattr(self, "analysis_managers", {})
            manager = managers.get(mode)
            tabbar = getattr(page, "tabbar", None)
        else:
            mode = "time"
            manager = getattr(self, "view_manager", None)
            tabbar = getattr(self, "view_tabbar", None)
        if manager is None or tabbar is None or sip.isdeleted(tabbar):
            return None
        if not tabbar.isVisible():
            return None
        return mode, tabbar, manager

    @staticmethod
    def _focus_has_view_switch_transaction(focus) -> bool:
        """Whether a focused native/editor owner must retain Ctrl+Tab."""
        from PyQt5.QtWidgets import QAbstractItemView

        current = focus
        while current is not None:
            composing = getattr(current, "is_ime_composing", None)
            if callable(composing) and composing():
                return True
            if (
                isinstance(current, QAbstractItemView)
                and current.state() == QAbstractItemView.EditingState
            ):
                return True
            if bool(current.property("viewSwitchTransactionActive")):
                return True
            current = current.parentWidget()
        return False

    def _view_cycle_surface(self):
        """Resolve a safe section target for a window-level cycle intent."""
        from PyQt5.QtWidgets import QApplication, QDialog

        if sip.isdeleted(self) or not self.isVisible():
            return None
        app = QApplication.instance()
        if (
            app is None
            or app.activeModalWidget() is not None
            or app.activePopupWidget() is not None
        ):
            return None
        focus = app.focusWidget()
        active = app.activeWindow()
        quickref = getattr(self, "_quickref_panel", None)
        quickref_focus = bool(
            quickref is not None
            and not sip.isdeleted(quickref)
            and quickref.isVisible()
            and focus is not None
            and (focus is quickref or quickref.isAncestorOf(focus))
        )
        if isinstance(active, QDialog):
            return None
        if (
            active is not None
            and active is not self
            and not self.isAncestorOf(active)
            and not quickref_focus
        ):
            return None
        if (
            focus is not None
            and not self.isAncestorOf(focus)
            and not quickref_focus
        ):
            return None
        surface = self._active_view_surface()
        if surface is None:
            return None
        _mode, tabbar, _manager = surface
        rename_active = getattr(tabbar, "is_inline_rename_active", None)
        if callable(rename_active) and rename_active():
            return None
        if focus is not None and self._focus_has_view_switch_transaction(focus):
            return None
        return surface

    def _cycle_view_for_active_section(self, delta: int) -> None:
        surface = self._view_cycle_surface()
        if surface is None:
            return
        _mode, _tabbar, manager = surface
        count = len(manager.views)
        if count <= 1:
            return
        current = manager.active
        if not (0 <= current < count):
            return
        target = (current + int(delta)) % count
        if target != current:
            self._switch_view_for_active_section(target)

    def _switch_view_for_active_section(self, idx):
        """Alt+i: switch the view of whatever section is currently shown.

        The time section keeps the cross-view pairing path (``_switch_view``);
        analysis sections (fft/fft_time/frf/order) route to their own manager via
        ``_on_analysis_switch``. Both already guard idx range + no-op on no
        change, so out-of-range Alt keys are safe.
        """
        mode = self.chart_stack.current_mode()
        if mode in ('fft', 'fft_time', 'frf', 'order'):
            self._on_analysis_switch(mode, idx)
        else:
            self._switch_view(idx)

    def _switch_view(self, idx, *, from_ultraview=False):
        if not (0 <= idx < len(self.view_manager.views)):
            return
        if not from_ultraview:
            self._ultraview.cancel_navigation()
        gate = self._time_render_gate()
        if gate is not None and (gate.busy or gate.pending_new_views):
            # A render or a queued new-View activation owns the next turn.
            # Even a shortcut to the just-created View must wait for its files.
            target = self.view_manager.get(idx)
            gate.defer_switch(getattr(target, "view_id", None), target=target)
            return
        if gate is not None:
            # An executed switch supersedes anything parked earlier.
            gate.clear_pending_switch()
        if idx == self.view_manager.active:
            return
        self._time_align.finish()
        if not (from_ultraview and self._ultraview._sync_navigating()):
            self._capture_focused_view()
        self.view_manager.set_active(idx)

    def _apply_active_view(self, idx):
        if not (0 <= idx < len(self.view_manager.views)):
            return
        if self._time_align.active and self._time_align.owner is not self.view_manager.get(idx):
            self._time_align.finish()
        # Manager activation also covers duplicate, close and programmatic
        # selection. Never leave an explicit cover over the new View.
        if (self.chart_stack.current_mode() == "time"
                and self.chart_stack.page_transition().input_state() != "idle"):
            self.chart_stack.cancel_page_transition("direct-view-switch")
        self._sync_pane_bindings_from_manager()
        partner = self.view_manager.split_with
        if partner is None:
            self.chart_stack.exit_split()
        else:
            self.chart_stack.enter_split()
            # Measure and settle both panes at the user's original widths.
            split = self._ultraview._restoring_split()
            if split is not None:
                self.chart_stack._time_split.setSizes(list(split.sizes))
            self._ensure_secondary_range_signal_connected()
        self._view_focus.focused = idx
        self._sync_focus_accent()
        # The shared navigator belongs to the visible section.  A Time-view
        # restore may still call this method while an analysis section is on
        # screen (notably at the end of project reopen); in that case it must
        # not overwrite the analysis View's projected attachments/empty owner.
        if self.chart_stack.current_mode() == 'time':
            if self.files:
                self._render_view_to_canvas(
                    idx, self.canvas_time, update_primary_ui=True)
                if partner is not None:
                    self._render_view_to_canvas(
                        partner,
                        self.chart_stack.secondary_canvas(),
                        update_primary_ui=False,
                    )
            else:
                self._project_view_controls(idx)

    def _on_view_split(self, other_idx):
        # Moving a tab can renumber the same pair. A removed peer must
        # still exit split even when there is no subsequent active_changed.
        manager = self.view_manager
        if (
            other_idx is not None and 0 <= other_idx < len(manager.views)
            and self._view_focus.owner("primary") is manager.get(manager.active)
            and self._view_focus.owner("secondary") is manager.get(other_idx)
        ):
            return
        self._capture_focused_view()
        # Splitting re-renders the already active primary View before drawing
        # its partner. Canvas.clear() legitimately emits an empty cursor
        # readout during that render, but it must not discard the active
        # floating pill merely because the View itself has not changed.
        active_pill_snapshot = self.chart_stack.cursor_pill_snapshot()
        self._sync_pane_bindings_from_manager()
        if other_idx is None:
            self.chart_stack.exit_split()
            self._view_focus.secondary = None
            self._view_focus.focused = self.view_manager.active
            self._sync_focus_accent()
            # F8: mirror `_apply_active_view` — only the time section owns the
            # shared navigator projection. Non-time must not fall through the
            # "no files" else and overwrite an analysis View's empty-state.
            if self.chart_stack.current_mode() == 'time':
                if self.files:
                    self._render_view_to_canvas(
                        self.view_manager.active,
                        self.canvas_time,
                        update_primary_ui=True,
                    )
                else:
                    self._project_view_controls(self.view_manager.active)
            return
        if not (0 <= other_idx < len(self.view_manager.views)):
            self.chart_stack.exit_split()
            return

        self.chart_stack.enter_split()
        self._ensure_secondary_range_signal_connected()
        self._view_focus.focused = self.view_manager.active
        self._sync_focus_accent()
        if self.chart_stack.current_mode() == 'time':
            if self.files:
                self._render_view_to_canvas(
                    self.view_manager.active, self.canvas_time, update_primary_ui=True
                )
                self._render_view_to_canvas(
                    other_idx, self.chart_stack.secondary_canvas(), update_primary_ui=False
                )
                self.chart_stack.restore_cursor_pill_snapshot(
                    active_pill_snapshot
                )
            else:
                self._project_view_controls(self.view_manager.active)

    def _on_view_clear_split(self, idx):
        self._capture_focused_view()
        self.view_manager.clear_split_for(idx)

    def _on_time_view_rename(self, idx, name):
        """F10: rename then refresh navigator empty-state for the active View."""
        self.view_manager.rename(idx, name)
        if self.chart_stack.current_mode() != 'time':
            return
        if idx != self.view_manager.active:
            return
        if not (0 <= idx < len(self.view_manager.views)):
            return
        state = self.view_manager.get(idx)
        empty = getattr(self.navigator, 'set_empty_state_context', None)
        if callable(empty):
            empty(section_label='时域', view_name=state.name)

    def _restore_view_xlim(
        self, canvas, xlim, *, allow_partial_exact_data=False,
    ):
        """Restore a View X range only while it still frames current data.

        An imported WWT range may intentionally include modest margins beyond
        its data union, so strict containment is too strong.  A stale View or
        project range must still be rejected before it can render an empty or
        mostly-empty chart.  Keep a non-contained range only when at least half
        of its visible span intersects the newly plotted data; otherwise frame
        the ordinary data union.  Exact curve bindings are different: their X
        identity cannot silently switch to another source, and a WinWert first
        frame may intentionally clip part of that exact data.  Such a range is
        retained while it still has a real overlap.  Both paths leave final
        settlement to the caller.
        """
        if xlim is None:
            return
        try:
            lo, hi = (float(value) for value in xlim)
        except (TypeError, ValueError):
            return

        fits = getattr(self, "_preserved_xlim_fits_data", None)
        frame = getattr(canvas, "frame_x_to_data", None)
        keep = True
        if callable(fits) and callable(frame):
            keep = bool(fits(canvas, lo, hi))
            if not keep:
                union_getter = getattr(canvas, "get_data_x_union", None)
                union = union_getter() if callable(union_getter) else None
                if union is not None:
                    union_lo, union_hi = (float(value) for value in union)
                    width = hi - lo
                    overlap = min(hi, union_hi) - max(lo, union_lo)
                    if allow_partial_exact_data:
                        keep = isfinite(overlap) and overlap > 0.0
                    else:
                        keep = (
                            isfinite(width)
                            and width > 0.0
                            and isfinite(overlap)
                            and overlap / width
                            >= _MIN_RESTORED_X_DATA_FRACTION
                        )
        if keep:
            canvas.restore_visible_xlim((lo, hi), flush=False)
        elif callable(frame):
            frame()

    @staticmethod
    def _exceptional_initial_axis_ranges(state):
        """Return one-time Y fallbacks from exceptional curve bindings.

        These ranges establish the first frame only.  They carry no tick,
        grid, Home, or resize policy; persisted ViewState ylims always win.
        Multiple exceptional curves sharing one axis contribute their finite
        union so they stay co-axial even before a live range has been saved.
        """
        ranges = {}
        for binding in getattr(state, "curve_bindings", None) or ():
            axis_id = str(getattr(binding, "axis_id", "") or "").strip()
            try:
                lo, hi = (float(value) for value in binding.y_range)
            except (AttributeError, TypeError, ValueError):
                continue
            if not (isfinite(lo) and isfinite(hi) and hi > lo and axis_id):
                continue
            existing = ranges.get(axis_id)
            if existing is None:
                ranges[axis_id] = (lo, hi)
            else:
                ranges[axis_id] = (min(existing[0], lo), max(existing[1], hi))
        return ranges

    def _pinned_cursor_controller(self):
        stack = getattr(self, "chart_stack", None)
        controller = getattr(stack, "_pinned_cursors", None) if stack is not None else None
        begin = getattr(controller, "begin_restore_presentation", None)
        if not callable(begin):
            return None
        return controller

    def _begin_pinned_view_restore(self, canvas, state):
        controller = self._pinned_cursor_controller()
        if controller is None or canvas is None:
            return None
        return controller.begin_restore_presentation(
            canvas, getattr(state, "view_id", None),
        )

    def _commit_pinned_view_restore(self, canvas, token) -> bool:
        controller = self._pinned_cursor_controller()
        commit = getattr(controller, "commit_restore_presentation", None)
        if token is None or not callable(commit):
            return False
        return bool(commit(canvas, token))

    def _cancel_pinned_view_restore(self, canvas, token) -> None:
        controller = self._pinned_cursor_controller()
        cancel = getattr(controller, "cancel_restore_presentation", None)
        if token is None or not callable(cancel):
            return
        cancel(canvas, token)

    def _render_view_to_canvas(self, idx, canvas, *, update_primary_ui):
        """Project View ``idx`` onto ``canvas``, serialized against re-entry.

        The scope is the whole projection, not just the plot: apply-controls,
        plot, X/Y restore and the navigator re-projection in the tail must all
        describe ONE View, and the plot in the middle pumps the event loop.
        """
        with self._time_render_scope():
            return self._render_view_onto_canvas(
                idx, canvas, update_primary_ui=update_primary_ui,
            )

    def _render_view_onto_canvas(self, idx, canvas, *, update_primary_ui):
        if canvas is None:
            return
        if not (0 <= idx < len(self.view_manager.views)):
            return
        state = self.view_manager.get(idx)
        # Snapshot/restore is only for off-screen secondary renders in split
        # mode. Primary view switches must show the target view's cursor state,
        # not the previous view's last readout.
        cursor_pill_snapshot = (
            self.chart_stack.cursor_pill_snapshot()
            if not update_primary_ui
            else None
        )
        restore_idx = self._focused_view_idx
        old_applying_view = getattr(self, '_applying_view', False)
        self._applying_view = True
        dirty = getattr(self, "_project_dirty", None)
        if dirty is not None:
            dirty.begin_restore()
        rendered = None
        pin_token = None
        try:
            # The pane already belongs to the incoming View. Finishing the
            # outgoing preview can emit range signals with the OLD axes.
            # Keep these inside the projection guard, before repainting.
            coord = getattr(self, "_ultraview", None)
            if coord is not None:
                from ..ultraview_state import UltraViewRef

                coord.offer_capture_bound_canvas(
                    canvas, incoming_ref=UltraViewRef("time", state.view_id)
                )
            pin_token = self._begin_pinned_view_restore(canvas, state)
            self._view_bridge.apply_controls_from_state(state, self, canvas)
            if update_primary_ui and state.cursor_mode == 'off':
                self.chart_stack.clear_cursor_pill()
            # Write incoming remark intent before the plot so the plot-channels
            # closeout (not a post-settle second pass) is the single projector.
            restore_remarks = getattr(canvas, "restore_remarks", None)
            if callable(restore_remarks):
                restore_remarks(state.remarks)
            # C3: keep the just-cleared scene off the viewport until the
            # restore transaction has settled. Nested-safe with the
            # plot_channels wrap inside ``_plot_time_on_canvas``.
            with self._canvas_display_update_scope(canvas):
                rendered = self._plot_time_on_canvas(
                    canvas,
                    update_primary_ui=update_primary_ui,
                    defer_first_frame=(state.xlim is not None),
                    defer_axis_finalize=True,
                    **({"section_entry": True} if self.chart_stack.section_display.pending else {}),
                )
                # Chart-options log/title/labels/grid are View-owned appearance.
                # Log must land before range restore so xlim/ylims stay in data
                # coordinates against the transformed axes.
                self._apply_view_chart_appearance(state, canvas)
                # Restoring a View is ONE transaction (2026-08-15 view-switch
                # quality settlement spec §3.1): X, then Y, then ticks, and only
                # then a single settlement.  _restore_view_xlim keeps the
                # transaction open; settle_view_restore() below is what flushes.
                self._restore_view_xlim(
                    canvas,
                    state.xlim,
                    allow_partial_exact_data=bool(
                        getattr(state, "curve_bindings", None)
                    ),
                )
                axis_opts = state.axis_opts or {}
                tick_opts = axis_opts.get('tick_density') or {}
                default_x, default_y = DEFAULT_CHART_TICK_DENSITY
                xt = int(tick_opts.get('x', default_x))
                yt = int(tick_opts.get('y', default_y))
                initial_axis_ranges = self._exceptional_initial_axis_ranges(state)
                restored_axis_handles = canvas.restore_visible_ylims(
                    state.ylims,
                    initial_axis_ranges=initial_axis_ranges,
                    fit_y_divisions=yt,
                )
                self._repair_log_axis_ranges(state, canvas)
                canvas.set_tick_density(
                    xt,
                    yt,
                    reframe_overlay_y=not bool(restored_axis_handles),
                )
                restore_anchor = getattr(canvas, "restore_subplot_anchor", None)
                if callable(restore_anchor):
                    anchor = restore_anchor(self._view_focus.subplot_anchor(state))
                    if anchor is not None or not canvas.axes_list:
                        self._view_focus.remember_subplot_anchor(state, anchor)
                # A split restore paints the overlay twice during layout.
                # Unlike the subplot cache, its stroke is paid on both paints.
                if state.plot_mode == "overlay" and self.view_manager.split_with is not None:
                    canvas.settle_view_restore(defer_aa=True)
                else:
                    canvas.settle_view_restore()
                self.chart_stack._card_for_canvas(canvas).toolbar.settle_view_history(state)
                restore_placement = getattr(canvas, "restore_cursor_placement", None)
                if callable(restore_placement):
                    restore_placement(state.cursor_placement)
                if update_primary_ui:
                    self._sync_record_curve_tree(state)
                if pin_token is not None and self._commit_pinned_view_restore(
                    canvas, pin_token,
                ):
                    pin_token = None
        finally:
            if pin_token is not None:
                self._cancel_pinned_view_restore(canvas, pin_token)
            self._applying_view = old_applying_view
            if dirty is not None:
                dirty.end_restore()
            # F8: secondary-pane restore must not project time controls while
            # an analysis section owns the shared navigator.
            if (
                restore_idx is not None
                and self.chart_stack.current_mode() == 'time'
            ):
                self._project_view_controls(restore_idx)
            if cursor_pill_snapshot is not None:
                self.chart_stack.restore_cursor_pill_snapshot(cursor_pill_snapshot)
        if coord is not None:
            from ..ultraview_state import UltraViewRef

            new_ref = UltraViewRef("time", state.view_id)
            coord.bind_canvas(canvas, new_ref)
            coord.request_capture(new_ref, canvas, "time-render")
        return rendered

    def _sync_record_curve_tree(self, state=None) -> None:
        """Project the focused Time View's record-only Y bindings onto ChannelTree.

        ChannelTree owns presentation. This entry is idempotent: Time Section
        off, no files, or no valid Time View always clears stale rows.
        """
        setter = getattr(getattr(self, "navigator", None), "set_record_curve_rows", None)
        if not callable(setter):
            return

        def _clear():
            setter(None, ())

        stack = getattr(self, "chart_stack", None)
        current_mode = getattr(stack, "current_mode", None)
        mode = current_mode() if callable(current_mode) else ""
        if mode != "time" or not getattr(self, "files", None):
            _clear()
            return
        if state is None:
            getter = getattr(self, "_focused_time_view_state", None)
            resolved = getter() if callable(getter) else None
            if resolved is None:
                _clear()
                return
            state = resolved[1]
        if state is None:
            _clear()
            return
        view_id = str(getattr(state, "view_id", "") or "")
        if not view_id:
            _clear()
            return
        hidden = {
            str(item)
            for item in (getattr(state, "hidden_curve_binding_ids", None) or ())
        }
        rows = []
        for binding in getattr(state, "curve_bindings", None) or ():
            y_ref = getattr(binding, "y_ref", None)
            if getattr(y_ref, "kind", None) != "wwt_record":
                continue
            binding_id = str(getattr(binding, "binding_id", "") or "")
            owner_fid = str(getattr(y_ref, "fid", "") or "")
            record_index = getattr(y_ref, "record_index", None)
            if not binding_id or not owner_fid or record_index is None:
                continue
            rows.append({
                "binding_id": binding_id,
                "owner_fid": owner_fid,
                "record_index": int(record_index),
                "name": str(getattr(binding, "display_name", "") or binding_id),
                "unit": str(getattr(binding, "unit", "") or ""),
                "color": str(getattr(binding, "color", "") or RECORD_CURVE_FALLBACK_COLOR),
                "visible": binding_id not in hidden,
            })
        if not rows:
            _clear()
            return
        setter(view_id, rows)

    def _on_record_curve_visibility_toggled(self, view_id, binding_id, visible):
        """Apply one record-eye payload to its still-focused Time View only."""
        resolved = self._focused_time_view_state()
        if resolved is None:
            self._sync_record_curve_tree()
            return
        idx, state = resolved
        focused_view_id = str(getattr(state, "view_id", "") or "")
        canvas = self._canvas_for_view_index(idx)

        # The tree's payload is an optimistic UI event. It is stale as soon
        # as focus changed, the View was replaced, or its bound canvas went
        # away; never fall back to the active primary View in those cases.
        if (
            not focused_view_id
            or focused_view_id != str(view_id or "")
            or canvas is None
        ):
            self._sync_record_curve_tree(state)
            return
        bid = str(binding_id or "")
        binding = None
        for item in getattr(state, "curve_bindings", None) or ():
            if str(getattr(item, "binding_id", "") or "") == bid:
                binding = item
                break
        y_ref = getattr(binding, "y_ref", None) if binding is not None else None
        if binding is None or getattr(y_ref, "kind", None) != "wwt_record":
            self._sync_record_curve_tree(state)
            return
        hidden = [
            str(item)
            for item in (getattr(state, "hidden_curve_binding_ids", None) or [])
        ]
        if visible:
            hidden = [item for item in hidden if item != bid]
        elif bid not in hidden:
            hidden.append(bid)
        state.hidden_curve_binding_ids = hidden
        self._replot_canvas_for_view(idx, canvas, preserve_xlim=True)
        self._sync_record_curve_tree(state)

    # -- view tab-bar intent handlers (time section) --------------------
    def _on_view_new(self):
        self._ultraview.cancel_navigation()
        self._capture_current_view()
        prefs = self.navigator.follow_prefs()
        inherit = (
            prefs.inherit_on_new_view
            and not getattr(self, "_opening_project", False)
            and not getattr(self, "_restoring_project", False)
        )
        template_fids = []
        template_name = ""
        if inherit:
            from .file_scope_follow import resolve_new_view_template

            resolved = self._focused_time_view_state()
            section_att = (
                list(resolved[1].attached_file_ids) if resolved is not None else []
            )
            template_name = resolved[1].name if resolved is not None else ""
            # Time section: same-section template is the focused time View;
            # the time fallback is identical.
            template_fids = resolve_new_view_template(
                section_att, section_att, self.files
            )
        defer_activation = view_activation.defer_new_view_activation_after_pointer_release()
        idx = self.view_manager.new_view(activate=not defer_activation)
        if idx < 0:
            return
        if defer_activation:
            # The pointer-release timer can land inside another plot's
            # progress pump. Share the normal serial replay and cancellation.
            target = self.view_manager.get(idx)
            self._time_render.defer_switch(
                target.view_id, new_view=(target, tuple(template_fids), template_name),
            )
            self._schedule_pending_view_switch()
            return
        if inherit and template_fids:
            added = self._attach_files_to_focused_view(template_fids)
            if added:
                self.toast(
                    f"已继承 {len(added)} 个文件 · 来自 {template_name}",
                    "success",
                )

    def _activate_new_time_view_after_pointer_release(
        self, target, template_fids, template_name,
    ):
        """Finish a frozen-Windows new-View action after the button release."""
        idx = self.view_manager._index_of_state(target)
        if idx < 0:
            return
        self.view_manager.set_active(idx)
        if template_fids and self._view_focus.owner("focused") is target:
            added = self._attach_files_to_focused_view(template_fids)
            if added:
                self.toast(
                    f"已继承 {len(added)} 个文件 · 来自 {template_name}",
                    "success",
                )

    def _on_view_delete(self, idx):
        self._delete_time_view(idx, confirm=True)

    def _on_overflow_view_delete(self, idx):
        self._delete_time_view(idx, confirm=False)

    def _delete_time_view(self, idx, confirm=True):
        # 底栏色标 / 右键删除是低频误触面，时域每次确认。
        # » 面板行内 × 是整理台，直接执行，避免 Qt.Popup 被 QMessageBox 挤掉。
        if not (0 <= idx < len(self.view_manager.views)):
            return
        if len(self.view_manager.views) <= 1:
            return
        if confirm and not self._confirm_view_delete(self.view_manager.get(idx).name):
            return
        deleted = self.view_manager.get(idx)
        self.chart_stack.invalidate_page_transition_identity(
            "time", deleted.view_id, reason="time-view-deleted",
        )
        self._capture_current_view()
        self.view_manager.delete_view(idx)

    def _confirm_view_delete(self, name):
        box = QMessageBox(self)
        box.setWindowTitle("删除 View")
        box.setIcon(QMessageBox.Warning)
        box.setText(f"删除 View「{name}」？")
        box.setInformativeText("该视图的通道范围、分屏与已加入文件将一并移除，且无法撤销。")
        delete = box.addButton("删除", QMessageBox.DestructiveRole)
        cancel = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        fit_message_box_buttons_to_text(box)
        box.exec_()
        return box.clickedButton() is delete

    def _confirm_close_other_views(self, count, ordinal, name):
        box = QMessageBox(self)
        box.setWindowTitle(f"关闭其他 {count} 个 View？")
        box.setIcon(QMessageBox.Warning)
        box.setText(f"将只保留当前的 View {ordinal}「{name}」。")
        box.setInformativeText(
            "其他 View 保存的范围、split 和附件关系会一并移除。"
        )
        confirm = box.addButton("关闭其他", QMessageBox.DestructiveRole)
        cancel = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        fit_message_box_buttons_to_text(box)
        box.exec_()
        return box.clickedButton() is confirm

    def _confirm_close_all_views(self, count):
        box = QMessageBox(self)
        box.setWindowTitle(f"关闭全部 {count} 个 View？")
        box.setIcon(QMessageBox.Warning)
        box.setText(
            "完成后保留一个已重置的空白 View，工作区不会变成无 View 状态。"
        )
        box.setInformativeText(
            "全部 View 保存的范围、split 和附件关系会一并移除。"
        )
        confirm = box.addButton("关闭全部", QMessageBox.DestructiveRole)
        cancel = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        fit_message_box_buttons_to_text(box)
        box.exec_()
        return box.clickedButton() is confirm

    def _on_view_close_others(self, keep_view_id):
        manager = self.view_manager
        keep_idx = next(
            (
                idx
                for idx, state in enumerate(manager.views)
                if str(state.view_id) == str(keep_view_id)
            ),
            -1,
        )
        if keep_idx < 0 or len(manager.views) <= 1:
            return
        keep = manager.get(keep_idx)
        if not self._confirm_close_other_views(
            len(manager.views) - 1, keep_idx + 1, keep.name
        ):
            return
        self._capture_current_view()
        manager.retain_only_view(str(keep.view_id))

    def _on_view_close_all(self):
        manager = self.view_manager
        count = len(manager.views)
        if count <= 1:
            return
        if not self._confirm_close_all_views(count):
            return
        manager.reset_to_single_default()

    def _on_view_duplicate(self, idx):
        self._capture_current_view()
        self.view_manager.duplicate(idx)

    def _on_view_color(self, idx):
        if not (0 <= idx < len(self.view_manager.views)):
            return
        from PyQt5.QtGui import QColor

        current = QColor(self.view_manager.get(idx).tab_color)
        color = QColorDialog.getColor(current, self, "选择标签颜色")
        if color.isValid():
            self.view_manager.set_color(idx, color.name())
            if idx == self._focused_view_idx:
                self._sync_focus_accent()

    # -- axis opts / range capture helpers --------------------------------

    def _restore_view_time_filter(self, payload):
        panel = getattr(getattr(self, "inspector", None), "filter_panel", None)
        restore = getattr(panel, "restore_payload", None)
        if not callable(restore):
            return
        from ..view_state import normalize_time_filter

        restore(normalize_time_filter(payload))

    def _sync_focused_view_time_filter(self):
        if getattr(self, "_applying_view", False):
            return
        idx = getattr(self, "_focused_view_idx", None)
        if idx is None or not (0 <= idx < len(self.view_manager.views)):
            return
        from ..view_bridge import capture_time_filter

        self.view_manager.get(idx).time_filter = capture_time_filter(self)
        self._view_templates.schedule_refresh()

    def _time_filter_config_for_view(self, idx):
        from ..view_state import default_time_filter, normalize_time_filter

        if idx is None or not (0 <= idx < len(self.view_manager.views)):
            return default_time_filter()
        return normalize_time_filter(
            getattr(self.view_manager.get(idx), "time_filter", None)
        )

    def _time_filter_config_for_canvas(self, canvas):
        idx = self._view_index_for_canvas(canvas)
        if idx is None:
            idx = getattr(self, "_focused_view_idx", None)
        if idx is None:
            idx = getattr(self.view_manager, "active", None)
        return self._time_filter_config_for_view(idx)

    def _restore_view_axis_opts(self, axis_opts):
        axis_opts = axis_opts or {}
        top = self.inspector.top
        clear_bound_x = getattr(top, "set_curve_bound_xaxis_summary", None)
        if callable(clear_bound_x):
            clear_bound_x()

        # The range widgets are shared with analysis sections.  Restoring a
        # Time View while FRF/FFT is on screen must not overwrite the
        # analysis section's explicit range with Time View filter state.
        if self.chart_stack.current_mode() == 'time':
            range_opts = axis_opts.get('range_filter') or {}
            range_enabled = bool(range_opts.get('enabled', False))
            range_start = range_opts.get('start', top.spin_start.value())
            range_end = range_opts.get('end', top.spin_end.value())
            top.set_range_enabled(range_enabled, silent=True)
            top.set_range_values(range_start, range_end)

        spec = CustomXAxisSpec.from_axis_opts(axis_opts.get('x_axis'))
        requested_mode = spec.mode
        label = spec.label
        target_fid = spec.source_fid
        target_channel = spec.channel

        use_channel = requested_mode == CHANNEL_MODE
        if use_channel:
            # Candidate construction must see the restored applied spec so it
            # can retain a logical 0/N item or re-inject a legacy exact-source
            # item while the source still exists.
            self._custom_xaxis.adopt(spec)
            self._refresh_xaxis_candidates()
            combo = top._combo_xaxis_ch
            target_payload = selection_payload(spec)
            match_idx = -1
            for i in range(combo.count()):
                if combo.itemData(i) == target_payload:
                    match_idx = i
                    break
            use_channel = match_idx >= 0

        old_mode = top.combo_xaxis.blockSignals(True)
        old_combo = top._combo_xaxis_ch.blockSignals(True)
        old_label = top.edit_xlabel.blockSignals(True)
        _le = top._combo_xaxis_ch.lineEdit()
        _old_le = _le.blockSignals(True) if _le is not None else False
        try:
            if use_channel:
                self._custom_xaxis.adopt(
                    spec, xlabel=label or target_channel,
                )
                top.set_xaxis_mode('channel')
                top._combo_xaxis_ch.setEnabled(True)
                top._combo_xaxis_ch.setCurrentIndex(match_idx)
                top.set_xaxis_label(
                    label or target_channel or '',
                    auto_from_channel=(spec.label_origin == LABEL_ORIGIN_AUTO),
                )
            else:
                self._custom_xaxis.adopt(
                    CustomXAxisSpec(label=label), xlabel=label or None,
                )
                top.set_xaxis_mode('time')
                top._combo_xaxis_ch.setEnabled(False)
                _safe_label = label if (label and label != 'Time (s)') else ''
                top.set_xaxis_label(
                    _safe_label if requested_mode == 'time' else '',
                    auto_from_channel=False,
                )
        finally:
            top.edit_xlabel.blockSignals(old_label)
            top._combo_xaxis_ch.blockSignals(old_combo)
            top.combo_xaxis.blockSignals(old_mode)
            if _le is not None:
                _le.blockSignals(_old_le)
        update_xaxis_row = getattr(top, '_update_xaxis_channel_row_visible', None)
        if callable(update_xaxis_row):
            update_xaxis_row(top.combo_xaxis.currentIndex())

        tick_opts = axis_opts.get('tick_density') or {}
        default_x, default_y = DEFAULT_CHART_TICK_DENSITY
        xt = tick_opts.get('x', default_x)
        yt = tick_opts.get('y', default_y)
        self._set_tick_density_controls_silent(xt, yt)

    def _restore_curve_bound_xaxis_projection(self, state):
        """Show exact curve-local X ownership as read-only Inspector state."""
        bindings = list(getattr(state, "curve_bindings", None) or ())
        if not bindings:
            return
        claimed_channels = {
            (str(y_ref.fid), str(y_ref.channel))
            for binding in bindings
            if (
                (y_ref := getattr(binding, "y_ref", None)) is not None
                and getattr(y_ref, "kind", None) == "channel"
                and getattr(y_ref, "fid", None) is not None
                and getattr(y_ref, "channel", None)
            )
        }
        ordinary_channels = {
            (str(fid), str(channel))
            for fid, channel in (getattr(state, "checked", None) or ())
        } - claimed_channels
        if ordinary_channels:
            # Mixed Views still need their ordinary View-wide Custom-X; exact
            # auxiliary rows do not own or disable that shared control.
            return
        top = self.inspector.top
        projector = getattr(top, "set_curve_bound_xaxis_summary", None)
        if not callable(projector):
            return
        axis_opts = getattr(state, "axis_opts", None) or {}
        spec = CustomXAxisSpec.from_axis_opts(axis_opts.get("x_axis"))
        label = str(spec.label or "")
        old_label = top.edit_xlabel.blockSignals(True)
        try:
            top.set_xaxis_label(label)
        finally:
            top.edit_xlabel.blockSignals(old_label)
        projector(f"文件内绑定 · {len(bindings)} 条曲线")

    def _applied_xaxis_opts(self):
        spec = getattr(self, '_custom_xaxis_spec', None)
        if not isinstance(spec, CustomXAxisSpec):
            fid = getattr(self, '_custom_xaxis_fid', None)
            channel = getattr(self, '_custom_xaxis_ch', None)
            if fid is not None and channel is not None:
                spec = CustomXAxisSpec(
                    mode=CHANNEL_MODE,
                    resolver=EXACT_SOURCE,
                    source_fid=str(fid),
                    channel=str(channel),
                )
            else:
                spec = CustomXAxisSpec()
        label = getattr(self, '_custom_xlabel', None)
        if label is None:
            label = spec.label
        if not label and spec.channel:
            label = spec.channel
        return replace(spec, label=str(label or '')).to_axis_opts()

    def _capture_range_change_into_view(self, state, canvas):
        prev_axis_opts = state.axis_opts or {}
        prev_x_axis = prev_axis_opts.get('x_axis') or self._applied_xaxis_opts()
        if self._capture_time_view(canvas) is not state:
            return
        axis_opts = dict(state.axis_opts or {})
        axis_opts['x_axis'] = prev_x_axis
        state.axis_opts = axis_opts

    def _replot_secondary_preserving_xlim(self):
        """Replot the secondary (compare) canvas after its own plot-mode flip
        (P2 Task 9 1b), preserving that pane's visible X window.

        The secondary holds a compare-view snapshot; its 分屏/叠加 control only
        changes the LAYOUT of that pane, so we redraw the secondary canvas
        in-place (with ``update_primary_ui=False`` so the primary stats strip /
        bookkeeping stay untouched) and re-apply the secondary's X window. No
        secondary canvas (split inactive) → no-op. X preservation follows the
        TimeDomain state-preservation lesson: keep the visible window when the
        new layout's extent still overlaps it."""
        canvas = self.chart_stack.secondary_canvas()
        idx = self._view_index_for_canvas(canvas)
        if self._capture_time_view(canvas) is not None:
            self._replot_canvas_for_view(idx, canvas)

    def _replot_canvas_for_view(self, idx, canvas, *, preserve_xlim=True):
        if idx is None or canvas is None:
            return
        cur_xlim = self._safe_capture_xlim_for(canvas) if preserve_xlim else None
        rendered = None
        try:
            rendered = self._render_view_to_canvas(
                idx,
                canvas,
                update_primary_ui=(canvas is self.canvas_time),
            )
        finally:
            if cur_xlim is not None:
                self._safe_restore_xlim_for(canvas, cur_xlim)
            self._capture_canvas_ranges_for_bound_view(canvas)
        return rendered
