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
        self._clock = None
        self._editable_rate = 1000.
        self.setRange(1., 1e6)
        self.setValue(1000.)
        self.setSuffix(" Hz")

    def sampling_rate(self):
        return self._clock.fs if self._clock is not None else self.value()

    def show_clock(self, clock):
        if clock == self._clock:
            return False
        with QSignalBlocker(self):
            if self._clock is None:
                self._editable_rate = self.value()
            self._clock = clock
            self.setReadOnly(clock is not None)
            if clock is None:
                self.setSpecialValueText("")
                self.setToolTip("")
                self.setRange(1., 1e6)
                self.setValue(self._editable_rate)
            else:
                # A fixed range also prevents preset projection overwriting the
                # source. specialValueText replaces the suffix on invalid input.
                value = clock.fs if clock.fs is not None else 0.
                self.setRange(value, value)
                self.setSpecialValueText(clock_text(clock))
                self.setToolTip("按该通道时间戳计算" if clock.fs is not None else clock.reason)
        return True
