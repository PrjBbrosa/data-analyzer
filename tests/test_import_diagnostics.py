from types import SimpleNamespace

from mf4_analyzer.io.import_diagnostics import (
    aggregate_import_diagnostics,
    format_import_summary,
    get_import_diagnostics,
    make_import_issue,
    set_import_diagnostics,
    uncovered_legacy_metadata,
)


def test_unknown_is_distinct_from_verified_complete():
    assert get_import_diagnostics({}) is None
    metadata = {}
    result = set_import_diagnostics(metadata, [], source_kind="wwt", imported_channels=5)
    assert result["state"] == "complete"
    assert get_import_diagnostics(metadata) == result
    assert format_import_summary(metadata) == ""


def test_partial_wins_and_same_label_records_are_not_collapsed():
    metadata = {}
    issues = [make_import_issue("untimed", "缺少时间信息", severity="partial",
                                action="skipped", record_index=i, channel="Same")
              for i in (1, 2)]
    set_import_diagnostics(metadata, issues + [issues[0]], imported_channels=1)
    payload = get_import_diagnostics(metadata)
    assert payload["state"] == "partial"
    assert len(payload["issues"]) == 2
    assert "部分导入" in format_import_summary(metadata)


def test_aggregation_deduplicates_file_issues_without_double_counting():
    metadata = {"source_filename": "file.wwt"}
    issue = make_import_issue("empty_time_record", "1 条空时间轴", record_index=5)
    set_import_diagnostics(metadata, [issue], imported_channels=5)
    aggregate = aggregate_import_diagnostics([metadata, dict(metadata)])
    assert aggregate["counts"] == {"imported_channels": 5}
    assert len(aggregate["issues"]) == 1
    other = {"source_filename": "other.wwt"}
    set_import_diagnostics(other, [issue], imported_channels=3)
    aggregate = aggregate_import_diagnostics([metadata, other, {}])
    assert aggregate["counts"] == {}
    assert len(aggregate["issues"]) == 2
    assert aggregate["unknown_sources"] == 1


def test_payload_does_not_alias_input_or_getter_output():
    issue = make_import_issue("missing", "有缺口", rows=[2, 4])
    metadata = {}
    set_import_diagnostics(metadata, [issue])
    issue["rows"].append(8)
    result = get_import_diagnostics(metadata)
    result["issues"][0]["rows"].append(9)
    assert metadata["import_diagnostics"]["issues"][0]["rows"] == [2, 4]


def test_batch_carries_structured_diagnostics_without_legacy_warnings():
    from mf4_analyzer.batch import _loader_source_diagnostic

    metadata = {}
    set_import_diagnostics(metadata, [make_import_issue(
        "missing", "通道 A 有 1 个缺口", severity="partial", channel="A")])
    diagnostic = _loader_source_diagnostic(SimpleNamespace(source_metadata=metadata))
    assert diagnostic["import_diagnostics"]["state"] == "partial"
    assert any("部分导入" in text for text in diagnostic["warnings"])


def test_batch_keeps_unknown_and_clean_distinct():
    from mf4_analyzer.batch import _loader_source_diagnostic

    assert _loader_source_diagnostic(SimpleNamespace(source_metadata={})) is None
    metadata = {}
    set_import_diagnostics(metadata, [])
    result = _loader_source_diagnostic(SimpleNamespace(source_metadata=metadata))
    assert result["warnings"] == []
    assert result["import_diagnostics"]["state"] == "complete"


def test_partial_import_reaches_batch_manifest_and_resume_without_duplicate_warning(tmp_path):
    import numpy as np
    import pandas as pd
    from mf4_analyzer.batch import AnalysisPreset, BatchOutput, BatchRunner
    from mf4_analyzer.batch_manifest import load_batch_manifest
    from mf4_analyzer.io.file_data import FileData

    data = pd.DataFrame({"Time": np.arange(256) / 100., "good": np.ones(256)})
    path = tmp_path / "source.csv"
    data.to_csv(path, index=False)
    metadata = {"source_kind": "csv"}
    set_import_diagnostics(metadata, [make_import_issue(
        "skipped_channel", "未导入通道 bad", severity="partial", action="skipped",
        channel="bad")], imported_channels=1, skipped_channels=1)
    fd = FileData(path, data, list(data.columns), {}, source_metadata=metadata)
    preset = AnalysisPreset.from_current_single(
        name="partial", method="time", signal=(0, "good"),
        outputs=BatchOutput(export_data=True, export_image=False),
    )
    runner = BatchRunner({0: fd})
    for _ in range(2):
        result = runner.run(preset, tmp_path / "out")
        item = result.items[0]
        assert item.status in {"done", "resumed"}
        assert sum("部分导入" in message for message in item.warnings) == 1
        manifest = load_batch_manifest(result.manifest_path)["entries"][0]
        assert "source_diagnostics" not in manifest["requested_params"]
        facts = manifest["effective_facts"]["source_diagnostics"]
        assert next(iter(facts.values()))["import_diagnostics"]["state"] == "partial"


