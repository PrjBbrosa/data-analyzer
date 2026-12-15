"""The Windows timing fixture must survive relocation and restore real data."""
import hashlib
from pathlib import Path

import pytest

from tests._helpers.import_tasks import wait_for_imports


def test_fluency_scene_restores_two_views_and_four_analysis_inputs(qtbot, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow
    from tools.fluency_scene import generate_scene

    source = tmp_path / "original"
    hashes = generate_scene(source)
    assert set(hashes) == {"ramp.csv", "ramp.tlproj"}
    for name, digest in hashes.items():
        assert hashlib.sha256((source / name).read_bytes()).hexdigest() == digest
    moved = source.rename(tmp_path / "搬移后")
    window = MainWindow()
    qtbot.addWidget(window)
    window.open_project(moved / "ramp.tlproj")
    wait_for_imports(window)
    [(fid, data)] = window.files.items()
    assert Path(data.filepath).samefile(moved / "ramp.csv")
    assert data.fs == pytest.approx(10_000)
    assert len(data.time_array) == 100_000
    assert data.time_array[[0, -1]].tolist() == pytest.approx([0, 9.9999])
    assert data.data["channel6"].iloc[[0, -1]].tolist() == [600, 3000]
    channels = [(fid, f"channel{i}") for i in range(7)]
    first, second = window.view_manager.views
    assert first.checked == channels
    assert second.checked == channels[:3]
    assert first.xlim == pytest.approx((0, 9.9999))
    assert second.xlim == pytest.approx((2, 5))
    assert first.plot_mode == second.plot_mode == "subplot"
    assert first.cursor_mode == second.cursor_mode == "single"
    panes = {key: mgr.get(0).panes[0] for key, mgr in window.analysis_managers.items()}
    assert panes["fft"].sources == channels[:4]
    assert panes["fft_time"].sources == panes["order"].sources == channels[:1]
    assert panes["order"].rpm_source == channels[6]
    assert panes["frf"].input_source == channels[0]
    assert panes["frf"].output_source == channels[1]


@pytest.mark.parametrize("occupied", ["ramp.csv", "ramp.tlproj"])
def test_fluency_scene_preserves_existing_files(tmp_path, occupied):
    from tools.fluency_scene import generate_scene

    path = tmp_path / occupied
    path.write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        generate_scene(tmp_path)
    assert list(tmp_path.iterdir()) == [path]
    assert path.read_bytes() == b"keep"
