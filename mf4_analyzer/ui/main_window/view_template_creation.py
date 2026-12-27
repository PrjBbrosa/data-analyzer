"""Plan, publish, and undo time Views built from a portable template."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from functools import partial
from weakref import ref

from PyQt5.QtCore import QTimer

from ..chart_stack.toolbar import DEFAULT_CHART_TICK_DENSITY
from ..time_xaxis import CustomXAxisSpec
from ..view_state import ViewState, default_view_tab_color, is_reusable_blank_view
from ..view_template import ViewTemplate, apply_projection, physical_groups, project_template
from . import view_activation


@dataclass(frozen=True)
class _Row:
    key: str
    fids: tuple
    name: str
    missing: tuple
    existing: bool
    matched: bool
    again: bool = False

    @property
    def skip(self):
        if self.existing and not self.again:
            return "已有这个 View"
        return "" if self.matched else "无匹配，跳过"


@dataclass(frozen=True)
class _Plan:
    original: ViewTemplate | None
    template: ViewTemplate
    selected: tuple
    overlay: bool
    rows: tuple
    targets: tuple
    capacity: int
    reuse: bool
    revision: tuple

    @property
    def error(self):
        if not self.targets:
            if any(row.existing for row in self.rows):
                return "没有要创建的 View，已有 View 的文件勾选后可再建一个"
            return "请选择有匹配通道的文件"
        if len(self.targets) > self.capacity:
            return f"需创建 {len(self.targets)} 个 View，当前还能创建 {self.capacity} 个"
        return ""

    @property
    def again(self):
        return frozenset(row.key for row in self.rows if row.again)


class ViewTemplateCreation:
    def __init__(self, window, coordinator):
        self._window = window
        self._coordinator = coordinator
        self._activation = QTimer(window)
        self._activation.setSingleShot(True)
        self._activation.timeout.connect(self._activate)
        self._pending = None

    def clear(self):
        self._activation.stop()
        self._pending = None

    def _focus(self):
        window = self._window
        if window.chart_stack.current_mode() != "time":
            return None
        resolved = window._focused_time_view_state()
        return resolved[1] if resolved else None

    def _blank(self):
        manager = self._window.view_manager
        active = manager.get(manager.active)
        if (active is self._focus() and manager.split_with is None
                and active.name == f"View {manager.active + 1}"
                and active.tab_color == default_view_tab_color(manager.active)
                and is_reusable_blank_view(active)):
            return active
        return None

    def _activate(self):
        if self._pending is None:
            return
        first, focus, reuse = self._pending
        self._pending = None
        window = self._window
        manager = window.view_manager
        idx = manager._index_of_state(first)
        # Replacing the blank retires its focused pane until _apply_active_view
        # binds the new object. The active slot, not that retired pane, owns it.
        current = manager.get(manager.active) if reuse else self._focus()
        if (idx < 0 or current is not focus or window.chart_stack.current_mode() != "time"
                or window._time_render_busy()
                or window._project_dirty.close_teardown_started):
            return
        with self._coordinator.approved_render(first):
            if reuse:
                # Replacing a blank does not emit active_changed.
                window._apply_active_view(idx)
            else:
                window._switch_view(idx)

    def _publish(self, states, blank, *, activate=True):
        window = self._window
        manager = window.view_manager
        focus = self._focus()
        if blank is not None:
            states[0].view_id = blank.view_id
        indexes = manager.append_states_atomic(
            states, replace_first=blank,
            before_replace=window._imports.transfer_target,
        )
        if not indexes:
            return False
        if activate:
            self._pending = (states[0], states[0] if blank else focus, blank is not None)
            if view_activation.defer_new_view_activation_after_pointer_release():
                self._activation.start(0)
            else:
                self._activate()
        self._coordinator.schedule_refresh()
        return True

    def _state(self, fids, projection, index, *, overlay=False):
        base = name = f"{self._window.files[fids[0]].filename} · {projection.template.name}"
        taken = {view.name for view in self._window.view_manager.views}
        count = 1
        while name in taken:
            count += 1
            name = f"{base} ({count})"
        # A first visit materializes the default X and ticks in controls.
        # Materialize them here too, so visiting a lazy tab isn't an edit.
        xt, yt = DEFAULT_CHART_TICK_DENSITY
        state = ViewState(
            name=name,
            tab_color=default_view_tab_color(index), attached_file_ids=list(fids),
            axis_opts={
                "tick_density": {"x": xt, "y": yt},
                "x_axis": CustomXAxisSpec().to_axis_opts(),
            },
        )
        state = apply_projection(state, projection)
        if overlay:
            state.plot_mode = "overlay"
        return state

    def plan(self, template, selected=None, *, overlay=False, again=()):
        """A preview for every physical file, based on the dialog's private draft.

        A file that already has a View of this template is skipped unless it
        is listed in ``again``. That View may have been edited since.
        """
        window = self._window
        manager = window.view_manager
        files = window.files
        groups = physical_groups(window.navigator_order.file_fids(), files)
        selected = tuple(groups) if selected is None else tuple(key for key in groups if key in selected)
        rows, targets = [], []
        for key, fids in groups.items():
            projection = project_template(template, fids, files)
            existing = not overlay and any(
                (view.template_link or {}).get("id") == template.id
                and view.attached_file_ids and set(view.attached_file_ids).issubset(fids)
                for view in manager.views
            )
            row = _Row(key, fids, files[fids[0]].filename, projection.missing,
                       existing, bool(projection.matched), existing and key in again)
            rows.append(row)
            if key in selected and not row.skip:
                targets.append((fids, projection))
        if overlay and targets:
            fids = tuple(fid for members, _ in targets for fid in members)
            merged = project_template(template, fids, files)
            targets = [(fids, merged)]
            # X has one shared name, so judging each file alone can hide missing X.
            rows = [
                _Row(row.key, row.fids, row.name,
                     tuple(m for m in merged.missing if m.group == row.key), False, True)
                if row.key in selected and not row.skip else row for row in rows
            ]
        blank = self._blank()
        revision = (
            id(self._focus()), id(manager.get(manager.active)), id(blank),
            tuple((fid, id(source)) for fid, source in files.items()),
        )
        return _Plan(
            self._coordinator.store.get(template.id), template, selected, overlay,
            tuple(rows), tuple(targets), manager.max_views - len(manager.views) + int(bool(blank)),
            blank is not None, revision,
        )

    def show_dialog(self, template_id=None):
        from ..widgets.view_template_multi import ViewTemplateMultiDialog

        dialog = ViewTemplateMultiDialog(
            self._window, self._coordinator.store.list, template_id,
            self._window.files, self.plan, self.submit, previews=self._coordinator.previews.get,
        )
        try:
            return bool(dialog.exec_())
        finally:
            dialog.deleteLater()

    def submit(self, plan):
        """Return an actionable error for a stale preview, or empty text on success."""
        window = self._window
        manager = window.view_manager
        coordinator = self._coordinator
        if plan.error:
            return plan.error

        def valid():
            coordinator.reload()
            return (not window._time_render_busy() and self._focus() is not None
                    and not window._project_dirty.close_teardown_started
                    and plan.original is not None
                    and self.plan(plan.template, plan.selected, overlay=plan.overlay,
                                  again=plan.again) == plan)

        stale = "文件、模板或 View 已变更，请核对刷新后的预览"
        if not valid():
            return stale
        blank = self._blank()
        states = [
            self._state(fids, projection, manager.active if blank and not i else
                        len(manager.views) + i - int(plan.reuse), overlay=plan.overlay)
            for i, (fids, projection) in enumerate(plan.targets)
        ]
        if not all(coordinator.confirm_risk(state) for state in states):
            return "已取消创建"
        if not valid():
            return stale
        previous = None
        if plan.template != plan.original:
            previous = (coordinator.store.list(), coordinator.store.default_id)
            updated = [plan.template if t.id == plan.template.id else t for t in previous[0]]
            if not coordinator.commit(updated, previous[1]):
                return "未能保存替代通道，未创建 View"
        if not self._publish(states, blank):
            if previous is not None:
                coordinator.commit(*previous)
            return "View 数量或来源已变更，请重新核对"
        self._offer_undo(states, blank, previous, f"已创建 {len(states)} 个 View")
        return ""

    def apply_new(self, template):
        """Keep WinWert binding intent intact and plot ordinary channels separately."""
        window = self._window
        manager = window.view_manager
        origin = self._focus()
        if origin is None or window._time_render_busy():
            return False
        fids = tuple(origin.attached_file_ids)
        projection = project_template(template, fids, window.files)
        if not projection.matched or len(manager.views) >= manager.max_views:
            message = "没有匹配的普通通道" if not projection.matched else "View 数量已达上限"
            window.toast(message, "warning")
            return False
        state = self._state(fids, projection, len(manager.views))
        valid = self._coordinator._guard(origin)
        if not self._coordinator.confirm_risk(state):
            return False
        if (not valid() or project_template(template, fids, window.files) != projection
                or not self._publish([state], None)):
            window.toast("View 或来源已变更，请重试", "warning")
            return False
        self._offer_undo([state], None, None, "已保留 WinWert 绑定曲线，另建 View 套用模板")
        return True

    def _offer_undo(self, states, blank, previous, message):
        coordinator = self._coordinator
        library = coordinator._library() if previous is not None else None
        stamps = []
        for state in states:
            sources = [(fid, ref(self._window.files[fid])) for fid in state.attached_file_ids]
            snapshot = (self._window._snapshot_focused_view_readonly()
                        if self._focus() is state and not self._pending else state)
            stamps.append((state, sources, coordinator.intent(state), coordinator.intent(snapshot)))
        coordinator.offer_undo(message, partial(self._undo, stamps, blank, previous, library))

    def _undo(self, stamps, blank, previous, library):
        window = self._window
        manager = window.view_manager
        coordinator = self._coordinator
        hint = coordinator.undo_hint()
        if hint:
            return hint
        unchanged = []
        for state, sources, stored, live in stamps:
            idx = manager._index_of_state(state)
            if idx < 0 or manager.partner_for(idx) is not None:
                continue
            if any(fd() is None or window.files.get(fid) is not fd() for fid, fd in sources):
                continue
            if coordinator.intent(state) not in (stored, live):
                continue
            if state is self._focus() and self._pending is None:
                if coordinator.intent(window._snapshot_focused_view_readonly()) != live:
                    continue
            unchanged.append(state)
        if not unchanged:
            return coordinator._reject("View 或文件已更改，无法撤销创建")
        if previous is not None:
            if coordinator._library() != library:
                return coordinator._reject("模板库已更改，无法撤销创建")
            if not coordinator.commit(*previous):
                return False
        self.clear()
        removed = 0
        for state in reversed(unchanged):
            idx = manager._index_of_state(state)
            if idx < 0:
                continue
            if blank is not None and state is stamps[0][0]:
                # Keep the same slot and import owner. Never write the retired blank.
                vars(state).update(vars(deepcopy(blank)))
                manager.views_changed.emit()
                if manager.active == idx:
                    window._apply_active_view(idx)
            elif len(manager.views) > 1:
                window._delete_time_view(idx, confirm=False)
            else:
                continue
            removed += 1
        if removed != len(stamps):
            window.toast(f"已撤销 {removed} 个 View，其余已变更或无法删除", "info")
        coordinator.schedule_refresh()
        window._reconcile_project_dirty_with_canonical_session()
        return bool(removed)

    def try_auto_apply(self, request, fids):
        """Handle one registered physical file without prompting or switching twice."""
        window = self._window
        manager = window.view_manager
        self._coordinator.reload()
        store = self._coordinator.store
        template = store.get(store.default_id)
        if not template or not fids or not window._imports.is_valid(request):
            return False
        origin = request.target_view_ref()
        activate = not request.template_view_created and self._focus() is origin
        blank = self._blank() if activate else None
        if window._time_render_busy():
            request.template_fallbacks.append("正在绘图")
            return False
        if not blank and len(manager.views) >= manager.max_views:
            request.template_fallbacks.append("View 已满")
            return False
        projection = project_template(template, fids, window.files)
        if not projection.matched:
            request.template_fallbacks.append("没有匹配通道")
            return False
        index = manager.active if blank else len(manager.views)
        state = self._state(fids, projection, index)
        if not self._coordinator.confirm_risk(state, automatic=True):
            request.template_fallbacks.append("叠加绘图开销过高")
            return False
        if not self._publish([state], blank, activate=activate):
            request.template_fallbacks.append("无法创建 View")
            return False
        request.template_view_created = True
        return True
