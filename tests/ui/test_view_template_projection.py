import json
import random
import timeit
from dataclasses import replace

import pytest

from mf4_analyzer.ui.time_xaxis import (
    CHANNEL_MODE, EXACT_SOURCE, PER_SOURCE_NAME, CustomXAxisSpec,
)
from mf4_analyzer.ui.view_state import (
    ViewState, appearance_channel_key, appearance_group_key, default_time_filter,
)
from mf4_analyzer.ui.view_template import (
    CHANNELS_ONLY, KeepFlags, MissingChannel, TemplateChannel, TemplateLayout,
    TemplateStatus, TemplateXAxis, ViewTemplate, add_alias, alias_candidates,
    apply_projection, apply_replacement, can_capture_x, capture_template, compare, physical_groups,
    project_template, selected_projection, summary, update_from_view, view_projection, x_source_changed,
)


class Source:
    def __init__(self, *names, units=None, path=None, suffix=""):
        self.names = list(names)
        self.channel_units = units or {}
        self.filepath = path
        self.label_suffix = suffix

    def get_signal_channels(self):
        return list(self.names)

    def get_prefixed_channel(self, name):
        return f"[测试] {name}"


def key(fid, name):
    return json.dumps([fid, name], ensure_ascii=False, separators=(",", ":"))


def sample():
    return ViewTemplate(
        "template", "试验", (
            TemplateChannel("Torque", "Nm", ("Trq", "T"), (-10.0, 2.0)),
            TemplateChannel("Angle", "deg", (), (0.0, 5.0)),
        ),
        KeepFlags(y=True), TemplateXAxis(CHANNEL_MODE, "Speed", ("RPM",), "rpm"),
        dict(default_time_filter(), enabled=True), TemplateLayout("overlay", (("Torque", "Angle"),)),
    )


def test_physical_match_is_case_sensitive_and_ignores_reference_files():
    files = {
        "a": Source("Trq", "Torque", "Speed", path="a.h5", suffix=" #1"),
        "b": Source("Angle", "T", path="a.h5", suffix=" #2"),
        "c": Source("Torque", "Speed", path="a.h5", suffix=" #3"),
        "d": Source("Trq", "RPM", "T"),
        "ref": Source("torque", "angle", "Speed"),
        "other": Source("Torque"),
    }
    selected = ["a", "b", "c", "d", "ref", "a", "deleted"]
    assert physical_groups(selected, files) == {"a.h5": ("a", "b", "c"), "d": ("d",), "ref": ("ref",)}
    projection = project_template(sample(), selected, files)
    assert projection.matched == (("a", "Torque"), ("b", "Angle"), ("c", "Torque"), ("d", "Trq"))
    assert projection.x.channel == "RPM"  # one complete physical file beats two partial sources
    assert projection.missing == (MissingChannel("d", "Angle", "deg"),
                                  MissingChannel("a.h5", "Speed", "rpm", True))
    no_match = project_template(sample(), ["ref"], files)
    assert not no_match.matched
    assert [item.name for item in no_match.missing] == ["Torque", "Angle"]


def test_x_coverage_tie_prefers_primary_and_ignores_files_without_y():
    files = {"b": Source("Torque", "RPM"), "a": Source("Trq", "Speed"), "ref": Source("RPM")}
    projection = project_template(sample(), list(files), files)
    assert projection.x.channel == "Speed"
    assert [m.group for m in projection.missing if m.is_x] == ["b"]


def test_x_missing_on_y_source_cannot_borrow_sibling_preserves_current_x():
    files = {"a": Source("Torque", path="g", suffix="1"),
             "b": Source("Speed", path="g", suffix="2")}
    projection = project_template(sample(), list(files), files)
    assert projection.x is None
    assert MissingChannel("g", "Speed", "rpm", True) in projection.missing
    before = ViewState("name", "#fff", list(files), xlim=(1, 2))
    result = apply_projection(before, projection)
    assert not x_source_changed(before, result)
    assert result.xlim == before.xlim


def test_alias_candidate_order_no_guess_and_no_collision():
    template = sample()
    files = {"a": Source("T", "Speed", "v", "angle", "missing",
                         units={"v": "V", "angle": "deg", "missing": "m"})}
    missing, = project_template(template, ["a"], files).missing
    candidates = alias_candidates(template, missing, files, ["a"])
    assert candidates[0] == ("angle", "deg")
    assert ("v", "V") in candidates
    assert "T" not in dict(candidates)
    with pytest.raises(ValueError):
        add_alias(template, missing, "Trq")
    updated = add_alias(template, missing, "angle")
    assert not project_template(updated, ["a"], files).missing
    assert template.channels[1].also == ()


