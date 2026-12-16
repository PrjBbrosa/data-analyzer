"""Small inputs and allocation spies for non-MDF loader admission."""
from pathlib import Path
from types import SimpleNamespace
import zipfile

import numpy as np
import pandas as pd
import pytest

from mf4_analyzer.io.import_limits import ImportLimits, ImportResourceError, budget_context
from mf4_analyzer.io.loader import DataLoader


def _limits(memory=1024 * 1024, **kwargs):
    return ImportLimits(max_memory_bytes=memory, **kwargs)


def _forbidden(*args, **kwargs):
    pytest.fail("payload materialized before budget admission")


def test_ascii_header_never_reads_whole_text(tmp_path, monkeypatch):
    from tests.test_ascii_loader import _fixed_width_text
    path = tmp_path / "fixed.asc"
    path.write_text(_fixed_width_text())
    monkeypatch.setattr(Path, "read_text", _forbidden)
    data, channels, units, fs, _ = DataLoader.load_ascii(path)
    assert channels == ["Load", "Speed"] and fs == 2000.
    assert len(data) == 8 and units["Load"] == "Nm"


def test_csv_units_never_read_whole_text(tmp_path, monkeypatch):
    path = tmp_path / "units.csv"
    path.write_text("Time,Signal\ns,N\n0,1\n1,2\n")
    monkeypatch.setattr(Path, "read_text", _forbidden)
    data, _, units = DataLoader.load_csv(path)
    assert units == {"Time": "s", "Signal": "N"}
    assert data["Signal"].tolist() == [1, 2]


def test_csv_fallback_probes_only_bounded_prefix(tmp_path, monkeypatch):
    path = tmp_path / "fallback.csv"
    path.write_text("Time,Signal\n" + "".join(f"{i},{i}\n" for i in range(50)))
    monkeypatch.setattr("mf4_analyzer.io.csv_format.sniff_csv_layout", lambda p: None)
    original = pd.read_csv
    calls = []
    def checked_read(*args, **kwargs):
        if not calls:
            assert kwargs.get("nrows") == 10
            assert not isinstance(args[0], (str, Path)), "fallback should use the bounded text prefix"
        calls.append(kwargs)
        return original(*args, **kwargs)
    monkeypatch.setattr(pd, "read_csv", checked_read)
    data, _, _ = DataLoader.load_csv(path)
    assert len(data) == 50


@pytest.mark.parametrize("kind", ["csv", "ascii"])
def test_table_budget_rejects_before_pandas(tmp_path, monkeypatch, kind):
    path = tmp_path / f"limited.{kind}"
    if kind == "csv":
        path.write_text("Time,Signal\n" + "".join(f"{i},{i}\n" for i in range(100)))
        read = DataLoader.load_csv
        monkeypatch.setattr(pd, "read_csv", _forbidden)
    else:
        from tests.test_ascii_loader import _fixed_width_text
        path.write_text(_fixed_width_text())
        read = DataLoader.load_ascii
        monkeypatch.setattr(pd, "read_fwf", _forbidden)
    with budget_context(_limits(64)), pytest.raises(ImportResourceError):
        read(path)


@pytest.mark.parametrize("kind", ["csv", "fdc", "delimited_asc", "fixed_asc"])
def test_table_memory_preflight_counts_without_materializing_samples(tmp_path, monkeypatch, kind):
    from tests.test_ascii_loader import _fixed_width_text

    is_ascii = kind.endswith("asc")
    path = tmp_path / ("source.asc" if is_ascii else f"source.{kind}")
    path.write_text(_fixed_width_text() if kind == "fixed_asc" else
                    "Time,Signal\ns,N\n" + "".join(f"{i},{2*i}\n" for i in range(800)))
    read = DataLoader.load_ascii if is_ascii else DataLoader.load_csv
    with budget_context(_limits(1024**2)) as ordinary:
        read(path)
    monkeypatch.setattr(pd, "read_csv", _forbidden)
    monkeypatch.setattr(pd, "read_fwf", _forbidden)
    with budget_context(_limits(1024**2)) as probe:
        estimate = read(path, _estimate_memory=True)
    assert probe.used_bytes == 0
    assert estimate["basis"] == ("table_ascii" if is_ascii else "csv")
    assert estimate["ledger_bytes"] == ordinary.used_bytes
    assert estimate["worker_bytes"] >= estimate["ledger_bytes"]
    assert estimate["receive_bytes"] >= estimate["output_bytes"] + estimate["prepare_bytes"]


