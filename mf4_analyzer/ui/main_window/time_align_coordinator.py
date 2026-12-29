"""Two-point alignment belongs to the displayed View and its bound time canvas."""
from __future__ import annotations

from copy import deepcopy
from math import isfinite

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QObject, QTimer, Qt
from PyQt5.QtWidgets import QApplication, QAbstractSpinBox, QComboBox, QLineEdit, QWidget

from ..inspector_sections.time_align import NEXT_POINT
from ..plot_risk import PlotRiskLevel
from ..time_alignment import alignment_caption, move_remarks, shift_text, shifts_for, with_shift
from ..time_xaxis import CHANNEL_MODE, CustomXAxisSpec
from ..view_template import physical_groups


def _clocks(fd):
    if fd.is_native:
        store = fd.native_store
        for key in store.axis_ids():
            yield store.axis(key).values
    elif fd.time_array is not None:
        yield fd.time_array
    for record in fd.logical_channels.values():
        yield record["time"]


def _difference(current, previous):
    return {fid: current.get(fid, 0.) - previous.get(fid, 0.)
            for fid in current.keys() | previous.keys()}


class TimeAlignCoordinator(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.panel = panel = window.inspector.align_panel
        self.owner = self.canvas = self._reference = self._target = None
        self._initial = self._original_remarks = self._original_shifts = None
        self._first = self._pair = None
        self._steps = {}
        self._approved = self._initial_risk = None
        self._undo = None
        self._refresh = self._timer(self.refresh)
        self._redraw = self._timer(self.flush)
        panel.start_requested.connect(self.start)
        panel.cancel_requested.connect(self.cancel)
        panel.finish_requested.connect(self.finish)
        panel.clear_requested.connect(self.reset_file)
        panel.nudge_requested.connect(self.nudge)
        panel.shift_requested.connect(self.set_shift)
        window.navigator.alignment_requested.connect(self.start_from_card)
        window.navigator.channels_changed.connect(self.reset_pick)
        window.navigator.visibility_changed.connect(self.reset_pick)
        window.chart_stack.focus_changed.connect(self.schedule)
        window.toolbar.mode_changed.connect(self.schedule)
        window.view_manager.active_changed.connect(self.schedule)
        window.view_manager.views_changed.connect(self.schedule)
        for moved_on in (
            window.navigator.channels_changed, window.navigator.visibility_changed,
            window.chart_stack.focus_changed, window.toolbar.mode_changed,
            window.view_manager.active_changed, window.view_manager.views_changed,
            window.inspector.plot_time_requested,
        ):
            moved_on.connect(self._drop_undo)
        self.watch(window.canvas_time)
        self.schedule()

    def _timer(self, slot):
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(slot)
        return timer

    def watch(self, canvas):
        canvas.chart_rebuilt.connect(self.schedule)
        canvas.chart_rebuilt.connect(self._drop_undo)
        canvas.presentation_content_invalidated.connect(self.schedule)
        canvas.align_pick.picked.connect(self._pick)
        canvas.align_pick.hovered.connect(self._hover)

    @property
    def active(self):
        return self.owner is not None

    def schedule(self, *_):
        if not self.window._project_dirty.close_teardown_started:
            self._refresh.start(0)

    def _focus(self):
        w = self.window
        if w.chart_stack.current_mode() == "time":
            focus = w._focused_time_view_state()
            if focus:
                return focus[1], w._canvas_for_view_index(focus[0])
        return None, None

    def _current(self):
        state, canvas = self._focus()
        return (self.active and state is self.owner and canvas is self.canvas
                and not sip.isdeleted(canvas))

    def _groups(self, state):
        return tuple(physical_groups(state.attached_file_ids, self.window.files).values())

    def _group(self, fid):
        return next((g for g in self._groups(self.owner) if fid in g), ())

    def _name(self, fid):
        return self.window.files[fid].short_name

    def _full_name(self, fid):
        """The panel elides to its own width; a pre-shortened name would lose twice."""
        fd = self.window.files[fid]
        return f"{fd.filepath.stem} ·{fd.label_suffix}" if fd.label_suffix else fd.filepath.stem

    def reason(self):
        state, canvas = self._focus()
        if state is None or len(groups := self._groups(state)) < 2:
            return "当前 View 里只有一份文件"
        if self.window._custom_xaxis_spec.mode == CHANNEL_MODE:
            return "横坐标不是时间，不用对齐"
        if any(row.binding_id not in state.hidden_curve_binding_ids for row in state.curve_bindings):
            return "曲线自带横坐标，不能对齐"
        visible = set(canvas.align_pick.visible_fids()) if canvas is not None else set()
        drawn = [group for group in groups if visible.intersection(group)]
        if len(drawn) < 2:
            return "至少要有两份文件的曲线在图上"
        ref = state.time_alignment.get("reference")
        if ref and not any(ref in group for group in drawn):
            return f"先勾选基准 {self._name(ref)} 的一条曲线"
        return ""

    def refresh(self):
        self._refresh.stop()
        w = self.window
        if w._project_dirty.close_teardown_started:
            return
        if w._time_render_busy() or w._applying_view:
            return
        state, canvas = self._focus()
        if self.active and not self._current():
            self.finish()
            return
        if state is None or canvas is None:
            w.navigator.set_alignment_labels({})
            return
        readonly = w._custom_xaxis_spec.mode == CHANNEL_MODE
        if self.active and readonly:
            self.finish()
            return
        ref = self._reference or state.time_alignment.get("reference")
        shifts = shifts_for(state, w.files)
        colors = canvas.align_pick.colors()
        rows = []
        for group in self._groups(state):
            fid = group[0]
            rows.append(dict(fid=fid, label=self._full_name(fid), title=w.files[fid].filename,
                             reference=ref in group, shift=shifts.get(fid, 0.),
                             interval=self._steps.get(fid),
                             color=next((colors[f] for f in group if f in colors), None)))
        first, second = self._pair or (self._first, None)
        def point(sample):
            return (self._full_name(sample.source[0]), sample.x) if sample else None

        self.panel.project(rows, active=self.active, reason=self.reason(), readonly=readonly,
                           first=point(first), second=point(second),
                           prompt=self._next_prompt(self._full_name),
                           edited=self.active and state.time_alignment != self._initial)
        w.navigator.set_alignment_labels({fid: shift_text(value) for fid, value in shifts.items()})

    def _next_prompt(self, name=None):
        """Say which file the second point belongs to, by name when only one can."""
        name = name or self._name
        if self._first is None:
            return NEXT_POINT
        ref = self._group(self._reference)
        if self._first.source[0] not in ref:
            return f"再点 {name(self._reference)} 里的同一处"
        movable = [group for group in self._groups(self.owner) if group != ref]
        if len(movable) == 1:
            return f"再点 {name(movable[0][0])} 里的同一处"
        return "再点要移动的那份里的同一处"

    def start_from_card(self, fid):
        if self.active or self.start(fid):
            return
        if reason := self.reason():
            self.window.toast(reason, "warning")

    def start(self, fid=None):
        if self.active or self.window._time_render_busy() or self.reason():
            return False
        self._drop_undo()
        self.owner, self.canvas = self._focus()
        state, pick = self.owner, self.canvas.align_pick
        self._initial_risk = self.window._accepted_plot_risk(self.canvas)
        self._initial = deepcopy(state.time_alignment)
        self._original_remarks = self.canvas.snapshot_remarks()
        self._original_shifts = shifts_for(state, self.window.files)
        intervals = pick.intervals()
        groups = self._groups(state)
        self._reference = self._initial.get("reference") or next(
            g[0] for g in groups if any(f in intervals for f in g))
        for group in groups:
            self._steps[group[0]] = next((dt for f, dt in intervals.items() if f in group), None)
        self._target = next((g[0] for g in groups if self._reference not in g and fid in g),
                            next(g[0] for g in groups if self._reference not in g))
        QApplication.instance().installEventFilter(self)
        self.reset_pick()
        self.refresh()
        return True

    def reset_pick(self, *_):
        if self._current():
            self._first = self._pair = None
            self.canvas.align_pick.begin("点一个好认的特征，例如换向的边沿")
        self.schedule()

    def _proposal(self, sample):
        ref = self._group(self._reference)
        first = self._first
        if not first or (first.source[0] in ref) == (sample.source[0] in ref):
            return None
        anchor, mover = (first, sample) if first.source[0] in ref else (sample, first)
        fid = self._group(mover.source[0])[0]
        shift = self.owner.time_alignment.get("shifts", {}).get(fid, 0.)
        return fid, shift + (anchor.x - mover.x), mover.interval

    def _hover(self, sample):
        if not self._current():
            return
        if not self._first:
            self.canvas.align_pick.set_preview(
                sample, f"{self._name(sample.source[0])}  {sample.x:.3f} s" if sample else "")
            return
        proposal = self._proposal(sample) if sample else None
        if not proposal:
            self.canvas.align_pick.set_preview(None)
            return
        fid, value, _ = proposal
        self.canvas.align_pick.set_preview(sample, f"{self._name(fid)} {shift_text(value)}")

    def _pick(self, sample):
        if not self._current() or self._redraw.isActive():
            return
        if self._first is None:
            self._first, self._pair = sample, None
            ref = self._group(self._reference)
            if sample.source[0] in ref:
                allowed = set(self.owner.attached_file_ids).difference(ref)
            else:
                allowed = ref
            self.canvas.align_pick.begin(self._next_prompt(), allowed, sample)
            self.refresh()
        elif proposal := self._proposal(sample):
            fid, value, step = proposal
            first = self._first
            if step:
                self._steps[fid] = step
            if self.set_shift(fid, value):
                self._pair = first, sample
                self._first = None
                anchor = first if first.source[0] in self._group(self._reference) else sample
                self.canvas.align_pick.begin("", mark=anchor.x)
                self.refresh()

    def nudge(self, fid, count):
        if not self._current():
            return
        step = self._steps.get(fid)
        if step:
            old = self.owner.time_alignment.get("shifts", {}).get(fid, 0.)
            self.set_shift(fid, old + count * step)

    def _approve(self, state, canvas, proposed):
        # A selected range can now include more samples. Ask before changing
        # saved intent. Reuse consent only for the very same risk on this card.
        w = self.window
        mode = w.chart_stack.plot_mode_for_canvas(canvas)
        if mode != "overlay":
            return True, None
        risk = w._estimate_current_time_overlay_risk(
            mode, w.channel_list.get_visible_checked_channels(),
            time_shifts=proposed.get("shifts", {}),
        )
        if risk.level is PlotRiskLevel.DANGER and risk != w._accepted_plot_risk(canvas):
            if not w._confirm_overlay_risk(risk) or self._focus()[0] is not state:
                return False, None
        return True, risk

    def set_shift(self, fid, value):
        if not self._current() or not isfinite(value) or self.window._time_render_busy():
            return False
        w = self.window
        group = self._group(fid)
        if not group or self._reference in group or w._custom_xaxis_spec.mode == CHANNEL_MODE:
            return False
        if value and any(w._time_shift_cache.shift(f, t, value) is None
                         for f in group for t in _clocks(w.files[f]) if t.size):
            w.toast("平移量超出时间轴精度", "warning")
            self.refresh()
            return False
        self._target = group[0]
        new = with_shift(self.owner, w.files, fid, value, reference=self._reference)
        if new != self.owner.time_alignment:
            ok, risk = self._approve(self.owner, self.canvas, new)
            if not ok or not self._current():
                self.refresh()
                return False
            self._approved = risk
            self.canvas.align_pick.remember_ghost(group)
            self.owner.time_alignment = new
            offsets = _difference(shifts_for(self.owner, w.files), self._original_shifts)
            self.owner.remarks = move_remarks(self._original_remarks, offsets)
            # Saving or leaving can capture the canvas before the queued paint.
            if self.owner.remarks:
                self.canvas.restore_remarks(self.owner.remarks)
            w._note_user_project_mutation()
            self._redraw.start(0)
        if self._first:
            self.reset_pick()
        self.refresh()
        return True

    def flush(self):
        self._redraw.stop()
        if self._current():
            self._render(self.owner, self.canvas, self._approved)

    def _render(self, owner, canvas, approved_risk=None):
        w = self.window
        if canvas is None or w.chart_stack.current_mode() != "time":
            return
        if canvas is not self._focus()[1]:
            w._render_view_to_canvas(w.view_manager._index_of_state(owner), canvas,
                                     update_primary_ui=canvas is w.canvas_time)
            return
        xlim = canvas.get_visible_xlim()
        ylims = canvas.get_visible_ylims()
        placement = canvas.snapshot_cursor_placement()
        w._update_time_source_range_limits(owner)
        with w._time_render_scope(projecting=True), w._canvas_display_update_scope(canvas):
            canvas.restore_remarks(owner.remarks)
            w._plot_time_on_canvas(canvas, update_primary_ui=canvas is w.canvas_time,
                                   defer_first_frame=xlim is not None, approved_risk=approved_risk)
            canvas.restore_visible_xlim(xlim, flush=False)
            canvas.restore_visible_ylims(ylims)
            canvas.settle_view_restore()
            canvas.restore_cursor_placement(placement)
        w._time_overview.schedule()
        self.schedule()

    def reset_file(self, fid):
        state, canvas = self._focus()
        w = self.window
        if (state is None or self.active or w._custom_xaxis_spec.mode == CHANNEL_MODE
                or fid not in shifts_for(state, w.files)):
            return False
        before = state.time_alignment
        remarks = canvas.snapshot_remarks()
        old = shifts_for(state, w.files)
        new = with_shift(state, w.files, fid, 0.)
        ok, risk = self._approve(state, canvas, new)
        if not ok:
            return False
        previous_risk = w._accepted_plot_risk(canvas)
        state.time_alignment = new
        state.remarks = move_remarks(remarks, _difference(shifts_for(state, w.files), old))
        w._note_user_project_mutation()
        self._render(state, canvas, risk)
        self._offer_undo(state, before, remarks, previous_risk)
        return True

    def _offer_undo(self, state, before, remarks, previous_risk):
        w = self.window
        expected = state.time_alignment
        after = deepcopy(state.remarks)
        required = set(before.get("shifts", {}))
        if before:
            required.add(before["reference"])

        def undo():
            idx = w.view_manager._index_of_state(state)
            if (idx < 0 or state.time_alignment is not expected or self.owner is state
                    or not required.issubset(state.attached_file_ids)):
                w.toast("对齐或 View 已变化，无法撤销", "warning")
                return False
            canvas = w._canvas_for_view_index(idx)
            old = shifts_for(state, w.files)
            state.time_alignment = before
            if CustomXAxisSpec.from_axis_opts(state.axis_opts.get("x_axis")).mode != CHANNEL_MODE:
                current = canvas.snapshot_remarks() if canvas is not None else state.remarks
                offsets = _difference(shifts_for(state, w.files), old)
                state.remarks = remarks if current == after else move_remarks(current, offsets)
            self._render(state, canvas, previous_risk)
            w._note_user_project_mutation()
            w._reconcile_project_dirty_with_canonical_session()
            return True

        message = alignment_caption(state, w.files) or "已清除对齐"
        self._undo = undo
        w.toast(message, "success", actions=(("撤销", undo),))

    def _drop_undo(self, *_):
        """The offer belongs to the moment right after the edit it reverts."""
        if self._undo is not None:
            undo, self._undo = self._undo, None
            self.window._toast.dismiss_action(undo)

    def before_remove(self, fids):
        if self.active and set(fids).intersection(self.owner.attached_file_ids):
            self.finish()

    def cancel(self):
        self.finish(cancel=True)

    def finish(self, *, cancel=False):
        if not self.active:
            return
        w, owner = self.window, self.owner
        before, remarks = self._initial, self._original_remarks
        previous_risk = self._initial_risk
        changed = owner.time_alignment != before
        if self._current():
            if cancel and changed:
                self._approved = previous_risk
                owner.time_alignment, owner.remarks = before, remarks
                self.flush()
                w._reconcile_project_dirty_with_canonical_session()
            elif self._redraw.isActive():
                self.flush()
        self.clear()
        if changed and not cancel and w.view_manager._index_of_state(owner) >= 0:
            self._offer_undo(owner, before, remarks, previous_risk)
        self.refresh()

    def clear(self):
        self._refresh.stop()
        self._redraw.stop()
        if self.active:
            QApplication.instance().removeEventFilter(self)
            if not sip.isdeleted(self.canvas):
                self.canvas.align_pick.end()
        self.owner = self.canvas = self._target = self._reference = None
        self._initial = self._original_remarks = self._original_shifts = None
        self._first = self._pair = None
        self._steps.clear()
        self._approved = self._initial_risk = None

    def eventFilter(self, obj, event):
        if (event.type() not in (QEvent.ShortcutOverride, QEvent.KeyPress)
                or not isinstance(obj, QWidget) or obj.window() is not self.window
                or not self._current()):
            return False
        key = event.key()
        if key not in (Qt.Key_Escape, Qt.Key_Left, Qt.Key_Right):
            return False
        if key != Qt.Key_Escape and isinstance(obj, (QAbstractSpinBox, QComboBox, QLineEdit)):
            return False
        event.accept()
        if event.type() == QEvent.KeyPress:
            if key == Qt.Key_Escape:
                if self._first:
                    self.reset_pick()
                else:
                    self.cancel()
            else:
                step = 10 if event.modifiers() & Qt.ShiftModifier else 1
                self.nudge(self._target, step if key == Qt.Key_Right else -step)
        return True
