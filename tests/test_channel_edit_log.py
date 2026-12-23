"""Owner tests for the channel-edit log and its replay."""
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

from mf4_analyzer.io.blf_format import LazyZohFrame
from mf4_analyzer.io.channel_edit_log import (
    ChannelEditLog,
    fold_entries,
    replay,
)
from mf4_analyzer.io.file_data import FileData
from mf4_analyzer.signal.channel_recipe import make_dual, make_expression, make_single


def _fd():
    frame = pd.DataFrame({
        "time": [0.0, 0.1, 0.2, 0.3],
        "speed": [0.0, 1.0, 3.0, 6.0],
        "torque": [2.0, 2.0, 0.0, 4.0],
    })
    return FileData(
        "demo.csv", frame, list(frame.columns),
        {"speed": "rpm", "torque": "Nm"},
    )


@pytest.mark.parametrize("shift", [-0.025, 0.025])
def test_time_shift_replays_on_independent_axis_for_default_import(shift):
    from mf4_analyzer.io.signal_access import TimeSpan, read_signal

    fd = _fd()
    source = read_signal(fd, "speed")
    entry = make_single("shifted", "rpm", "time_shift", "speed", shift)
    result, = replay(fd, [entry.to_dict()])
    assert result.applied, result.reason
    assert "shifted" in fd.get_signal_channels()
    shifted = read_signal(fd, "shifted")
    np.testing.assert_array_equal(shifted.time, source.time + shift)
    np.testing.assert_array_equal(shifted.values, source.values)
    np.testing.assert_array_equal(read_signal(fd, "speed").time, source.time)
    assert shifted.axis_id != source.axis_id
    window = TimeSpan(shifted.time[1], shifted.time[2])
    np.testing.assert_array_equal(read_signal(fd, "shifted", span=window).values, [1, 3])


def test_shifted_frf_pairs_matching_timestamps_and_rejects_fractional_clock():
    from mf4_analyzer.analysis_signal_prepare import prepare_native_frf_pair

    fd = _fd()
    entries = [make_single("one_sample", "rpm", "time_shift", "speed", 0.1),
               make_single("fractional", "rpm", "time_shift", "speed", 0.025)]
    assert all(result.applied for result in replay(fd, entries))
    pair = prepare_native_frf_pair(fd, "speed", fd, "one_sample")
    assert pair.status == "ready", pair.reason
    np.testing.assert_allclose(pair.left.time, pair.right.time, atol=1e-14)
    np.testing.assert_array_equal(pair.left.values, [1., 3., 6.])
    np.testing.assert_array_equal(pair.right.values, [0., 1., 3.])
    fractional = prepare_native_frf_pair(fd, "speed", fd, "fractional")
    assert fractional.status == "unsupported"
    assert "分数延时" in fractional.reason


@pytest.mark.parametrize("native", [False, True])
def test_time_shift_translates_mf4_without_resampling(tmp_path, native):
    from mf4_analyzer.io.loader import DataLoader
    from mf4_analyzer.io.signal_access import read_signal
    from mf4_analyzer.io.source_adapters import SourceAdapterRegistry
    from tests._helpers.mf4_factory import write_signal_groups_mf4

    path = write_signal_groups_mf4(tmp_path / "shift.mf4", [
        [("fast", np.arange(12.), np.arange(12.) / 10)],
        [("slow", np.array([3., 7., 15.]), np.array([0.005, 0.405, 0.805]))],
    ])
    if native:
        fd = DataLoader.load_mf4_native(str(path))
    else:
        adapter = SourceAdapterRegistry.default().adapter_for(str(path))
        fd = adapter.load_sources(str(path))[0].file_data
    try:
        original = read_signal(fd, "slow")
        origin = fd.sample_origin_for("slow")
        result, = replay(fd, [make_single("shifted", "", "time_shift", "slow", 0.0125)])
        assert result.applied, result.reason
        shifted = read_signal(fd, "shifted")
        np.testing.assert_array_equal(shifted.time, original.time + 0.0125)
        np.testing.assert_array_equal(shifted.values, original.values)
        assert shifted.segments == original.segments
        assert shifted.sampling == original.sampling
        assert not shifted.values.flags.writeable
        if not native:
            assert origin is not None and origin.kind == "slots"
            assert fd.sample_origin_for("shifted") is origin
    finally:
        fd.close_source()


