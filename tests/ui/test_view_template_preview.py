"""Local, bounded previews of recorded curves, independent from the library."""
import base64
from dataclasses import replace
import hashlib
import json
import zlib

import numpy as np
import pytest
from PyQt5.QtCore import QSettings

from mf4_analyzer.ui.view_template import (
    CHANNELS_ONLY, TemplateChannel, TemplateXAxis, ViewTemplate,
)
from mf4_analyzer.ui.view_template_preview import (
    PreviewCurve, TemplatePreview, decode, encode, point_limit, sample_curve, usable_curves,
)
from mf4_analyzer.ui.view_template_preview_store import ViewTemplatePreviewStore
from mf4_analyzer.ui.view_template_store import ViewTemplateStore


def _points(x, y, *, monotonic=True, limit=2000, yrange=(0, 1)):
    raw = sample_curve(x, y, (0, 1), yrange, monotonic, limit)
    return np.frombuffer(raw, dtype=np.uint8).reshape(-1, 2)


def test_envelope_keeps_spike_square_edges_endpoints_and_relative_scale():
    x = np.linspace(0, 1, 1_000_000)
    y = np.zeros_like(x)
    y[250_000] = 1
    y[500_000:750_000] = .5
    points = _points(x, y)
    assert len(points) <= 244
    assert tuple(points[0]) == (0, 0) and tuple(points[-1]) == (254, 0)
    assert abs(int(points[points[:, 1].argmax(), 0]) - 64) <= 1
    assert points[:, 1].max() == 254
    square = points[points[:, 1] == 127, 0]
    assert abs(int(square.min()) - 127) <= 2 and abs(int(square.max()) - 190) <= 3
    assert _points(x, y / 2)[:, 1].max() == 127
    assert _points(x, y * 2 - .5)[:, 1].max() == 254


@pytest.mark.parametrize("monotonic", [True, False])
def test_degenerate_and_interrupted_curves(monotonic):
    assert not _points([], [], monotonic=monotonic).size
    assert not _points([0, 1], [np.inf, np.nan], monotonic=monotonic).size
    one = _points([.5], [3], yrange=(3, 3), monotonic=monotonic)
    assert one.tolist() == [[127, 127]]
    x = np.linspace(0, 1, 200_000)
    y = np.zeros_like(x)
    x[3_143] = np.nan
    y[100_005] = -np.inf
    points = _points(x, y, monotonic=monotonic)
    assert np.count_nonzero((points == 255).all(axis=1)) == 2
    np.testing.assert_array_equal(points[[0, -1]], [[0, 0], [254, 0]])


def test_reject_incompatible_shapes():
    for x, y in (([0], [0, 1]), ([[0]], [[1]])):
        with pytest.raises(ValueError):
            _points(x, y)


def test_loop_follows_original_path_within_grid_and_byte_rounding():
    angle = np.linspace(0, 10 * np.pi, 3775)
    path = .5 + .45 * np.column_stack((np.sin(angle), np.cos(angle * 1.4)))
    reduced = _points(*path.T, monotonic=False) / 254
    assert 20 < len(reduced) < 2000
    # Measure distance to finite segments (including turns back on themselves).
    a = reduced[:-1]
    delta = reduced[1:] - a
    offset = path[:, None] - a
    t = (offset * delta).sum(axis=2) / np.maximum(1e-12, (delta**2).sum(axis=1))
    distances = np.linalg.norm(offset - np.clip(t, 0, 1)[..., None] * delta, axis=2)
    assert distances.min(axis=1).max() <= (1 + .71) / 160 + .71 / 254
    assert np.max(abs(reduced[[0, -1]] - path[[0, -1]])) < .01


