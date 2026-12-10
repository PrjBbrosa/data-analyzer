"""Retained-frame accounting for the CANoe ASC frame-list reader.

BLF is read into numpy columns (``can_columns``) and charges the budget
there; ASC still builds ``(timestamp, id, payload)`` tuples before converting
them to columns, and charges them here.
"""


class _CanFrameBudget:
    """One retained-frame peak, reused when ASC discards a fast-path prefix."""

    def __init__(self):
        from .import_limits import get_import_budget

        self.budget = get_import_budget()
        self.peak_bytes = 0

    def admit(self, total_bytes):
        self.budget.reserve(max(0, total_bytes - self.peak_bytes), label="CAN retained frames")
        self.peak_bytes = max(self.peak_bytes, total_bytes)