def test_table_memory_preflight_rejects_late_invalid_record(tmp_path, monkeypatch):
    path = tmp_path / "invalid.csv"
    path.write_text("Time,Signal\n" + "".join(f"{i},{i}\n" for i in range(100)) + "100,1,2\n")
    monkeypatch.setattr(pd, "read_csv", _forbidden)
    with budget_context(_limits(1024**2)), pytest.raises(ValueError, match="列数不一致"):
        DataLoader.load_csv(path, _estimate_memory=True)


def test_csv_memory_preflight_requires_time_column_or_explicit_rate(tmp_path):
    path = tmp_path / "untimed.csv"
    path.write_text("Speed,Signal\n" + "".join(f"{i},{i}\n" for i in range(20)))
    with budget_context(_limits(1024**2)):
        assert DataLoader.load_csv(path, _estimate_memory=True) is None
        assert DataLoader.load_csv(path, _estimate_memory=True, sampling_rate=20)["basis"] == "csv"


def test_delimited_ascii_preserves_resource_error(tmp_path):
    path = tmp_path / "limited.asc"
    path.write_text("Time,Signal\n0,1\n1,2\n")
    with budget_context(_limits(1)), pytest.raises(ImportResourceError):
        DataLoader.load_ascii(path)


def test_excel_zip_declared_size_rejected_before_parser(tmp_path, monkeypatch):
    path = tmp_path / "small-compressed.xlsx"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/worksheets/sheet1.xml", b" " * 200_000)
    assert path.stat().st_size < 4096
    monkeypatch.setattr(pd, "read_excel", _forbidden)
    with budget_context(_limits(4096)), pytest.raises(ImportResourceError):
        DataLoader.load_excel(path)


def test_tdms_metadata_rejects_before_read(tmp_path, monkeypatch):
    from nptdms import ChannelObject, TdmsFile, TdmsWriter
    path = tmp_path / "limited.tdms"
    with TdmsWriter(path) as writer:
        writer.write_segment([ChannelObject("G", "Signal", np.arange(100.), {"wf_increment": .1})])
    monkeypatch.setattr(TdmsFile, "read", _forbidden)
    with budget_context(_limits(256)), pytest.raises(ImportResourceError):
        DataLoader.load_tdms(path)


def _audio(monkeypatch, arrays, *, samples=8, channels=2):
    av = pytest.importorskip("av")
    converted = []
    class Frame:
        sample_rate = 8000
        def __init__(self, arr):
            self.arr = arr
            self.samples = samples
            self.layout = SimpleNamespace(channels=tuple(range(channels)))
        def to_ndarray(self):
            converted.append(self.arr.shape)
            return self.arr
    class Resampler:
        def __init__(self, **kwargs):
            pass
        def resample(self, frame):
            return [] if frame is None else [frame]
    stream = SimpleNamespace(rate=8000, channels=channels, layout=None,
                             codec_context=SimpleNamespace(name="test", rate=8000, layout=None))
    container = SimpleNamespace(streams=SimpleNamespace(audio=[stream]),
                                format=SimpleNamespace(name="test"), closed=False)
    container.decode = lambda stream: iter(Frame(a) for a in arrays)
    def close():
        container.closed = True
    container.close = close
    monkeypatch.setattr(av, "open", lambda path: container)
    monkeypatch.setattr(av, "AudioResampler", Resampler)
    return converted, container


def test_audio_declared_frame_budget_precedes_ndarray(tmp_path, monkeypatch):
    converted, container = _audio(monkeypatch, [np.zeros((2, 8), dtype="f4")])
    with budget_context(_limits(32)), pytest.raises(ImportResourceError):
        DataLoader.load_audio_video("tiny.wav")
    assert converted == [] and container.closed