def test_channel_only_keeps_unmanaged_fields_and_prunes_retired_selection():
    files = {"a": Source("Torque")}
    template = replace(sample(), keep=CHANNELS_ONLY)
    before = ViewState("A", "color", ["a"], [("a", "Torque"), ("a", "gone")])
    before.hidden_channels = list(before.checked)
    before.colors = {("a", "Torque"): "red", ("a", "gone"): "blue"}
    before.overlay_primary = ("a", "gone")
    before.xlim = (12, 13)
    before.axis_opts = {"range_filter": {"enabled": True}, "tick_density": {"x": 10}}
    projection = project_template(template, ["a"], files)
    result = apply_projection(before, projection)
    assert result.checked == result.hidden_channels == [("a", "Torque")]
    assert result.colors == {("a", "Torque"): "red"}
    assert result.overlay_primary is None
    assert result.xlim == before.xlim and result.axis_opts == before.axis_opts
    assert result.time_filter == before.time_filter and result.plot_mode == before.plot_mode
    assert not result.ylims and result.template_link == {"id": "template", "name": "试验"}
    assert not compare(result, projection).differences
    assert "只管通道" in summary(template)
    assert before.checked == [("a", "Torque"), ("a", "gone")]


def test_effective_x_title_filter_and_layout_are_compared_by_semantics():
    files = {"a": Source("Torque", "Angle", "Speed"), "b": Source("T", "Angle", "Speed")}
    before = ViewState("name", "red", list(files), xlim=(10, 20))
    projection = project_template(sample(), list(files), files)
    result = apply_projection(before, projection)
    assert x_source_changed(before, result) and result.xlim is None
    assert result.axis_opts["x_axis"]["resolver"] == PER_SOURCE_NAME
    assert result.plot_mode == "overlay"
    assert len(set(result.axis_opts["channel_axis_groups"].values())) == 1
    assert len(result.ylims) == 8 and set(result.ylims.values()) == {(-10, 5)}
    assert key("b", "[测试] T (LP 100Hz)") in result.ylims
    result.checked.reverse()
    result.hidden_channels = result.checked[:1]
    result.axis_opts["channel_axis_groups"] = {key(*pair): "32" for pair in result.checked}
    result.axis_opts["x_axis"]["label"] = ""
    assert compare(result, projection) == TemplateStatus()
    result.axis_opts["x_axis"]["label"] = "转速"
    assert [d.field for d in compare(result, projection).differences] == ["x"]
    result.axis_opts.pop("channel_axis_groups")
    result.time_filter["show_original"] = False
    result.ylims[key("a", "[测试] Torque")] = (1, 2)
    assert {d.label for d in compare(result, projection).differences} == {
        "排布", "滤波", "横坐标", "纵轴范围",
    }


def test_regrouping_does_not_move_log_scale_to_unrelated_channels():
    files = {"f": Source("a", "b", "c", "d")}
    template = ViewTemplate(
        "id", "name", tuple(TemplateChannel(name) for name in "abcd"),
        KeepFlags(False, False, True, False), layout=TemplateLayout("overlay", (("a", "b"),)),
    )
    first = project_template(template, list(files), files)
    state = apply_projection(ViewState("A", "", list(files)), first)
    old_group = appearance_group_key(first.groups[key("f", "a")])
    state.chart_appearance["axes"][old_group] = {"y_scale": "log"}

    changed = replace(template, layout=TemplateLayout("overlay", (("c", "d"),)))
    second = project_template(changed, list(files), files)
    axes = apply_projection(state, second).chart_appearance["axes"]
    new_group = appearance_group_key(second.groups[key("f", "c")])
    assert axes.get(new_group, {}).get("y_scale", "linear") == "linear"
    for name in ("a", "b"):
        assert axes[appearance_channel_key("f", name)]["y_scale"] == "log"


def test_disabled_filter_frequency_and_singleton_group_not_different():
    files = {"a": Source("Torque")}
    projection = project_template(replace(sample(), filter=default_time_filter()), ["a"], files)
    result = apply_projection(ViewState("A", "", ["a"]), projection)
    result.axis_opts.pop("channel_axis_groups", None)
    result.time_filter["spec"]["cutoff"] = 999
    assert not compare(result, projection).differences


