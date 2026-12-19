"""Project heatmap ledger progress into the shared, preemptible status slot."""
from functools import partial

from PyQt5.QtCore import QObject, Qt
from PyQt5.QtWidgets import QToolButton


class HeatmapRunStatus(QObject):
    """Only the task owning the visible bar may wire its cancel action."""

    def __init__(self, window, controller):
        super().__init__(controller)
        self._window = window
        self._controller = controller
        self._token = None
        self._bound = None
        self._cancel = None
        self.details = QToolButton(window.statusBar)
        self.details.setObjectName("heatmapRunDetails")
        self.details.setAutoRaise(True)
        self.details.setFocusPolicy(Qt.StrongFocus)
        self.details.hide()
        # Immediately after hints, plot risk and progress, before Help/version.
        window.statusBar.insertPermanentWidget(3, self.details)
        window.statusBar.layout().setAlignment(self.details, Qt.AlignVCenter)
        self.details.clicked.connect(self._open_details)
        self._panel_buttons = {
            "fft_time": window.inspector.fft_time_ctx.btn_run_details,
            "order": window.inspector.order_ctx.btn_run_details,
        }
        for section, button in self._panel_buttons.items():
            button.clicked.connect(partial(self._open_panel_details, section))
        controller.run_updated.connect(self.refresh)
        window.chart_stack.mode_changed.connect(self.refresh)
        window._compute_progress.started.connect(self._disarm)
        # The host clears its progress token only after finish() returns.
        window._compute_progress.stopped.connect(self.refresh, Qt.QueuedConnection)

    def _open_panel_details(self, section):
        self._controller.show_run_status(section)

    def _open_details(self):
        if self._bound is not None:
            self._controller.show_run_status(*self._bound)

    def _disarm(self):
        if self._cancel is not None:
            self._window._compute_progress.cancel_requested.disconnect(self._cancel)
            self._cancel = None
        self._token = self._bound = None
        self.details.hide()

    def _release(self):
        token = self._token
        self._disarm()
        if token is not None:
            self._window._finish_compute_progress(token=token)

    def refresh(self):
        window = self._window
        current = window.chart_stack.current_mode()
        section = current
        run = self._controller.run(current)
        for candidate, button in self._panel_buttons.items():
            other = self._controller.run(candidate)
            button.setVisible(other is not None and not other.is_complete)
            # While outside both sections, keep an ongoing task reachable.
            if run is None and other is not None and not other.is_complete:
                section, run = candidate, other
        if run is None:
            self._release()
            return
        if (window._active_compute_progress_token is not self._token
                or window._import_progress_token is not None
                or window._restore_progress_token() is not None):
            self._disarm()
            return
        identity = (section, run.run_id)
        if self._bound != identity or (run.is_complete and self._token is not None):
            self._release()
        summary = self._controller.summary_text(section, run)
        if run.is_complete:
            self.details.setText(f"{summary}  ·  查看详情")
        else:
            # The first prepare phase establishes that a worker is needed.
            # Synchronous all-hit submissions never show a progress bar.
            if not any(run.phase(key) in ("preparing", "computing") for key in run.targets):
                return
            label = "时频图" if section == "fft_time" else "阶次图"
            text = f"正在计算{label} {run.settled_count + 1}/{run.total}"
            if self._token is None:
                self._token = window._begin_compute_progress(
                    text, total=run.total, process_events=False,
                )
                self._cancel = partial(self._controller.cancel_run, *identity)
                window._compute_progress.cancel_requested.connect(self._cancel)
                window._compute_progress.show_cancel_action("取消", enabled=True)
            window._compute_progress.set_progress(
                run.settled_count, run.total, label=text, show_percent=False,
            )
            window._commit_compute_progress_layout()
            self.details.setText("查看详情")
        self._bound = identity
        self.details.setToolTip(summary)
        self.details.show()
