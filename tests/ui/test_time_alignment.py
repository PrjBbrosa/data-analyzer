"""View-local, physical-file alignment and project compatibility."""
from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import numpy as np
import pytest

from mf4_analyzer.ui import project_io as pio
from mf4_analyzer.ui.main_window import MainWindow
from mf4_analyzer.ui.view_state import ViewManager, ViewState
from tests._helpers.import_tasks import wait_for_imports


def _state(channel_x=False):
    opts = {"range_filter": {"enabled": True, "start": 3.0, "end": 6.0}}
    if channel_x:
        opts["x_axis"] = {"mode": "channel", "resolver": "per_source_name", "channel": "x"}
    return ViewState(
        "aligned", "#fff", attached_file_ids=["a", "b", "c"], axis_opts=opts,
        time_alignment={"reference": "a", "shifts": {"b": 1.5, "c": -0.5}},
        remarks=[{"source": [fid, "q"], "x": 4.5, "y": 0} for fid in ("b", "c")],
        xlim=(4, 5),
    )


def test_default_project_bytes_and_schema_unchanged(tmp_path):
    view = ViewState("A", "#f00", view_id="base").to_dict()
    view["pinned_cursors"]["scope_id"] = "fixed"
    path = tmp_path / "plain.tlproj"
    pio.save_project_to_json(pio.ProjectDocument(None, "time", views=[view]), path)
    # 7a599a8f, with both generated ids fixed above.
    assert hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == (
        "91daa70056ca8caecc641c7dc82acc4cf065fbd8cb63c1fce55a60448ccc08cf"
    )


@pytest.mark.parametrize("channel_x", [False, True])
@pytest.mark.parametrize("removed, expected, delta", [
    ({"c"}, {"reference": "a", "shifts": {"b": 1.5}}, 0.0),
    ({"a"}, {"reference": "b", "shifts": {"c": -2.0}}, -1.5),
    ({"a", "c"}, {}, -1.5),
])
def test_detach_and_missing_on_restore_match(channel_x, removed, expected, delta):
    state = _state(channel_x)
    mapping = {fid: fid for fid in state.attached_file_ids if fid not in removed}
    payload, = pio.remap_view_fids([state.to_dict()], mapping)
    MainWindow._filter_time_view_state_for_removed_fids(state, removed)
    for view in (state, ViewState.from_dict(payload)):
        assert view.time_alignment == expected
        assert view.axis_opts["range_filter"] == {
            "enabled": True, "start": 3 + delta, "end": 6 + delta,
        }
        dx = 0.0 if channel_x else delta
        assert view.xlim == (4 + dx, 5 + dx)
        assert [r["x"] for r in view.remarks] == [4.5 + dx] * (1 if "c" in removed else 2)


def test_duplicate_has_own_shifts_and_remapped_ids(qapp):
    manager = ViewManager()
    manager.views[0] = state = _state()
    copy = manager.get(manager.duplicate(0))
    copy.time_alignment["shifts"]["b"] = -2.3
    assert state.time_alignment["shifts"]["b"] == 1.5
    payload, = pio.remap_view_fids([state.to_dict()], {"a": "x", "b": "z"})
    assert payload["time_alignment"] == {"reference": "x", "shifts": {"z": 1.5}}


def test_late_split_source_shares_shift_and_reference_survives_sibling_removal():
    from mf4_analyzer.ui.time_alignment import shifts_for, with_shift

    files = {
        fid: SimpleNamespace(filepath=f"/{fid[0]}/same.wwt", label_suffix=fid[-1])
        for fid in ("a1", "b1", "b2", "a2")
    }
    state = ViewState("view", "#fff", attached_file_ids=["a1", "b1"])
    state.time_alignment = with_shift(state, files, "b1", -1.23456789, reference="a1")
    state.attached_file_ids.extend(["b2", "a2"])
    assert shifts_for(state, files) == {"b1": -1.23456789, "b2": -1.23456789}
    state.time_alignment = with_shift(state, files, "b2", 1.5)
    assert state.time_alignment["shifts"] == {"b1": 1.5, "b2": 1.5}
    MainWindow._filter_time_view_state_for_removed_fids(state, {"a1", "b1"}, files)
    assert state.time_alignment == {"reference": "a2", "shifts": {"b2": 1.5}}
    state.time_alignment = with_shift(state, files, "b2", 0)
    assert state.time_alignment == {}
    assert "time_alignment" not in state.to_dict()


@pytest.mark.parametrize("bad", [
    None, [], {"shifts": {"b": 2}}, {"reference": "a", "shifts": {"a": 1}},
    {"reference": "a", "shifts": {"c": float("inf"), "b": 2}},
    {"reference": "a", "shifts": {"c": "invalid"}},
    {"reference": "a", "shifts": {"c": True}},
])
def test_invalid_alignment_is_discarded_and_reported(bad, caplog):
    row = _state().to_dict()
    row["time_alignment"] = bad
    assert not ViewState.from_dict(row).time_alignment
    notices = []
    out, = pio.remap_view_fids([row], {"a": "A", "b": "B", "c": "C"}, notices=notices)
    assert "time_alignment" not in out
    assert len(notices) == 1 and "对齐" in notices[0] and notices[0] in caplog.text