@pytest.mark.parametrize("shape", [(1, 8), (3, 8), (8, 2), (2, 2, 4), (16,), (2, 7)])
def test_audio_shape_mismatch_is_not_reshaped_or_truncated(monkeypatch, shape):
    _, container = _audio(monkeypatch, [np.zeros(shape, dtype="f4")])
    with pytest.raises(ValueError, match="通道|维度|样本"):
        DataLoader.load_audio_video("mismatch.wav")
    assert container.closed


def test_head_rpm_injection_admitted_before_interp(tmp_path, monkeypatch):
    from tests._helpers.head_hdf_factory import write_head_hdf
    path = write_head_hdf(tmp_path / "rpm.hdf", n_scans=4, channels=[
        {"name": "acc", "factor": 2, "samples": np.arange(8.), "quantity": "acceleration", "unit": "m/s2", "calibration": 1.},
        {"name": "rpm", "factor": 1, "samples": np.arange(4.) + 1., "quantity": "speed of rotation", "unit": "deg/s", "calibration": 1.},
    ])
    # Since df9f075b the HEAD reader admits the whole file once, up front
    # (parse_head_hdf(_admit_layout=...)), RPM injection included. So the
    # edge is the full-load reservation: one byte short must refuse before
    # any interpolation runs; exactly enough must load and interpolate.
    real_interp = np.interp
    interp_calls = []

    def counting_interp(*args, **kwargs):
        interp_calls.append(1)
        return real_interp(*args, **kwargs)

    monkeypatch.setattr(np, "interp", counting_interp)
    with budget_context(_limits()) as budget:
        DataLoader.load_hdf(path)
        full = budget.used_bytes
    assert interp_calls, "fixture must exercise the RPM injection path"

    monkeypatch.setattr(np, "interp", _forbidden)
    with budget_context(_limits(full - 1)), pytest.raises(ImportResourceError):
        DataLoader.load_hdf(path)

    interp_calls.clear()
    monkeypatch.setattr(np, "interp", counting_interp)
    with budget_context(_limits(full)):
        DataLoader.load_hdf(path)
    assert interp_calls


def test_asc_columns_retain_the_reader_warning(tmp_path, monkeypatch):
    from mf4_analyzer.io import asc_can_format
    original = [(1., 123, b"\x01")]
    def read(path, *, progress_callback=None, cancel_check=None):
        columns = asc_can_format._AscColumnBuilder()
        columns.append(1., 123, b"\x01", 0, False)
        return asc_can_format._outcome(
            columns, backend=asc_can_format.ASC_BACKEND_PYTHON_CAN,
            fallback_reason=asc_can_format.AscFallbackReason.FAST_READ_FAILED)
    monkeypatch.setattr("mf4_analyzer.io.asc_can_format.read_asc_outcome", read)
    columns = DataLoader.read_can_log_columns(tmp_path / "sample.asc")
    assert list(columns) == original
    assert columns.warnings == ("快速解析失败，已切换到兼容解析重试",)


@pytest.mark.parametrize("kind", ["blf", "asc-fast", "asc-fallback"])
def test_can_frame_budget_stops_accumulation(tmp_path, monkeypatch, kind):
    can = pytest.importorskip("can")
    from tests.test_asc_can_loader import _classic_line, _write_asc
    from mf4_analyzer.io.asc_can_format import _read_asc_frames_python_can
    path = tmp_path / "sample.asc"
    if kind == "asc-fast":
        _write_asc(path, [_classic_line(1.), _classic_line(2.)])
        monkeypatch.setattr("mf4_analyzer.io.asc_can_format._read_asc_frames_python_can", _forbidden)
        read = DataLoader.read_can_log_columns
    elif kind == "blf":
        from tests._helpers.blf_factory import can_message_obj, write_blf_objects
        path = write_blf_objects(tmp_path / "sample.blf", [
            can_message_obj(123, b"12345678", timestamp=k) for k in range(100)])
        read = DataLoader.read_can_log_columns
    else:
        class Reader:
            stopped = False
            def __init__(self, path):
                pass
            def __iter__(self):
                for i in range(100):
                    assert i < 2, "reader continued after budget failure"
                    yield can.Message(timestamp=float(i), arbitration_id=123, data=b"12345678",
                                      channel=0)
            def stop(self):
                Reader.stopped = True
        monkeypatch.setattr(can.io, "ASCReader", Reader)
        read = _read_asc_frames_python_can
    # BLF refuses its first batch; ASC (37 B per 8-byte frame) its second frame.
    limit = 200 if kind == "blf" else 2 * 37 - 1
    with budget_context(_limits(limit)), pytest.raises(ImportResourceError):
        read(path)
    if kind == "asc-fallback":
        assert Reader.stopped