@pytest.mark.parametrize("grid,step,time,values", [
    ("a", None, [0, .5, 1, 1.5, 2], [2, 3, 10, 11, 16]),
    ("b", None, [0, 1, 2], [2, 10, 16]),
    ("fastest", None, [0, .5, 1, 1.5, 2], [2, 3, 10, 11, 16]),
    ("fixed", .25, [0, .25, .5, .75, 1, 1.25, 1.5, 1.75, 2],
     [2, 2.5, 3, 3.5, 10, 10.5, 11, 11.5, 16]),
])
def test_native_cross_clock_recipe_replays_with_explicit_methods(tmp_path, grid, step, time, values):
    from mf4_analyzer.io.loader import DataLoader
    from tests._helpers.mf4_factory import write_signal_groups_mf4

    path = write_signal_groups_mf4(tmp_path / "derive.mf4", [
        [("fast", [0., 1., 2., 3., 4.], [0., 0.5, 1., 1.5, 2.])],
        [("slow", [2., 8., 12.], [0., 1., 2.])],
    ])
    fd = DataLoader.load_mf4_native(str(path))
    try:
        axes = [fd.native_store.channel(name).axis_id for name in ("fast", "slow")]
        recipe = make_dual(
            "derived", "", "add", "fast", "slow", source_revision=fd.native_store.revision,
        ).to_dict()
        recipe["cross_clock"] = {
            "version": 1, "grid": grid, "methods": ["linear", "zoh"], "input_axes": axes,
        }
        if step is not None:
            recipe["cross_clock"]["step_s"] = step
        from mf4_analyzer.ui import project_io
        project = tmp_path / "derive.tlproj"
        ref = project_io.ProjectFileRef("f0", str(path), path.name, 0., "native")
        ref.sampling_policy = "native"
        ref.channel_edits = [recipe]
        project_io.save_project_to_json(project_io.ProjectDocument("f0", "time", [ref]), project)
        assert json.loads(project.read_text())["schema_version"] == 7
        loaded = project_io.load_project_from_json(project)
        result, = replay(fd, loaded.files[0].channel_edits)

        assert result.applied, result.reason
        np.testing.assert_array_equal(fd.logical_channels["derived"]["time"], time)
        np.testing.assert_array_equal(fd.logical_channels["derived"]["values"], values)
        assert result.entry.to_dict() == recipe
    finally:
        fd.close_source()


def test_moved_mf4_keeps_its_derived_channels_but_changed_content_does_not(tmp_path):
    from mf4_analyzer.io.channel_edit_log import rebase_moved_edits
    from mf4_analyzer.io.loader import DataLoader
    from tests._helpers.mf4_factory import write_signal_groups_mf4

    def load(folder, scale=1.0):
        (tmp_path / folder).mkdir()
        return DataLoader.load_mf4_native(str(write_signal_groups_mf4(
            tmp_path / folder / "eps.mf4",
            [[("torque", np.arange(4.) * scale, np.arange(4.))]],
        )))

    saved, moved, changed = load("before"), load("after"), load("other", 2.0)
    try:
        entry = make_single(
            "scaled", "", "scale", "torque", 3.0, source_revision=saved.native_store.revision,
            input_tokens=[saved.native_store.channel("torque").physical_key.token],
        ).to_dict()
        old_path = str(tmp_path / "before" / "eps.mf4")
        assert replay(saved, rebase_moved_edits(saved, [entry], old_path))[0].applied
        # Without the saved path nobody can tell that this is the same file.
        assert not replay(moved, [entry])[0].applied
        result, = replay(moved, rebase_moved_edits(moved, [entry], old_path))
        assert result.applied, result.reason
        # The next save names the new location, so it can move again.
        assert result.entry.source_revision == moved.native_store.revision
        result, = replay(changed, rebase_moved_edits(changed, [entry], old_path))
        assert not result.applied and "来源已变化" in result.reason
    finally:
        for fd in (saved, moved, changed):
            fd.close_source()


