"""Deterministic fixtures for the multichannel heatmap / FRF overlay plan (T0).

Plan: ``docs/analyzer/plans/2026-12-18-multichannel-heatmap-views-and-frf-overlay-plan.md``.

Everything here is pure NumPy (plus an optional pandas ``FileData`` adapter for
GUI tests) and fully deterministic: fixed sample rates, analytic tones and a
fixed random seed.  The *expected* values that tests assert against are
derived from the physics of the construction (tone frequency, shaft order,
transfer gain, delay) and are exported as constants here, never read back
from the analyzer under test.

EPS context: the order cases use the EPS motor speed as the order base; the
vibration channels are generic accelerometer measurements (``Acc_X`` …).
"""
from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np


# --------------------------------------------------------------------------
# Generic channel container
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ChannelSeries:
    """One channel on its own clock.

    ``validity`` (optional) follows MF4 invalidation-bit semantics:
    ``True`` marks a valid sample.  ``values`` are kept untouched for invalid
    samples so a consumer that ignores the mask is detectable.
    """

    name: str
    time: np.ndarray
    values: np.ndarray
    fs: float
    unit: str = ""
    validity: np.ndarray | None = None

    @property
    def start(self) -> float:
        return float(self.time[0])

    @property
    def end(self) -> float:
        return float(self.time[-1])


def uniform_time(fs: float, duration_s: float, start: float = 0.0) -> np.ndarray:
    """``start + k / fs`` for ``k = 0 .. round(fs * duration_s) - 1``."""
    count = int(round(float(fs) * float(duration_s)))
    return float(start) + np.arange(count, dtype=np.float64) / float(fs)


# --------------------------------------------------------------------------
# Time-frequency: two logical sources, both with ``Acc_X``
# --------------------------------------------------------------------------

ACC_DURATION_S = 12.0
SOURCE_A_FS = 4096.0
SOURCE_B_FS = 2048.0
# Different tones per source make a source swap visible in the peak bin.
SOURCE_A_TONE_HZ = 128.0
SOURCE_B_TONE_HZ = 256.0
ACC_AMPLITUDE = 1.0
STAGGER_OFFSET_S = 0.5
TRUNCATE_BY_S = 2.0


def acc_x_series(fs: float, tone_hz: float, *, start: float = 0.0,
                 duration_s: float = ACC_DURATION_S,
                 amplitude: float = ACC_AMPLITUDE) -> ChannelSeries:
    time = uniform_time(fs, duration_s, start)
    # Phase from elapsed time so a staggered copy carries identical samples.
    values = amplitude * np.sin(2.0 * np.pi * tone_hz * (time - start))
    return ChannelSeries("Acc_X", time, values, float(fs), unit="g")


def two_rate_acc_sources() -> dict[str, ChannelSeries]:
    """Source A (4096 Hz, 128 Hz tone) and B (2048 Hz, 256 Hz tone), 12 s each."""
    return {
        "src_a": acc_x_series(SOURCE_A_FS, SOURCE_A_TONE_HZ),
        "src_b": acc_x_series(SOURCE_B_FS, SOURCE_B_TONE_HZ),
    }


EXPECTED_ACC_PEAK_HZ = {"src_a": SOURCE_A_TONE_HZ, "src_b": SOURCE_B_TONE_HZ}


def acc_variants(base: ChannelSeries) -> dict[str, ChannelSeries]:
    """Edge-case copies of ``base`` used by validation baselines.

    - ``staggered``: same length/samples, clock shifted by +0.5 s
    - ``truncated``: last 2 s removed
    - ``duplicate_timestamps``: one sample repeats its predecessor's time
    - ``invalid_bits``: a 0.25 s block flagged invalid (values untouched)
    - ``nonfinite``: three NaN samples and one +inf in the middle
    """
    n = base.time.size
    mid = n // 2

    duplicate = base.time.copy()
    duplicate[mid] = duplicate[mid - 1]

    validity = np.ones(n, dtype=bool)
    block = int(round(0.25 * base.fs))
    validity[mid:mid + block] = False

    nonfinite = base.values.copy()
    nonfinite[[mid - 7, mid, mid + 11]] = np.nan
    nonfinite[mid + 23] = np.inf

    keep = n - int(round(TRUNCATE_BY_S * base.fs))
    return {
        "staggered": replace(base, time=base.time + STAGGER_OFFSET_S),
        "truncated": replace(base, time=base.time[:keep].copy(),
                             values=base.values[:keep].copy()),
        "duplicate_timestamps": replace(base, time=duplicate),
        "invalid_bits": replace(base, validity=validity),
        "nonfinite": replace(base, values=nonfinite),
    }


# --------------------------------------------------------------------------
# Order (COT): constant and variable motor speed
# --------------------------------------------------------------------------

