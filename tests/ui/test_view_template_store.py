import json
from dataclasses import replace

import pytest
from PyQt5.QtCore import QSettings

from mf4_analyzer.ui.view_template import (
    CHANNELS_ONLY, KeepFlags, TemplateChannel, TemplateLayout, TemplateXAxis, ViewTemplate,
)
from mf4_analyzer.ui.view_template_store import ViewTemplateStore
from mf4_analyzer.ui.view_state import default_time_filter


@pytest.fixture
def settings(tmp_path):
    return QSettings(str(tmp_path / "templates.ini"), QSettings.IniFormat)


def sample():
    return ViewTemplate(
        "a", "动力", (TemplateChannel("扭矩", "Nm", ("Trq",), (-10, 10)),),
        x=TemplateXAxis(), filter=default_time_filter(), layout=TemplateLayout(),
    )


@pytest.mark.parametrize("version", [1, 2])
def test_first_real_save_migrates_read_only_legacy_key(settings, version):
    old = {
        "schema_version": version, "config_id": "original", "name": "试验",
        "channel_names": ["Speed", "Speed", "Torque"],
        "created_at": "created", "updated_at": "updated",
        "channel_unit_hints": {"Speed": "rpm"},
    }
    raw = json.dumps([old, "broken"], ensure_ascii=False)
    settings.setValue(ViewTemplateStore.LEGACY_KEY, raw)
    store = ViewTemplateStore(settings)
    assert not settings.contains(store.SETTINGS_KEY)
    item, = store.list()
    assert (item.id, item.name, item.created_at, item.updated_at) == (
        "original", "试验", "created", "updated",
    )
    assert item.channels == (
        TemplateChannel("Speed", "rpm" if version == 2 else ""), TemplateChannel("Torque"),
    )
    assert item.keep == CHANNELS_ONLY
    store.commit_snapshot([item], item.id)
    assert ViewTemplateStore(settings).get(item.id) == item
    assert settings.value(store.LEGACY_KEY) == raw
    store.commit_snapshot([], item.id)
    assert not store.default_id
    assert settings.value(store.LEGACY_KEY) == raw
    settings.setValue(store.LEGACY_KEY, json.dumps([old]))
    assert not ViewTemplateStore(settings).list()


def test_commit_is_atomic_preserves_timestamp_and_reserves_draft_ids(settings):
    store = ViewTemplateStore(settings, now=iter(("created", "updated")).__next__,
                              id_factory=iter(("a", "b", "b", "c")).__next__)
    first, second = store.commit_snapshot([sample(), replace(sample(), id="b", name="Test")], "b")
    assert store.new_draft_id() == "c"
    raw = settings.value(store.SETTINGS_KEY)
    with pytest.raises(ValueError):
        store.commit_snapshot([replace(first, name=" test "), second], None)
    assert settings.value(store.SETTINGS_KEY) == raw
    assert store.list() == [first, second] and store.default_id == "b"
    changed, same = store.commit_snapshot([replace(first, name=" 改名 "), second], second.id)
    assert (changed.id, changed.name, changed.created_at, changed.updated_at) == (
        "a", "改名", "created", "updated",
    )
    assert same == second
    assert ViewTemplateStore(settings).list() == [changed, same]


@pytest.mark.parametrize("fields", [
    {"name": "  "}, {"channels": ()}, {"channels": (TemplateChannel(""),)},
    {"x": None}, {"filter": None}, {"layout": None},
    {"keep": KeepFlags(y=True), "channels": (TemplateChannel("A"),)},
    {"channels": (TemplateChannel("A", also=("B",)), TemplateChannel("B"))},
    {"layout": TemplateLayout("overlay", (("扭矩",), ("扭矩",)))},
])
def test_invalid_drafts_are_rejected_before_any_write(settings, fields):
    store = ViewTemplateStore(settings)
    with pytest.raises(ValueError):
        store.commit_snapshot([replace(sample(), **fields)], None)
    assert not settings.contains(store.SETTINGS_KEY)


def test_unknown_keys_across_levels_and_opaque_records_survive_edit(settings):
    store = ViewTemplateStore(settings)
    store.commit_snapshot([sample()], None)
    raw = json.loads(settings.value(store.SETTINGS_KEY))
    raw["future"] = "keep"
    first = raw["templates"][0]
    first["unknown"] = {"hello": 42}
    first["channels"][0]["future"] = [1, 2]
    first["filter"]["spec"]["future"] = {"x": 2}
    opaque = [None, {"broken": True}, dict(first, version=5, id="future", name="新版")]
    raw["templates"].extend(opaque)
    settings.setValue(store.SETTINGS_KEY, json.dumps(raw))
    reopened = ViewTemplateStore(settings)
    item, = reopened.list()
    reopened.commit_snapshot([replace(item, name="更新")], None)
    result = json.loads(settings.value(store.SETTINGS_KEY))
    assert result["future"] == "keep"
    assert result["templates"][1:] == opaque
    entry = result["templates"][0]
    assert entry["unknown"] == first["unknown"]
    assert entry["channels"][0]["future"] == [1, 2]
    assert entry["filter"]["spec"]["future"] == {"x": 2}


@pytest.mark.parametrize("raw", ["bad", "null", '{"version": 2, "templates": []}'])
def test_unreadable_envelope_stays_read_only(settings, raw):
    settings.setValue(ViewTemplateStore.SETTINGS_KEY, raw)
    store = ViewTemplateStore(settings)
    assert store.read_only_reason
    with pytest.raises(ValueError):
        store.commit_snapshot([sample()], None)
    assert settings.value(store.SETTINGS_KEY) == raw