def test_capture_uses_ordinary_channels_applied_x_first_source_and_prefixed_keys():
    files = {"a": Source("Torque", "Speed", units={"Speed": "rpm"}),
             "b": Source("Torque", "Speed", units={"Torque": "Nm"})}
    state = ViewState("A", "", ["a", "b"], [("b", "Torque"), ("a", "Torque")])
    state.axis_opts["x_axis"] = CustomXAxisSpec(
        mode=CHANNEL_MODE, resolver=EXACT_SOURCE, channel="Speed", source_fid="a", label="转速",
    ).to_axis_opts()
    state.ylims = {key("a", "[测试] Torque"): (-1.0, 2.0), key("b", "[测试] Torque"): (2.0, 3.0)}
    assert not can_capture_x(state, files)
    with pytest.raises(ValueError):
        capture_template(state, files, KeepFlags(), name="A", template_id="id")
    template = capture_template(state, files, KeepFlags(x=False, y=True), name="A", template_id="id")
    assert template.channels == (TemplateChannel("Torque", "Nm", (), (-1.0, 2.0)),)
    assert not template.x
    state.attached_file_ids = ["a"]
    state.checked = [("a", "Torque")]
    assert can_capture_x(state, files)
    template = capture_template(state, files, KeepFlags(), name="A", template_id="id")
    assert template.x == TemplateXAxis("channel", "Speed", unit="rpm", label="转速")
    assert template.channels[0].y is None


def test_update_preserves_missing_x_channels_and_axis_membership():
    files = {"a": Source("T", "Extra")}
    state = ViewState("A", "", ["a"], [("a", "T"), ("a", "Extra")])
    updated = update_from_view(sample(), state, files)
    assert updated.x == sample().x
    assert updated.channels == (*sample().channels, TemplateChannel("Extra"))
    assert updated.layout.axis_groups == (("Torque", "Angle"),)
    assert updated.layout.plot_mode == state.plot_mode


def test_available_but_unchecked_in_one_participating_file_is_removed():
    files = {"a": Source("T", "Angle"), "b": Source("T")}
    state = ViewState("A", "", list(files), [("a", "T"), ("b", "T")])
    updated = update_from_view(sample(), state, files)
    assert updated.channels == sample().channels[:1]
    assert not updated.layout.axis_groups


def test_projection_idempotence_randomized():
    rng = random.Random(127)
    for _ in range(200):
        files = {str(i): Source(*rng.sample(["Trq", "T", "Torque", "Angle", "Speed", "RPM"],
                                            rng.randrange(7))) for i in range(3)}
        files["0"].names.append("T")
        keep = KeepFlags(*rng.choices((False, True), k=4))
        template = replace(sample(), keep=keep)
        before = ViewState("A", "", list(files), [("0", "T")], xlim=(10, 20))
        projection = project_template(template, list(files), files)
        result = apply_projection(before, projection)
        assert not compare(result, projection).differences
        assert apply_projection(result, projection).to_dict() == result.to_dict()


def test_projection_cost_on_metadata_only():
    files = {str(i): Source(*(f"c{n}" for n in range(500))) for i in range(4)}
    channels = tuple(TemplateChannel(f"c{i}") for i in range(50))
    template = ViewTemplate("1", "test", channels, KeepFlags(),
                            TemplateXAxis(), default_time_filter(), TemplateLayout())
    state = apply_projection(ViewState("A", "", list(files)), project_template(template, list(files), files))

    def exercise():
        assert compare(state, project_template(template, list(files), files)) == TemplateStatus()

    ms = min(timeit.repeat(exercise, number=10, repeat=3)) * 100
    print(f"4×500 channels, 50-row template: {ms:.3f} ms per projection and comparison")
    assert ms < 50


def test_shared_range_updates_sibling_without_explicit_limit_to_prevent_union_drift():
    original = sample()
    template = replace(original, channels=(original.channels[0], TemplateChannel("Angle")))
    files = {"f": Source("Torque", "Angle", "Speed")}
    projection = project_template(template, ["f"], files)
    before = ViewState("A", "", ["f"], ylims={key("f", "[测试] Angle"): (-1000, 1000)})
    result = apply_projection(before, projection)
    assert set(result.ylims.values()) == {(-10.0, 2.0)}


