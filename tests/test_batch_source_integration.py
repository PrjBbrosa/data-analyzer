from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from mf4_analyzer.batch import AnalysisPreset, BatchOutput, BatchRunner
from mf4_analyzer.batch_types import FrfPairRule
from mf4_analyzer.batch_recipe import normalize_batch_params
from mf4_analyzer.io import FileData
from mf4_analyzer.io.source_adapters import LoadedSource, SourceDescriptor


def _file_data(path, channels, *, time=None, label_suffix=""):
    if time is None:
        time = np.arange(16, dtype=float) / 16.0
    frame = {"Time": np.asarray(time, dtype=float)}
    for index, channel in enumerate(channels):
        frame[channel] = np.sin(
            2.0 * np.pi * (index + 1) * np.asarray(time, dtype=float)
        )
    data = pd.DataFrame(frame)
    return FileData(
        path,
        data,
        list(data.columns),
        {},
        idx=-1,
        label_suffix=label_suffix,
    )


def _loaded(
    source_id, path, group_id, channels, *, label_suffix="", time=None,
):
    file_data = _file_data(
        path, channels, label_suffix=label_suffix, time=time,
    )
    file_data.source_metadata.update({
        "source_id": source_id,
        "group_id": group_id,
    })
    return LoadedSource(
        source_id=source_id,
        source_path=str(path),
        group_id=group_id,
        display_name=Path(path).name,
        file_data=file_data,
        metadata={"group_id": group_id},
    )


class _Registry:
    probe_cost = "metadata"

    def __init__(self, sources_by_path):
        self.sources_by_path = {
            str(path): tuple(sources)
            for path, sources in sources_by_path.items()
        }
        self.calls = []
        self.probe_calls = []

    def probe_sources(self, path, *, context=None):
        self.probe_calls.append(str(path))
        return tuple(
            SourceDescriptor(
                source_id=source.source_id,
                source_path=str(path),
                group_id=source.group_id,
                display_name=source.display_name,
                channel_names=tuple(source.file_data.get_signal_channels()),
                units=dict(source.file_data.channel_units),
                fs=float(source.file_data.fs),
                metadata={"probe_cost": "metadata"},
            )
            for source in self.sources_by_path[str(path)]
        )

    def load_sources(self, path, *, context=None):
        self.calls.append(str(path))
        return self.sources_by_path[str(path)]


def _free_preset(*, signals, policy="common"):
    return AnalysisPreset.free_config(
        name="source integration",
        method="fft",
        target_signals=signals,
        target_policy=policy,
        params={"nfft": 8, "window": "hanning"},
        outputs=BatchOutput(export_data=True, export_image=False),
    )


def _frf_source_preset():
    return AnalysisPreset.free_config(
        name="FRF source integration",
        method="frf",
        frf_pair_rules=(FrfPairRule("command", ("response",)),),
        params={
            "estimator": "h1",
            "t_win_s": 0.5,
            "overlap": 0.5,
            "nfft_mode": "auto",
            "window": "hanning",
            "detrend": "none",
        },
        outputs=BatchOutput(export_data=True, export_image=False),
    )


def test_frf_planned_resolved_and_resumed_source_ids_stay_identical(tmp_path):
    from mf4_analyzer.batch_manifest import load_batch_manifest

    physical_path = tmp_path / "frf-groups.hdf"
    time = np.arange(400, dtype=float) / 100.0
    sources = (
        _loaded(
            "frf:group-a", physical_path, "raster:a",
            ("command", "response"), time=time,
        ),
        _loaded(
            "frf:group-b", physical_path, "raster:b",
            ("command", "response"), time=time,
        ),
    )
    preset = replace(
        _frf_source_preset(), source_paths=(str(physical_path),),
    )
    registry = _Registry({physical_path: sources})
    runner = BatchRunner({}, source_registry=registry)
    plan = runner._frf_execution_plan(preset)
    output_settings = runner._requested_output_settings(preset.outputs)
    planned = [
        (
            task.source_id,
            runner._build_frf_task_identity(
                task, None,
                params=normalize_batch_params(preset.params, "frf"),
                output_settings=output_settings,
            ).task_id,
        )
        for task in plan.tasks
    ]

    first = runner.run(preset, tmp_path / "out")

    assert first.status == "done"
    assert [(item.file_id, item.task_id) for item in first.items] == planned
    manifest = load_batch_manifest(first.manifest_path)
    assert [entry["source_id"] for entry in manifest["entries"]] == [
        "frf:group-a", "frf:group-b",
    ]

    resume_preset = replace(
        preset,
        outputs=replace(preset.outputs, resume_policy="manifest"),
    )
    resumed = BatchRunner(
        {}, source_registry=_Registry({physical_path: sources}),
    ).run(
        resume_preset,
        tmp_path / "out",
        resume_manifest=manifest,
    )

    assert resumed.status == "done"
    assert [item.status for item in resumed.items] == ["resumed", "resumed"]
    assert [(item.file_id, item.task_id) for item in resumed.items] == planned


def test_multi_group_source_ids_share_one_physical_load_and_distinct_outputs(tmp_path):
    physical_path = tmp_path / "groups.hdf"
    sources = (
        _loaded("hdf:group-a", physical_path, "raster:a", ("sig",),
                label_suffix="same"),
        _loaded("hdf:group-b", physical_path, "raster:b", ("sig",),
                label_suffix="same"),
    )
    registry = _Registry({physical_path: sources})
    preset = replace(
        _free_preset(signals=("sig",)),
        source_ids=("hdf:group-a", "hdf:group-b"),
        source_paths=(str(physical_path), str(physical_path)),
    )

    runner = BatchRunner({}, source_registry=registry)
    result = runner.run(preset, tmp_path / "out")

    assert result.status == "done"
    assert registry.calls == [str(physical_path)]
    assert [item.file_id for item in result.items] == [
        "hdf:group-a", "hdf:group-b",
    ]
    assert len({item.task_id for item in result.items}) == 2
    assert len({item.data_path for item in result.items}) == 2
    assert runner._disk_cache == {}


def test_live_source_id_with_parallel_path_never_reloads_physical_file(tmp_path):
    physical_path = tmp_path / "snapshot.csv"
    source_id = "live:snapshot"
    live_file = _file_data(physical_path, ("sig",))
    registry = _Registry({})
    preset = replace(
        _free_preset(signals=("sig",)),
        source_ids=(source_id,),
        source_paths=(str(physical_path),),
    )

    result = BatchRunner(
        {source_id: live_file}, source_registry=registry,
    ).run(preset, tmp_path / "out")

    assert result.status == "done"
    assert registry.calls == []
    assert [(item.file_id, item.signal) for item in result.items] == [
        (source_id, "sig"),
    ]


