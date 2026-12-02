"""Verify physical ASC columns through the actual broker and Batch disk entry."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from mf4_analyzer.io.import_process import ImportProcessError, run_import
from tests._helpers.tabular_asc import winwert_text


def test_asc_worker_transfers_fields_and_structure_errors(tmp_path):
    path = tmp_path / "layout.asc"
    payload = winwert_text()
    path.write_text(payload)
    data, channels, units, fs, meta = run_import("load_ascii", str(path))
    assert channels == ["MotorTorqueActual", "Speed", "Pressure"]
    assert units == {"MotorTorqueActual": "Nm", "Speed": "rpm", "Pressure": "bar"}
    assert fs == 2000
    assert data.to_dict("list") == {
        "MotorTorqueActual": list(range(1, 11)),
        "Speed": list(range(20, 30)),
        "Pressure": list(range(300, 310)),
    }
    assert meta["import_diagnostics"]["state"] == "complete"

    from mf4_analyzer.io.import_limits import ImportLimits

    lines = payload.splitlines()
    lines[13] = lines[13][:21] + f"{'broken':>21}" + lines[13][42:]
    path.write_text("\n".join(lines))
    data, _, _, _, meta = run_import("load_ascii", str(path))
    assert np.isnan(data["Speed"].iloc[0])
    assert data["Speed"].iloc[1:].tolist() == list(range(21, 30))
    assert meta["import_diagnostics"]["issues"][0]["source_rows"] == [14]

    with pytest.raises(ImportProcessError) as failure:
        run_import("load_ascii", str(path), limits=ImportLimits(max_channels=2))
    assert failure.value.code == "resource_limit"

    path.write_text(payload.rstrip("\n") + "  999\n")
    with pytest.raises(ImportProcessError, match="第 23 行"):
        run_import("load_ascii", str(path))


def test_asc_batch_exports_selected_physical_samples_and_reports_bad_source(tmp_path):
    from dataclasses import replace

    from mf4_analyzer.batch import AnalysisPreset, BatchOutput, BatchRunner
    from mf4_analyzer.io.source_adapters import DEFAULT_SOURCE_ADAPTER_REGISTRY

    good, bad = (tmp_path / f"{name}.asc" for name in ("wide", "extra"))
    payload = winwert_text()
    good.write_text(payload)
    bad.write_text(payload.rstrip("\n") + "  999\n")
    source = DEFAULT_SOURCE_ADAPTER_REGISTRY.load_sources(good)[0]
    assert source.file_data.channel_units["Speed"] == "rpm"
    assert source.file_data.channel_units["Pressure"] == "bar"
    preset = replace(
        AnalysisPreset.free_config(
            name="ASC samples", method="time", target_signals=("Speed", "Pressure"),
            target_policy="available_per_source", outputs=BatchOutput(export_data=True),
        ),
        source_ids=("bad-asc", source.source_id),
        source_paths=(str(bad), str(good)),
    )
    result = BatchRunner({}).run(preset, tmp_path / "out")
    failed = [item for item in result.items if item.file_id == "bad-asc"]
    assert failed and all(item.status == "failed" and not item.data_path
                          and "第 23 行" in item.message for item in failed)
    completed = [item for item in result.items if item.file_id == source.source_id]
    assert len(completed) == 2
    for item in completed:
        assert item.status == "done", item.message
        data = pd.read_csv(Path(item.data_path))
        np.testing.assert_allclose(data["time_s"], np.arange(10) / 2000)
        start = {"Speed": 20, "Pressure": 300}[item.signal]
        assert data["value"].tolist() == list(range(start, start + 10))
