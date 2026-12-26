"""Projects written by released versions still open, compute and save back whole.

The samples and the versions that wrote them are listed in
``tests/fixtures/projects/README.md``.
"""
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest

from mf4_analyzer.ui.analysis_view_state import DERIVED_PARAMS
from tests.ui.test_project_session import _drain_analysis_restore

_SAMPLES = Path(__file__).parents[1] / "fixtures" / "projects"
_VERSIONS = range(4, 10)
# Rebuilt for the folder that the project is opened from.
_LOCAL = {"path_abs", "token", "source_revision"}


def _by_file(document):
    """Replace the session's file ids by file names."""
    names = {row["fid"]: row["path_rel"] for row in document["files"]}

    def walk(value):
        if isinstance(value, dict):
            return {str(walk(k)): walk(v) for k, v in value.items() if k not in _LOCAL}
        if isinstance(value, list):
            return [walk(v) for v in value]
        if isinstance(value, str):
            if value in names:
                return names[value]
            if value.startswith("["):  # A composite channel key.
                try:
                    return walk(json.loads(value))
                except ValueError:
                    return value
        return value

    document = walk(document)
    # Old versions also stored axis limits of channels that a View does not
    # show. They had no effect, and opening the project drops them.
    # The checked list is a set: plots follow the file tree, not this order.
    for view in document["views"]:
        view["checked"].sort()
        view["ylims"] = {key: limits for key, limits in view["ylims"].items()
                         if any(f"'{name}'" in key and key.endswith(f"{channel}']")
                                for name, channel in view["checked"])}
    return document


def _lost(old, new, where=""):
    """Everything ``old`` holds that ``new`` misses or changed."""
    if isinstance(old, dict) and isinstance(new, dict):
        return [row for key, value in old.items()
                for row in ([f"{where}.{key} is gone"] if key not in new
                            else _lost(value, new[key], f"{where}.{key}"))]
    if isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        return [row for i, (a, b) in enumerate(zip(old, new))
                for row in _lost(a, b, f"{where}[{i}]")]
    if isinstance(old, float) and isinstance(new, (int, float)):
        return [] if new == pytest.approx(old, rel=1e-9) else [f"{where}: {old} -> {new}"]
    return [] if old == new else [f"{where}: {old!r} -> {new!r}"]


def _request_params(document):
    return [view["params"] for section in document["analysis_views"].values()
            for view in section["views"]]


def _open(path, qtbot, qapp):
    from mf4_analyzer.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(1280, 820)
    window.show()
    window.open_project(path)
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=30000)
    _drain_analysis_restore(qapp, window)
    assert not window._imports.failures
    return window


@pytest.fixture(params=_VERSIONS, ids=lambda v: f"format{v}")
def sample(request, tmp_path):
    if request.param >= 7 and sys.platform == "win32":
        pytest.skip("the saved MF4 identity contains a POSIX path")
    for name in ("left.csv", "right.csv", "multi.mf4", f"v{request.param}.tlproj"):
        shutil.copy(_SAMPLES / name, tmp_path)
    return request.param, tmp_path / f"v{request.param}.tlproj"


def test_sample_was_written_in_its_own_format(sample):
    version, path = sample
    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == version


def test_old_project_opens_and_saves_back_whole(sample, qtbot, qapp):
    version, path = sample
    old = json.loads(path.read_text(encoding="utf-8"))
    window = _open(path, qtbot, qapp)
    assert not window._project_dirty.is_dirty
    assert all(view.template_link is None for view in window.view_manager.views)
    copy = path.with_name("again.tlproj")
    assert window.save_project(copy) is not False
    new = json.loads(copy.read_text(encoding="utf-8"))
    assert all("template_link" not in view for view in new["views"])
    assert new["schema_version"] == version
    # Old versions also stored facts that each computation finds again.
    for params in _request_params(old):
        for name in DERIVED_PARAMS:
            params.pop(name, None)
    assert not any(DERIVED_PARAMS & params.keys() for params in _request_params(new))
    assert not _lost(_by_file(old), _by_file(new))
    # A second round trip is stable, so nothing drifts from save to save.
    window = _open(copy, qtbot, qapp)
    third = path.with_name("third.tlproj")
    assert window.save_project(third) is not False
    last = json.loads(third.read_text(encoding="utf-8"))
    assert not _lost(_by_file(new), _by_file(last))
    assert not _lost(_by_file(last), _by_file(new))


def test_old_project_computes_from_the_right_files(sample, qtbot, qapp):
    from mf4_analyzer.io.signal_access import read_signal

    version, path = sample
    window = _open(path, qtbot, qapp)
    fids = {Path(fd.filepath).name: fid for fid, fd in window.files.items()}
    left, right = window.files[fids["left.csv"]], window.files[fids["right.csv"]]
    speed, torque = read_signal(left, "speed"), read_signal(right, "torque")
    if version >= 5:
        np.testing.assert_allclose(read_signal(left, "scaled_speed").values, speed.values * 2.5)
    if version >= 6:
        assert window.files[fids["multi.mf4"]].is_native
        assert len(read_signal(window.files[fids["multi.mf4"]], "slow").values) == 100
    if version >= 7:
        assert len(read_signal(window.files[fids["multi.mf4"]], "sum").values) >= 490
    if version >= 8:
        shifted = read_signal(right, "shifted_torque")
        np.testing.assert_allclose(shifted.time, torque.time - 0.025, atol=1e-12)
        np.testing.assert_array_equal(shifted.values, torque.values)

    window.toolbar._set_mode("fft")
    window.inspector.fft_ctx.btn_fft.click()
    qtbot.waitUntil(lambda: not window._analysis_jobs.is_busy("fft"), timeout=15000)
    qapp.processEvents()
    page = window._analysis_page("fft")
    # The left file swings by 1 and the right one by 2, both at 20 Hz.
    curve, = page.pane_canvas(0)._amp_curves
    freq, amplitude = curve.getData()
    assert freq[np.argmax(amplitude)] == pytest.approx(20, abs=1.5)
    assert max(amplitude) == pytest.approx(1, abs=0.05)
