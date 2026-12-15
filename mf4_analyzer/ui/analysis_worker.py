"""Generic analysis compute worker (QObject; move-to-QThread pattern).

Mirrors the contract of the retired ``FFTTimeWorker`` (now the
``do_fft_time`` / ``do_order_time`` job closures) but
takes an opaque ``job`` callable so Order / FFT-vs-Time / future analyses
share one worker class. The job receives the worker itself, so it can
emit ``progress`` and poll ``cancelled()`` as its cancel token.
"""
from __future__ import annotations

import logging

from PyQt5.QtCore import QObject, pyqtSignal, pyqtSlot


logger = logging.getLogger(__name__)


class AnalysisJobSkipped(ValueError):
    """An expected refusal during preflight or background validation."""


class AnalysisComputeWorker(QObject):
    progress = pyqtSignal(int, int)
    finished = pyqtSignal(object)
    failed = pyqtSignal(str)
    skipped = pyqtSignal(str)

    def __init__(self, job):
        """``job(worker) -> result``; raise to land in ``failed``."""
        super().__init__()
        self._job = job
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def cancelled(self) -> bool:
        return self._cancelled

    # A real meta-slot, so QThread.started invokes it directly.  An
    # undecorated method goes through PyQt's slot proxy, whose single
    # process-wide "last sender" two parallel workers corrupt: it is left
    # on a QThread that deleteLater frees, and the next sender() call
    # outside a slot segfaults.
    @pyqtSlot()
    def run(self):
        try:
            result = self._job(self)
        except AnalysisJobSkipped as exc:
            self.skipped.emit(str(exc))
        except Exception as exc:
            logger.exception("analysis compute job failed")
            self.failed.emit(str(exc))
        else:
            self.finished.emit(result)
