"""ProjectIOMixin: file load/close and .tlproj save/open for MainWindow."""

import inspect
import logging
import math
import os
from dataclasses import replace
from functools import partial
from pathlib import Path
from time import monotonic

from PyQt5.QtCore import QSettings
from PyQt5.QtWidgets import QDialog, QFileDialog, QMessageBox

from ...blf_dbc_candidates import (
    AUTO_PROBE_LIMIT,
    candidate_match_facts,
    dbc_candidate_identity,
    deduplicate_dbc_sets,
    normalize_dbc_paths,
)
from ...blf_dbc_library import default_set_name
from ...blf_dbc_discovery import DbcCandidateList, discover_dbc_selection, discover_dbc_sets
from ...blf_dbc_choice import (
    SOURCE_COMBO, SOURCE_LIBRARY, SOURCE_NEARBY, SOURCE_NEW, SOURCE_PROJECT,
    build_candidate_views, candidate_state, coverage_of, folder_rule_refusal,
    match_facts_detail, match_facts_label, rule_skip_reason, short_folder, short_set_label,
)
from ...io import DEFAULT_SOURCE_ADAPTER_REGISTRY, FileData
from ...io.can_binding import CanDecodeBinding, valid_dbc_sha256
from ...io.dbc_set import is_dbc_probe_failure
from ...io.file_data import TimeAxisProvenance
from ...io.import_diagnostics import (
    aggregate_import_diagnostics, summarize_import_notice,
)
from ...io.loader import AUDIO_VIDEO_EXTS
from ...ui_kit.message_box_buttons import fit_message_box_buttons_to_text


logger = logging.getLogger(__name__)


def _saved_file_fs(fd) -> float:
    """Legacy files persist ``fs``. A native source has no shared rate."""
    if getattr(fd, "is_native", False):
        return 0.0
    return float(fd.fs)


def _channel_edit_payload(fd):
    log = getattr(fd, "channel_edits", None)
    entries = getattr(log, "entries", None)
    if not entries:
        return []
    return log.to_json()


def _saved_order_for_sampling(fd, ref):
    """Channel order the HDF classifier should see: loader names only.

    Derived names are not on the reloaded source yet. Leaving them in the
    saved order would make a legacy simultaneous-rate comparison fail.
    """
    saved = list(getattr(ref, "channel_order", ()) or ())
    raw = getattr(ref, "channel_edits", None) or []
    derived = set()
    for item in raw:
        if isinstance(item, dict) and item.get("op") == "derive":
            name = item.get("name")
            if isinstance(name, str) and name.strip():
                derived.add(name.strip())
    if not derived:
        return saved
    getter = getattr(fd, "get_signal_channels", None)
    live = set(getter() or ()) if callable(getter) else set()
    extra = derived - live
    return [name for name in saved if name not in extra]


def _persisted_source_group(fd) -> str:
    """Group identity written on a file row. ``root`` stays omitted."""
    metadata = getattr(fd, "source_metadata", None) or {}
    group = str(metadata.get("group_id") or "").strip()
    if not group or group == "root":
        return ""
    return group


def _restore_requests_native(ref, resolved) -> bool:
    """Schema 6 native policy reopens MF4 through the explicit native broker."""
    if str(getattr(ref, "sampling_policy", "") or "") != "native":
        return False
    return Path(resolved).suffix.lower() in {".mf4", ".mdf"}


def _measured_rate(fd):
    """File-level Fs for legacy matching. Native sources have no shared rate."""
    if getattr(fd, "is_native", False):
        return None
    from ...io.file_data import LegacyAxisUnavailable

    try:
        return fd.fs
    except LegacyAxisUnavailable:
        return None


