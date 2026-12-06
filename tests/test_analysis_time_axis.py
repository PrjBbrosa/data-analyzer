"""Analysis time preparation must never alter the imported time axis."""
import numpy as np
import pytest

from mf4_analyzer.analysis_time_axis import prepare_analysis_time_axis


_ANALYSIS_TIME_AXIS_IMPORT_TIMEOUT_S = 30


def test_rebuild_preserves_source_and_absolute_selection_origin():
    original = np.array([12.0, 12.009, 12.02, 12.029, 12.04])
    before = original.copy()
    axis, fs, facts = prepare_analysis_time_axis(original, 100.0)
    np.testing.assert_array_equal(original, before)
    np.testing.assert_allclose(axis, 12 + np.arange(5) / 100)
    assert not np.shares_memory(axis, original)
    assert fs == pytest.approx(100)
    assert facts['scope'] == 'analysis'
    assert facts['reason'] == 'auto_nonuniform'
    assert facts['relative_jitter'] == pytest.approx(.1)


@pytest.mark.parametrize('axis', [[], [17.0], [17, 17.01, 17.02]])
def test_short_or_uniform_axis_is_not_rebuilt(axis):
    result, fs, facts = prepare_analysis_time_axis(axis, 100)
    np.testing.assert_array_equal(result, axis)
    assert fs == 100
    assert facts is None


@pytest.mark.parametrize('axis', [[0, np.nan], [0, np.inf], [[0, 1]]])
def test_invalid_time_rejected_without_hiding_it(axis):
    with pytest.raises(ValueError):
        prepare_analysis_time_axis(axis, 100)


def test_explicit_rate_is_analysis_only_and_keeps_origin():
    axis, fs, facts = prepare_analysis_time_axis([4, 4.01, 4.02], 100, target_fs=200)
    np.testing.assert_allclose(axis, [4, 4.005, 4.01])
    assert fs == 200
    assert facts['reason'] == 'manual'


def test_neutral_preparation_imports_without_gui():
    import subprocess
    import sys
    command = [
        sys.executable, '-c',
        'import sys; import mf4_analyzer.analysis_time_axis; '
        'assert not any(k.startswith(("PyQt5", "mf4_analyzer.ui")) for k in sys.modules)',
    ]
    try:
        subprocess.run(
            command,
            text=True,
            capture_output=True,
            check=True,
            timeout=_ANALYSIS_TIME_AXIS_IMPORT_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired as exc:
        pytest.fail(
            "analysis-time-axis import subprocess timed out after "
            f"{_ANALYSIS_TIME_AXIS_IMPORT_TIMEOUT_S}s\n"
            f"command: {exc.cmd!r}\nstdout:\n{exc.stdout or ''}\n"
            f"stderr:\n{exc.stderr or ''}"
        )


def test_nonmonotonic_rebuild_keeps_length_origin_and_original_values():
    original = np.array([8., 8.01, 8.005, 8.02])
    before = original.copy()
    axis, fs, facts = prepare_analysis_time_axis(original, 100)
    assert len(axis) == len(original)
    assert axis[0] == original[0]
    assert np.all(np.diff(axis) > 0)
    assert facts['reason'] == 'auto_nonuniform'
    np.testing.assert_array_equal(original, before)


# --- Spec 2026-12-05 sampling-rate estimate: D3, A4 -----------------------

def _burst_axis(n=3001, origin=5.0):
    dt = np.resize(np.array([0.001, 0.001, 0.004]), n - 1)
    return origin + np.concatenate([[0.0], np.cumsum(dt)])


def test_nonuniform_axis_is_rebuilt_at_the_file_rate_not_the_median():
    axis = _burst_axis()
    rebuilt, fs, facts = prepare_analysis_time_axis(axis, 500.0, default_fs=500.0)
    assert fs == pytest.approx(500.0)
    assert facts['reason'] == 'auto_nonuniform'
    assert facts['method'] == 'segment_mean'
    np.testing.assert_allclose(rebuilt, 5.0 + np.arange(axis.size) / 500.0)


def test_nonuniform_axis_is_rebuilt_at_a_user_specified_fs():
    axis = _burst_axis()
    rebuilt, fs, facts = prepare_analysis_time_axis(axis, 250.0, default_fs=500.0)
    assert fs == pytest.approx(250.0)
    assert facts['method'] == 'specified_fs'
    assert rebuilt[-1] - rebuilt[0] == pytest.approx((axis.size - 1) / 250.0)


def test_uniform_axis_with_a_changed_fs_follows_the_field():
    """Spec D3: the Fs field takes effect, also on a strictly uniform axis."""
    axis = np.arange(1000) / 500.0
    rebuilt, fs, facts = prepare_analysis_time_axis(axis, 1000.0, default_fs=500.0)
    assert fs == pytest.approx(1000.0)
    assert facts['method'] == 'specified_fs'
    assert rebuilt[-1] == pytest.approx(999 / 1000.0)


def test_a_field_rounded_to_two_decimals_still_reads_as_the_file_estimate():
    axis = _burst_axis()
    file_fs = 499.976
    _rebuilt, fs, facts = prepare_analysis_time_axis(axis, 499.98, default_fs=file_fs)
    assert fs == file_fs
    assert facts['method'] == 'segment_mean'


def test_rebuilt_analysis_provenance_records_gaps_in_this_selection():
    time = 10 + np.arange(1000) / 1000.0
    time[500:] += 1.0
    rebuilt, fs, facts = prepare_analysis_time_axis(time, 1000.0)
    assert facts["gap_count"] == 1
    assert rebuilt[-1] == pytest.approx(10.999)
    assert fs == 1000.0
    assert prepare_analysis_time_axis(time[:500], fs)[2] is None
