"""The hardware-independent part of the native border benchmark."""
import json

import numpy as np
import pytest

from tools import fluency_resize as resize


def test_round_trip_counts_effective_changes_and_preserves_release_tail():
    record = dict(before=(20, 30, 120, 130), after=(20, 30, 120, 130),
                  press_ms=0, moves_ms=[10, 20, 30, 40], release_ms=50,
                  steps=4, return_to_start=True, escape=False, edge="bottom",
                  reasons=[], capture_box=None,
                  sizes=[[0, 100, 100], [11, 100, 99], [18, 100, 99],
                         [23, 100, 98], [31, 100, 99], [43, 100, 100]],
                  pings=[[5, 2, True], [12, 3, True], [25, 6, True],
                         [44, 1, True], [52, 80, True]])
    resize.summarize_drag(record)
    assert record["valid"]
    assert record["changes"] == 3
    assert record["gaps_ms"] == [12, 8]
    assert record["summary"]["ping"]["max_ms"] == 6
    assert record["summary"]["release_ping"]["max_ms"] == 80
    json.dumps(record, allow_nan=False)


@pytest.mark.parametrize("reason", ["no-size-change", "incomplete-input", "did-not-return",
                                    "ping-timeout", "lost-foreground"])
def test_failure_evidence_prevents_valid_round(reason):
    record = dict(before=(0, 0, 100, 100), after=(0, 0, 100, 100),
                  press_ms=0, moves_ms=[10, 20], release_ms=40, steps=2,
                  return_to_start=True, escape=False, edge="right",
                  sizes=[[12, 95, 100], [19, 100, 100]], pings=[[15, 3, True]],
                  reasons=[], capture_box=None)
    if reason == "no-size-change":
        record["sizes"] = [[10, 100, 100]]
    elif reason == "incomplete-input":
        record["moves_ms"].pop()
    elif reason == "did-not-return":
        record["after"] = (0, 0, 99, 100)
    elif reason == "ping-timeout":
        record["pings"].append([17, 5000, False])
    else:
        record["reasons"].append(reason)
    resize.summarize_drag(record)
    assert not record["valid"]
    assert reason in record["reasons"]


def test_path_is_fixed_length_for_inward_and_outward_edges():
    assert resize._path("topleft", 12, 4, True) == [(6, 6), (12, 12), (6, 6), (0, 0)]
    assert resize._path("right", -12, 2, False) == [(6, 0), (12, 0)]
    assert resize._path("bottom", 180, 60, True)[29] == (0, -180)
    with pytest.raises(ValueError):
        resize._path("caption", 12, 2, False)