ORDER_DURATION_S = 12.0
ORDER_SIGNAL_FS = 4096.0
ORDER_SECOND_SIGNAL_FS = 2048.0
ORDER_RPM_FS = 100.0
MANUAL_RPM = 1200.0                  # 20 rev/s
ORDER_TONES_HZ = (60.0, 100.0)       # at 20 rev/s -> orders 3 and 5
EXPECTED_CONSTANT_ORDERS = tuple(f / (MANUAL_RPM / 60.0) for f in ORDER_TONES_HZ)
RPM_SHORT_BY_S = 1.0
# Variable speed ramp (EPS motor speed): rpm(t) = RAMP_RPM0 + RAMP_SLOPE * t.
RAMP_RPM0 = 600.0
RAMP_SLOPE_RPM_PER_S = 100.0
VARIABLE_ORDERS = (3.0, 5.0)


def rpm_clock(end_s: float) -> np.ndarray:
    """100 Hz motor-speed clock from 0 to ``end_s`` *inclusive*.

    Including the end point makes the full-length channel cover the last
    vibration sample (``12 - 1/4096`` s), because the product refuses to hold
    the motor-speed endpoint past its coverage.
    """
    return np.arange(int(round(end_s * ORDER_RPM_FS)) + 1, dtype=np.float64) / ORDER_RPM_FS


def ramp_rpm(time) -> np.ndarray:
    return RAMP_RPM0 + RAMP_SLOPE_RPM_PER_S * np.asarray(time, dtype=np.float64)


def ramp_angle_rad(time) -> np.ndarray:
    """Closed-form shaft angle: 2*pi * integral(rpm/60 dt) from t = 0."""
    t = np.asarray(time, dtype=np.float64)
    revs = (RAMP_RPM0 * t + 0.5 * RAMP_SLOPE_RPM_PER_S * t * t) / 60.0
    return 2.0 * np.pi * revs


@dataclass(frozen=True)
class OrderCase:
    signals: dict[str, ChannelSeries]
    rpm: ChannelSeries                  # independently sampled motor speed
    manual_rpm: float | None
    expected_orders: dict[str, float]


def constant_speed_order_case(*, rpm_short_by_s: float = 0.0) -> OrderCase:
    """60 Hz / 100 Hz vibration at a constant 1200 rpm motor speed.

    Expected main orders are 3 and 5 (``f / (rpm / 60)``).  The motor-speed
    channel is sampled at 100 Hz on its own clock; ``rpm_short_by_s=1`` ends
    it one second before the vibration channels (at 11 s).
    """
    signals = {}
    expected = {}
    for tone, order in zip(ORDER_TONES_HZ, EXPECTED_CONSTANT_ORDERS):
        name = f"vib_{int(tone)}hz"
        time = uniform_time(ORDER_SIGNAL_FS, ORDER_DURATION_S)
        signals[name] = ChannelSeries(
            name, time, np.sin(2.0 * np.pi * tone * time), ORDER_SIGNAL_FS, unit="g",
        )
        expected[name] = float(order)
    rpm_time = rpm_clock(ORDER_DURATION_S - rpm_short_by_s)
    rpm = ChannelSeries("n_motor", rpm_time, np.full(rpm_time.size, MANUAL_RPM),
                        ORDER_RPM_FS, unit="rpm")
    return OrderCase(signals, rpm, MANUAL_RPM, expected)


def variable_speed_order_case() -> OrderCase:
    """Order-3 and order-5 content riding a linear motor-speed ramp.

    The two vibration channels use different sample rates (4096 / 2048 Hz),
    so a consumer must align the 100 Hz motor speed onto *each* signal's own
    clock rather than reuse one interpolated vector.
    """
    signals = {}
    expected = {}
    for order, fs in zip(VARIABLE_ORDERS, (ORDER_SIGNAL_FS, ORDER_SECOND_SIGNAL_FS)):
        name = f"vib_order{int(order)}"
        time = uniform_time(fs, ORDER_DURATION_S)
        signals[name] = ChannelSeries(
            name, time, np.sin(order * ramp_angle_rad(time)), fs, unit="g",
        )
        expected[name] = float(order)
    rpm_time = rpm_clock(ORDER_DURATION_S)
    rpm = ChannelSeries("n_motor", rpm_time, ramp_rpm(rpm_time), ORDER_RPM_FS, unit="rpm")
    return OrderCase(signals, rpm, None, expected)


# --------------------------------------------------------------------------
# FRF: one broadband input, several outputs
# --------------------------------------------------------------------------

FRF_SEED = 20261218
FRF_FS = 1024.0
FRF_DURATION_S = 8.0
FRF_T_WIN_S = 1.0            # 1024-sample segments, 15 segments at 50 % overlap
FRF_GAINS = {"resp_2f": 2.0, "resp_half": 0.5}
FRF_DELAY_SAMPLES = 4
FRF_OTHER_FS = 2048.0
FRF_OTHER_RANGE = (2.0, 6.0)
# Bin-centred input tones (integer cycles per 1 s segment) for the
# zero-energy mask case.  A periodic Hann window spreads each onto k-1..k+1.
FRF_TONE_BINS = (40, 120, 300)


