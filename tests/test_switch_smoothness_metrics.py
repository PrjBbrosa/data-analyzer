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
