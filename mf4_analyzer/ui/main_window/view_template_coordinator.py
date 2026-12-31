"""Focused time View template commands and short-lived undo ownership."""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from functools import partial
import logging
from weakref import ref

from PyQt5.QtCore import QObject, QTimer

from .._color_utils import DEFAULT_CHANNEL_COLOR
from ..plot_risk import PlotRiskLevel
from ..view_template import (
    add_alias, apply_projection, apply_replacement, capture_template, compare, physical_groups,
    project_template, selected_projection, update_from_view, view_projection, x_source_changed,
)
from ..pg_canvas.template_preview import capture_preview, capture_save_previews
from ..view_template_preview import MAX_CURVES, usable_curves
from ..view_template_preview_store import ViewTemplatePreviewStore
from ..view_template_store import ViewTemplateStore, merge_snapshot
from .plot_prompt import filter_state
from .view_template_creation import ViewTemplateCreation


def _intent(snapshot):
    payload = snapshot.to_dict()
    # A camera gesture is allowed between apply and undo.
    del payload["xlim"], payload["ylims"]
    # Under 全时段 these endpoints mirror the viewport asynchronously.
    opts = payload["axis_opts"]
    if not opts.get("range_filter", {}).get("enabled"):
        opts.pop("range_filter", None)
    return payload


