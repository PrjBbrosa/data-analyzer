"""Pure edits of a template draft, and the automatic Y range they introduce."""
from dataclasses import replace
import json
import random

import pytest

from mf4_analyzer.ui import view_template_edit as edit
from mf4_analyzer.ui.view_state import ViewState, _encode_channel_key as key, default_time_filter
from mf4_analyzer.ui.view_template import (
    CHANNELS_ONLY, KeepFlags, MissingChannel, TemplateChannel, TemplateLayout, TemplateXAxis, ViewTemplate,
    add_alias, apply_projection, apply_replacement, compare, project_template, update_from_view,
)
from mf4_analyzer.ui.view_template_preview import PreviewCurve, TemplatePreview, decode, encode
from mf4_analyzer.ui.view_template_store import parse_template, template_dict
from mf4_analyzer.ui.view_template_transfer import parse_transfer, serialize_transfer


class Source:
    def __init__(self, *names, units=None):
        self.names, self.channel_units = list(names), units or {}

    def get_signal_channels(self):
        return list(self.names)

    def get_prefixed_channel(self, name):
        return f"[f] {name}"


def ylim(name, fid="f"):
    return key((fid, f"[f] {name}"))


def template(*rows, groups=(), keep=KeepFlags(x=False, filter=False, layout=True, y=True)):
    return ViewTemplate("id", "T", rows, keep, layout=TemplateLayout("overlay", groups))


def view(*names, **ylims):
    return ViewState("V", "", ["f"], [("f", n) for n in names],
                     ylims={ylim(n): value for n, value in ylims.items()})


def rows(t):
    return {row.name: (row.y, row.y_auto) for row in t.channels}


FIXED = TemplateChannel("A", y=(0., 5.))
AUTO = TemplateChannel("B", y_auto=True)
BLANK = TemplateChannel("C")


def test_apply_moves_fixed_and_automatic_but_not_unrecorded_axes():
    t = template(FIXED, AUTO, BLANK)
    files = {"f": Source("A", "B", "C")}
    before = view("A", "B", "C", A=(-1., 1.), B=(-1., 1.), C=(-1., 1.))
    projection = project_template(t, ["f"], files)
    after = apply_projection(before, projection)
    assert after.ylims == {ylim("A"): (0., 5.), ylim("C"): (-1., 1.)}
    status = compare(after, project_template(t, ["f"], files))
    assert not status.differences and not status.missing
    # The canvas fills in the fitted range. It must not become a difference.
    after.ylims[ylim("B")] = (17., 23.)
    assert not compare(after, projection).differences
    restored = apply_projection(after, projection, refit=False)
    assert restored.ylims[ylim("B")] == (17., 23.)


def test_automatic_axis_drops_the_filtered_companion_too():
    t = replace(template(AUTO), keep=KeepFlags(x=False, filter=False, layout=False, y=True))
    before = view("B", B=(-1., 1.))
    before.time_filter = dict(default_time_filter(), enabled=True)
    before.ylims[key(("f", "[f] B (LP 100Hz)"))] = (-1., 1.)
    assert apply_projection(before, project_template(t, ["f"], {"f": Source("B")})).ylims == {}


@pytest.mark.parametrize("members, expected", [
    (("A", "B"), {"A": (0., 5.), "B": (0., 5.), "C": (-1., 1.)}),
    (("B", "C"), {"A": (0., 5.)}),
])
def test_shared_axis_prefers_fixed_then_automatic(members, expected):
    t = template(FIXED, AUTO, BLANK, groups=(members,))
    before = view("A", "B", "C", A=(-1., 1.), B=(-1., 1.), C=(-1., 1.))
    projection = project_template(t, ["f"], {"f": Source("A", "B", "C")})
    after = apply_projection(before, projection)
    assert after.ylims == {ylim(n): v for n, v in expected.items()}
    assert not compare(after, projection).differences


def test_random_ranges_never_differ_right_after_apply():
    rng = random.Random(1227)
    names = [f"S{i}" for i in range(7)]
    for _ in range(300):
        channels = tuple(
            TemplateChannel(n, y=(lo, lo + rng.random() + .1)) if kind == 0 else TemplateChannel(n, y_auto=kind == 1)
            for n in rng.sample(names, rng.randint(1, 6)) for lo, kind in [(rng.uniform(-9, 9), rng.randrange(3))]
        )
        members = [c.name for c in channels]
        rng.shuffle(members)
        cut = rng.randint(0, len(members))
        groups = tuple(g for g in (tuple(members[:cut]), tuple(members[cut:])) if len(g) > 1)
        keep = KeepFlags(x=False, filter=False, layout=rng.random() < .7, y=any(c.y or c.y_auto for c in channels))
        t = template(*channels, groups=groups, keep=keep)
        files = {"f": Source(*rng.sample(names, rng.randint(1, 7)))}
        checked = [n for n in files["f"].names if rng.random() < .6]
        before = view(*checked, **{n: (-1., rng.random()) for n in checked})
        projection = project_template(t, ["f"], files)
        if projection.matched:
            assert not compare(apply_projection(before, projection), projection).differences