def test_table_project_roundtrip_and_corrupt_restore(qtbot, tmp_path):
    from mf4_analyzer.ui.time_alignment import with_shift

    def window():
        w = MainWindow()
        qtbot.addWidget(w)
        return w

    w = window()
    for name in ("first", "second"):
        path = tmp_path / f"{name}.csv"
        path.write_text("time,rpm\n" + "".join(f"{i/100},{i}\n" for i in range(100)))
        w._load_one(str(path))
        wait_for_imports(w)
    a, b = w.files
    w.navigator.set_checked_channels([(a, "rpm"), (b, "rpm")])
    state = w.view_manager.get(0)
    delta = -0.112345678901
    state.time_alignment = with_shift(state, w.files, b, delta, reference=a)
    w.plot_time()
    project = tmp_path / "test.tlproj"
    w.save_project(project)
    original = json.loads(project.read_text())
    assert original["schema_version"] == 11
    assert [f["sampling_policy"] for f in original["files"]] == ["legacy", "legacy"]
    restored = window()
    restored.open_project(project)
    wait_for_imports(restored)
    x, y = restored.files
    assert restored.view_manager.get(0).time_alignment == {"reference": x, "shifts": {y: delta}}
    for old, new in zip(w.files.values(), restored.files.values()):
        assert not new.is_native
        np.testing.assert_array_equal(new.data["rpm"], old.data["rpm"])
        np.testing.assert_array_equal(new.time_array, old.time_array)
        assert new.fs == old.fs
    saved_again = tmp_path / "again.tlproj"
    restored.save_project(saved_again)
    for host in (w, restored):
        rows = host.canvas_time.channel_data.composite_items()
        for (_, _, data), source, shift in zip(rows, host.files.values(), (0., delta), strict=True):
            times, rpm = data[:2]
            np.testing.assert_array_equal(times, source.time_array + shift)
            np.testing.assert_array_equal(rpm, np.arange(100))
    assert json.loads(saved_again.read_text())["views"][0]["time_alignment"] == {
        "reference": x, "shifts": {y: delta},
    }
    original["views"][0]["time_alignment"]["shifts"][b] = "oops"
    project.write_text(json.dumps(original))
    broken = window()
    broken.open_project(project)
    wait_for_imports(broken)
    assert not broken.view_manager.get(0).time_alignment
    assert any("对齐" in warning for warning in broken._project_restore_health.timebase_notices)


@pytest.mark.parametrize("close", [True, False])
def test_removing_unchecked_reference_moves_loaded_view_and_window(qtbot, qapp, tmp_path, close):
    import pandas as pd

    w = MainWindow()
    qtbot.addWidget(w)
    frame = pd.DataFrame(dict(time=np.arange(4000) / 1000, rpm=np.arange(4000)))
    for name in "abc":
        w._register_file_data(str(tmp_path / f"{name}.csv"), frame.copy(), list(frame), {})
    w._on_source_load_finished(list(w.files))
    a, b, c = w.files
    state = w.view_manager.get(0)
    state.checked = [(b, "rpm"), (c, "rpm")]
    state.time_alignment = {"reference": a, "shifts": {b: 1., c: .5}}
    state.axis_opts["range_filter"] = {"enabled": True, "start": .9, "end": 1.8}
    state.remarks = [{"source": [c, "rpm"], "x": 1.4, "y": 900.}]
    state.xlim = (1.25, 1.5)
    w._apply_active_view(0)
    qapp.processEvents()
    assert w.canvas_time.get_visible_xlim() == pytest.approx((1.25, 1.5))
    if close:
        w._close(a, force=True)
    else:
        assert w._detach_files_from_focused_view([a])
    qapp.processEvents()
    assert state.time_alignment == {"reference": b, "shifts": {c: -.5}}
    assert w.inspector.top.range_values() == pytest.approx((-.1, .8))
    assert w.canvas_time.get_visible_xlim() == pytest.approx((.25, .5))
    assert w.canvas_time.snapshot_remarks()[0]["x"] == pytest.approx(.4)
    times = w.canvas_time.channel_data[w.files[c].get_prefixed_channel("rpm")][0]
    assert (times[0], times[-1]) == pytest.approx((-.1, .8))


def test_split_file_restore_checks_group_consistency_and_preserves_reference():
    attached = ["a1", "a2", "b1", "b2"]
    refs = [
        pio.ProjectFileRef(fid, f"/{fid[0]}.wwt", None, 100, "column", source_group=fid[1])
        for fid in attached
    ]
    view = ViewState(
        "group", "#fff", attached_file_ids=attached,
        time_alignment={"reference": "a2", "shifts": {"b1": 1.2}},
    )
    payload = view.to_dict()
    mapping = {fid: fid.upper() for fid in attached}
    out, = pio.remap_view_fids([payload], mapping, file_refs=refs)
    assert out["time_alignment"] == {"reference": "A2", "shifts": {"B1": 1.2, "B2": 1.2}}
    out, = pio.remap_view_fids([payload], {"a1": "A", "b2": "B"}, file_refs=refs)
    assert out["time_alignment"] == {"reference": "A", "shifts": {"B": 1.2}}
    payload["time_alignment"]["shifts"]["b2"] = -1.2
    warnings = []
    out, = pio.remap_view_fids([payload], mapping, file_refs=refs, notices=warnings)
    assert "time_alignment" not in out and len(warnings) == 1
