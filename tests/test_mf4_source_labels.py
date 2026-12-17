"""Source numbering must never change public or physical channel identity."""
import numpy as np
import pytest
from asammdf import MDF, Signal
from asammdf.blocks.source_utils import Source

from mf4_analyzer.io.loader import DataLoader
from tests._helpers.mf4_factory import write_array_mf4, write_source_path_mf4


@pytest.mark.parametrize("paths", [("电机.A", "电机.a"), ("电机.a", "电机.A")])
def test_labels_preserve_values_names_and_occurrences(tmp_path, paths):
    signals = [
        ("m.T", "V", paths[0], [1, 2, 3, 4]),
        ("m.T", "V", paths[1], [5, 6, 7, 8]),
        ("m.T", "V", paths[1], [9, 10, 11, 12]),
        ("only", "V", paths[1], [13, 14, 15, 16]),
    ]
    path = write_source_path_mf4(tmp_path / "multi.mf4", channels=signals)
    frame, names, units = DataLoader.load_mf4(path)
    meta = frame.attrs["source_metadata"]
    native = DataLoader.load_mf4_native(path)
    public = [f"{paths[0]}.m.T", f"{paths[1]}.m.T", f"{paths[1]}.m.T [0:3]", "only"]
    assert names == ["Time", *public]
    assert native.channels == ["m.T [0:1]", "m.T [0:2]", "m.T [0:3]", "only"]
    t = [0., 0.01, 0.02, 0.03]
    np.testing.assert_array_equal(frame["Time"], t)
    for index, (name, record, signal) in enumerate(zip(
        public, native.native_store.channels(), signals, strict=True
    ), 1):
        assert meta["channel_metadata"][name]["physical_occurrence"] == (0, index)
        assert (record.physical_key.group, record.physical_key.index) == (0, index)
        assert record.unit == units[name] == "V"
        assert record.validity is None
        np.testing.assert_array_equal(native.native_store.axis(record.axis_id).values, t)
        for values in (frame[name], record.raw, record.physical):
            np.testing.assert_array_equal(values, signal[3])
    for metadata, keys in ((meta, public), (native.source_metadata, native.channels)):
        assert metadata["mf4_source_labels"] == {
            "enabled": True, "paths": list(paths),
            "channels": dict(zip(keys, [["m.T", 1], ["m.T", 2], ["m.T", 2], ["only", 2]])),
        }


def test_mode_specific_skips_do_not_renumber_sources(tmp_path):
    path = tmp_path / "groups.mf4"
    with MDF(version="4.10") as mdf:
        for name, source, samples, dt in [
            ("empty", "never", [], 1.),
            ("note", "comment", [b"x", b"y"], 1.),
            ("first", "X", [1, 2, 3, 4], 1.),
            ("single", "Y", [1], 1.),
            ("slow", "Z", [2, 3], 2.),
            ("last", "X", [7, 8], 2.),
        ]:
            mdf.append([Signal(
                samples=np.asarray(samples), timestamps=np.arange(len(samples)) * dt,
                name=name, encoding="latin-1" if name == "note" else None,
                source=Source("", source, "", Source.SOURCE_ECU, Source.BUS_TYPE_CAN),
            )])
        mdf.save(path, overwrite=True)
    frame, _, _ = DataLoader.load_mf4(path)
    shared = frame.attrs["source_metadata"]["mf4_source_labels"]
    native = DataLoader.load_mf4_native(path).source_metadata["mf4_source_labels"]
    assert shared["paths"] == native["paths"] == ["X", "Y", "Z"]
    assert shared["enabled"] and native["enabled"]
    assert shared["channels"] == {"first": ["first", 1], "slow": ["slow", 3], "last": ["last", 1]}
    assert native["channels"]["single"] == ["single", 2]
    for key, value in shared["channels"].items():
        assert native["channels"][key] == value


def test_unknown_paths_do_not_enable_labels(tmp_path):
    path = write_source_path_mf4(tmp_path / "one.mf4", channels=[
        (name, "V", source, [1, 2, 3, 4])
        for name, source in [("blank", "   "), ("missing", ""), ("x.y", "only")]
    ])
    frame, _, _ = DataLoader.load_mf4(path)
    for meta in (frame.attrs["source_metadata"], DataLoader.load_mf4_native(path).source_metadata):
        assert meta["mf4_source_labels"] == {
            "paths": ["only"], "enabled": False,
            "channels": {"blank": ["blank", 0], "missing": ["missing", 0], "x.y": ["x.y", 1]},
        }


def test_expanded_array_coordinates_keep_their_names(tmp_path):
    path = tmp_path / "array.mf4"
    write_array_mf4(path, (2, 3))
    native = DataLoader.load_mf4_native(path)
    labels = native.source_metadata["mf4_source_labels"]
    assert len(labels["channels"]) == 6
    for record in native.native_store.channels():
        assert labels["channels"][record.public_name][0] == record.original_name


def test_double_digit_numbers_and_unknown_source_do_not_collide(tmp_path):
    sources = [f"Bus.{i}" for i in range(10, -1, -1)]
    path = write_source_path_mf4(tmp_path / "many.mf4", channels=[
        (f"signal{i}", "V", source, [1, 2, 3, 4])
        for i, source in enumerate(["", *sources])
    ])
    frame, _, _ = DataLoader.load_mf4(path)
    for meta in (frame.attrs["source_metadata"], DataLoader.load_mf4_native(path).source_metadata):
        labels = meta["mf4_source_labels"]
        assert labels["enabled"]
        assert labels["paths"] == sources
        assert labels["channels"] == {f"signal{i}": [f"signal{i}", i] for i in range(12)}
