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
    from mf4_analyzer.io.channel_edit_log import build_multi_entry, evaluate_native_channel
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
        cumulative = build_multi_entry(
            fd, "total", "", "cumsum(A+C)", {"A": "continuous", "C": "gapped"},
            {"mode": "cross_clock", "grid": {"kind": "input", "var": "C"},
             "methods": {"A": "linear", "C": "zoh"}},
        )
        with pytest.raises(RecipeError, match="known_gap"):
            evaluate_native_channel(fd, cumulative)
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
    from mf4_analyzer.io.channel_edit_log import build_multi_entry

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
    entry = build_multi_entry(fd, "twice", "rpm", "A+C",
                              {"A": "speed", "B": "other", "C": "abs_speed"},
                              {"mode": "direct"})
    result, = replay(fd, [entry])
    assert result.applied, result.reason
    np.testing.assert_array_equal(fd.data["twice"].to_numpy(), [2, 4, 6, 8])
    assert "other" not in fd.data._cache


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


def test_multi_table_log_keeps_upstream_generation_and_ignores_unused_columns():
    from mf4_analyzer.io.channel_edit_log import build_multi_entry, prepare_multi_inputs

    fd = _fd()
    double = make_single("twice", "Nm", "scale", "torque", 2)
    staged = {"twice": (fd.data.torque.to_numpy() * 2, "Nm")}
    entry = build_multi_entry(
        fd, "out", "Nm", "A+B+D", {"A": "speed", "B": "torque", "D": "twice", "F": "unread"},
        {"mode": "direct"}, table_staged=staged,
    )
    preview = prepare_multi_inputs(fd, entry, table_staged=staged)
    assert not preview.independent and set(preview.channels) == {"A", "B", "D"}
    assert not preview.time.flags.writeable
    assert not np.shares_memory(preview.channels["D"], staged["twice"][0])
    assert not preview.channels["A"].flags.writeable
    log = ChannelEditLog([double, entry])
    log.record_remove(["twice"])
    log.record_derive(make_single("twice", "", "abs", "speed", None))
    results = replay(fd, json.loads(json.dumps(log.to_json())))
    assert len(results) == 4 and all(r.applied for r in results)
    np.testing.assert_array_equal(fd.data.out, [6, 7, 3, 18])
    np.testing.assert_array_equal(fd.data.twice, fd.data.speed)
    assert fd.channel_units["out"] == "Nm"
    # Missing upstream cannot be replaced with a same-name loader column.
    fresh = _fd()
    fresh.data["twice"] = np.arange(4.)
    bad, dependent, unrelated = replay(fresh, [
        entry, make_single("blocked", "", "abs", "out", None), make_single("other", "", "abs", "speed", None),
    ])
    assert not bad.applied and "D" in bad.reason
    assert not dependent.applied and unrelated.applied


def test_multi_table_preflight_precision_and_independent_clocks(monkeypatch):
    from mf4_analyzer.io.channel_edit_log import build_multi_entry, prepare_multi_inputs
    from mf4_analyzer.signal.channel_recipe import RecipeError

    fd = _fd()
    shifted = [make_single(n, "", "time_shift", ch, .2)
               for n, ch in (("x", "speed"), ("y", "torque"))]
    assert all(r.applied for r in replay(fd, shifted))
    def build(last):
        return build_multi_entry(fd, "out", "", "A+C+D", {"A": "x", "C": "y", "D": last},
                                 {"mode": "direct"})
    bad, good = replay(fd, [build("speed"), build("y")])
    assert not bad.applied and "D" in bad.reason
    assert good.applied
    np.testing.assert_array_equal(fd.logical_channels["out"]["time"], fd.time_array + .2)
    np.testing.assert_array_equal(fd.logical_channels["out"]["values"], [4, 5, 3, 14])
    fd.data["speed"] = np.array([2**53 + 1] * 4, dtype=np.uint64)
    exact = build_multi_entry(fd, "bad", "", "C*2", {"C": "speed"}, {"mode": "direct"})
    with pytest.raises(RecipeError, match="整数"):
        prepare_multi_inputs(fd, exact)
    monkeypatch.setattr("mf4_analyzer.io.import_limits.analysis_request_byte_limit", lambda: 1)
    monkeypatch.setattr("mf4_analyzer.io.channel_edit_log.read_derive_input",
                        lambda *a, **k: pytest.fail("read before budget"))
    with pytest.raises(RecipeError, match="byte_limit"):
        prepare_multi_inputs(fd, exact)

    # The numbers fit, but thousands of separate segments do not.
    fd.time_array = np.arange(10000., 0., -1.)
    monkeypatch.setattr("mf4_analyzer.io.import_limits.analysis_request_byte_limit", lambda: 1600000)
    with pytest.raises(RecipeError, match="byte_limit"):
        prepare_multi_inputs(fd, exact)


