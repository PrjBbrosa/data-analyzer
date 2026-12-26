import json
from dataclasses import replace

import pytest

from mf4_analyzer.ui.view_state import default_time_filter
from mf4_analyzer.ui.view_template import (
    CHANNELS_ONLY, KeepFlags, TemplateChannel, TemplateLayout, TemplateXAxis, ViewTemplate,
)
from mf4_analyzer.ui.view_template_transfer import (
    MAX_TRANSFER_BYTES, TRANSFER_FORMAT, merge_import, parse_transfer, serialize_transfer,
)


def sample():
    return ViewTemplate(
        "original", "转向基础", (TemplateChannel("Torque", "Nm", ("Trq",), (-10, 10)),),
        KeepFlags(y=True), TemplateXAxis("channel", "Speed", ("RPM",), "rpm"),
        default_time_filter(), TemplateLayout("overlay"),
    )


def test_roundtrip_only_portable_fields():
    template = replace(sample(), extra={(): {"path": "/tmp/file.mf4", "fid": "f"}})
    blob = serialize_transfer([template], exported_at="now")
    for word in (b"fid", b"file.mf4", b"path", b"default_id"):
        assert word not in blob
    assert json.loads(blob)["format"] == TRANSFER_FORMAT
    assert parse_transfer(blob).templates == (sample(),)


def test_legacy_file_converts_to_channels_only():
    data = {"version": 1, "format": "tracelab.channel-configs", "configs": [{
        "name": "旧", "channels": [{"name": "Torque", "unit": "Nm"}, {"name": "Speed"}],
    }]}
    item, = parse_transfer(json.dumps(data)).templates
    assert item.keep == CHANNELS_ONLY
    assert item.channels == (TemplateChannel("Torque", "Nm"), TemplateChannel("Speed"))


@pytest.mark.parametrize("mode,names,ids", [
    ("keep", ["动力", "动力（导入）"], ["local", "original"]),
    ("replace", ["动力"], ["local"]),
    ("skip", ["动力"], ["local"]),
])
def test_conflict_modes_preserve_local_ids(mode, names, ids):
    current = replace(sample(), name="动力", id="local", layout=TemplateLayout())
    incoming = parse_transfer(serialize_transfer([replace(sample(), name="动力")])).templates
    result = merge_import([current], incoming, conflict_mode=mode, id_factory=lambda: "new")
    assert [t.name for t in result.drafts] == names
    assert [t.id for t in result.drafts] == ids
    assert result.drafts[0].layout.plot_mode == ("overlay" if mode == "replace" else "subplot")


def test_same_id_different_names_gets_fresh_import_id():
    result = merge_import([sample()], [replace(sample(), name="副本")],
                          conflict_mode="keep", id_factory=lambda: "new")
    assert [t.id for t in result.drafts] == ["original", "new"]


@pytest.mark.parametrize("bad", [
    b"not json", b"\xff", b"x" * (MAX_TRANSFER_BYTES + 1),
    '{"format":"wrong","version":1}', '{"format":"tracelab.view-templates","version":2}',
    '{"format":"tracelab.view-templates","version":1,"templates":[]}',
])
def test_invalid_envelope_rejected(bad):
    with pytest.raises(ValueError):
        parse_transfer(bad)


@pytest.mark.parametrize("key,value", [
    ("version", 2), ("channels", [{"name": "A"}] * 2001),
    ("channels", [{"name": "A"}, {"name": "A"}]),
    ("channels", [{"name": "A", "y": [0, float("nan")]}]),
    ("channels", [{"name": "A", "y": [0, float("inf")]}]),
    ("keep", {"x": 0, "filter": True, "layout": True, "y": True}),
    ("filter", dict(default_time_filter(), spec={"kind": "low", "order": 4, "cutoff": -1})),
])
def test_malformed_entry_rejected(key, value):
    raw = json.loads(serialize_transfer([sample()]))
    raw["templates"][0][key] = value
    with pytest.raises(ValueError):
        parse_transfer(json.dumps(raw))


def test_duplicate_template_name_and_count_limit():
    raw = json.loads(serialize_transfer([sample()]))
    raw["templates"].append(dict(raw["templates"][0], id="new"))
    with pytest.raises(ValueError):
        parse_transfer(json.dumps(raw))
    raw["templates"] = [dict(raw["templates"][0], id=str(i), name=str(i)) for i in range(101)]
    with pytest.raises(ValueError):
        parse_transfer(json.dumps(raw))


def test_import_into_large_local_library_and_export_count_limit():
    drafts = [replace(sample(), id=str(i), name=f"本机 {i}") for i in range(101)]
    incoming = parse_transfer(serialize_transfer([sample()])).templates
    result = merge_import(drafts, incoming, conflict_mode="keep", id_factory=lambda: "new")
    assert result.drafts == (*drafts, sample())
    with pytest.raises(ValueError, match="100"):
        serialize_transfer(drafts)


@pytest.mark.parametrize("changes,details", [
    ({"channels": (TemplateChannel("Torque", "U" * 33, y=(-1, 1)),)}, ("单位", "Torque", "32")),
    ({"x": TemplateXAxis("channel", "Speed", unit="U" * 33)}, ("横坐标", "单位", "Speed", "32")),
    ({"name": "长" * 81}, ("模板名称", "80")),
    ({"channels": (TemplateChannel("Torque" * 31, y=(-1, 1)),)}, ("通道名", "Torque", "180")),
    ({"channels": (TemplateChannel("Torque", also=("A" * 181,), y=(-1, 1)),)},
     ("Torque", "180")),
    ({"channels": tuple(TemplateChannel(str(i), y=(-1, 1)) for i in range(2001))},
     ("通道", "2000")),
])
def test_transfer_limits_explain_both_import_and_export(changes, details):
    from mf4_analyzer.ui.view_template_store import template_dict

    item = replace(sample(), **changes)
    blob = json.dumps({"format": TRANSFER_FORMAT, "version": 1, "templates": [template_dict(item)]})
    for function, arg in ((serialize_transfer, [item]), (parse_transfer, blob)):
        with pytest.raises(ValueError) as error:
            function(arg)
        assert all(word in str(error.value) for word in details), str(error.value)


def test_legacy_transfer_long_unit_still_rejected_with_channel_name():
    data = {"version": 1, "format": "tracelab.channel-configs", "configs": [{
        "name": "旧", "channels": [{"name": "Torque", "unit": "Nm" * 17}],
    }]}
    with pytest.raises(ValueError, match="Torque.*单位.*32"):
        parse_transfer(json.dumps(data))


def test_transfer_accepts_limits_and_keeps_whole_name_when_merging():
    name = "T" * 80
    channels = (TemplateChannel("长" * 180, "U" * 32, y=(-1, 1)),) + tuple(
        TemplateChannel(str(i)) for i in range(1999)
    )
    large = replace(sample(), name=name, channels=channels)
    items = [large, *(replace(sample(), name=str(i), id=str(i)) for i in range(99))]
    assert parse_transfer(serialize_transfer(items)).templates == tuple(items)
    duplicate = merge_import([large], [large], conflict_mode="keep", id_factory=lambda: "new")
    assert duplicate.drafts[-1].name == name + "（导入）"


def test_export_size_limit_counts_utf8_bytes():
    channels = tuple(TemplateChannel(f"{i:04}" + "长" * 176, "U" * 32) for i in range(2000))
    large = replace(sample(), channels=channels, keep=CHANNELS_ONLY)
    with pytest.raises(ValueError, match="2 MiB"):
        serialize_transfer([large, replace(large, name="第二份", id="second")])