def test_timing_does_not_initialize_screen_dc(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(resize, "_grid", lambda *a, **kw: pytest.fail("created screen DC"))
    moves = []
    fw = SimpleNamespace(user32=SimpleNamespace(GetForegroundWindow=lambda: 5),
                         _pid=lambda _: 10, client_box=lambda _: (1, 1, 10, 10),
                         ping_window=lambda _: True, resize_owner=lambda _: (5, None),
                         move_checked=lambda x, y: moves.append((x, y)),
                         press_resize=lambda *_: moves.append("down"),
                         release_resize=lambda: moves.append("up"))
    rec = dict(point=(0, 1), pid=10, hz=500, hold=0, tail=.01, reasons=[], moves_ms=[],
               sizes=[], pings=[], capture_box=None, escape=False, owner_seen=False)
    resize._collect(fw, 5, rec, [(0, -10), (0, 0)], None)
    assert rec["pings"] and rec["sizes"]
    assert moves == [(0, 1), "down", (0, -9), (0, 1), "up"]


def test_roundtrip_only_accepts_stable_real_target_and_visible_departure():
    ref = np.zeros((15, 16, 3), dtype=np.uint8)
    ref[5:8] = 70
    moving = np.roll(ref, 2, axis=0)
    images = [ref, ref, moving, moving, moving, ref, ref, ref]
    result = resize.visible_times(images, np.arange(8) * 10, 15, 35, target=ref)
    assert result == {"first_ms": 5, "settled_ms": 15}
    for frames in ([ref] * 8, images[:-1], images[:3] + [moving]*5, []):
        result = resize.visible_times(frames, np.arange(len(frames))*10, 15, 35, target=ref)
        assert result["settled_ms"] is None


@pytest.mark.parametrize("bg", [20, 235])
def test_blank_foreign_content_and_unknown_frames_are_separate(bg):
    image = np.full((20, 50, 3), bg, dtype=np.uint8)
    image[:, 5:10] = 255-bg
    empty = np.full_like(image, bg)
    images = [image, image, empty, np.roll(image, 25, axis=1), image]
    record = resize.content_report(images, [(0, 0, 50, 20)]*4 + [None])
    assert record["blank"] == [2]
    assert record["foreign"] == [3]
    assert record["unknown"] == [4]
    assert record["judged"] == 3  # excludes calibration and unknown frames
    with pytest.raises(ValueError):
        resize.content_report([empty], [(0, 0, 50, 20)])


@pytest.mark.parametrize("axis", ["x", "y"])
def test_glyph_follows_same_frame_edge_and_flags_duplicate_shift_missing(axis):
    img = np.zeros((50, 50, 3), np.uint8)
    img[16:20, 3:10] = 255
    img[20:23, 6:10] = 230
    img[24, 31:34] = 192
    img[25, 32:34] = 170
    good = np.roll(img, -10, axis=0)
    double = good.copy()
    double[16:23, 3:10] = img[16:23, 3:10]
    shifted = double.copy()
    shifted[6:13, 3:10] = 0
    unknown = np.zeros_like(img)
    frames = [img, good, double, shifted, unknown]
    glyph, edge = (3, 16, 10, 23), (31, 24, 34, 26)
    if axis == "x":
        frames = [i.transpose(1, 0, 2) for i in frames]
        glyph, edge = (16, 3, 23, 10), (24, 31, 26, 34)
    record = resize.track_anchor(frames, glyph, edge, axis=axis, radius=12)
    assert record["doubled"] == [2]
    assert record["misaligned"] == [3]
    assert record["unknown"] == [4]
    assert record["judged"] == 3


def test_resize_result_keeps_invalid_rounds_and_splits_capture():
    from tools.fluency_results import summarize_resize
    meta = dict(case='resize', project='abc', dpi=192, theme='graphite', variant='A',
                clock="perf_counter", exit_code=0)
    drag = dict(valid=True, before=[0, 0, 100, 100], dpi=192, steps=60, hz=30, distance=100,
                hold=.32, tail=.68, return_to_start=True, escape=False, edge='left',
                capture_box=None, changes=12,
                summary=dict(ping=dict(p95_ms=80), size_interval=dict(p95_ms=40)))
    runs = [dict(meta, run_id="a", drag=drag),
            dict(meta, run_id="b", drag=dict(drag, valid=False, reasons=["ping-timeout"])),
            dict(meta, run_id="c", drag=dict(drag, capture_box=[1, 1, 10, 10])),
            dict(meta, run_id="d", drag=drag, exit_code=5)]
    result = summarize_resize(runs)
    assert [i["run_id"] for i in result["issues"]] == ["b", "d"]
    assert len(result["groups"]) == 2
    assert result["groups"][0]["medians"]["ping_p95_ms"] == 80
    assert result["groups"][1]["medians"]["ping_p95_ms"] is None


def test_timing_failure_releases_button_without_escape(monkeypatch):
    from types import SimpleNamespace
    moves = []
    fw = SimpleNamespace(user32=SimpleNamespace(GetForegroundWindow=lambda: 5 if not moves else 8),
                         _pid=lambda _: 10, client_box=lambda _: (1, 1, 10, 10),
                         ping_window=lambda _: True, resize_owner=lambda _: (5, None),
                         move_checked=lambda x, y: None, key=lambda _: pytest.fail("misdirected Esc"),
                         press_resize=lambda *_: moves.append("down"),
                         release_resize=lambda: moves.append("up"))
    rec = dict(point=(0, 1), pid=10, hz=500, hold=0, tail=.01, reasons=[], moves_ms=[],
               sizes=[], pings=[], capture_box=None, escape=True, owner_seen=False)
    resize._collect(fw, 5, rec, [(0, -10), (0, 0)], None)
    assert moves == ["down", "up"]
    assert "lost-foreground" in rec["reasons"]


@pytest.mark.parametrize("sample", [[10, -5, 100], [10, 100, 98], [7, 101, 100]])
def test_anomalous_size_or_clock_cannot_pass(sample):
    record = dict(before=(0, 0, 100, 100), after=(0, 0, 100, 100),
                  press_ms=0, moves_ms=[8, 20], release_ms=40, steps=2,
                  return_to_start=True, escape=False, edge="right",
                  sizes=[[8, 95, 100], sample, [19, 100, 100]], pings=[[15, 3, True]],
                  reasons=[], capture_box=None)
    resize.summarize_drag(record)
    assert not record["valid"]


def test_screen_run_requires_post_release_evidence_and_saves_frame_issue(monkeypatch, tmp_path):
    from contextlib import contextmanager
    from types import SimpleNamespace

    @contextmanager
    def grid(box, *, size):
        assert box == (1, 1, 10, 10) and size is None
        yield lambda: np.zeros((9, 9, 3), dtype=np.uint8), None

    monkeypatch.setattr(resize, "_grid", grid)
    fw = SimpleNamespace(user32=SimpleNamespace(GetForegroundWindow=lambda: 5),
                         _pid=lambda _: 10, client_box=lambda _: (1, 1, 10, 10),
                         resize_owner=lambda _: (5, None),
                         resize_visibility=lambda *_: "capture-obscured",
                         move_checked=lambda *_: None, press_resize=lambda *_: None,
                         release_resize=lambda: None)
    rec = dict(point=(0, 1), pid=10, hz=500, hold=0, tail=0, reasons=[], moves_ms=[],
               sizes=[], pings=[], capture_box=(1, 1, 10, 10), steps=2, escape=False,
               owner_seen=False, press_ms=0, release_ms=0)
    path = tmp_path / "capture.npz"
    resize._collect(fw, 5, rec, [(0, -10), (0, 0)], path)
    assert "missing-release-frames" in rec["reasons"]
    assert rec["visibility_issues"][0] == [0, "capture-obscured"]
    with np.load(path) as samples:
        assert len(samples["frames"]) == len(samples["times_ms"]) > 0