def test_multi_replay_releases_snapshots_and_handles_allocation_failure(monkeypatch):
    import weakref
    from mf4_analyzer.io import channel_edit_log as edits

    fd = _fd()
    entries = [edits.build_multi_entry(fd, name, "", "C+1", {"C": "speed"}, {"mode": "direct"})
               for name in ("one", "two", "three")]
    prepare = edits.prepare_multi_inputs
    refs = []

    def limited(*args, **kwargs):
        assert all(ref() is None for ref in refs)
        if args[1].name == "two":
            raise MemoryError
        prepared = prepare(*args, **kwargs)
        refs.append(weakref.ref(prepared.channels["C"]))
        return prepared

    monkeypatch.setattr(edits, "prepare_multi_inputs", limited)
    first, failed, last = replay(fd, entries)
    assert first.applied and last.applied
    assert not failed.applied and "内存" in failed.reason
    assert "two" not in fd.channels


def test_multi_native_replay_moved_chain_and_reject_wrong_token(tmp_path):
    from mf4_analyzer.io.channel_edit_log import (
        build_multi_entry, prepare_multi_inputs, rebase_moved_edits,
    )
    from mf4_analyzer.io.loader import DataLoader
    from tests._helpers.mf4_factory import write_signal_groups_mf4

    def load(folder, delta=0):
        (tmp_path / folder).mkdir()
        return DataLoader.load_mf4_native(str(write_signal_groups_mf4(
            tmp_path / folder / "tri.mf4", [
                [("x", [0., 5., 10.], [0., .5, 1.])],
                [("y", [2., 6.], [0., 1.])],
                [("z", [10., 20. + delta], [.25, .75])],
            ])))
    fd, moved, changed = load("first"), load("moved"), load("changed", 1)
    try:
        entry = build_multi_entry(fd, "result", "Nm", "A+B+C",
                                  {"A": "x", "B": "y", "C": "z"}, {
                                      "mode": "cross_clock", "grid": {"kind": "fixed", "step_s": .25},
                                      "methods": {"A": "linear", "B": "zoh", "C": "linear"},
                                  })
        prepared = prepare_multi_inputs(fd, entry)
        assert prepared.independent
        np.testing.assert_array_equal(prepared.time, [.25, .5, .75])
        assert replay(fd, [entry])[0].applied
        np.testing.assert_allclose(fd.logical_channels["result"]["values"], [14.5, 22., 29.5])
        child = build_multi_entry(fd, "child", "Nm", "D*2", {"D": "result"}, {"mode": "direct"})
        raw = ChannelEditLog([entry, child]).to_json()
        old = str(tmp_path / "first" / "tri.mf4")
        rebased = rebase_moved_edits(moved, raw, old)
        assert raw == ChannelEditLog([entry, child]).to_json()
        results = replay(moved, rebased)
        assert all(r.applied for r in results), [r.reason for r in results]
        np.testing.assert_allclose(moved.logical_channels["child"]["values"], [29., 44., 59.])
        assert not any(r.applied for r in replay(changed, rebase_moved_edits(changed, raw, old)))
        bad = raw[0]
        bad["name"] = "wrong"
        bad["bindings"][2]["token"] = bad["bindings"][1]["token"]
        rejected, = replay(fd, [bad])
        assert not rejected.applied and "C" in rejected.reason
    finally:
        for source in (fd, moved, changed):
            source.close_source()


def test_multi_native_moved_legacy_cross_clock_chain(tmp_path):
    from mf4_analyzer.io.channel_edit_log import build_multi_entry, rebase_moved_edits
    from mf4_analyzer.io.loader import DataLoader
    from mf4_analyzer.signal.channel_recipe import CrossClockIntent
    from tests._helpers.mf4_factory import write_signal_groups_mf4

    def load(folder):
        folder.mkdir()
        path = write_signal_groups_mf4(folder / "pair.mf4", [
            [("x", [0., 5., 10.], [0., .5, 1.])], [("y", [2., 6.], [0., 1.])],
        ])
        return DataLoader.load_mf4_native(str(path))

    fd, moved = load(tmp_path / "old"), load(tmp_path / "new")
    try:
        axes = tuple(fd.native_store.channel(ch).axis_id for ch in ("x", "y"))
        rev = fd.native_store.revision
        entries = [
            make_dual("pair", "", "add", "x", "y", source_revision=rev,
                      cross_clock=CrossClockIntent("a", ("linear", "zoh"), axes)),
            make_single("double", "", "scale", "pair", 2, source_revision=rev),
            make_single("shift", "", "time_shift", "pair", .05, source_revision=rev),
        ]
        assert all(r.applied for r in replay(fd, entries))
        entries += [
            build_multi_entry(fd, "both", "", "A+C", {"A": "pair", "C": "double"},
                              {"mode": "direct"}),
            build_multi_entry(fd, "late", "", "C+1", {"C": "shift"}, {"mode": "direct"}),
        ]
        edits = rebase_moved_edits(moved, ChannelEditLog(entries).to_json(), str(fd.filepath))
        results = replay(moved, edits)
        assert all(r.applied for r in results), [r.reason for r in results]
        np.testing.assert_array_equal(moved.logical_channels["both"]["values"], [6, 21, 48])
        np.testing.assert_array_equal(moved.logical_channels["late"]["values"], [3, 8, 17])
    finally:
        fd.close_source()
        moved.close_source()