def test_cross_clock_grid_preserves_gaps_even_without_an_in_gap_target_row(tmp_path):
    from mf4_analyzer.io.channel_edit_log import evaluate_native_channel
    from mf4_analyzer.io.loader import DataLoader
    from mf4_analyzer.signal.channel_recipe import CrossClockIntent, RecipeError
    from tests._helpers.mf4_factory import write_signal_groups_mf4

    path = write_signal_groups_mf4(tmp_path / "gaps.mf4", [
        [("continuous", np.arange(25.), np.arange(25.))],
        [("gapped", [1., 2., 3., 4., 5.], [0., 1., 22., 23., 24.])],
        [("rewound", [1., 2., 3., 4.], [0., 2., 1., 3.])],
    ])
    fd = DataLoader.load_mf4_native(str(path))
    try:
        for b in ("gapped", "rewound"):
            names = ("continuous", b)
            axes = tuple(fd.native_store.channel(name).axis_id for name in names)
            intent = CrossClockIntent("b", ("linear", "zoh"), axes)
            entry = make_dual(
                "derived", "", "add", *names, cross_clock=intent,
                source_revision=fd.native_store.revision,
            )
            if b == "rewound":
                with pytest.raises(RecipeError, match="cross_clock_reset"):
                    evaluate_native_channel(fd, entry)
                continue
            record = evaluate_native_channel(fd, entry)
            np.testing.assert_array_equal(record["time"], [0, 1, 22, 23, 24])
            assert [(s.start, s.stop) for s in record["segments"]] == [(0, 2), (2, 5)]
    finally:
        fd.close_source()


def test_cross_clock_reads_mdf_time_master_without_a_unit_label():
    from mf4_analyzer.io.channel_edit_log import evaluate_native_channel
    from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore
    from mf4_analyzer.signal.channel_recipe import CrossClockIntent

    store = NativeSignalStore.build(
        "mdf:blank-unit",
        [
            AxisSpec("a", "clock-a", "time", "", np.array([0., 0.5, 1.])),
            AxisSpec("b", "clock-b", "time", "", np.array([0., 1.])),
        ],
        [
            ChannelSpec(0, 1, "fast", "a", np.array([0., 1., 2.])),
            ChannelSpec(1, 1, "slow", "b", np.array([2., 8.])),
        ],
    )
    fd = FileData.from_native_store("blank-unit.mf4", store)
    try:
        entry = make_dual(
            "result", "", "add", "fast", "slow", source_revision=store.revision,
            cross_clock=CrossClockIntent("fixed", ("linear", "zoh"), ("a", "b"), 0.5),
        )
        record = evaluate_native_channel(fd, entry)
        np.testing.assert_array_equal(record["time"], [0, 0.5, 1])
        np.testing.assert_array_equal(record["values"], [2, 3, 10])
    finally:
        fd.close_source()


def test_replay_chain_then_remove_intermediate_and_recreate_same_name():
    from mf4_analyzer.signal.channel_recipe import RemoveEntry

    fd = _fd()
    added = make_dual("sum_tq", "Nm", "add", "speed", "torque")
    derived = make_single("d_dt_sum_tq", "Nm", "derivative", "sum_tq", None)
    log = ChannelEditLog()
    log.record_derive(added)
    log.record_derive(derived)
    log.record_remove(["sum_tq"])
    assert [entry.name for entry in log.entries if hasattr(entry, "name")] == [
        "sum_tq", "d_dt_sum_tq",
    ]
    assert log.entries[-1].names == ("sum_tq",)

    results = replay(fd, log)
    assert all(result.applied for result in results)
    assert "sum_tq" not in fd.channels
    assert "d_dt_sum_tq" in fd.channels
    speed = np.array([0.0, 1.0, 3.0, 6.0])
    torque = np.array([2.0, 2.0, 0.0, 4.0])
    expected = np.gradient(speed + torque, fd.time_array)
    np.testing.assert_array_equal(fd.data["d_dt_sum_tq"].to_numpy(), expected)

    again = make_dual("speed", "rpm", "add", "torque", "torque")
    blocked = replay(fd, [again])
    assert blocked[0].reason == "输出名已被加载器通道占用"
    assert "speed" in fd.data.columns
    replaced = replay(fd, [
        RemoveEntry(("speed",)),
        again,
        make_single("speed", "", "abs", "torque", None),
    ])
    assert replaced[0].applied and replaced[1].applied
    assert replaced[2].reason == "输出名已被占用"
    np.testing.assert_array_equal(fd.data["speed"].to_numpy(), torque * 2)


