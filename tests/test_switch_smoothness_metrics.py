"""The probe must count heatmap AA and identify the paint's transition phase."""
from types import SimpleNamespace as NS

from scripts._switch_paint_metrics import canvas_aa_state, transition_paint_facts


def test_slice_aa_uses_the_curve_actually_painted():
    child = NS(opts={"antialias": True})
    canvas = NS(_slice_aa_on=False, _slice_curve=NS(curve=child))
    assert canvas_aa_state(canvas) is True
    child.opts["antialias"] = False
    canvas._slice_aa_on = True
    assert canvas_aa_state(canvas) is False
    canvas._slice_curve = None
    assert canvas_aa_state(canvas) is False


def test_line_time_and_unknown_aa_are_distinct():
    assert canvas_aa_state(NS(_aa_on=False)) is False
    assert canvas_aa_state(NS(_quality=NS(aa_on=True))) is True
    assert canvas_aa_state(None) is None
    assert canvas_aa_state(NS()) is None


def test_fade_target_is_not_the_outgoing_snapshot():
    controller = NS(is_active=lambda: True, is_pending=lambda: False)
    stack = NS(
        _card_for_canvas=lambda canvas: NS(_chart_mode=canvas.section),
        page_transition=lambda: controller,
        _discrete_quality_hold_token=NS(request_generation=7),
    )
    target = NS(section="fft_time", window=lambda: NS(chart_stack=stack))
    source = NS(section="time", window=lambda: NS(chart_stack=stack))
    stack._discrete_quality_hold_canvases = (target,)
    facts = transition_paint_facts(target)
    assert facts == dict(section="fft_time", phase="fade", generation=7, target=True, held=True)
    assert transition_paint_facts(source)["target"] is False
    controller.is_active = lambda: False
    assert transition_paint_facts(target)["phase"] == "awaiting-paint"
    stack._discrete_quality_hold_token = None
    stack._discrete_quality_hold_canvases = ()
    assert transition_paint_facts(target)["phase"] == "idle"


def test_analysis_probe_visits_five_pages_in_both_directions():
    from itertools import permutations
    from scripts.probe_analysis_stability import SECTIONS, section_circuit

    assert set(SECTIONS) == {"time", "fft", "order", "fft_time", "frf"}
    path = section_circuit(SECTIONS)
    assert len(path) == 21 and path[0] == path[-1]
    assert set(zip(path, path[1:])) == set(permutations(SECTIONS, 2))


def test_frame_metrics_do_not_treat_missing_samples_as_clean_pixels():
    import numpy as np
    from scripts._switch_paint_metrics import frame_metrics

    times = np.arange(5) / 60
    frames = np.full((5, 8, 8, 3), 100, dtype=np.uint8)
    frames[:, :, :2] = np.linspace(100, 200, 5)[:, None, None, None]
    assert frame_metrics(times, frames, 60)["pulse_pixels"] == 0
    for value in (0, 255):
        frames[2, :, 2:] = value
        assert frame_metrics(times, frames, 60)["pulse_pixels"] == 48
    keep = [0, 1, 3, 4]
    assert frame_metrics(times[keep], frames[keep], 60)["coverage"] == "UNVERIFIED"
    assert frame_metrics([], [], 60)["coverage"] == "UNVERIFIED"


def test_frame_metrics_flag_previous_content_returning_after_handoff():
    import numpy as np
    from scripts._switch_paint_metrics import frame_metrics

    frames = np.array([0, 100, 0, 100], dtype=np.uint8).reshape(-1, 1, 1, 1)
    assert frame_metrics(np.arange(4) / 60, frames, 60)["reverted_pixels"] == 1


def test_section_gate_checks_each_direction_after_warmup():
    from itertools import permutations
    from scripts._switch_paint_metrics import section_failures

    rows = [dict(pair=f"{a}->{b}", lap=i, max_event_loop_block_ms=200 if not i else 80,
                 transition_started=False, cancelled=[], to_fade_end_ms=None,
                 target_paint_end_ms=40, target_ready=True)
            for a, b in permutations(("fft_time", "fft", "time", "order"), 2)
            for i in range(4)]
    assert not section_failures(rows)
    assert section_failures(rows[:-1])
    for key, bad in (("target_paint_end_ms", None), ("target_ready", False),
                     ("transition_started", True)):
        old, rows[0][key] = rows[0][key], bad
        assert section_failures(rows)
        rows[0][key] = old
    rows[1]["max_event_loop_block_ms"] = 118
    assert not section_failures(rows)
    rows[2]["max_event_loop_block_ms"] = 115
    assert any("fft_time->fft" in line for line in section_failures(rows))
    rows[1]["max_event_loop_block_ms"] = 80
    rows[-1]["cancelled"] = ["interrupted"]
    assert section_failures(rows)
    rows[-1]["cancelled"] = []
    rows[-1]["max_event_loop_block_ms"] = 129
    rows[-2]["max_event_loop_block_ms"] = 129
    assert not section_failures(rows)
    rows[-1]["max_event_loop_block_ms"] = 129.1
    rows[-2]["max_event_loop_block_ms"] = 129.1
    assert section_failures(rows)
    rows[-1]["max_event_loop_block_ms"] = 80
    rows[0]["max_event_loop_block_ms"] = 501
    assert section_failures(rows)


