"""Source labels must survive the worker boundary without changing public keys."""

import numpy as np
import pytest

from mf4_analyzer.io.import_process import run_import
from mf4_analyzer.io.import_transport import (
    ImportTransportError, read_import_result, write_import_result,
)
from mf4_analyzer.io.loader import DataLoader
from mf4_analyzer.io.source_adapters import SourceAdapterRegistry
from tests._helpers.mf4_factory import write_source_path_mf4, write_text_to_value_mf4


_TRANSFER = dict(request_id="source-labels", max_bytes=2**20)
_PATHS = ["Z.来源." + "x" * 300, "A.来源"]
_VALUES = (
    ("sig", "V", _PATHS[0], (1, 3, 5, 7)),
    ("sig", "V", _PATHS[1], (2, 4, 6, 8)),
    ("extra", "V", _PATHS[1], (10, 11, 12, 13)),
    ("unknown", "V", "", (21, 22, 23, 24)),
)


@pytest.fixture
def path(tmp_path):
    return str(write_source_path_mf4(tmp_path / "demo.mf4", channels=_VALUES))


def _expected(names):
    return {
        "paths": list(_PATHS),
        "channels": {public: [name, number] for public, (name, _, _, _), number
                     in zip(names, _VALUES, (1, 2, 2, 0), strict=True)},
        "enabled": True,
    }


@pytest.mark.parametrize("native", [True, False])
def test_broker_keeps_signal_sources_and_distinct_values(path, native):
    if native:
        fd = run_import("load_mf4_native", path)
        names = ["sig [0:1]", "sig [0:2]", "extra", "unknown"]
    else:
        adapter = SourceAdapterRegistry.default().adapter_for(path)
        fd = adapter._loaded_single(path, run_import("load_mf4", path)).file_data
        names = [f"{source}.sig" for source in _PATHS] + ["extra", "unknown"]
    assert fd.source_metadata["mf4_source_labels"] == _expected(names)
    for index, name in enumerate(names, start=1):
        assert fd.channel_metadata[name]["physical_occurrence"] == (0, index)
        values = fd.native_store.channel(name).raw if native else fd.data[name]
        np.testing.assert_array_equal(values, _VALUES[index - 1][-1])


def test_native_labels_are_optional_and_round_trip(path, tmp_path):
    fd = DataLoader.load_mf4_native(path)
    fd.source_metadata.pop("mf4_source_labels", None)
    write_import_result(fd, tmp_path / "old", **_TRANSFER)
    old = read_import_result(tmp_path / "old", **_TRANSFER)
    assert "mf4_source_labels" not in old.source_metadata
    labels = _expected(fd.channels)
    fd.source_metadata["mf4_source_labels"] = labels
    write_import_result(fd, tmp_path / "new", **_TRANSFER)
    new = read_import_result(tmp_path / "new", **_TRANSFER)
    assert new.source_metadata["mf4_source_labels"] == labels
    assert new.channel_metadata == old.channel_metadata


@pytest.mark.parametrize("change", [
    {"paths": ["a", "a"]}, {"paths": ["a", " "]}, {"paths": [1, "b"]},
    {"enabled": False}, {"enabled": 1},
])
def test_reject_inconsistent_source_table(path, tmp_path, change):
    fd = DataLoader.load_mf4_native(path)
    fd.source_metadata["mf4_source_labels"] = {**_expected(fd.channels), **change}
    write_import_result(fd, tmp_path, **_TRANSFER)
    with pytest.raises(ImportTransportError, match="MF4 source"):
        read_import_result(tmp_path, **_TRANSFER)


@pytest.mark.parametrize("native", [True, False])
@pytest.mark.parametrize("bad_pair", [["sig", 3], ["sig", True], ["sig", -1], ["sig"]])
def test_reject_malformed_channel_reference(path, tmp_path, native, bad_pair):
    if native:
        result = DataLoader.load_mf4_native(path)
        metadata, names = result.source_metadata, result.channels
    else:
        result = DataLoader.load_mf4(path)
        metadata, names = result[0].attrs["source_metadata"], result[1][1:]
    labels = _expected(names)
    labels["channels"][names[0]] = bad_pair
    metadata["mf4_source_labels"] = labels
    write_import_result(result, tmp_path, **_TRANSFER)
    with pytest.raises(ImportTransportError, match="MF4 source"):
        read_import_result(tmp_path, **_TRANSFER)


@pytest.mark.parametrize("text_first", [False, True])
def test_text_to_value_channel_is_numbered_and_does_not_block_the_import(tmp_path, text_first):
    path = str(write_text_to_value_mf4(tmp_path / "switch.mf4", text_first=text_first))
    numbers = {"torque": 2, "gear": 1} if text_first else {"torque": 1, "gear": 2}

    frame, names, _units = run_import("load_mf4", path)
    native = run_import("load_mf4_native", path)

    assert set(names) == {"Time", "torque", "gear"}
    np.testing.assert_array_equal(frame["gear"], [0.0, 1.0, 1.0, 0.0])
    labels = frame.attrs["source_metadata"]["mf4_source_labels"]
    assert labels["channels"] == {name: [name, number] for name, number in numbers.items()}
    assert labels["enabled"] is True
    # The native read does not publish the switch, but must not renumber torque.
    assert native.source_metadata["mf4_source_labels"]["channels"] == {
        "torque": ["torque", numbers["torque"]],
    }
