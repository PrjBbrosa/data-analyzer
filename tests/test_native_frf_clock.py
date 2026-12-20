"""A shared acquisition clock is required to preserve phase under stamp jitter."""
import numpy as np
import pytest

from mf4_analyzer.analysis_signal_prepare import prepare_native_frf_pair
from mf4_analyzer.batch_compute import prepare_frf_task
from mf4_analyzer.io.file_data import FileData
from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore
from mf4_analyzer.signal.frf import FrfParams, compute_frf


def recording(*, phase=0., noise=False):
    k = np.arange(16001)
    t = 3.25 + k / 500 + (k % 2) * .0003
    x = np.sin(2*np.pi*40*k/500)
    y = 2*np.sin(2*np.pi*40*k/500 + phase)
    if noise:
        x = np.random.default_rng(1234).normal(size=k.size)
        y = x + .4*np.roll(x, 1)
    store = NativeSignalStore.build(
        "shared", [AxisSpec("a", "a", "time", "s", t),
                   AxisSpec("b", "b", "time", "s", t + .0008)],
        [ChannelSpec(0, 1, "x", "a", x, unit="Nm"),
         ChannelSpec(0, 2, "y", "a", y, unit="Nm"),
         ChannelSpec(1, 1, "other", "b", y, unit="Nm"),
         ChannelSpec(0, 3, "bad", "a", y, unit="Nm", validity=k == 1)],
    )
    return FileData.from_native_store("shared.mf4", store)


@pytest.mark.parametrize("phase", [0., -np.pi/4])
@pytest.mark.parametrize("estimator", ["h1", "h2"])
def test_native_same_clock_preserves_phase_and_gain(phase, estimator):
    fd = recording(phase=phase)
    pair = prepare_native_frf_pair(fd, "x", fd, "y")
    assert pair.status == "ready", pair.reason
    assert pair.method == "record_mean_rebuild"
    assert pair.left.source_fs is None and pair.left.target_fs == 500.
    assert pair.left.time is pair.right.time
    assert not pair.alignment_facts["resampled"]
    result = compute_frf(
        pair.left.values, pair.right.values, input_time=pair.left.time, output_time=pair.right.time,
        fs=pair.left.target_fs, params=FrfParams(estimator=estimator, nfft_mode="manual", nfft=1000),
    )
    i, = np.flatnonzero(result.frequencies == 40.)
    assert abs(result.transfer[i]) == pytest.approx(2., abs=1e-6)
    assert np.angle(result.transfer[i], deg=True) == pytest.approx(np.degrees(phase), abs=.01)
    assert result.coherence[i] == pytest.approx(1., abs=1e-6)


def test_native_frf_does_not_confuse_independent_clocks_or_invalid_values():
    fd = recording()
    for materialize in (False, True):
        for align in (False, True):
            pair = prepare_native_frf_pair(fd, "x", fd, "other", materialize=materialize, align_then_compute=align)
            assert pair.status == "unsupported" and "无法确认相位" in pair.reason
    assert "失效" in prepare_native_frf_pair(fd, "x", fd, "bad").reason
    assert prepare_native_frf_pair(fd, "x", fd, "y", byte_limit=64).status == "rejected"
    assert prepare_native_frf_pair(fd, "x", fd, "y", cancel_check=lambda: True).status == "cancelled"


def test_native_frf_selects_actual_records_before_reconstruction():
    fd = recording()
    # The requested stop is before the delayed record (index 5001).
    span = (3.254, 13.2521)
    desc, real = [prepare_native_frf_pair(fd, "x", fd, "bad", requested_range=span,
                                        materialize=flag) for flag in (False, True)]
    assert desc.status == real.status == "ready", real.reason
    assert desc.left.time is None and desc.right.values is None
    assert desc.left.output_count == real.left.values.size == 4999
    assert desc.left.effective_range == real.left.effective_range == (3.254, 13.25)
    assert desc.alignment_facts["cache_policy"] == real.alignment_facts["cache_policy"]
    task = prepare_frf_task(fd, "x", "bad", {"time_range": span})
    assert task.fs == pytest.approx(500.)
    assert task.input_time is task.output_time and not task.input_time.flags.writeable
    np.testing.assert_array_equal(task.input_time, real.left.time)


def test_native_rebuilt_broadband_matches_scipy():
    from scipy.signal import coherence, csd, welch

    fd = recording(noise=True)
    pair = prepare_native_frf_pair(fd, "x", fd, "y")
    assert pair.status == "ready", pair.reason
    x, y = (fd.native_store.channel(name).raw for name in ("x", "y"))
    args = dict(fs=500., window="hann", nperseg=1000, noverlap=500)
    _, pxx = welch(x, **args)
    _, pxy = csd(x, y, **args)
    _, coh = coherence(x, y, **args)
    r = compute_frf(pair.left.values, pair.right.values, fs=pair.left.target_fs,
                    input_time=pair.left.time, output_time=pair.right.time,
                    params=FrfParams(nfft_mode="manual", nfft=1000))
    np.testing.assert_allclose(r.transfer, pxy/pxx, atol=1e-10)
    np.testing.assert_allclose(r.coherence, coh, atol=1e-10)


def test_shared_clock_single_selection_and_budget_release(monkeypatch):
    from mf4_analyzer import analysis_signal_prepare as prep
    from mf4_analyzer import native_analysis_clock as clocks
    from mf4_analyzer.io.import_limits import ImportBudget, ImportLimits

    fd = recording()
    budget = ImportBudget(ImportLimits(max_memory_bytes=2**20, max_output_bytes=1))
    selected = []
    describe = clocks.describe_native_axis

    def watch_selection(*args, **kwargs):
        selected.append(kwargs["axis_id"])
        return describe(*args, **kwargs)

    monkeypatch.setattr(clocks, "describe_native_axis", watch_selection)
    pair = prepare_native_frf_pair(fd, "x", fd, "y", resource_budget=budget)
    assert selected == ["a"]
    assert pair.bytes_charged == pair.left.time.nbytes
    assert budget.analysis_request_outstanding() == 0

    def refuse_grid(*args):
        assert budget.analysis_request_outstanding() == pair.peak_bytes
        raise ValueError("grid refused")

    monkeypatch.setattr(prep, "rebuild_native_time_axis", refuse_grid)
    failed = prepare_native_frf_pair(fd, "x", fd, "y", resource_budget=budget)
    assert failed.reason == "grid refused"
    assert budget.analysis_request_outstanding() == 0