def _handoff(control, chart, **kwargs):
    import numpy as np
    from scripts._switch_paint_metrics import handoff_metrics

    def frames(values):
        return np.broadcast_to(np.array(values, dtype='u1')[:, None, None, None],
                               (len(values), 3, 4, 3))
    times = kwargs.pop('times', np.arange(len(chart)) / 60)
    return handoff_metrics(times, frames(control), frames(chart), 60, **kwargs)


def test_handoff_ignores_early_button_feedback_and_records_target_geometry():
    result = _handoff([0, 25, 130, 130, 130, 130], [20, 20, 190, 190, 190, 190],
                      geometry=[(1,), (1,), (2,), (3,), (3,), (3,)])
    assert result['coverage'] == 'sampled'
    assert result['geometry_frames'] == [2]
    assert result['stale_frames'] == result['blend_frames'] == []
    assert result['control_ms'] == result['chart_ms'] == 33.333
    assert result['complete_ms'] == result['stable_ms'] == 50


def test_handoff_separates_old_chart_and_partial_blend_from_target_then_reversal():
    result = _handoff([0, 160, 160, 160, 160, 160, 160, 160],
                      [20, 20, 110, 200, 20, 200, 200, 200])
    assert result['stale_frames'] == [1]
    assert result['blend_frames'] == [2]
    assert result['reverted_frames'] == [4]
    assert result['blank_frames'] == []
    assert result['chart_ms'] == 33.333
    assert result['complete_ms'] == 50
    assert result['stable_ms'] == 83.333


def test_handoff_reports_new_chart_with_late_channel_name():
    result = _handoff([0, 0, 0, 160, 160, 160], [20, 200, 200, 200, 200, 200])
    assert result['late_control_frames'] == [1, 2]
    assert result['stale_frames'] == []
    assert result['complete_ms'] == 50


def test_handoff_missing_samples_do_not_erase_stale_or_white_frames():
    result = _handoff([0, 150, 150, 150, 150, 150], [70, 70, 255, 150, 150, 150],
                      times=[0, .016, .050, .067, .083, .1])
    assert result['coverage'] == 'UNVERIFIED'
    assert result['gap_frames'] == [2]
    assert result['stale_frames'] == [1]
    assert result['blank_frames'] == [2]
    assert result['blend_frames'] == []
    assert _handoff([0, 150, 150, 150], [70, 255, 255, 255],
                    target_empty=True)['blank_frames'] == []


def test_handoff_unknown_if_regions_indistinguishable_and_sparse_curve_detected():
    import numpy as np
    from scripts._switch_paint_metrics import handoff_metrics

    assert _handoff([0, 140, 140, 140], [100, 101, 101, 101])['coverage'] == 'UNKNOWN'
    assert _handoff([0, 0, 0, 0], [0, 130, 130, 130])['coverage'] == 'UNKNOWN'
    assert _handoff([0, 140], [20, 140])['coverage'] == 'UNVERIFIED'
    chart = np.full((5, 50, 50, 3), 255, dtype='u1')
    chart[:2, 10, :, 0] = 20
    chart[2:, 15, :, 2] = 80
    controls = np.zeros_like(chart)
    controls[1:, 0, :] = 140
    result = handoff_metrics(np.arange(5)/60, controls, chart, 60)
    assert result['stale_frames'] == [1]
    assert result['blank_frames'] == []

    chart[1, 12:] = chart[-1, 12:]
    mixed = handoff_metrics(np.arange(5)/60, controls, chart, 60)
    assert mixed['blend_frames'] == [1]
    assert mixed['chart_ms'] == 16.667


def _pane_capture():
    import numpy as np

    # Each reference has a sparse line at a different height. On the mask
    # where A and B differ, C looks exactly like an empty white canvas.
    refs = np.full((3, 12, 20, 3), 255, dtype='u1')
    for i, ref in enumerate(refs):
        ref[2 + i * 3, :, 0] = 20
    controls = np.zeros((9, 1, 3, 3), dtype='u1')
    controls[2:] = 180
    return np.arange(len(controls)) / 60, controls, refs


