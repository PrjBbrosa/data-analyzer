"""Evidence-based ASCII loader coverage."""

import pytest

from mf4_analyzer.io.loader import DataLoader


def _fixed_width_text(*, signature=True, interval=True):
    lines = [
        "WinWertASCIIDaten" if signature else "Generic fixed-width export",
        "2026-07-15\tcapture.asc",
        "capture",
        "",
        "",
        "",
        "0.000500" if interval else "metadata",
        "0",
        "2",
        f"{8:17}{8:17}",
        f"{0:17}{0:17}",
        f"{'Load':>17}{'Speed':>17}",
        f"{'Nm':>17}{'rpm':>17}",
    ]
    lines.extend(
        f"{float(i):17.6E}{float(i * 10):17.6E}"
        for i in range(8)
    )
    return "\n".join(lines) + "\n"


def test_load_ascii_keeps_delimited_time_table(tmp_path):
    path = tmp_path / "table.asc"
    path.write_text("Time\tSpeed\n0.0\t10\n0.1\t11\n", encoding="utf-8")

    data, channels, units, fs, metadata = DataLoader.load_ascii(path)

    assert channels == ["Time", "Speed"]
    assert list(data["Speed"]) == [10, 11]
    assert units == {}
    assert fs is None
    assert metadata["ascii_kind"] == "delimited"


def test_load_ascii_reads_verified_fixed_width_metadata(tmp_path):
    path = tmp_path / "fixed.asc"
    path.write_text(_fixed_width_text(), encoding="utf-8")

    data, channels, units, fs, metadata = DataLoader.load_ascii(path)

    assert channels == ["Load", "Speed"]
    assert list(data.iloc[0]) == [0.0, 0.0]
    assert units == {"Load": "Nm", "Speed": "rpm"}
    assert fs == pytest.approx(2000.0)
    assert metadata["ascii_kind"] == "fixed_width"
    assert metadata["ascii_confidence"] == "high"


def test_load_ascii_rejects_fixed_width_without_time_evidence(tmp_path):
    path = tmp_path / "unknown_rate.asc"
    path.write_text(_fixed_width_text(signature=False, interval=False), encoding="utf-8")

    with pytest.raises(ValueError, match="sampling rate"):
        DataLoader.load_ascii(path)


def test_load_ascii_does_not_mistake_unheaded_numeric_text_for_table(tmp_path):
    path = tmp_path / "numbers.asc"
    path.write_text("\n".join("1.0 2.0" for _ in range(8)), encoding="utf-8")

    with pytest.raises(ValueError, match="ASCII"):
        DataLoader.load_ascii(path)


def test_load_ascii_rejects_canoe_asc_with_actionable_message(tmp_path):
    pytest.importorskip("can", reason="python-can not installed (win32-gated)")
    from tests._helpers.blf_factory import write_sample_asc

    path = write_sample_asc(tmp_path / "canoe.asc", n=2)
    with pytest.raises(ValueError, match="CANoe CAN 总线日志"):
        DataLoader.load_ascii(path)


@pytest.mark.parametrize("sample_index", [0, 7])
def test_verified_fixed_width_layout_keeps_bad_signal_sample(tmp_path, sample_index):
    import numpy as np

    lines = _fixed_width_text().splitlines()
    lines[13 + sample_index] = f"{'broken':>17}{float(sample_index * 10):17.6E}"
    path = tmp_path / "gap.asc"
    path.write_text("\n".join(lines) + "\n")
    data, channels, _, fs, metadata = DataLoader.load_ascii(path)
    assert channels == ["Load", "Speed"]
    assert len(data) == 8 and fs == pytest.approx(2000.)
    assert np.isnan(data["Load"].iloc[sample_index])
    assert data["Speed"].tolist() == [i * 10 for i in range(8)]
    assert metadata["import_diagnostics"]["state"] == "partial"


@pytest.mark.parametrize("width", [17, 21])
def test_winwert_preserves_fields_when_metadata_uses_different_width(tmp_path, width):
    from tests._helpers.tabular_asc import winwert_text

    path = tmp_path / "layout.asc"
    path.write_text(winwert_text(data_width=width), encoding="utf-8")
    data, channels, units, fs, metadata = DataLoader.load_ascii(path)
    assert channels == ["MotorTorqueActual", "Speed", "Pressure"]
    assert units == {"MotorTorqueActual": "Nm", "Speed": "rpm", "Pressure": "bar"}
    assert fs == 2000
    assert data.to_dict("list") == {
        "MotorTorqueActual": list(range(1, 11)),
        "Speed": list(range(20, 30)),
        "Pressure": list(range(300, 310)),
    }
    assert metadata["import_diagnostics"]["state"] == "complete"


