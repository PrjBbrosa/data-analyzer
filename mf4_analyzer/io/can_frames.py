"""Retained-frame accounting for the CANoe ASC frame-list reader.

BLF is read into numpy columns (``can_columns``) and charges the budget
there; the ASC reader grows its own columns frame by frame and charges them
here (``asc_can_format._retained_frame_bytes``).
"""

_LABEL = "CAN retained frames"


class _CanFrameBudget:
    """One retained-frame peak, reused when ASC discards a fast-path prefix.

    ``admit`` is called once per frame with the running total. A reserve per
    frame cost about a tenth of a large ASC read, so totals that stay inside
    the headroom left after the last charge are only remembered; the frame
    that would cross it first charges what was remembered, then is charged
    alone, so a refusal names the same frame, label and requested bytes as a
    per-frame charge. Readers call :meth:`flush` before handing the frames on.
    The frame loops make no other reservations, so the headroom stays valid.
    """

    def __init__(self):
        from .import_limits import get_import_budget

        self.budget = get_import_budget()
        self.peak_bytes = 0
        self._pending = 0
        self._ceiling = 0

    def admit(self, total_bytes):
        if total_bytes <= self._ceiling:
            if total_bytes > self._pending:
                self._pending = total_bytes
            return
        self.flush()
        self.budget.reserve(max(0, total_bytes - self.peak_bytes), label=_LABEL)
        self.peak_bytes = max(self.peak_bytes, total_bytes)
        self._pending = self.peak_bytes
        self._ceiling = self.peak_bytes + max(
            0, self.budget.limits.max_memory_bytes - self.budget.used_bytes)

    def flush(self):
        """Charge the remembered total, so ``used_bytes`` covers every admitted frame."""
        if self._pending > self.peak_bytes:
            self.budget.reserve(self._pending - self.peak_bytes, label=_LABEL)
            self.peak_bytes = self._pending
