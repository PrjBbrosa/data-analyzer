"""Offline contract for the foreground diagnostic. No Win32 dependencies."""

import json

import numpy as np
import pytest

from tools import measure_windows_side_by_side as driver
from tools import side_switch_metrics as metrics
from tools import side_switch_scene as scene


def test_scenarios_cover_distinct_timed_edges(tmp_path):
    groups = scene.generate(tmp_path / "scenes")
    assert {name: len(scene.routes(name)) for name in groups} == {
        "W0-time": 1,
        "W0-fft": 1,
        "W1": 20,
        "W1B-time": 4,
        "W1B-analysis": 4,
    }
    for name, filename in groups.items():
        obj = json.loads(filename.read_text(encoding="utf8"))
        assert bool(obj["view_manager"]["split_pairs"]) == (name in ("W0-time", "W1", "W1B-time"))
        split = {k: v.get("comparisons") for k, v in obj["analysis_views"].items()}
        split["time"] = obj["view_manager"]["split_pairs"]
        for source, target in scene.routes(name):
            assert bool(split[source]) == (name == "W1")
            assert split[target]
    order = json.loads(groups["W1"].read_text(encoding="utf8"))["analysis_views"]["order"]
    a, b = [v["panes"][0] for v in order["views"]]
    assert a["rpm_source"] == b["rpm_source"] == ["f0", "channel6"]
    assert a["sources"] != b["sources"]
    assert a["pinned_cursors"]["scope_id"] != b["pinned_cursors"]["scope_id"]


def test_roi_is_relative_to_actual_physical_client_box():
    assert driver.physical_box((-1920, 8, 0, 1088), (20, 30, 1100, 1000)) == (-1900, 38, -820, 1008)
    with pytest.raises(ValueError):
        driver.physical_box((20, 10, 1810, 946), (0, 0, 1600, 1100))


def test_classifier_uses_reference_not_terminal_frame():
    original = np.full((100, 100, 3), 20, dtype=np.uint8)
    target = original + 80
    regions = [(0, 0, 50, 100), (50, 0, 100, 100)]
    check = metrics.classifier(original, target, regions)
    frame = target.copy()
    frame[:, :50] = original[:, :50]
    assert check(frame) == ["old", "new"]
    frame[:, :50] = 255
    assert check(frame) == ["blank", "new"]
    assert check(target + 2) == ["new", "new"]
    assert check(target + 70) == ["unknown", "unknown"]
    assert metrics.classifier(original, original, regions)(original) == ["unknown", "unknown"]
    with pytest.raises(ValueError):
        metrics.classifier(original, frame, regions)
    assert metrics.classifier(original, frame, regions, empty={0})(frame) == ["empty", "new"]


def sample(sequence=("oo", "nn", "nn", "nn"), **kwargs):
    labels = {"o": "old", "n": "new", "b": "blank", "u": "unknown", "e": "empty"}
    frames = [(i * 10, i, [labels[s] for s in row]) for i, row in enumerate(sequence, 1)]
    trace = {
        "frames": frames,
        "period_ms": 10,
        "op": "K",
        "presented": True,
        "ack": {"op": "K", "unlocked_ms": 23, "queued_ms": 24, "reply_ms": 26},
    }
    return metrics.evaluate({**trace, **kwargs})


def test_visible_bounds_ready_and_evidence():
    r = sample()
    assert r["visible_ms"] == 20 and r["ready_ms"] == 26 and r["skew_bound_ms"] == 10
    assert r["status"] == "observed"
    assert sample(ack=None)["status"] == "unverified"
    assert sample(presented=False)["status"] == "unverified"
    for key, value in (("op", "other"), ("queued_ms", 21), ("reply_ms", 23)):
        ack = {"op": "K", "unlocked_ms": 23, "queued_ms": 24, "reply_ms": 26}
        ack[key] = value
        assert sample(ack=ack)["status"] == "unverified"
    assert sample(("oo", "ne", "ne", "ne"))["visible_ms"] == 20
    assert sample(("oo", "nn", "nn"))["visible_ms"] is None
    assert sample(("uu", "nn", "nn", "nn"))["status"] == "unverified"
    frames = [(10, 1, ["old"]), (30, 3, ["new"]), (40, 4, ["new"]), (50, 5, ["new"])]
    assert sample(frames=frames)["status"] == "unverified"