def test_update_keeps_automatic_unless_it_joined_a_fixed_axis():
    t = template(FIXED, AUTO)
    files = {"f": Source("A", "B", "N")}
    state = view("A", "B", "N", A=(1., 2.), B=(3., 4.), N=(5., 6.))
    assert rows(update_from_view(t, state, files)) == {
        "A": ((1., 2.), False), "B": (None, True), "N": ((5., 6.), False),
    }
    state.axis_opts["channel_axis_groups"] = {key(("f", n)): "g" for n in ("A", "B")}
    assert rows(update_from_view(t, state, files))["B"] == ((1., 2.), False)
    only = template(AUTO)
    assert update_from_view(only, view("B", B=(3., 4.)), files).channels == only.channels


def test_replacement_channel_fits_alone_but_keeps_a_live_shared_zoom():
    t = add_alias(template(FIXED, AUTO), MissingChannel("f", "B"), "B2")
    files = {"f": Source("A", "B2")}
    before = view("A", A=(0., 5.), B2=(-9., 9.))
    after = apply_replacement(before, project_template(t, ["f"], files), [("f", "B2")])
    assert after.ylims == {ylim("A"): (0., 5.)}
    t = replace(t, channels=(TemplateChannel("A", y_auto=True), t.channels[1]),
                layout=TemplateLayout("overlay", (("A", "B"),)))
    after = apply_replacement(before, project_template(t, ["f"], files), [("f", "B2")])
    assert after.ylims[ylim("A")] == (0., 5.)


def test_flag_is_stored_only_when_used_and_survives_transfer():
    t = template(FIXED, AUTO, BLANK)
    raw = template_dict(t)
    assert [row.get("y_auto") for row in raw["channels"]] == [None, True, None]
    assert parse_template(json.loads(json.dumps(raw))) == t
    only = replace(template(AUTO), id="only", name="only")
    assert parse_transfer(serialize_transfer([t, only])).templates == (t, only)
    # An older version recorded numbers beside the flag it carried along.
    raw["channels"][1]["y"] = [1, 2]
    parsed = parse_template(json.loads(json.dumps(raw)))
    assert rows(parsed)["B"] == ((1., 2.), False)
    assert "y_auto" not in template_dict(parsed)["channels"][1]
    raw["channels"][1]["y_auto"] = "yes"
    with pytest.raises(ValueError, match="第 2 行"):
        parse_template(raw)
    with pytest.raises(ValueError, match="必须有内容"):
        parse_template(template_dict(template(BLANK)))


def test_existing_templates_keep_their_exact_record():
    raw = {
        "id": "a", "name": "旧", "created_at": "", "updated_at": "", "future": 1,
        "channels": [{"name": "A", "unit": "Nm", "also": [], "y": [0.0, 1.0], "note": "x"},
                     {"name": "B", "unit": "", "also": [], "y": None}],
        "keep": {"x": False, "filter": False, "layout": False, "y": True},
        "x": None, "filter": None, "layout": None,
    }
    assert json.loads(json.dumps(template_dict(parse_template(raw)))) == raw


def test_joining_takes_the_axis_range_and_leaving_restores_it():
    t = template(FIXED, TemplateChannel("B", y=(7., 9.)), TemplateChannel("C", y=(7., 9.)), groups=(("B", "C"),))
    joined, own = edit.set_axis_group(t, "A", 0, {})
    assert joined.layout.axis_groups == (("B", "C", "A"),)
    assert rows(joined)["A"] == ((7., 9.), False) and own == {"A": ((0., 5.), False)}
    left, own = edit.set_axis_group(joined, "A", None, own)
    assert left == t and own == {}


def test_new_group_then_dissolve_restores_every_member():
    t = template(FIXED, AUTO, BLANK)
    opened, own = edit.set_axis_group(t, "A", 0, {})
    assert opened.layout.axis_groups == (("A",),) and rows(opened) == rows(t)
    joined, own = edit.set_axis_group(opened, "B", 0, own)
    assert rows(joined)["B"] == ((0., 5.), False)
    # Dropping A leaves B alone, so B gets its own automatic axis back.
    alone, own = edit.set_axis_group(joined, "A", None, own)
    assert alone == t and own == {}


def test_moving_between_groups_remembers_the_first_range():
    t = template(FIXED, TemplateChannel("B", y=(1., 2.)), TemplateChannel("C", y=(1., 2.)),
                 TemplateChannel("D", y=(3., 4.)), TemplateChannel("E", y=(3., 4.)), groups=(("B", "C"), ("D", "E")))
    one, own = edit.set_axis_group(t, "A", 0, {})
    two, own = edit.set_axis_group(one, "A", 1, own)
    assert rows(two)["A"] == ((3., 4.), False) and own == {"A": ((0., 5.), False)}
    new, own = edit.set_axis_group(two, "A", 2, own)
    assert new.layout.axis_groups == (("B", "C"), ("D", "E"), ("A",)) and rows(new)["A"] == ((3., 4.), False)
    back, own = edit.set_axis_group(new, "A", None, own)
    assert back == t