def _optional_rate(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _loaded_source_label(fd) -> str:
    name = getattr(fd, "filename", "") or Path(getattr(fd, "filepath", "")).name
    suffix = str(getattr(fd, "label_suffix", "") or "")
    if suffix:
        return f"{name} ·{suffix}"
    return str(name)


def _missing_source_label(ref) -> str:
    name = Path(str(getattr(ref, "path_abs", "") or "")).name
    group = str(getattr(ref, "source_group", "") or "").strip()
    if group and group != "root":
        return f"{name} ({group})"
    channels = [
        str(item).strip()
        for item in (getattr(ref, "channel_order", ()) or ())
        if str(item).strip()
    ][:3]
    if channels:
        return f"{name} [{', '.join(channels)}]"
    return name


def _skipped_edit_reason(item) -> str:
    if isinstance(item, (list, tuple)) and len(item) >= 3:
        return str(item[2])
    return ""


def _signal_name_set(fd) -> frozenset:
    getter = getattr(fd, "get_signal_channels", None)
    raw = getter() if callable(getter) else getattr(fd, "channels", ())
    return frozenset(
        str(name).strip() for name in (raw or ()) if str(name).strip()
    )


def _restore_load_kwargs(ref, resolved, pio, path) -> dict:
    """Loader kwargs for the first saved row of one physical path."""
    members = pio.resolve_dbc_members(ref, path)
    load_kwargs = {
        "project_dbc_members": members,
        "blf_dbc_paths": [str(member.preferred_path) for member in members],
        "blf_dbc_excluded_keys": tuple(ref.dbc_excluded_keys),
        "project_can_raw": ref.can_decode_mode == "raw" and not members,
    }
    if (resolved.suffix.lower() in {".csv", ".xlsx", ".xls"}
            and ref.time_source == "manual"
            and math.isfinite(float(ref.fs)) and float(ref.fs) > 0):
        # Carry explicit saved intent into the loader; generated
        # historical 1 kHz must never become a verified sample rate.
        load_kwargs["sampling_rate"] = float(ref.fs)
    return load_kwargs


def _restore_source_key(resolved, options):
    """Never share one reload across different saved CAN decode intent."""
    members = tuple(sorted(
        (tuple(os.path.normcase(str(item)) for item in member.paths
               or (member.declared_path,)), member.sha256 is not None, member.sha256 or "")
        for member in options["project_dbc_members"]
    ))
    return (
        str(resolved), members, tuple(sorted(set(options["blf_dbc_excluded_keys"]))),
        options["project_can_raw"],
    )


# Relative change of a re-estimated column Fs worth telling the user about.
_COLUMN_RATE_NOTICE_REL = 1e-3
# Child error codes that mean "this DBC choice cannot be used" (multi-DBC
# plan T2): the user is offered another choice instead of a generic error.
_DBC_CHOICE_ERROR_CODES = frozenset({"dbc_input_error", "dbc_conflict", "dbc_changed"})
_LEGACY_PROJECT_DBC_WARNING = "旧项目未保存 DBC 内容摘要，无法核验历史解码配置。"


def _column_rate_update_notice(saved_fs, current_fs):
    """Notice text when a time column's re-estimated Fs differs from the saved one."""
    try:
        saved = float(saved_fs)
        current = float(current_fs)
    except (TypeError, ValueError):
        return ""
    if not (math.isfinite(saved) and math.isfinite(current)) or saved <= 0 or current <= 0:
        return ""
    if abs(current / saved - 1.0) <= _COLUMN_RATE_NOTICE_REL:
        return ""
    return (
        f"采样率估计已更新：{saved:.2f} → {current:.2f} Hz"
        "（由中位间隔改为平均采样率）"
    )


def _native_policy_unapplied(ref, new_fid):
    """A native-policy project opened through the legacy loader stays unapplied."""
    from ...signal.channel_recipe import DeriveEntry, RecipeError, entry_from_dict

    skipped = []
    for item in getattr(ref, "channel_edits", None) or []:
        try:
            entry = entry_from_dict(item)
        except RecipeError:
            skipped.append((new_fid, "", "条目无法识别"))
            continue
        if isinstance(entry, DeriveEntry) and entry.apply_status == "unapplied":
            reason = "配方保持未应用"
        else:
            reason = "原生采样政策已记录，当前打开仍是公共轴，配方未应用"
        names = (entry.name,) if isinstance(entry, DeriveEntry) else entry.names
        for name in names:
            skipped.append((new_fid, name, reason))
    return skipped


def _unverified_channel_edit_skips(ref, new_fid):
    """Report every recipe that was not replayed because the pairing is unconfirmed."""
    from ..project_source_match import UNVERIFIED_SOURCE_REASON

    from ...signal.channel_recipe import DeriveEntry, RecipeError, entry_from_dict

    skipped = []
    for item in getattr(ref, "channel_edits", None) or []:
        try:
            entry = entry_from_dict(item)
        except RecipeError:
            skipped.append((new_fid, "", "条目无法识别"))
            continue
        names = (entry.name,) if isinstance(entry, DeriveEntry) else entry.names
        for name in names:
            skipped.append((new_fid, name, UNVERIFIED_SOURCE_REASON))
    return skipped


DATA_FILE_GLOB = DEFAULT_SOURCE_ADAPTER_REGISTRY.file_dialog_glob
_MEDIA_ADAPTER = next(
    adapter for adapter in DEFAULT_SOURCE_ADAPTER_REGISTRY.adapters
    if adapter.key == "media"
)
AUDIO_VIDEO_GLOB = " ".join(
    f"*{extension}" for extension in sorted(_MEDIA_ADAPTER.extensions)
)
PROJECT_OR_DATA_FILTER = (
    f"所有支持的文件 ({DATA_FILE_GLOB} *.tlproj);;"
    f"项目 (*.tlproj);;数据文件 ({DATA_FILE_GLOB});;"
    f"音视频文件 ({AUDIO_VIDEO_GLOB})"
)
OPEN_FILES_FILTER = (
    f"所有支持的文件 ({DATA_FILE_GLOB});;"
    f"数据文件 ({DATA_FILE_GLOB});;"
    f"音视频文件 ({AUDIO_VIDEO_GLOB})"
)
AUDIO_VIDEO_FILE_FILTER = f"音视频文件 ({AUDIO_VIDEO_GLOB})"
MF4_MULTIRATE_SETTINGS_KEY = "import/mf4_multirate"


class ProjectIOMixin:
    """Domain mixin: data-file load/close and project (.tlproj) IO.

    ``QFileDialog`` is resolved via ``sys.modules`` at call time so the
    smoke-suite ``patch('mf4_analyzer.ui.main_window.QFileDialog.
    getOpenFileNames', ...)`` reaches these call sites (the patch targets
    a class attribute, but the runtime lookup keeps it robust against
    name-rebinding patches too).

    ``open_acquisition_cockpit`` intentionally stays in window.py because
    the cockpit test patches ``main_window.importlib`` at the package
    namespace, which the window module owns.
    """

    #: Set while a project restore is in flight. ChannelScopeMixin reads it to
    #: suppress auto-attach; ``_reset_empty_workspace_session`` also reads it
    #: so ``open_project``'s intermediate ``close_all`` does not collapse
    #: Views. Only this mixin writes it -- the default lives here as a class
    #: attribute so the guard has exactly one owning file (spec D-E2).
    _restoring_project = False
    _opening_project = False
    #: Contextual copy for the shared Save/Discard/Cancel prompt. ``leave``
    #: keeps the existing window-close / open-replace wording; ``close`` and
    #: ``new`` are product session-end intents and default to Cancel.
    _unsaved_prompt_intent = "leave"

    def _init_mf4_import_preference(self):
        from ..inspector_sections._helpers import _preset_settings

        enabled = _preset_settings().value(MF4_MULTIRATE_SETTINGS_KEY, False, type=bool)
        self.navigator.set_mf4_multirate_enabled(enabled)
        self.navigator.mf4_multirate_changed.connect(self._save_mf4_import_preference)

    def _save_mf4_import_preference(self, enabled):
        from ..inspector_sections._helpers import _preset_settings

        settings = _preset_settings()
        settings.setValue(MF4_MULTIRATE_SETTINGS_KEY, bool(enabled))
        settings.sync()

    def _note_user_project_mutation(self, token=None):
        """Publish one persistable user mutation. No-op while restoring."""
        holder = getattr(self, "_project_dirty", None)
        if holder is None:
            return False
        self._bind_project_dirty_chrome_listener()
        return holder.mark_user_mutation(token)

    def _on_pinned_cursor_intent_changed(self):
        self._note_user_project_mutation(token="pinned_cursor")
        ultraview = getattr(self, "_ultraview", None)
        request = getattr(ultraview, "request_pinned_cursor_capture", None)
        if callable(request):
            request()

    def _drop_pinned_cursor_identities(self, *, fids=(), channels=()):
        """Remove closed source/channel identities from View/Pane pin records."""
        controller = getattr(
            getattr(self, "chart_stack", None), "_pinned_cursors", None,
        )
        if controller is None:
            return
        filter_fn = controller.filter_collection_identities
        view_manager = getattr(self, "view_manager", None)
        for state in getattr(view_manager, "views", ()) or ():
            collection = getattr(state, "pinned_cursors", None)
            if collection is None:
                continue
            state.pinned_cursors = filter_fn(
                collection, fids=fids, channels=channels,
            )
        for manager in (getattr(self, "analysis_managers", None) or {}).values():
            for state in getattr(manager, "views", ()) or ():
                for pane in getattr(state, "panes", ()) or ():
                    collection = getattr(pane, "pinned_cursors", None)
                    if collection is None:
                        continue
                    pane.pinned_cursors = filter_fn(
                        collection, fids=fids, channels=channels,
                    )
        controller.drop_closed_identities(fids=fids, channels=channels)

    def _on_project_semantic_views_changed(self):
        self._note_user_project_mutation()

    def _on_project_filter_changed(self):
        sync = getattr(self, "_sync_focused_view_time_filter", None)
        if callable(sync):
            sync()
        self._note_user_project_mutation()

    def _on_markup_revision_changed(self):
        """Mark a persistent chart annotation without delaying its signal."""
        self._note_user_project_mutation(token="markup")

    def _project_session_is_dirty(self):
        holder = getattr(self, "_project_dirty", None)
        if holder is None:
            return False
        digest = None
        if holder.saved_digest is not None:
            try:
                digest = self._canonical_session_digest()
            except Exception:
                logger.exception("project dirty digest calculation failed")
                return True
            holder.reconcile_saved_digest(digest)
        return holder.session_needs_guard(digest)

    def _reconcile_project_dirty_with_canonical_session(self):
        """Reconcile explicit history navigation against the saved payload.

        This is called only after a successful Undo/Redo-style semantic
        transition.  It deliberately stays out of plot, paint, and preview
        capture paths.
        """
        holder = getattr(self, "_project_dirty", None)
        if holder is None or holder.saved_digest is None:
            return False
        self._bind_project_dirty_chrome_listener()
        try:
            digest = self._canonical_session_digest()
        except Exception:
            logger.exception("project dirty digest reconciliation failed")
            return False
        return holder.reconcile_saved_digest(digest)

    def _canonical_session_digest(self):
        """Canonical payload hash at a leave decision. Not for paint/replot."""
        snapshot = self._snapshot_focused_view_readonly()
        from .. import project_io as pio
        holder = getattr(self, "_project_dirty", None)
        path = getattr(self, "_project_path", None)
        if path is None and holder is not None:
            path = holder.path
        if path is None:
            return None
        doc = self._assemble_project_document(path)
        idx = getattr(self, "_focused_view_idx", None)
        if snapshot is not None and isinstance(idx, int) and (
            0 <= idx < len(doc.views)
        ):
            doc.views[idx] = snapshot.to_dict()
        return pio.canonical_project_digest(doc)

    def _snapshot_focused_view_readonly(self):
        """Copy the focused time View and capture live controls into the copy.

        Leave-guard review must see the on-screen camera and remarks, but
        Cancel must not persist them, emit ``views_changed``, or alter the
        ViewState instance owned by the manager.
        """
        from copy import deepcopy

        idx = getattr(self, "_focused_view_idx", None)
        views = getattr(getattr(self, "view_manager", None), "views", ())
        if not isinstance(idx, int) or not (0 <= idx < len(views)):
            return None
        snapshot = deepcopy(self.view_manager.get(idx))
        if self.chart_stack.current_mode() != "time":
            return snapshot
        if self._time_render_busy() or getattr(self, "_applying_view", False):
            return snapshot
        canvas = self._canvas_for_view_index(idx) or self.canvas_time
        self._view_bridge.capture_controls_into(snapshot, self, canvas)
        self._view_bridge.capture_canvas_ranges_into(snapshot, canvas)
        return snapshot

    def _project_session_display_name(self):
        """Short name for prompts and chrome. Path is identity; this is display."""
        path = getattr(self, "_project_path", None)
        if path is None:
            holder = getattr(self, "_project_dirty", None)
            path = getattr(holder, "path", None) if holder is not None else None
        if path:
            return Path(path).name
        return "未命名项目"

    def _unsaved_project_prompt_copy(self, intent="leave"):
        """Contextual labels for the shared leave prompt. Same action ids."""
        name = self._project_session_display_name()
        if intent == "close":
            return {
                "title": "关闭项目",
                "text": (
                    f"“{name}”有未保存的更改。"
                    "关闭后将结束当前会话（文件、View、分析与 Board）。"
                ),
                "save_label": "保存并关闭",
                "discard_label": "不保存并关闭",
                "default_action_id": "cancel",
            }
        return {
            "title": "未保存的项目",
            "text": "项目有未保存的更改。是否保存？",
            "save_label": "保存",
            "discard_label": "不保存",
            "default_action_id": "save",
        }

    def _unsaved_project_prompt_buttons(self):
        """Build the shared Save / Don't Save / Cancel box. Does not exec."""
        from ...ui_kit.message_dialog import build_unsaved_project_dialog

        copy_fn = getattr(self, "_unsaved_project_prompt_copy", None)
        if callable(copy_fn):
            copy = copy_fn(getattr(self, "_unsaved_prompt_intent", "leave"))
            dialog = build_unsaved_project_dialog(self, **copy)
        else:
            dialog = build_unsaved_project_dialog(self)
        return (
            dialog,
            dialog.button("save"),
            dialog.button("discard"),
            dialog.button("cancel"),
        )

    def _prompt_unsaved_project(self):
        """Return ``'save'``, ``'discard'``, or ``'cancel'``."""
        dialog, _save_btn, _discard_btn, _cancel_btn = (
            self._unsaved_project_prompt_buttons()
        )
        dialog.exec_()
        result = dialog.message_result
        if result is None or result.action_id not in {"save", "discard", "cancel"}:
            return "cancel"
        return result.action_id

    def confirm_leave_unsaved_project(self, *, intent="leave"):
        """Shared Save / Don't Save / Cancel guard. Does not destroy the window."""
        from .project_dirty import DirtyGuardResult

        holder = getattr(self, "_project_dirty", None)
        if holder is not None and holder.guard_open:
            return DirtyGuardResult.CANCELLED
        previous_intent = getattr(self, "_unsaved_prompt_intent", "leave")
        self._unsaved_prompt_intent = intent or "leave"
        if not self._project_session_is_dirty():
            self._unsaved_prompt_intent = previous_intent
            return DirtyGuardResult.PROCEED_DISCARDED
        if holder is not None:
            holder.guard_open = True
        try:
            choice = self._prompt_unsaved_project()
            if choice == "save":
                try:
                    ok = bool(self.save_project_via_dialog())
                except (OSError, TypeError, ValueError):
                    logger.exception("unsaved-project save failed")
                    ok = False
                if ok:
                    return DirtyGuardResult.PROCEED_SAVED
                return DirtyGuardResult.CANCELLED
            if choice == "discard":
                return DirtyGuardResult.PROCEED_DISCARDED
            return DirtyGuardResult.CANCELLED
        finally:
            self._unsaved_prompt_intent = previous_intent
            if holder is not None:
                holder.guard_open = False

    def open_files_or_project(self):
        """统一打开入口：文件对话框同时接受数据文件和 .tlproj。"""
        self._imports.prepare_open()
        import sys as _sys
        _pkg = _sys.modules.get('mf4_analyzer.ui.main_window')
        _QFileDialog = getattr(_pkg, 'QFileDialog', QFileDialog) if _pkg is not None else QFileDialog
        fps, _ = _QFileDialog.getOpenFileNames(
            self, "打开", "", PROJECT_OR_DATA_FILTER,
        )
        if not fps:
            return
        self._open_paths(fps)

    def _open_paths(self, paths):
        """共享分发：数据文件追加；单个 .tlproj 替换（先确认）；项目+文件先开项目再
        追加；≥2 个项目拒绝。由「打开」菜单和拖放共用，行为零分叉。"""
        from pathlib import Path
        projects = [p for p in paths if Path(p).suffix.lower() == ".tlproj"]
        data_files = [p for p in paths if Path(p).suffix.lower() != ".tlproj"]

        if len(projects) >= 2:
            QMessageBox.warning(self, "无法打开", "一次只能打开一个项目（.tlproj）。")
            return

        if projects:
            from .project_dirty import DirtyGuardResult
            result = self.confirm_leave_unsaved_project()
            if result is DirtyGuardResult.CANCELLED:
                return
            from functools import partial
            self.open_project(
                projects[0], on_restored=partial(self._open_data_paths, data_files),
            )
            return

        self._open_data_paths(data_files)

    # Heavy-load confirm: wall-clock is dominated by parse+decode on the GUI
    # thread. ASC alone is ~60 MB/s parse; with DBC/decode use a conservative
    # ~25 MB/s so 10×400 MB ≈ 3 minutes is called out before starting.
    _HEAVY_LOAD_TOTAL_BYTES = 300 * 1024 * 1024
    _HEAVY_LOAD_FILE_BYTES = 150 * 1024 * 1024
    _HEAVY_LOAD_MANY_FILES = 5
    _HEAVY_LOAD_MANY_TOTAL_BYTES = 100 * 1024 * 1024
    _HEAVY_LOAD_ESTIMATE_BYTES_PER_SEC = 25 * 1024 * 1024

    def _format_byte_size(self, nbytes: int) -> str:
        n = float(max(0, int(nbytes)))
        for unit, scale in (("GB", 1024 ** 3), ("MB", 1024 ** 2), ("KB", 1024)):
            if n >= scale or unit == "KB":
                value = n / scale
                if value >= 10:
                    return f"{value:.0f} {unit}"
                return f"{value:.1f} {unit}"
        return f"{int(n)} B"

    def _estimate_heavy_load_seconds(self, total_bytes: int) -> int:
        return max(
            1,
            int(round(total_bytes / float(self._HEAVY_LOAD_ESTIMATE_BYTES_PER_SEC))),
        )

    def _should_confirm_heavy_load(self, weights) -> bool:
        weights = [max(1, int(w)) for w in (weights or ())]
        if not weights:
            return False
        total = sum(weights)
        if total >= self._HEAVY_LOAD_TOTAL_BYTES:
            return True
        if any(w >= self._HEAVY_LOAD_FILE_BYTES for w in weights):
            return True
        if (
            len(weights) >= self._HEAVY_LOAD_MANY_FILES
            and total >= self._HEAVY_LOAD_MANY_TOTAL_BYTES
        ):
            return True
        return False

    def _confirm_heavy_load(self, data_files, weights) -> bool:
        """Ask before a likely multi-minute, UI-blocking import batch."""
        total = sum(max(1, int(w)) for w in weights)
        est_sec = self._estimate_heavy_load_seconds(total)
        if est_sec < 60:
            est_text = f"约 {est_sec} 秒"
        elif est_sec < 3600:
            est_text = f"约 {max(1, int(round(est_sec / 60)))} 分钟"
        else:
            est_text = f"约 {est_sec / 3600:.1f} 小时"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("加载可能较久")
        box.setText(
            f"即将加载 {len(data_files)} 个文件（共 {self._format_byte_size(total)}）。"
        )
        box.setInformativeText(
            f"按体积粗估可能需要 {est_text} 或更久，期间界面可能暂时无响应"
            "（进度条会尽量更新）。是否继续？"
        )
        cont = box.addButton("继续加载", QMessageBox.AcceptRole)
        box.addButton("取消", QMessageBox.RejectRole)
        fit_message_box_buttons_to_text(box)
        box.setDefaultButton(cont)
        box.exec_()
        return box.clickedButton() is cont

    def _open_data_paths(self, data_files):
        """Load one user-selected batch with a weighted, truthful status bar.

        A file's byte size is the only universally available work estimate
        across CSV/MDF/BLF/etc.  BLF/ASC refine their own fraction from reader
        progress (byte ``tell`` or a frame-based fallback); formats whose
        libraries expose no safe incremental callback show an indeterminate
        busy bar for that file, then jump when it completes.
        """
        data_files = list(data_files or ())
        if not data_files:
            return

        unique_files = []
        seen_paths = set()
        duplicate_count = 0
        for path in data_files:
            identity = os.path.normcase(
                os.path.realpath(os.path.abspath(os.fspath(path)))
            )
            if identity in seen_paths:
                duplicate_count += 1
                continue
            seen_paths.add(identity)
            unique_files.append(path)
        data_files = unique_files
        if duplicate_count:
            self.toast(f"已跳过 {duplicate_count} 个重复文件", "info")

        weights = []
        for path in data_files:
            try:
                weights.append(max(1, int(Path(path).stat().st_size)))
            except (OSError, TypeError, ValueError):
                weights.append(1)
        if self._should_confirm_heavy_load(weights):
            if not self._confirm_heavy_load(data_files, weights):
                self.statusBar.showMessage("已取消加载")
                self.toast("已取消加载", "info")
                return
        self._start_import_paths(data_files, allow_head_hdf_attempt=True,
                                 allow_import_attempt=True)

    def _init_import_progress(self):
        self._import_progress_token = None
        self._status_import_cancel = None

    def _apply_import_snapshot(self, snapshot, token):
        """Status bar reads the snapshot. It does not choose busy versus percent."""
        if self._active_compute_progress_token is not token:
            return
        self._update_compute_progress(
            snapshot.bar_current,
            snapshot.bar_total,
            label=snapshot.status_label,
            token=token,
            flush_events=False,
        )
        progress = getattr(self, "_compute_progress", None)
        if progress is None:
            return
        if self._import_progress_token is token:
            if snapshot.terminal:
                progress.clear_cancel_action()
            else:
                progress.show_cancel_action(
                    snapshot.action_label, enabled=bool(snapshot.cancel_enabled),
                )
        # Changing the button width can reapply the label text and its tooltip.
        if snapshot.full_path and not snapshot.terminal:
            progress.label.setToolTip(snapshot.full_path)

    def _arm_status_import_cancel(self, coordinator, request):
        """One status-bar connection for this request id. The next request replaces it."""
        from functools import partial

        self._disarm_status_import_cancel()
        slot = partial(coordinator.cancel_progress, request.request_id)
        self._compute_progress.cancel_requested.connect(slot)
        self._status_import_cancel = (request.request_id, slot)

    def _disarm_status_import_cancel(self):
        binding = getattr(self, "_status_import_cancel", None)
        self._status_import_cancel = None
        progress = getattr(self, "_compute_progress", None)
        if progress is None:
            return
        try:
            from PyQt5 import sip
            if sip.isdeleted(self) or sip.isdeleted(progress):
                return
        except (RuntimeError, TypeError):
            return
        if binding is not None:
            try:
                progress.cancel_requested.disconnect(binding[1])
            except (TypeError, RuntimeError):
                pass
        progress.clear_cancel_action()

    def _release_import_progress(self, token):
        """Return the status-bar slot to ordinary compute after this import."""
        if self._import_progress_token is not token:
            return
        self._import_progress_token = None
        self._disarm_status_import_cancel()
        try:
            from PyQt5 import sip
            if sip.isdeleted(self):
                return
        except (RuntimeError, TypeError):
            return
        self._finish_compute_progress(token=token)

    def _bind_import_progress(
        self, coordinator, request, *, parent, title, file_count,
        path="", phase="读取数据", token=None, windowed=True,
    ):
        from functools import partial
        from ...ui_kit.import_progress_dialog import ImportProgressDialog

        dialog = None
        if windowed:
            dialog = ImportProgressDialog(parent, title=title)
            dialog.cancel_requested.connect(coordinator.on_progress_cancel)
        elif token is not None:
            self._arm_status_import_cancel(coordinator, request)
        sink = None
        finish = None
        if token is not None:
            sink = partial(self._apply_import_snapshot, token=token)
            if windowed:
                finish = partial(self._finish_compute_progress, token=token)
            else:
                finish = partial(self._release_import_progress, token)
        coordinator.open_progress(
            request,
            dialog,
            status_sink=sink,
            finish_status=finish,
            title=title,
            file_count=file_count,
            path=path,
            phase=phase,
        )
        return dialog

    def request_explicit_native_import(self, path, *, limits=None):
        """Open one MF4 through the native broker only when the caller asks.

        New-open MF4 can also opt in through the navigator preference.
        Restoring a saved native sampling policy uses the same explicit broker
        inside project restore. The default method table does not change.
        """
        return self._start_import_paths(
            [os.fspath(path)], limits=limits, explicit_native=True,
        )

    def _start_import_paths(self, paths, *, load_kwargs=None, notify=True,
                            progress_callback=None, limits=None,
                            explicit_native=False, allow_head_hdf_attempt=False,
                            allow_import_attempt=False):
        """Explicit asynchronous entry; returns a request ID, never loaded data."""
        paths = list(paths)
        coordinator = self._imports
        target = coordinator.capture_target()
        # Freeze new-open intent for the entire request, including queued files
        # and retries. Project restore uses its saved per-source policy instead.
        mf4_multirate = self.navigator.mf4_multirate_enabled()

        def workflow(request):
            token = object()
            self._import_progress_token = token
            self._begin_compute_progress("加载文件", total=0, token=token, process_events=False)
            loaded_count = 0
            diagnostic_count = 0
            notice_fids = []
            self._wwt_import.begin_open_batch()
            try:
                first = str(paths[0]) if paths else ""
                self._bind_import_progress(
                    coordinator, request,
                    parent=self,
                    title="导入文件",
                    file_count=len(paths),
                    path=first,
                    phase="读取数据",
                    token=token,
                    windowed=False,
                )
                can_paths = [Path(path) for path in paths if self._is_can_log_path(path)]
                shared_dbc = None
                if len(can_paths) >= 2:
                    action = self._ask_blf_batch_dbc_action(can_paths)
                    if action == "batch":
                        shared_dbc = self._prompt_blf_dbc(can_paths[0])
                        if not shared_dbc:
                            return
                    elif action != "individual":
                        return
                for index, fp in enumerate(paths):
                    if not coordinator.is_valid(request):
                        return
                    coordinator.note_file(
                        request,
                        index=index + 1,
                        total=len(paths),
                        path=str(fp),
                        phase="读取数据",
                    )
                    try:
                        options = dict(load_kwargs or {})
                        if shared_dbc is not None and self._is_can_log_path(fp):
                            # The scan child probes the shared set too; a DBC
                            # chosen after a mismatch gets its own probe call.
                            summary, scan_probes = yield from self._scan_can_log_steps(
                                fp, [list(shared_dbc)], bind_attempt=request.allow_import_attempt)
                            probe = scan_probes.get(dbc_candidate_identity(shared_dbc))
                            while coordinator.is_valid(request):
                                if probe is None:
                                    probe = yield from self._probe_dbc_steps(
                                        fp, summary, shared_dbc, None)
                                failure = probe if is_dbc_probe_failure(probe) else None
                                if failure is None and probe.is_match:
                                    facts = candidate_match_facts({"probe": probe})
                                    action = "open"
                                    if not facts.auto_eligible:
                                        details = " · ".join(filter(None, (
                                            match_facts_label(facts), match_facts_detail(facts),
                                        )))
                                        action = self._ask_blf_batch_mismatch_action(
                                            Path(fp), shared_dbc, len(paths) - index - 1,
                                            detail=details, code="dbc_partial",
                                        )
                                else:
                                    action = self._ask_blf_batch_mismatch_action(
                                        Path(fp), shared_dbc, len(paths) - index - 1,
                                        detail=(failure or {}).get("dbc_input_error", ""),
                                        code=(failure or {}).get("code", ""),
                                    )
                                if action == "open":
                                    options.update(can_summary=summary, blf_dbc_paths=shared_dbc,
                                                   blf_dbc_validated=True, can_probe=probe)
                                    break
                                if action == "skip":
                                    break
                                if action != "choose":
                                    return
                                shared_dbc = self._prompt_blf_dbc(Path(fp))
                                if not shared_dbc:
                                    return
                                probe = None
                            if not options.get("blf_dbc_validated"):
                                continue
                        fids = yield from self._import_one_steps(
                            request, fp, notify=notify and len(paths) == 1,
                            explicit_native=(
                                bool(request.explicit_native)
                                or (mf4_multirate and Path(fp).suffix.lower() == ".mf4")
                            ), **options,
                        )
                    except Exception as exc:
                        coordinator.record_failure(request, exc)
                        if getattr(exc, "code", "") == "cancelled":
                            request.cancel_event.set()
                            self.statusBar.showMessage("已取消导入")
                            return
                        if not getattr(exc, "resource_dialog_presented", False):
                            coordinator.note_user_wait(request, "等待处理导入错误")
                            try:
                                self._show_async_import_error(exc)
                            finally:
                                if coordinator.is_valid(request):
                                    coordinator.resume_after_user_wait(request)
                        continue
                    if fids:
                        request.loaded_files += 1
                        loaded_count += 1
                        if self._file_card_notice(list(fids)).tone != "none":
                            diagnostic_count += 1
                            notice_fids.append(fids[0])
                        self._recent_files.record_file(str(fp))
                    else:
                        request.skipped_files += 1
                if notify and len(paths) > 1 and loaded_count:
                    if request.failed_files:
                        self.toast(f"已加载 {loaded_count} 个文件，{request.failed_files} 个文件导入失败", "warning")
                    elif diagnostic_count:
                        self.toast(f"已打开 {loaded_count} 个文件，{diagnostic_count} 个文件有导入提示；可在文件卡片查看详情", "warning")
                    elif (request.target is not None
                          and request.target[0] in self.analysis_managers
                          and request.attached_fids
                          and coordinator.target_state(request.target) is not None):
                        self._toast_analysis_files_attached(
                            request.target[0], coordinator.target_state(request.target)[1],
                            request.attached_fids,
                        )
                    else:
                        self.toast(f"已加载 {loaded_count} 个文件", "success")
                    if notice_fids:
                        # No notice card for a batch (2026-12-12 decision):
                        # the summary toast plus a badge flash per card.
                        self._flash_import_badges(notice_fids)
            finally:
                from PyQt5 import sip
                if not sip.isdeleted(self):
                    self._wwt_import.end_open_batch()
                    # The coordinator publishes one terminal snapshot, then
                    # dismisses with signals blocked. Closing here would run
                    # before that snapshot and could cancel the next request.
                    if not coordinator.progress_owned(request):
                        self._release_import_progress(token)

        return coordinator.submit(
            workflow, target=target, progress_callback=progress_callback,
            limits=limits, explicit_native=explicit_native,
            allow_head_hdf_attempt=allow_head_hdf_attempt,
            allow_import_attempt=allow_import_attempt,
        )

    def _show_async_import_error(self, exc):
        if getattr(exc, "resource_dialog_presented", False):
            return "close"
        if getattr(exc, "code", "") == "resource_limit":
            from ...io.import_limits import ImportResourceError

            request = self._imports._active
            if request is None:
                return "close"
            # A refusal raised in this process (the CAN decode pre-check) has
            # no child call to recheck, so it offers no recheck action.
            action = self._imports._present_resource_dialog(
                request, exc, close_only=isinstance(exc, ImportResourceError))
            try:
                exc.resource_dialog_presented = True
            except (AttributeError, TypeError):
                pass
            return action
        if isinstance(exc, ImportError) or self._offer_extension_manager_for(exc):
            self._show_load_import_error(exc)
            return "close"
        code = getattr(exc, "code", "")
        if code == "cancelled":
            self.statusBar.showMessage("已取消导入")
            return
        labels = {"native_crash": "解析组件异常退出", "timeout": "导入超时",
                  "resource_limit": "导入超出资源预算", "dependency_error": "导入组件不可用",
                  "dbc_input_error": "DBC 无法读取", "dbc_conflict": "DBC 定义有歧义",
                  "dbc_changed": "DBC 已变化"}
        detail = str(exc)
        if code == "timeout":
            detail += "\n可重新选择该文件重试。"
        QMessageBox.critical(self, labels.get(code, "错误"), detail)
        return "close"

    def save_project_via_dialog(self):
        """「保存」handler: overwrite the current .tlproj if one is open,
        otherwise fall back to Save-As."""
        if self._project_path is not None:
            return self._save_project_from_ui(self._project_path)
        return bool(self.save_project_as_via_dialog())

    def save_project_as_via_dialog(self):
        """「另存为」handler: always prompt for a new .tlproj path."""
        from pathlib import Path
        from PyQt5.QtWidgets import QFileDialog
        start = str(self._project_path) if self._project_path is not None else ""
        fp, _ = QFileDialog.getSaveFileName(self, "另存为项目", start, "TraceLab 项目 (*.tlproj)")
        if not fp:
            return False
        if not fp.lower().endswith(".tlproj"):
            fp = fp + ".tlproj"
        return self._save_project_from_ui(Path(fp))

    def _save_project_from_ui(self, path):
        path = self._project_save_target_after_format_check(Path(path))
        if path is None:
            return False
        try:
            return bool(self.save_project(path))
        except OSError:
            logger.warning("Unable to save project %s", path, exc_info=True)
            QMessageBox.warning(self, "工程未保存", f"无法写入 {Path(path).name}。请另存到可写且空间充足的位置。")
            return False
        except (ValueError, TypeError):
            logger.exception("Unable to serialize project %s", path)
            QMessageBox.warning(self, "工程未保存", "无法保存当前工程数据。请保留窗口并查看诊断日志。")
            return False

    def _project_save_target_after_format_check(self, path):
        """Where a user save may write, after the format-9 notice (spec S9).

        A pane with several FRF outputs is written as project format 9, which
        older TraceLab versions refuse to open.  The first time that format
        would land on ``path`` (a new file, or one an older version can still
        open) the user chooses: write the new format, save a copy and keep
        the old file, or cancel.  ``None`` means nothing is written and the
        dirty state stays as it is.  Programmatic ``save_project`` callers
        never see this question.
        """
        from .. import project_io as pio
        from ..analysis_view_state import analysis_payload_has_multi_output

        if not analysis_payload_has_multi_output(self._analysis_views_payload()):
            return path
        existing = pio.read_project_schema_version(path)
        if existing is not None and existing >= pio.FRF_MULTI_OUTPUT_SCHEMA_VERSION:
            return path
        choice = self._confirm_multi_output_project_save(path, existing)
        if choice == "save":
            return path
        if choice == "copy":
            copy = self._choose_project_copy_path(path)
            return None if copy is None else Path(copy)
        return None

    def _confirm_multi_output_project_save(self, path, existing_schema):
        """Ask before the first format-9 write: ``"save" | "copy" | "cancel"``.

        Tests monkeypatch this seam.  Default button is Cancel.
        """
        box = QMessageBox(self)
        box.setWindowTitle("工程格式将升级")
        box.setIcon(QMessageBox.Warning)
        box.setText(
            "当前工程含有多个输出叠加的频响窗格，将以新工程格式（9）保存。"
            "旧版本 TraceLab 无法打开该格式的工程。"
        )
        if existing_schema is not None:
            box.setInformativeText(
                f"“{Path(path).name}”目前是旧版本也能打开的格式。"
                "如需保留给旧版本使用，请选择“另存副本”，原文件不会被改动。"
            )
            save_btn = box.addButton("覆盖为新格式", QMessageBox.AcceptRole)
            copy_btn = box.addButton("另存副本…", QMessageBox.ActionRole)
        else:
            box.setInformativeText("单输出频响的工程仍按原格式保存。")
            save_btn = box.addButton("按新格式保存", QMessageBox.AcceptRole)
            copy_btn = None
        cancel = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        fit_message_box_buttons_to_text(box)
        box.exec_()
        clicked = box.clickedButton()
        if clicked is save_btn:
            return "save"
        if copy_btn is not None and clicked is copy_btn:
            return "copy"
        return "cancel"

    def _choose_project_copy_path(self, current):
        """Pick the copy's path (test seam); ``None`` when the user cancels."""
        stem = Path(current)
        suggestion = str(stem.with_name(f"{stem.stem}-多输出{stem.suffix or '.tlproj'}"))
        fp, _ = QFileDialog.getSaveFileName(
            self, "另存副本（新格式）", suggestion, "TraceLab 项目 (*.tlproj)",
        )
        if not fp:
            return None
        if not fp.lower().endswith(".tlproj"):
            fp = fp + ".tlproj"
        if Path(fp).resolve() == Path(current).resolve():
            # Choosing the same file is not a copy; the old file would be lost.
            QMessageBox.information(
                self, "未另存副本", "副本需要与原工程不同的文件名，原工程未被改动。",
            )
            return None
        return Path(fp)

    def _confirm_degraded_project_save(self, health):
        """Confirm overwrite/save-as after a degraded project restore.

        Default button is Cancel. Stage 1 does not persist unresolved refs;
        saving freezes the current missing state. Tests monkeypatch this seam.
        """
        from ..project_source_match import UNVERIFIED_SOURCE_REASON

        n_missing = len(getattr(health, "missing_paths", ()) or ())
        n_sources = len(getattr(health, "missing_sources", ()) or ())
        n_unverified = len(getattr(health, "unverified_sources", ()) or ())
        n_analysis = len(getattr(health, "dropped_analysis_refs", ()) or ())
        n_time = len(getattr(health, "dropped_time_refs", ()) or ())
        summary = []
        if n_missing:
            summary.append(f"缺失文件：{n_missing}")
        if n_sources:
            summary.append(f"文件中已不存在的来源：{n_sources}")
        if n_unverified:
            summary.append(f"对应关系无法确认的来源：{n_unverified}")
        if n_analysis:
            summary.append(f"跳过的分析 View/Pane 来源：{n_analysis}")
        if n_time:
            summary.append(f"跳过的时域通道引用：{n_time}")
        n_edits = sum(
            1 for item in (getattr(health, "skipped_channel_edits", ()) or ())
            if _skipped_edit_reason(item) != UNVERIFIED_SOURCE_REASON
        )
        if n_edits:
            summary.append(f"未能重建的派生通道：{n_edits}")
        box = QMessageBox(self)
        box.setWindowTitle("项目恢复不完整")
        box.setIcon(QMessageBox.Warning)
        if n_unverified and not n_missing and not n_sources:
            box.setText(
                "部分来源无法确认与文件中分组的对应关系，"
                "派生通道和保存的采样率没有套用。"
                "继续保存会按当前的对应关系写入来源身份。"
            )
        else:
            box.setText(
                "本次打开项目时有文件或分析来源缺失。"
                "Stage 1 不会保存未解析的引用；继续保存会固化当前缺失状态。"
            )
        if summary:
            box.setInformativeText("\n".join(summary))
        save_btn = box.addButton("仍要保存", QMessageBox.AcceptRole)
        cancel = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        fit_message_box_buttons_to_text(box)
        box.exec_()
        return box.clickedButton() is save_btn

    def _write_project_document(self, doc, path):
        """Write seam for ``save_project`` (tests monkeypatch this)."""
        from .. import project_io as pio
        pio.save_project_to_json(doc, path)

    def load_files(self):
        self._imports.prepare_open()
        import sys as _sys
        _pkg = _sys.modules.get('mf4_analyzer.ui.main_window')
        _QFileDialog = getattr(_pkg, 'QFileDialog', QFileDialog) if _pkg is not None else QFileDialog
        fps, _ = _QFileDialog.getOpenFileNames(
            self, "选择文件", "", OPEN_FILES_FILTER)
        self._open_data_paths(fps)

    def load_file(self, path) -> None:
        """Public Analyzer handoff for single-file loads.

        Stage 5 of the Acquisition Cockpit plan
        (``docs/analyzer/acquisition/plans/2026-05-15-acquisition-cockpit-ui-implementation.md``)
        wires Cockpit's review modal to this method. Spec §Architecture
        Contract / Analyzer Handoff pins the contract:

        - Public method, accepts ``str | Path``.
        - Cockpit MUST NOT call the private import helpers directly.

        The path goes through the ordinary open route (``_open_data_paths``
        → ``_start_import_paths``; spec 2026-11-25 ordinary file open), the
        same as file-picker and drag-drop imports: duplicate/heavy-load
        checks, the shared post-load attachment step, and the bottom
        status-bar progress.
        """
        self._open_data_paths([str(path)])

    def _prepare_file_data(self, fp, data, chs, units, *,
                            fs=None,
                            source_metadata=None, channel_metadata=None,
                            label_suffix="", file_index=None,
                            sample_origin=None):
        kwargs = dict(
            source_metadata=source_metadata,
            channel_metadata=channel_metadata,
            label_suffix=label_suffix,
        )
        if sample_origin is not None:
            kwargs["sample_origin"] = sample_origin
        # Pre-check the constructor signature instead of sniffing TypeError
        # text for "fs" (CPython 3.10+ wording drifted; any unrelated TypeError
        # mentioning "fs" used to be swallowed). Same structured-dispatch
        # idea as NO_CAN_FRAMES_MESSAGE.
        file_data_accepts_fs = "fs" in inspect.signature(FileData).parameters
        if fs is not None and file_data_accepts_fs:
            kwargs["fs"] = fs
        fd = FileData(fp, data, chs, units, len(self.files) if file_index is None else file_index, **kwargs)
        if fs is not None and not file_data_accepts_fs:
            try:
                fd.rebuild_time_axis(float(fs))
            except Exception:
                fd.fs = float(fs)
        return fd

    def _register_file_data(self, fp, data, chs, units, **kwargs):
        """Single-source compatibility API using the same atomic commit path."""
        fd = self._prepare_file_data(fp, data, chs, units, **kwargs)
        self._commit_prepared_files([fd])
        return fd

    def _commit_prepared_files(self, prepared, *, reserved_fids=None, mark_dirty=True):
        """Publish only this request's IDs; rollback never restores an old snapshot."""
        from PyQt5.QtCore import QSignalBlocker
        fids = []
        old_active = self._active
        old_minimum = self.inspector.top.spin_start.minimum()
        old_limit = self.inspector.top.spin_end.maximum()
        # add_file normally activates each row. Suppress those partial-source
        # projections until every logical group and navigator row exists.
        with QSignalBlocker(self.navigator), QSignalBlocker(self.navigator.channel_list):
            try:
                for index, fd in enumerate(prepared):
                    if reserved_fids is None:
                        fid = f"f{self._fc}"
                        self._fc += 1
                    else:
                        fid = reserved_fids[index]
                    fd.file_index = len(self.files)
                    fids.append(fid)
                    self.files[fid] = fd
                    self.navigator_order.register_file(fid, fd.get_signal_channels())
                    self.navigator.add_file(fid, fd)
                for fid, fd in zip(fids, prepared):
                    self._present_registered_file(fid, fd)
                if fids:
                    if getattr(prepared[-1], "is_native", False):
                        # Legacy activation reads one shared fs/time_array.
                        # Native registration keeps the file active without that.
                        self._active = fids[-1]
                        self._update_info()
                    else:
                        self._on_file_activated(fids[-1])
            except Exception:
                for fid in reversed(fids):
                    self.files.pop(fid, None)
                    self.navigator_order.remove_fid(fid)
                    self.navigator.remove_file(fid, emit=False)
                    self._invalidate_all_analysis_caches_for_fid(fid)
                if old_active in self.files:
                    self.navigator.set_active(old_active)
                self._active = old_active
                self.inspector.top.set_range_limits(old_minimum, old_limit)
                self._refresh_channel_dependent_controls()
                self._update_info()
                raise
        if fids and mark_dirty:
            self._note_user_project_mutation()
        return fids

    def _present_registered_file(self, fid, fd):
        self.canvas_time.invalidate_envelope_cache("file loaded")
        self.canvas_time.invalidate_monotonicity_cache()
        # Unified entry point: also clears analysis_caches for this fid in
        # case the same fid integer was previously used by a now-closed file
        # (问题① fix).
        self._invalidate_all_analysis_caches_for_fid(fid)
        self._refresh_channel_dependent_controls()
        is_audio_source = getattr(fd, "is_audio_source", None)
        try:
            is_audio = bool(is_audio_source()) if callable(is_audio_source) else False
        except Exception:
            is_audio = False
        if is_audio:
            signal_channels = (
                fd.get_signal_channels()
                if hasattr(fd, "get_signal_channels")
                else fd.channels
            )
            if signal_channels:
                apply_audio_default = getattr(
                    self, "_apply_audio_weighting_default", None
                )
                if callable(apply_audio_default):
                    apply_audio_default((fid, signal_channels[0]))
        source_lo = 0.0
        if getattr(fd, "is_native", False) or getattr(fd, "logical_channels", None):
            from ..time_xaxis import acquisition_span

            span = acquisition_span(fd)
            source_lo, source_hi = (0.0, None) if span is None else span
        elif fd.time_array is not None and len(fd.time_array):
            source_hi = fd.time_array[-1]
        else:
            source_hi = None
        if source_hi is not None:
            current_lo = self.inspector.top.spin_start.minimum()
            current_hi = self.inspector.top.spin_end.maximum()
            self.inspector.top.set_range_limits(min(current_lo, source_lo), max(current_hi, source_hi))
            # Expanding limits is required so a longer source can display.
            # Do not write spin values: that leaked the first file's last
            # timestamp into analysis compute boxes (R1). Time-domain still
            # syncs from the visible xlim after plot.
        refresh_chip = getattr(self, "_refresh_time_axis_provenance_chips", None)
        if callable(refresh_chip):
            refresh_chip()

    def _file_card_notice(self, fids):
        """What the file card holding ``fids`` says about its import.

        Prefers the card's own notice so the popup, the badge and the
        details dialog always agree; falls back to the sources' metadata
        when no card exists (headless hosts).
        """
        navigator = getattr(self, "navigator", None)
        row = None if navigator is None or not fids else navigator.file_row_for(fids[0])
        if row is not None and row.import_notice() is not None:
            return row.import_notice()
        files = getattr(self, "files", {})
        return summarize_import_notice(
            files[fid].source_metadata for fid in fids if fid in files)

    def _show_import_notice(self, fids, notice):
        """One notice card per single-file import (import-feedback plan T4).

        Replaces the old run of warning toasts, which replaced each other in
        the same frame so only the last one was ever readable. While the
        channel-editor drawer is modal the card would sit under it: the
        drawer gets a one-line toast instead (it cannot carry buttons) and
        the badge keeps the details.
        """
        if not notice.groups or getattr(self, "_restoring_project", False):
            return
        host = getattr(self, "_channel_editor_toast_host", None)
        if callable(host) and host() is not None:
            self.toast(notice.status_line, "warning")
            return
        row = self.navigator.file_row_for(fids[0]) if fids else None
        if row is None:
            self.toast(notice.status_line, "warning")
            return
        self._import_notice.show_notice(
            notice, row.import_badge(),
            on_details=row.show_import_details, on_folded=row.flash_import_badge,
        )

    def _flash_import_badges(self, fids):
        """End of a multi-file open: point at every card with a notice."""
        notice_card = getattr(self, "_import_notice", None)
        if notice_card is not None and notice_card.motion_reduced():
            return 0
        return self.navigator.flash_import_badges(fids)

    def _consume_wwt_import_outcome(self, outcome, *, source_metadatas=(), document=None):
        """Surface degraded-data diagnostics from a WWT View import."""
        if outcome is None or getattr(self, "_restoring_project", False):
            return
        summary = getattr(outcome, "summary", "") or ""
        structured = aggregate_import_diagnostics(source_metadatas)
        if structured is not None:
            from ...io.wwt_document import format_wwt_import_summary, is_skipped_record_issue

            covered = {
                (issue["code"], issue.get("wwt_detail", ""))
                for issue in structured["issues"]
            }
            # A record the structured diagnostics already report as skipped
            # is on the notice card; repeating it here under another code
            # (``unknown_record`` vs ``skipped_channel``) double-reports it.
            skipped = [issue for issue in structured["issues"]
                       if issue.get("action") == "skipped"]
            records = {issue["record_index"] for issue in skipped
                       if issue.get("record_index") is not None}
            names = {str(issue["channel"]) for issue in skipped if issue.get("channel")}
            remaining = [
                issue for issue in outcome.issues
                if (issue.code, issue.detail) not in covered
                and not is_skipped_record_issue(issue, records=records, names=names)
            ]
            summary = format_wwt_import_summary(
                remaining, document=document, accepted=outcome.accepted,
            )
        if summary:
            self.toast(summary, "warning")

    def _is_can_log_path(self, path) -> bool:
        """True for Vector BLF or evidence-matched CANoe ASC CAN logs."""
        suffix = Path(path).suffix.lower()
        if suffix == ".blf":
            return True
        if suffix != ".asc":
            return False
        try:
            from ...io.asc_can_format import sniff_canoe_asc
            return bool(sniff_canoe_asc(path))
        except Exception:
            return False

    def _load_one(self, fp, *, progress_callback=None, notify=True, **kwargs):
        """Schedule one source; completion, attachment and errors are asynchronous."""
        return self._start_import_paths(
            [fp], load_kwargs=kwargs, notify=notify,
            progress_callback=progress_callback,
        )

    def _prepare_import_result(self, fp, result, *, method, sampling_rate=None,
                               can_metadata=None):
        """Pure FileData construction in the supervisor, before GUI publication.

        Explicit file_index avoids reading mutable window state off-thread;
        the GUI assigns the current palette index when it publishes each row.
        """
        document = None
        if method == "load_mf4_native":
            if not getattr(result, "is_native", False):
                raise TypeError("load_mf4_native 必须返回带原生存储的 FileData")
            return [result], None
        if method == "load_wwt_document":
            document, groups = result.document, list(result.groups)
        elif method in {"load_hdf", "load_mat", "load_zfd"}:
            groups = list(result)
        elif method in {"load_audio_video", "load_ascii", "load_tdms"}:
            data, chs, units, fs, smeta = result
            groups = [dict(data=data, channels=chs, units=units, fs=fs, source_metadata=smeta)]
        else:
            data, chs, units = result
            attrs = getattr(data, "attrs", None)
            metadata = (can_metadata if can_metadata is not None else
                        dict((attrs or {}).get("source_metadata") or {}))
            if method == "load_can_log":
                observed = getattr(data, "dbc_binding", None)
                if observed is not None:
                    metadata.update(
                        dbc_binding=observed.to_payload(), dbc_paths=list(observed.paths),
                        dbc_excluded_keys=list(observed.excluded_keys),
                    )
            # v2 MF4 sample origin belongs to FileData, not to the frame's
            # attrs, which pandas propagates on every column read.
            origin = attrs.pop("sample_origin", None) if isinstance(attrs, dict) else None
            groups = [dict(data=data, channels=chs, units=units,
                           source_metadata=metadata, sample_origin=origin)]
            if method == "load_mf4" and "mf4_source_labels" in metadata:
                # The reader also retains diagnostics for skipped signals.
                # Only published rows participate in physical disambiguation.
                groups[0]["channel_metadata"] = {
                    name: metadata["channel_metadata"][name]
                    for name in metadata["mf4_source_labels"]["channels"]
                }
        ext = Path(fp).suffix.lower()
        if ext in {".hdf", ".wwt", ".zfd", ".mat"}:
            self._stamp_split_source_identities(ext[1:], groups)
        prepared = [self._prepare_file_data(
            fp, group["data"], group["channels"], group["units"],
            fs=group.get("fs"), source_metadata=group.get("source_metadata"),
            channel_metadata=group.get("channel_metadata"),
            label_suffix=group.get("label_suffix", ""), file_index=index,
            sample_origin=group.get("sample_origin"),
        ) for index, group in enumerate(groups)]
        if sampling_rate is not None:
            for fd in prepared:
                if fd.source_metadata.get("time_axis_origin") == "explicit_sampling_rate":
                    fd.rebuild_time_axis(float(sampling_rate))
        return prepared, document

    def _import_one_steps(self, request, fp, *, notify=True, sampling_rate=None,
                          blf_dbc_paths=None, can_summary=None,
                          blf_dbc_validated=False, can_probe=None, explicit_native=False,
                          force_dbc_choice=False, replace_fids=(), current_dbc_paths=None,
                          blf_dbc_excluded_keys=(), project_dbc_members=None,
                          project_can_raw=False):
        from functools import partial
        from .import_coordinator import ImportCall
        from ..view_state import is_reusable_blank_view

        p = Path(fp)
        ext = p.suffix.lower()
        self.statusBar.showMessage(f"加载: {fp}")
        can_log = self._is_can_log_path(p)
        kwargs = {}
        if ext in {".csv", ".xls", ".xlsx"} and sampling_rate is not None:
            kwargs["sampling_rate"] = sampling_rate
        methods = {".mf4": "load_mf4", ".mdf": "load_mf4",
                   ".xls": "load_excel", ".xlsx": "load_excel",
                   ".tdms": "load_tdms", ".hdf": "load_hdf",
                   ".asc": "load_ascii", ".wwt": "load_wwt_document",
                   ".zfd": "load_zfd", ".mat": "load_mat"}
        method = "load_audio_video" if ext in AUDIO_VIDEO_EXTS else methods.get(ext, "load_csv")
        can_metadata = None
        blf_limits = None
        preflight_error = memory_estimate = validate_attempt = None
        can_source_kind = "blf" if ext == ".blf" else "canoe_asc"
        if can_log and project_can_raw:
            method = "load_can_log"
            can_metadata = {"source_kind": can_source_kind, "can_decode_mode": "raw"}
        elif can_log:
            # Two-stage open (spec 2026-12-10 D2): the child scans once and
            # returns a small summary; DBC probes run on it, and the decode
            # rereads the file in its own child. Frames never cross processes.
            # The automatic candidate probes ride along with the scan
            # (follow-up plan T4 (a)), so an auto-matched open is two children.
            summary = can_summary
            scan_probes = {}
            if project_dbc_members:
                project_dbc_members = yield from self._resolve_project_dbc_alternatives(
                    p, project_dbc_members,
                )
                blf_dbc_paths = [str(member.preferred_path) for member in project_dbc_members]
            discovery = None
            if not (blf_dbc_paths and blf_dbc_validated):
                discovery = yield from self._discover_dbc_steps(p, blf_dbc_paths)
            if summary is None:
                needs_project_check = any(
                    member.state != "resolved" or member.sha256 is not None
                    for member in (project_dbc_members or ())
                )
                probe_sets = [] if needs_project_check else self._auto_probe_dbc_sets(
                    p, blf_dbc_paths, blf_dbc_validated, discovery=discovery,
                )
                summary, scan_probes = yield from self._scan_can_log_steps(
                    fp, probe_sets, phase="读取 CAN 帧", discovery=discovery,
                    bind_attempt=request.allow_import_attempt,
                )
            probes = dict(scan_probes)
            dbc_choice = {}
            dbc_paths = yield from self._import_dbc_choice_steps(
                request, p, summary, blf_dbc_paths, blf_dbc_validated,
                scan_probes=scan_probes, probes_out=probes, choice_out=dbc_choice,
                force_dialog=force_dbc_choice, preselect=current_dbc_paths,
                excluded_keys=blf_dbc_excluded_keys, project_members=project_dbc_members,
                discovery=discovery,
            )
            if not dbc_paths or not self._imports.is_valid(request):
                return []
            chosen_identity = dbc_choice.get("candidate_identity")
            chosen_probe = (can_probe if can_probe is not None
                            else probes.get(chosen_identity or dbc_candidate_identity(dbc_paths)))
            method = "load_can_log"
            kwargs = {"dbc_paths": dbc_paths, "fingerprint": summary.fingerprint}
            excluded = tuple(dbc_choice.get("excluded_keys") or ())
            if excluded:
                kwargs["excluded_keys"] = list(excluded)
            observed = getattr(chosen_probe, "dbc_binding", None)
            if observed is not None:
                kwargs["dbc_binding"] = observed.to_payload()
            from ...io.import_limits import CanDecodeBudgetRefusal

            try:
                blf_limits = self._refuse_can_decode_over_budget(request, p, chosen_probe)
            except CanDecodeBudgetRefusal as refusal:
                candidate = getattr(chosen_probe, "memory_estimate", None)
                scan_snapshot = getattr(summary, "source_snapshot", None)
                if not (request.allow_import_attempt and request.automatic_limits and candidate
                        and summary.scan_complete and scan_snapshot is not None
                        and observed is not None and observed.configuration_digest
                        and dbc_candidate_identity(observed.paths) == dbc_candidate_identity(dbc_paths)
                        and observed.excluded_keys == tuple(sorted(set(excluded)))):
                    raise
                preflight_error = refusal
                memory_estimate = dict(candidate, version=1, basis=can_source_kind)
                validate_attempt = partial(self._validate_can_attempt, p, scan_snapshot, observed)
            can_metadata = {"source_kind": can_source_kind,
                            "dbc_paths": list(dbc_paths),
                            "dbc_set_name": self._dbc_set_display_name(dbc_paths, dbc_choice),
                            "dbc_auto": bool(dbc_choice.get("via_rule")),
                            "dbc_rule_id": dbc_choice.get("via_rule"),
                            "dbc_excluded_keys": list(excluded),
                            "warnings": list(summary.warnings)
                                        + self._skipped_messages_notice(excluded)
                                        + list(getattr(chosen_probe, "merged_definitions", ())
                                               or ())}
            if dbc_choice.get("legacy_project_binding"):
                can_metadata["warnings"].append(_LEGACY_PROJECT_DBC_WARNING)
            if chosen_probe is not None and not is_dbc_probe_failure(chosen_probe):
                facts = candidate_match_facts({"probe": chosen_probe, "excluded_keys": excluded})
                can_metadata["dbc_match"] = facts.state
                can_metadata["dbc_match_label"] = match_facts_label(facts)
                can_metadata["dbc_match_detail"] = match_facts_detail(facts)
                can_metadata["dbc_coverage"] = coverage_of(chosen_probe)
        if explicit_native:
            from ...io.source_adapters import SourceAdapterRegistry

            method = SourceAdapterRegistry.default().adapter_for(str(p)).explicit_native_method()
            kwargs = {}
            can_metadata = None
        prepared, document = yield ImportCall(
            method, fp, kwargs, blf_limits=blf_limits,
            multirate_available=(ext == ".mf4" and method == "load_mf4" and not self._restoring_project),
            preflight_error=preflight_error, memory_estimate=memory_estimate,
            validate_attempt=validate_attempt,
            transform=partial(
                self._prepare_import_result, method=method,
                sampling_rate=sampling_rate, can_metadata=can_metadata,
            ),
        )
        if not self._imports.is_valid(request):
            return []
        metas = [fd.source_metadata for fd in prepared]
        commit_started = monotonic()
        outcome = None
        if document is not None and not self._restoring_project:
            # Reserve identities for proposal binding without publishing any
            # source. The modal choice happens before the atomic registration.
            reserved = [f"f{self._fc + index}" for index in range(len(prepared))]
            self._fc += len(prepared)
            new_fids = []

            def commit_sources():
                self._imports.note_handoff(request, "登记导入数据")
                new_fids.extend(self._commit_prepared_files(
                    prepared, reserved_fids=reserved, mark_dirty=False,
                ))

            reuse_blank = bool(self.view_manager.views and
                               is_reusable_blank_view(self.view_manager.get(0)))

            def replace_target(old_id, new_id):
                target = request.target
                if target is not None and target[0] == "time" and target[1] == old_id:
                    request.target = ("time", new_id, target[2])

            outcome = self._wwt_import.offer_layout(
                document, reserved, reuse_blank=reuse_blank,
                prepared_files=dict(zip(reserved, prepared)),
                request_valid=partial(self._imports.is_valid, request),
                before_commit=commit_sources,
                before_replace=replace_target,
                before_prompt=partial(self._imports.note_user_wait, request,
                                      "等待选择 WinWert 排版", show_progress=False),
                before_plot=partial(self._imports.note_handoff, request, "正在绘图"),
            )
            if not self._imports.is_valid(request):
                return []
            metas = [dict(meta) for meta in metas]
            for meta in metas:
                meta.pop("skipped_channels", None)
        else:
            self._imports.note_handoff(request, "登记导入数据")
            new_fids = self._commit_prepared_files(prepared, mark_dirty=False)
        logger.info("Import request=%s path=%s registered %d groups in %.3fs",
                    request.request_id, fp, len(new_fids), monotonic() - commit_started)
        if can_log and not project_can_raw:
            if project_dbc_members is None:
                actual = metas[0].get("dbc_binding") if metas else None
                self._record_dbc_choice(
                    p, dbc_paths, dbc_choice,
                    dbc_binding=CanDecodeBinding.from_payload(actual) if actual is not None else None,
                )
            self._close_replaced_can_sources(replace_fids, new_fids)
        diagnostic = aggregate_import_diagnostics(metas)
        # An accepted WWT layout already attaches its sources to the new time
        # Views. Adding them to the previous time View contaminates that View.
        layout_owns_attachment = bool(
            outcome is not None and outcome.created and request.target is not None
            and request.target[0] == "time"
        )
        attached = () if layout_owns_attachment else self._finish_import_attachment(
            request.target, new_fids,
            notify=notify and not (diagnostic and diagnostic["state"] != "complete"),
        )
        request.attached_fids.extend(attached)
        self._note_user_project_mutation()
        self._update_info()
        if notify and not self._restoring_project:
            notice = self._file_card_notice(new_fids)
            if notice.tone == "warn":
                self.statusBar.showMessage(notice.status_line)
                self._show_import_notice(new_fids, notice)
                if can_log and not project_can_raw and dbc_choice.get("via_rule"):
                    self._toast_can_decoded(p, dbc_paths, dbc_choice, new_fids)
            else:
                # Info-only notes (unit conversions) tint the badge blue and
                # take the status line; they never pop the card.
                self.statusBar.showMessage(
                    notice.status_line or f"已加载: {p.name} | 共 {len(self.files)} 文件")
                if can_log and not project_can_raw:
                    self._toast_can_decoded(p, dbc_paths, dbc_choice, new_fids)
                else:
                    self.toast(f"已加载 {p.name}", "success")
        # WWT View-layout notes (formulas, view cap) concern the created
        # Views, not the file's data: they stay a bottom toast. Data issues
        # are structured and already on the notice card.
        if outcome is not None:
            self._consume_wwt_import_outcome(outcome, source_metadatas=metas, document=document)
        return new_fids

    def _finish_import_attachment(self, target, new_fids, *, notify=True):
        """Attach once to the captured View without changing the user's focus."""
        if self._restoring_project or not self.navigator.auto_attach_enabled():
            return ()
        resolved = self._imports.target_state(target)
        if resolved is None:
            return ()
        index, state = resolved
        section = target[0]
        added = [fid for fid in new_fids if fid not in state.attached_file_ids]
        state.attached_file_ids.extend(added)
        if target == self._imports.capture_target():
            if section == "time":
                self._project_view_controls(index)
                self._refresh_channel_config_context()
            else:
                self._project_analysis_attachments(section, state)
                self._refresh_analysis_candidates(section)
        if notify and added and section != "time":
            self._toast_analysis_files_attached(section, state, added)
        return tuple(added)

    def _auto_dbc_candidate_sets(self, path, supplied=None):
        """Candidate DBC sets in probe order, without sets whose files are missing.

        Same order as the probe loop of ``_import_dbc_choice_steps``, so the
        scan child probes exactly the sets that loop would.
        """
        return [list(item["paths"]) for item in self._dbc_candidates(path, supplied)
                if not item["missing"]]

    def _auto_probe_dbc_sets(self, path, supplied=None, validated=False, *, discovery=None):
        """The sets ``_import_dbc_choice_steps`` probes automatically, known before the scan.

        Candidates depend only on the DBC history and the folders around the
        log, never on its frames, so the scan child can probe them.
        """
        if supplied and validated:
            return []
        if discovery is not None:
            return [list(item.paths) for item in discovery.probe_sets(AUTO_PROBE_LIMIT, supplied=supplied)]
        return self._auto_dbc_candidate_sets(path, supplied)[:AUTO_PROBE_LIMIT]

    def _scan_can_log_steps(self, fp, probe_sets, *, phase=None, discovery=None,
                            bind_attempt=False):
        """Scan a CAN log, probing ``probe_sets`` in the same child.

        Returns ``(summary, probes)`` where ``probes`` maps each set's
        candidate identity to its ``BlfDbcProbe``.
        """
        from .import_coordinator import ImportCall
        from ...io.import_limits import import_memory_calibration
        from ...io.import_process import ImportProcessError, source_snapshot

        options = {} if phase is None else {"phase": phase}
        snapshot = None
        if bind_attempt:
            try:
                snapshot = tuple(source_snapshot(fp))
            except OSError:
                # The reader still reports errors on the ordinary path.
                pass

        def bind(summary):
            if snapshot is None or tuple(summary.fingerprint) != snapshot[2:]:
                return summary
            return replace(summary, source_snapshot=snapshot)

        def can_recover(error):
            resource = error.resource
            return (error.code == "resource_limit" and resource is not None
                    and resource.resource_kind == "memory_estimate"
                    and resource.label == "CAN retained frames")

        recover = (can_recover if snapshot is not None and Path(fp).suffix.lower() == ".asc"
                   and import_memory_calibration("canoe_asc") is not None else None)
        arguments = {"probe_dbc_sets": [list(paths) for paths in probe_sets]} if probe_sets else {}
        try:
            result = yield ImportCall("scan_can_log", fp, arguments, **options, recover_resource=recover)
        except ImportProcessError as exc:
            if recover is None or not recover(exc):
                raise
            try:
                unchanged = tuple(source_snapshot(fp)) == snapshot
            except OSError:
                unchanged = False
            if not unchanged:
                raise ImportProcessError("source_changed", "CAN 日志已发生变化，请重新打开。") from exc
            result = yield ImportCall("scan_can_log", fp, dict(arguments, stats_only=True),
                                      phase="统计 CAN 帧")
        if not probe_sets:
            return bind(result), {}
        if (not isinstance(result, dict) or set(result) != {"summary", "probes"}
                or len(result["probes"]) != len(probe_sets)):
            raise TypeError("scan_can_log with probe_dbc_sets returned an unexpected result")
        return bind(result["summary"]), {
            (dbc_candidate_identity(paths) if discovery is None else discovery.set_for(paths).identity): probe
            for paths, probe in zip(probe_sets, result["probes"])
        }

    def _discover_dbc_steps(self, path, supplied=None):
        from .import_coordinator import ImportCall

        library = getattr(self, "_dbc_library", None)
        records = tuple(library.records) if library is not None else ()
        return (yield ImportCall(
            "discover_dbc_sets", path, phase="查找 DBC",
            local=partial(discover_dbc_sets, path, records, supplied=tuple(supplied or ())),
        ))

    @staticmethod
    def _discover_dbc_selection_steps(path, discovery, paths, *, refresh_missing=False):
        from .import_coordinator import ImportCall

        return (yield ImportCall(
            "discover_dbc_selection", path, phase="核对 DBC 位置",
            local=partial(discover_dbc_selection, discovery, tuple(paths),
                          refresh_missing=refresh_missing),
        ))

    def _read_project_dbc_digests(self, path, locations):
        from .import_coordinator import ImportCall

        return (yield ImportCall(
            "read_dbc_digests", str(path), {"dbc_paths": list(map(str, locations))},
            phase="核验工程 DBC",
        ))

    def _resolve_project_dbc_alternatives(self, path, members):
        alternatives = [member for member in members if member.state == "ambiguous"
                        and valid_dbc_sha256(member.sha256)]
        if not alternatives:
            return members
        observed = yield from self._read_project_dbc_digests(
            path, (location for member in alternatives for location in member.paths),
        )
        resolved = []
        for member in members:
            if member in alternatives:
                match = next((item for item in member.paths
                              if observed.get(str(item)) == member.sha256), None)
                if match is not None:
                    member = replace(member, paths=(match,))
            resolved.append(member)
        return tuple(resolved)

    def _import_dbc_choice_steps(
        self, request, path, summary, supplied=None, validated=False, *, coordinator=None,
        scan_probes=None, probes_out=None, choice_out=None, force_dialog=False,
        preselect=None, excluded_keys=(), project_members=None, discovery=None,
        require_complete_supplied_match=False,
    ):
        """Keep DBC dialogs on the GUI thread, yielding every decode probe.

        ``scan_probes`` holds the probes the scan child already ran (by
        candidate identity); only the automatic candidates it lacks get a
        ``probe_can_summary`` call here. Every probe run here is also put in
        ``probes_out`` (by candidate identity), so the caller has the chosen
        set's probe for the decode pre-check. ``choice_out`` receives what
        the user asked for besides the paths (``remember`` / ``name`` /
        ``rule``) and ``via_rule`` when a folder rule opened the log without
        asking (review plan 2026-12-11 T3).
        """
        coordinator = self._imports if coordinator is None else coordinator
        probes_out = {} if probes_out is None else probes_out
        choice_out = {} if choice_out is None else choice_out
        if supplied and validated:
            return list(supplied)
        if discovery is None:
            discovery = yield from self._discover_dbc_steps(path, supplied)
        scan_probes = scan_probes or {}
        candidates = self._dbc_candidates(
            path, supplied, excluded_keys=excluded_keys, discovery=discovery,
        )
        restoring = project_members is not None
        project_digests = tuple(member.sha256 for member in (project_members or ()))
        has_project_digests = any(digest is not None for digest in project_digests)
        complete_project_digests = bool(project_digests) and all(
            valid_dbc_sha256(digest) for digest in project_digests
        )
        unresolved = [
            member for member in (project_members or ())
            if member.state != "resolved" or (has_project_digests and member.sha256 is None)
        ]
        original = candidates[0] if restoring and supplied else None
        note = ""
        if unresolved:
            original["project_relocate"] = tuple(str(member.preferred_path) for member in unresolved)
            ambiguous = [member for member in unresolved if member.state == "ambiguous"]
            if ambiguous:
                locations = "\n".join(str(item) for member in ambiguous for item in member.paths)
                original["failure"] = {
                    "code": "dbc_input_error",
                    "dbc_input_error": f"工程相对位置与原位置都存在，请确认要使用的文件。\n{locations}",
                }
            note = "工程保存的 DBC 需要确认。更换组合可能改变解码结果。"
            if has_project_digests and not complete_project_digests:
                note = "工程的 DBC 内容摘要不完整或无效，请重新确认。更换组合可能改变解码结果。"
        elif original is not None and complete_project_digests:
            original["project_binding"] = CanDecodeBinding.from_paths(
                supplied, excluded_keys, sha256s=project_digests,
            )
        elif restoring and not supplied:
            note = "工程没有保存 DBC 组合。请选择此来源的解码配置。"
        probed = 0
        for candidate in candidates:
            if candidate["missing"] or candidate.get("project_relocate") or probed >= AUTO_PROBE_LIMIT:
                continue
            probed += 1
            yield from self._probe_dbc_candidate_steps(
                path, summary, candidate, scan_probes, probes_out, "匹配 DBC")
        if supplied:
            first = candidates[0]
            matched = first["probe"] is not None and first["probe"].is_match
            if matched and (not require_complete_supplied_match
                            or candidate_match_facts(first).auto_eligible):
                choice_out["excluded_keys"] = tuple(first["excluded_keys"])
                choice_out["candidate_identity"] = first["identity"]
                if restoring and not has_project_digests:
                    choice_out["legacy_project_binding"] = True
                return list(supplied)
            if original is not None and not unresolved:
                failure = original["failure"] or {}
                location = failure.get("path")
                if failure.get("code") in {"dbc_input_error", "dbc_changed"} and location:
                    original["project_relocate"] = (location,)
                note = failure.get("dbc_input_error") or "工程保存的 DBC 需要确认。"
                note += " 更换组合可能改变解码结果。"
            # The caller named this set (project, Batch): the dialog shows
            # it with its problem and offers the others unverified.
            candidates.extend(self._dbc_candidates(
                path, None, skip=first["identity"], discovery=discovery,
            ))
        rule = None if (supplied or force_dialog or restoring) else self._dbc_folder_rule(path, discovery)
        if rule is not None:
            rule_identity = discovery.set_for(rule.files).identity
            candidate = next((item for item in candidates
                              if item["identity"] == rule_identity), None)
            refusal = folder_rule_refusal(candidate, rule, Path(path).parent, discovery=discovery)
            if not refusal:
                choice_out.update(via_rule=rule.id, name=rule.name, candidate_identity=rule_identity)
                return list(candidate["paths"])
            note = rule_skip_reason(refusal)
        if not force_dialog:
            yield from self._add_nearby_combination_steps(
                path, summary, candidates, probes_out)
        selected = None
        if preselect:
            item = discovery.set_for(preselect)
            if item is None:
                discovery, item = yield from self._discover_dbc_selection_steps(path, discovery, preselect)
                candidates.discovery = discovery
            selected = item.identity
        while coordinator.is_valid(request):
            choice = self._choose_dbc_for_log(path, summary, candidates, note=note,
                                              selected=selected, restoring=restoring)
            if not coordinator.is_valid(request):
                return None
            if choice is None:
                if restoring:
                    request.cancel_event.set()
                return None
            if not choice.paths:
                return None
            item = discovery.set_for(choice.paths)
            relocating = choice.action == "relocate" or choice.relocate_record_id is not None
            if item is None or relocating:
                discovery, item = yield from self._discover_dbc_selection_steps(
                    path, discovery, choice.paths, refresh_missing=relocating,
                )
                candidates.discovery = discovery
            identity = item.identity
            candidate = next((item for item in candidates if item["identity"] == identity), None)
            action = choice.action
            if choice.relocate_record_id is not None:
                library = getattr(self, "_dbc_library", None)
                record = None if library is None else library.get(choice.relocate_record_id)
                if record is not None:
                    library.relocate_resolved(record.id, item.paths)
                    if candidate is None:
                        candidate = item.candidate(SOURCE_LIBRARY)
                        candidates.append(candidate)
                    else:
                        candidate["missing"] = list(item.missing)
                        candidate["failure"] = candidate["probe"] = None
            if restoring and action == "relocate":
                pending = next((item["project_relocate"] for item in candidates
                                if item.get("project_relocate")), ())
                candidate = item.candidate(SOURCE_PROJECT, excluded_keys=excluded_keys)
                candidate["project_relocate"] = tuple(dict.fromkeys(
                    (*pending[1:], *candidate["missing"])
                ))
                if not candidate["project_relocate"] and complete_project_digests:
                    locations = candidate["paths"]
                    observed = yield from self._read_project_dbc_digests(path, locations)
                    if tuple(observed.get(item) for item in locations) == project_digests:
                        candidate["project_binding"] = CanDecodeBinding.from_paths(
                            locations, excluded_keys, sha256s=project_digests,
                        )
                    else:
                        note = "重新定位的 DBC 内容与工程记录不一致，更换后可能改变解码结果。"
                candidates[:] = [item for item in candidates if item["identity"] != identity
                                 and not item.get("project_relocate")]
                candidates.append(candidate)
                action = "probe"
            if candidate is None:
                candidate = item.candidate(SOURCE_NEW)
                candidates.append(candidate)
            selected = identity
            if (restoring and excluded_keys and candidate is not original
                    and not candidate.get("project_binding")
                    and not candidate.get("project_relocate")
                    and not candidate.get("project_exclusions_confirmed")):
                keep = self._confirm_project_dbc_exclusions(excluded_keys)
                if keep is None:
                    continue
                candidate["excluded_keys"] = tuple(excluded_keys) if keep else ()
                candidate["failure"] = candidate["probe"] = None
                candidate["project_exclusions_confirmed"] = True
            skip = self._conflict_keys_to_skip(candidate) if choice.skip_conflicts else ()
            if skip:
                # The user skips the conflicting messages: probe again
                # without them; the decode excludes the same keys.
                candidate["excluded_keys"] = tuple(sorted(set(candidate["excluded_keys"]) | set(skip)))
                if candidate.get("project_binding") is not None:
                    candidate["project_binding"] = replace(
                        candidate["project_binding"], excluded_keys=candidate["excluded_keys"],
                    )
                candidate["failure"] = candidate["probe"] = None
            if not candidate["missing"] and not candidate.get("project_relocate") and (
                    action == "probe"
                    or (candidate["probe"] is None and candidate["failure"] is None)):
                yield from self._probe_dbc_candidate_steps(
                    path, summary, candidate, {}, probes_out, "校验 DBC")
            if action != "open" or candidate.get("project_relocate"):
                continue
            # "incomplete": the probe stopped early and proved nothing either
            # way; like "仍然打开" on a partial match, the user's choice decides.
            facts = candidate_match_facts(candidate)
            if (facts.state in ("strong", "weak", "incomplete")
                    or (facts.state == "unverified"
                        and getattr(candidate.get("probe"), "is_match", False))):
                choice_out.update(remember=choice.remember, name=choice.name,
                                  rule=choice.rule if facts.auto_eligible else None,
                                  excluded_keys=tuple(candidate["excluded_keys"]),
                                  candidate_identity=identity)
                return list(candidate["paths"])
            # Probing showed it cannot open: the card now says why.
        return None

    def _probe_dbc_candidate_steps(self, path, summary, candidate, scan_probes, probes_out,
                                   phase):
        """Probe one candidate in place: sets ``probe`` or ``failure``."""
        candidate["probe_attempted"] = True
        excluded = candidate.get("excluded_keys") or ()
        binding = candidate.get("project_binding")
        probe = None if excluded or binding is not None else scan_probes.get(candidate["identity"])
        if probe is None:
            options = {} if binding is None else {"dbc_binding": binding}
            probe = yield from self._probe_dbc_steps(
                path, summary, candidate["paths"], phase, excluded, **options)
        if is_dbc_probe_failure(probe):
            # Shown on the card in the "不能直接使用" group, not dropped.
            self._note_failed_dbc_candidate(path, candidate["paths"], probe)
            candidate["failure"], candidate["probe"] = probe, None
            if (binding is not None and probe.get("code") in {"dbc_input_error", "dbc_changed"}
                    and probe.get("path")):
                candidate["project_relocate"] = (probe["path"],)
            return
        candidate["failure"], candidate["probe"] = None, probe
        probes_out[candidate["identity"]] = probe

    @staticmethod
    def _conflict_keys_to_skip(candidate):
        """The keys a conflict failure names, only when the list is complete."""
        failure = candidate.get("failure") or {}
        if failure.get("code") != "dbc_conflict" or not failure.get("keys_complete"):
            return ()
        return tuple(int(key) for key in failure.get("conflict_keys") or ())

    def _confirm_project_dbc_exclusions(self, keys):
        """Return the user's decision on exclusions after a content change."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("确认 DBC 排除报文")
        box.setText("更换 DBC 可能改变解码结果。是否保留工程原先排除的报文？")
        box.setInformativeText("\n".join(self._skipped_messages_notice(keys)))
        keep = box.addButton("保留排除项", QMessageBox.AcceptRole)
        clear = box.addButton("清空排除项", QMessageBox.DestructiveRole)
        cancel = box.addButton("返回选择", QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        fit_message_box_buttons_to_text(box)
        try:
            box.exec_()
            clicked = box.clickedButton()
            if clicked is keep:
                return True
            return False if clicked is clear else None
        finally:
            box.deleteLater()

    def _new_dbc_candidate(self, paths, *sources, recent_rank=0):
        paths = list(self._canonical_blf_dbc_paths(paths))
        missing = [item for item in paths if not os.path.isfile(item)]
        return dict(paths=paths, identity=dbc_candidate_identity(paths), sources=set(sources),
                    probe=None, failure=None, probe_attempted=False, missing=missing,
                    recent_rank=recent_rank, excluded_keys=())

    def _dbc_candidates(self, path, supplied=None, *, skip=None, excluded_keys=(), discovery=None):
        """Every set the dialog can show, in probe order (sets with missing files kept)."""
        if discovery is not None:
            if supplied:
                item = discovery.set_for(supplied)
                items = [item.candidate(SOURCE_PROJECT, recent_rank=1, excluded_keys=excluded_keys)]
            else:
                items = [
                    item.candidate(recent_rank=len(discovery.candidates) - index)
                    for index, item in enumerate(discovery.candidates) if item.identity != skip
                ]
            return DbcCandidateList(items, discovery)
        if supplied:
            candidate = self._new_dbc_candidate(supplied, SOURCE_PROJECT, recent_rank=1)
            candidate["excluded_keys"] = tuple(int(key) for key in excluded_keys or ())
            return [candidate]
        library = getattr(self, "_dbc_library", None)
        sets = self._candidate_blf_dbc_paths(path)
        candidates = []
        for index, paths in enumerate(deduplicate_dbc_sets(sets)):
            record = library.find(paths) if library is not None else None
            candidate = self._new_dbc_candidate(
                paths, SOURCE_LIBRARY if record is not None else SOURCE_NEARBY,
                recent_rank=len(sets) - index)
            if candidate["identity"] != skip:
                candidates.append(candidate)
        return candidates

    def _dbc_folder_rule(self, path, discovery=None):
        library = getattr(self, "_dbc_library", None)
        if library is not None and discovery is not None:
            saved = discovery.rule
            live = None if saved is None else library.get(saved.id)
            if (live is not None and live.files == saved.files
                    and any(map(discovery.matches_folder, live.folder_rules))):
                return live
            return None
        return None if library is None else library.rule_for(Path(path).parent)

    def _add_nearby_combination_steps(self, path, summary, candidates, probes_out):
        """Offer the nearby DBCs together when each covers only part of the log (U5).

        Only when no candidate already matches completely, and at least two
        single nearby DBCs each decode something. The union is probed like
        any set; it is offered only when it covers clearly more than the best
        single one, and dropped quietly (with a log line) when it conflicts.
        """
        states = [candidate_state(item) for item in candidates]
        if "strong" in states:
            return
        singles = [item for item, state in zip(candidates, states)
                   if state == "weak" and len(item["paths"]) == 1
                   and SOURCE_NEARBY in item["sources"]]
        if len(singles) < 2:
            return
        union = [item["paths"][0] for item in singles]
        discovery = getattr(candidates, "discovery", None)
        combo = (self._new_dbc_candidate(union, SOURCE_COMBO) if discovery is None
                 else discovery.set_for(union).candidate(SOURCE_COMBO))
        if any(item["identity"] == combo["identity"] for item in candidates):
            return
        yield from self._probe_dbc_candidate_steps(
            path, summary, combo, {}, probes_out, "匹配 DBC")
        if combo["failure"] is not None:
            return
        best = max((coverage_of(item["probe"]) or 0.0) for item in singles)
        if (coverage_of(combo["probe"]) or 0.0) >= best + 0.1:
            candidates.insert(0, combo)

    def _dbc_choice_views(self, candidates, folder):
        """Cards for the dialog; a set only the library knew disappears once forgotten."""
        library = getattr(self, "_dbc_library", None)
        discovery = getattr(candidates, "discovery", None)
        if discovery is not None:
            records = discovery.record_index(library.records if library is not None else ())
            shown = [item for item in candidates if item["sources"] - {SOURCE_LIBRARY}
                     or item["identity"] in records]
            return build_candidate_views(
                shown, folder=folder, records_by_identity=records, discovery=discovery,
            )
        shown = [item for item in candidates
                 if item["sources"] - {SOURCE_LIBRARY}
                 or (library is not None and library.find(item["paths"]) is not None)]
        return build_candidate_views(shown, library, folder=folder)

    @staticmethod
    def _dbc_log_facts(summary):
        """「N 帧 · M 个 ID」 for the dialog header; empty without a scan.

        ``id_values`` is a numpy array (``CanScanSummary``): count it with
        ``len``, never test its truth value.
        """
        total = int(getattr(summary, "total_frames", 0) or 0)
        if not total:
            return ""
        id_values = getattr(summary, "id_values", None)
        ids = 0 if id_values is None else len(id_values)
        return f"{total:,} 帧 · {ids} 个 ID"

    def _choose_dbc_for_log(self, path, summary, candidates, *, note="", selected=None,
                            restoring=False):
        """Show the DBC choice dialog; returns a :class:`DbcChoice` or ``None``."""
        from ..widgets.dbc_choice_dialog import DbcChoiceDialog

        folder = Path(path).parent
        discovery = getattr(candidates, "discovery", None)
        dialog = DbcChoiceDialog(
            Path(path).name, self._dbc_log_facts(summary),
            partial(self._dbc_choice_views, candidates, folder),
            library=getattr(self, "_dbc_library", None), folder=folder, note=note,
            selected=selected, pick_files=partial(self._prompt_blf_dbc, Path(path)),
            restoring=restoring, parent=self,
            missing_for_record=None if discovery is None else discovery.missing_for_record,
        )
        try:
            if dialog.exec_() != QDialog.Accepted:
                return None
            return dialog.choice
        finally:
            dialog.deleteLater()

    def _probe_dbc_steps(self, path, summary, dbc_paths, phase, excluded_keys=(), *, dbc_binding=None):
        """Probe one DBC set on ``summary``; a DBC choice problem comes back as data.

        Returns the ``BlfDbcProbe``, or the failure dict of
        :func:`~mf4_analyzer.io.dbc_set.dbc_probe_failure` when the child
        reports that a selected DBC cannot be read or is ambiguous for this
        log (multi-DBC plan T2). Every other failure propagates.
        """
        from ...io.dbc_set import DbcInputError
        from ...io.import_process import ImportProcessError
        from .import_coordinator import ImportCall

        args = {"summary": summary, "dbc_paths": list(dbc_paths)}
        if excluded_keys:
            args["excluded_keys"] = sorted(int(key) for key in excluded_keys)
        if dbc_binding is not None:
            args["dbc_binding"] = dbc_binding.to_payload()
        call = (ImportCall("probe_can_summary", str(path), args) if phase is None
                else ImportCall("probe_can_summary", str(path), args, phase))
        try:
            return (yield call)
        except (ImportProcessError, DbcInputError) as exc:
            # A child reports the DBC error by code; an in-process broker
            # raises the error itself.
            if getattr(exc, "code", "") not in _DBC_CHOICE_ERROR_CODES:
                raise
            from ...io.dbc_set import conflict_report

            failure = {"dbc_input_error": str(exc), "code": exc.code,
                       "path": str(getattr(exc, "path", None) or "")}
            if getattr(exc, "conflicts", None):
                failure.update(conflict_report(exc.conflicts))
            elif getattr(exc, "dbc_conflicts", None):
                failure.update(exc.dbc_conflicts)
            return failure

    def _note_failed_dbc_candidate(self, path, dbc_paths, failure):
        """One locatable diagnostic for an automatic candidate that was dropped."""
        logger.warning("Skipped DBC candidate %s for %s (%s): %s",
                       list(dbc_paths), path, failure.get("code"), failure.get("dbc_input_error"))

    def _ask_blf_dbc_error_action(self, path, dbc_paths, failure):
        """A chosen DBC set cannot be used: say which file and why, offer another choice."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        conflict = failure.get("code") == "dbc_conflict"
        box.setWindowTitle("DBC 定义有歧义" if conflict else "DBC 无法读取")
        box.setText(
            f"选择的 {self._format_blf_dbc_paths(dbc_paths)} 不能用于 {path.name}。"
            "\n请重新选择 DBC。"
        )
        box.setInformativeText(str(failure.get("dbc_input_error") or ""))
        retry = box.addButton("重新选择", QMessageBox.AcceptRole)
        box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(retry)
        fit_message_box_buttons_to_text(box)
        box.exec_()
        return "retry" if box.clickedButton() is retry else "cancel"

    def _refuse_can_decode_over_budget(self, request, path, probe):
        """Return a one-call BLF override or refuse before rereading the log."""
        from ...io.import_limits import (
            BlfDecodeLimits, can_decode_budget_refusal, can_decode_required_bytes, default_limits,
        )

        decoded = getattr(probe, "estimated_decoded_bytes", None)
        memory = getattr(probe, "estimated_decode_memory_bytes", None)
        needed = can_decode_required_bytes(decoded, memory)
        if needed is None:
            return None
        base = request.limits if request.limits is not None else default_limits()
        override = None
        if request.automatic_limits and path.suffix.lower() == ".blf":
            override = BlfDecodeLimits.current(base, needed_bytes=needed)
        refusal = can_decode_budget_refusal(decoded, memory, override or base)
        if refusal is not None:
            logger.info("CAN decode refused before reading %s: needs %d B of budget, limit %d B",
                        path, refusal.requested, refusal.limit)
            raise refusal
        return override

    @staticmethod
    def _validate_can_attempt(path, snapshot, binding):
        """Keep a UI approval bound to its scanned log and exact DBC bytes."""
        from hashlib import file_digest
        from ...io.dbc_set import DbcChangedError
        from ...io.import_process import ImportProcessError, source_snapshot

        try:
            unchanged = tuple(source_snapshot(path)) == snapshot
        except OSError:
            unchanged = False
        if not unchanged:
            raise ImportProcessError("source_changed", "CAN 日志已发生变化，请重新打开。")
        for member in binding.members:
            try:
                with Path(member.path).open("rb") as stream:
                    digest = file_digest(stream, "sha256").hexdigest()
            except OSError as exc:
                raise DbcChangedError(member.path) from exc
            if digest != member.sha256:
                raise DbcChangedError(member.path)

    def _offer_extension_manager_for(self, exc) -> bool:
        from .command_coordinator import extension_import_offers_manager

        return extension_import_offers_manager(exc)

    def _show_load_import_error(self, exc) -> None:
        text = (
            self._format_load_import_error(exc)
            if isinstance(exc, ImportError)
            else (str(exc).strip() or "无法加载该文件")
        )
        if not self._offer_extension_manager_for(exc):
            QMessageBox.critical(self, "错误", text)
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Critical)
        box.setWindowTitle("错误")
        box.setText(text)
        box.setInformativeText("可打开扩展管理安装或修复对应组件；安装前请先关闭本程序。")
        open_btn = box.addButton("打开扩展管理", QMessageBox.ActionRole)
        box.addButton("关闭", QMessageBox.RejectRole)
        fit_message_box_buttons_to_text(box)
        box.exec_()
        if box.clickedButton() is open_btn:
            opener = getattr(self, "open_extension_manager", None)
            if callable(opener):
                opener()

    def _format_load_import_error(self, exc: ImportError) -> str:
        """User-facing text for a missing optional loader dependency.

        Task5 lets CANoe ``.asc`` sniffing raise ``ImportError`` instead of
        falling through to tabular ASCII. The dialog must name python-can
        rather than dump a traceback or a bare ``No module named 'can'``.
        """
        text = str(exc).strip()
        name = getattr(exc, "name", None)
        looks_like_can = (
            name == "can"
            or "python-can" in text.lower()
            or "no module named 'can'" in text.lower()
        )
        if looks_like_can and "python-can" not in text:
            return (
                "python-can 未安装，无法识别或读取 CANoe ASC / BLF。"
                "请先 pip install python-can"
            )
        return text or "缺少依赖，无法加载该文件"

    def _canonical_blf_dbc_paths(self, dbc_paths):
        return normalize_dbc_paths(dbc_paths)

    def _blf_dbc_settings(self):
        try:
            from ..inspector_sections._helpers import _preset_settings
            return _preset_settings()
        except Exception:
            return QSettings("MF4Analyzer", "DataAnalyzer")

    def _remember_blf_dbc_paths(self, dbc_paths, *, name=None, log_path=None):
        """Record a successful use of ``dbc_paths`` in the DBC library."""
        library = getattr(self, "_dbc_library", None)
        if library is None or not self._canonical_blf_dbc_paths(dbc_paths):
            return None
        return library.remember(dbc_paths, name=name, log_path=log_path)

    @staticmethod
    def _skipped_messages_notice(excluded_keys):
        """Import-details line for messages skipped after a DBC conflict."""
        if not excluded_keys:
            return []
        from ...io.dbc_set import format_key

        keys = [format_key(key) for key in sorted(excluded_keys)]
        shown = "、".join(keys[:12]) + (f" 等 {len(keys)} 条" if len(keys) > 12 else "")
        return [f"按选择跳过了 {len(keys)} 条有 DBC 冲突的报文，未解码：{shown}"]

    def _dbc_set_display_name(self, dbc_paths, choice):
        name = str((choice or {}).get("name") or "").strip()
        if name:
            return name
        library = getattr(self, "_dbc_library", None)
        record = library.find(dbc_paths) if library is not None else None
        return record.name if record is not None else default_set_name(dbc_paths)

    def _record_dbc_choice(self, log_path, dbc_paths, choice, *, dbc_binding=None):
        """Remember the set (unless unticked) and apply the folder-rule switch."""
        library = getattr(self, "_dbc_library", None)
        if library is None:
            return
        choice = choice or {}
        rule = choice.get("rule")
        # A folder rule needs a remembered set, so asking for one remembers it.
        if choice.get("remember", True) or rule:
            record = self._remember_blf_dbc_paths(
                dbc_paths, name=choice.get("name") or None, log_path=log_path)
        else:
            record = library.find(dbc_paths)
        if record is None or rule is None:
            # ``None``: the switch was not offered (partial match, no dialog):
            # an existing rule stays.
            return
        folder = Path(log_path).parent
        if rule:
            if record.binding_digests(dbc_binding) is not None:
                library.add_rule(record.id, folder, dbc_binding=dbc_binding)
        elif record.has_rule_for(folder):
            library.remove_rule(record.id, folder)

    def _toast_can_decoded(self, log_path, dbc_paths, choice, new_fids):
        """Say which DBC decoded the log; an automatic choice is never silent."""
        choice = choice or {}
        full_name = self._dbc_set_display_name(dbc_paths, choice)
        name = short_set_label(full_name, dbc_paths)
        count = sum(len(getattr(self.files.get(fid), "channels", ()) or ())
                    for fid in new_fids)
        change = ("更换", partial(self._change_can_log_dbc, tuple(new_fids)))
        if choice.get("via_rule"):
            folder = Path(log_path).parent
            self.toast(
                f"自动使用 {name}（{short_folder(folder)} 文件夹）· {count} 个信号", "success",
                actions=(change, ("不再自动", partial(
                    self._drop_dbc_folder_rule, choice["via_rule"], str(folder)))),
                tooltip=full_name,
            )
            return
        self.toast(f"已用 {name} 解码 · {count} 个信号", "success",
                   actions=(change,), tooltip=full_name)

    def _drop_dbc_folder_rule(self, record_id, folder):
        library = getattr(self, "_dbc_library", None)
        if library is not None:
            library.remove_rule(record_id, folder)
        self.toast("已取消自动，本次解码不变", "info")

    def _change_can_log_dbc(self, fids):
        """Reopen a CAN log with the DBC dialog; the new sources replace the old ones."""
        fids = tuple(str(fid) for fid in (fids or ()) if str(fid) in self.files)
        if not fids:
            return None
        fd = self.files[fids[0]]
        path = getattr(fd, "filepath", None)
        if path is None or not Path(path).is_file():
            self.toast("找不到原日志文件，无法更换 DBC", "warning")
            return None
        current = (getattr(fd, "source_metadata", {}) or {}).get("dbc_paths") or None
        return self._start_import_paths(
            [str(path)],
            load_kwargs={"force_dbc_choice": True, "replace_fids": fids,
                         "current_dbc_paths": current},
        )

    def _close_replaced_can_sources(self, replace_fids, new_fids):
        """Drop the sources a DBC change replaced, without the close confirmation.

        The user asked for the replacement, and the new sources are attached
        to the target View right after this, so "still used by a View" is
        not a reason to ask. First version (review plan T3): channel
        selections of the old sources are not carried over.
        """
        old = [fid for fid in (replace_fids or ()) if fid in self.files and fid not in new_fids]
        if not old:
            return
        affected = self._time_view_ids_using_fids(old)
        for fid in old:
            self._close(fid, force=True, notify=False)
        self._present_after_sources_closed()
        self._reset_plot_state(scope='file')
        self._invalidate_ultraview_previews_for_time_views(affected)

    def _candidate_blf_dbc_paths(self, path):
        library = getattr(self, "_dbc_library", None)
        records = tuple(library.records) if library is not None else ()
        discovery = discover_dbc_sets(path, records, cancel_check=lambda: False)
        return [list(item.paths) for item in discovery.candidates]

    def _format_blf_dbc_paths(self, dbc_paths):
        names = [Path(p).name for p in dbc_paths]
        if len(names) == 1:
            return names[0]
        return f"DBC×{len(names)}: " + ", ".join(names[:3]) + (
            "..." if len(names) > 3 else ""
        )

    def resolve_blf_dbc_paths_for_batch_async(self, paths, *, coordinator, on_resolved):
        """Compatibility callback for clients that still expect one path list."""

        def as_paths(sources):
            source = next(iter(sources.values()), None)
            on_resolved(list(source.binding.paths) if source is not None else None)

        return self.resolve_blf_dbc_bindings_for_batch_async(
            paths, coordinator=coordinator, on_resolved=as_paths,
        )

    def resolve_blf_dbc_bindings_for_batch_async(self, paths, *, coordinator, on_resolved):
        """Resolve each CAN source, sharing only the explicitly picked DBC members."""
        from ...io.dbc_set import DbcChangedError
        from ...io.import_process import ImportProcessError
        from ...io.source_adapters import BatchCanSource, canonical_source_path
        from .import_coordinator import ImportCall

        paths = [Path(path) for path in paths if self._is_can_log_path(path)]

        def workflow(request):
            self._bind_import_progress(
                coordinator, request,
                parent=coordinator.host,
                title="读取 CAN 帧并匹配 DBC",
                file_count=max(1, len(paths)),
                path=str(paths[0]) if paths else "",
                phase="读取 CAN 帧",
            )
            if not paths:
                on_resolved({})
                return
            action = self._ask_blf_batch_dbc_action(paths) if len(paths) > 1 else "individual"
            shared_paths = self._prompt_blf_dbc(paths[0]) if action == "batch" else None
            if action == "cancel" or (action == "batch" and not shared_paths):
                request.skipped_files += len(paths)
                if coordinator.is_valid(request):
                    on_resolved({})
                return
            shared_binding = None
            sources = {}
            for index, path in enumerate(paths, 1):
                if not coordinator.is_valid(request):
                    return
                coordinator.note_file(request, index=index, total=len(paths), path=str(path),
                                      phase="读取 CAN 帧")
                try:
                    discovery = yield from self._discover_dbc_steps(path, shared_paths)
                    shared_identity = discovery.set_for(shared_paths).identity if shared_paths else None
                    summary = yield ImportCall("scan_can_log", str(path), phase="读取 CAN 帧")
                    preprobes = {}
                    while shared_paths and coordinator.is_valid(request):
                        options = {} if shared_binding is None else {"dbc_binding": shared_binding}
                        probe = yield from self._probe_dbc_steps(
                            path, summary, shared_paths, "校验 DBC", **options,
                        )
                        if index != 1 or not is_dbc_probe_failure(probe) or probe["code"] != "dbc_input_error":
                            preprobes[shared_identity] = probe
                            break
                        retry = self._ask_blf_dbc_error_action(path, shared_paths, probe) == "retry"
                        shared_paths = self._prompt_blf_dbc(path) if retry else None
                        if shared_paths:
                            discovery, revised = yield from self._discover_dbc_selection_steps(
                                path, discovery, shared_paths,
                            )
                            shared_identity = revised.identity
                    if action == "batch" and not shared_paths:
                        request.skipped_files += len(paths) - index + 1
                        break
                    probes, choice = {}, {}
                    chosen = yield from self._import_dbc_choice_steps(
                        request, path, summary, supplied=shared_paths, coordinator=coordinator,
                        scan_probes=preprobes, probes_out=probes, choice_out=choice,
                        discovery=discovery, preselect=shared_paths,
                        require_complete_supplied_match=(action == "batch"),
                    )
                    if not chosen:
                        request.skipped_files += 1
                        continue
                    chosen_identity = choice["candidate_identity"]
                    probe = probes.get(chosen_identity)
                    binding = getattr(probe, "dbc_binding", None)
                    if binding is None:
                        binding = CanDecodeBinding.from_paths(chosen, choice.get("excluded_keys", ()))
                    elif chosen_identity == shared_identity:
                        members_only = replace(binding, excluded_keys=())
                        if (shared_binding is not None and shared_binding.configuration_digest
                                != members_only.configuration_digest):
                            raise DbcChangedError(binding.paths[0])
                        shared_binding = members_only
                    sources[canonical_source_path(path)] = BatchCanSource(
                        binding, probe, getattr(summary, "fingerprint", None),
                    )
                except (DbcChangedError, ImportProcessError, OSError) as exc:
                    if getattr(exc, "code", "") == "cancelled" or not coordinator.is_valid(request):
                        return
                    coordinator.record_failure(request, exc)
                    self._show_async_import_error(exc)
            if coordinator.is_valid(request):
                on_resolved(sources)

        def done(status, value):
            if status == "failed" and isinstance(value, Exception):
                self._show_async_import_error(value)

        return coordinator.submit(workflow, on_done=done)

    def _ask_blf_batch_dbc_action(self, paths):
        """Ask how one multi-file user action should resolve DBCs."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Information)
        box.setWindowTitle("批量导入 CAN 日志")
        box.setText(f"本次添加了 {len(paths)} 个 CAN 日志文件。")
        box.setInformativeText(
            "统一选择的 DBC 会应用到本次全部文件；下次导入仍会重新确认。"
        )
        batch = box.addButton("统一选择 DBC", QMessageBox.AcceptRole)
        individual = box.addButton("逐个选择", QMessageBox.ActionRole)
        box.addButton("取消", QMessageBox.RejectRole)
        fit_message_box_buttons_to_text(box)
        box.setDefaultButton(batch)
        box.exec_()
        if box.clickedButton() is batch:
            return "batch"
        if box.clickedButton() is individual:
            return "individual"
        return "cancel"

    def _ask_blf_batch_mismatch_action(
        self, path, dbc_paths, remaining_count, *, detail="", code="",
    ):
        """Handle a per-file exception without silently decoding with a wrong DBC.

        ``code`` is the probe failure's code: an unreadable or ambiguous DBC
        is titled like the single-file error (review plan T4), so the user
        can tell it from a plain mismatch.
        """
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        names = self._format_blf_dbc_paths(dbc_paths)
        if code == "dbc_conflict":
            box.setWindowTitle("DBC 定义有歧义")
            box.setText(f"选择的 {names} 对 {path.name} 的报文定义有歧义。")
        elif code == "dbc_input_error":
            box.setWindowTitle("DBC 无法读取")
            box.setText(f"选择的 {names} 无法读取，不能用于 {path.name}。")
        elif code == "dbc_partial":
            box.setWindowTitle("确认 DBC 覆盖")
            box.setText(f"{path.name} 需要确认 {names} 的覆盖结果。")
            box.setProperty("messageBoxConfirmRole", "warning")
        else:
            box.setWindowTitle("批量 DBC 不匹配")
            box.setText(f"{names} 无法解码 {path.name}。")
        if remaining_count > 0:
            informative = (
                "可为当前文件重选 DBC，并应用到后续 "
                f"{remaining_count} 个 BLF；已加载文件不会被悄悄替换。"
            )
            choose_text = "重选当前及后续 DBC"
        else:
            informative = "可为当前文件重选 DBC；已加载文件不会被悄悄替换。"
            choose_text = "重选当前 DBC"
        box.setInformativeText(informative + (f"\n{detail}" if detail else ""))
        open_partial = (box.addButton("仍然打开", QMessageBox.AcceptRole)
                        if code == "dbc_partial" else None)
        skip_text = "跳过此文件"
        stop_text = "停止剩余导入"
        if open_partial is not None:
            choose_text, skip_text, stop_text = "重选", "跳过", "停止导入"
        choose = box.addButton(choose_text, QMessageBox.AcceptRole)
        skip = box.addButton(skip_text, QMessageBox.ActionRole)
        box.addButton(stop_text, QMessageBox.RejectRole)
        fit_message_box_buttons_to_text(box)
        box.setDefaultButton(choose)
        box.exec_()
        clicked = box.clickedButton()
        if open_partial is not None and clicked is open_partial:
            return "open"
        if clicked is choose:
            return "choose"
        if clicked is skip:
            return "skip"
        return "cancel"

    def _prompt_blf_dbc(self, path):
        """Chained DBC picker shown when opening a ``.blf``.

        Returns the list of chosen ``.dbc`` paths, or ``[]`` if the user
        cancels — the BLF UI flow treats cancel as "do not open this file".
        ``QFileDialog`` is resolved via ``sys.modules`` so smoke tests can patch
        it the same way they patch the main open dialog (and so ``_load_one``
        never pops a real dialog under test)."""
        import sys as _sys
        _pkg = _sys.modules.get('mf4_analyzer.ui.main_window')
        _QFileDialog = getattr(_pkg, 'QFileDialog', QFileDialog) if _pkg is not None else QFileDialog
        path = Path(path)
        library = self._dbc_library
        start = next(
            (folder for paths in library.path_sets()
             if (folder := Path(paths[0]).parent).is_dir()),
            path.parent,
        )
        dbcs, _ = _QFileDialog.getOpenFileNames(
            self, f"为 {path.name} 选择 DBC 文件", str(start),
            "CAN 数据库 (*.dbc);;所有文件 (*)",
        )
        return list(dbcs)

    def _purge_closed_source(self, fid):
        """Delete one logical source's owner state. No projection, replot, or toast.

        Batch close loops this helper per fid; the caller owns the single
        final sync / canvas reset / preview invalidation / toast.
        """
        fid = str(fid)
        if fid not in self.files:
            return None
        name = self.files[fid].short_name
        # Cache invalidation site 2: drop entries for this file before
        # we discard the FileData — capture fid so the per-data_id filter
        # can match. Same for the monotonicity cache (custom-x source
        # may also be this file).
        self.canvas_time.invalidate_envelope_cache(
            "file closed", data_id=fid
        )
        self.canvas_time.invalidate_monotonicity_cache(custom_xaxis_fid=fid)
        # All analysis caches (legacy LRU + per-section AnalysisResultCache)
        # must be cleared before we release the FileData. Use the unified
        # single entry point so the 'fft' and 'order' caches are also cleared
        # (previously two separate calls; now one, semantically equivalent).
        self._invalidate_all_analysis_caches_for_fid(fid)
        self._remove_file_from_all_time_views(fid)
        self._remove_file_from_all_analysis_views(fid)
        self._drop_pinned_cursor_identities(fids=(fid,))
        del self.files[fid]
        self.navigator_order.remove_fid(fid)
        self.navigator.remove_file(fid, emit=False)
        self._note_user_project_mutation()
        return name

    def _ultraview_time_view_ids_to_preserve(self):
        """Return live Time View ids that remain manually referenced by a Board."""
        uv = getattr(self, "_ultraview", None)
        if uv is None or getattr(uv, "is_shutdown", False):
            return ()
        workspace = getattr(uv, "workspace", None)
        if workspace is None:
            return ()
        from ...ultraview_core.board_ops import all_refs
        referenced = {
            str(ref.view_id)
            for board in getattr(workspace, "boards", ()) or ()
            for ref in all_refs(board)
            if getattr(ref, "section", None) == "time"
            and str(getattr(ref, "view_id", "") or "")
        }
        if not referenced:
            return ()
        return tuple(
            str(state.view_id)
            for state in self.view_manager.views
            if str(getattr(state, "view_id", "") or "") in referenced
        )

    def _reset_empty_workspace_session(self):
        """One session-reset transaction when the last logical source is gone.

        Interactive close that empties ``self.files`` must land on a single
        default empty View per manager, time-axis X, default time-range /
        filter, and a cleared cursor pill. Project load/restore intermediate
        empties must not run this (``_restoring_project`` / ``_opening_project``
        / ``_applying_view``). Does not touch QSettings, recent files, presets,
        or the six global cursor-display preference bits.
        """
        if self.files:
            return False
        if getattr(self, "_restoring_project", False):
            return False
        if getattr(self, "_opening_project", False):
            return False
        if getattr(self, "_applying_view", False):
            return False

        self._heatmap_multi.end_session()
        ctrl = getattr(getattr(self, "_analysis_context", None), "time_range", None)
        if ctrl is not None:
            ctrl.clear_all()

        teardown_comparison = getattr(self, "_teardown_comparison_display", None)
        if callable(teardown_comparison):
            teardown_comparison()

        view_manager = getattr(self, "view_manager", None)
        if view_manager is not None:
            preserved_ids = self._ultraview_time_view_ids_to_preserve()
            if not preserved_ids:
                view_manager.reset_to_single_default()
            else:
                # An UltraView Board owns only a stable View reference, not
                # its old source state.  Closing the last source must therefore
                # leave each referenced View as a fresh empty View with the
                # same id, so the Board can show a stale/missing card instead
                # of silently turning it into an orphan.
                view_manager.reset_to_defaults_preserving_ids(preserved_ids)
        for manager in (getattr(self, "analysis_managers", None) or {}).values():
            reset = getattr(manager, "reset_to_single_default", None)
            if callable(reset):
                reset()

        custom_xaxis = getattr(self, "_custom_xaxis", None)
        if custom_xaxis is not None:
            custom_xaxis.clear()
        sync_xaxis = getattr(self, "_sync_inspector_to_xaxis_spec", None)
        if callable(sync_xaxis) and custom_xaxis is not None:
            sync_xaxis(custom_xaxis.spec)

        top = getattr(getattr(self, "inspector", None), "top", None)
        if top is not None:
            top.set_range_enabled(False, silent=True)
            top._range_checked_by_mode = {}
            top.set_range_limits(0, 0)
            top.set_range_values(0, 0)

        filter_panel = getattr(getattr(self, "inspector", None), "filter_panel", None)
        if filter_panel is not None:
            restore = getattr(filter_panel, "restore_payload", None)
            if callable(restore):
                from ..view_state import default_time_filter

                restore(default_time_filter())
            else:
                filter_panel.set_kind("低通")
                filter_panel.set_cutoff(100.0)
                filter_panel.set_band(100.0, 2000.0)
                filter_panel.set_order(4)
                filter_panel.chk_orig.setChecked(True)
                filter_panel.chk_filt.setChecked(True)
                filter_panel.set_enabled(False)

        chart_stack = getattr(self, "chart_stack", None)
        if chart_stack is not None:
            chart_stack.clear_cursor_pill()
            controller = getattr(chart_stack, "_pinned_cursors", None)
            if controller is not None:
                controller.clear_all()
        # ``active_changed`` above synchronously applies the active Time View,
        # including its record-tree projection.  The close presenter uses this
        # to avoid performing the same projection a second time.
        return view_manager is not None

    def _present_after_sources_closed(self):
        """One-shot navigator / record-tree projection after one or more purges."""
        reset_projected_time_view = False
        if not self.files:
            reset_projected_time_view = self._reset_empty_workspace_session()
        mode = self.chart_stack.current_mode()
        if mode == "time":
            if not reset_projected_time_view:
                resolved = self._focused_time_view_state()
                if resolved is not None:
                    self._project_view_controls(resolved[0])
                elif self.view_manager.views:
                    self._project_view_controls(self.view_manager.active)
                else:
                    self._sync_record_curve_tree()
        else:
            if mode in self.analysis_managers:
                self._project_analysis_attachments(mode, self._analysis_state_for_dispatch(mode))
            self._sync_record_curve_tree()
        self._refresh_analysis_candidates()
        refresh_range = getattr(
            self, "_refresh_analysis_time_range_after_source_loss", None,
        )
        if callable(refresh_range):
            refresh_range()
        self._active = self.navigator._active_fid  # navigator picks fallback
        self._update_info()
        refresh_chip = getattr(self, "_refresh_time_axis_provenance_chips", None)
        if callable(refresh_chip):
            refresh_chip()

    def _invalidate_ultraview_previews_for_time_views(self, view_ids):
        """Drop stored UltraView pixels for Time Views; keep View/Board identity."""
        uv = getattr(self, "_ultraview", None)
        if uv is None or getattr(uv, "is_shutdown", False):
            return
        invalidate = getattr(uv, "_invalidate_previews_for_time_views", None)
        if callable(invalidate):
            invalidate(view_ids)

    def _drop_unmapped_wwt_records_on_restore(self, states):
        """Drop wwt_record bindings whose catalog index is gone; prune hidden ids."""
        from ..time_curve_bindings import (
            drop_missing_wwt_record_bindings,
            prune_hidden_curve_binding_ids,
        )

        dropped = []
        for state in states or ():
            kept, missing = drop_missing_wwt_record_bindings(
                getattr(state, "curve_bindings", None) or [],
                self.files,
                view_id=str(getattr(state, "view_id", "") or ""),
            )
            state.curve_bindings = kept
            state.hidden_curve_binding_ids = prune_hidden_curve_binding_ids(
                getattr(state, "hidden_curve_binding_ids", None),
                kept,
            )
            dropped.extend(missing)
        if not dropped:
            return dropped
        health = getattr(self, "_project_restore_health", None)
        if health is not None:
            health.dropped_time_refs.extend(dropped)
            health.degraded = True
        return dropped

    def _migrate_legacy_channel_bindings_on_restore(self, states):
        """Adopt only live-proven ordinary legacy bindings before first plot."""
        from ..time_curve_bindings import (
            migrate_legacy_channel_bindings,
            prune_channel_axis_groups_for_live_files,
        )

        migrated = []
        for state in states or ():
            prune_channel_axis_groups_for_live_files(state, self.files)
            migrated.extend(migrate_legacy_channel_bindings(state, self.files))
        return migrated

    def _project_is_bound(self):
        path = getattr(self, "_project_path", None)
        if path is not None:
            return True
        holder = getattr(self, "_project_dirty", None)
        return bool(getattr(holder, "path", None)) if holder is not None else False

    def _project_close_available(self):
        if self._project_is_bound():
            return True
        if self.files:
            return True
        holder = getattr(self, "_project_dirty", None)
        return bool(holder is not None and holder.is_dirty)

    def _project_session_can_save(self):
        if self._project_is_bound() or self.files:
            return True
        holder = getattr(self, "_project_dirty", None)
        return bool(holder is not None and holder.is_dirty)

    def _project_session_path_tooltip(self):
        path = getattr(self, "_project_path", None)
        if path is None:
            holder = getattr(self, "_project_dirty", None)
            path = getattr(holder, "path", None) if holder is not None else None
        if path:
            return str(path)
        return "未命名项目"

    def _project_save_tooltip(self):
        path = getattr(self, "_project_path", None)
        if path is None:
            holder = getattr(self, "_project_dirty", None)
            path = getattr(holder, "path", None) if holder is not None else None
        if path:
            return f"保存到 {path}"
        return "首次保存请选择项目位置"

    def _project_window_title(self):
        from ... import app_meta

        name = self._project_session_display_name()
        holder = getattr(self, "_project_dirty", None)
        mark = "*" if holder is not None and holder.is_dirty else ""
        if not self._project_is_bound():
            return app_meta.WINDOW_TITLE
        return f"{name}{mark} — {app_meta.WINDOW_TITLE}"

    def _bind_project_dirty_chrome_listener(self):
        holder = getattr(self, "_project_dirty", None)
        binder = getattr(holder, "bind_dirty_bool_listener", None)
        if callable(binder):
            binder(self._on_project_dirty_bool_changed)

    def _on_project_dirty_bool_changed(self, _dirty):
        self._refresh_project_session_chrome()

    def _project_session_chrome_snapshot(self):
        holder = getattr(self, "_project_dirty", None)
        dirty = bool(holder is not None and holder.is_dirty)
        return (
            self._project_session_display_name(),
            self._project_session_path_tooltip(),
            self._project_save_tooltip(),
            dirty,
            self._project_session_can_save(),
            self._project_close_available(),
            self._project_is_bound(),
            self._project_window_title(),
        )

    def _refresh_project_session_chrome(self):
        """Project owner projection for navigator/toolbar/title/QAction state."""
        self._bind_project_dirty_chrome_listener()
        snapshot = self._project_session_chrome_snapshot()
        if getattr(self, "_projected_project_session_chrome", None) == snapshot:
            return
        self._projected_project_session_chrome = snapshot
        (
            display_name, path_tooltip, save_tooltip, dirty,
            can_save, can_close, bound, title,
        ) = snapshot
        nav = getattr(self, "navigator", None)
        setter = getattr(nav, "set_close_project_available", None)
        if callable(setter):
            setter(can_close)
        toolbar = getattr(self, "toolbar", None)
        chrome = getattr(toolbar, "set_project_session_chrome", None)
        if callable(chrome):
            chrome(
                display_name=display_name,
                tooltip=path_tooltip,
                dirty=dirty,
                can_save=can_save,
                can_close=can_close,
                bound=bound,
            )
        elif toolbar is not None:
            set_enabled = getattr(toolbar, "set_enabled_for_mode", None)
            if callable(set_enabled):
                set_enabled(
                    toolbar.current_mode(),
                    has_file=can_save,
                    can_save=can_save,
                    can_close=can_close,
                )
            if hasattr(toolbar, "btn_save_project"):
                toolbar.btn_save_project.setToolTip(save_tooltip)
        if toolbar is not None and hasattr(toolbar, "btn_save_project"):
            toolbar.btn_save_project.setToolTip(save_tooltip)
        coord = getattr(self, "_command_coordinator", None)
        if coord is not None:
            from ..command_registry import CommandId

            save_action = coord.action(CommandId.SAVE_PROJECT)
            save_action.setEnabled(can_save)
            save_action.setToolTip(save_tooltip)
            coord.action(CommandId.SAVE_PROJECT_AS).setEnabled(can_save)
            coord.action(CommandId.CLOSE_PROJECT).setEnabled(can_close)
        set_title = getattr(self, "setWindowTitle", None)
        if callable(set_title):
            set_title(title)

    def _removal_empties_workspace(self, fids):
        targets = {str(fid) for fid in (fids or ()) if str(fid) in self.files}
        if not targets:
            return False
        return set(map(str, self.files)) <= targets

    def _confirm_last_source_removal(self, fids, uses, *, bound, dirty):
        """Prompt once before the last logical sources disappear. Default Cancel."""
        from ...ui_kit.message_dialog import build_last_source_dialog

        formatter = getattr(self, "_format_source_use_summary", None)
        summary = formatter(uses) if callable(formatter) else ""
        dialog = build_last_source_dialog(
            self,
            bound=bound,
            dirty=dirty,
            project_name=self._project_session_display_name(),
            summary_text=summary,
        )
        dialog.exec_()
        result = dialog.message_result
        if result is None or result.action_id not in {
            "close", "save_close", "discard_close", "keep", "cancel",
        }:
            return "cancel"
        return result.action_id

    def _decide_source_removal(self, fids, uses):
        """Return ``abort``, ``remove``, ``close_project``, or ``confirm_deps``.

        Last-source close-project decisions finish the product transaction
        here so the caller does not also purge.
        """
        if self._project_session_in_restore():
            return "confirm_deps"
        if not self._removal_empties_workspace(fids):
            return "confirm_deps"
        bound = self._project_is_bound()
        dirty = bool(self._project_session_is_dirty())
        if not bound and not dirty:
            return "confirm_deps"
        action = self._confirm_last_source_removal(
            fids, uses, bound=bound, dirty=dirty,
        )
        if action == "keep":
            return "remove"
        if action == "close":
            self.close_project(already_confirmed=True)
            return "close_project"
        if action == "discard_close":
            self.close_project(already_confirmed=True)
            return "close_project"
        if action == "save_close":
            try:
                ok = bool(self.save_project_via_dialog())
            except (OSError, TypeError, ValueError):
                logger.exception("last-source save failed")
                ok = False
            if not ok:
                return "abort"
            self.close_project(already_confirmed=True)
            return "close_project"
        return "abort"

    def _close(self, fid, *, force=False, notify=True):
        """Close one logical source (fid).

        ``notify`` gates the aggregatable tail (record-tree sync, plot-state
        reset, UltraView preview invalidation, statusBar, toast). It defaults
        to True so the single-file close path stays one sync / one reset /
        one toast. ``_close_files`` passes ``notify=False`` for multi-source
        physical-file groups and emits one aggregated summary itself instead
        (spec: group close must not spam N toasts / N full canvas resets)."""
        if fid not in self.files:
            return
        from .analysis_source_scope import collect_source_uses

        uses = collect_source_uses(
            fid,
            time_views=self.view_manager.views,
            analysis_managers=self.analysis_managers,
        )
        if not force:
            decision = self._decide_source_removal((fid,), uses)
            if decision == "abort":
                return
            if decision == "close_project":
                return
            if decision == "confirm_deps" and uses and not self._confirm_global_file_close(
                uses, files=(fid,),
            ):
                return
        affected = (
            self._time_view_ids_using_fids((fid,)) if notify else ()
        )
        name = self._purge_closed_source(fid)
        if name is None:
            return
        if notify:
            self._present_after_sources_closed()
            self._reset_plot_state(scope='file')
            self._invalidate_ultraview_previews_for_time_views(affected)
            self.statusBar.showMessage(f"已关闭 | 剩余 {len(self.files)} 文件")
            self.toast(f"已关闭 {name}", "info")

    def save_project(self, path):
        """Serialize the current session (open files + all Views) to a
        reference-only ``.tlproj`` JSON file. No UI entry point yet — this is
        the callable used by tests and a future menu/button."""
        from pathlib import Path
        from .. import project_io as pio
        path = Path(path)

        health = getattr(self, "_project_restore_health", None)
        if (
            health is not None
            and health.degraded
            and not self._confirm_degraded_project_save(health)
        ):
            return False

        session_only = self._warn_session_only_channels()
        self._capture_focused_view()
        # Flush each analysis section's live UI state into its active view so
        # the last (uncommitted) inspector edit / source / compare toggle is
        # serialized rather than lost. UltraView is not a source workspace.
        current_mode = self.chart_stack.current_mode()
        uv = getattr(self, "_ultraview", None)
        if uv is not None and current_mode in {"time", *self.analysis_managers}:
            uv.note_source_mode(current_mode)
        if current_mode in self.analysis_managers or current_mode == "time":
            saved_mode = current_mode
        else:
            saved_mode = "time"
        for sec in self.analysis_managers:
            self._capture_active_analysis_view(
                sec, capture_sources=(sec == current_mode))

        doc = self._assemble_project_document(path, saved_mode=saved_mode)
        # Preview pixels are an optional acceleration layer.  Publish the
        # complete sidecar before atomically replacing the authoritative JSON;
        # on failure, keep semantic Board state saveable and surface it.
        sidecar_warnings = []
        uv = getattr(self, "_ultraview", None)
        if uv is not None:
            sidecar_warnings = uv.save_preview_sidecar(path)
            doc.ultraview = uv.to_project_payload()
        digest = pio.canonical_project_digest(doc)
        self._write_project_document(doc, path)
        self._project_path = path
        if health is not None:
            health.clear()
        dirty = getattr(self, "_project_dirty", None)
        if dirty is not None:
            dirty.mark_saved(path, digest=digest)
        self.statusBar.showMessage(f"已保存项目: {path.name}")
        if session_only:
            saved_text = f"已保存项目 · {session_only} 个通道未随项目保存"
            self.toast(saved_text, "warning")
        else:
            saved_text = "已保存项目"
            self.toast(saved_text, "success")
        if sidecar_warnings:
            # The toast is single-slot, so the last message has to keep the
            # session-only warning or the user only sees the preview notice.
            extra = f" · {session_only} 个通道未随项目保存" if session_only else ""
            self.toast(f"项目已保存，预览未保存{extra}", "warning")
        self._recent_files.record_project(str(path))
        self._refresh_project_session_chrome()
        return True

    def _analysis_views_payload(self) -> dict:
        """Analysis views plus optional cross-view relations, keyed by view id."""
        payload = {}
        dropped_relation = False
        comp = self._comparison() if hasattr(self, "_comparison") else None
        for sec, mgr in self.analysis_managers.items():
            block = {
                "active": mgr.active,
                "views": [view.to_dict() for view in mgr.views],
            }
            if comp is not None:
                alive = {str(view.view_id) for view in mgr.views}
                relations = comp.relations_payload(sec)
                kept = {}
                for host_id, row in relations.items():
                    peer_id = str((row or {}).get("peer") or "")
                    if str(host_id) in alive and peer_id in alive:
                        kept[host_id] = row
                    else:
                        dropped_relation = True
                if kept:
                    block["comparisons"] = kept
            payload[sec] = block
        if dropped_relation:
            logger.info(
                "Dropped analysis comparison rows whose host or peer view is gone"
            )
        return payload

    def _warn_session_only_channels(self):
        """Log session-only channels and return how many are still present.

        The save toast itself carries the warning. A separate toast here is
        replaced immediately by the save result.
        """
        names = []
        for fid, fd in self.files.items():
            for name in getattr(fd, "session_ephemeral_channels", ()) or ():
                if name in getattr(fd, "channels", ()):
                    names.append(f"{fid}:{name}")
        if not names:
            return 0
        names.sort()
        logger.warning("通道未随项目保存: %s", ", ".join(names))
        return len(names)

    def _assemble_project_document(self, path, saved_mode=None):
        """Build the save-path ``ProjectDocument`` without writing it.

        Used by ``save_project`` and by the leave-guard digest. Does not
        capture live inspector/canvas state; callers that persist must flush
        first. Guard-time digest skips that capture so Cancel is zero mutation.
        """
        from pathlib import Path
        from .. import project_io as pio

        path = Path(path)
        if saved_mode is None:
            current_mode = self.chart_stack.current_mode()
            if current_mode in self.analysis_managers or current_mode == "time":
                saved_mode = current_mode
            else:
                saved_mode = "time"
        uv = getattr(self, "_ultraview", None)
        file_refs = []
        ordered_fids = [
            fid for fid in self.navigator_order.file_fids() if fid in self.files
        ]
        for fid in self.files:
            if fid not in ordered_fids:
                ordered_fids.append(fid)
        for fid in ordered_fids:
            fd = self.files[fid]
            abs_p = str(Path(fd.filepath).resolve())
            binding_payload = fd.source_metadata.get("dbc_binding")
            if binding_payload is not None:
                binding = CanDecodeBinding.from_payload(binding_payload)
                dbc_refs = [
                    pio.make_path_ref(member.path, path, sha256=member.sha256)
                    for member in binding.members
                ]
                dbc_excluded_keys = list(binding.excluded_keys)
            else:
                dbc_refs = [pio.make_path_ref(dbc, path)
                            for dbc in fd.source_metadata.get("dbc_paths", ())]
                dbc_excluded_keys = [int(key) for key in
                                     fd.source_metadata.get("dbc_excluded_keys") or ()]
            provenance = getattr(fd, "time_axis_provenance", None)
            if provenance is not None and hasattr(provenance, "to_dict"):
                provenance = provenance.to_dict()
            elif not isinstance(provenance, dict):
                provenance = None
            sampling_policy = ""
            physical_keys = []
            alignment_intents = list(getattr(fd, "alignment_intents", ()) or [])
            suspended_channels = list(getattr(fd, "suspended_channels", ()) or [])
            if getattr(fd, "is_native", False) and getattr(fd, "native_store", None) is not None:
                sampling_policy = "native"
                metadata = fd.native_store.channel_metadata()
                for meta in metadata.values():
                    group, index = meta["physical_occurrence"]
                    physical_keys.append({
                        "token": meta["physical_key"],
                        "group": int(group),
                        "index": int(index),
                        "parent": list(meta.get("parent") or ()),
                        "coordinates": list(meta.get("coordinates") or ()),
                    })
            file_refs.append(pio.ProjectFileRef(
                fid=fid,
                path_abs=abs_p,
                path_rel=pio.make_relative(abs_p, path),
                fs=_saved_file_fs(fd),
                time_source=str(getattr(fd, "_time_source", "") or ""),
                dbc_refs=dbc_refs,
                dbc_excluded_keys=dbc_excluded_keys,
                channel_order=list(self.navigator_order.channel_order(fid)),
                time_axis_provenance=provenance,
                channel_edits=_channel_edit_payload(fd),
                source_group=_persisted_source_group(fd),
                sampling_policy=sampling_policy,
                physical_keys=physical_keys,
                alignment_intents=alignment_intents,
                suspended_channels=suspended_channels,
                can_decode_mode=fd.source_metadata.get("can_decode_mode", ""),
            ))

        vm = {
            "active": int(self.view_manager.active),
            "split_pairs": {
                str(host): int(src)
                for host, src in self.view_manager._split_pairs.items()
            },
        }
        return pio.ProjectDocument(
            active_file=self._active,
            current_mode=saved_mode,
            files=file_refs,
            views=[v.to_dict() for v in self.view_manager.views],
            view_manager=vm,
            analysis_views=self._analysis_views_payload(),
            filter=None,
            ultraview=None if uv is None else uv.to_project_payload(),
        )

    def _stamp_split_source_identities(self, adapter_key, groups):
        """Stamp Batch group ids onto loader groups before they are registered.

        A duplicate identity must not fail the import. The file stays
        loaded, and every group of that file stays unmarked so restore
        falls through to evidence or an explicit unverified pairing.
        """
        from ...io.source_adapters import SourceIdentityError, stamp_group_identities

        try:
            stamp_group_identities(adapter_key, groups)
        except SourceIdentityError as exc:
            logger.warning("来源组身份重复，本次不记录组身份: %s", exc)

    def _restore_project_file_refs(self, doc, path, pio, request):
        from ._state_holders import ProjectFileRestoreResult
        from ..project_source_match import (
            LEVEL_EVIDENCE,
            LEVEL_IDENTITY,
            LEVEL_SOLE,
            SourceCandidateFact,
            SourceRefFact,
            loader_channel_names,
            match_project_sources,
        )

        fid_map = {}
        missing_paths = []
        missing_old_fids = []
        timebase_notices = []
        skipped_channel_edits = []
        unverified_sources = []
        missing_sources = []
        rebound_dbc_fids = set()
        refs_by_key = {}
        loaded_fids = {}
        key_order = []
        for ref in doc.files:
            resolved = pio.resolve_file_path(ref, path)
            if resolved is None:
                missing_paths.append(ref.path_abs)
                missing_old_fids.append(ref.fid)
                continue
            restore_kwargs = _restore_load_kwargs(ref, resolved, pio, path)
            key = _restore_source_key(resolved, restore_kwargs)
            bucket = refs_by_key.get(key)
            if bucket is None:
                refs_by_key[key] = [ref]
                key_order.append(key)
                try:
                    loaded_fids[key] = yield from self._import_one_steps(
                        request, str(resolved), notify=False,
                        explicit_native=_restore_requests_native(ref, resolved),
                        **restore_kwargs,
                    )
                    if not self._imports.is_valid(request):
                        return
                    request.loaded_files += bool(loaded_fids[key])
                    for fid in loaded_fids[key]:
                        metadata = self.files[fid].source_metadata
                        dbc_paths = metadata.get("dbc_paths")
                        saved_members = restore_kwargs["project_dbc_members"]
                        saved_digests = tuple(member.sha256 for member in saved_members)
                        current_members = (metadata.get("dbc_binding") or {}).get("members", ())
                        if dbc_paths and (
                            any(member.state != "resolved" for member in saved_members)
                            or list(dbc_paths) != restore_kwargs["blf_dbc_paths"]
                            or tuple(metadata.get("dbc_excluded_keys") or ())
                            != restore_kwargs["blf_dbc_excluded_keys"]
                            or (any(digest is not None for digest in saved_digests)
                                and tuple(member["sha256"] for member in current_members)
                                != saved_digests)
                        ):
                            rebound_dbc_fids.add(fid)
                except Exception as exc:
                    self._imports.record_failure(request, exc)
                    if getattr(exc, "code", "") == "cancelled":
                        request.cancel_event.set()
                        return
                    logger.exception("Project source restore failed: %s", resolved)
                    loaded_fids[key] = []
            else:
                bucket.append(ref)
        for key in key_order:
            refs = refs_by_key[key]
            new_fids = loaded_fids[key]
            if not new_fids:
                for ref in refs:
                    missing_paths.append(ref.path_abs)
                    missing_old_fids.append(ref.fid)
                continue
            candidates = []
            for fid in new_fids:
                fd = self.files[fid]
                metadata = getattr(fd, "source_metadata", None) or {}
                candidates.append(SourceCandidateFact(
                    key=str(fid),
                    group_id=str(metadata.get("group_id") or ""),
                    channels=_signal_name_set(fd),
                    measured_fs=_optional_rate(_measured_rate(fd)),
                ))
            facts = [
                SourceRefFact(
                    key=str(ref.fid),
                    group_id=str(getattr(ref, "source_group", "") or ""),
                    loader_channels=loader_channel_names(
                        getattr(ref, "channel_order", ()),
                        getattr(ref, "channel_edits", ()),
                    ),
                    fs=_optional_rate(getattr(ref, "fs", None)),
                    time_source=str(getattr(ref, "time_source", "") or ""),
                )
                for ref in refs
            ]
            assignments = {
                item.ref_key: item
                for item in match_project_sources(facts, candidates)
            }
            for ref in refs:
                assignment = assignments[str(ref.fid)]
                if assignment.candidate_key is None:
                    missing_old_fids.append(ref.fid)
                    missing_sources.append(_missing_source_label(ref))
                    continue
                new_fid = assignment.candidate_key
                fid_map[ref.fid] = new_fid
                fd = self.files[new_fid]
                verified = assignment.level in {
                    LEVEL_IDENTITY, LEVEL_EVIDENCE, LEVEL_SOLE,
                }
                if assignment.level == LEVEL_EVIDENCE:
                    logger.info(
                        "项目来源按已保存的通道对应: %s → %s",
                        ref.fid, _loaded_source_label(fd),
                    )
                if verified:
                    skipped_channel_edits.extend(
                        self._apply_verified_file_ref(
                            fd, ref, new_fid, timebase_notices,
                        )
                    )
                else:
                    unverified_sources.append(_loaded_source_label(fd))
                    skipped_channel_edits.extend(
                        _unverified_channel_edit_skips(ref, new_fid)
                    )
                if getattr(ref, "channel_order", None):
                    self.navigator_order.apply_channel_order(
                        new_fid, ref.channel_order,
                    )
                if verified and getattr(ref, "channel_edits", None):
                    self.navigator.refresh_file(
                        new_fid,
                        fd,
                        channel_order=self.navigator_order.channel_order(new_fid),
                    )
        desired = [
            fid_map[ref.fid] for ref in doc.files if ref.fid in fid_map
        ]
        self.navigator_order.set_file_order(desired)
        self.navigator.project_file_order(self.navigator_order.file_fids())
        for fid in self.navigator_order.file_fids():
            self.navigator.channel_list.project_channel_order(
                fid, self.navigator_order.channel_order(fid)
            )
        if any(getattr(self.files[fid], "logical_channels", None) for fid in fid_map.values()):
            self._update_time_source_range_limits()
        refresh_chip = getattr(self, "_refresh_time_axis_provenance_chips", None)
        if callable(refresh_chip):
            refresh_chip()
        return ProjectFileRestoreResult(
            fid_map=fid_map,
            missing_paths=missing_paths,
            missing_old_fids=missing_old_fids,
            timebase_notices=timebase_notices,
            skipped_channel_edits=skipped_channel_edits,
            unverified_sources=unverified_sources,
            missing_sources=missing_sources,
            rebound_dbc_fids=rebound_dbc_fids,
        )

    def _apply_verified_file_ref(self, fd, ref, new_fid, timebase_notices):
        """Replay number-changing state onto a source the file confirmed."""
        from ...io.head_hdf import classify_saved_hdf_sampling

        if getattr(fd, "is_native", False):
            return self._replay_saved_channel_edits(fd, ref, new_fid)
        if getattr(ref, "sampling_policy", "") == "native" and not getattr(fd, "is_native", False):
            timebase_notices.append(
                "该来源记录了原生采样政策，当前仍按公共轴读取；指定采样率和公式保持未应用。"
            )
            return _native_policy_unapplied(ref, new_fid)
        decision = classify_saved_hdf_sampling(
            fd.source_metadata,
            fd.channel_metadata,
            saved_fs=ref.fs,
            time_source=ref.time_source,
            channel_order=_saved_order_for_sampling(fd, ref),
        )
        skip_saved_rate = (
            decision is not None
            and decision.action in {"keep-verified", "unproven"}
        )
        if decision is not None and decision.notice:
            timebase_notices.append(decision.notice)
        # Older projects persisted automatic analysis repair on the source.
        # Reload original file timing instead; each analysis now prepares
        # its own grid. Explicit legacy source calibration stays compatible.
        # A corrected HEAD HDF axis is not divided by channel count, and a
        # manual override is restored at the saved rate rather than scaled.
        # A time column's saved Fs was the loader's own estimate, not a user
        # setting. Keep the fresh estimate (segment-mean rate since spec
        # 2026-12-05 sampling-rate estimate D6) and say so when it moved.
        if (
            not skip_saved_rate
            and decision is None
            and ref.time_source == "column"
            and getattr(fd, "_time_source", "") == "column"
        ):
            skip_saved_rate = True
            notice = _column_rate_update_notice(ref.fs, fd.fs)
            if notice:
                timebase_notices.append(notice)
        if not skip_saved_rate and ref.time_source != "auto_rebuilt":
            fd.fs = float(ref.fs)
        if not skip_saved_rate and ref.time_source in ("generated", "manual"):
            try:
                fd.rebuild_time_axis(
                    float(ref.fs), reason="project_restore",
                )
            except TypeError:
                fd.rebuild_time_axis(float(ref.fs))
            # ``rebuild_time_axis(reason='manual')`` would stamp an
            # interactive override. During project restore the persisted
            # ``time_source`` remains authoritative: a loader-generated
            # axis must not be promoted merely because we reconstructed
            # it at the saved sampling rate, and ``auto_rebuilt`` must
            # stay distinguishable from a popover Accept.
            fd._time_source = ref.time_source
        raw_provenance = getattr(ref, "time_axis_provenance", None)
        if (
            not skip_saved_rate
            and raw_provenance
            and ref.time_source != "auto_rebuilt"
        ):
            fd.time_axis_provenance = TimeAxisProvenance.from_dict(
                raw_provenance,
            )
        else:
            fd.time_axis_provenance = None
        return self._replay_saved_channel_edits(fd, ref, new_fid)

    def _replay_saved_channel_edits(self, fd, ref, new_fid):
        raw = getattr(ref, "channel_edits", None) or []
        if not raw:
            return []
        from ...io.channel_edit_log import ChannelEditLog, replay
        from ...signal.channel_recipe import DeriveEntry

        skipped = []
        kept = []
        for result in replay(fd, raw):
            if result.applied and result.entry is not None:
                kept.append(result.entry)
                if isinstance(result.entry, DeriveEntry):
                    # A successfully recreated name must keep its saved View
                    # references; historical failures of that name are obsolete.
                    skipped = [item for item in skipped if item[1] != result.channel]
            else:
                skipped.append((
                    new_fid,
                    result.channel or "",
                    result.reason or "条目无法识别",
                ))
        fd.channel_edits = ChannelEditLog(kept)
        self.navigator_order.refresh_channels(new_fid, fd.get_signal_channels())
        return skipped

    def _drop_skipped_channel_edit_refs(self, skipped, health):
        grouped = {}
        for fid, name, _reason in skipped or ():
            if name:
                grouped.setdefault(str(fid), []).append(str(name))
        dropped = []
        for fid, names in grouped.items():
            wanted = {(fid, name) for name in names}
            for state in self.view_manager.views:
                view_id = str(getattr(state, "view_id", "") or getattr(state, "name", ""))
                for key in list(state.checked) + list(state.hidden_channels):
                    pair = (str(key[0]), str(key[1]))
                    if pair in wanted:
                        dropped.append((view_id, pair[0], pair[1]))
                for key in list(getattr(state, "colors", {}) or {}):
                    pair = (str(key[0]), str(key[1]))
                    if pair in wanted:
                        dropped.append((view_id, pair[0], pair[1]))
            for section, manager in self.analysis_managers.items():
                for state in manager.views:
                    view_id = str(getattr(state, "view_id", "") or "")
                    for pane_idx, pane in enumerate(state.panes):
                        sources = [("signal", source) for source in (pane.sources or ())]
                        for role, source in (
                            ("rpm", pane.rpm_source),
                            ("input", pane.input_source),
                            *(("output", key) for key in pane.output_sources),
                        ):
                            if source:
                                sources.append((role, source))
                        for role, source in sources:
                            if not isinstance(source, (list, tuple)) or len(source) < 2:
                                continue
                            pair = (str(source[0]), str(source[1]))
                            if pair in wanted:
                                dropped.append((section, view_id, pane_idx, role))
            self._remove_channels_from_all_time_views(fid, names)
            self._remove_channels_from_all_analysis_views(fid, names)
        health.dropped_channel_edit_refs.extend(dropped)
        if dropped or health.skipped_channel_edits:
            health.degraded = True

    def open_project(self, path, *, on_restored=None):
        """Restore a session from a ``.tlproj`` file: re-read referenced source
        files (skipping missing ones), reinstall saved Views with fids remapped
        to freshly minted ids, and select the saved active file / mode."""
        from pathlib import Path
        from .. import project_io as pio
        path = Path(path)

        try:
            doc = pio.load_project_from_json(path)
        except pio.UnsupportedProjectVersion as exc:
            version = getattr(exc, "schema_version", None)
            shown = "?" if version is None else version
            QMessageBox.warning(
                self,
                "无法打开",
                f"该工程由更新版本的 TraceLab 保存（工程格式 v{shown}），"
                "请升级到可以打开该工程的版本",
            )
            return
        except OSError:
            logger.warning("Unable to read project %s", path, exc_info=True)
            QMessageBox.warning(self, "无法打开工程", f"无法读取 {path.name}。请检查文件位置和读取权限。")
            return
        except (ValueError, KeyError, TypeError):
            logger.warning("Invalid project document %s", path, exc_info=True)
            QMessageBox.warning(self, "无法打开工程", f"{path.name} 格式无效。请选择有效的工程文件或备份。")
            return

        for section in getattr(self, "analysis_managers", {}) or {}:
            page = self._analysis_page(section)
            if page is not None:
                page._overlay_session_bound = False

        self._imports.invalidate_session()

        def workflow(request):
            dirty = getattr(self, "_project_dirty", None)
            if dirty is not None:
                dirty.begin_restore()
            # The incoming session replaces the old one now, not only on
            # success. A failed restore must never retain the old save target.
            # Revoke old heatmap callbacks before progress pumps Qt events.
            self._heatmap_multi.end_session()
            self._unbind_project_save_target()
            old_restoring = self._restoring_project
            self._restoring_project = True
            token = self._begin_compute_progress("恢复项目", total=0)
            try:
                self._bind_import_progress(
                    self._imports, request,
                    parent=self,
                    title="恢复项目来源",
                    file_count=max(1, len(getattr(doc, "files", ()) or ())),
                    path=str(path),
                    phase="恢复项目来源",
                    token=token,
                )
                self.close_all(force=True)
                self._analysis_restore_pending = set()
                restore = yield from self._restore_project_file_refs(doc, path, pio, request)
                if self._imports.is_valid(request):
                    self._restoring_project = old_restoring
                    failure_details = [
                        f"{item['path']}：{item.get('user_text') or item['detail']}"
                        for item in self._imports.failures
                        if item['request_id'] == request.request_id
                    ]
                    self._open_project_restoring(
                        doc, path, pio, dirty, restore,
                        failure_details=failure_details,
                    )
            finally:
                from PyQt5 import sip
                self._restoring_project = old_restoring
                if not sip.isdeleted(self):
                    if not self._imports.progress_owned(request):
                        self._finish_compute_progress(token=token)
                    if not self._imports.is_valid(request):
                        # An interrupted restore must not retain the prior
                        # project's save target against a partial new session.
                        self._unbind_project_save_target()
                        if self.files:
                            self._note_user_project_mutation()
                if dirty is not None:
                    dirty.end_restore()
            if self._imports.is_valid(request) and restore.rebound_dbc_fids:
                self._note_user_project_mutation()
                self.toast("DBC 绑定已更新，请保存项目以保留此配置。", "info")
            elif self._imports.is_valid(request) and any(
                _LEGACY_PROJECT_DBC_WARNING in self.files[fid].source_metadata.get("warnings", ())
                for fid in restore.fid_map.values()
            ):
                self.toast(_LEGACY_PROJECT_DBC_WARNING, "warning")

        def done(status, value):
            self._project_import_done(status, value)
            if status == "success" and on_restored is not None:
                on_restored()

        return self._imports.submit(workflow, on_done=done)

    def _project_import_done(self, status, value):
        if status == "failed" and isinstance(value, Exception):
            self._show_async_import_error(value)
        elif status == "cancelled" and not self._imports.closing:
            self.statusBar.showMessage("已取消项目恢复")

    def _open_project_restoring(
        self, doc, path, pio, dirty, restore, *, failure_details=(),
    ):
        from PyQt5.QtWidgets import QMessageBox
        from ..view_state import ViewState
        fid_map = restore.fid_map
        missing = list(restore.missing_paths)
        dropped_time = pio.collect_dropped_time_refs(doc.views, fid_map)
        dropped_analysis = pio.collect_dropped_analysis_refs(
            doc.analysis_views, fid_map,
        )
        health = getattr(self, "_project_restore_health", None)
        timebase_notices = list(getattr(restore, "timebase_notices", ()) or ())
        if health is not None:
            health.adopt_restore(
                missing_paths=missing,
                missing_old_fids=restore.missing_old_fids,
                dropped_time_refs=dropped_time,
                dropped_analysis_refs=dropped_analysis,
                timebase_notices=timebase_notices,
                skipped_channel_edits=getattr(restore, "skipped_channel_edits", ()) or (),
                unverified_sources=getattr(restore, "unverified_sources", ()) or (),
                missing_sources=getattr(restore, "missing_sources", ()) or (),
            )
        for notice in timebase_notices:
            self.toast(notice, "warning")

        remapped = pio.remap_view_fids(doc.views, fid_map)
        states = [ViewState.from_dict(v) for v in remapped]
        if not states:
            states = [self.view_manager._make(0)]
        self._drop_unmapped_wwt_records_on_restore(states)
        # Binding → ordinary-channel conversion needs freshly loaded source
        # arrays and the remapped current Custom-X resolver; doing it here
        # keeps pure JSON decoding conservative and finishes before the first
        # active View is projected or plotted.
        self._migrate_legacy_channel_bindings_on_restore(states)
        self.view_manager.views = states
        self.view_manager._split_pairs = {
            int(host): int(src)
            for host, src in (doc.view_manager.get("split_pairs") or {}).items()
            if 0 <= int(host) < len(states) and 0 <= int(src) < len(states)
        }
        active_idx = int(doc.view_manager.get("active", 0))
        self.view_manager.active = max(0, min(active_idx, len(states) - 1))
        self.view_manager._set_active_split_from_pairs()
        self.view_manager.views_changed.emit()

        # Hold this through analysis-view apply AND the Time-view plot so
        # live navigator capture cannot overwrite persisted FFT sources.
        # Project restore applies intent only; numeric results require an
        # explicit Compute click, including for previously computed Views.
        self._opening_project = True
        try:
            # Restore each analysis section's view list (fids remapped to the
            # freshly minted ids). An old project without analysis_views yields
            # an empty remapped dict -> every section keeps its default view.
            from ..project_io import remap_analysis_view_fids
            from ..analysis_view_state import AnalysisViewState
            coord = getattr(self, "_startup_coordinator", None)
            if coord is not None:
                # Drop project-A ready closures; prepared charts may stay.
                coord.invalidate_session()
            remapped = remap_analysis_view_fids(doc.analysis_views, fid_map)
            self._teardown_comparison_display()
            dropped_comparison = False
            for sec, mgr in self.analysis_managers.items():
                block = remapped.get(sec)
                if not block or not block.get("views"):
                    continue
                mgr.views = [AnalysisViewState.from_dict(v) for v in block["views"]]
                mgr.active = min(int(block.get("active", 0)), len(mgr.views) - 1)
                _payload, dropped = self._install_analysis_comparisons(sec, block)
                if dropped:
                    dropped_comparison = True
                mgr.views_changed.emit()
                # Restore structure/params/sources without submitting work.
                mgr.active_changed.emit(mgr.active)
            if dropped_comparison:
                self.toast(
                    "View 对比已结束：目标 View 不在此项目中", "warning",
                )
                self.statusBar.showMessage("View 对比已结束")

            uv = getattr(self, "_ultraview", None)
            uv_warnings = []
            if uv is not None and not getattr(uv, "is_shutdown", False):
                uv_warnings = uv.restore_project_state(
                    getattr(doc, "ultraview", None), project_path=path
                )

            self._active = fid_map.get(doc.active_file)
            # Route the mode through the toolbar's programmatic setter (not
            # chart_stack.set_mode directly): _set_mode checks the matching
            # segment button AND emits mode_changed -> _on_mode_changed, which
            # syncs chart_stack + inspector + toolbar enabled-state together.
            self.toolbar._set_mode(doc.current_mode)

            if health is not None:
                self._drop_skipped_channel_edit_refs(
                    getattr(health, "skipped_channel_edits", ()) or (),
                    health,
                )
            if health is not None and health.degraded:
                from ..project_source_match import UNVERIFIED_SOURCE_REASON

                missing_sources = list(getattr(health, "missing_sources", ()) or ())
                unverified = list(getattr(health, "unverified_sources", ()) or ())
                skipped = list(getattr(health, "skipped_channel_edits", ()) or ())
                other_edits = [
                    item for item in skipped
                    if _skipped_edit_reason(item) != UNVERIFIED_SOURCE_REASON
                ]
                unverified_edits = len(skipped) - len(other_edits)
                cause = "文件缺失" if missing else "来源已不存在"
                lines = []
                if failure_details:
                    lines.append("来源读取失败：\n" + "\n".join(failure_details))
                if missing:
                    lines.append(
                        "以下来源未恢复。若文件已移动，请放回原位置再打开工程。\n" + "\n".join(missing)
                    )
                if missing_sources:
                    lines.append(
                        "文件还在，但其中的来源已不存在：\n"
                        + "\n".join(missing_sources)
                    )
                if unverified:
                    lines.append(
                        "来源对应关系无法确认：\n" + "\n".join(unverified)
                    )
                    bits = []
                    if unverified_edits:
                        bits.append(f"未回放派生通道 {unverified_edits} 条")
                    bits.append(f"未套用采样率设置 {len(unverified)} 处")
                    lines.append("因此" + "，".join(bits) + "。")
                n_analysis = len(health.dropped_analysis_refs)
                if n_analysis:
                    lines.append(
                        f"另有 {n_analysis} 处分析 View/Pane 来源因{cause}已跳过。"
                    )
                n_time = len(health.dropped_time_refs)
                if n_time:
                    lines.append(
                        f"另有 {n_time} 处时域通道引用因{cause}已跳过。"
                    )
                if other_edits:
                    lines.append(f"未能重建的派生通道：{len(other_edits)}")
                n_refs = len(getattr(health, "dropped_channel_edit_refs", ()) or ())
                if n_refs:
                    lines.append(f"另有 {n_refs} 处引用这些通道的 View 项已移除。")
                if unverified and not missing and not missing_sources:
                    lines.append(
                        "再次保存前会提示确认。保存会按当前对应关系写入来源身份。"
                    )
                else:
                    lines.append(
                        "保存会移除未恢复的引用，建议另存为新工程。"
                    )
                QMessageBox.warning(
                    self,
                    "部分文件缺失" if missing else "项目恢复不完整",
                    "\n\n".join(lines),
                )
            elif missing:
                # Defensive: missing paths without a health holder still warn.
                QMessageBox.warning(
                    self, "部分文件缺失",
                    "以下来源未恢复。若文件已移动，请放回原位置再打开工程。\n" + "\n".join(missing),
                )

            if uv_warnings:
                # Coordinator already logged each restore warning (single owner).
                self.toast(
                    f"总览布局有 {len(uv_warnings)} 项无法识别，已按合法值恢复",
                    "warning",
                )

            # The project's files/views are loaded by this point, so the
            # document is "open" regardless of whether the final view render
            # succeeds — record the path BEFORE the render guard so a render
            # hiccup doesn't leave 保存项目 prompting Save-As for an
            # already-open project.
            self._project_path = path
            self._recent_files.record_project(str(path))
            if dirty is not None:
                baseline = self._assemble_project_document(path)
                rebound = restore.rebound_dbc_fids
                if rebound:
                    saved_by_fid = {fid_map.get(ref.fid): ref for ref in doc.files}
                    for ref in baseline.files:
                        if ref.fid in rebound:
                            saved = saved_by_fid[ref.fid]
                            ref.dbc_refs = saved.dbc_refs
                            ref.dbc_excluded_keys = saved.dbc_excluded_keys
                            ref.can_decode_mode = saved.can_decode_mode
                dirty.adopt_restored_session(
                    path=path,
                    digest=pio.canonical_project_digest(baseline),
                )
            self._refresh_project_session_chrome()

            try:
                self._apply_active_view(self.view_manager.active)
            except Exception:
                self.statusBar.showMessage(
                    f"已打开项目: {path.name}（渲染恢复失败）")
                self.toast("恢复渲染失败，请手动点计算", "warning")
                return
        finally:
            self._opening_project = False

        self.statusBar.showMessage(
            f"已打开项目: {path.name}；分析结果未保存，请点击计算")

    def _project_filter_payload(self):
        fp = getattr(getattr(self, "inspector", None), "filter_panel", None)
        if fp is None:
            return None
        return {
            "enabled": bool(fp.is_enabled()),
            "spec": fp.filter_spec().to_dict(),
            "show_original": bool(fp.show_original()),
            "show_filtered": bool(fp.show_filtered()),
        }

    def _restore_project_filter(self, payload):
        fp = getattr(getattr(self, "inspector", None), "filter_panel", None)
        if fp is None:
            return
        if not payload:
            fp.set_enabled(False)
            return
        from ...signal.filters import FilterSpec

        spec = FilterSpec.from_dict(payload.get("spec"))
        label_for_kind = {
            "low": "低通",
            "high": "高通",
            "band": "带通",
            "bandstop": "带阻",
        }.get(spec.kind, "低通")
        fp.set_kind(label_for_kind)
        if spec.kind in ("band", "bandstop"):
            fp.set_band(spec.cutoff_lo, spec.cutoff_hi)
        else:
            fp.set_cutoff(spec.cutoff)
        fp.set_order(spec.order)
        fp.chk_orig.setChecked(bool(payload.get("show_original", True)))
        fp.chk_filt.setChecked(bool(payload.get("show_filtered", True)))
        fp.set_enabled(bool(payload.get("enabled", False)))

    def _project_session_in_restore(self):
        return bool(
            getattr(self, "_restoring_project", False)
            or getattr(self, "_opening_project", False)
        )

    def _unbind_project_save_target(self):
        """Drop both path representations and the saved digest after session end.

        Internal restore must not call this: ``open_project`` reuses
        ``close_all(force=True)`` and then binds the incoming project.
        """
        if self._project_session_in_restore():
            return
        self._project_path = None
        dirty = getattr(self, "_project_dirty", None)
        if dirty is None:
            return
        restore_depth = dirty.restore_depth
        close_teardown = dirty.close_teardown_started
        dirty.clear()
        dirty.restore_depth = restore_depth
        dirty.close_teardown_started = close_teardown

    def _invalidate_session_owned_deferred_work(self):
        """Make in-flight restore/compute/render work fail closed for this session."""
        self._heatmap_multi.end_session()
        self._imports.invalidate_session()
        abort = getattr(self, "_abort_analysis_restore", None)
        if callable(abort):
            abort()
        self._analysis_restore_pending = set()
        gate = getattr(self, "_time_render", None)
        if gate is not None:
            clear = getattr(gate, "clear_pending_switch", None)
            if callable(clear):
                clear()
            if hasattr(gate, "pending_section_view"):
                gate.pending_section_view = None
        coordinator = getattr(self, "_fft_time_coordinator", None)
        if coordinator is not None:
            coordinator.invalidate_all()
        frf_coordinator = getattr(self, "_frf_coordinator", None)
        if frf_coordinator is not None:
            frf_coordinator.invalidate_all()
        jobs = getattr(self, "_analysis_jobs", None)
        if jobs is not None:
            clear_token = getattr(jobs, "clear_progress_token", None)
            if callable(clear_token):
                clear_token("restore")

    def _reset_ultraview_project_state(self):
        uv = getattr(self, "_ultraview", None)
        if uv is None or getattr(uv, "is_shutdown", False):
            return
        reset = getattr(uv, "reset_project_state", None)
        if callable(reset):
            reset()

    def _purge_empty_bound_session_contents(self):
        """Cleanup path when ``close_all`` would early-return on zero files."""
        stack = getattr(self, "chart_stack", None)
        if stack is not None:
            stack.cancel_page_transition("files-closed")
        health = getattr(self, "_project_restore_health", None)
        if health is not None:
            health.clear()
        canvas_time = getattr(self, "canvas_time", None)
        if canvas_time is not None:
            canvas_time.invalidate_envelope_cache("all files closed")
            canvas_time.invalidate_monotonicity_cache()
        for cache in getattr(self, "analysis_caches", {}).values():
            cache.clear()
        for section in list(getattr(self, "analysis_caches", {}) or ()):
            clear_pins = getattr(self, "_clear_analysis_section_pins", None)
            if callable(clear_pins):
                clear_pins(section)
        ctrl = getattr(getattr(self, "_analysis_context", None), "time_range", None)
        if ctrl is not None:
            ctrl.clear_all()
        self._reset_empty_workspace_session()
        reset_plot = getattr(self, "_reset_plot_state", None)
        if callable(reset_plot):
            reset_plot(scope="all")
        refresh_chip = getattr(self, "_refresh_time_axis_provenance_chips", None)
        if callable(refresh_chip):
            refresh_chip()

    def _commit_project_session_end(self):
        """Destructive half of close/new: invalidate, clean owners, unbind."""
        self._invalidate_session_owned_deferred_work()
        teardown_comparison = getattr(self, "_teardown_comparison_display", None)
        if callable(teardown_comparison):
            teardown_comparison()
        if self.files:
            self.close_all(force=True)
        else:
            self._purge_empty_bound_session_contents()
        # ``close_all`` skips UltraView reset when files are already empty.
        self._reset_ultraview_project_state()
        health = getattr(self, "_project_restore_health", None)
        if health is not None:
            health.clear()
        self._unbind_project_save_target()
        self._refresh_project_session_chrome()
        update_info = getattr(self, "_update_info", None)
        if callable(update_info):
            update_info()

    def close_project(self, *, already_confirmed=False, intent="close"):
        """Product close: leave-guard, then end the session and unbind the path.

        ``close_all`` remains the internal source-unload helper used by
        project restore. Only an already-confirmed caller (last-source
        dialog) may skip the leave prompt.
        """
        from .project_dirty import DirtyGuardResult

        if self._project_session_in_restore():
            logger.warning("close_project ignored during project restore")
            return False
        if not already_confirmed:
            result = self.confirm_leave_unsaved_project(intent=intent)
            if result is DirtyGuardResult.CANCELLED:
                return False
        self._commit_project_session_end()
        self.statusBar.showMessage("已关闭项目")
        return True

    def close_all(self, *, force=False):
        stack = getattr(self, "chart_stack", None)
        if stack is not None:
            stack.cancel_page_transition("files-closed")
        health = getattr(self, "_project_restore_health", None)
        uv = getattr(self, "_ultraview", None)
        if not self.files:
            self._heatmap_multi.end_session()
            if not self._restoring_project:
                self._imports.invalidate_session()
            if health is not None:
                health.clear()
            return
        from .analysis_source_scope import collect_source_uses

        fids = list(self.files.keys())
        if not force:
            uses = []
            for fid in fids:
                uses.extend(
                    collect_source_uses(
                        fid,
                        time_views=self.view_manager.views,
                        analysis_managers=self.analysis_managers,
                    )
                )
            if not self._confirm_global_file_close(
                uses, files=fids, close_all=True
            ):
                return
        self._heatmap_multi.end_session()
        if not self._restoring_project:
            self._imports.invalidate_session()
        ctrl = getattr(getattr(self, "_analysis_context", None), "time_range", None)
        if ctrl is not None:
            ctrl.clear_all()
        coord = getattr(self, "_startup_coordinator", None)
        if coord is not None:
            coord.invalidate_session()
        if uv is not None and not getattr(uv, "is_shutdown", False):
            uv.reset_project_state()
        n = len(self.files)
        # Cache invalidation site 2 (close-all variant): wipe everything.
        self.canvas_time.invalidate_envelope_cache("all files closed")
        self.canvas_time.invalidate_monotonicity_cache()
        # Per-section analysis caches: every entry is now stale (close-all
        # variant of the per-fid invalidate in ``_close``).
        for cache in self.analysis_caches.values():
            cache.clear()
        for section in list(self.analysis_caches):
            self._clear_analysis_section_pins(section)
        # FftTimeCoordinator holds in-flight pending contexts that cache.clear()
        # above does NOT touch — drop them too so a fft_time job still running
        # when all files close cannot resurrect a dead-fid result into the
        # just-cleared cache (N1; mirrors _close's per-fid coordinator.invalidate).
        coordinator = getattr(self, "_fft_time_coordinator", None)
        if coordinator is not None:
            coordinator.invalidate_all()
        frf_coordinator = getattr(self, "_frf_coordinator", None)
        if frf_coordinator is not None:
            frf_coordinator.invalidate_all()
        for fid in list(self.files.keys()):
            self._remove_file_from_all_time_views(fid)
            self._remove_file_from_all_analysis_views(fid)
            self._drop_pinned_cursor_identities(fids=(fid,))
            del self.files[fid]
            self.navigator_order.remove_fid(fid)
            self.navigator.remove_file(fid, emit=False)
        self._active = None
        if health is not None:
            health.clear()
        self._refresh_analysis_candidates()
        self._update_info()
        # Empty-files plot_time() often skips the successful-render tail that
        # would otherwise sync record rows. Clear presentation here, not after
        # a successful replot.
        self._sync_record_curve_tree()
        controller = getattr(
            getattr(self, "chart_stack", None), "_pinned_cursors", None,
        )
        if controller is not None:
            controller.clear_all()
        self._reset_empty_workspace_session()
        self._reset_plot_state(scope='all')
        self.statusBar.showMessage("已关闭全部")
        self.toast(f"已关闭全部 {n} 个文件", "info")
        refresh_chip = getattr(self, "_refresh_time_axis_provenance_chips", None)
        if callable(refresh_chip):
            refresh_chip()