def test_batch_rejects_gapped_fft_but_keeps_import_facts(tmp_path):
    import numpy as np
    import pandas as pd
    from mf4_analyzer.batch import AnalysisPreset, BatchOutput, BatchRunner
    from mf4_analyzer.batch_manifest import load_batch_manifest
    from mf4_analyzer.io.file_data import FileData

    signal = np.ones(256)
    signal[-1] = np.nan
    data = pd.DataFrame({"Time": np.arange(256) / 100., "A": signal})
    metadata = {}
    set_import_diagnostics(metadata, [make_import_issue(
        "gap", "A 有缺口", severity="partial", channel="A")])
    fd = FileData(tmp_path / "gap.csv", data, list(data.columns), {}, source_metadata=metadata)
    preset = AnalysisPreset.from_current_single(
        name="gap", method="fft", signal=(0, "A"), params={"nfft": 128},
        outputs=BatchOutput(export_data=True, export_image=False),
    )
    result = BatchRunner({0: fd}).run(preset, tmp_path / "out")
    assert result.items[0].status == "failed"
    assert not result.items[0].data_path
    record = load_batch_manifest(result.manifest_path)["entries"][0]
    payload = next(iter(record["effective_facts"]["source_diagnostics"].values()))
    assert payload["import_diagnostics"]["state"] == "partial"


def test_legacy_facts_are_only_removed_when_physical_issue_covers_them():
    metadata = {"skipped_channels": [{"name": "A", "record_index": 1},
                                      {"name": "A", "record_index": 2}],
                "warnings": ["covered", "independent"]}
    set_import_diagnostics(metadata, [make_import_issue(
        "skip", "covered", action="skipped", channel="A", record_index=1)])
    remaining = uncovered_legacy_metadata(metadata)
    assert remaining["skipped_channels"] == [{"name": "A", "record_index": 2}]
    assert remaining["warnings"] == ["independent"]
    assert len(metadata["skipped_channels"]) == 2


# --- file-card notice summary (2026-12-12 import-feedback-notice plan, Task 1)

def _mf4_skips(code, count, reason="仅有单点"):
    return [make_import_issue(code, f"通道 G.Ch{i} {reason}，已跳过", severity="partial",
                              action="skipped", group="G", channel=f"Ch{i}",
                              group_index=0, channel_index=i)
            for i in range(count)]


def test_notice_groups_issues_by_code_and_counts_them():
    from mf4_analyzer.io.import_diagnostics import NOTICE_EXAMPLE_LIMIT, summarize_import_notice

    metadata = {"source_path": "/data/run.mf4"}
    set_import_diagnostics(metadata, _mf4_skips("single_sample", 1243)
                           + _mf4_skips("no_time_overlap", 2, "无重叠"))
    notice = summarize_import_notice([metadata])
    assert notice.tone == "warn" and notice.title == "部分导入"
    assert [(g.code, g.total) for g in notice.groups] == [
        ("single_sample", 1243), ("no_time_overlap", 2)]
    single = notice.groups[0]
    assert single.heading == "单点通道 · 1,243 个"
    assert "Ch0" not in single.heading
    assert len(single.examples) == NOTICE_EXAMPLE_LIMIT
    assert single.examples[0] == "G.Ch0"
    assert notice.summary == "单点通道 · 1,243 个；与时间轴无重叠的通道 · 2 个"
    assert notice.status_line.startswith("部分导入：单点通道")
    assert not notice.unknown


