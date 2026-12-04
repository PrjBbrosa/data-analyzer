"""SampleOrigin semantics and its FileData lifecycle (spec 2026-12-04 §5)."""
from __future__ import annotations

import copy

import numpy as np
import pandas as pd
import pytest

from mf4_analyzer.io.file_data import FileData
from mf4_analyzer.io.sample_origin import SampleOrigin, SampleOriginTable


def _origin():
    return SampleOrigin(
        axis_length=6,
        slots=np.array([0, 2, 5], dtype=np.int32),
        offset_s=np.array([0.0, 0.001, -0.002], dtype=np.float32),
    )


def test_measured_rows_offsets_and_ranges():
    origin = _origin()
    assert origin.kind == "slots"
    assert [origin.is_measured(i) for i in range(6)] == [True, False, True, False, False, True]
    assert origin.offset_at(2) == pytest.approx(0.001)
    assert origin.offset_at(1) is None
    assert origin.offset_at(99) is None
    assert origin.measured_slots(1, 5).tolist() == [2]
    assert origin.measured_slots().tolist() == [0, 2, 5]
    assert origin.measured_mask().tolist() == [True, False, True, False, False, True]
    assert origin.nbytes == 3 * 4 * 2


def test_identity_origin_is_all_measured_with_zero_offset():
    origin = SampleOrigin(axis_length=4)
    assert origin.kind == "all"
    assert origin.offset_at(3) == 0.0
    assert origin.measured_slots(1, 3).tolist() == [1, 2]
    assert origin.measured_mask().all()


def test_without_offsets_keeps_rows_and_drops_offsets():
    origin = _origin().without_offsets()
    assert origin.is_measured(2)
    assert origin.offset_at(2) is None


def test_arrays_are_readonly_and_copies_are_free():
    origin = _origin()
    assert not origin.slots.flags.writeable
    assert copy.deepcopy(origin) is origin
    table = SampleOriginTable("shared-rate-snap-v2", 6, {"a": origin})
    assert copy.deepcopy(table) is table
    frame = pd.DataFrame({"a": np.zeros(6)})
    frame.attrs["sample_origin"] = table
    assert frame["a"].attrs["sample_origin"] is table


@pytest.mark.parametrize("slots, offsets", [
    (np.array([0, 0], np.int32), np.zeros(2, np.float32)),
    (np.array([0, 6], np.int32), np.zeros(2, np.float32)),
    (np.array([0, 1], np.int64), np.zeros(2, np.float32)),
    (np.array([0, 1], np.int32), np.zeros(3, np.float32)),
])
def test_invalid_origin_is_rejected(slots, offsets):
    with pytest.raises(ValueError):
        SampleOrigin(axis_length=6, slots=slots, offset_s=offsets)


def _fd(origin_table=None, rows=6):
    frame = pd.DataFrame({
        "Time": np.arange(rows) * 0.01,
        "a": np.arange(rows, dtype=float),
        "b": np.arange(rows, dtype=float),
    })
    return FileData(
        "c.mf4", frame, ["Time", "a", "b"], {},
        source_metadata={"source_kind": "mdf", "time_column": "Time"},
        sample_origin=origin_table,
    )


def test_file_data_hit_miss_and_other_formats():
    table = SampleOriginTable("shared-rate-snap-v2", 6, {
        "a": _origin(), "b": SampleOrigin(axis_length=6),
    })
    fd = _fd(table)
    assert fd.sample_origin_for("a") is table.channels["a"]
    assert fd.sample_origin_for("b").kind == "all"
    assert fd.sample_origin_for("Time") is None
    assert fd.sample_origin_for("missing") is None
    assert _fd(None).sample_origin_for("a") is None


def test_file_data_ignores_an_origin_for_another_frame(caplog):
    table = SampleOriginTable("shared-rate-snap-v2", 5, {
        "a": SampleOrigin(axis_length=5),
    })
    fd = _fd(table, rows=6)
    assert fd.sample_origin_for("a") is None
    assert "ignoring sample origin" in caplog.text


def test_file_data_time_rebuild_withdraws_offsets():
    table = SampleOriginTable("shared-rate-snap-v2", 6, {"a": _origin()})
    fd = _fd(table)
    assert fd.sample_origin_for("a").offset_at(2) == pytest.approx(0.001)
    fd.rebuild_time_axis(50.0)
    origin = fd.sample_origin_for("a")
    assert origin.is_measured(2)
    assert origin.offset_at(2) is None


def test_file_data_deleted_and_derived_channels_have_no_origin():
    from mf4_analyzer.io.channel_edit_log import _drop

    table = SampleOriginTable("shared-rate-snap-v2", 6, {"a": _origin(), "b": _origin()})
    fd = _fd(table)
    _drop(fd, "a")
    assert fd.sample_origin_for("a") is None

    class _Log:
        def active_derive(self, name):
            return object() if name == "b" else None

    fd.channel_edits = _Log()
    assert fd.sample_origin_for("b") is None