def test_can_batch_resume_revalidates_dbc_and_only_recomputes_changed_source(tmp_path):
    import copy
    import os

    from mf4_analyzer.batch_manifest import load_batch_manifest
    from mf4_analyzer.io.can_binding import CanDecodeBinding, valid_dbc_sha256
    from mf4_analyzer.io.source_adapters import (
        DEFAULT_SOURCE_ADAPTER_REGISTRY, BatchCanSource, canonical_source_path,
    )
    from tests._helpers.blf_factory import write_sample_blf, write_two_message_dbc

    pytest.importorskip("can")
    pytest.importorskip("cantools")
    dbc = write_two_message_dbc(tmp_path / "source.dbc")
    blf = write_sample_blf(tmp_path / "source.blf")
    table = tmp_path / "source.csv"
    table.write_text("Time,Speed\n0,9\n0.1,10\n", encoding="ascii")
    registry = DEFAULT_SOURCE_ADAPTER_REGISTRY
    scope_path = canonical_source_path(blf)
    table_source, = registry.probe_sources(table)
    preset = AnalysisPreset.free_config(
        name="CAN resume", method="time", target_signals=("Speed",),
        outputs=BatchOutput(export_data=True, export_image=False, resume_policy="manifest"),
    )

    def capture():
        (descriptor,) = registry.probe_sources(blf, context={"dbc_paths": [str(dbc)]})
        binding = CanDecodeBinding.from_payload(descriptor.metadata["dbc_binding"])
        return descriptor, binding

    def runner_for(binding, files=None):
        context = {"can_sources": {scope_path: BatchCanSource(binding)}}
        return BatchRunner(files or {}, source_context=context)

    def run(descriptor, runner, manifest=None, *, output="out"):
        ordered = (descriptor, table_source)
        runner.seed_source_channels({source.source_id: source.channel_names for source in ordered})
        scoped = replace(preset, source_ids=tuple(source.source_id for source in ordered),
                         source_paths=tuple(source.source_path for source in ordered))
        result = runner.run(scoped, tmp_path / output, resume_manifest=manifest)
        return {item.file_id: item for item in result.items}, load_batch_manifest(result.manifest_path)

    descriptor, original = capture()
    disk_runner = runner_for(original)
    first, manifest = run(descriptor, disk_runner)
    assert {item.status for item in first.values()} == {"done"}
    by_id = {entry["source_id"]: entry for entry in manifest["entries"]}
    evidence = by_id[descriptor.source_id]["source"]["can_bindings"]["target"]
    assert valid_dbc_sha256(evidence["sha256"])
    assert by_id[descriptor.source_id]["channel_unit"] == "km/h"
    assert "can_bindings" not in by_id[table_source.source_id]["source"]
    unchanged, unchanged_manifest = run(descriptor, disk_runner, manifest)
    assert {item.status for item in unchanged.values()} == {"resumed"}
    unchanged_can = next(entry for entry in unchanged_manifest["entries"]
                         if entry["source_id"] == descriptor.source_id)
    assert unchanged_can["channel_unit"] == "km/h"

    old_manifest = copy.deepcopy(manifest)
    old_can = next(entry for entry in old_manifest["entries"] if entry["source_id"] == descriptor.source_id)
    old_can["source"].pop("can_bindings")
    old_results, _ = run(descriptor, disk_runner, old_manifest)
    assert old_results[descriptor.source_id].status == "done"
    assert old_results[table_source.source_id].status == "resumed"

    before_bytes = Path(first[descriptor.source_id].data_path).read_bytes()
    (live,) = registry.load_sources(blf, context={"dbc_binding": original})
    live_runner = runner_for(original, files={live.source_id: live.file_data})
    live_first, live_manifest = run(descriptor, live_runner, output="live")
    assert live_first[descriptor.source_id].status == "done"
    original_stat = dbc.stat()
    previous_contents = dbc.read_bytes()
    modified = previous_contents.replace(b"(0.01,", b"(0.02,")
    assert modified != previous_contents
    dbc.write_bytes(modified)
    os.utime(dbc, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
    assert dbc.stat().st_size == original_stat.st_size
    assert dbc.stat().st_mtime_ns == original_stat.st_mtime_ns
    stale, _ = run(descriptor, disk_runner, manifest)
    assert stale[descriptor.source_id].status == "failed"
    assert f"DBC「{dbc.name}」已变化" in stale[descriptor.source_id].message
    assert stale[table_source.source_id].status == "resumed"
    live_resumed, _ = run(descriptor, live_runner, live_manifest, output="live")
    assert live_resumed[descriptor.source_id].status == "resumed"
    assert Path(live_resumed[descriptor.source_id].data_path).read_bytes() == before_bytes

    new_descriptor, new_binding = capture()
    assert new_descriptor.source_id == descriptor.source_id
    updated, fresh_manifest = run(new_descriptor, runner_for(new_binding), manifest)
    assert updated[descriptor.source_id].status == "done"
    assert updated[table_source.source_id].status == "resumed"
    data = pd.read_csv(updated[descriptor.source_id].data_path)
    assert data["value"].dropna().iloc[0] == 40.0
    assert Path(first[descriptor.source_id].data_path).read_bytes() == before_bytes
    new_evidence = next(entry for entry in fresh_manifest["entries"]
                        if entry["source_id"] == descriptor.source_id)["source"]["can_bindings"]["target"]
    assert new_evidence["sha256"] != evidence["sha256"]


def test_order_batch_resume_requires_the_paired_can_rpm_binding(tmp_path):
    from struct import pack

    from mf4_analyzer.batch_manifest import load_batch_manifest
    from mf4_analyzer.io.can_binding import CanDecodeBinding
    from mf4_analyzer.io.source_adapters import DEFAULT_SOURCE_ADAPTER_REGISTRY
    from tests._helpers.blf_factory import speed_payload, write_raw_blf, write_two_message_dbc

    pytest.importorskip("can")
    pytest.importorskip("cantools")
    target = _file_data(tmp_path / "target.csv", ("signal",), time=0.1 + np.arange(60) / 100)
    target.data.to_csv(target.filepath, index=False)
    rpm_dbc = write_two_message_dbc(tmp_path / "rpm.dbc")
    frames = []
    for index in range(75):
        time = 1.0 + index / 100
        engine = pack("<H", 4000 + index) + bytes(6)
        frames.append((0x123, engine, time))
        frames.append((0x100, speed_payload(), time + 0.005))
    rpm_log = write_raw_blf(tmp_path / "rpm.blf", frames=frames)
    registry = DEFAULT_SOURCE_ADAPTER_REGISTRY
    (speed,) = registry.probe_sources(rpm_log, context={"dbc_paths": [str(rpm_dbc)]})
    preset = AnalysisPreset.from_current_single(
        name="order with CAN RPM", method="order_time", signal=("target", "signal"),
        rpm_signal=(speed.source_id, "EngineSpeed"),
        params={"nfft": 64, "samples_per_rev": 32, "max_order": 2.0,
                "order_res": 0.5, "time_res": 0.1},
        outputs=BatchOutput(export_data=True, export_image=False, resume_policy="manifest"),
    )
    preset = replace(preset, source_ids=(speed.source_id,), source_paths=(str(rpm_log),))

    def run(binding, resume=None):
        runner = BatchRunner({"target": target}, source_context={"dbc_binding": binding})
        runner.seed_source_channels({speed.source_id: speed.channel_names})
        return runner.run(preset, tmp_path / "out", resume_manifest=resume)

    original = CanDecodeBinding.from_payload(speed.metadata["dbc_binding"])
    first = run(original)
    (item,) = first.items
    assert item.status == "done", item.message
    manifest = load_batch_manifest(first.manifest_path)
    (entry,) = manifest["entries"]
    assert set(entry["source"]["can_bindings"]) == {"rpm"}
    assert entry["source"]["can_bindings"]["rpm"]["sha256"] == original.configuration_digest
    (resumed,) = run(original, manifest).items
    assert resumed.status == "resumed", resumed.message

    changed = CanDecodeBinding.from_paths(original.paths, (0x100,),
                                         sha256s=tuple(member.sha256 for member in original.members))
    (updated,) = run(changed, manifest).items
    assert updated.status == "done", updated.message
    assert updated.data_path != item.data_path


def test_grouped_can_recompute_keeps_previous_table_and_image(tmp_path):
    from mf4_analyzer.io.can_binding import CanDecodeBinding
    from mf4_analyzer.io.source_adapters import DEFAULT_SOURCE_ADAPTER_REGISTRY, BatchCanSource
    from tests._helpers.blf_factory import write_sample_blf, write_two_message_dbc

    pytest.importorskip("can")
    pytest.importorskip("cantools")
    pytest.importorskip("PyQt5")
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    blf = write_sample_blf(tmp_path / "can.blf")
    table = tmp_path / "table.csv"
    table.write_text("Time,Speed\n0,9\n0.1,10\n", encoding="ascii")
    registry = DEFAULT_SOURCE_ADAPTER_REGISTRY
    (can,) = registry.probe_sources(blf, context={"dbc_paths": [str(dbc)]})
    (csv,) = registry.probe_sources(table)
    base = AnalysisPreset.free_config(
        name="Grouped CAN resume", method="time", target_signals=("Speed",),
        params={"render_group_by": "channel"},
        outputs=BatchOutput(export_data=True, export_image=True, image_size="custom",
                            image_width=960, image_height=540, resume_policy="manifest"),
    )
    preset = replace(base, source_ids=(can.source_id, csv.source_id),
                     source_paths=(can.source_path, csv.source_path))

    def run(binding, manifest=None):
        runner = BatchRunner({}, source_context={"can_sources": {can.source_path: BatchCanSource(binding)}})
        runner.seed_source_channels({can.source_id: can.channel_names, csv.source_id: csv.channel_names})
        result = runner.run(preset, tmp_path / "out", resume_manifest=manifest)
        assert result.status == "done", result.blocked
        items = {item.file_id: item for item in result.items}
        (group,) = result.render_groups
        return result.manifest_path, items, group

    before = CanDecodeBinding.from_payload(can.metadata["dbc_binding"])
    first_manifest, first_items, first_group = run(before)
    assert first_group.status == "done", first_group.message
    old_can = Path(first_items[can.source_id].data_path)
    old_image = Path(first_group.image_path)
    old_bytes = {path: path.read_bytes() for path in (old_can, old_image)}

    after = replace(before, excluded_keys=(0x123,))
    _, next_items, next_group = run(after, first_manifest)
    assert next_group.status == "done", next_group.message
    assert Path(next_items[can.source_id].data_path) != old_can
    assert Path(next_group.image_path) != old_image
    assert next_items[csv.source_id].data_path == first_items[csv.source_id].data_path
    assert {path: path.read_bytes() for path in old_bytes} == old_bytes


def test_source_paths_expand_explicit_signals_across_all_logical_sources(tmp_path):
    physical_path = tmp_path / "path-only-groups.hdf"
    registry = _Registry({
        physical_path: (
            _loaded("hdf:path-a", physical_path, "raster:a", ("sig",)),
            _loaded("hdf:path-b", physical_path, "raster:b", ("sig",)),
        )
    })
    preset = replace(
        _free_preset(signals=("sig",)),
        source_paths=(str(physical_path),),
    )

    result = BatchRunner({}, source_registry=registry).run(
        preset, tmp_path / "out",
    )

    assert result.status == "done"
    assert registry.calls == [str(physical_path)]
    assert [(item.file_id, item.signal) for item in result.items] == [
        ("hdf:path-a", "sig"),
        ("hdf:path-b", "sig"),
    ]


def test_source_paths_metadata_preview_and_fresh_run_share_logical_identity(
    tmp_path,
):
    physical_path = tmp_path / "preview-path-groups.hdf"
    sources = (
        _loaded("hdf:preview-a", physical_path, "raster:a", ("sig",)),
        _loaded("hdf:preview-b", physical_path, "raster:b", ("sig",)),
    )
    preset = replace(
        _free_preset(signals=("sig",)),
        source_paths=(str(physical_path),),
    )
    preview_registry = _Registry({physical_path: sources})
    preview_runner = BatchRunner({}, source_registry=preview_registry)

    preview = preview_runner.preview_outputs(preset, tmp_path / "preview")
    preview_pairs = list(preview_runner._expand_tasks(
        preset, allow_source_load=False,
    ))
    _, preview_render_tasks, _ = preview_runner._build_run_plan(
        preview_pairs,
        preset=preset,
        requested_params=normalize_batch_params(preset.params, preset.method),
        explicit_grouping=False,
    )

    assert preview.task_count == 2
    assert preview_pairs == [
        ("hdf:preview-a", "sig"),
        ("hdf:preview-b", "sig"),
    ]
    assert preview_registry.probe_calls == [str(physical_path)]
    assert preview_registry.calls == []

    run_registry = _Registry({physical_path: sources})
    result = BatchRunner({}, source_registry=run_registry).run(
        preset, tmp_path / "run",
    )

    assert result.status == "done"
    assert run_registry.probe_calls == [str(physical_path)]
    assert run_registry.calls == [str(physical_path)]
    assert [
        (item.file_id, item.signal, item.task_id) for item in result.items
    ] == [
        (task.source_key, task.channel, task.identity.task_id)
        for task in preview_render_tasks
    ]


@pytest.mark.parametrize("probe_cost", ("full", None))
def test_source_paths_preview_never_uses_non_metadata_probe(
    tmp_path, probe_cost,
):
    physical_path = tmp_path / "preview-full-cost.hdf"
    registry = _Registry({
        physical_path: (
            _loaded("hdf:full-cost", physical_path, "raster:a", ("sig",)),
        )
    })
    registry.probe_cost = probe_cost

    def forbidden_probe(path, *, context=None):
        pytest.fail("preview must not use a full/unknown-cost source probe")

    def forbidden_load(path, *, context=None):
        pytest.fail("preview must not load source samples")

    registry.probe_sources = forbidden_probe
    registry.load_sources = forbidden_load
    preset = replace(
        _free_preset(signals=("sig",)),
        source_paths=(str(physical_path),),
    )

    preview = BatchRunner({}, source_registry=registry).preview_outputs(
        preset, tmp_path / "preview",
    )

    assert preview.task_count == 1


def test_legacy_file_paths_migrate_to_all_registry_logical_sources(tmp_path):
    physical_path = tmp_path / "legacy-groups.hdf"
    registry = _Registry({
        physical_path: (
            _loaded("hdf:legacy-a", physical_path, "legacy:a", ("sig",)),
            _loaded("hdf:legacy-b", physical_path, "legacy:b", ("sig",)),
        )
    })
    preset = replace(
        _free_preset(signals=("sig",)),
        file_paths=(str(physical_path),),
    )

    result = BatchRunner({}, source_registry=registry).run(
        preset, tmp_path / "out",
    )

    assert result.status == "done"
    assert registry.calls == [str(physical_path)]
    assert [item.file_id for item in result.items] == [
        "hdf:legacy-a", "hdf:legacy-b",
    ]


@pytest.mark.parametrize(
    ("policy", "expected_pairs"),
    (
        (
            "common",
            {("hdf:group-a", "shared"), ("hdf:group-b", "shared")},
        ),
        (
            "available_per_source",
            {
                ("hdf:group-a", "left"),
                ("hdf:group-a", "shared"),
                ("hdf:group-b", "shared"),
                ("hdf:group-b", "right"),
            },
        ),
    ),
)
def test_disk_multi_group_policy_uses_loaded_logical_channel_sets(
    tmp_path, policy, expected_pairs,
):
    physical_path = tmp_path / "policy.hdf"
    registry = _Registry({
        physical_path: (
            _loaded(
                "hdf:group-a", physical_path, "raster:a", ("left", "shared"),
            ),
            _loaded(
                "hdf:group-b", physical_path, "raster:b", ("shared", "right"),
            ),
        )
    })
    preset = replace(
        _free_preset(signals=("left", "shared", "right"), policy=policy),
        source_ids=("hdf:group-a", "hdf:group-b"),
        source_paths=(str(physical_path), str(physical_path)),
    )

    result = BatchRunner({}, source_registry=registry).run(
        preset, tmp_path / "out",
    )

    assert result.status == "done"
    assert registry.calls == [str(physical_path)]
    assert {(item.file_id, item.signal) for item in result.items} == expected_pairs


def test_interleaved_source_ids_are_executed_file_major_without_reload(tmp_path):
    path_a = tmp_path / "a.hdf"
    path_b = tmp_path / "b.hdf"
    registry = _Registry({
        path_a: (
            _loaded("a:one", path_a, "a:one", ("sig",)),
            _loaded("a:two", path_a, "a:two", ("sig",)),
        ),
        path_b: (
            _loaded("b:one", path_b, "b:one", ("sig",)),
        ),
    })
    preset = replace(
        _free_preset(signals=("sig",)),
        source_ids=("a:one", "b:one", "a:two"),
        source_paths=(str(path_a), str(path_b), str(path_a)),
    )

    result = BatchRunner({}, source_registry=registry).run(
        preset, tmp_path / "out",
    )

    assert result.status == "done"
    assert registry.calls == [str(path_a), str(path_b)]
    assert [item.file_id for item in result.items] == [
        "a:one", "a:two", "b:one",
    ]


def test_three_disk_sources_stay_lazy_and_compute_file_major(tmp_path, monkeypatch):
    paths = [tmp_path / f"source-{index}.hdf" for index in range(3)]
    source_ids = tuple(f"source-{index}" for index in range(3))
    registry = _Registry({
        path: (_loaded(source_id, path, source_id, ("sig",)),)
        for path, source_id in zip(paths, source_ids)
    })
    events = []
    original_load = registry.load_sources

    def traced_load(path, *, context=None):
        events.append(("load", str(path)))
        registry.active_path = str(path)
        return original_load(path, context=context)

    registry.load_sources = traced_load
    preset = replace(
        _free_preset(signals=("sig",), policy="available_per_source"),
        source_ids=source_ids,
        source_paths=tuple(str(path) for path in paths),
    )
    runner = BatchRunner({}, source_registry=registry)
    peak = {"count": 0}

    class WatchDict(dict):
        def __setitem__(self, key, value):
            super().__setitem__(key, value)
            peak["count"] = max(peak["count"], len(self))

    runner._disk_cache = WatchDict()
    original_compute = BatchRunner._compute_fft_dataframe

    def traced_compute(*args, **kwargs):
        events.append(("compute", registry.active_path))
        return original_compute(*args, **kwargs)

    monkeypatch.setattr(
        BatchRunner, "_compute_fft_dataframe", staticmethod(traced_compute),
    )

    result = runner.run(preset, tmp_path / "out")

    assert result.status == "done"
    assert peak["count"] <= 1
    assert events == [
        event
        for path in paths
        for event in (("load", str(path)), ("compute", str(path)))
    ]
    assert registry.probe_calls == [str(path) for path in paths]


def test_runner_unknown_disk_extension_blocks_with_registry_error(tmp_path):
    path = tmp_path / "measurement.unknown"
    path.write_bytes(b"unknown")
    preset = replace(
        _free_preset(signals=("sig",)),
        source_paths=(str(path),),
    )
    runner = BatchRunner({})

    result = runner.run(preset, tmp_path / "out")

    assert result.status == "blocked"
    assert ".unknown" in result.blocked[0]
    assert "Unsupported source format" in result.blocked[0]
    assert runner._disk_cache == {}


def test_common_policy_uses_only_selected_channels_present_in_every_source(tmp_path):
    files = {
        "source-a": _file_data(tmp_path / "a.csv", ("a", "shared")),
        "source-b": _file_data(tmp_path / "b.csv", ("shared", "b")),
    }
    preset = replace(
        _free_preset(signals=("a", "shared", "b"), policy="common"),
        source_ids=("source-a", "source-b"),
    )

    tasks = list(BatchRunner(files)._expand_tasks(preset))

    assert tasks == [
        ("source-a", "shared"),
        ("source-b", "shared"),
    ]


def test_available_per_source_policy_emits_only_existing_combinations(tmp_path):
    files = {
        "source-a": _file_data(tmp_path / "a.csv", ("a", "shared")),
        "source-b": _file_data(tmp_path / "b.csv", ("shared", "b")),
    }
    preset = replace(
        _free_preset(
            signals=("a", "shared", "b"),
            policy="available_per_source",
        ),
        source_ids=("source-a", "source-b"),
    )

    tasks = list(BatchRunner(files)._expand_tasks(preset))

    assert tasks == [
        ("source-a", "a"),
        ("source-a", "shared"),
        ("source-b", "shared"),
        ("source-b", "b"),
    ]


def test_available_per_source_blocks_when_signal_exists_in_zero_sources(tmp_path):
    files = {
        "source-a": _file_data(tmp_path / "a.csv", ("a",)),
        "source-b": _file_data(tmp_path / "b.csv", ("b",)),
    }
    preset = replace(
        _free_preset(signals=("missing",), policy="available_per_source"),
        source_ids=("source-a", "source-b"),
    )

    result = BatchRunner(files).run(preset, tmp_path / "out")

    assert result.status == "blocked"
    assert result.blocked == ["no matching batch tasks"]


def test_exact_pairs_policy_never_expands_to_cartesian_product(tmp_path):
    files = {
        "source-a": _file_data(tmp_path / "a.csv", ("left", "right")),
        "source-b": _file_data(tmp_path / "b.csv", ("left", "right")),
    }
    preset = replace(
        _free_preset(signals=("left", "right"), policy="exact_pairs"),
        source_ids=("source-a", "source-b"),
        target_pairs=(("source-a", "left"), ("source-b", "right")),
    )

    tasks = list(BatchRunner(files)._expand_tasks(preset))

    assert tasks == [
        ("source-a", "left"),
        ("source-b", "right"),
    ]


def test_cross_source_rpm_interpolates_on_real_target_timestamps(tmp_path):
    target_time = np.array([0.0, 0.25, 0.5, 0.75, 1.0])
    rpm_time = np.array([0.0, 0.5, 1.0])
    target = _file_data(tmp_path / "target.csv", ("sig",), time=target_time)
    rpm_source = _file_data(tmp_path / "rpm.csv", ("rpm",), time=rpm_time)
    rpm_source.data["rpm"] = np.array([1000.0, 1500.0, 2000.0])
    preset = AnalysisPreset.from_current_single(
        name="cross rpm",
        method="order_time",
        signal=("target-source", "sig"),
        rpm_signal=("rpm-source", "rpm"),
        params={"rpm_factor": 2.0},
    )

    rpm = BatchRunner({
        "target-source": target,
        "rpm-source": rpm_source,
    })._rpm_values(target, preset, target_source_id="target-source")

    np.testing.assert_allclose(
        rpm,
        np.interp(target_time, rpm_time, rpm_source.data["rpm"]) * 2.0,
    )


@pytest.mark.parametrize(
    "rpm_time",
    (
        np.array([2.0, 2.5, 3.0]),
        np.array([0.0, 0.5, 0.4]),
    ),
)
def test_cross_source_rpm_rejects_incompatible_timebase_with_both_ids(
    tmp_path, rpm_time,
):
    target = _file_data(
        tmp_path / "target.csv", ("sig",), time=np.array([0.0, 0.5, 1.0]),
    )
    rpm_source = _file_data(tmp_path / "rpm.csv", ("rpm",), time=rpm_time)
    rpm_source.data["rpm"] = np.array([1000.0, 1500.0, 2000.0])
    preset = AnalysisPreset.from_current_single(
        name="cross rpm",
        method="order_time",
        signal=("target-source", "sig"),
        rpm_signal=("rpm-source", "rpm"),
        params={},
    )

    with pytest.raises(ValueError) as exc_info:
        BatchRunner({
            "target-source": target,
            "rpm-source": rpm_source,
        })._rpm_values(target, preset, target_source_id="target-source")

    message = str(exc_info.value)
    assert "target-source" in message
    assert "rpm-source" in message


def test_channel_rpm_defaults_to_same_target_source(tmp_path):
    source = _file_data(tmp_path / "same.csv", ("sig", "rpm"))
    source.data["rpm"] = np.linspace(1000.0, 2000.0, len(source.data))
    preset = AnalysisPreset.from_current_single(
        name="same rpm",
        method="order_time",
        signal=("source-a", "sig"),
        rpm_channel="rpm",
        params={"rpm_factor": 0.5},
    )

    rpm = BatchRunner({"source-a": source})._rpm_values(
        source,
        preset,
        target_source_id="source-a",
    )

    np.testing.assert_allclose(rpm, source.data["rpm"] * 0.5)


def test_zfd_disk_one_bad_one_good_continues_without_success_artifact(tmp_path):
    from mf4_analyzer.io.source_adapters import SourceAdapterRegistry
    from tests.zfd_fixtures import write_minimal_zfd, write_truncated_last_channel

    good = write_minimal_zfd(
        tmp_path / "good.zfd",
        dt=0.001,
        count=16,
        name="temp",
    )
    bad = write_truncated_last_channel(
        tmp_path / "bad.zfd", count=16, drop_bytes=24,
    )
    adapter = SourceAdapterRegistry.default().adapter_for(good)
    good_id = adapter.load_sources(good)[0].source_id
    preset = replace(
        _free_preset(signals=("temp",), policy="available_per_source"),
        source_ids=("zfd-bad", good_id),
        source_paths=(str(bad), str(good)),
    )

    result = BatchRunner({}).run(preset, tmp_path / "out")

    statuses = {item.file_id: item.status for item in result.items}
    assert statuses.get("zfd-bad") == "failed"
    assert statuses.get(good_id) == "done"
    bad_item = next(item for item in result.items if item.file_id == "zfd-bad")
    good_item = next(item for item in result.items if item.file_id == good_id)
    assert not getattr(bad_item, "data_path", None)
    assert "不完整" in (bad_item.message or "")
    assert good_item.data_path
    assert Path(good_item.data_path).exists()


def _burst_source(tmp_path, *, shifted=False, gap=False):
    from mf4_analyzer.io.channel_edit_log import replay
    from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore
    from mf4_analyzer.signal.channel_recipe import make_single

    # 1/1/4 ms bursts average 500 Hz on the requested interval. The tail
    # makes both the whole-file average and median interval unsuitable.
    t = 3.25 + np.r_[0, np.cumsum(np.tile([1, 1, 4], 2000))] / 1000
    t[3001:] = t[3000] + np.arange(1, 3001) * 0.003
    if gap:
        t[3001:] += 1.0
    signal = np.sin(2 * np.pi * 40 * np.arange(t.size) / 500.0)
    if shifted:
        fd = _file_data(tmp_path / "clock.csv", ("orig",), time=t - 0.25)
        fd.data["orig"] = signal
        (item,) = replay(fd, [make_single("sig", "Nm", "time_shift", "orig", 0.25)])
        assert item.status == "applied"
        return fd
    store = NativeSignalStore.build("burst", [AxisSpec("t", "clk", "time", "s", t)], [
        ChannelSpec(0, 1, "sig", "t", signal, unit="Nm"),
        ChannelSpec(0, 2, "rpm", "t", 600 + 40 * t, unit="rpm"),
    ])
    return FileData.from_native_store(tmp_path / "burst.mf4", store)


@pytest.mark.parametrize("shifted", [False, True])
@pytest.mark.parametrize("method", ["fft", "fft_time"])
def test_batch_uses_independent_selected_clock(tmp_path, shifted, method):
    fd = _burst_source(tmp_path, shifted=shifted)
    preset = AnalysisPreset.from_current_single(
        name="burst", method=method, signal=("burst", "sig"),
        params={"time_range": (3.25, 9.25), "nfft": 1000, "window": "hanning"},
        outputs=BatchOutput(export_data=True, export_image=False),
    )
    (item,) = BatchRunner({"burst": fd}).run(preset, tmp_path / "out").items
    assert item.status == "done", item.message
    # Heatmap recipes always cover the full recording (batch_recipe).
    fs = 500 if method == "fft" else 400
    assert item.effective_params["fs"] == pytest.approx(fs)
    frame = pd.read_csv(item.data_path)
    assert frame.loc[frame.amplitude.idxmax(), "frequency_hz"] == pytest.approx(40 * fs / 500)
    if method == "fft_time":
        assert frame.time_s.iloc[0] == pytest.approx(3.25 + 999 / (2 * fs))


def test_batch_independent_clock_respects_gaps_and_explicit_fs(tmp_path):
    fd = _burst_source(tmp_path, gap=True)
    runner = BatchRunner({"burst": fd})
    for specified, expected in [(None, 500), (750, 750)]:
        with pytest.raises(ValueError, match="断档"):
            runner._task_channel_arrays(fd, "sig", specified)
        _, _, fs = runner._task_channel_arrays(fd, "sig", specified, time_range=(3.25, 9.25))
        assert fs == pytest.approx(expected)


@pytest.mark.parametrize("cancel", [False, True])
def test_batch_independent_clock_releases_budget(tmp_path, monkeypatch, cancel):
    from threading import Event
    from mf4_analyzer import analysis_signal_prepare
    from mf4_analyzer.io.import_limits import ImportLimits, budget_context

    runner = BatchRunner({"burst": _burst_source(tmp_path)})
    preset = AnalysisPreset.from_current_single(
        name="burst", method="fft_time", signal=("burst", "sig"),
        params={"nfft": 1000},
        outputs=BatchOutput(export_data=True, export_image=False),
    )
    token = Event()
    rebuild = analysis_signal_prepare.rebuild_native_time_axis

    def cancel_during_rebuild(*args, **kwargs):
        assert budget.analysis_request_outstanding() >= 6001 * 8
        token.set()
        return rebuild(*args, **kwargs)

    monkeypatch.setattr(analysis_signal_prepare, "rebuild_native_time_axis", cancel_during_rebuild)
    with budget_context(ImportLimits(max_memory_bytes=1_000_000 if cancel else 1024)) as budget:
        (item,) = runner.run(preset, tmp_path / "out", cancel_token=token).items
        if cancel:
            assert item.status == "cancelled"
        else:
            assert not token.is_set()
            assert "预算" in item.message
        assert not item.data_path
        assert budget.analysis_request_outstanding() == 0


@pytest.mark.parametrize("group_by", ["none", "channel"])
def test_batch_native_filter_uses_selected_clock(tmp_path, group_by):
    fd = _burst_source(tmp_path, gap=True)
    preset = AnalysisPreset.from_current_single(
        name="filter", method="time", signal=("burst", "sig"),
        params={
            "time_range": (3.25, 9.25), "render_group_by": group_by,
            "filter": {"enabled": True, "spec": {"kind": "low", "order": 4, "cutoff": 30}},
        },
        outputs=BatchOutput(export_data=True, export_image=False),
    )
    (item,) = BatchRunner({"burst": fd}).run(preset, tmp_path / "out").items
    assert item.status == "done", item.message
    assert item.effective_params["fs"] == pytest.approx(500)
    assert item.effective_params["filter"]["clock"]["effective_fs"] == pytest.approx(500)


@pytest.mark.parametrize("speed_offset", [0, 0.5])
def test_batch_native_order_aligns_raw_rpm_before_rebuilding_clock(tmp_path, monkeypatch, speed_offset):
    from mf4_analyzer.io.channel_edit_log import replay
    from mf4_analyzer.io.signal_access import read_signal
    from mf4_analyzer.signal.channel_recipe import make_single
    from mf4_analyzer.signal.order_cot import COTOrderAnalyzer

    fd = _burst_source(tmp_path)
    raw_time = read_signal(fd, "sig").time
    speed = "rpm"
    if speed_offset:
        speed = "shifted_rpm"
        (edit,) = replay(fd, [make_single(speed, "rpm", "time_shift", "rpm", speed_offset)])
        assert edit.status == "applied"
        raw_time = raw_time[raw_time >= raw_time[0] + speed_offset]
    seen = {}
    compute = COTOrderAnalyzer.compute

    def capture(sig, rpm, t, params):
        seen.update(rpm=rpm, t=t)
        return compute(sig, rpm, t, params)

    monkeypatch.setattr(COTOrderAnalyzer, "compute", capture)
    item = _run_order(tmp_path, fd, "sig", speed)
    assert item.status == "done", item.message
    assert item.effective_params["fs"] == pytest.approx((len(raw_time) - 1) / np.ptp(raw_time))
    np.testing.assert_allclose(seen["rpm"], 600 + 40 * (raw_time - speed_offset))
    np.testing.assert_allclose(seen["t"], np.linspace(raw_time[0], raw_time[-1], raw_time.size))


def test_native_rpm_follows_the_clock_not_the_signal_amplitude(tmp_path):
    from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore

    time = np.array([0.0, 1.0, 2.0])
    store = NativeSignalStore.build(
        "native-rpm",
        [AxisSpec("t", "clk", "time", "s", time, fs_status="known", fs_hz=1.0)],
        [
            ChannelSpec(0, 1, "sig", "t", np.array([0.2, 1.0, 1.8]), unit="Nm"),
            ChannelSpec(0, 2, "rpm", "t", np.array([100.0, 200.0, 300.0]), unit="rpm"),
        ],
    )
    fd = FileData.from_native_store(tmp_path / "rpm.mf4", store)
    preset = AnalysisPreset.from_current_single(
        name="rpm",
        method="order_time",
        signal=("native-rpm", "sig"),
        rpm_signal=("native-rpm", "rpm"),
        params={"rpm_factor": 1.0},
    )
    rpm = BatchRunner({"native-rpm": fd})._rpm_values(
        fd, preset, target_source_id="native-rpm", target_channel="sig",
    )
    np.testing.assert_allclose(rpm, [100.0, 200.0, 300.0])


def test_custom_x_runner_rejects_an_equal_length_nonoverlapping_clock(tmp_path):
    from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore

    store = NativeSignalStore.build(
        "native-x",
        [
            AxisSpec("sig", "clk-sig", "time", "s", np.array([0.0, 1.0, 2.0]), fs_status="known", fs_hz=1.0),
            AxisSpec("xpos", "clk-x", "time", "s", np.array([10.0, 11.0, 12.0]), fs_status="known", fs_hz=1.0),
        ],
        [
            ChannelSpec(0, 1, "sig", "sig", np.array([1.0, 2.0, 3.0]), unit="Nm"),
            ChannelSpec(1, 1, "xpos", "xpos", np.array([4.0, 5.0, 6.0]), unit="mm"),
        ],
    )
    fd = FileData.from_native_store(tmp_path / "x.mf4", store)
    preset = AnalysisPreset.from_current_single(
        name="custom x",
        method="time",
        signal=("native-x", "sig"),
        params={"x_source": "channel", "x_channel": "xpos"},
        outputs=BatchOutput(export_data=True, export_image=False),
    )
    result = BatchRunner({"native-x": fd}).run(preset, tmp_path / "out")
    assert result.items
    item = result.items[0]
    assert item.status == "failed"
    assert "不重叠" in (item.message or "")
    assert not item.data_path


def test_native_time_export_keeps_unknown_fs_and_a_single_sample(tmp_path):
    from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore

    store = NativeSignalStore.build(
        "native-unknown",
        [AxisSpec("t", "clk", "time", "s", np.array([1.25]))],
        [ChannelSpec(0, 1, "sig", "t", np.array([7.5]), unit="Nm")],
    )
    fd = FileData.from_native_store(tmp_path / "one.mf4", store)
    preset = AnalysisPreset.from_current_single(
        name="one point",
        method="time",
        signal=("native-unknown", "sig"),
        outputs=BatchOutput(export_data=True, export_image=False),
    )
    result = BatchRunner({"native-unknown": fd}).run(preset, tmp_path / "out")
    item = result.items[0]
    assert item.status == "done", item.message
    text = Path(item.data_path).read_text(encoding="utf-8")
    assert "7.5" in text
    assert "1.25" in text


def test_native_frf_job_uses_the_prepared_lower_rate(tmp_path):
    from mf4_analyzer.batch_compute import _prepare_native_frf_task
    from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore

    left_fs = 2000.0
    right_fs = 1000.0
    left_time = np.arange(4000) / left_fs
    right_time = np.arange(2000) / right_fs
    tone = 80.0
    store = NativeSignalStore.build(
        "native-frf",
        [
            AxisSpec("in", "clk-in", "time", "s", left_time, fs_status="known", fs_hz=left_fs),
            AxisSpec("out", "clk-out", "time", "s", right_time, fs_status="known", fs_hz=right_fs),
        ],
        [
            ChannelSpec(0, 1, "stimulus", "in", np.sin(2.0 * np.pi * tone * left_time), unit="Nm"),
            ChannelSpec(1, 1, "response", "out", 2.0 * np.sin(2.0 * np.pi * tone * right_time), unit="Nm"),
        ],
    )
    fd = FileData.from_native_store(tmp_path / "frf.mf4", store)
    prepared = _prepare_native_frf_task(
        fd, "stimulus", "response",
        {
            "align_then_compute": True,
            "estimator": "h1",
            "t_win_s": 0.5,
            "overlap": 0.0,
            "nfft_mode": "auto",
            "window": "hanning",
            "periodic_window": True,
            "detrend": "none",
        },
    )
    assert prepared.fs == pytest.approx(right_fs)
    assert prepared.input_values.shape == prepared.output_values.shape
    assert prepared.input_time.shape == prepared.output_time.shape


def _native_same_rate_frf(path, *, count=100, fs=100.0):
    from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore

    time = np.arange(count) / fs
    store = NativeSignalStore.build(
        "native-budget",
        [AxisSpec("t0", "clock", "time", "s", time, fs_status="known", fs_hz=fs)],
        [
            ChannelSpec(0, 0, "stimulus", "t0", np.linspace(0.0, 1.0, count), unit="Nm"),
            ChannelSpec(0, 1, "response", "t0", np.linspace(1.0, 2.0, count), unit="Nm"),
        ],
    )
    return FileData.from_native_store(path, store)


def test_native_frf_prepare_passes_the_owner_byte_limit(tmp_path, monkeypatch):
    """生产 prepare_pair 必须拿到中立额度，不能靠默认 None 绕过准入。"""
    from mf4_analyzer.analysis_signal_prepare import prepare_pair
    from mf4_analyzer.batch_compute import _prepare_native_frf_task
    from mf4_analyzer.io.import_limits import analysis_request_byte_limit

    captured = {}
    real = prepare_pair

    def spy(*args, **kwargs):
        captured["byte_limit"] = kwargs.get("byte_limit", "missing")
        captured["resource_budget"] = kwargs.get("resource_budget", "missing")
        return real(*args, **kwargs)

    monkeypatch.setattr("mf4_analyzer.analysis_signal_prepare.prepare_pair", spy)
    fd = _native_same_rate_frf(tmp_path / "budget.mf4")
    _prepare_native_frf_task(
        fd, "stimulus", "response",
        {"align_then_compute": False, "t_win_s": 0.2, "overlap": 0.0, "nfft_mode": "auto",
         "window": "hanning", "periodic_window": True, "detrend": "none"},
    )
    assert captured["byte_limit"] == analysis_request_byte_limit(None)
    assert captured["byte_limit"] == 512 * 1024 * 1024
    assert captured["byte_limit"] is not None
    assert captured["resource_budget"] is None


def test_native_frf_prepare_reports_a_resource_refusal(tmp_path):
    from mf4_analyzer.batch_compute import BatchFrfDataError, _prepare_native_frf_task
    from mf4_analyzer.io.import_limits import ImportLimits, budget_context

    fd = _native_same_rate_frf(tmp_path / "tight.mf4")
    with budget_context(ImportLimits(max_memory_bytes=1600, max_output_bytes=800)):
        with pytest.raises(BatchFrfDataError, match="预算") as caught:
            _prepare_native_frf_task(
                fd, "stimulus", "response",
                {"align_then_compute": False, "t_win_s": 0.2, "overlap": 0.0,
                 "nfft_mode": "auto", "window": "hanning", "periodic_window": True,
                 "detrend": "none"},
            )
    assert "缩小" in str(caught.value)


def _native_integer_ratio_frf(path, *, origin=0.0, left_fs=2000.0, right_fs=1000.0, duration=4.0, tone=80.0, gain=2.0, delay=0.0):
    """Same-origin integer-ratio pair. The right clock is not pre-cropped."""
    from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore

    left_n = int(duration * left_fs)
    right_n = int(duration * right_fs)
    left_time = origin + np.arange(left_n) / left_fs
    right_time = origin + np.arange(right_n) / right_fs
    stimulus = np.sin(2.0 * np.pi * tone * (left_time - origin))
    response = gain * np.sin(2.0 * np.pi * tone * (right_time - origin - delay))
    store = NativeSignalStore.build(
        "native-frf-range",
        [
            AxisSpec("in", "clk-in", "time", "s", left_time, fs_status="known", fs_hz=left_fs),
            AxisSpec("out", "clk-out", "time", "s", right_time, fs_status="known", fs_hz=right_fs),
        ],
        [
            ChannelSpec(0, 1, "stimulus", "in", stimulus, unit="Nm"),
            ChannelSpec(1, 1, "response", "out", response, unit="Nm"),
        ],
    )
    return FileData.from_native_store(path, store)


def _frf_range_params(time_range):
    return {
        "align_then_compute": True,
        "time_range": time_range,
        "estimator": "h1",
        "t_win_s": 0.25,
        "overlap": 0.0,
        "nfft_mode": "auto",
        "window": "hanning",
        "periodic_window": True,
        "detrend": "none",
    }


def test_native_frf_range_keeps_the_shared_clock_origin(tmp_path):
    """[.1001, 3.5] is a same-origin 2:1 request. Cropped first samples differ."""
    from mf4_analyzer.batch_compute import BatchFrfDataError, prepare_frf_task

    fd = _native_integer_ratio_frf(tmp_path / "origin.mf4")
    outcomes = {}
    for label, span in (("0", (0.0, 3.5)), ("0.1001", (0.1001, 3.5)), ("0.1006", (0.1006, 3.5))):
        try:
            prepared = prepare_frf_task(fd, "stimulus", "response", _frf_range_params(span))
        except BatchFrfDataError as exc:
            outcomes[label] = ("error", str(exc))
            continue
        outcomes[label] = (
            "ready",
            float(prepared.fs),
            float(prepared.input_time[0]),
            float(prepared.output_time[0]),
            float(prepared.input_time[-1]),
            int(prepared.input_values.size),
        )
    assert outcomes["0"][0] == "ready", outcomes
    assert outcomes["0.1006"][0] == "ready", outcomes
    assert outcomes["0.1001"][0] == "ready", outcomes
    ready = outcomes["0.1001"]
    assert ready[1] == pytest.approx(1000.0)
    assert 0.1001 - 1e-9 <= ready[2] <= ready[4] <= 3.5 + 1e-9
    assert 0.1001 - 1e-9 <= ready[3] <= 3.5 + 1e-9


def test_fractional_clock_offset_stays_rejected(tmp_path):
    """A half-sample origin shift is not an integer-grid relationship."""
    from mf4_analyzer.batch_compute import BatchFrfDataError, prepare_frf_task
    from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore

    left_fs = 2000.0
    right_fs = 1000.0
    left_time = np.arange(8000) / left_fs
    right_time = 0.5 / left_fs + np.arange(4000) / right_fs
    store = NativeSignalStore.build(
        "native-frf-fraction",
        [
            AxisSpec("in", "clk-in", "time", "s", left_time, fs_status="known", fs_hz=left_fs),
            AxisSpec("out", "clk-out", "time", "s", right_time, fs_status="known", fs_hz=right_fs),
        ],
        [
            ChannelSpec(0, 1, "stimulus", "in", np.sin(left_time), unit="Nm"),
            ChannelSpec(1, 1, "response", "out", np.sin(right_time), unit="Nm"),
        ],
    )
    fd = FileData.from_native_store(tmp_path / "fraction.mf4", store)
    with pytest.raises(BatchFrfDataError, match="原点") as caught:
        prepare_frf_task(fd, "stimulus", "response", _frf_range_params((0.0, 3.5)))
    assert "分数" in str(caught.value)


def test_batch_runner_accepts_shared_origin_range(tmp_path):
    """BatchRunner.run is the normal entry, not only the private prepare helper."""
    fd = _native_integer_ratio_frf(tmp_path / "runner.mf4", delay=0.0)
    source_id = fd.native_store.source_id
    preset = replace(
        AnalysisPreset.free_config(
            name="shared origin range",
            method="frf",
            frf_pair_rules=(FrfPairRule("stimulus", ("response",)),),
            params={
                "align_then_compute": True,
                "time_range": [0.1001, 3.5],
                "estimator": "h1",
                "t_win_s": 0.25,
                "overlap": 0.0,
                "nfft_mode": "auto",
                "window": "hanning",
                "periodic_window": True,
                "detrend": "none",
            },
            outputs=BatchOutput(export_data=True, export_image=False),
        ),
        source_ids=(source_id,),
        source_paths=(str(tmp_path / "runner.mf4"),),
    )
    result = BatchRunner({source_id: fd}).run(preset, tmp_path / "out")
    assert result.status == "done", getattr(result, "blocked", None) or [
        (item.status, item.message) for item in result.items
    ]
    assert result.items
    item = result.items[0]
    assert item.status == "done", item.message
    frame = pd.read_csv(item.data_path)
    band = (
        (frame["coherence"] >= 0.99)
        & (np.abs(frame["frequency_hz"] - 80.0) <= 4.0)
    )
    assert bool(band.any())
    gain = frame.loc[band, "magnitude_db"].to_numpy(dtype=float)
    phase = frame.loc[band, "phase_deg_unwrapped"].to_numpy(dtype=float)
    assert np.max(np.abs(gain - 20.0 * np.log10(2.0))) <= 0.1
    assert np.max(np.abs(phase)) <= 1.0


def _shifted_sweep(tmp_path, shift, *, samples=20_000):
    """A 1 kHz speed sweep with time-shifted copies of both channels."""
    from mf4_analyzer.io.channel_edit_log import replay
    from mf4_analyzer.signal.channel_recipe import make_single

    time = np.arange(samples) / 1000.0
    rpm = 1000.0 + 200.0 * time
    source = _file_data(tmp_path / "sweep.csv", ("torque", "rpm"), time=time)
    source.data["torque"] = np.sin(2 * np.pi * 2 * np.cumsum(rpm / 60.0) / 1000.0)
    source.data["rpm"] = rpm
    results = replay(source, [
        make_single("rpm_s", "rpm", "time_shift", "rpm", shift),
        make_single("rpm_s2", "rpm", "scale", "rpm_s", 1.0),
        make_single("torque_s", "Nm", "time_shift", "torque", shift),
    ])
    assert [item.status for item in results] == ["applied"] * 3
    return source


def _run_order(tmp_path, source, signal, rpm, *, pinned=True):
    params = {"nfft": 1024, "samples_per_rev": 64, "max_order": 6.0,
              "order_res": 0.1, "time_res": 0.2}
    outputs = BatchOutput(export_data=True, export_image=False)
    if pinned:
        preset = AnalysisPreset.from_current_single(
            name="order", method="order_time", signal=("f", signal),
            rpm_signal=("f", rpm), rpm_channel=rpm, params=params, outputs=outputs,
        )
    else:
        preset = replace(AnalysisPreset.free_config(
            name="order", method="order_time", target_signals=(signal,),
            rpm_channel=rpm, params=params, outputs=outputs,
        ), file_ids=("f",))
    (item,) = BatchRunner({"f": source}).run(
        preset, tmp_path / f"{signal}-{rpm}-{pinned}",
    ).items
    return item


@pytest.fixture
def order_input(monkeypatch):
    """The signal clock and speed that reach the order computation."""
    import mf4_analyzer.batch as batch_module

    seen = {}
    original = batch_module.preprocess_batch_signal

    def capture(sig, time, fs, params, **kwargs):
        seen.update(sig=np.array(sig), time=np.array(time), rpm=np.array(kwargs["rpm"]))
        return original(sig, time, fs, params, **kwargs)

    monkeypatch.setattr(batch_module, "preprocess_batch_signal", capture)
    return seen


@pytest.mark.parametrize("pinned", [True, False])
@pytest.mark.parametrize("shift, signal, rpm, lo, hi", [
    (0.5, "torque", "rpm_s", 0.5, 19.999),
    (0.5, "torque", "rpm_s2", 0.5, 19.999),
    (-0.5, "torque", "rpm_s", 0.0, 19.499),
    (0.5, "torque_s", "rpm", 0.5, 19.999),
])
def test_batch_order_uses_the_overlap_of_time_shifted_channels(
    tmp_path, order_input, pinned, shift, signal, rpm, lo, hi,
):
    source = _shifted_sweep(tmp_path, shift)
    item = _run_order(tmp_path, source, signal, rpm, pinned=pinned)

    assert item.status == "done", item.message
    time = order_input["time"]
    assert time[[0, -1]] == pytest.approx([lo, hi], abs=1e-9)
    speed_shift = shift if rpm != "rpm" else 0.0
    np.testing.assert_allclose(order_input["rpm"], 1000.0 + 200.0 * (time - speed_shift))
    signal_shift = shift if signal == "torque_s" else 0.0
    np.testing.assert_array_equal(
        order_input["sig"],
        source.data["torque"].to_numpy()[np.rint((time - signal_shift) * 1000).astype(int)],
    )
    (warning,) = [text for text in item.warnings if "重叠" in text]
    assert f"{lo:.3f}–{hi:.3f} s" in warning


def test_batch_order_keeps_the_full_range_when_both_channels_shift_together(
    tmp_path, order_input,
):
    source = _shifted_sweep(tmp_path, 0.5)
    item = _run_order(tmp_path, source, "torque_s", "rpm_s")

    assert item.status == "done", item.message
    assert not [text for text in item.warnings if "重叠" in text]
    np.testing.assert_array_equal(order_input["sig"], source.data["torque"])
    np.testing.assert_allclose(order_input["rpm"], source.data["rpm"])


def test_batch_order_reports_time_shift_without_any_overlap(tmp_path):
    item = _run_order(tmp_path, _shifted_sweep(tmp_path, 30.0), "torque", "rpm_s")

    assert item.status != "done"
    assert "没有重叠" in item.message


def test_batch_order_trims_a_shifted_speed_from_another_source(tmp_path, order_input):
    source = _shifted_sweep(tmp_path, 0.5)
    target = _file_data(tmp_path / "target.csv", ("torque",), time=np.arange(20_000) / 1000.0)
    preset = AnalysisPreset.from_current_single(
        name="order", method="order_time", signal=("target", "torque"),
        rpm_signal=("f", "rpm_s"), rpm_channel="rpm_s",
        params={"nfft": 1024, "samples_per_rev": 64, "max_order": 6.0,
                "order_res": 0.1, "time_res": 0.2},
        outputs=BatchOutput(export_data=True, export_image=False),
    )
    (item,) = BatchRunner({"target": target, "f": source}).run(preset, tmp_path / "out").items

    assert item.status == "done", item.message
    time = order_input["time"]
    assert time[[0, -1]] == pytest.approx([0.5, 19.999], abs=1e-9)
    np.testing.assert_allclose(order_input["rpm"], 1000.0 + 200.0 * (time - 0.5))


def test_batch_order_trims_a_shifted_native_speed(tmp_path, order_input):
    from mf4_analyzer.io.channel_edit_log import replay
    from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore
    from mf4_analyzer.signal.channel_recipe import make_single

    time = np.arange(20_000) / 1000.0
    store = NativeSignalStore.build(
        "f", [AxisSpec("t", "clk", "time", "s", time, fs_status="known", fs_hz=1000.0)],
        [ChannelSpec(0, 1, "torque", "t", np.sin(2 * np.pi * 40 * time), unit="Nm"),
         ChannelSpec(0, 2, "rpm", "t", 1000.0 + 200.0 * time, unit="rpm")],
    )
    source = FileData.from_native_store(tmp_path / "sweep.mf4", store)
    (result,) = replay(source, [make_single("rpm_s", "rpm", "time_shift", "rpm", 0.5)])
    assert result.status == "applied"
    item = _run_order(tmp_path, source, "torque", "rpm_s")

    assert item.status == "done", item.message
    axis = order_input["time"]
    assert axis[[0, -1]] == pytest.approx([0.5, 19.999], abs=1e-9)
    np.testing.assert_allclose(order_input["rpm"], 1000.0 + 200.0 * (axis - 0.5))


def _clocked_source(path, channels):
    """A native source; ``channels`` maps a name to ``(time, values, unit)``."""
    from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore

    store = NativeSignalStore.build(
        "f",
        [AxisSpec(name, f"clk-{name}", "time", "s", time)
         for name, (time, _values, _unit) in channels.items()],
        [ChannelSpec(index, 1, name, name, values, unit=unit)
         for index, (name, (_time, values, unit)) in enumerate(channels.items())],
    )
    return FileData.from_native_store(path, store)


def _sweep_speed(time):
    return 600.0 + 40.0 * time


def _sweep_torque(time, order=2.0):
    """A pure ``order`` component of ``_sweep_speed``, in closed form."""
    return np.sin(2 * np.pi * order * (600.0 * time + 20.0 * time ** 2) / 60.0)


def _torque_clock(*, uneven=False):
    """500 Hz from 0.004 s to 30 s; ``uneven`` slows the last 10 s to 400 Hz."""
    if not uneven:
        return np.arange(2, 15_001) / 500.0
    return np.r_[np.arange(2, 10_001) / 500.0, 20.0 + np.arange(1, 4001) / 400.0]


#: About 10 Hz: 22 ms later than the torque clock and 74 ms shorter at the end.
_SLOW_CLOCK = 0.026 + np.arange(300) / 10.0


def _order_source(path, torque_time, speed_time):
    return _clocked_source(path, {
        "torque": (torque_time, _sweep_torque(torque_time), "Nm"),
        "rpm": (speed_time, _sweep_speed(speed_time), "rpm"),
    })


def _peak_order(item):
    frame = pd.read_csv(item.data_path)
    order = next(name for name in frame.columns if name.startswith("order"))
    return frame.groupby(order)["amplitude"].mean().idxmax()


@pytest.mark.parametrize("pinned", [True, False])
@pytest.mark.parametrize("jitter", [False, True])
def test_batch_order_uses_the_period_a_slow_speed_channel_recorded(
    tmp_path, order_input, pinned, jitter,
):
    torque_time = _torque_clock()
    if jitter:  # The rate is then a mean over the samples that remain.
        torque_time = torque_time + np.random.default_rng(3).uniform(-4e-4, 4e-4, torque_time.size)
    kept = torque_time[(torque_time >= _SLOW_CLOCK[0]) & (torque_time <= _SLOW_CLOCK[-1])]
    assert 0 < torque_time.size - kept.size < 60
    item = _run_order(
        tmp_path, _order_source(tmp_path / "a.mf4", torque_time, _SLOW_CLOCK),
        "torque", "rpm", pinned=pinned,
    )
    assert item.status == "done", item.message
    np.testing.assert_array_equal(order_input["time"], kept)
    np.testing.assert_array_equal(order_input["sig"], _sweep_torque(kept))
    np.testing.assert_allclose(order_input["rpm"], _sweep_speed(kept), rtol=1e-12)
    assert _peak_order(item) == pytest.approx(2.0, abs=0.051)
    # Sampling phase explains the loss: recorded as a fact, not a warning.
    assert not [text for text in item.warnings if "时段" in text]
    assert item.effective_params["common_time_span"] == {
        "companion": "rpm", "start": kept[0], "end": kept[-1],
        "signal_start": torque_time[0], "signal_end": torque_time[-1],
    }

    # The same recording cut to that period by hand gives the same table.
    manual = _run_order(
        tmp_path / "manual", _order_source(tmp_path / "b.mf4", kept, _SLOW_CLOCK),
        "torque", "rpm", pinned=pinned,
    )
    assert manual.status == "done", manual.message
    assert "common_time_span" not in manual.effective_params
    assert item.effective_params["fs"] == manual.effective_params["fs"]
    assert ("time_axis" in item.effective_params) is jitter
    assert item.effective_params["nfft_effective"] == manual.effective_params["nfft_effective"]
    assert Path(item.data_path).read_bytes() == Path(manual.data_path).read_bytes()


@pytest.mark.parametrize("native_target", [True, False])
@pytest.mark.parametrize("unit, factor", [("rpm", 1.0), ("mm/s", 12.0)])
def test_batch_order_uses_the_common_period_of_two_sources(
    tmp_path, order_input, native_target, unit, factor,
):
    time = _torque_clock()
    if native_target:
        target = _clocked_source(tmp_path / "t.mf4", {"torque": (time, _sweep_torque(time), "Nm")})
    else:
        target = _file_data(tmp_path / "t.csv", ("torque",), time=time)
        target.data["torque"] = _sweep_torque(time)
    speed = _clocked_source(
        tmp_path / "s.mf4", {"rpm": (_SLOW_CLOCK, _sweep_speed(_SLOW_CLOCK) / factor, unit)})
    preset = AnalysisPreset.from_current_single(
        name="order", method="order_time", signal=("target", "torque"),
        rpm_signal=("speed", "rpm"), rpm_channel="rpm",
        params={"nfft": 1024, "samples_per_rev": 64, "max_order": 6.0,
                "order_res": 0.1, "time_res": 0.2, "rpm_factor": factor},
        outputs=BatchOutput(export_data=True, export_image=False),
    )
    (item,) = BatchRunner({"target": target, "speed": speed}).run(preset, tmp_path / "out").items

    assert item.status == "done", item.message
    kept = time[(time >= _SLOW_CLOCK[0]) & (time <= _SLOW_CLOCK[-1])]
    np.testing.assert_array_equal(order_input["time"], kept)
    np.testing.assert_allclose(order_input["rpm"], _sweep_speed(kept), rtol=1e-12)
    assert _peak_order(item) == pytest.approx(2.0, abs=0.051)
    assert not [text for text in item.warnings if "时段" in text]


def test_batch_order_warns_when_the_speed_misses_a_large_part(tmp_path, order_input):
    speed_time = 8.026 + np.arange(150) / 10.0
    item = _run_order(
        tmp_path, _order_source(tmp_path / "a.mf4", _torque_clock(), speed_time), "torque", "rpm",
    )
    assert item.status == "done", item.message
    assert order_input["time"][[0, -1]] == pytest.approx([8.026, 22.926])
    (warning,) = [text for text in item.warnings if "时段" in text]
    assert "8.026–22.926 s" in warning and "0.004–30.000 s" in warning
    assert "平移" not in warning
    assert _peak_order(item) == pytest.approx(2.0, abs=0.051)


def test_batch_order_without_a_common_period_names_both_recordings(tmp_path):
    item = _run_order(
        tmp_path, _order_source(tmp_path / "a.mf4", _torque_clock(), 100.0 + _SLOW_CLOCK),
        "torque", "rpm",
    )
    assert item.status == "failed"
    assert "不重叠" in item.message and "平移" not in item.message
    assert "0.004–30.000 s" in item.message and "100.026–129.926 s" in item.message
    assert not item.data_path


@pytest.mark.parametrize("case, reason", [
    ("reversed", "严格递增"),
    ("invalid_speed", "非有限值"),
    ("gap", "断档"),
])
def test_batch_order_common_period_keeps_the_other_refusals(tmp_path, case, reason):
    torque_time, speed_time = _torque_clock(), _SLOW_CLOCK.copy()
    speed = _sweep_speed(speed_time)
    if case == "reversed":
        speed_time[100] = speed_time[98]
    elif case == "invalid_speed":
        speed[100] = np.nan
    else:
        torque_time = np.r_[torque_time[:5000], torque_time[7000:]]
    source = _clocked_source(tmp_path / "a.mf4", {
        "torque": (torque_time, _sweep_torque(torque_time), "Nm"),
        "rpm": (speed_time, speed, "rpm"),
    })
    item = _run_order(tmp_path, source, "torque", "rpm")
    assert item.status == "failed"
    assert reason in item.message
    assert "重叠" not in item.message


@pytest.mark.parametrize("noise", [0.0, 5e-10])
def test_batch_order_keeps_every_sample_of_one_shared_clock(tmp_path, order_input, noise):
    """Clocks equal within the alignment tolerance lose no end sample."""
    time = np.arange(20_000) / 1000.0
    target = _file_data(tmp_path / "t.csv", ("torque",), time=time)
    speed = _file_data(tmp_path / "s.csv", ("rpm",), time=time + noise)
    speed.data["rpm"] = _sweep_speed(time)
    preset = AnalysisPreset.from_current_single(
        name="order", method="order_time", signal=("t", "torque"),
        rpm_signal=("s", "rpm"), rpm_channel="rpm",
        params={"nfft": 1024, "samples_per_rev": 64, "max_order": 6.0,
                "order_res": 0.1, "time_res": 0.2},
        outputs=BatchOutput(export_data=True, export_image=False),
    )
    (item,) = BatchRunner({"t": target, "s": speed}).run(preset, tmp_path / "out").items
    assert item.status == "done", item.message
    np.testing.assert_array_equal(order_input["time"], time)
    np.testing.assert_array_equal(order_input["sig"], target.data["torque"])
    np.testing.assert_array_equal(order_input["rpm"], speed.data["rpm"])
    assert "common_time_span" not in item.effective_params


def _run_custom_x(tmp_path, source, monkeypatch, *, group_by="none", x="angle", **params):
    """Run one custom-X export and return the item with its plotted series."""
    series = []
    build = BatchRunner._build_time_series

    def capture(self, **kwargs):
        result = build(self, **kwargs)
        series.extend(result)
        return result

    monkeypatch.setattr(BatchRunner, "_build_time_series", capture)
    preset = AnalysisPreset.from_current_single(
        name="custom x", method="time", signal=("f", "torque"),
        params={"x_source": "channel", "x_channel": x, "render_group_by": group_by, **params},
        outputs=BatchOutput(export_data=True, export_image=True),
    )
    (item,) = BatchRunner({"f": source}).run(preset, tmp_path / "out").items
    return item, series


def _angle_source(path, torque_time, angle_time):
    return _clocked_source(path, {
        "torque": (torque_time, _sweep_torque(torque_time), "Nm"),
        "angle": (angle_time, 5.0 * angle_time - 30.0, "deg"),
    })


@pytest.mark.parametrize("group_by", ["none", "channel"])
def test_batch_custom_x_uses_the_common_period(tmp_path, monkeypatch, group_by):
    time = _torque_clock()
    kept = time[(time >= _SLOW_CLOCK[0]) & (time <= _SLOW_CLOCK[-1])]
    item, (series,) = _run_custom_x(
        tmp_path, _angle_source(tmp_path / "x.mf4", time, _SLOW_CLOCK), monkeypatch,
        group_by=group_by,
    )
    assert item.status == "done", item.message
    np.testing.assert_allclose(series.x, 5.0 * kept - 30.0, atol=1e-9)
    np.testing.assert_array_equal(series.y, _sweep_torque(kept))
    frame = pd.read_csv(item.data_path)
    np.testing.assert_allclose(frame["time_s"], kept, atol=1e-12)
    assert item.effective_params["preprocess"]["output_samples"] == kept.size
    assert item.effective_params["common_time_span"]["companion"] == "x"
    assert not [text for text in item.warnings if "时段" in text]


@pytest.mark.parametrize("group_by", ["none", "channel"])
def test_batch_custom_x_warns_when_a_large_part_is_missing(tmp_path, monkeypatch, group_by):
    source = _angle_source(
        tmp_path / "x.mf4", _torque_clock(), 8.026 + np.arange(150) / 10.0)
    item, (series,) = _run_custom_x(tmp_path, source, monkeypatch, group_by=group_by)
    assert item.status == "done", item.message
    assert len(series.x) == len(series.y) == len(pd.read_csv(item.data_path))
    (warning,) = [text for text in item.warnings if "时段" in text]
    assert "自定义横坐标" in warning
    assert "8.026–22.926 s" in warning and "0.004–30.000 s" in warning


@pytest.mark.parametrize("time_range, start, stop, warns", [
    # X samples bracket both edges, so the whole range is computed.
    ((10.0, 12.0), 10.0, 12.0, False),
    # Shorter than one X interval: still between two recorded samples.
    ((10.04, 10.1), 10.04, 10.1, False),
    ((0.0, 12.0), 0.026, 12.0, False),
    ((20.0, 40.0), 20.0, 22.926, True),
])
def test_batch_custom_x_counts_a_loss_only_inside_the_selected_range(
    tmp_path, monkeypatch, time_range, start, stop, warns,
):
    clock = 0.026 + np.arange(300 if stop != 22.926 else 230) / 10.0
    item, (series,) = _run_custom_x(
        tmp_path, _angle_source(tmp_path / "x.mf4", _torque_clock(), clock), monkeypatch,
        time_range=time_range,
    )
    assert item.status == "done", item.message
    used = pd.read_csv(item.data_path)["time_s"].to_numpy()
    assert used[[0, -1]] == pytest.approx([start, stop], abs=1e-9)
    np.testing.assert_allclose(series.x, 5.0 * used - 30.0, atol=1e-9)
    warnings = [text for text in item.warnings if "时段" in text]
    assert len(warnings) == int(warns)
    if warns:
        assert "所选范围" in warnings[0] and "20.000–30.000 s" in warnings[0]


@pytest.mark.parametrize("time_range", [(1.0, 3.0), (27.0, 29.0)])
def test_batch_custom_x_reports_a_range_the_companion_never_recorded(
    tmp_path, monkeypatch, time_range,
):
    source = _angle_source(
        tmp_path / "x.mf4", _torque_clock(), 8.026 + np.arange(150) / 10.0)
    item, _series = _run_custom_x(tmp_path, source, monkeypatch, time_range=time_range)
    assert item.status == "failed"
    assert "不重叠" in item.message and "8.026–22.926 s" in item.message
    assert f"{time_range[0]:.3f}–{time_range[1]:.3f} s" in item.message


def test_batch_custom_x_filters_at_the_rate_of_the_common_period(tmp_path, monkeypatch):
    # The 400 Hz tail starts at 20 s and the X channel stops before it.
    params = {"filter": {"enabled": True, "spec": {"kind": "low", "order": 4, "cutoff": 30}}}
    time, clock = _torque_clock(uneven=True), 0.026 + np.arange(199) / 10.0
    kept = time[(time >= clock[0]) & (time <= clock[-1])]
    item, series = _run_custom_x(
        tmp_path, _angle_source(tmp_path / "x.mf4", time, clock), monkeypatch, **params)
    manual, expected = _run_custom_x(
        tmp_path / "manual", _angle_source(tmp_path / "y.mf4", kept, clock), monkeypatch, **params)
    assert item.status == manual.status == "done", (item.message, manual.message)
    assert item.effective_params["fs"] == manual.effective_params["fs"] == pytest.approx(500)
    assert len(expected) == 2
    for left, right in zip(series[:2], expected, strict=True):
        np.testing.assert_array_equal(left.x, right.x)
        np.testing.assert_array_equal(left.y, right.y)


def test_batch_custom_x_uses_the_overlap_of_a_shifted_table_channel(tmp_path, monkeypatch):
    source = _shifted_sweep(tmp_path, 0.5, samples=4000)
    item, (series,) = _run_custom_x(tmp_path, source, monkeypatch, x="rpm_s")
    assert item.status == "done", item.message
    used = pd.read_csv(item.data_path)["time_s"].to_numpy()
    assert used[[0, -1]] == pytest.approx([0.5, 3.999])
    np.testing.assert_allclose(series.x, 1000.0 + 200.0 * (used - 0.5))
    np.testing.assert_array_equal(series.y, source.data["torque"].to_numpy()[500:])
    (warning,) = [text for text in item.warnings if "重叠" in text]
    assert "时间平移后" in warning and "0.500–3.999 s" in warning


@pytest.mark.parametrize("time_range", [None, (1.0, 2.0)])
def test_batch_custom_x_leaves_a_shared_table_clock_alone(tmp_path, monkeypatch, time_range):
    source = _shifted_sweep(tmp_path, 0.5, samples=4000)
    params = {} if time_range is None else {"time_range": time_range}
    item, (series,) = _run_custom_x(tmp_path, source, monkeypatch, x="rpm", **params)
    assert item.status == "done", item.message
    kept = slice(None) if time_range is None else slice(1000, 2001)
    np.testing.assert_array_equal(series.x, source.data["rpm"].to_numpy()[kept])
    np.testing.assert_array_equal(series.y, source.data["torque"].to_numpy()[kept])
    assert item.effective_params["preprocess"]["input_samples"] == 4000
    assert "common_time_span" not in item.effective_params


_FRF_PARAMS = {"estimator": "h1", "t_win_s": 0.5, "overlap": 0.5,
               "nfft_mode": "auto", "window": "hanning", "detrend": "constant"}


def _shifted_frf_source(tmp_path, shift, *, samples=4000):
    """A 1 kHz table whose response is twice the command, plus shifted copies."""
    from mf4_analyzer.io.channel_edit_log import replay
    from mf4_analyzer.signal.channel_recipe import make_single

    time = np.arange(samples) / 1000.0
    source = _file_data(tmp_path / "pair.csv", ("command", "response"), time=time)
    noise = np.random.default_rng(7).normal(size=samples)
    source.data["command"] = noise
    source.data["response"] = 2.0 * noise + 0.1 * np.sin(2 * np.pi * 50 * time)
    results = replay(source, [
        make_single("command_s", "Nm", "time_shift", "command", shift),
        make_single("response_s", "rpm", "time_shift", "response", shift),
    ])
    assert [item.status for item in results] == ["applied"] * 2
    return source


def _run_frf(tmp_path, source, pair, **params):
    preset = replace(AnalysisPreset.free_config(
        name="frf", method="frf", frf_pair_rules=(FrfPairRule(pair[0], (pair[1],)),),
        params={**_FRF_PARAMS, **params},
        outputs=BatchOutput(export_data=True, export_image=False),
    ), file_ids=("f",))
    result = BatchRunner({"f": source}).run(preset, tmp_path / "-".join(pair))
    (item,) = result.items
    return item


@pytest.mark.parametrize("pair, shift, time_range, kept, lead", [
    # kept: first/last row of the input channel; lead: output row minus input row.
    (("command", "response_s"), 0.5, None, (500, 3999), -500),
    (("command_s", "response"), 0.5, None, (0, 3499), 500),
    (("command", "response_s"), -0.5, None, (0, 3499), 500),
    (("command_s", "response_s"), 0.5, None, (0, 3999), 0),
    # Both channels of one fractional shift still share a clock.
    (("command_s", "response_s"), 0.00025, None, (0, 3999), 0),
    (("command", "response_s"), 0.5, (1.0, 3.0), (1000, 3000), -500),
    (("command", "response_s"), 0.5, (0.0, 2.0), (500, 2000), -500),
])
def test_batch_frf_pairs_time_shifted_table_channels_on_their_own_clock(
    tmp_path, pair, shift, time_range, kept, lead,
):
    from mf4_analyzer.signal.frf import FrfParams, compute_frf

    source = _shifted_frf_source(tmp_path, shift)
    item = _run_frf(tmp_path, source, pair,
                    **({} if time_range is None else {"time_range": list(time_range)}))

    assert item.status == "done", item.message
    first, last = kept
    expected = compute_frf(
        source.data["command"].to_numpy()[first:last + 1],
        source.data["response"].to_numpy()[first + lead:last + 1 + lead],
        fs=1000.0, params=FrfParams(**_FRF_PARAMS),
    )
    frame = pd.read_csv(item.data_path)
    np.testing.assert_allclose(frame["transfer_real"], expected.transfer.real, atol=1e-9)
    np.testing.assert_allclose(frame["transfer_imag"], expected.transfer.imag, atol=1e-9)
    warnings = [text for text in item.warnings if "重叠" in text]
    asked = (0.0, np.inf) if time_range is None else time_range
    trimmed = shift in (0.5, -0.5) and pair != ("command_s", "response_s") and asked != (1.0, 3.0)
    assert len(warnings) == int(trimmed)
    if trimmed:
        start = first / 1000.0 + (shift if pair[0] == "command_s" else 0.0)
        assert f"{start:.3f}–{start + (last - first) / 1000.0:.3f} s" in warnings[0]


@pytest.mark.parametrize("shift, time_range, reason", [
    (0.0005, None, "分数延时"),
    (30.0, None, "缺少共同时间段"),
    (0.5, [0.0, 0.4], "选区内共同样本不足"),
])
def test_batch_frf_refuses_what_the_gui_refuses_for_shifted_channels(
    tmp_path, shift, time_range, reason,
):
    source = _shifted_frf_source(tmp_path, shift)
    params = {} if time_range is None else {"time_range": time_range}
    item = _run_frf(tmp_path, source, ("command", "response_s"), **params)

    assert item.status == "failed"
    assert reason in item.message


def _edited_source(path, recipes, *, channels=("torque", "rpm", "angle"), samples=4000):
    """A table stored on disk, loaded afresh with one set of channel edits."""
    from mf4_analyzer.io.channel_edit_log import replay
    from mf4_analyzer.signal.channel_recipe import make_single

    source = _file_data(path, channels, time=np.arange(samples) / 1000.0)
    source.data["rpm"] = np.linspace(1000.0, 2000.0, samples)
    if not path.exists():
        source.data.to_csv(path, index=False)
    results = replay(source, [make_single(name, "", fn, src, param)
                              for name, fn, src, param in recipes])
    assert all(item.status == "applied" for item in results), [i.reason for i in results]
    return source


def _resume_preset(method, signal, *, pair=None, rpm=None, rpm_source="f", params=None,
                   image=False, conflict_policy="auto_number"):
    outputs = BatchOutput(export_data=True, export_image=image, resume_policy="manifest",
                          conflict_policy=conflict_policy)
    defaults = {
        "fft": {"nfft": 256, "window": "hanning"},
        "time": {},
        "frf": _FRF_PARAMS,
        "order_time": {"nfft": 1024, "samples_per_rev": 64, "max_order": 6.0,
                       "order_res": 0.5, "time_res": 0.2},
    }[method]
    params = {**defaults, **(params or {})}
    if method == "frf":
        preset = AnalysisPreset.free_config(
            name="resume", method=method, frf_pair_rules=(FrfPairRule(pair[0], (pair[1],)),),
            params=params, outputs=outputs)
        return replace(preset, file_ids=("f",))
    if rpm is not None and rpm_source is not None:
        return AnalysisPreset.from_current_single(
            name="resume", method=method, signal=("f", signal), rpm_signal=(rpm_source, rpm),
            rpm_channel=rpm, params=params, outputs=outputs)
    return replace(AnalysisPreset.free_config(
        name="resume", method=method, target_signals=(signal,), rpm_channel=rpm or "",
        params=params, outputs=outputs), file_ids=("f",))


_EDITS = {
    "scale": (("d", "scale", "torque", 2.0), ("d", "scale", "torque", 3.0)),
    "offset": (("d", "offset", "torque", 1.0), ("d", "offset", "torque", 5.0)),
    "time_shift": (("d", "time_shift", "torque", 0.5), ("d", "time_shift", "torque", 0.7)),
}


@pytest.mark.parametrize("mode", ["线性平均", "峰值保持"])
@pytest.mark.parametrize("nfft", [256, None])
def test_resume_rejects_fft_computed_with_legacy_one_percent_overlap(
    tmp_path, monkeypatch, mode, nfft,
):
    from mf4_analyzer import batch_compute
    from mf4_analyzer.batch_manifest import load_batch_manifest
    from mf4_analyzer.signal.analysis_defaults import normalize_overlap_fraction

    preset = _resume_preset("fft", "torque", params={
        "avg_mode": mode, "avg_overlap": 1, "nfft": nfft,
    })
    source = _edited_source(tmp_path / "a.csv", [])

    def run(manifest=None):
        result = BatchRunner({"f": source}).run(
            preset, tmp_path / "out", resume_manifest=manifest,
        )
        (item,) = result.items
        return item, load_batch_manifest(result.manifest_path)

    with monkeypatch.context() as legacy:
        legacy.setattr(batch_compute, "average_overlap_fraction", normalize_overlap_fraction)
        old, manifest = run()
    assert old.effective_params["overlap"] == 0.95
    current, updated = run(manifest)
    assert current.status == "done", current.message
    assert current.effective_params["overlap"] == 0.01
    assert Path(current.data_path).read_bytes() != Path(old.data_path).read_bytes()
    assert run(updated)[0].status == "resumed"
    del manifest["entries"][0]["effective_facts"]["overlap"]
    assert run(manifest)[0].status == "done"


@pytest.mark.parametrize("change", ["rebuild", "time", "fs"])
def test_resume_recomputes_table_derivation_after_clock_change(tmp_path, change):
    source = _edited_source(tmp_path / "a.csv", [_EDITS["scale"][0]])
    runner = BatchRunner({"f": source})
    preset = _resume_preset("time" if change == "time" else "fft", "d")

    def run(manifest=None):
        result = runner.run(preset, tmp_path / "out", resume_manifest=manifest)
        (item,) = result.items
        return item, result.manifest_path

    initial, manifest = run()
    assert initial.status == "done", initial.message
    assert run(manifest)[0].status == "resumed"
    if change == "rebuild":
        source.rebuild_time_axis(2000.0)
    elif change == "time":
        source.time_array = source.time_array + 0.25
    else:
        source.fs = 2000.0
    changed, updated = run(manifest)
    assert changed.status == "done", changed.message
    if change == "rebuild":
        assert pd.read_csv(changed.data_path)["frequency_hz"][1] == pytest.approx(2000 / 256)
    if change == "time":
        assert Path(initial.data_path).read_bytes() != Path(changed.data_path).read_bytes()
    assert run(updated)[0].status == "resumed"


def test_derived_channels_share_one_clock_digest_per_run(tmp_path, monkeypatch):
    from mf4_analyzer import batch_manifest

    source = _edited_source(tmp_path / "a.csv", [
        ("d", "scale", "torque", 2.0), ("x", "offset", "angle", 0.5),
    ])
    preset = _resume_preset("time", "d", params={"x_source": "channel", "x_channel": "x"})
    runner = BatchRunner({"f": source})
    calls = []
    original = batch_manifest._table_clock_digest

    def count(fd, channel):
        calls.append(channel)
        return original(fd, channel)

    monkeypatch.setattr(batch_manifest, "_table_clock_digest", count)
    first = runner.run(preset, tmp_path / "out")
    assert first.items[0].status == "done"
    assert len(calls) == 1
    second = runner.run(preset, tmp_path / "out", resume_manifest=first.manifest_path)
    assert second.items[0].status == "resumed"
    assert len(calls) == 2


@pytest.mark.parametrize("method", ["fft", "time"])
@pytest.mark.parametrize("edit", list(_EDITS))
def test_resume_recomputes_a_derived_channel_whose_parameter_changed(tmp_path, edit, method):
    from mf4_analyzer.batch_manifest import load_batch_manifest

    before, after = _EDITS[edit]
    preset = _resume_preset(method, "d")
    path = tmp_path / "a.csv"

    def run(recipe, manifest=None):
        runner = BatchRunner({"f": _edited_source(path, [recipe])})
        result = runner.run(preset, tmp_path / "out", resume_manifest=manifest)
        (item,) = result.items
        return item, result.manifest_path

    first, first_manifest = run(before)
    old_bytes = Path(first.data_path).read_bytes()
    same, _ = run(before, first_manifest)
    assert (same.status, same.data_path) == ("resumed", first.data_path)

    changed, changed_manifest = run(after, first_manifest)
    assert changed.status == "done", changed.message
    assert changed.data_path != first.data_path
    if method == "time":  # A spectrum need not move with a pure time shift.
        assert Path(changed.data_path).read_bytes() != old_bytes
    assert Path(first.data_path).read_bytes() == old_bytes
    again, _ = run(after, changed_manifest)
    assert (again.status, again.data_path) == ("resumed", changed.data_path)

    # Only a digest is stored, and a manifest without it proves nothing.
    manifest = load_batch_manifest(first_manifest)
    (entry,) = manifest["entries"]
    fact = entry["source"]["channel_edits"]["target"]
    assert fact["channel"] == "d" and len(fact["sha256"]) == 64
    assert set(fact) == {"channel", "unit", "sha256"}
    entry["source"].pop("channel_edits")
    assert run(before, manifest)[0].status == "done"


@pytest.mark.parametrize("role, preset, fn", [
    (role, preset, fn) for fn in ("scale", "time_shift") for role, preset in [
        ("rpm", _resume_preset("order_time", "torque", rpm="d")),
        ("rpm", _resume_preset("order_time", "torque", rpm="d", rpm_source=None)),
        ("rpm", _resume_preset("order_time", "torque", rpm="d", rpm_source="g")),
        ("frf_input", _resume_preset("frf", None, pair=("d", "torque"))),
        ("frf_output", _resume_preset("frf", None, pair=("torque", "d"))),
        ("x", _resume_preset("time", "torque", params={"x_source": "channel", "x_channel": "d"})),
    ]
    # Custom X must cover the whole signal, so a shifted one never computes.
    if (role, fn) != ("x", "time_shift")
])
def test_resume_follows_edits_of_every_channel_a_task_reads(tmp_path, role, preset, fn):
    from mf4_analyzer.batch_manifest import load_batch_manifest

    def recipe(step):
        # ``d`` itself is the same recipe; only the channel it is built on moves.
        return [("up", fn, "rpm", step), ("d", "offset", "up", 1.0)]

    def run(step, manifest=None):
        files = {"f": _edited_source(tmp_path / "f.csv", recipe(step)),
                 "g": _edited_source(tmp_path / "g.csv", recipe(step))}
        result = BatchRunner(files).run(preset, tmp_path / "out", resume_manifest=manifest)
        (item,) = result.items
        return item, result.manifest_path

    first, manifest = run(0.25)
    assert first.status == "done", first.message
    (entry,) = load_batch_manifest(manifest)["entries"]
    assert set(entry["source"]["channel_edits"]) == {role}
    assert run(0.25, manifest)[0].status == "resumed"
    changed, _ = run(0.5, manifest)
    assert changed.status == "done", changed.message
    assert changed.data_path != first.data_path


def test_resume_keeps_unedited_channels_when_another_channel_changed(tmp_path):
    from mf4_analyzer.batch_manifest import load_batch_manifest

    preset = _resume_preset("fft", "torque")

    def run(param, manifest=None):
        source = _edited_source(tmp_path / "a.csv", [("d", "scale", "torque", param)])
        result = BatchRunner({"f": source}).run(preset, tmp_path / "out", resume_manifest=manifest)
        return result.items[0], result.manifest_path

    _first, manifest = run(2.0)
    (entry,) = load_batch_manifest(manifest)["entries"]
    assert "channel_edits" not in entry["source"]
    assert run(3.0, manifest)[0].status == "resumed"


def test_resume_notices_a_loader_channel_replaced_by_a_recipe(tmp_path):
    from mf4_analyzer.io.channel_edit_log import replay
    from mf4_analyzer.signal.channel_recipe import RemoveEntry, make_single

    preset = _resume_preset("fft", "torque")
    original = _edited_source(tmp_path / "a.csv", [])
    manifest = BatchRunner({"f": original}).run(preset, tmp_path / "out").manifest_path
    replaced = _edited_source(tmp_path / "a.csv", [])
    replay(replaced, [RemoveEntry(("torque",)), make_single("torque", "", "scale", "angle", 1.0)])

    (item,) = BatchRunner({"f": replaced}).run(
        preset, tmp_path / "out", resume_manifest=manifest).items
    assert item.status == "done", item.message


@pytest.mark.parametrize("edited_role", ["target", "x", "clock"])
def test_grouped_resume_recomputes_only_the_edited_member(tmp_path, edited_role):
    pytest.importorskip("PyQt5")
    on_x = edited_role == "x"
    params = {"render_group_by": "channel"}
    if on_x:
        params.update(x_source="channel", x_channel="d")
    base = _resume_preset("time", "torque" if on_x else "d", params=params)
    preset = replace(base, file_ids=("f", "g"), outputs=replace(
        base.outputs, export_image=True, image_size="custom", image_width=960, image_height=540))

    def run(param, manifest=None):
        scale = 2.0 if edited_role == "clock" else param
        files = {"f": _edited_source(tmp_path / "f.csv", [("d", "scale", "angle", scale)]),
                 "g": _edited_source(tmp_path / "g.csv", [("d", "scale", "angle", 2.0)])}
        if edited_role == "clock":
            files["f"].rebuild_time_axis(param * 500)
        result = BatchRunner(files).run(preset, tmp_path / "out", resume_manifest=manifest)
        assert result.status == "done", result.blocked
        (group,) = result.render_groups
        return {item.file_id: item for item in result.items}, group, result.manifest_path

    first, first_group, manifest = run(2.0)
    kept = {Path(path): Path(path).read_bytes()
            for path in (first["f"].data_path, first_group.image_path)}
    same, same_group, _ = run(2.0, manifest)
    assert {item.status for item in same.values()} == {"resumed"}
    assert same_group.image_path == first_group.image_path

    changed, changed_group, _ = run(3.0, manifest)
    assert (changed["f"].status, changed["g"].status) == ("done", "resumed")
    assert changed["f"].data_path != first["f"].data_path
    assert changed_group.image_path != first_group.image_path
    assert all(path.read_bytes() == content for path, content in kept.items())