def test_partial_same_name_checks_ignore_only_unselected_copies():
    files = {fid: Source("Torque", "Angle", "Speed") for fid in ("a", "b")}
    projection = project_template(sample(), list(files), files)
    state = apply_projection(ViewState("A", "", list(files)), projection)
    state.checked = [("a", "Torque"), ("a", "Angle")]
    state.ylims[key("b", "[测试] Torque")] = (-100., 100.)
    state.axis_opts["x_axis"] = CustomXAxisSpec(
        mode=CHANNEL_MODE, resolver=EXACT_SOURCE, channel="Speed", source_fid="a",
    ).to_axis_opts()
    assert compare(state, projection) == TemplateStatus()
    state.checked.append(("b", "Torque"))
    assert [d.field for d in compare(state, projection).differences] == ["x", "y"]
    state.axis_opts.pop("channel_axis_groups")
    assert [d.field for d in compare(state, projection).differences] == ["x", "layout", "y"]


def test_partial_same_name_checks_preserve_missing_and_unchecked_channels():
    files = {"a": Source("Torque", "Angle", "Speed"), "b": Source("Torque", "Speed")}
    projection = project_template(sample(), list(files), files)
    state = apply_projection(ViewState("A", "", list(files)), projection)
    state.checked = [("a", "Torque"), ("a", "Angle")]
    status = compare(state, projection)
    assert status == TemplateStatus((MissingChannel("b", "Angle", "deg"),))
    state.checked.pop()
    channels, layout = compare(state, projection).differences
    assert channels.removed == ("Angle",) and not channels.added
    assert layout.summary == "Angle 未加入共轴组"


def _scoped(files, checked):
    state = ViewState("A", "", list(files), list(checked))
    projection = view_projection(sample(), state, files)
    state = apply_projection(state, selected_projection(state, projection))
    state.checked = list(checked)
    return state, view_projection(sample(), state, files)


def test_unused_attached_file_does_not_affect_status():
    files = {"a": Source("Torque", "Angle", "Speed"), "partial": Source("Torque"),
             "renamed": Source("Trq", "Angle", "RPM")}
    checked = [("a", "Torque"), ("a", "Angle")]
    state, projection = _scoped(files, checked)
    assert compare(state, projection) == TemplateStatus()
    assert projection.x.channel == "Speed"
    # Once the file contributes a curve, its own missing channels count.
    state.checked.append(("partial", "Torque"))
    status = compare(state, view_projection(sample(), state, files))
    assert {(m.group, m.name) for m in status.missing} == {("partial", "Angle"), ("partial", "Speed")}


def test_alias_copy_in_a_used_file_is_not_a_difference():
    files = {"a": Source("Torque", "Angle", "Speed"), "b": Source("Trq", "Angle", "Speed")}
    state, projection = _scoped(files, [("a", "Torque"), ("b", "Angle")])
    assert compare(state, projection) == TemplateStatus()


def test_only_source_of_an_unchecked_channel_stays_relevant():
    """Complementary recordings: unchecking a curve is an edit, not a missing channel."""
    files = {"a": Source("Torque", "Speed"), "b": Source("Angle", "Speed")}
    state, projection = _scoped(files, [("a", "Torque")])
    status = compare(state, projection)
    assert [d.removed for d in status.differences if d.field == "channels"] == [("Angle",)]
    restored = apply_projection(state, selected_projection(state, projection))
    assert restored.checked == [("a", "Torque"), ("b", "Angle")]


def test_nothing_checked_keeps_every_matching_file():
    files = {fid: Source("Torque", "Angle", "Speed") for fid in ("a", "b")}
    state = ViewState("A", "", list(files), [])
    projection = view_projection(sample(), state, files)
    assert projection == project_template(sample(), list(files), files)
    assert selected_projection(state, projection) == projection


