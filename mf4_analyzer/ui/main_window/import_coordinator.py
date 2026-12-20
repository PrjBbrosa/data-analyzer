"""Serial GUI continuations around the Qt-neutral subprocess import broker.

Only the supervisor runs in QThread. Generator steps, dialogs and registration
run on the owning GUI thread. No waiting or event-loop pumping is used here.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, replace
from functools import partial
import logging
import os
from pathlib import Path
from threading import Event
from time import monotonic
from uuid import uuid4
from weakref import ref

from PyQt5 import sip
from PyQt5.QtGui import QGuiApplication
from PyQt5.QtCore import QCoreApplication, QObject, QThread, QTimer, pyqtSignal, pyqtSlot

from ...ui_kit.import_progress_dialog import (
    KIND_CANCELLED,
    KIND_CANCELLING,
    KIND_FAILED,
    KIND_HANDOFF,
    KIND_PARTIAL,
    KIND_READING,
    KIND_STAGE,
    KIND_SUCCESS,
    KIND_WAITING,
    KIND_WAITING_USER,
    build_import_progress_snapshot,
)

logger = logging.getLogger(__name__)


def run_import(method, path, **kwargs):
    # Keep optional parser imports out of GUI module initialization.
    from ...io.import_process import run_import as supervised_import
    return supervised_import(method, path, **kwargs)


_default_broker = run_import


@dataclass(frozen=True)
class ImportCall:
    method: str
    path: object
    kwargs: dict = field(default_factory=dict)
    phase: str = '读取数据'
    transform: object = None
    multirate_available: bool = False
    local: object = None
    blf_limits: object = None
    preflight_error: object = None
    recover_resource: object = None
    memory_estimate: object = None
    validate_attempt: object = None


@dataclass(frozen=True)
class ImportSummary:
    loaded_files: int
    failed_files: int
    skipped_files: int


@dataclass
class ImportRequest:
    request_id: str
    generation: int
    target: object
    factory: object
    cancel_event: Event = field(default_factory=Event)
    workflow: object = None
    on_done: object = None
    progress_callback: object = None
    terminal: bool = False
    path: str = ""
    loaded_files: int = 0
    failed_files: int = 0
    skipped_files: int = 0
    limits: object = None
    attached_fids: list = field(default_factory=list)
    source_snapshot: object = None
    source_path: str = ""
    worker_request_id: str = ""
    explicit_native: bool = False
    allow_head_hdf_attempt: bool = False
    allow_import_attempt: bool = False
    automatic_limits: bool = False
    target_view_ref: ref | None = None
    # Ordinary files are released as each one settles. None denotes a
    # shared DBC decision that belongs to the entire ordered batch.
    open_keys: dict = field(default_factory=dict)


class _Supervisor(QThread):
    progress = pyqtSignal(object)

    def __init__(self, broker, call, request, *, head_hdf_attempt=None,
                 import_attempt=None, estimate_for=None):
        super().__init__()
        self.broker = broker
        self.call = call
        self.request = request
        self.value = None
        self.error = None
        self.limits = request.limits
        self.head_hdf_attempt = head_hdf_attempt
        self.import_attempt = import_attempt
        self.estimate_for = estimate_for

    def report(self, *args):
        self.progress.emit(args)

    def run(self):
        try:
            if self.call.local is not None:
                if not self.request.cancel_event.is_set():
                    self.value = self.call.local(cancel_check=self.request.cancel_event.is_set)
                return
            if self.limits is None:
                from ...io.import_limits import default_limits
                self.limits = default_limits()
            if self.import_attempt is not None:
                budget = {
                    "import_attempt": self.import_attempt,
                    "expected_snapshot": self.request.source_snapshot,
                    "attempt_validate": self.call.validate_attempt,
                    "attempt_transform": (partial(self.call.transform, self.call.path)
                                          if self.call.transform is not None else None),
                }
            elif self.head_hdf_attempt is not None:
                budget = {
                    "head_hdf_attempt": self.head_hdf_attempt,
                    "expected_snapshot": self.request.source_snapshot,
                }
            elif self.estimate_for is not None:
                memory = min(self.limits.max_memory_bytes, 256 * 1024**2)
                budget = {"limits": replace(self.limits, max_memory_bytes=memory,
                                             max_output_bytes=min(memory // 2, 1024**2),
                                             timeout_seconds=min(self.limits.timeout_seconds, 45))}
            else:
                # Only the request baseline goes back through _RunRelay.
                budget = {"limits": self.call.blf_limits or self.limits}
            self.value = self.broker(
                self.call.method, self.call.path, kwargs=self.call.kwargs,
                cancel_check=self.request.cancel_event.is_set,
                progress_callback=self.report, **budget,
            )
            if (self.import_attempt is None and self.call.transform is not None
                    and not self.request.cancel_event.is_set()):
                start = monotonic()
                self.value = self.call.transform(self.call.path, self.value)
                if os.environ.get("TRACELAB_IMPORT_TIMINGS") == "1":
                    logger.info("Import timing gui_request=%s prepare_file_data_ms=%.1f",
                                self.request.request_id, (monotonic() - start) * 1000)
        except Exception as exc:
            # Transport exceptions retain their type/code/stage and traceback.
            logger.exception('Import request=%s path=%s method=%s code=%s stage=%s failed',
                             self.request.request_id, self.call.path, self.call.method,
                             getattr(exc, 'code', 'internal_error'), getattr(exc, 'stage', 'broker'))
            self.error = exc


class _RunRelay(QObject):
    """Retain context explicitly; never inspect a deleted QObject.sender()."""
    def __init__(self, owner, request, thread):
        super().__init__(owner)
        self.owner = owner
        self.request = request
        self.thread = thread

    @pyqtSlot(object)
    def progress(self, args):
        if self.owner.is_valid(self.request) and self.request.progress_callback:
            self.request.progress_callback(*args)

    @pyqtSlot()
    def finished(self):
        owner, request, thread = self.owner, self.request, self.thread
        value, error, call = thread.value, thread.error, thread.call
        if thread.estimate_for is None:
            request.limits = thread.limits
        thread.value = thread.error = None
        owner._thread = None
        owner._relay = None
        thread.deleteLater()
        self.deleteLater()
        if thread.estimate_for is not None:
            pending_call, pending_error = thread.estimate_for
            # Mark an unavailable estimate as resolved so a refusal cannot loop.
            call = replace(pending_call, memory_estimate=value if error is None and value else {})
            owner._last_call = call
            owner._advance(request, error=pending_error, retry_call=call)
        else:
            owner._advance(request, value, error, retry_call=call,
                           attempted_once=thread.head_hdf_attempt is not None or thread.import_attempt is not None,
                           memory_attempted=thread.import_attempt is not None)


class ImportCoordinator(QObject):
    finished = pyqtSignal(str, str, object)
    drained = pyqtSignal()

    def __init__(self, host, *, broker=None):
        # Application ownership keeps the supervisor alive if a parent window
        # destroys its child tab without delivering that child's closeEvent.
        super().__init__(QCoreApplication.instance())
        # The application must not retain the host through this coordinator:
        # close() alone does not delete a Python-owned QWidget, and a strong
        # back-reference would prevent its GC/destruction cleanup indefinitely.
        self._host_ref = ref(host)
        host.destroyed.connect(self._host_destroyed)
        self.broker = broker or run_import
        self.generation = 0
        self.closing = False
        self._queue = deque()
        self._active = None
        self._thread = None
        self._relay = None
        self._last_call = None
        self.failures = deque(maxlen=20)
        self.progress_dialog = None
        self.progress_log = []
        self._progress = None
        self._target_timer = QTimer(self)
        self._target_timer.setInterval(100)
        self._target_timer.timeout.connect(self._check_target)
        self._target_timer.start()
        # One timer for the active import. Elapsed text is not a second progress policy.
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(1000)
        self._progress_timer.timeout.connect(self._on_progress_tick)
        self._progress_show_timer = QTimer(self)
        self._progress_show_timer.setSingleShot(True)
        self._progress_show_timer.setInterval(250)
        self._progress_show_timer.timeout.connect(self._show_progress_dialog)
        self._prewarm = None
        self._prewarm_mdf = True
        self._prewarm_family = None
        # Follow-up plan T7: a second idle child, CAN-preloaded, armed when a
        # CAN scan or probe starts and claimed only by the decode after it.
        self._can_decode_prewarm = None
        self._prewarm_timer = QTimer(self)
        self._prewarm_timer.setSingleShot(True)
        self._prewarm_timer.setInterval(750)
        self._prewarm_timer.timeout.connect(self._start_prewarm)

    def enable_prewarm(self):
        """Host shown: create the idle reader once, then arm it on every show."""
        if self.closing:
            return
        if self._prewarm is None:
            if (self.broker is not _default_broker
                    or QGuiApplication.platformName() in {"offscreen", "minimal"}):
                return
            self._install_idle_readers()
        self._prewarm_timer.start()

    def _install_idle_readers(self):
        """Create both idle-reader slots; ``enable_prewarm`` decides whether to."""
        from ...io.import_process import CAN_DECODE_CLAIM_WAIT_SECONDS, MdfImportPrewarm

        self._prewarm = MdfImportPrewarm()
        self._can_decode_prewarm = MdfImportPrewarm(
            claim_wait_seconds=CAN_DECODE_CLAIM_WAIT_SECONDS)

    def _idle_readers(self):
        return tuple(reader for reader in (self._prewarm, self._can_decode_prewarm)
                     if reader is not None)

    def release_idle_reader(self):
        """Host hidden: drop a preparing or ready idle child now.

        A child an import already claimed belongs to that import and finishes
        with it; ``discard`` cannot reach it. Showing the host again, or the
        next open, prepares a new one.
        """
        self._prewarm_timer.stop()
        for reader in self._idle_readers():
            reader.discard()

    def _arm_can_decode_reader(self):
        """A CAN scan or probe started: warm the decode child alongside it.

        Same visibility rules as the idle reader. ``start`` is a no-op while
        one is already preparing or ready, so this adds at most one child.
        """
        reader = self._can_decode_prewarm
        host = self.host
        if (reader is not None and host is not None and host.isVisible()
                and not host.isMinimized() and not self.closing):
            reader.start(preload_mdf=False, preload_can=True)

    def _start_prewarm(self):
        host = self.host
        if (self._prewarm is not None and host is not None and host.isVisible()
                and not host.isMinimized() and not self.closing and not self.busy):
            self._prewarm.start(preload_mdf=self._prewarm_mdf, preload_family=self._prewarm_family)

    def prepare_open(self):
        """Use time spent picking or dragging a file to prepare the reader."""
        self._start_prewarm()


    @pyqtSlot()
    def _host_destroyed(self):
        self._host_ref = None
        self.shutdown()
        if not self.busy:
            self.deleteLater()

    @property
    def host(self):
        host = self._host_ref() if self._host_ref is not None else None
        return host if host is not None and not sip.isdeleted(host) else None

    @property
    def busy(self):
        return (self._active is not None or bool(self._queue) or self._thread is not None
                or (self.closing and any(reader.running for reader in self._idle_readers())))

    def capture_target(self):
        host = self.host
        if host is None or not hasattr(host, 'chart_stack'):
            return None
        section = host.chart_stack.current_mode()
        if section == 'time':
            resolved = host._focused_time_view_state()
            return ('time', resolved[1].view_id, 0) if resolved else None
        if section in host.analysis_managers:
            focus = host._comparison().focused(section)
            if focus is not None:
                return (section, focus[0], focus[1])
        resolved = host._active_analysis_view_state(section)
        if resolved is None:
            return None
        page = host._analysis_page(section)
        return (section, resolved[2].view_id, page.focused_index() if page else 0)

    def target_state(self, target):
        host = self.host
        if target is None or host is None:
            return None
        section, view_id, pane = target
        manager = (host.view_manager if section == 'time'
                   else host.analysis_managers.get(section))
        if manager is None:
            return None
        for index, state in enumerate(manager.views):
            if state.view_id == view_id:
                if section != 'time' and not 0 <= pane < len(state.panes):
                    return None
                return index, state
        return None

    def transfer_target(self, old_view, new_view):
        """Move pending imports only when an in-place replacement keeps the slot."""
        for request in (self._active, *self._queue):
            if (request is not None and request.target_view_ref is not None
                    and request.target_view_ref() is old_view):
                section, _view_id, pane = request.target
                request.target = (section, new_view.view_id, pane)
                request.target_view_ref = ref(new_view)

    def is_valid(self, request):
        if (self.host is None or self.closing or request.cancel_event.is_set()
                or request.generation != self.generation):
            return False
        if request.target is None:
            return True
        resolved = self.target_state(request.target)
        return (resolved is not None and request.target_view_ref is not None
                and request.target_view_ref() is resolved[1])

    def _check_target(self):
        if self.closing and not self.busy:
            self._target_timer.stop()
            self._start_next()
            return
        if self._active is not None and not self.is_valid(self._active):
            self._active.cancel_event.set()

    def pending_open_owners(self, target):
        """Only live requests for this exact View and pane can coalesce."""
        owners = {}
        if target is None:
            return owners
        for request in (self._active, *self._queue):
            if (request is not None and request.open_keys and not request.terminal
                    and request.target == target and self.is_valid(request)):
                owners.update(dict.fromkeys(request.open_keys.values(), request.request_id))
        return owners

    def submit(self, factory, *, target=None, on_done=None, progress_callback=None, open_keys=None,
               limits=None, explicit_native=False, allow_head_hdf_attempt=False, allow_import_attempt=False):
        if self.closing or self.host is None:
            raise RuntimeError('Import coordinator is closing')
        request = ImportRequest(
            uuid4().hex, self.generation, target, factory,
            on_done=on_done, progress_callback=progress_callback, limits=limits,
            open_keys=open_keys or {},
            explicit_native=bool(explicit_native), automatic_limits=limits is None,
            allow_head_hdf_attempt=bool(allow_head_hdf_attempt and limits is None),
            allow_import_attempt=bool(allow_import_attempt and limits is None),
        )
        # A queued import belongs to the View at submission. UltraView can
        # preserve its ID across a reset that retires the original object.
        if target is not None:
            resolved = self.target_state(target)
            if resolved is not None:
                request.target_view_ref = ref(resolved[1])
        self._queue.append(request)
        QTimer.singleShot(0, self._start_next)
        return request.request_id

    def _start_next(self):
        if self._active is not None or self._thread is not None:
            return
        if not self._queue:
            if self.busy:
                return
            if self.closing:
                self._target_timer.stop()
            elif self._prewarm is not None and not self._prewarm.running:
                self._prewarm_timer.stop()
                self._start_prewarm()
            self.drained.emit()
            if self.host is None:
                self.deleteLater()
            return
        request = self._active = self._queue.popleft()
        self._advance(request)

    def _advance(self, request, value=None, error=None, *, retry_call=None,
                 attempted_once=False, memory_attempted=False):
        if not self.is_valid(request):
            self._finish(request, 'cancelled', None)
            return
        try:
            if error is not None and getattr(error, 'code', '') == 'timeout' and not memory_attempted:
                self.record_failure(request, error, count_file=False)
                limits = self._choose_timeout_retry(request)
                if limits is None:
                    request.cancel_event.set()
                if not self.is_valid(request):
                    self._finish(request, 'cancelled', None)
                    return
                request.limits = limits
                if retry_call.blf_limits is not None:
                    retry_call = replace(retry_call, blf_limits=replace(
                        retry_call.blf_limits, timeout_seconds=limits.timeout_seconds))
                self._start_call(request, retry_call)
                return
            if (error is not None and getattr(error, 'code', '') == 'resource_limit'
                    and not (retry_call is not None and retry_call.recover_resource is not None
                             and retry_call.recover_resource(error))):
                from ...io.import_limits import (
                    ImportMemoryDecision, import_memory_calibration,
                )

                format_key = None if attempted_once else self._memory_attempt_format(request, retry_call, error)
                calibration = import_memory_calibration(format_key) if format_key is not None else None
                if (calibration is not None and retry_call.memory_estimate is None
                        and format_key not in {"blf", "canoe_asc"}):
                    self._start_call(
                        request, ImportCall("estimate_import_memory", retry_call.path,
                                            {"read_method": retry_call.method, **retry_call.kwargs},
                                            phase="估算导入内存"),
                        estimate_for=(retry_call, error),
                    )
                    return
                decision = None
                if calibration is not None:
                    decision = self._memory_attempt_decision(retry_call, error, request, format_key)
                elif format_key is not None:
                    decision = ImportMemoryDecision.unsupported()
                selected_call, attempt = self._choose_resource_retry(
                    request, retry_call, error, format_key, decision, close_only=attempted_once,
                )
                if not self.is_valid(request):
                    self._finish(request, 'cancelled', None)
                    return
                self.resume_after_user_wait(request)
                if selected_call is not None:
                    if format_key is None and attempt is not None:
                        self._start_call(request, selected_call, head_hdf_attempt=attempt)
                    else:
                        self._start_call(request, selected_call, import_attempt=attempt)
                    return
                try:
                    error.resource_dialog_presented = True
                except (AttributeError, TypeError):
                    pass
            if request.workflow is None:
                request.workflow = request.factory(request)
                call = next(request.workflow)
            elif error is not None:
                call = request.workflow.throw(error)
            else:
                call = request.workflow.send(value)
            if not isinstance(call, ImportCall):
                raise TypeError('Import workflows must yield ImportCall')
            # A modal choice may have processed a session change/cancellation.
            if not self.is_valid(request):
                self._finish(request, 'cancelled', None)
                return
            if request.allow_head_hdf_attempt and (
                call.method == "load_hdf" or (retry_call is not None and retry_call.method == "load_hdf")
            ):
                # A new HDF and the next file each enter with a fresh default.
                request.limits = None
            self._start_call(request, call)
        except StopIteration as done:
            status = 'success'
            if not self.is_valid(request):
                status = 'cancelled'
            elif request.failed_files:
                status = 'partial' if request.loaded_files else 'failed'
            elif request.skipped_files and not request.loaded_files:
                status = 'cancelled'
            summary = ImportSummary(request.loaded_files, request.failed_files,
                                    request.skipped_files)
            self._finish(request, status, done.value if done.value is not None else summary)
        except Exception as exc:
            logger.exception('GUI import continuation failed: %s', request.request_id)
            self.record_failure(request, exc)
            self._finish(request, 'failed', exc)

    def _start_call(self, request, call, *, head_hdf_attempt=None,
                    import_attempt=None, estimate_for=None):
        if self._thread is not None:
            logger.error(
                'Import request=%s refused a new worker before the previous one was reaped',
                request.request_id,
            )
            return
        request.path = str(call.path)
        request.worker_request_id = uuid4().hex
        self._last_call = call
        self.note_call_started(request, call)
        broker = self.broker
        if call.local is None:
            request.source_path = request.path
            if head_hdf_attempt is None and import_attempt is None and estimate_for is None:
                request.source_snapshot = self._capture_source_snapshot(call.path)
            if call.preflight_error is not None and import_attempt is None:
                from ...io.import_limits import default_limits, parse_resource_envelope
                from ...io.import_process import ImportProcessError

                refusal = call.preflight_error
                error = ImportProcessError(
                    "resource_limit", str(refusal), stage=getattr(refusal, "stage", ""),
                    resource=parse_resource_envelope(refusal.to_envelope()),
                    source=request.source_snapshot,
                )
                if request.limits is None:
                    request.limits = default_limits()
                QTimer.singleShot(0, partial(self._advance, request, error=error, retry_call=call))
                return
            if broker is _default_broker:
                broker = partial(broker, diagnostic_id=request.request_id)
            broker = self._broker_with_prewarm(call, broker)
        thread = self._thread = _Supervisor(broker, call, request, head_hdf_attempt=head_hdf_attempt,
                                            import_attempt=import_attempt, estimate_for=estimate_for)
        relay = self._relay = _RunRelay(self, request, thread)
        thread.progress.connect(relay.progress)
        thread.finished.connect(relay.finished)
        thread.start()

    def _broker_with_prewarm(self, call, broker):
        if self._prewarm is not None:
            # Project restore keeps its own cold entry. An ordinary call may
            # claim the idle child when that child already accepts the method;
            # otherwise the claim aborts the unused child and parses on demand.
            if not getattr(self.host, "_restoring_project", False):
                from ...io.import_process import MDF_IMPORT_METHODS, PRELOAD_FAMILY_BY_METHOD

                self._prewarm_mdf = call.method in MDF_IMPORT_METHODS
                self._prewarm_family = PRELOAD_FAMILY_BY_METHOD.get(call.method)
                reader = self._prewarm
                if self._can_decode_prewarm is not None:
                    if call.method == "load_can_log":
                        reader = self._can_decode_prewarm
                    elif call.method in {"scan_can_log", "probe_can_summary"}:
                        self._arm_can_decode_reader()
                broker = partial(broker, prewarm=reader)
            else:
                for reader in self._idle_readers():
                    reader.discard()
        return broker

    def _choose_timeout_retry(self, request):
        """The previous process is already reaped; only an explicit choice retries."""
        from PyQt5.QtWidgets import QMessageBox
        from ...ui_kit.message_box_buttons import fit_message_box_buttons_to_text

        current = request.limits.timeout_seconds
        extended = current * 2
        box = QMessageBox(self.host)
        box.setWindowTitle("导入超时")
        box.setIcon(QMessageBox.Warning)
        box.setText(f"本次读取已超过 {current:g} 秒。")
        box.setInformativeText(
            f"可将本次导入限时延长到 {extended:g} 秒，再重试当前文件。"
            "取消不会新增来源。"
        )
        retry = box.addButton("延长并重试", QMessageBox.AcceptRole)
        cancel = box.addButton("取消导入", QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        fit_message_box_buttons_to_text(box)
        self.note_user_wait(request, "等待确认是否延长并重试")
        box.exec_()
        accepted = box.clickedButton() is retry
        box.deleteLater()
        if accepted:
            self.resume_after_user_wait(request)
        return replace(request.limits, timeout_seconds=extended) if accepted else None

    def record_failure(self, request, exc, *, count_file=True):
        if count_file and getattr(exc, 'code', '') != 'cancelled':
            request.failed_files += 1
        logger.error('Import request=%s path=%s format=%s code=%s stage=%s: %s',
                     request.request_id, request.path, Path(request.path).suffix.lower(),
                     getattr(exc, 'code', 'internal_error'), getattr(exc, 'stage', 'gui'),
                     exc, exc_info=(type(exc), exc, exc.__traceback__))
        entry = {
            'path': request.path,
            'request_id': request.request_id,
            'code': getattr(exc, 'code', 'internal_error'),
            'stage': getattr(exc, 'stage', 'gui'),
            'detail': str(exc),
        }
        if entry['code'] == 'resource_limit':
            from ...io.import_limits import resource_user_text
            entry['user_text'] = resource_user_text(
                exc, can_log_decode=self._last_call_decodes_can(),
                blf_limits=self._last_call.blf_limits if self._last_call else None)
        self.failures.append(entry)

    def _capture_source_snapshot(self, path):
        from ...io.import_process import source_snapshot

        try:
            return tuple(source_snapshot(path))
        except OSError:
            return None

    def _can_retry_source(self, request, call) -> bool:
        if self._thread is not None or call is None:
            return False
        if not self.is_valid(request):
            return False
        if request.target is not None and self.target_state(request.target) is None:
            return False
        if request.source_path and str(call.path) != str(request.source_path):
            return False
        current = self._capture_source_snapshot(call.path)
        return current is not None and current == request.source_snapshot

    def accept_resource_recheck(self, request, call) -> bool:
        """One explicit recheck. The fresh ``default_limits()`` object is the budget."""
        if not self._can_retry_source(request, call):
            return False
        from ...io.import_limits import default_limits

        request.limits = default_limits()
        return True

    def _head_hdf_decision(self, request, error):
        from ...io.import_limits import resource_recheck_allowed
        from ...io.import_process import assess_head_hdf_attempt

        if (not request.allow_head_hdf_attempt or request.limits is None
                or self._last_call is None or self._last_call.method != "load_hdf"
                or str(self._last_call.path) != request.source_path
                or not resource_recheck_allowed(error)):
            return None
        if (getattr(error, "source", None) is None
                or tuple(error.source) != tuple(request.source_snapshot or ())):
            from ...io.import_limits import HeadHdfAttemptDecision
            return HeadHdfAttemptDecision(None, None, None, "无法核对本次估算对应的源文件。")
        return assess_head_hdf_attempt(error.resource, request.limits)

    def _memory_attempt_format(self, request, call, error):
        from ...io.import_limits import import_memory_format

        if (not request.allow_import_attempt or request.limits is None
                or not self._can_retry_source(request, call)
                or getattr(error, "source", None) is None
                or tuple(error.source) != tuple(request.source_snapshot or ())):
            return None
        facts = getattr(error, "resource", None)
        if (facts is None or not facts.recheck_allowed or not facts.numbers_available
                or facts.requested <= facts.limit):
            return None
        format_key = import_memory_format(call.method, call.path)
        if format_key in {"blf", "canoe_asc"} and call.validate_attempt is None:
            return None
        return format_key

    def _memory_attempt_decision(self, call, error, request, format_key, *, refreshed_limits=None):
        from ...io.import_process import assess_import_memory_attempt

        limits = request.limits
        if call.preflight_error is not None or call.blf_limits is not None:
            # Use the one-file budget but never carry the ordinary BLF queue
            # guard into a separately monitored attempt or the next file.
            ordinary = (refreshed_limits.max_memory_bytes if refreshed_limits is not None
                        else error.resource.limit)
            limits = replace(request.limits, max_memory_bytes=ordinary, max_output_bytes=ordinary // 2)
        return assess_import_memory_attempt(call.memory_estimate, limits, format_key=format_key,
                                            minimum_ledger=error.resource.requested)

    def _choose_resource_retry(self, request, call, error, format_key, decision, *, close_only):
        """Return a single dispatch choice. A recheck never grants consent."""
        from ...io.import_limits import ACTION_ATTEMPT_ONCE, ACTION_RECHECK_RETRY, BlfDecodeLimits

        refreshed = None
        while self.is_valid(request):
            action = self._present_resource_dialog(
                request, error, close_only=close_only, memory_decision=decision,
                refreshed_limits=refreshed,
            )
            if close_only or not self.is_valid(request):
                break
            if action == ACTION_ATTEMPT_ONCE:
                if not self._can_retry_source(request, call):
                    self._present_resource_dialog(
                        request, error, close_only=True, retry_note="源文件已更改或不可用，请重新打开。",
                    )
                    break
                if format_key is None:
                    current = self._head_hdf_decision(request, error)
                elif (decision.attempt is not None
                      and self._memory_attempt_format(request, call, error) == format_key):
                    current = self._memory_attempt_decision(
                        call, error, request, format_key, refreshed_limits=refreshed,
                    )
                else:
                    break
                if current is not None and current.attempt is not None:
                    return call, current.attempt
                note = (current.user_text() if current is not None
                        else "当前无法确认本次尝试所需的内存余量。")
                self._present_resource_dialog(
                    request, error, close_only=True, retry_note=note,
                    memory_decision=current if format_key is not None else None,
                    refreshed_limits=refreshed,
                )
                break
            if action != ACTION_RECHECK_RETRY or not self.accept_resource_recheck(request, call):
                break
            staged = decision is not None and decision.start_required_bytes is not None
            if staged and self._memory_attempt_format(request, call, error) != format_key:
                break
            refreshed = request.limits
            required = error.resource.requested
            automatic_blf = (call.blf_limits is not None or (
                call.preflight_error is not None and request.automatic_limits
                and Path(call.path).suffix.lower() == ".blf"))
            if automatic_blf:
                needed = call.blf_limits.needed_bytes if call.blf_limits is not None else required
                refreshed = BlfDecodeLimits.current(request.limits, needed_bytes=needed)
                # The child's ledger refusal can exceed the original probe.
                required = max(needed, required or 0)
            if ((staged or automatic_blf or call.preflight_error is not None)
                    and refreshed.max_memory_bytes < required):
                if staged:
                    decision = self._memory_attempt_decision(
                        call, error, request, format_key, refreshed_limits=refreshed,
                    )
                    continue
                self._present_resource_dialog(
                    request, error, close_only=True, retry_note="重新检查后可用额度仍然不足，未再次解码。",
                )
                break
            if automatic_blf:
                call = replace(call, blf_limits=replace(refreshed, needed_bytes=required))
            return replace(call, preflight_error=None), None
        return None, None

    def _last_call_decodes_can(self) -> bool:
        """True when the refused call was a CAN log decode (follow-up plan T5)."""
        return self._last_call is not None and self._last_call.method == "load_can_log"

    def _present_resource_dialog(self, request, error, *, close_only=False,
                                 retry_note="", memory_decision=None, refreshed_limits=None):
        from ...io.import_limits import (
            ACTION_ATTEMPT_ONCE,
            ACTION_CLOSE,
            ACTION_RECHECK_RETRY,
            resource_action_ids,
            resource_technical_detail,
            resource_user_text,
        )
        from ...ui_kit.message_dialog import build_import_resource_dialog

        actions = resource_action_ids(error)
        detail = resource_technical_detail(
            error,
            stage=getattr(error, "stage", "") or "",
            detail=getattr(error, "detail", "") or "",
            request_id=getattr(error, "request_id", "") or request.worker_request_id,
        )
        staged = memory_decision is not None and memory_decision.start_required_bytes is not None
        options = {}
        if memory_decision is not None and (staged or memory_decision.attempt is not None
                                            or refreshed_limits is not None or close_only):
            limit = (refreshed_limits.max_memory_bytes if refreshed_limits is not None
                     else error.resource.limit)
            job = "按所选 DBC 解码" if self._last_call_decodes_can() else "读取此文件"
            text = f"{job}超过当前导入预算（{max(1, limit // 1024**2):,} MiB）。"
            reason = memory_decision.reason or "达到启动要求，可选择仅本次尝试打开。"
            lines = [f"本次判断：{reason}", f"当前导入预算：{limit:,} bytes"]
            for label, amount in (("当前可用内存", memory_decision.available),
                                  ("启动底线", memory_decision.start_required_bytes),
                                  ("完整估算", memory_decision.required)):
                if amount is not None:
                    lines.append(f"{label}：{amount:,} bytes")
            detail = "\n".join([*lines, "原始拒绝记录", detail])
        else:
            text = resource_user_text(
                error, multirate_available=bool(self._last_call and self._last_call.multirate_available),
                can_log_decode=self._last_call_decodes_can(),
                blf_limits=self._last_call.blf_limits if self._last_call else None,
                attempt_ruled_out=memory_decision is not None and memory_decision.attempt_ruled_out,
            )
        if close_only:
            actions = tuple(action for action in actions if action != ACTION_RECHECK_RETRY)
        else:
            decision = memory_decision or self._head_hdf_decision(request, error)
            if decision is not None:
                text = f"{Path(request.path).name}\n{text}\n{decision.user_text()}"
                if staged or decision.attempt is not None:
                    actions += (ACTION_ATTEMPT_ONCE,)
                    if decision.attempt is None:
                        options["attempt_enabled"] = False
                    elif memory_decision is not None:
                        text += "\n仅对当前文件临时提高额度。读取期间电脑可能变慢，内存不足时会停止导入。"
                        if staged and decision.available < decision.required:
                            text += "\n当前可用内存低于完整估算，尝试可能中途停止。"
        if retry_note:
            text = f"{text}\n{retry_note}"
        self.note_user_wait(request, "等待处理导入错误")
        dialog = build_import_resource_dialog(
            self.host, text=text, detail=detail, action_ids=actions, **options,
        )
        dialog.exec_()
        result = dialog.message_result
        action = ACTION_CLOSE if result is None or not result.action_id else result.action_id
        dialog.deleteLater()
        return action

    def _finish(self, request, status, value):
        if request.terminal:
            return
        request.terminal = True
        try:
            # The generator's finally already ran on the success path. Publish
            # the one terminal snapshot while the dialog and status token still
            # exist, then dismiss. Dismiss blocks signals so close is not cancel.
            self.publish_terminal(request, status)
        except Exception:
            logger.exception('Import progress terminal failed: %s', request.request_id)
        try:
            self.dismiss_progress(request)
            if request.workflow is not None:
                request.workflow.close()
            if request.on_done is not None and self.host is not None:
                request.on_done(status, value)
        except Exception:
            logger.exception('Import cleanup failed: %s', request.request_id)
        finally:
            self.dismiss_progress(request)
            # Retry/continuation has settled and the supervisor has drained.
            # A completed call may hold a bound window method and CAN frames;
            # diagnostic history must retain only the bounded facts above.
            self._last_call = None
            # No decode follows a finished request (success, failure, a
            # cancelled DBC dialog); an unclaimed CAN child is dropped now.
            if self._can_decode_prewarm is not None:
                self._can_decode_prewarm.discard()
            request.workflow = None
            request.factory = None
            request.open_keys.clear()
            request.on_done = None
            request.progress_callback = None
            self._active = None
            self.finished.emit(request.request_id, status, value)
            QTimer.singleShot(0, self._start_next)

    def cancel(self):
        if self._active is not None:
            self._active.cancel_event.set()
        for request in self._queue:
            request.cancel_event.set()
        if self._can_decode_prewarm is not None:
            self._can_decode_prewarm.discard()

    def invalidate_session(self):
        self.generation += 1
        self.cancel()
        if self._prewarm is not None:
            self._prewarm.discard()

    def shutdown(self):
        self.closing = True
        self._prewarm_timer.stop()
        for reader in self._idle_readers():
            reader.close()
        self._progress_timer.stop()
        self._progress_show_timer.stop()
        self.invalidate_session()
        if not self.busy:
            self._target_timer.stop()
            return True
        return False

    def reopen(self):
        """Allow new imports after a deferred close, keeping old requests retired."""
        if not self.closing or self.busy or self.host is None:
            return
        self.closing = False
        self._target_timer.start()
        if self._prewarm is not None:
            # shutdown permanently closed both slots, including the CAN reader.
            self._install_idle_readers()
            self._prewarm_timer.start()

    @property
    def current_progress(self):
        session = self._progress
        return None if session is None else session.last

    def progress_owned(self, request) -> bool:
        session = self._progress
        return session is not None and session.request_id == request.request_id

    def open_progress(
        self, request, dialog, *, status_sink=None, finish_status=None,
        title, file_count, path="", phase="读取数据",
    ):
        """Own the elapsed timer and the one snapshot for this request."""
        if self._progress is not None and self._progress.request_id != request.request_id:
            self.dismiss_progress()
        external = request.progress_callback
        request.progress_callback = partial(self._on_broker_progress, request)
        name = Path(str(path)).name if path else ""
        self._progress = _ProgressSession(
            request_id=request.request_id,
            status_sink=status_sink,
            finish_status=finish_status,
            external=external,
            started=monotonic(),
            title=str(title or "导入文件"),
            index=1 if file_count else 0,
            total=max(0, int(file_count)),
            path=str(path or ""),
            file_name=name,
            phase=str(phase or "读取数据"),
            kind=KIND_WAITING,
            stage_fraction=None,
            message="",
            loaded=0,
            failed=0,
            terminal_sent=False,
            last=None,
        )
        self.progress_dialog = dialog
        self._push_current()
        self._progress_timer.start()
        # Only an independent progress window waits out the show delay.
        # Ordinary imports render on the status bar and must not arm it.
        if dialog is not None:
            self._progress_show_timer.start()
        else:
            self._progress_show_timer.stop()

    def cancel_progress(self, request_id) -> bool:
        """Cancel the active session only when ``request_id`` still owns it.

        A status-bar button bound to an older request cannot cancel a later
        one. The current request still cancels itself and anything queued
        behind it, which is the existing cancel scope.
        """
        session = self._progress
        if (
            session is None
            or session.terminal_sent
            or session.request_id != request_id
        ):
            return False
        active = self._active
        if active is not None and active.request_id != request_id:
            return False
        self.on_progress_cancel()
        return True

    def _show_progress_dialog(self):
        session = self._progress
        request = self._active
        dialog = self.progress_dialog
        if (session is not None and not session.terminal_sent
                and request is not None and self.is_valid(request)
                and request.request_id == session.request_id
                and dialog is not None and not sip.isdeleted(dialog)
                and not dialog.isVisible()):
            self._progress_show_timer.stop()
            dialog.show()

    def note_handoff(self, request, phase):
        session = self._editable(request)
        if session is not None:
            session.phase = phase
            session.kind = KIND_HANDOFF
            session.stage_fraction = None
            session.message = ""
            self._push_current()

    def note_file(self, request, *, index, total, path, phase):
        session = self._editable(request)
        if session is None:
            return
        session.index = int(index)
        session.total = int(total)
        session.path = str(path)
        session.file_name = Path(str(path)).name or session.file_name
        session.phase = str(phase or session.phase or "读取数据")
        session.kind = KIND_WAITING
        session.stage_fraction = None
        session.message = ""
        self._push_current()

    def note_call_started(self, request, call):
        session = self._editable(request)
        if session is None or session.kind == KIND_WAITING_USER:
            return
        session.path = str(call.path)
        session.file_name = Path(str(call.path)).name or session.file_name
        session.phase = str(getattr(call, "phase", "") or session.phase or "读取数据")
        session.kind = KIND_READING
        session.stage_fraction = None
        self._push_current()

    def note_user_wait(self, request, message, *, show_progress=True):
        session = self._editable(request)
        if session is None:
            return
        session.kind = KIND_WAITING_USER
        session.message = str(message or "等待处理")
        session.stage_fraction = None
        self._push_current()
        if show_progress:
            self._show_progress_dialog()

    def resume_after_user_wait(self, request):
        session = self._editable(request)
        if session is None or session.kind != KIND_WAITING_USER:
            return
        session.kind = KIND_READING
        session.message = ""
        session.stage_fraction = None
        self._push_current()

    def on_progress_cancel(self):
        session = self._progress
        if session is not None and not session.terminal_sent and session.kind != KIND_CANCELLING:
            session.kind = KIND_CANCELLING
            session.message = ""
            session.stage_fraction = None
            self._push_current()
        self.cancel()

    def publish_terminal(self, request, status):
        session = self._progress
        if session is None or session.request_id != request.request_id or session.terminal_sent:
            return
        session.terminal_sent = True
        self._progress_timer.stop()
        self._progress_show_timer.stop()
        session.kind = {
            "success": KIND_SUCCESS,
            "partial": KIND_PARTIAL,
            "failed": KIND_FAILED,
            "cancelled": KIND_CANCELLED,
        }.get(status, KIND_FAILED)
        session.loaded = int(request.loaded_files)
        session.failed = int(request.failed_files)
        session.stage_fraction = 1.0 if session.kind == KIND_SUCCESS else None
        session.message = ""
        self._push_current()

    def dismiss_progress(self, request=None):
        session = self._progress
        if session is None:
            return
        if request is not None and session.request_id != request.request_id:
            return
        self._progress_timer.stop()
        self._progress_show_timer.stop()
        dialog = self.progress_dialog
        finish = session.finish_status
        self._progress = None
        self.progress_dialog = None
        if dialog is not None:
            try:
                if not sip.isdeleted(dialog):
                    dialog.dismiss()
            except RuntimeError:
                pass
        if finish is not None and self.host is not None:
            finish()

    def _editable(self, request):
        session = self._progress
        if session is None or session.terminal_sent or session.request_id != request.request_id:
            return None
        if session.kind == KIND_CANCELLING:
            return None
        return session

    def _on_broker_progress(self, request, fraction, phase):
        session = self._progress
        if session is None or session.terminal_sent or session.request_id != request.request_id:
            return
        if session.kind in (KIND_CANCELLING, KIND_WAITING_USER):
            external = session.external
            if external is not None:
                external(fraction, phase)
            return
        try:
            value = float(fraction)
        except (TypeError, ValueError):
            value = -1.0
        if value != value:
            value = -1.0
        session.phase = str(phase or session.phase or "读取数据")
        if value < 0:
            session.kind = KIND_READING
            session.stage_fraction = None
        elif value >= 1.0:
            # Broker 1.0 is the read/handoff boundary, not a committed import.
            session.kind = KIND_HANDOFF
            session.stage_fraction = None
        else:
            session.kind = KIND_STAGE
            session.stage_fraction = value
        self._push_current()
        if session.external is not None:
            session.external(fraction, phase)

    def _on_progress_tick(self):
        session = self._progress
        if session is None or session.terminal_sent:
            self._progress_timer.stop()
            return
        self._push_current()

    def _push_current(self):
        session = self._progress
        if session is None:
            return
        snapshot = build_import_progress_snapshot(
            kind=session.kind,
            title=session.title,
            file_name=session.file_name or "导入文件",
            full_path=session.path,
            index=session.index,
            total=session.total,
            phase=session.phase,
            elapsed_s=max(0.0, monotonic() - session.started),
            stage_fraction=session.stage_fraction,
            loaded=session.loaded,
            failed=session.failed,
            message=session.message,
        )
        previous = session.last
        session.last = snapshot
        if _progress_snapshot_changed(previous, snapshot):
            self.progress_log.append(snapshot)
            if len(self.progress_log) > 200:
                del self.progress_log[:-200]
        dialog = self.progress_dialog
        if dialog is not None:
            try:
                if sip.isdeleted(dialog):
                    self.progress_dialog = None
                else:
                    dialog.apply_snapshot(snapshot)
            except RuntimeError:
                self.progress_dialog = None
        if session.status_sink is not None and self.host is not None:
            session.status_sink(snapshot)


def _progress_snapshot_changed(previous, snapshot) -> bool:
    if previous is None:
        return True
    return (
        previous.kind != snapshot.kind
        or previous.phase != snapshot.phase
        or previous.index != snapshot.index
        or previous.bar_current != snapshot.bar_current
        or previous.bar_total != snapshot.bar_total
        or previous.indeterminate != snapshot.indeterminate
        or         previous.terminal != snapshot.terminal
        or previous.file_name != snapshot.file_name
    )


@dataclass
class _ProgressSession:
    request_id: str
    status_sink: object
    finish_status: object
    external: object
    started: float
    title: str
    index: int
    total: int
    path: str
    file_name: str
    phase: str
    kind: str
    stage_fraction: object
    message: str
    loaded: int
    failed: int
    terminal_sent: bool
    last: object