def test_pane_handoff_distinguishes_third_blank_mixture_and_late_peer():
    import numpy as np
    from scripts._switch_paint_metrics import pane_handoff_metrics

    times, controls, refs = _pane_capture()
    left = refs[[0, 0, 1, 1, 1, 1, 1, 1, 1]]
    right = refs[[0, 0, 0, 2, 1, 1, 1, 1, 1]]
    right[4] = 255
    right[5, :, :8] = refs[0, :, :8]
    result = pane_handoff_metrics(times, controls, {
        'left': dict(chart=left, third=refs[2]),
        'right': dict(chart=right, third=refs[2], blank_reference=np.full_like(refs[2], 255)),
    }, 60, click_time=.02)
    assert result['coverage'] == 'sampled'
    assert result['split_frames'] == [2, 3, 4, 5]
    assert result['complete_ms'] == 80
    assert result['panes']['left']['third_frames'] == []
    late = result['panes']['right']
    assert late['stale_frames'] == [2]
    assert late['third_frames'] == [3]
    assert late['blank_frames'] == [4]
    assert late['mixed_frames'] == late['blend_frames'] == [5]
    assert late['other_frames'] == []


def test_handoff_uses_checked_target_even_when_final_frame_is_wrong():
    from scripts._switch_paint_metrics import handoff_metrics

    times, controls, refs = _pane_capture()
    chart = refs[[0, 0, 1, 1, 1, 0, 2, 2, 2]]
    times[5:] += .04
    result = handoff_metrics(times, controls, chart, 60, target=refs[1], third=refs[2])
    assert result['coverage'] == 'UNVERIFIED'
    assert result['gap_frames'] == [5]
    assert result['reverted_frames'] == [5]
    assert result['third_frames'] == [6, 7, 8]
    assert result['stable_ms'] is None


def test_handoff_does_not_infer_aa_from_unrelated_pixel_or_geometry_changes():
    from scripts._switch_paint_metrics import handoff_metrics

    times, controls, refs = _pane_capture()
    chart = refs[[0, 0, 1, 1, 1, 1, 1, 1, 1]]
    chart[3, 5, :, 0] = 75
    chart[4, 5, :, 1] = 0
    chart[5] = refs[0]
    geometry = [(40,)] * 2 + [(54.8,), (39.5,)] + [(39.2,)] * 5
    result = handoff_metrics(times, controls, chart, 60, geometry=geometry,
                             geometry_tolerance=.5, line_reference=chart[3])
    assert result['geometry_frames'] == [2]
    assert result['line_frames'] == [3]
    assert result['other_frames'] == [4]
    assert result['reverted_frames'] == [5]
    assert result['complete_ms'] == 50
    assert result['stable_ms'] == 100


def test_pane_handoff_similar_reference_and_gaps_cannot_hide_confirmed_errors():
    from scripts._switch_paint_metrics import pane_handoff_metrics

    times, controls, refs = _pane_capture()
    chart = refs[[0, 0, 0, 1, 1, 1, 1, 1, 1]]
    panes = {'a': dict(chart=chart, third=refs[1]), 'b': dict(chart=chart)}
    result = pane_handoff_metrics(times, controls, panes, 60)
    assert result['coverage'] == 'UNKNOWN'
    assert result['panes']['a']['third_frames'] == []
    assert result['panes']['b']['stale_frames'] == [2]
    times[2] = times[1]
    result = pane_handoff_metrics(times, controls, panes, 60)
    assert result['coverage'] == 'UNVERIFIED'
    assert result['panes']['b']['stale_frames'] == [2]


def test_pane_handoff_no_joint_completion_for_alternating_peers():
    from scripts._switch_paint_metrics import pane_handoff_metrics

    times, controls, refs = _pane_capture()
    result = pane_handoff_metrics(times, controls, {
        'a': dict(chart=refs[[0, 0, 1, 0, 1, 0, 1, 0, 1]], target=refs[1]),
        'b': dict(chart=refs[[0, 0, 0, 1, 0, 1, 0, 1, 0]], target=refs[1]),
    }, 60)
    assert result['complete_ms'] is None
    assert result['coverage'] == 'UNVERIFIED'
    assert result['split_frames'] == list(range(2, 9))


def test_pane_handoff_unchanged_peer_is_not_evidence_of_a_split():
    from scripts._switch_paint_metrics import pane_handoff_metrics

    times, controls, refs = _pane_capture()
    result = pane_handoff_metrics(times, controls, {
        'changed': dict(chart=refs[[0, 0, 1, 1, 1, 1, 1, 1, 1]]),
        'same': dict(chart=refs[[0] * len(times)]),
    }, 60)
    assert result['coverage'] == 'UNKNOWN'
    assert result['complete_ms'] is None
    assert result['split_frames'] == []