def test_restore_only_undoes_reported_differences_randomized():
    rng = random.Random(1226)
    names = ("Torque", "Trq", "Angle", "Speed", "RPM", "Extra")
    for _ in range(300):
        files = {fid: Source(*(n for n in names if rng.random() < .6)) for fid in "abc"}
        pairs = [(fid, n) for fid, fd in files.items() for n in fd.names]
        state = ViewState("A", "", list(files), [p for p in pairs if rng.random() < .4])
        projection = view_projection(sample(), state, files)
        if not projection.matched:
            continue
        status = compare(state, projection)
        restored = apply_projection(state, selected_projection(state, projection))
        if not any(d.field == "channels" for d in status.differences):
            assert set(restored.checked) == set(state.checked)
        assert not compare(restored, view_projection(sample(), restored, files)).differences
        for m in status.missing:
            # X has one shared name, so a file may hold another accepted one.
            assert m.is_x or m.name not in files[m.group].names


def test_user_facing_diff_disambiguates_files_without_exposing_fids():
    source = Source("Torque", "Angle", "Speed", "Extra")
    source.filename = "drive.mf4"
    reference = Source("Torque", "Speed", "Extra")
    reference.filename = "reference.mf4"
    files = {"internal": source, "second": reference}
    state = ViewState("A", "", list(files), [("second", "Torque"), ("internal", "Extra"), ("second", "Extra")])
    status = compare(state, project_template(sample(), list(files), files))
    channels = next(row for row in status.differences if row.label == "通道")
    assert channels.removed == ("Angle",)
    assert channels.added == ("Extra（drive.mf4）", "Extra（reference.mf4）")
    assert channels.summary == "少了 Angle，多了 drive.mf4 / Extra、reference.mf4 / Extra"


def test_first_enable_only_captures_requested_field_retaining_draft_membership():
    from mf4_analyzer.ui.view_template import enable_field

    rows = (TemplateChannel("Torque", "Nm", ("T",)), TemplateChannel("Angle"),
            TemplateChannel("Missing"), TemplateChannel("Unchecked"))
    source = Source("T", "Angle", "Other", "Unchecked", "RPM")
    files = {"a": source}
    state = ViewState("A", "", ["a"], [("a", ch) for ch in ("T", "Angle", "Other")])
    state.axis_opts["channel_axis_groups"] = {key(*k): "1" for k in state.checked}
    state.axis_opts["x_axis"] = CustomXAxisSpec(
        mode=CHANNEL_MODE, resolver=PER_SOURCE_NAME, channel="RPM",
    ).to_axis_opts()
    state.time_filter["enabled"] = True
    state.ylims = {key("a", "[测试] T"): (-1, 2), key("a", "[测试] Other"): (1, 10)}
    initial = ViewTemplate("id", "旧配置", rows, CHANNELS_ONLY)
    before = state.to_dict()
    x = enable_field(initial, "x", state, files)
    assert x == replace(initial, keep=replace(initial.keep, x=True), x=TemplateXAxis("channel", "RPM"))
    f = enable_field(x, "filter", state, files)
    assert f == replace(x, keep=replace(x.keep, filter=True), filter=state.time_filter)
    layout = enable_field(f, "layout", state, files)
    assert layout.channels == initial.channels
    assert set(layout.layout.axis_groups[0]) == {"Torque", "Angle"}
    y = enable_field(layout, "y", state, files)
    assert y == replace(layout, keep=KeepFlags(y=True), channels=(replace(rows[0], y=(-1, 2)), *rows[1:]))
    assert state.to_dict() == before
    state.ylims.clear()
    assert enable_field(replace(y, keep=KeepFlags()), "y", state, files) == y
    with pytest.raises(ValueError, match="纵轴"):
        enable_field(initial, "y", state, files)


@pytest.mark.parametrize("kind", ["low", "high", "band", "bandstop"])
def test_filter_only_reports_active_parameters(kind):
    files = {"a": Source("Torque", "Angle", "Speed")}
    template = sample()
    template.filter["spec"]["kind"] = kind
    projection = project_template(template, ["a"], files)
    state = apply_projection(ViewState("A", "", ["a"]), projection)
    active = {"cutoff": "截止频率"} if kind in ("low", "high") else {
        "cutoff_lo": "下限", "cutoff_hi": "上限",
    }
    for name in ("cutoff", "cutoff_lo", "cutoff_hi"):
        state.time_filter["spec"][name] += 10
        diffs = compare(state, projection).differences
        if name in active:
            assert len(diffs) == 1 and active[name] in diffs[0].summary
        else:
            assert not diffs
        state.time_filter["spec"][name] -= 10
    state.time_filter["spec"]["order"] = 2
    state.time_filter["show_filtered"] = False
    state.time_filter["show_original"] = False
    diff, = compare(state, projection).differences
    assert all(word in diff.summary for word in ("阶数", "原始", "滤波后"))