@pytest.mark.parametrize("count", [2000, 1_000_000])
@pytest.mark.parametrize("frequency, max_turn", [(1, 20), (2, 35)], ids=["ellipse", "figure-eight"])
def test_smooth_loops_keep_round_turns_and_subpixel_accuracy(count, frequency, max_turn):
    t = np.linspace(0, 2 * np.pi, count)
    x = .5 + .5 * np.sin(t)
    y = .5 + .5 * (np.cos(t) if frequency == 1 else np.sin(2 * t))
    points = _points(x, y, monotonic=False).astype(float)
    delta = np.diff(points, axis=0)
    heading = np.unwrap(np.arctan2(delta[:, 1], delta[:, 0]))
    assert np.max(np.abs(np.degrees(np.diff(heading)))) <= max_turn
    # Compare to the nearest finite segment at 2000 locations along the loop.
    indices = np.linspace(0, count - 1, 2000, dtype=int)
    reference = np.column_stack((x[indices], y[indices])) * 254
    offset = reference[:, None] - points[:-1]
    projection = (offset * delta).sum(axis=2) / (delta ** 2).sum(axis=1)
    distances = np.linalg.norm(offset - np.clip(projection, 0, 1)[..., None] * delta, axis=2)
    assert distances.min(axis=1).max() <= 1
    np.testing.assert_array_equal(points[[0, -1]], np.rint(reference[[0, -1]]))


def test_time_sine_is_simplified_after_envelope():
    x = np.linspace(0, 1, 100_000)
    points = _points(x, .5 + .5 * np.sin(6 * np.pi * x))
    assert len(points) <= 80
    assert points[:, 1].min() == 0 and points[:, 1].max() == 254


def test_noise_and_many_holes_stay_within_budget():
    x, y = np.random.default_rng(4).random((2, 1_000_000))
    noise = _points(x, y, monotonic=False)
    assert len(noise) == 2000
    # No reduction tolerance fits this noise. Verify the final fallback
    # keeps the original coordinates, including both ends.
    raw = np.column_stack((x, y))[np.linspace(0, len(x) - 1, 60_000, dtype=int)]
    grid = np.rint(raw * 96)
    keep = np.r_[True, (grid[1:] != grid[:-1]).any(axis=1)]
    keep[-1] = True
    stroke = raw[keep]
    expected = stroke[np.linspace(0, len(stroke) - 1, 2000, dtype=int)]
    np.testing.assert_array_equal(noise, np.rint(expected * 254))
    points = _points(x, y, monotonic=False, limit=point_limit(12))
    assert len(points) * 12 <= 6000
    y[::2] = np.nan
    broken = _points(x, y, monotonic=False, limit=point_limit(12))
    assert 0 < len(broken) <= 500
    assert (broken[1::2] == 255).all()


def test_long_strokes_can_still_simplify_at_the_finest_tolerance():
    # Over 20k cell transitions, but a shallow bend must not be lost to
    # the coarser tolerance just because the recording has many samples.
    x = np.tile([0., 1.], 12000)
    y = np.zeros_like(x)
    # The middle samples repeatedly straddle a cell boundary.
    x[:] = .5 + (x - .5) * .0001 + .5 / 160
    x[[0, -1]] = 0., 1.
    y[1:-1] = .005
    points = _points(x, y, monotonic=False)
    assert len(points) == 3 and points[1, 1] == 1


PREVIEW = TemplatePreview(("channel", "转速"), (
    PreviewCurve("A", b"\x00\x00\x80\x80\xff\xff\xfe\xfe"),
    PreviewCurve("B", b"\xfe\x00"),
))


def test_round_trip_and_only_use_matching_primary_names():
    preview = decode(encode(PREVIEW))
    assert preview == PREVIEW and hash(preview) == hash(PREVIEW)
    template = ViewTemplate("a", "A", (TemplateChannel("B"), TemplateChannel("C")),
                            x=TemplateXAxis("channel", "转速"))
    assert usable_curves(template, preview) == {"B"}
    assert not usable_curves(template, None)
    assert not usable_curves(replace(template, x=TemplateXAxis()), preview)
    assert not usable_curves(replace(template, keep=CHANNELS_ONLY), preview)