def test_audio_budget_is_cumulative_across_frames(monkeypatch):
    arrays = [np.ones((2, 8), dtype="f4") for _ in range(3)]
    converted, container = _audio(monkeypatch, arrays)
    with budget_context(_limits(1000)), pytest.raises(ImportResourceError):
        DataLoader.load_audio_video("chunks.wav")
    assert len(converted) == 1 and container.closed


def test_audio_multichannel_chunks_preserve_all_values(monkeypatch):
    arrays = [np.arange(24, dtype="f4").reshape(3, 8), np.arange(24, 48, dtype="f4").reshape(3, 8)]
    _audio(monkeypatch, arrays, channels=3)
    data, names, units, fs, _ = DataLoader.load_audio_video("three.wav")
    assert names == ["ch0", "ch1", "ch2"] and fs == 8000
    for i, name in enumerate(names):
        np.testing.assert_array_equal(data[name], np.concatenate([a[i] for a in arrays]))
        assert units[name] == "Pa"


def test_tdms_huge_metadata_length_in_tiny_file_precedes_read(tmp_path, monkeypatch):
    from nptdms import TdmsFile
    path = tmp_path / "declaration.tdms"
    path.write_bytes(b"tiny fixture")
    class MetadataChannel:
        dtype = np.dtype("f8")
        def __len__(self):
            return 1_000_000_000
    metadata = SimpleNamespace(groups=lambda: [SimpleNamespace(channels=lambda: [MetadataChannel()])])
    monkeypatch.setattr(TdmsFile, "read_metadata", lambda *a, **k: metadata)
    monkeypatch.setattr(TdmsFile, "read", _forbidden)
    with budget_context(_limits()), pytest.raises(ImportResourceError, match="native/scaled"):
        DataLoader.load_tdms(path)


def test_audio_metadata_budget_precedes_resampler(monkeypatch):
    av = pytest.importorskip("av")
    converted, container = _audio(monkeypatch, [np.zeros((2, 8), dtype="f4")], samples=1_000_000_000)
    monkeypatch.setattr(av.AudioResampler, "resample", _forbidden)
    with budget_context(_limits()), pytest.raises(ImportResourceError):
        DataLoader.load_audio_video("declared.wav")
    assert converted == [] and container.closed


def test_can_fallback_reuses_discarded_fast_frame_budget(tmp_path):
    from tests.test_asc_can_loader import _write_late_unsupported_asc
    path = _write_late_unsupported_asc(tmp_path / "late.asc", classic_before=800, classic_after=20)
    # Every retained payload is 8B, including the x line accepted by the
    # compatibility reader; each frame costs 37B of columns (17B fixed + 8B
    # payload + 1/8 growth + 8B offset). The discarded fast prefix isn't
    # another copy.
    with budget_context(_limits(821 * 37)):
        frames = DataLoader.read_can_log_columns(path)
    assert len(frames) == 821 and frames.warnings


def test_csv_multiline_units_and_gap_rows_keep_source_identity(tmp_path):
    path = tmp_path / "multiline.csv"
    path.write_text('Time,Signal,Note\ns,N,label\n0,1,"first\nline"\n1,broken,second\n2,3,third\n')
    # Pass the physical-line layout explicitly; the sniff remains a heuristic.
    from mf4_analyzer.io.csv_format import CsvLayout
    data, channels, units = DataLoader._load_csv_with_layout(path, CsvLayout(0, 1, 2, ",", "utf-8", ".", None))
    assert channels == ["Time", "Signal"]
    assert units == {"Time": "s", "Signal": "N"}
    assert np.isnan(data[channels[1]].iloc[1])
    issue = next(i for i in data.attrs["source_metadata"]["import_diagnostics"]["issues"] if i["code"] == "nonfinite_samples")
    assert issue["source_rows"] == [5]


