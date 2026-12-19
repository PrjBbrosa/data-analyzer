"""Read paint-time facts without importing Qt or starting the probe app."""


def canvas_aa_state(canvas):
    """Prefer the rendered slice child over an owner's possibly stale flag."""
    if canvas is None:
        return None
    if hasattr(canvas, "_slice_aa_on"):
        item = getattr(canvas, "_slice_curve", None)
        if item is None:
            return False
        curve = getattr(item, "curve", item)
        return bool(curve.opts.get("antialias", False))
    quality = getattr(canvas, "_quality", None)
    return (
        getattr(quality, "aa_on", None) if quality is not None
        else getattr(canvas, "_aa_on", None)
    )


def transition_paint_facts(canvas):
    """Snapshot BEFORE paint: acknowledgement can start a fade inside paint."""
    facts = {
        "section": None, "phase": "idle", "generation": None,
        "target": False, "held": False,
    }
    if canvas is None:
        return facts
    stack = getattr(canvas.window(), "chart_stack", None)
    if stack is None:
        return facts
    card = stack._card_for_canvas(canvas)
    facts["section"] = getattr(card, "_chart_mode", None)
    controller = stack.page_transition()
    token = stack._discrete_quality_hold_token
    facts["held"] = any(canvas is held for held in stack._discrete_quality_hold_canvases)
    facts["target"] = facts["held"]
    facts["generation"] = getattr(token, "request_generation", None)
    if controller.is_active():
        facts["phase"] = "fade"
    elif token is not None or controller.is_pending():
        facts["phase"] = "awaiting-paint"
    return facts


def frame_metrics(times, frames, hz, *, noise=3, threshold=18):
    """Screen recording triage on an aligned region, with one sample per refresh.

    Only a sampling check. Review candidates against the original frames and
    input trace (for example, intentional selection effects can also pulse).
    Never infer that a sparse idle stream is a complete sequence.
    """
    import numpy as np

    if len(times) != len(frames) or hz <= 0:
        raise ValueError("Expected one timestamp per frame and a positive refresh rate")
    if len(times) < 3:
        return {"coverage": "UNVERIFIED"}
    gaps = np.diff(times)
    covered = np.all((gaps > 0) & (gaps <= 1.5 / hz))
    source = frames[0].astype(np.int16)
    target = frames[-1].astype(np.int16)
    delta = np.abs(target - source).max(axis=-1)
    static = delta <= noise
    reached = np.zeros_like(static)
    pulse = reverted = 0
    for frame in frames[1:-1]:
        old = np.abs(frame - source).max(axis=-1)
        new = np.abs(frame - target).max(axis=-1)
        pulse = max(pulse, int(np.count_nonzero(static & (old > threshold))))
        reverted = max(reverted, int(np.count_nonzero(reached & (old <= noise))))
        reached |= (delta > threshold) & (new <= noise)
    return {
        "coverage": "sampled" if covered else "UNVERIFIED",
        "max_gap_ms": round(float(gaps.max()) * 1000, 3),
        "pulse_pixels": pulse,
        "reverted_pixels": reverted,
    }


def section_failures(samples):
    """Validate every directed pair independently, excluding the first lap."""
    from itertools import permutations
    from math import isfinite
    from statistics import median

    failures = []
    for src, dst in permutations(("time", "fft", "fft_time", "order"), 2):
        pair = f"{src}->{dst}"
        rows = [row for row in samples if row["pair"] == pair]
        if (len(rows) < 4 or [row["lap"] for row in rows] != list(range(len(rows)))
                or any(not row["transition_started"] or row["cancelled"]
                       or row["to_fade_end_ms"] is None for row in rows)):
            failures.append(f"{pair}: incomplete transition samples")
            continue
        gaps = [row["max_event_loop_block_ms"] for row in rows]
        if any(gap is None or not isfinite(gap) or gap <= 0 or gap > 500 for gap in gaps):
            failures.append(f"{pair}: invalid gap or >500 ms stall {gaps}")
            continue
        value = median(gaps[1:])
        limit = 110 if src == "fft_time" else 129
        if value > limit:
            failures.append(f"{pair}: {value:.1f} > {limit} ms")
    return failures