def test_corrupt_or_unbounded_records_are_ignored():
    raw = encode(PREVIEW)
    obj = json.loads(raw)
    invalid = [None, [], "[]", raw[:-1], raw + " " * 24_576, "[" * 5000]
    for change in ({"v": True}, {"v": 1}, {"v": 3}, {"x": ["channel", ""]}, {"x": ["time", "A"]},
                   {"curves": []}, {"curves": obj["curves"] * 2}, {"curves": [[None, ""]]}):
        invalid.append(json.dumps({**obj, **change}))
    for data in (b'bad', zlib.compress(b'x' * 1_000_000), zlib.compress(b'x'),
                 zlib.compress(b'\xff\x00'), zlib.compress(b'\xff\xff'),
                 zlib.compress(b'ab')[:-1], zlib.compress(b'ab') + b'bad'):
        obj["curves"][0][1] = base64.b64encode(data).decode()
        invalid.append(json.dumps(obj))
    for value in invalid:
        assert decode(value) is None


def test_preview_color_schema_rejects_v1_missing_or_malformed_values():
    obj = json.loads(encode(PREVIEW))
    assert obj["v"] == 2
    row = obj["curves"][0]
    for color in (None, "#123456", ["#123456"], ["red", "", ""], ["#12G456", "", ""],
                  ["#123456", "#123", ""], ["", "", None], ["#123456", "", "#12345678"]):
        row[2] = color
        assert decode(json.dumps(obj)) is None
    row.pop()
    assert decode(json.dumps(obj)) is None
    assert decode(json.dumps(dict(obj, v=1, curves=[r[:2] for r in obj["curves"]]))) is None


def test_cache_key_scope_prune_readonly_and_failed_write(tmp_path, monkeypatch, caplog):
    settings = QSettings(str(tmp_path / "previews.ini"), QSettings.IniFormat)
    store = ViewTemplatePreviewStore(settings)
    settings.setValue(ViewTemplateStore.SETTINGS_KEY, "unrelated")
    assert store.put("a/b", PREVIEW) and store.put("b", PREVIEW)
    key = "view_template/previews/" + hashlib.sha1(b"a/b").hexdigest()[:20]
    assert decode(settings.value(key)) == PREVIEW
    assert store.prune(["a/b"])
    assert store.get("a/b") == PREVIEW and store.get("b") is None
    assert store.remove("a/b")
    assert not settings.contains(key)
    with monkeypatch.context() as ctx:
        ctx.setattr(settings, "isWritable", lambda: False)
        assert not store.put("b", PREVIEW)
    assert store.get("b") is None

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(settings, "setValue", fail)
    assert not store.put("a", PREVIEW)
    assert "disk full" in caplog.text
    assert settings.value(ViewTemplateStore.SETTINGS_KEY) == "unrelated"


def test_a_short_burst_after_a_long_recording_keeps_its_spike():
    x = np.linspace(0, 1, 200_000)
    y = np.zeros_like(x)
    y[-4] = np.nan
    y[-2] = 1
    points = _points(x, y)
    assert points[-4:, 1].tolist() == [255, 0, 254, 0]


def test_failed_sync_must_not_mask_a_later_retry(tmp_path, monkeypatch):
    settings = QSettings(str(tmp_path / "previews.ini"), QSettings.IniFormat)
    store = ViewTemplatePreviewStore(settings)
    with monkeypatch.context() as ctx:
        ctx.setattr(settings, "status", lambda: QSettings.AccessError)
        assert not store.put("a", PREVIEW)
        assert store.get("a") is None
    assert store.put("a", PREVIEW)
    assert store.get("a") == PREVIEW


def test_oversized_shape_is_not_stored_and_other_keys_still_work(tmp_path):
    settings = QSettings(str(tmp_path / "previews.ini"), QSettings.IniFormat)
    store = ViewTemplatePreviewStore(settings)
    assert store.put("a", PREVIEW)
    assert not store.put("b", replace(PREVIEW, x=("channel", "名" * 10_000)))
    assert store.get("b") is None
    assert store.put("b", PREVIEW)
    settings.setValue("view_template/previews/" + hashlib.sha1(b"b").hexdigest()[:20], "{")
    assert store.get("b") is None
    assert store.get("a") == PREVIEW
