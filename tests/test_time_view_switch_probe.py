"""time-tabs measures natural target paints, not previews forced by capture."""
import json
import os
from pathlib import Path
import subprocess
import sys

from scripts._time_view_switch_probe import _matches, _summary


def _paint(ms, **facts):
    event = dict(kind="screen", visible=True, exposed=True, target=True,
                 start_ms=ms, end_ms=ms + 2, boxes=[(40, 3, 800, 640)],
                 viewport=(350, 88, 802, 692))
    event.update(facts)
    return event


def test_previews_and_occluded_or_hidden_widgets_cannot_satisfy_the_gate():
    excluded = [_paint(0, kind="preview"), _paint(3, kind="screenshot"),
                _paint(6, visible=False), _paint(9, exposed=False)]
    assert _summary(excluded, _paint(20))["first_target_end_ms"] is None
    first = _paint(12, boxes=[(55.6, 3, 800, 640)])
    last = _paint(20)
    result = _summary([*excluded, first, last, _paint(25, target=False)], last)
    assert result["first_target_end_ms"] == 14
    assert result["first_aligned_end_ms"] == 22
    assert round(result["max_edge_drift"], 1) == 15.6
    assert result["mismatches_after_target"] == 1


def test_half_width_and_moving_panes_use_window_coordinates():
    half = _paint(0, boxes=[(40, 3, 398, 640)])
    full = _paint(4)
    assert _summary([half, full], full)["max_edge_drift"] == 402
    assert _summary([half], full)["first_aligned_end_ms"] is None
    moved = _paint(8, viewport=(358, 88, 802, 692))
    assert _summary([full, moved], moved)["max_edge_drift"] == 8


def test_pending_aa_update_is_not_a_completed_paint():
    from scripts._time_view_switch_probe import _quality_present

    line = dict(item=101, aa=False, points=500, raster=False)
    sharp = dict(line, aa=True)
    old = _paint(1, lines=[line], pane="secondary")
    new = _paint(10, lines=[sharp], pane="secondary")
    assert not _quality_present([old, dict(new, kind="preview")], "secondary", [sharp])
    assert not _quality_present([old, dict(new, pane="primary")], "secondary", [sharp])
    assert _quality_present([old, new], "secondary", [sharp])


def test_identically_named_channels_need_the_actual_source_and_time_range():
    shared = dict(view_object=41, index=2, mode="subplot", xlim=(0, 2))
    expected = dict(**shared, channels=[("a", "ch0")])
    current = dict(**shared, lines=[dict(source="a", channel="ch0", points=1200)])
    assert _matches(current, expected)
    assert not _matches(current, dict(expected, view_object=35))
    assert not _matches(current, dict(expected, xlim=(8, 12)))
    assert not _matches(current, dict(expected, channels=[("b", "ch0")]))


def test_real_tab_clicks_keep_rebuilt_view_edges_stable(tmp_path):
    root = Path(__file__).resolve().parents[1]
    path = tmp_path / "tabs.json"
    subprocess.run(
        [sys.executable, "scripts/probe_view_switch_quality.py", "time-tabs",
         "--scenario", "rebuild", "--reps", "1", "--json-out", str(path)],
        cwd=root, env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(root)},
        timeout=45, check=True,
    )
    report = json.loads(path.read_text(encoding="utf-8"))
    assert report["valid"]
    assert report["environment"]["settings_isolated"]
    assert report["cleanup"]["destroyed"]
    assert [row["target"] for row in report["runs"]] == [0, 1]
    for row in report["runs"]:
        assert [index for _, index in row["activations"]] == [row["target"]]
        assert any(event["name"] == "plot_channels" for event in row["stages"])
        pane = row["panes"]["primary"]
        assert pane["valid"]
        assert pane["max_edge_drift"] <= 0.5
        assert pane["mismatches_after_target"] == 0
        assert pane["final"]["xlim"] == report["expected"][row["target"]]["xlim"]
        first = next(p for p in row["paint_events"] if p["kind"] == "screen" and p["target"])
        assert first["end_ms"] == pane["first_target_end_ms"]
        assert all(line["points"] > 0 for line in first["lines"])
