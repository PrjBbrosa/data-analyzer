"""Sampling-rate field shared by the three signal inspectors."""
from PyQt5.QtCore import QSignalBlocker

from ..widgets.compact_spinbox import CompactDoubleSpinBox


def clock_text(clock):
    if clock.fs is None:
        if clock.quality == "short":
            return "单点通道" if "单点通道" in clock.reason else "选区样本不足"
        if "断档" in clock.reason or "间隙" in clock.reason:
            return "含记录断档"
        if "复位" in clock.reason or "分段" in clock.reason:
            return "时间轴分段"
        if "非时间轴" in clock.reason:
            return "非时间轴"
        return "时间戳无效" if "时间戳" in clock.reason else "采样率未知"
    prefix = "约 " if clock.method == "record_mean_rebuild" else ""
    rate = f"{clock.fs:.2f}".rstrip("0").rstrip(".") if 1 <= clock.fs < 1e6 else f"{clock.fs:.6g}"
    return f"{prefix}{rate} Hz"


class SamplingRateField(CompactDoubleSpinBox):
    """Keep display precision separate from the measured rate used by previews."""

    def __init__(self):
        super().__init__()
        self._projection = None
        self._table_selection = None
        self._editable_rate = 1000.
        self._exact_rate = None
        self.setRange(1., 1e6)
        self.setValue(1000.)
        self.setSuffix(" Hz")

    def sampling_rate(self):
        if self._projection is not None:
            return self._projection[0]
        if self._table_selection is not None and self.value() == self._editable_rate:
            return self._table_selection[1]
        if self._exact_rate is not None and self.value() == self._exact_rate[0]:
            return self._exact_rate[1]
        return self.value()

    def set_rate(self, rate):
        """Show ``rate`` without losing the digits the field cannot display."""
        with QSignalBlocker(self):
            self.setValue(rate)
        # A read-only projection clamps the value. It has its own rate.
        fits = abs(self.value() - rate) <= 10. ** -self.decimals()
        self._exact_rate = (self.value(), rate) if fits else None

    def show_table_rate(self, sources, rate):
        """Refresh the editable FFT default only when its source changes."""
        selection = (tuple(sources), rate)
        if self._table_selection == selection:
            return False
        self._project(None)
        with QSignalBlocker(self):
            self.setValue(rate)
        self._editable_rate = self.value()
        self._table_selection = selection
        return True

    def show_clock(self, clock):
        if clock is None:
            return self._project(None)
        hint = "按该通道时间戳计算" if clock.fs is not None else clock.reason
        return self._project((clock.fs, clock_text(clock), hint))

    def show_rate_summary(self, label, tooltip):
        """A mixed or unknown selection has no single numerical Fs."""
        return self._project((None, label, tooltip))

    def _project(self, projection):
        self._table_selection = None
        if projection == self._projection:
            return False
        with QSignalBlocker(self):
            if self._projection is None:
                self._editable_rate = self.value()
            self._projection = projection
            self.setReadOnly(projection is not None)
            if projection is None:
                self.setSpecialValueText("")
                self.setToolTip("")
                self.setRange(1., 1e6)
                self.setValue(self._editable_rate)
            else:
                # A fixed range also prevents preset projection overwriting the
                # source. specialValueText replaces the suffix on invalid input.
                fs, label, tooltip = projection
                value = fs if fs is not None else 0.
                self.setRange(value, value)
                self.setSpecialValueText(label)
                self.setToolTip(tooltip)
        return True