def test_native_three_channel_pcm_preserves_every_sample(tmp_path):
    import wave
    pytest.importorskip("av")
    pcm = (np.arange(384, dtype=np.int16).reshape(128, 3) - 192) * 100
    path = tmp_path / "three.wav"
    with wave.open(str(path), "wb") as writer:
        writer.setnchannels(3)
        writer.setsampwidth(2)
        writer.setframerate(8000)
        writer.writeframes(pcm.astype("<i2").tobytes())
    data, channels, units, fs, _ = DataLoader.load_audio_video(path)
    assert channels == ["ch0", "ch1", "ch2"] and fs == 8000
    assert units == dict.fromkeys(channels, "Pa")
    np.testing.assert_array_equal(data.to_numpy(), pcm.astype(np.float32) / np.float32(32768.))


@pytest.mark.parametrize("kind", ["csv", "ascii"])
def test_table_budget_batches_preserve_per_line_totals(tmp_path, kind):
    from collections import defaultdict
    from mf4_analyzer.io.import_limits import ImportBudget
    from tests.test_ascii_loader import _fixed_width_text

    path = tmp_path / f"budget.{kind}"
    if kind == "csv":
        leading = ["Time,Signal\n"]
        rows = [f"{i},{i}\n" for i in range(4300)]
        read = DataLoader.load_csv
    else:
        fixture = _fixed_width_text().splitlines(keepends=True)
        leading, signal_rows = fixture[:13], fixture[13:]
        rows = signal_rows * 540
        read = DataLoader.load_ascii
    path.write_bytes("".join(leading + rows).encode("utf-8"))

    reference = ImportBudget(_limits(2_000_000))
    text_label, row_label = f"{kind.upper()} text", f"{kind.upper()} table"
    object_label = f"{row_label} objects and row identity"
    for line in leading:
        reference.reserve(len(line) * 4, label=text_label)
    for row in rows:
        reference.reserve(len(row) * 4, label=text_label)
        reference.reserve_array((3,), np.float64, copies=4, label=row_label)
        reference.reserve(2 * 64 + 64, label=object_label)

    def totals(components):
        result = defaultdict(int)
        for label, size, _ in components:
            result[label] += size
        return result

    with budget_context(_limits(2_000_000)) as budget:
        read(path)
    assert budget.used_bytes == reference.used_bytes
    assert totals(budget._components) == totals(reference._components)
    assert budget.reserve_calls == 6  # Two batches with three labels each.


def test_pending_table_budget_limits_the_next_physical_line():
    from io import StringIO
    from mf4_analyzer.io.loader import _TableBudgetBatch, _budgeted_table_lines
    from mf4_analyzer.io.import_limits import ImportBudget

    class ObservedText(StringIO):
        reads = []

        def readline(self, size=-1):
            self.reads.append(size)
            return super().readline(size)

    stream = ObservedText("0,1\n" + "x" * 1000)
    # The first row has been read but the three charges still await the batch.
    budget = ImportBudget(_limits(333))
    batch = _TableBudgetBatch(budget, text_label="CSV text", row_label="CSV table", width=2)
    lines = _budgeted_table_lines(stream, batch)
    assert next(lines) == "0,1\n"
    batch.add_row()
    assert budget.used_bytes == 0
    with pytest.raises(ImportResourceError, match="CSV"):
        next(lines)
    assert stream.reads == [84, 8]


def test_table_budget_rejects_the_final_partial_block_before_pandas(tmp_path, monkeypatch):
    path = tmp_path / "limited.csv"
    rows = ["0,1\n"] * (4096 + 5)
    header = "Time,Signal\n"
    path.write_bytes((header + "".join(rows)).encode("utf-8"))
    monkeypatch.setattr(pd, "read_csv", _forbidden)
    # Just enough for the first flush, but not all rows of the final block.
    first_block = len(header) * 4 + 4096 * (len(rows[0]) * 4 + 3 * 8 * 4 + 3 * 64)
    with budget_context(_limits(first_block + 1000)), pytest.raises(ImportResourceError):
        DataLoader.load_csv(path)