@pytest.mark.parametrize("axis", [None, np.array(["bad"] * 4), np.array([np.nan] * 4)])
def test_multi_replay_rejects_invalid_table_time_without_aborting_log(axis):
    from mf4_analyzer.io.channel_edit_log import build_multi_entry

    fd = _fd()
    entry = build_multi_entry(fd, "out", "", "D+1", {"D": "torque"}, {"mode": "direct"})
    fd.time_array = axis
    bad, independent = replay(fd, [entry, make_single("abs", "", "abs", "speed", None)])
    assert not bad.applied and "时间轴" in bad.reason
    assert independent.applied


def test_multi_gap_survives_pointwise_children_and_replay(tmp_path):
    from mf4_analyzer.io.channel_edit_log import build_multi_entry
    from mf4_analyzer.io.loader import DataLoader
    from tests._helpers.mf4_factory import write_signal_groups_mf4

    t = np.arange(5) / 2
    path = write_signal_groups_mf4(tmp_path / "cut.mf4", [
        [("x", np.ones(5), t), ("y", np.zeros(5), t)],
        [("z", [2., 2., np.nan, 4., 4.], t)],
    ])
    fd = DataLoader.load_mf4_native(str(path))
    try:
        def add(name, other):
            return build_multi_entry(fd, name, "", "A+B+C", {"A": "x", "B": "y", "C": other},
                                     {"mode": "cross_clock", "grid": {"kind": "input", "var": "A"},
                                      "methods": dict.fromkeys("ABC", "linear")})

        first = add("first", "z")
        children = [make_single("positive", "", "abs", "first", None),
                    make_single("double", "", "scale", "positive", 2),
                    make_dual("twice", "", "add", "first", "first", method="direct")]
        results = replay(fd, ChannelEditLog([first, *children]).to_json())
        assert all(r.applied for r in results)
        for name in ("first", "positive", "double", "twice"):
            assert [(s.start, s.stop) for s in fd.logical_channels[name]["segments"]] == [(0, 2), (2, 4)]
        blocked, valid, selected = replay(fd, [
            make_expression("bad", "", "cumsum(A)", "twice", method="direct"),
            add("after", "positive").to_dict(),
            make_single("second", "", "abs", "first", None, segment=1),
        ])
        assert not blocked.applied and "缺口" in blocked.reason
        assert valid.applied and selected.applied
        np.testing.assert_array_equal(fd.logical_channels["after"]["time"], [0., .5, 1.5, 2.])
        np.testing.assert_array_equal(fd.logical_channels["after"]["values"], [4., 4., 6., 6.])
        part, = fd.logical_channels["second"]["segments"]
        assert (part.start, part.stop) == (0, 2)
    finally:
        fd.close_source()


@pytest.mark.parametrize("axis", ["generated", "ms", "manual", "single", "declared"])
def test_multi_time_requires_seconds_and_trusted_axis(axis):
    from mf4_analyzer.io.channel_edit_log import build_multi_entry

    data = pd.DataFrame({"x": [1., 1., 1.]})
    metadata = {}
    if axis in ("ms", "single"):
        data["time"] = [0., 1., 2.]
        metadata["time_column"] = "time"
    if axis == "single":
        data = data.iloc[:1]
    fd = FileData("test.csv", data, list(data), {"time": "ms" if axis == "ms" else "s"},
                  source_metadata=metadata, fs=4. if axis == "declared" else None)
    if axis == "manual":
        fd.rebuild_time_axis(4., reason="manual")
    entry = build_multi_entry(fd, "result", "", "C+t", {"C": "x"}, {"mode": "direct"})
    result, = replay(fd, [entry.to_dict()])
    if axis in ("ms", "generated"):
        assert not result.applied and "时间轴" in result.reason
    else:
        assert result.applied, result.reason
        np.testing.assert_array_equal(fd.data.result, [1.] if axis == "single" else [1., 1.25, 1.5])


