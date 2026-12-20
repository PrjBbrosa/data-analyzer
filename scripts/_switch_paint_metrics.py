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
    elif (display := getattr(stack, "section_display", None)) is not None:
        facts["generation"] = display.generation
        facts["held"] = any(canvas is held for held in display._held)
        facts["target"] = stack.current_mode() == facts["section"]
        facts["phase"] = "mounting" if display.pending else "direct"
    return facts


def first_target_paint_ms(paints, canvas_id, view_object, generation):
    """First completed GraphicsView paint of a computed, committed destination."""
    for start, duration, _, uv_capture, _, facts in paints:
        if (facts.get("canvas_id") == canvas_id and not uv_capture
                and not facts["capturing"] and facts["visible"]
                and facts["committed"] and facts["plotted"]
                and facts["view_object"] == view_object
                and facts["generation"] == generation):
            return round(start + duration, 3)
    return None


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


def handoff_metrics(times, controls, chart, hz, *, control_threshold=32,
                    chart_threshold=32, tolerance=10, geometry=None, target_empty=False,
                    click_time=None, exposed=True):
    """Compare aligned RGB regions using their first/last stable frames as references.

    Pass timestamps in seconds, including click_time if known. Without it,
    times are relative to the first sample. Exclude press feedback from the
    controls region. Check small identifying labels separately from the
    whole panel so a late channel name cannot hide behind the new title.
    Set exposed=False if the recording was obstructed.
    For a tab marker use control_threshold=15. Geometry is an optional sequence
    of per-frame anchor rectangles in the same coordinates. Indices of suspect
    frames survive sampling gaps. Actual business identity must be checked
    independently, particularly when the two endpoints look identical.
    """
    import numpy as np

    n = len(times)
    if (n != len(controls) or n != len(chart) or not np.isfinite(hz) or hz <= 0
            or (geometry is not None and len(geometry) != n)):
        raise ValueError("Expected aligned samples and a positive refresh rate")
    out = dict(coverage="UNVERIFIED", max_gap_ms=None, control_ms=None, chart_ms=None,
               complete_ms=None, stable_ms=None, stale_frames=[], late_control_frames=[],
               reverted_frames=[],
               blend_frames=[], blank_frames=[], geometry_frames=[], other_frames=[], gap_frames=[])
    if n < 3:
        return out
    origin = times[0] if click_time is None else click_time
    elapsed = (np.asarray(times, dtype=float) - origin) * 1000
    gaps = np.diff(elapsed)
    out["max_gap_ms"] = round(float(gaps.max()), 3)
    valid = (gaps > 0) & (gaps <= 1500 / hz)
    out["gap_frames"] = (np.flatnonzero(~valid) + 1).tolist()
    covered = exposed and valid.all() and (click_time is None or elapsed[0] < 0 < elapsed[-1])

    def endpoints(frames, threshold):
        first, last = (np.asarray(frames[i], dtype=np.int16) for i in (0, -1))
        if first.ndim != 3 or first.shape[-1] != 3 or last.shape != first.shape:
            raise ValueError("Expected aligned RGB frames")
        mask = np.abs(last - first).max(axis=-1) > threshold
        return mask, first[mask], last[mask]

    def matches(a, b):
        return np.abs(a - b).max(axis=-1) <= tolerance

    cmask, _, control = endpoints(controls, control_threshold)
    mask, old, new = endpoints(chart, chart_threshold)
    if not len(control) or not len(old):
        if covered:
            out["coverage"] = "UNKNOWN"
        return out
    stable = None
    for i in range(n):
        ms = round(float(elapsed[i]), 3)
        ready = matches(np.asarray(controls[i])[cmask], control).mean() >= .90
        pixels = np.asarray(chart[i], dtype=np.int16)[mask]
        source_pixels = matches(pixels, old)
        target_pixels = matches(pixels, new)
        previous = source_pixels.mean() >= .95
        current = target_pixels.mean() >= .95
        if ready and out["control_ms"] is None:
            out["control_ms"] = ms
        if current and not ready:
            out["late_control_frames"].append(i)
        if previous:
            if out["complete_ms"] is not None:
                out["reverted_frames"].append(i)
            elif ready:
                out["stale_frames"].append(i)
        elif not current:
            # Look only at changing pixels so sparse lines on white remain
            # distinct from an intermediate clear. A real empty target is valid.
            blank = (pixels.min() >= 255 - tolerance or pixels.max() <= tolerance)
            if blank and not target_empty:
                out["blank_frames"].append(i)
            else:
                # Mixed panes show pixels from both endpoints. A crossfade
                # instead follows a common fraction between the endpoints.
                mixed = (source_pixels.mean() > .05 and target_pixels.mean() > .05
                         and (source_pixels | target_pixels).mean() >= .95)
                delta = new - old
                alpha = (((pixels - old).astype(float) * delta).sum()
                         / np.square(delta, dtype=float).sum())
                blended = mixed or (0 < alpha < 1 and matches(pixels, old + alpha * delta).mean() >= .9)
                if blended and out["chart_ms"] is None:
                    out["chart_ms"] = ms
                out["blend_frames" if blended else "other_frames"].append(i)
        elif out["chart_ms"] is None:
            out["chart_ms"] = ms
        aligned = geometry is None or np.array_equal(geometry[i], geometry[-1])
        if ready and not aligned:
            out["geometry_frames"].append(i)
        if ready and current and aligned:
            if out["complete_ms"] is None:
                out["complete_ms"] = ms
            if stable is None:
                stable = i
        else:
            stable = None
    if stable is not None:
        out["stable_ms"] = round(float(elapsed[stable]), 3)
        if covered and n - stable >= 3:
            out["coverage"] = "sampled"
    return out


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
                or any(row["transition_started"] or row["cancelled"]
                       or not row.get("target_ready") or row.get("target_paint_end_ms") is None
                       or not isfinite(row["target_paint_end_ms"])
                       or row["target_paint_end_ms"] <= 0 for row in rows)):
            failures.append(f"{pair}: missing direct target paint or unexpected transition")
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