class ViewTemplateCoordinator(QObject):
    intent = staticmethod(_intent)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        settings = window._channel_scope_settings()
        self.store = ViewTemplateStore(settings)
        self.previews = ViewTemplatePreviewStore(settings)
        self.creation = ViewTemplateCreation(window, self)
        self._undo = None
        self._approved = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.refresh)
        self.bar = window.navigator.channel_list.config_bar
        self.bar.menu_requested.connect(self.show_menu)
        self.bar.status_requested.connect(self.show_status)
        window.view_manager.active_changed.connect(self.schedule_refresh)
        window.chart_stack.focus_changed.connect(self.schedule_refresh)
        window.toolbar.mode_changed.connect(self.schedule_refresh)
        # After the inspector forwards the click to plot_time, the drawn
        # filter may finally match a pending preview.
        window.inspector.time_ctx.plot_time_requested.connect(self.schedule_refresh)
        self.schedule_refresh()

    def clear(self):
        self._timer.stop()
        self._undo = self._approved = None
        self.creation.clear()

    def schedule_refresh(self, *_args):
        if not self._timer.isActive() and not self.window._project_dirty.close_teardown_started:
            self._timer.start(0)

    def _linked(self, state):
        return self.store.get((state.template_link or {}).get("id"))

    def ranges_changed(self, state):
        template = self._linked(state)
        if template and template.keep.y:
            self.schedule_refresh()

    def _projection(self, template, state):
        return view_projection(template, state, self.window.files)

    def refresh(self):
        w = self.window
        if w._project_dirty.close_teardown_started or w.chart_stack.current_mode() != "time":
            return
        focus = w._editable_time_focus()
        if not focus:
            return
        state = focus[1]
        template = self._linked(state)
        status = compare(state, self._projection(template, state)) if template else None
        self.bar.set_context(
            template, status, can_save=bool(state.checked),
            missing_name="" if template else (state.template_link or {}).get("name", ""),
        )

        if template:
            self._fill_preview(state, template, status)

    def _preview_canvas(self, owner):
        w = self.window
        focus = w._editable_time_focus()
        if not focus or focus[1] is not owner or w.chart_stack.current_mode() != "time":
            return None
        canvas = w.chart_stack.focused_canvas()
        if canvas is not None and w._view_index_for_canvas(canvas) == focus[0]:
            return canvas
        return None

    def _capture(self, owner, state, template, *, minimum=0, save=False):
        canvas = self._preview_canvas(owner)
        if canvas is not None and template.keep.x:
            try:
                if save:
                    return capture_save_previews(canvas, state, template, self.window.files)
                return capture_preview(canvas, state, template, self.window.files, minimum=minimum)
            except (ValueError, OSError, FloatingPointError):
                logging.getLogger(__name__).warning("无法读取模板预览 %s", template.id, exc_info=True)
        return (None, None, {}) if save else (None, {})

    def _write_preview(self, template_id, preview):
        if self.store.read_only_reason:
            return
        try:
            if preview is None:
                self.previews.remove(template_id)
            else:
                self.previews.put(template_id, preview)
        except OSError:
            logging.getLogger(__name__).warning("无法保存模板预览 %s", template_id, exc_info=True)

    def _fill_preview(self, state, template, status):
        if self.store.read_only_reason or not template.keep.x:
            return
        if status.differences and (
            not status.missing or any(d.field not in ("channels", "layout") for d in status.differences)
        ):
            return
        stored = self.previews.get(template.id)
        # Curves drawn before a manual edit are replaced even by fewer ones.
        count = 0 if stored and stored.stale else len(usable_curves(template, stored))
        if count >= min(MAX_CURVES, len(template.channels)):
            return
        if template.keep.filter:
            # The controls can match again before 绘图 replaces the old curves.
            canvas = self.window.chart_stack.focused_canvas()
            drawn = self.window._last_time_render_context_by_canvas.get(id(canvas))
            if drawn is None or drawn[3] != filter_state(state.time_filter):
                return
        preview, _ = self._capture(state, state, template, minimum=count)
        if len(usable_curves(template, preview)) > count:
            self._write_preview(template.id, preview)

    def _reject(self, reason):
        self.window.toast(reason, "warning")
        return False

    def _target(self):
        w = self.window
        if w.chart_stack.current_mode() != "time" or w._project_dirty.close_teardown_started:
            return None
        self.reload()
        focus = w._editable_time_focus()
        if not focus:
            self._reject("正在绘图，请稍后再试")
            return None
        idx, owner = focus
        canvas = w._canvas_for_view_index(idx)
        if canvas is None or w._view_index_for_canvas(canvas) != idx:
            return None
        return owner

    def _guard(self, owner, *, camera=True):
        """Capture references only. An undo toast must not pin source arrays."""
        w = self.window
        sources = [(fid, ref(w.files[fid])) for fid in owner.attached_file_ids if fid in w.files]
        snapshot = w._snapshot_focused_view_readonly()
        stamp = snapshot.to_dict() if camera else _intent(snapshot)
        persisted = owner.to_dict() if camera else _intent(owner)
        library = self._library()

        def valid():
            if self._target() is not owner or library != self._library():
                return False
            if any(fd() is None or w.files.get(fid) is not fd() for fid, fd in sources):
                return False
            current = w._snapshot_focused_view_readonly()
            if camera:
                return owner.to_dict() == persisted and current.to_dict() == stamp
            return _intent(owner) == persisted and _intent(current) == stamp

        return valid

    def reload(self):
        if self.store.reload():
            self.schedule_refresh()

    def _library(self):
        self.reload()
        return self.store.list(), self.store.default_id

    def commit(self, templates, default_id):
        try:
            self.store.commit_snapshot(templates, default_id)
        except (ValueError, OSError) as exc:
            return self._reject(f"无法保存 View 模板，{exc}")
        self.schedule_refresh()
        return True

    def _put(self, template):
        rows, default = self._library()
        if self.store.get(template.id):
            rows = [template if row.id == template.id else row for row in rows]
        else:
            rows = [*rows, template]
        return self.commit(rows, default)

    def offer_undo(self, message, callback, *, level="success"):
        """The callback returns False to give up, or a hint if it can still run later."""
        self._undo = callback
        self.window.toast(message, level, actions=(("撤销", partial(self.undo, callback)),))

    def undo_hint(self, owner=None):
        """What the user has to do before a View can be undone, or empty text."""
        w = self.window
        if w.chart_stack.current_mode() != "time":
            return "请先切回时域，再撤销"
        focus = w._editable_time_focus()
        if not focus:
            return "正在绘图，请稍后再撤销"
        if owner is not None and focus[1] is not owner and w.view_manager._index_of_state(owner) >= 0:
            return f"请先切回“{owner.name}”，再撤销"
        return ""

    def _offer_library_undo(self, message, library, template_id=None, shape=None, after=None):
        committed = self._library()

        def revert():
            if self._library() != committed:
                return self._reject("模板库已变化，无法撤销")
            if not self.commit(*library):
                return False
            if template_id is not None:
                self._write_preview(template_id, shape)
            if after is not None:
                after()
            return True

        self.offer_undo(message, revert)

    def undo(self, expected=None):
        callback = self._undo
        if callback is None or (expected is not None and callback is not expected):
            return self._reject("此操作已过期，无法撤销")
        self._undo = None
        outcome = callback()
        if isinstance(outcome, str):
            self.offer_undo(outcome, callback, level="warning")
            return False
        return outcome is not False

    def confirm_risk(self, state, *, automatic=False):
        rows = [(fid, name, state.colors.get((fid, name), DEFAULT_CHANNEL_COLOR))
                for fid, name in state.checked]
        risk = self.window._estimate_current_time_overlay_risk(
            state.plot_mode, rows, time_filter=state.time_filter,
            range_filter=state.axis_opts.get("range_filter", {}),
        )
        return risk.level is not PlotRiskLevel.DANGER or (
            not automatic and self.window._confirm_overlay_risk(risk)
        )

    @contextmanager
    def approved_render(self, state):
        self._approved = state
        try:
            yield
        finally:
            self._approved = None

    def render_approved(self, state):
        return state is not None and self._approved is state

    def _render(self, owner, target):
        w = self.window
        idx = w.view_manager._index_of_state(owner)
        canvas = w._canvas_for_view_index(idx)
        if x_source_changed(owner, target):
            w._invalidate_time_xaxis(canvas)
        # Keep the displayed object and pane binding. The snapshot already
        # includes the correct X window. A post-settle X restore would settle twice.
        vars(owner).update(vars(target))
        with self.approved_render(owner):
            w._replot_canvas_for_view(idx, canvas, preserve_xlim=False)
        w._time_overview.schedule()
        w._note_user_project_mutation()
        self.schedule_refresh()

    def _apply(self, owner, before, target, message, *, update=None):
        valid = self._guard(owner)
        if not self.confirm_risk(target):
            return False
        if not valid():
            return self._reject("当前 View 或模板已变化，请重新套用")
        library = self._library()
        if update and not self._put(update):
            return False
        self._render(owner, target)
        unchanged = self._guard(owner, camera=False)

        def revert():
            hint = self.undo_hint(owner)
            if hint:
                return hint
            if not unchanged():
                return self._reject("View、文件或模板已变化，无法撤销")
            if update and not self.commit(*library):
                return False
            self._render(owner, before)
            self.window._reconcile_project_dirty_with_canonical_session()
            return True

        self.offer_undo(message, revert)
        return True

    def apply(self, template_id, *, restoring=False):
        owner = self._target()
        template = self.store.get(template_id)
        if not owner or not template:
            return False
        if owner.curve_bindings:
            return self.creation.apply_new(template)
        before = self.window._snapshot_focused_view_readonly()
        if restoring:
            # Only undo what the status listed. Other attached files stay unchecked.
            projection = selected_projection(before, self._projection(template, before))
        else:
            projection = project_template(template, before.attached_file_ids, self.window.files)
        if not projection.matched:
            return self._reject(f"“{template.name}”在当前 View 中没有匹配的通道")
        target = apply_projection(before, projection, refit=not restoring)
        return self._apply(owner, before, target, f"已套用“{template.name}”")

    def restore(self):
        owner = self._target()
        template = owner and self._linked(owner)
        return bool(template and self.apply(template.id, restoring=True))

    def replace_missing(self, missing, name):
        owner = self._target()
        template = owner and self._linked(owner)
        if not template:
            return False
        before = self.window._snapshot_focused_view_readonly()
        if missing not in self._projection(template, before).missing:
            return self._reject("缺项已变化，请重新选择")
        try:
            updated = add_alias(template, missing, name)
        except ValueError as exc:
            return self._reject(str(exc))
        projection = self._projection(updated, before)
        if missing.is_x:
            if not projection.x or projection.x.channel != name:
                return self._reject("此名称无法改善横坐标覆盖，请另选通道")
            target = deepcopy(before)
            target.axis_opts["x_axis"] = projection.x.to_axis_opts()
            if x_source_changed(before, target):
                target.xlim = None
        else:
            members = physical_groups(before.attached_file_ids, self.window.files)[missing.group]
            keys = [key for key in projection.matched if key[0] in members and key[1] == name]
            if not keys:
                return self._reject("替代通道已不可用")
            target = apply_replacement(before, projection, keys)
        return self._apply(owner, before, target, f"已选择替代通道“{name}”", update=updated)

    def _replace_from_popup(self, missing, name):
        """Renamed channels come in batches, so go on with the next one."""
        if not self.replace_missing(missing, name):
            return False
        owner = self._target()
        template = owner and self._linked(owner)
        if template and self._projection(template, self.window._snapshot_focused_view_readonly()).missing:
            self.show_status()
        return True

    def update(self):
        owner = self._target()
        template = owner and self._linked(owner)
        if not template:
            return False
        library = self._library()
        try:
            state = self.window._snapshot_focused_view_readonly()
            updated = update_from_view(template, state, self.window.files)
        except ValueError as exc:
            return self._reject(str(exc))
        if updated == template:
            self.window.toast(f"“{template.name}”没有可更新的内容", "info")
            return True
        previous = self.previews.get(template.id)
        preview, _ = self._capture(owner, state, updated)
        if not self._put(updated):
            return False
        self._write_preview(template.id, preview)
        self._offer_library_undo(f"已更新“{template.name}”", library, template.id, previous)
        return True

    def _when_current(self, valid, command, *args):
        if valid():
            return command(*args)
        return self._reject("View 或模板已变化，请重新打开菜单")

    def show_menu(self):
        from ..widgets.view_template_popups import ViewTemplateMenu

        owner = self._target()
        if not owner:
            return
        w = self.window
        if self.store.read_only_reason:
            self._reject(self.store.read_only_reason)
        menu = ViewTemplateMenu(
            *self._library(), w._snapshot_focused_view_readonly(), w.files, w, previews=self.previews.get,
        )
        guarded = partial(self._when_current, self._guard(owner))
        menu.apply_requested.connect(partial(guarded, self.apply))
        menu.auto_requested.connect(partial(guarded, self._set_auto))
        menu.multi_requested.connect(partial(guarded, self.show_multi))
        menu.manage_requested.connect(partial(guarded, self.manage))
        menu.popup(self.bar.menu_button)

    def _set_auto(self, template_id):
        library = self.store.list(), self.store.default_id
        previous = self.store.get(library[1])
        template = self.store.get(template_id)
        if not self.commit(library[0], template_id):
            return
        if template is None:
            message = "已关闭新文件自动套用模板"
        elif previous:
            message = f"新文件将自动套用“{template.name}”，不再使用“{previous.name}”"
        else:
            message = f"新文件将自动套用“{template.name}”"
        self._offer_library_undo(message, library)

    def show_multi(self):
        owner = self._target()
        if owner:
            self.creation.show_dialog((owner.template_link or {}).get("id"))

    def show_status(self):
        from ..widgets.view_template_dialogs import preview_template
        from ..widgets.view_template_popups import ViewTemplateStatusPopup

        owner = self._target()
        if not owner:
            return
        template = self._linked(owner)
        if not template:
            return self.save()
        w = self.window
        state = w._snapshot_focused_view_readonly()
        status = compare(state, self._projection(template, state))
        current = preview_template(state, w.files)[0] if state.checked else None
        now, colors = self._capture(owner, state, current) if current else (None, {})
        popup = ViewTemplateStatusPopup(
            template, status, state, w.files, w, preview=self.previews.get(template.id),
            current=current, now=now, colors=colors,
        )
        guarded = partial(self._when_current, self._guard(owner))
        popup.restore_requested.connect(partial(guarded, self.restore))
        popup.save_requested.connect(partial(guarded, self.save))
        popup.update_requested.connect(partial(guarded, self.update))
        popup.replace_requested.connect(partial(guarded, self._replace_from_popup))
        popup.popup(self.bar.status_button)

    def save(self):
        from ..widgets.view_template_dialogs import ViewTemplateSaveDialog, preview_template

        owner = self._target()
        if not owner:
            return False
        w = self.window
        state = w._snapshot_focused_view_readonly()
        if not state.checked:
            return self._reject("请至少勾选一个普通通道")
        valid = self._guard(owner)
        fields = preview_template(state, w.files)
        previews = self._capture(owner, state, fields[0], save=True)
        dialog = ViewTemplateSaveDialog(self.store.list(), state, w.files, w, previews=previews, fields=fields)
        try:
            if not dialog.exec_():
                return False
            name, keep = dialog.name().strip(), dialog.keep()
        finally:
            dialog.deleteLater()
        if not valid():
            return self._reject("View 或模板已变化，请重新保存")
        library = self._library()
        old = next((t for t in library[0] if t.name.casefold() == name.casefold()), None)
        try:
            saved = capture_template(
                state, w.files, keep, name=name,
                template_id=old.id if old else self.store.new_draft_id(), replacing=old,
            )
        except ValueError as exc:
            return self._reject(str(exc))
        shape = None
        if old:
            saved = replace(saved, created_at=old.created_at, extra=old.extra)
            shape = self.previews.get(old.id)
            if keep.x:
                # Curves of learned names are stored under the primary name.
                previews = self._capture(owner, state, saved, save=True)
        if not self._put(saved):
            return False
        self._write_preview(saved.id, previews[int(keep.y)] if keep.x else None)
        before, link = owner.template_link, {"id": saved.id, "name": saved.name}
        if before != link:
            owner.template_link = link
            w._note_user_project_mutation()
        if not old:
            w.toast(f"已保存 View 模板“{saved.name}”", "success")
            return True

        def relink():
            if owner.template_link == link:
                owner.template_link = before
                w._reconcile_project_dirty_with_canonical_session()

        self._offer_library_undo(f"已替换 View 模板“{saved.name}”", library, saved.id, shape, relink)
        return True

    def manage(self):
        from ..widgets.view_template_manager import ViewTemplateManagerDialog

        owner = self._target()
        if not owner:
            return
        w = self.window
        library = self._library()
        state = w._snapshot_focused_view_readonly()

        def capture(template):
            return self._capture(owner, state, template)[0]

        dialog = ViewTemplateManagerDialog(
            *library, state, w.files, w,
            previews={t.id: self.previews.get(t.id) for t in library[0]},
            capture_preview=capture, id_factory=self.store.new_draft_id,
            selected_id=(owner.template_link or {}).get("id"),
            load_warning=self.store.load_warning or self.store.read_only_reason,
        )

        def save_drafts(drafts, default_id, previews):
            try:
                current = self._library()
                if current != library:
                    drafts, default_id = merge_snapshot(library, (drafts, default_id), current)
                self.store.commit_snapshot(drafts, default_id)
            except (ValueError, OSError) as exc:
                dialog.set_error(str(exc))
                return
            for template_id, preview in previews.items():
                self._write_preview(template_id, preview)
            self.previews.prune(t.id for t in drafts)
            self.schedule_refresh()
            dialog.mark_saved()
            dialog.accept()

        if self.store.read_only_reason:
            dialog.set_error(self.store.read_only_reason)
        dialog.save_requested.connect(save_drafts)
        try:
            dialog.exec_()
        finally:
            dialog.deleteLater()