def test_dark_clear_is_distinct_from_a_legal_empty_target():
    import numpy as np
    from scripts._switch_paint_metrics import handoff_metrics

    times, controls, refs = _pane_capture()
    chart = refs[[0, 0, 1, 1, 1, 1, 1, 1, 1]]
    blank = np.full_like(refs[0], [24, 28, 32])
    chart[2] = blank
    result = handoff_metrics(times, controls, chart, 60, blank_reference=blank)
    assert result['blank_frames'] == [2]
    assert result['other_frames'] == []
    chart[2:] = blank
    result = handoff_metrics(times, controls, chart, 60, target_empty=True,
                             blank_reference=blank)
    assert result['blank_frames'] == []
    assert result['coverage'] == 'sampled'


def test_direct_paint_requires_visible_bound_target_result_outside_captures():
    from scripts._switch_paint_metrics import first_target_paint_ms

    facts = dict(canvas_id=2, view_object=3, generation=4, visible=True,
                 plotted=True, committed=True, capturing=False)
    wrong = [dict(facts, **{key: value}) for key, value in (
        ("canvas_id", 1), ("view_object", 2), ("generation", 3), ("visible", False),
        ("plotted", False), ("committed", False), ("capturing", True))]
    paints = [(10, 3, True, False, 'FFT', record) for record in wrong]
    paints.append((14, 2, False, False, None, transition_paint_facts(None)))
    paints.append((16, 2, False, True, 'FFT', facts))  # UV snapshot
    assert first_target_paint_ms(paints, 2, 3, 4) is None
    paints.append((20, 9, False, False, 'FFT', facts))
    assert first_target_paint_ms(paints, 2, 3, 4) == 29


def test_time_returns_cover_all_four_sources_per_lap():
    from scripts.probe_analysis_stability import SECTIONS, _switch_pairs

    for _ in range(2):
        assert list(_switch_pairs(NS(time_returns=True))) == [
            (source, 'time') for source in SECTIONS if source != 'time'
        ]


def test_time_return_reports_individual_gaps_and_actual_aa_rebuilds():
    from scripts._time_return_probe import return_metrics

    draw = dict(aa=True, draw_ms=5, paths=1, lines=0)
    valid = dict(kind='screen', direct=True, plotted=True, view_object=10,
                 generation=4, canvas_id=8, curves=[draw, draw])
    excluded = [dict(valid, **{k: v}, end_ms=1) for k, v in (
        ('kind', 'preview'), ('kind', 'screenshot'), ('kind', 'transition'),
        ('plotted', False), ('direct', False), ('view_object', 11),
        ('canvas_id', 12), ('generation', 5))]
    records = excluded + [
        dict(valid, end_ms=30, curves=[dict(draw, aa=False)]),
        dict(valid, end_ms=540),
        dict(valid, end_ms=1090),
        dict(valid, end_ms=1150, curves=[]),  # cache hit
    ]
    ticks = [0, 35, 545, 585, 1100, 1155]
    result = return_metrics(records, ticks, canvas_id=8, view_object=10, generation=4)
    assert result['max_gap_start_ms'] == 585
    assert result['max_gap_end_ms'] == 1100
    assert result['first_target_paint_end_ms'] == 30
    assert result['aa_rebuilds'] == 2
    assert return_metrics(excluded, ticks, canvas_id=8, view_object=10,
                          generation=4)['first_target_paint_end_ms'] is None


def test_time_return_probe_counts_subclass_paint_delegating_to_base_once():
    from contextlib import ExitStack
    from functools import partial
    from scripts._time_return_probe import TimeReturnTrace

    class Painter:
        Antialiasing = 1

        def testRenderHint(self, hint):
            return True

        def drawPath(self, path):
            return path

    class Curve:
        xData = (0, 1, 2)
        opts = dict(connect='finite', antialias=True)

        def cacheMode(self):
            return 2

        def paint(self, painter):
            painter.drawPath(1)
            painter.drawPath(2)

    class Subplot(Curve):
        def paint(self, painter):
            super().paint(painter)

    original = Subplot.paint
    with ExitStack() as scope:
        trace = TimeReturnTrace.__new__(TimeReturnTrace)
        trace.scope, trace.row, trace.paint, trace.curve, trace.start = scope, {}, dict(curves=[]), None, 0
        for cls in (Curve, Subplot):
            trace._patch(cls, "paint", trace._curve)
        trace._patch(Painter, "drawPath", partial(trace._draw, "drawPath"))
        Subplot().paint(Painter())
        curve, = trace.paint['curves']
        assert curve['renderer'] == 'Subplot'
        assert curve['connect'] == 'finite'
        assert curve['paths'] == 2 and curve['aa']
    assert Subplot.paint is original