@pytest.mark.parametrize("columns,count", [(1, 1), (1, 10), (2, 3)])
def test_winwert_reads_short_and_single_signal_tables(tmp_path, columns, count):
    from tests._helpers.tabular_asc import winwert_text

    path = tmp_path / "short.asc"
    path.write_text(winwert_text(count=count, names=("Force", "Speed")[:columns],
                                 units=("N", "rpm")[:columns]), encoding="utf-8")
    data, channels, _, fs, _ = DataLoader.load_ascii(path)
    assert channels == ["Force", "Speed"][:columns]
    assert data["Force"].tolist() == list(range(1, count + 1))
    assert fs == 2000


def test_tab_delimited_table_keeps_sparse_last_field(tmp_path):
    from math import isnan

    path = tmp_path / "sparse.asc"
    rows = ["Time\tAxle1_TorqueActual\tPressure"]
    rows.extend(f"{i/10:.2f}\t{i+10:.2f}\t" + (str(i+20) if i >= 8 else "") for i in range(10))
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    data, channels, _, _, meta = DataLoader.load_ascii(path)
    assert channels == ["Time", "Axle1_TorqueActual", "Pressure"]
    assert all(isnan(value) for value in data["Pressure"].iloc[:8])
    assert data["Pressure"].iloc[8:].tolist() == [28, 29]
    assert meta["ascii_kind"] == "delimited"
    assert meta["import_diagnostics"]["issues"][0]["source_rows"] == list(range(2, 10))


@pytest.mark.parametrize("ext", ["asc", "csv", "fdc"])
def test_delimited_units_follow_physical_occurrence(tmp_path, ext):
    from mf4_analyzer.io.source_adapters import DEFAULT_SOURCE_ADAPTER_REGISTRY

    path = tmp_path / f"duplicates.{ext}"
    path.write_text("Time;Torque;Torque\ns;Nm;mNm\n0;1;100\n1;2;200\n", encoding="utf-8")
    fd = DEFAULT_SOURCE_ADAPTER_REGISTRY.load_sources(path)[0].file_data
    assert fd.channels == ["Time", "Torque", "Torque.1"]
    assert fd.channel_units == {"Time": "s", "Torque": "Nm", "Torque.1": "mNm"}
    assert fd.data["Torque"].tolist() == [1, 2]
    assert fd.data["Torque.1"].tolist() == [100, 200]


@pytest.mark.parametrize("count", [310, 5300])
@pytest.mark.parametrize("extra", ["  999", "E+02"])
def test_fixed_width_checks_records_beyond_prefix(tmp_path, count, extra):
    from tests._helpers.tabular_asc import winwert_text

    path = tmp_path / "drift.asc"
    path.write_text(winwert_text(count=count, data_width=17).rstrip("\n") + extra + "\n",
                    encoding="utf-8")
    with pytest.raises(ValueError, match=f"第 {count + 13} 行"):
        DataLoader.load_ascii(path)


def test_fixed_width_keeps_last_header_suffix(tmp_path):
    from tests._helpers.tabular_asc import winwert_text

    path = tmp_path / "suffix.asc"
    path.write_text(winwert_text(data_width=17).replace("Pressure\n", "PressureReferenceSuffix\n"),
                    encoding="utf-8")
    data, channels, units, _, _ = DataLoader.load_ascii(path)
    assert channels[-1] == "PressureReferenceSuffix"
    assert units[channels[-1]] == "bar"
    assert data[channels[-1]].tolist() == list(range(300, 310))


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "gb18030"])
def test_winwert_independent_header_padding_and_unicode_suffixes(tmp_path, encoding):
    from tests._helpers.tabular_asc import winwert_text

    names = ("Axle Front Torque 左", "Axle Front Torque 右", "Pressure")
    lines = winwert_text(data_width=25, names=names).splitlines()
    lines[11] = "".join(f"{name:>28}" for name in names)
    path = tmp_path / "encoded.asc"
    path.write_bytes(("\r\n".join(lines) + "\r\n").encode(encoding))
    data, channels, units, _, _ = DataLoader.load_ascii(path)
    assert channels == list(names)
    assert units == dict(zip(names, ("Nm", "rpm", "bar")))
    assert data.iloc[0].tolist() == [1, 20, 300]


