"""Frames of the last CAN log scan, kept for the decode of the same file.

Opening a CAN log reads it twice: ``scan_can_log`` for the DBC choice, then
``load_can_log`` for the decode. Both usually reach the same resident reader
process, so the frames of the first read can serve the second one
(spec 2026-12-29 D3).

Only the resident reader's request loop creates a :class:`CanScanCache`. In
every other process, and in a resident reader outside the two calls above,
:func:`offer` and :func:`take` do nothing and the file is read as before.
"""
from __future__ import annotations

from contextlib import contextmanager
import logging
from pathlib import Path
import time

from . import import_limits

logger = logging.getLogger(__name__)

#: How long the frames wait for the decode, counted from the scan.
KEEP_SECONDS = 120.0
MAX_KEPT_BYTES = 512 * 1024**2

_SCAN = "scan_can_log"
_DECODE = "load_can_log"
# Requests that belong to the DBC choice between the scan and the decode.
_KEEPING = frozenset({_DECODE, "probe_can_summary", "read_dbc_digests"})

# The cache serving the current request, if that is a scan or a decode.
_serving = None


class CanScanCache:
    """At most one log's frames, keyed by its resolved path and source snapshot."""

    def __init__(self, *, min_available_bytes, clock=time.monotonic):
        self._min_available = int(min_available_bytes)
        self._clock = clock
        self._request_key = None
        self._key = None
        self._columns = None
        self._charged = 0
        self._until = 0.0

    @property
    def held_bytes(self) -> int:
        return 0 if self._columns is None else self._columns.nbytes

    def drop(self, reason):
        if self._columns is None:
            return False
        logger.debug("CAN scan frames dropped: %s", reason)
        self._key = self._columns = None
        self._charged = 0
        return True

    def expire(self) -> bool:
        """Drop frames that waited too long; ``True`` when memory was given back."""
        return self._clock() >= self._until and self.drop("expired")

    @contextmanager
    def request(self, method, path, snapshot):
        """Serve one request. Frames outlive it only if it completes."""
        global _serving
        key = (Path(path).resolve(), tuple(snapshot))
        self.expire()
        if method not in _KEEPING or key != self._key:
            self.drop(f"request {method}")
        self._request_key = key
        _serving = self if method in (_SCAN, _DECODE) else None
        completed = False
        try:
            yield
            completed = True
        finally:
            _serving = None
            self._request_key = None
            if not completed or method == _DECODE:
                self.drop(f"end of {method}")
            else:
                self._drop_if_memory_is_short()

    def _drop_if_memory_is_short(self):
        if self._columns is None:
            return
        # The frames are allocated, so this is what is left besides them.
        available = import_limits._available_memory_bytes()
        if available is None or available < self._min_available:
            self.drop(f"{available} bytes of memory available")

    def _serves(self, path):
        return self._request_key is not None and Path(path).resolve() == self._request_key[0]

    def _offer(self, path, columns, charged_bytes):
        if not self._serves(path) or columns.nbytes > MAX_KEPT_BYTES:
            return
        self._key = self._request_key
        self._columns = columns
        self._charged = int(charged_bytes)
        self._until = self._clock() + KEEP_SECONDS
        # Also here, so that a scan which goes on to probe DBCs does not do so
        # with the frames in memory when there is little of it.
        self._drop_if_memory_is_short()

    def _take(self, path):
        self.expire()
        if self._columns is None or not self._serves(path) or self._key != self._request_key:
            return None
        taken = self._columns, self._charged
        self.drop("taken by the decode")
        return taken


def offer(path, columns, charged_bytes):
    """Keep a finished scan's ``columns`` if this process serves a decode later.

    ``charged_bytes`` is what the read charged to the import budget.
    """
    if _serving is not None:
        _serving._offer(path, columns, charged_bytes)


def take(path):
    """``(columns, charged_bytes)`` of the scan of ``path``, or ``None``. Works once."""
    return None if _serving is None else _serving._take(path)
