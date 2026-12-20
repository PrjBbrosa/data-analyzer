"""The time probe must finish unattended, including MainWindow teardown."""

import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from scripts.probe_view_switch_quality import _time_window_extent


def test_time_mainwindow_produces_complete_report_and_exits(tmp_path):
    root = Path(__file__).resolve().parents[1]
    report = tmp_path / "result.json"
    # This subprocess checks the scenario and exit contract only. Real timings
    # use the unmodified CLI with the original million-sample Cocoa fixture.
    code = """
from scripts import probe_view_switch_quality as probe
make_frame = probe._time_mainwindow_make_frame
settle = probe._settle
probe._time_mainwindow_make_frame = lambda n, rows, fs: make_frame(n, 50_000, fs)
probe._settle = lambda app, ms=250: settle(app, 40)
raise SystemExit(probe.main())
"""
    subprocess.run(
        [sys.executable, "-c", code, "time-mainwindow", "--json-out", str(report)],
        cwd=root, env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(root)},
        timeout=60, check=True,
    )
    result = json.loads(report.read_text(encoding="utf-8"))
    assert result["environment"]["settings_isolated"]
    assert result["environment"]["points"] == 50_000
    assert result["cleanup"]["discard_prompts"] == 1
    assert result["cleanup"]["destroyed"]
    assert not result["cleanup"]["readers_running"]
    assert not result["cleanup"]["jobs_busy"]
    assert result["section_round_trip"]["error"] is None
    assert len(result["section_round_trip"]["steps"]) == 4
    scenarios = result["scenarios"].values()
    assert len(scenarios) == 4
    assert {sc["inherited"] for sc in scenarios} == {True, False}
    for scenario in scenarios:
        first = scenario["first_visit"]
        assert first["View 1"]["image_sha256"] != first["View 2"]["image_sha256"]
        assert [row["target"] for row in scenario["runs"]] == [0, 1] * 3
        for run in scenario["runs"]:
            points = run["settled"]["visible_points"]
            assert points and min(points) > 0


@pytest.mark.parametrize("fid, limits", [
    ("other", (0, 1)),
    ("f0", None),
    ("f0", (0, float("inf"))),
    ("f0", (1, 1)),
])
def test_time_mainwindow_rejects_invalid_measurements(fid, limits):
    line = SimpleNamespace(plot_data_item=SimpleNamespace(isVisible=lambda: True))
    ref = SimpleNamespace(fid=fid, channel="Torque")
    canvas = SimpleNamespace(
        _channel_lines=SimpleNamespace(composite_items=lambda: [("k", "Torque", (None, line))]),
        _appearance=SimpleNamespace(_identities={"k": ref}),
        get_visible_xlim=lambda: limits,
    )
    with pytest.raises(RuntimeError, match="Invalid plot"):
        _time_window_extent(canvas, [("f0", "Torque")], [])