def test_unrecorded_group_does_not_erase_the_range_that_joins_it():
    t = template(FIXED, BLANK, TemplateChannel("D"), groups=(("C", "D"),))
    joined, own = edit.set_axis_group(t, "A", 0, {})
    assert rows(joined)["A"] == ((0., 5.), False)
    assert edit.axis_range(joined, ("C", "D", "A")) == ((0., 5.), False)


def test_group_on_a_channels_only_template_creates_the_layout():
    t = ViewTemplate("id", "T", (FIXED, AUTO), CHANNELS_ONLY)
    grouped, _ = edit.set_axis_group(t, "A", 0, {})
    assert grouped.keep.layout and not grouped.keep.y
    assert grouped.layout == TemplateLayout("subplot", (("A",),))


def test_removing_a_channel_dissolves_and_switches_off_empty_ranges():
    t = template(FIXED, AUTO, BLANK)
    joined, own = edit.set_axis_group(edit.set_axis_group(t, "A", 0, {})[0], "B", 0, {})
    left, own = edit.remove_channel(joined, "A", own)
    assert rows(left) == {"B": (None, True), "C": (None, False)} and left.layout.axis_groups == ()
    last, _ = edit.remove_channel(left, "B", own)
    assert not last.keep.y
    parse_template(template_dict(last))


def test_axes_summary_and_ranges():
    t = template(FIXED, AUTO, BLANK, groups=(("A", "C"),))
    assert edit.axes(t) == (("A", "C"), ("B",))
    assert edit.range_summary(t) == "1 轴固定"
    assert edit.range_summary(edit.set_ranges(t, {n: (None, True) for n in "ABC"})) == "全部自动"
    off = replace(t, keep=replace(t.keep, layout=False))
    assert edit.axes(off) == (("A",), ("B",), ("C",))
    for limits in ((1., 1.), (2., 1.), (0., float("inf")), (float("nan"), 1.)):
        with pytest.raises(ValueError):
            edit.set_ranges(t, {"A": (limits, False)})
    with pytest.raises(ValueError, match="至少"):
        edit.set_ranges(template(BLANK), {})


def test_x_change_forgets_learned_names_title_and_offers_known_channels():
    t = replace(template(FIXED), x=TemplateXAxis("channel", "Speed", ("RPM",), "rpm", "转速"))
    assert edit.set_x(t, "Speed").x is t.x and edit.set_x(t, "Speed").keep.x
    assert edit.set_x(t, "A", "Nm").x == TemplateXAxis("channel", "A", unit="Nm")
    assert edit.set_x(t, "").x == TemplateXAxis()
    files = {"f": Source("A", "Z", units={"Z": "V"})}
    assert edit.x_choices(t, files, ["f"]) == (("A", "", True), ("Speed", "rpm", False), ("Z", "V", True))
    assert edit.x_choices(t, {}, []) == (("A", "", False), ("Speed", "rpm", False))


def test_filter_edit_validates_only_the_frequencies_in_use():
    value = default_time_filter()
    off = edit.set_filter(template(FIXED), value)
    assert off.keep.filter and not off.filter["enabled"]
    value["enabled"] = True
    value["spec"].update(cutoff=0.)
    with pytest.raises(ValueError, match="截止频率"):
        edit.set_filter(off, value)
    value["spec"].update(kind="band", cutoff_lo=5., cutoff_hi=5.)
    with pytest.raises(ValueError, match="下限"):
        edit.set_filter(off, value)
    value["spec"].update(cutoff_hi=6., order=8)
    parse_template(template_dict(edit.set_filter(off, value)))


def test_shape_is_stale_only_for_edits_that_move_curves():
    preview = TemplatePreview(("time", ""), (PreviewCurve("A", bytes((0, 0, 254, 254))), PreviewCurve("B", b"\0\0")))
    t = replace(template(FIXED, AUTO, BLANK), filter=default_time_filter())
    assert not edit.shape_changed(t, edit.set_plot_mode(t, "subplot"), preview)
    assert not edit.shape_changed(t, edit.set_ranges(t, {"C": (None, True)}), preview)
    assert edit.shape_changed(t, edit.set_ranges(t, {"A": (None, True)}), preview)
    assert not edit.shape_changed(t, edit.set_ranges(t, {"A": (None, True)}), None)
    grouped = edit.set_axis_group(edit.set_axis_group(t, "C", 0, {})[0], "B", 0, {})[0]
    assert not edit.shape_changed(t, grouped, preview)
    assert edit.shape_changed(t, edit.set_axis_group(grouped, "A", 0, {})[0], preview)
    on = default_time_filter()
    on["enabled"] = True
    assert edit.shape_changed(t, edit.set_filter(t, on), preview)


def test_stale_mark_round_trips_and_is_absent_otherwise():
    preview = TemplatePreview(("time", ""), (PreviewCurve("A", bytes((0, 0, 254, 254))),))
    assert '"stale"' not in encode(preview) and decode(encode(preview)) == preview
    stale = replace(preview, stale=True)
    assert decode(encode(stale)) == stale