def test_fixed_width_preserves_explicit_time_and_declared_gap(tmp_path):
    from math import isnan

    from mf4_analyzer.io.file_data import FileData
    from tests._helpers.tabular_asc import winwert_text

    lines = winwert_text(data_width=17, names=("Time", "Speed", "Pressure"),
                         units=("ms", "rpm", "bar")).splitlines()
    for i in range(10):
        lines[i + 13] = f"{(i*i+100):17.6E}{float(i-3):17.6E}{'bad':>17}   "
    # One cell is invalid; the original time origin and row remain readable.
    lines[13] = f"{100:17.6E}{'bad':>17}{'bad':>17}"
    path = tmp_path / "time.asc"
    path.write_text("\n".join(lines), encoding="utf-8")
    data, channels, units, fs, meta = DataLoader.load_ascii(path)
    fd = FileData(str(path), data, channels, units, fs=fs, source_metadata=meta)
    assert channels == ["Time", "Speed"]
    assert fd.time_array.tolist() == pytest.approx([(i*i+100)/1000 for i in range(10)])
    assert isnan(data["Speed"].iloc[0])
    assert data["Speed"].iloc[1:].tolist() == list(range(-2, 7))
    assert meta["skipped_channels"] == [
        {"name": "Pressure", "reason": "no-finite-samples", "column_index": 2},
    ]


def test_generic_fixed_width_named_time_keeps_units_and_start(tmp_path):
    path = tmp_path / "generic.asc"
    lines = [f"{'Time':>17}{'Front Axle Speed':>17}", f"{'ms':>17}{'rpm':>17}"]
    lines.extend(f"{(100+i*i):17.6E}{(1000-i):17.6E}" for i in range(8))
    path.write_text("\n".join(lines), encoding="utf-8")
    data, channels, units, fs, _ = DataLoader.load_ascii(path)
    assert channels == ["Time", "Front Axle Speed"]
    assert units == {"Time": "s", "Front Axle Speed": "rpm"}
    assert fs is None
    assert data["Time"].tolist() == pytest.approx([(100+i*i)/1000 for i in range(8)])


def test_delimited_asc_reports_the_conflicting_physical_line(tmp_path):
    path = tmp_path / "ragged.asc"
    path.write_text('Time;"Axle; angle";Pressure\n0,1;1,5;20,1\n0,2;1,6;20,2\n0,3;1,7\n')
    with pytest.raises(ValueError, match="第 4 行"):
        DataLoader.load_ascii(path)


def test_asc_fails_when_header_names_run_together(tmp_path):
    from tests._helpers.tabular_asc import winwert_text

    path = tmp_path / "joined.asc"
    path.write_text(winwert_text(data_width=17, names=("A"*17, "B"*17, "C"*17)))
    with pytest.raises(ValueError, match="列布局不明确"):
        DataLoader.load_ascii(path)


def test_fixed_width_uses_existing_resource_budget(tmp_path):
    from mf4_analyzer.io.import_limits import ImportLimits, ImportResourceError, budget_context
    from tests._helpers.tabular_asc import winwert_text

    path = tmp_path / "budget.asc"
    path.write_text(winwert_text())
    with budget_context(ImportLimits(max_channels=2)):
        with pytest.raises(ImportResourceError):
            DataLoader.load_ascii(path)


def test_delimited_asc_keeps_quoted_separator_and_decimal_comma(tmp_path):
    path = tmp_path / "quoted.asc"
    path.write_text('Time;"Axle; angle";Pressure\n0,1;1,5;20,1\n0,2;1,6;20,2\n')
    data, channels, units, _, _ = DataLoader.load_ascii(path)
    assert channels == ["Time", "Axle; angle", "Pressure"]
    assert units == {}
    assert data.to_dict("list") == {"Time": [0.1, 0.2], "Axle; angle": [1.5, 1.6],
                                    "Pressure": [20.1, 20.2]}


def test_delimited_units_follow_existing_suffixed_name(tmp_path):
    path = tmp_path / "suffix.asc"
    path.write_text("Time;Torque;Torque;Torque.1\ns;Nm;;mNm\n0;1;2;300\n1;4;5;600\n")
    data, channels, units, _, _ = DataLoader.load_ascii(path)
    assert channels == ["Time", "Torque", "Torque.2", "Torque.1"]
    assert units == {"Time": "s", "Torque": "Nm", "Torque.1": "mNm"}
    assert data["Torque.2"].tolist() == [2, 5]


@pytest.mark.parametrize("text", ["", "Signal\n1\n2\n", "Time;Force\n0;2\n0;4\n"])
def test_asc_rejects_empty_unsupported_or_invalid_time_table(tmp_path, text):
    path = tmp_path / "invalid.asc"
    path.write_text(text)
    with pytest.raises(ValueError, match="ASCII|时间"):
        DataLoader.load_ascii(path)