def test_shift_follows_the_input_generation_at_the_time_of_the_edit():
    fd = _fd()
    log = ChannelEditLog([
        make_single("input", "", "scale", "speed", 2.),
        make_single("earlier", "", "time_shift", "input", 0.5),
    ])
    log.record_remove(["input"])
    log.record_derive(make_single("input", "", "time_shift", "speed", 0.1))
    log.record_derive(make_single("later", "", "time_shift", "input", 0.5))
    assert all(result.applied for result in replay(fd, log))
    assert fd.logical_channels["earlier"]["computed_values"]
    assert not fd.logical_channels["later"]["computed_values"]


def test_shift_inherits_computed_values_from_staged_table_and_logical_channels():
    from mf4_analyzer.io.channel_edit_log import evaluate_native_channel

    fd = _fd()
    first = evaluate_native_channel(
        fd, make_single("first", "", "time_shift", "preview", 0.5),
        table_staged={"preview": (np.arange(4.), "")},
    )
    second = evaluate_native_channel(
        fd, make_single("second", "", "time_shift", "first", 0.5),
        staged={"first": first},
    )
    assert first["computed_values"] and second["computed_values"]


def test_compression_drops_unused_chain_and_keeps_a_used_input():
    log = ChannelEditLog([
        make_single("a", "", "abs", "speed", None),
        make_single("b", "", "abs", "a", None),
        make_single("c", "", "abs", "b", None),
    ])
    log.record_remove(["a", "b", "c"])
    assert log.entries == []

    kept = ChannelEditLog([
        make_single("a", "", "abs", "speed", None),
        make_single("b", "", "abs", "a", None),
    ])
    kept.record_remove(["a"])
    assert [getattr(entry, "name", None) for entry in kept.entries if hasattr(entry, "name")] == ["a", "b"]
    assert kept.entries[-1].names == ("a",)


def test_fold_merges_a_later_delete_into_history():
    from mf4_analyzer.signal.channel_recipe import RemoveEntry

    history = ChannelEditLog([make_single("a", "", "abs", "speed", None)])
    fold_entries(history, [RemoveEntry(("a",))])
    assert history.entries == []


def test_skipped_upstream_does_not_stop_an_independent_recipe(caplog):
    import logging
    fd = _fd()
    missing = make_single("gone", "", "abs", "missing", None)
    other = make_single("abs_speed", "rpm", "abs", "speed", None)
    child = make_single("child", "", "abs", "gone", None)
    with caplog.at_level(logging.WARNING, logger="mf4_analyzer.io.channel_edit_log"):
        results = replay(fd, [missing, child, other, {"op": "nope"}])
    assert [result.reason for result in results] == [
        "输入通道不存在",
        "依赖的上游配方被跳过",
        None,
        "条目无法识别",
    ]
    assert "abs_speed" in fd.channels
    assert "gone" not in fd.channels
    assert any("gone" in record.message and "输入通道不存在" in record.message for record in caplog.records)