def test_notice_counts_legacy_facts_once_when_structured_issue_covers_them():
    from mf4_analyzer.io.import_diagnostics import summarize_import_notice

    issues = _mf4_skips("single_sample", 3)
    metadata = {"source_path": "/data/run.mf4", "skipped_channels": [
        {"name": "G.Ch0", "group_index": 0, "channel_index": 0},
        {"name": "Comment", "group_index": 1, "channel_index": 0},
    ]}
    set_import_diagnostics(metadata, issues)
    notice = summarize_import_notice([metadata])
    totals = {g.code: g.total for g in notice.groups}
    assert totals == {"single_sample": 3, "legacy:skipped_channels": 1}
    assert notice.groups[1].examples == ("Comment",)


def test_notice_counts_shared_file_issues_once_across_logical_sources():
    from mf4_analyzer.io.import_diagnostics import summarize_import_notice

    first = {"source_path": "/data/x.wwt"}
    set_import_diagnostics(first, [make_import_issue(
        "empty_time_record", "1 条空时间轴", record_index=5)])
    notice = summarize_import_notice([first, dict(first)])
    assert [(g.code, g.total) for g in notice.groups] == [("empty_time_record", 1)]


def test_notice_tone_mapping():
    from mf4_analyzer.io.import_diagnostics import summarize_import_notice

    clean = {}
    set_import_diagnostics(clean, [])
    notice = summarize_import_notice([clean])
    assert (notice.tone, notice.unknown, notice.groups) == ("none", False, ())
    assert notice.status_line == ""

    unknown = summarize_import_notice([{}])
    assert (unknown.tone, unknown.unknown) == ("none", True)
    assert summarize_import_notice([clean, {}]).unknown

    info = {}
    set_import_diagnostics(info, [make_import_issue(
        "time_unit_converted", "时间列 Time 已从 ms 转换为秒", action="unit_converted",
        channel="Time", original_unit="ms", output_unit="s", scale=0.001)])
    notice = summarize_import_notice([info])
    assert (notice.tone, notice.title) == ("info", "导入说明")
    assert notice.groups[0].examples == ("Time：ms → s",)

    warn = {}
    set_import_diagnostics(warn, [make_import_issue("nonfinite_samples", "通道 A 含 1 个无效样本",
                                                    severity="partial", channel="A")])
    assert summarize_import_notice([warn]).tone == "warn"


def test_estimated_sampling_rate_is_always_a_warning():
    from mf4_analyzer.io.import_diagnostics import summarize_import_notice

    metadata = {"fs_estimated": True}
    set_import_diagnostics(metadata, [])
    notice = summarize_import_notice([metadata])
    assert notice.tone == "warn" and notice.title == "导入提示"
    assert "估算" in notice.groups[0].heading
    # Legacy-only formats (no structured payload) still surface their facts.
    legacy = summarize_import_notice([{"fs_estimated": True, "skipped_vars": ["a", "b"]}])
    assert legacy.unknown and legacy.tone == "warn" and legacy.title == "部分导入"
    assert {g.code for g in legacy.groups} == {"legacy:fs_estimated", "legacy:skipped_vars"}


def test_unregistered_code_falls_back_to_its_message():
    from mf4_analyzer.io.import_diagnostics import summarize_import_notice

    one = {}
    set_import_diagnostics(one, [make_import_issue("odd_thing", "发生了一件怪事")])
    assert summarize_import_notice([one]).groups[0].heading == "发生了一件怪事"
    many = {}
    set_import_diagnostics(many, [make_import_issue("odd_thing", f"怪事 {i}") for i in range(3)])
    group = summarize_import_notice([many]).groups[0]
    assert group.heading == "同类提示 · 3 项" and group.examples == ("怪事 0", "怪事 1", "怪事 2")


def test_summary_mentions_remaining_kinds_and_puts_warnings_first():
    from mf4_analyzer.io.import_diagnostics import summarize_import_notice

    metadata = {"renamed_channels": [{"original": "A", "renamed": "A_1"}],
                "warnings": ["系数为估算"]}
    set_import_diagnostics(metadata, [
        make_import_issue("time_unit_converted", "时间换算", action="unit_converted", channel="t"),
        *_mf4_skips("single_sample", 2),
    ])
    notice = summarize_import_notice([metadata])
    assert notice.groups[-1].code == "time_unit_converted"
    assert notice.summary.endswith("；另有 2 类")


def test_import_diagnostics_module_stays_gui_free():
    import subprocess
    import sys

    code = ("import sys, mf4_analyzer.io.import_diagnostics as m; "
            "m.summarize_import_notice([{}]); "
            "assert 'PyQt5' not in sys.modules, sorted(k for k in sys.modules if 'PyQt' in k)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