@pytest.mark.parametrize("bad", ["no", "on", "bn", "nnno", "nnnb", "bb"])
def test_partial_or_rollback_is_a_failure_even_when_followed_by_correct_frames(bad):
    new = "n" * len(bad)
    assert sample((new, bad, new, new, new))["status"] == "failed"


def test_cancellation_cannot_hide_failures():
    assert sample(("oo",), outcome="superseded", released=True)["status"] == "excluded"
    assert sample(("oo",), outcome="superseded", released=False)["status"] == "failed"
    assert sample(outcome="superseded", released=True, stale_write=True)["status"] == "failed"
    assert sample(("oo",), outcome="timeout")["status"] == "failed"
    assert sample(("oo",), outcome="crash")["status"] == "failed"


def test_paired_metrics_do_not_reward_fewer_but_worse_stalls():
    def observations(variant):
        return [
            {
                "op": f"{variant}-{i}",
                "pair": i // 4 + 1,
                "cycle": i % 4,
                "variant": variant,
                "status": "observed",
                "visible_ms": 500 if i == 19 else 95,
                "ready_ms": 110,
                "ping_ms": [101, 101] if variant == "A" else [240],
            }
            for i in range(20)
        ]

    rows = observations("A") + observations("B")
    r = metrics.compare(rows)
    assert r["B"]["visible_p95"] == 95 and r["B"]["visible_max"] == 500
    assert "stall_regression" in r["failures"]
    assert metrics.compare(rows[1:])["qualified"] is False
    assert metrics.compare(rows + rows[:1])["qualified"] is False
    rows[-1]["status"] = "unverified"
    assert metrics.compare(rows)["qualified"] is False


def test_gesture_response_and_order():
    r = sample(
        gesture={
            "start_ms": 25,
            "last_ms": 35,
            "paint_ms": 50,
            "settled_ms": 67,
            "action": "drag",
            "side": "B1",
            "correct": True,
        }
    )
    assert r["offset_ms"] == 5 and r["response_ms"] == 25 and r["final_ms"] == 32
    assert sample(gesture={"correct": False})["status"] == "failed"
    assert sample(gesture={"start_ms": 25})["status"] == "unverified"


def test_mixed_directions_and_runs_stay_separate_and_invalid():
    def run(version, case="W1", code=0):
        item = {"cycle": 0, "op": version, "status": "unverified", "ping_ms": [12], "visible_ms": 30}
        return {
            "machine": "a",
            "os": "10",
            "package": "Lite",
            "project": "x",
            "scene": case,
            "data": "same",
            "dpi": 120,
            "sizing": "maximized",
            "box": [0, 0, 1400, 820],
            "region": [10, 10, 100, 100],
            "hz": 60,
            "variant": version,
            "pair": 1,
            "exit_code": code,
            "rows": [dict(item, source="fft", target="time"), dict(item, source="time", target="fft")],
        }

    report = driver.summarize([run("A"), run("B"), run("A", "W1B-time"), run("B", code=12)])
    assert report["status"] == "failed"
    assert len(report["groups"]) == 4
    assert all(not g["qualified"] for g in report["groups"].values())
    assert report["issues"][0]["exit_code"] == 12


def test_missing_frame_id_or_duplicate_time_cannot_qualify():
    assert (
        sample(frames=[(10, None, ["new"]), (20, None, ["new"]), (30, None, ["new"])])["status"]
        == "unverified"
    )
    assert (
        sample(frames=[(10, 1, ["new"]), (10, 2, ["new"]), (20, 3, ["new"])])["status"] == "unverified"
    )


def test_only_complete_alternated_cohorts_qualify():
    rows = [
        dict(
            sample(),
            op=f"{variant}{pair}{cycle}",
            variant=variant,
            pair=pair,
            cycle=cycle,
            feedback_ms=12,
            ping_ms=[7, 8],
        )
        for pair in range(1, 6)
        for variant in ("AB" if pair % 2 else "BA")
        for cycle in range(4)
    ]
    assert metrics.compare(rows)["qualified"]
    assert not metrics.compare(sorted(rows, key=lambda r: r["variant"]))["qualified"]
    rows[-1]["ready_ms"] = None
    assert not metrics.compare(rows)["qualified"]