def test_expression_failure_and_non_numeric_are_visible():
    fd = _fd()
    fd.data["label"] = ["a", "b", "c", "d"]
    fd.channels.append("label")
    bad_expr = make_expression("bad", "", "log(A)", "torque", None)
    # torque contains a zero, so log is entirely invalid
    fd.data["torque"] = 0.0
    results = replay(fd, [
        bad_expr,
        make_single("copy", "", "abs", "label", None),
        make_single("short", "", "derivative", "speed", None),
    ])
    # derivative of the real speed is valid; replace with a one-row source below
    assert results[0].reason == "表达式结果全部无效"
    assert results[1].reason == "非数值输入"

    tiny = FileData(
        "tiny.csv",
        pd.DataFrame({"time": [0.0], "speed": [1.0]}),
        ["time", "speed"],
        {"speed": "rpm"},
    )
    short = replay(tiny, [make_single("d", "", "derivative", "speed", None)])
    assert short[0].reason == "长度不符"
    tiny.time_array = None
    missing_time = replay(tiny, [make_single("d", "", "derivative", "speed", None)])
    assert missing_time[0].reason == "时间轴不可用"


def test_lazy_frame_replay_does_not_materialize_unread_columns(tmp_path):
    time = np.array([0.0, 0.1, 0.2, 0.3])
    frame = LazyZohFrame(
        time,
        {
            "speed": (time, np.array([1.0, 2.0, 3.0, 4.0])),
            "other": (time, np.array([9.0, 9.0, 9.0, 9.0])),
        },
        ["Time", "speed", "other"],
    )
    fd = FileData(tmp_path / "can.blf", frame, ["Time", "speed", "other"], {"speed": "rpm", "other": "Nm"})
    replay(fd, [make_single("abs_speed", "rpm", "abs", "speed", None)])
    assert "abs_speed" in fd.channels
    assert "other" not in fd.data._cache
    np.testing.assert_array_equal(fd.data["abs_speed"].to_numpy(), [1, 2, 3, 4])


def test_log_roundtrip_preserves_only_referenced_expression_inputs():
    entry = make_expression("expr_t", "", "t * 2", None, None)
    payload = ChannelEditLog([entry]).to_json()
    assert payload == [{
        "op": "derive", "name": "expr_t", "unit": "", "kind": "expression", "expr": "t * 2",
    }]
    assert ChannelEditLog(payload).entries == [entry]


def test_importing_the_log_does_not_import_the_ui_package():
    repo = Path(__file__).resolve().parents[1]
    script = """
import json, sys
import mf4_analyzer.io.channel_edit_log
import mf4_analyzer.signal.channel_recipe
blocked = sorted(name for name in sys.modules if name == 'mf4_analyzer.ui' or name.startswith('mf4_analyzer.ui.'))
print(json.dumps(blocked))
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(repo)
    result = subprocess.run(
        [sys.executable, "-c", script], cwd=repo, env=env,
        text=True, capture_output=True, check=False, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == []


def test_recreated_output_recovers_after_an_earlier_generation_failed():
    from mf4_analyzer.signal.channel_recipe import RemoveEntry
    fd = _fd()
    results = replay(fd, [
        make_single('X', '', 'abs', 'missing', None),
        make_single('old_child', '', 'abs', 'X', None),
        RemoveEntry(('X',)),
        make_single('X', '', 'abs', 'speed', None),
        make_single('Y', '', 'abs', 'X', None),
    ])
    assert [r.applied for r in results] == [False, False, True, True, True]
    np.testing.assert_array_equal(fd.data['Y'], fd.data['speed'])
    assert 'old_child' not in fd.channels


def test_table_source_remembers_which_columns_were_computed():
    from mf4_analyzer.io.channel_edit_log import apply_unlogged
    from mf4_analyzer.signal.channel_recipe import RemoveEntry

    fd = _fd()
    replay(fd, [make_single("twice", "", "scale", "speed", 2.0),
                make_single("later", "", "time_shift", "speed", 1.0)])
    assert fd.computed_columns == {"twice"}  # ``later`` is in the logical catalog.
    apply_unlogged(fd, {"manual": (np.zeros(4), "")}, {"twice"})
    assert fd.computed_columns == {"manual"}
    replay(fd, [RemoveEntry(("speed",)), make_single("speed", "", "scale", "manual", 2.0)])
    assert fd.computed_columns == {"manual", "speed"}