@pytest.mark.parametrize(("setting", "value", "change"), [
    ("order", 2, ("阶数", "4", "2")),
    ("show_original", False, ("原始曲线", "显示", "隐藏")),
    ("show_filtered", False, ("滤波后曲线", "显示", "隐藏")),
    ("kind", "high", ("类型", "低通", "高通")),
    ("enabled", False, ("滤波", "启用", "关闭")),
    ("cutoff", 25., ("截止频率", "100 Hz", "25 Hz")),
])
def test_filter_diff_lists_only_changed_fields(setting, value, change):
    files = {"a": Source("Torque", "Angle", "Speed")}
    projection = project_template(sample(), ["a"], files)
    state = apply_projection(ViewState("A", "", ["a"]), projection)
    target = state.time_filter
    if setting in target["spec"]:
        target = target["spec"]
    target[setting] = value
    diff, = compare(state, projection).differences
    assert diff.field == "filter" and diff.changes == (change,)


def test_filter_switch_to_band_only_lists_new_active_frequencies():
    files = {"a": Source("Torque", "Angle", "Speed")}
    projection = project_template(sample(), ["a"], files)
    state = apply_projection(ViewState("A", "", ["a"]), projection)
    state.time_filter["spec"]["kind"] = "band"
    diff, = compare(state, projection).differences
    assert diff.changes == (("类型", "低通", "带通"), ("下限", "", "100 Hz"), ("上限", "", "2000 Hz"))
    assert diff.summary == "类型 低通 → 带通，下限 100 Hz，上限 2000 Hz"


def test_diff_only_describes_changed_keys_and_shared_axes():
    files = {"a": Source("Torque", "Angle", "Speed", "Other")}
    files["a"].filename = "run.mf4"
    projection = project_template(sample(), ["a"], files)
    state = apply_projection(ViewState("A", "", ["a"]), projection)
    state.checked = [("a", "Torque"), ("a", "Other")]
    state.axis_opts["channel_axis_groups"] = {key(*pair): "g" for pair in state.checked}
    channels, layout = compare(state, projection).differences
    assert channels.field == "channels" and layout.field == "layout"
    assert channels.removed == ("Angle",) and channels.added == ("Other",)
    assert "少了 Angle" in channels.summary and "多了 Other" in channels.summary
    assert "Torque" not in channels.summary and "run.mf4" not in channels.summary
    assert all(name in layout.summary for name in ("共轴", "Torque", "Angle", "Other"))


def test_fixed_x_equivalence_depends_on_actual_logical_sources():
    files = {"a": Source("Torque", "Speed", path="g", suffix="1"),
             "b": Source("Angle", "Speed", path="g", suffix="2")}
    for fids, equal in [(["a"], True), (["a", "b"], False)]:
        projection = project_template(sample(), fids, files)
        state = apply_projection(ViewState("A", "", fids), projection)
        state.axis_opts["x_axis"] = CustomXAxisSpec(
            mode=CHANNEL_MODE, resolver=EXACT_SOURCE, channel="Speed", source_fid="a",
        ).to_axis_opts()
        assert (not compare(state, projection).differences) == equal
        assert x_source_changed(state, apply_projection(state, projection)) != equal


def test_explicit_time_column_available_for_x_only_including_alias_picker():
    from mf4_analyzer.io.file_data import FileData
    import pandas as pd

    df = pd.DataFrame({"t_ms": [0., 1., 2.], "Torque": [4., 5., 6.]})
    fd = FileData("demo.csv", df, list(df.columns), {}, source_metadata={"time_column": "t_ms"})
    files = {"f": fd}
    template = replace(sample(), x=TemplateXAxis("channel", "t_ms"),
                       channels=(TemplateChannel("Torque"), TemplateChannel("t_ms")))
    projection = project_template(template, ["f"], files)
    assert projection.x.channel == "t_ms"
    assert projection.matched == (("f", "Torque"),)
    missing, = projection.missing
    assert not missing.is_x
    assert "t_ms" not in dict(alias_candidates(template, missing, files, ["f"]))
    alias = MissingChannel("f", "Speed", is_x=True)
    assert "t_ms" in dict(alias_candidates(sample(), alias, files, ["f"]))