@dataclass(frozen=True)
class FrfCase:
    input: ChannelSeries
    outputs: dict[str, ChannelSeries]
    fs: float


def _broadband(fs: float, duration_s: float, seed: int, *, start: float = 0.0) -> ChannelSeries:
    time = uniform_time(fs, duration_s, start)
    rng = np.random.default_rng(seed)
    return ChannelSeries("Hammer_Force", time, rng.standard_normal(time.size), fs, unit="N")


def frf_broadband_case() -> FrfCase:
    """Input F with outputs 2F, 0.5F and a 4-sample delayed copy of F.

    Expected: |H| = 2 / 0.5 with zero phase and unit coherence for the gain
    pairs (H1 and H2 alike); the delayed pair has phase
    ``-360 * f * FRF_DELAY_SAMPLES / fs`` degrees.
    """
    force = _broadband(FRF_FS, FRF_DURATION_S, FRF_SEED)
    outputs = {
        name: replace(force, name=name, values=gain * force.values, unit="g")
        for name, gain in FRF_GAINS.items()
    }
    delayed = np.zeros_like(force.values)
    delayed[FRF_DELAY_SAMPLES:] = force.values[:-FRF_DELAY_SAMPLES]
    outputs["resp_delay"] = replace(force, name="resp_delay", values=delayed, unit="g")
    return FrfCase(force, outputs, FRF_FS)


def frf_noncompliant_outputs(case: FrfCase) -> dict[str, ChannelSeries]:
    """Pairs a consumer must refuse rather than silently fix up.

    - ``short_by_100``: 100 samples shorter than the input (length mismatch)
    - ``one_segment``: only 1.2 s long, below two complete 1 s segments
    """
    force = case.input
    keep = force.time.size - 100
    seg = int(round(1.2 * case.fs))
    return {
        "short_by_100": replace(force, name="short_by_100",
                                time=force.time[:keep].copy(),
                                values=2.0 * force.values[:keep]),
        "one_segment": replace(force, name="one_segment",
                               time=force.time[:seg].copy(),
                               values=2.0 * force.values[:seg]),
    }


def frf_tone_case() -> tuple[FrfCase, np.ndarray]:
    """Bin-centred input tones; returns the case and the expected valid mask.

    With 1 s periodic-Hann segments and nfft = nperseg, each tone occupies
    bins ``k-1, k, k+1`` exactly; every other bin has zero input energy and
    must be reported invalid instead of producing a finite ratio.
    """
    time = uniform_time(FRF_FS, FRF_DURATION_S)
    values = sum(np.sin(2.0 * np.pi * k * time) for k in FRF_TONE_BINS)
    force = ChannelSeries("Hammer_Force", time, values, FRF_FS, unit="N")
    case = FrfCase(force, {"resp_2f": replace(force, name="resp_2f",
                                              values=2.0 * values, unit="g")}, FRF_FS)
    nperseg = int(round(FRF_FS * FRF_T_WIN_S))
    valid = np.zeros(nperseg // 2 + 1, dtype=bool)
    for k in FRF_TONE_BINS:
        valid[k - 1:k + 2] = True
    return case, valid


def frf_other_grid_case() -> FrfCase:
    """2048 Hz pair covering 2..6 s: different frequency grid and coverage."""
    lo, hi = FRF_OTHER_RANGE
    force = _broadband(FRF_OTHER_FS, hi - lo, FRF_SEED + 1, start=lo)
    return FrfCase(force, {"resp_2f": replace(force, name="resp_2f",
                                              values=2.0 * force.values, unit="g")},
                   FRF_OTHER_FS)


# --------------------------------------------------------------------------
# GUI adapter
# --------------------------------------------------------------------------


def register_series_file(win, fid: str, series: list[ChannelSeries]):
    """Register equal-clock ``series`` as one CSV-like ``FileData`` on ``win``.

    All series must share one time vector (a logical source has one clock in
    the tabular path).  Returns the ``FileData``.
    """
    import pandas as pd

    from mf4_analyzer.io.file_data import FileData

    clock = series[0].time
    for item in series[1:]:
        if item.time.shape != clock.shape or not np.array_equal(item.time, clock):
            raise ValueError("register_series_file needs one shared clock per source")
    frame = {"time": clock}
    frame.update({item.name: item.values for item in series})
    df = pd.DataFrame(frame)
    channels = list(df.columns)
    units = {"time": "s", **{item.name: item.unit for item in series}}
    fd = FileData(f"{fid}.csv", df, channels, units)
    win.files[fid] = fd
    return fd


__all__ = [name for name in dir() if not name.startswith("_")]