def test_remove_preserves_exact_column_name():
    fd = _fd()
    fd.data["speed "] = np.ones(4)
    fd.channels.append("speed ")
    log = ChannelEditLog()
    log.record_remove(["speed "])
    assert replay(fd, log.to_json())[0].applied
    assert "speed " not in fd.channels and "speed" in fd.channels


@pytest.mark.parametrize("multi_first", [False, True])
def test_moved_mixed_recipe_rewrites_only_verified_legacy_clock(tmp_path, multi_first):
    import shutil
    from mf4_analyzer.io.channel_edit_log import build_multi_entry, rebase_moved_edits
    from mf4_analyzer.io.loader import DataLoader
    from mf4_analyzer.signal.channel_recipe import CrossClockIntent
    from tests._helpers.mf4_factory import write_signal_groups_mf4

    source = write_signal_groups_mf4(tmp_path / "source.mf4", [
        [("x", [0., 5., 10.], [0., .5, 1.])], [("y", [2., 6.], [0., 1.])],
    ])
    fd = DataLoader.load_mf4_native(str(source))
    try:
        def pair(name, left, axis):
            return make_dual(name, "", "add", left, "y", source_revision=fd.native_store.revision,
                             cross_clock=CrossClockIntent("a", ("linear", "zoh"),
                                                          (axis, fd.native_store.channel("y").axis_id)))

        if multi_first:
            first = build_multi_entry(fd, "pair", "", "A+C", {"A": "x", "C": "y"}, {
                "mode": "cross_clock", "grid": {"kind": "input", "var": "A"},
                "methods": {"A": "linear", "C": "zoh"},
            })
        else:
            first = pair("pair", "x", fd.native_store.channel("x").axis_id)
        assert replay(fd, [first])[0].applied
        if multi_first:
            doubled = make_single("doubled", "", "scale", "pair", 2,
                                  source_revision=fd.native_store.revision)
        else:
            doubled = build_multi_entry(fd, "doubled", "", "C*2", {"C": "pair"}, {"mode": "direct"})
        assert replay(fd, [doubled])[0].applied
        final = pair("final", "doubled", fd.logical_channels["doubled"]["axis_id"])
        assert replay(fd, [final])[0].applied
        follow = pair("follow", "final", fd.logical_channels["final"]["axis_id"])
        raw = ChannelEditLog([first, doubled, final, follow]).to_json()
    finally:
        fd.close_source()

    for index in range(2):
        dest = tmp_path / f"moved{index}.mf4"
        shutil.copyfile(source, dest)
        moved = DataLoader.load_mf4_native(str(dest))
        try:
            wrong = json.loads(json.dumps(raw[2]))
            wrong["name"] = "wrong"
            wrong["cross_clock"]["input_axes"][0] = "derived:tampered"
            saved = json.loads(json.dumps(raw))
            items = rebase_moved_edits(moved, raw + [wrong], str(source))
            assert raw == saved
            results = replay(moved, items)
            assert [r.applied for r in results] == [True, True, True, True, False]
            np.testing.assert_array_equal(moved.logical_channels["final"]["values"], [6, 16, 38])
            np.testing.assert_array_equal(moved.logical_channels["follow"]["values"], [8, 18, 44])
            assert results[2].entry.cross_clock.input_axes[0] == moved.logical_channels["pair"]["axis_id"]
            assert "来源" in results[-1].reason
            raw = [r.entry.to_dict() for r in results if r.applied]
            source = dest
        finally:
            moved.close_source()


@pytest.mark.parametrize("native", [False, True])
def test_multi_bad_binding_replay_identifies_the_variable_and_reason(native):
    from mf4_analyzer.io.channel_edit_log import build_multi_entry
    from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore

    fd = _fd()
    if native:
        store = NativeSignalStore.build("test", [AxisSpec("t", "t", "time", "s", np.arange(3.))],
                                        [ChannelSpec(0, 1, "speed", "t", np.arange(3.))])
        fd = FileData.from_native_store("test.mf4", store)
    try:
        raw = build_multi_entry(fd, "bad", "", "C*2", {"C": "speed"}, {"mode": "direct"}).to_dict()
        binding = raw["bindings"][0]
        if native:
            binding["representation"] = "invalid"
        else:
            del binding["channel"]
        bad, ok = replay(fd, [raw, make_single("ok", "", "abs", "speed", None)])
        assert bad.channel == "bad" and not bad.applied and ok.applied
        assert "C" in bad.reason and ("表示" if native else "channel") in bad.reason
    finally:
        fd.close_source()