def test_omitted_curve_is_named_as_missing_group_member():
    files = {"a": Source("Torque", "Angle", "Speed")}
    projection = project_template(sample(), ["a"], files)
    state = apply_projection(ViewState("A", "", ["a"]), projection)
    state.checked = [("a", "Torque")]
    _, layout = compare(state, projection).differences
    assert layout.summary == "Angle 未加入共轴组"


def test_filter_delta_keeps_distinguishing_digits():
    files = {"a": Source("Torque", "Angle", "Speed")}
    template = sample()
    template.filter["spec"]["cutoff"] = 123456.7
    projection = project_template(template, ["a"], files)
    state = apply_projection(ViewState("A", "", ["a"]), projection)
    state.time_filter["spec"]["cutoff"] = 123456.8
    diff, = compare(state, projection).differences
    assert "123456.7 Hz → 123456.8 Hz" in diff.summary
    assert diff.expected != diff.actual


def test_replacement_respects_split_and_does_not_reapply_unrelated_settings():
    files = {"f": Source("Speed", "Torque", "Angle", "T2")}
    template = replace(
        sample(), channels=(*sample().channels, TemplateChannel("Extra", also=("T2",))),
        layout=TemplateLayout("overlay", (("Torque", "Angle", "Extra"),)),
    )
    projection = project_template(template, ["f"], files)
    state = ViewState("A", "", ["f"], [("f", "Torque"), ("f", "Angle")])
    state.ylims = {key("f", "[测试] Torque"): (-3., 1.)}
    before = state.to_dict()
    result = apply_replacement(state, projection, [("f", "T2")])
    assert result.checked == [*state.checked, ("f", "T2")]
    assert result.plot_mode == "subplot" and result.axis_opts == state.axis_opts
    assert result.time_filter == state.time_filter and result.ylims == state.ylims
    assert state.to_dict() == before


def test_replacement_without_bounds_keeps_zoom_on_existing_shared_axis():
    files = {"f": Source("Torque", "A")}
    template = replace(sample(), channels=(sample().channels[0], TemplateChannel("Angle", also=("A",))))
    projection = project_template(template, ["f"], files)
    state = ViewState("A", "", ["f"], [("f", "Torque")])
    state.ylims = {key("f", "[测试] Torque"): (-3., 1.)}
    result = apply_replacement(state, projection, [("f", "A")])
    assert result.ylims[key("f", "[测试] Torque")] == (-3., 1.)

def test_range_diff_names_curve_and_uses_four_significant_digits():
    files = {"a": Source("Torque", "Angle", "Speed")}
    projection = project_template(sample(), ["a"], files)
    state = apply_projection(ViewState("A", "", ["a"]), projection)
    state.ylims[key("a", "[测试] Torque")] = (-1.234567, 2.345678)
    diff, = compare(state, projection).differences
    assert diff.label == "纵轴范围" and "Torque" in diff.summary
    assert "-1.235 ~ 2.346" in diff.summary


@pytest.mark.parametrize("count", (3, 4))
def test_range_diff_lists_distinct_axes_once_despite_filter_companions(count):
    names = ("Torque", "Angle", "Force", "Current")[:count]
    files = {"a": Source(*names, "Speed")}
    template = replace(
        sample(), channels=tuple(TemplateChannel(n, y=(-10., 5.)) for n in names),
        layout=TemplateLayout("overlay"),
    )
    projection = project_template(template, ["a"], files)
    state = apply_projection(ViewState("A", "", ["a"]), projection)
    assert len(state.ylims) == 2 * count
    state.ylims = dict.fromkeys(state.ylims, (-3., 7.))
    diff, = compare(state, projection).differences
    assert diff.field == "y"
    assert diff.changes == tuple((name, "-10 ~ 5", "-3 ~ 7") for name in names)
    assert all(name in diff.summary for name in names[:3])
    if count > 3:
        assert "Current" not in diff.summary and "等 4 个" in diff.summary


def test_range_diff_groups_channels_on_same_axis():
    files = {"a": Source("Torque", "Angle", "Speed")}
    projection = project_template(sample(), ["a"], files)
    state = apply_projection(ViewState("A", "", ["a"]), projection)
    state.ylims = dict.fromkeys(state.ylims, (-3., 7.))
    diff, = compare(state, projection).differences
    assert diff.changes == (("Torque、Angle", "-10 ~ 5", "-3 ~ 7"),)