@pytest.mark.parametrize("first_save", [True, False])
def test_sync_failure_restores_missing_or_prior_key(settings, monkeypatch, first_save):
    store = ViewTemplateStore(settings)
    if not first_save:
        store.commit_snapshot([sample()], "a")
    before = settings.value(store.SETTINGS_KEY), store.list(), store.default_id
    monkeypatch.setattr(settings, "status", lambda: 1)
    with pytest.raises(OSError):
        store.commit_snapshot([replace(sample(), name="变更")], None)
    assert settings.contains(store.SETTINGS_KEY) == (not first_save)
    assert (settings.value(store.SETTINGS_KEY), store.list(), store.default_id) == before


def test_malformed_filter_draft_raises_user_error_and_keeps_previous_library(settings):
    store = ViewTemplateStore(settings)
    before = store.commit_snapshot([sample()], None)
    with pytest.raises(ValueError):
        store.commit_snapshot([replace(sample(), filter={})], None)
    assert store.list() == before


def _old_record(index):
    return {
        "schema_version": 2, "config_id": str(index), "name": f"历史记录 {index}",
        "channel_names": ["Torque"], "channel_unit_hints": {"Torque": "Nm"},
        "created_at": "created", "updated_at": "updated",
    }


@pytest.mark.parametrize("mixed", [False, True], ids=("old_key", "opaque_in_new_key"))
def test_unbounded_local_migration_edits_and_reopen(settings, mixed):
    long_channel = "Torque" * 31
    unit = "完整工程单位" * 8
    records = [_old_record(i) for i in range(101)]
    records[-1].update(
        name="历史名称" * 22, channel_names=[f"signal{i}" for i in range(2000)] + [long_channel],
        channel_unit_hints={long_channel: unit},
    )
    old = json.dumps(records, ensure_ascii=False)
    settings.setValue(ViewTemplateStore.LEGACY_KEY, old)
    if mixed:
        # A previous build converted just the first hundred and retained the
        # last legacy-shaped record as opaque in the new settings array.
        first = ViewTemplateStore(settings)
        first.commit_snapshot(first.list()[:100], None)
        raw = json.loads(settings.value(first.SETTINGS_KEY))
        raw["templates"] = raw["templates"][:100] + [records[-1]]
        raw["default_id"] = "100"
        settings.setValue(first.SETTINGS_KEY, json.dumps(raw))
    before = settings.value(ViewTemplateStore.SETTINGS_KEY)
    store = ViewTemplateStore(settings)
    assert len(store.list()) == 101
    assert not store.load_warning
    assert settings.value(store.SETTINGS_KEY) == before
    if mixed:
        assert store.default_id == "100"
    item = store.get("100")
    assert item.keep == CHANNELS_ONLY
    assert item.name == records[-1]["name"]
    assert [row.name for row in item.channels] == records[-1]["channel_names"]
    assert item.channels[-1].unit == unit
    assert (item.created_at, item.updated_at) == ("created", "updated")
    edited = replace(item, name=item.name + " 修改")
    saved = store.commit_snapshot([*store.list()[:-1], edited, sample()], item.id)
    reopened = ViewTemplateStore(settings)
    assert len(saved) == 102
    assert reopened.list() == saved
    assert reopened.default_id == item.id
    assert reopened.get(item.id).channels == item.channels
    assert reopened.get(item.id).name == edited.name
    assert settings.value(store.LEGACY_KEY) == old


def test_local_long_units_and_names_preserved_across_edits(settings):
    name = "S" * 181
    unit = "传感器校准后单位" * 5
    template = replace(
        sample(), channels=(TemplateChannel(name, unit, ("A" * 181,)), TemplateChannel("B")),
        x=TemplateXAxis("channel", "Speed", ("RPM",), unit),
        layout=TemplateLayout("overlay", ((name, "B"),)),
    )
    store = ViewTemplateStore(settings)
    saved = store.commit_snapshot([template], "a")
    assert ViewTemplateStore(settings).list() == saved
    assert saved[0].x.unit == unit
    assert saved[0].channels == template.channels
    assert saved[0].layout == template.layout


def test_mixed_invalid_entries_remain_opaque_and_warn_on_each_load(settings):
    bad = [
        dict(_old_record(2), channel_names=[]), dict(_old_record(3), schema_version=4),
        dict(_old_record(4), config_id="1"), dict(_old_record(5), version=99, keep={}),
    ]
    settings.setValue(ViewTemplateStore.SETTINGS_KEY, json.dumps({
        "version": 1, "templates": [_old_record(1), *bad],
    }))
    store = ViewTemplateStore(settings)
    assert [t.id for t in store.list()] == ["1"]
    assert not store.read_only_reason
    assert all(word in store.load_warning for word in ("4", "损坏", "版本", "重复"))
    store.commit_snapshot([*store.list(), sample()], None)
    assert json.loads(settings.value(store.SETTINGS_KEY))["templates"][2:] == bad
    assert ViewTemplateStore(settings).load_warning == store.load_warning


def test_legacy_warning_reason_survives_first_save_and_accepts_string_versions(settings):
    bad = {"broken": True}
    old = dict(_old_record(1), schema_version="2", extension={"note": "保留"})
    settings.setValue(ViewTemplateStore.LEGACY_KEY, json.dumps([bad, old]))
    store = ViewTemplateStore(settings)
    assert "格式损坏" in store.load_warning and "版本" not in store.load_warning
    item, = store.list()
    assert item.channels[0].unit == "Nm"
    store.commit_snapshot([replace(item, name="修改后")], None)
    reopened = ViewTemplateStore(settings)
    assert reopened.load_warning == store.load_warning
    assert reopened.list()[0].extra[()]["extension"] == old["extension"]
    assert json.loads(settings.value(store.SETTINGS_KEY))["templates"][1] == bad
