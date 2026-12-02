"""Exercise tabular ASC names and samples across ordinary open and project restore."""
import json

from tests._helpers.tabular_asc import winwert_text


def test_winwert_open_and_project_restore_use_full_channel_names(qtbot, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow

    path = tmp_path / "sample.asc"
    path.write_text(winwert_text())
    project = tmp_path / "sample.tlproj"
    window = MainWindow()
    qtbot.addWidget(window)
    window.load_file(path)
    qtbot.waitUntil(lambda: bool(window.files) and not window._imports.busy, timeout=15000)
    fid, fd = next(iter(window.files.items()))
    assert fd.channels == ["MotorTorqueActual", "Speed", "Pressure"]
    assert window.navigator_order.channel_order(fid) == tuple(fd.channels)
    window.navigator.set_checked_channels([(fid, "MotorTorqueActual")])
    window._capture_current_view()
    assert window.save_project(project)

    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(project)
    qtbot.waitUntil(lambda: bool(restored.files) and not restored._imports.busy, timeout=15000)
    restored_fid, fd = next(iter(restored.files.items()))
    assert [(fid, channel) for fid, channel, _ in restored.navigator.get_checked_channels()] == [
        (restored_fid, "MotorTorqueActual"),
    ]
    assert fd.channel_units == {"MotorTorqueActual": "Nm", "Speed": "rpm", "Pressure": "bar"}
    assert fd.data.to_dict("list") == {
        "MotorTorqueActual": list(range(1, 11)),
        "Speed": list(range(20, 30)),
        "Pressure": list(range(300, 310)),
    }

    bad = tmp_path / "malformed.asc"
    bad.write_text(winwert_text().rstrip("\n") + "  999\n")
    restored.load_file(bad)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    assert list(restored.files) == [restored_fid]
    assert restored.files[restored_fid].data["Speed"].iloc[0] == 20

    document = json.loads(project.read_text())
    document["views"][0]["checked"][0][1] = "MotorTorqueAc"
    project.write_text(json.dumps(document))
    legacy = MainWindow()
    qtbot.addWidget(legacy)
    legacy.open_project(project)
    qtbot.waitUntil(lambda: bool(legacy.files) and not legacy._imports.busy, timeout=15000)
    assert "MotorTorqueActual" in next(iter(legacy.files.values())).channels
    assert not legacy.navigator.get_checked_channels()
