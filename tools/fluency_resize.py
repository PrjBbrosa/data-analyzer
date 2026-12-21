"""One native Windows border drag against an already foregrounded test HWND.

The caller owns the process, project, settings and initial rectangle. Example
with tools on sys.path (or import tools.fluency_resize as a package):

    drag_resize(hwnd, "bottom")  # timing only, no screen DC
    drag_resize(hwnd, "right", capture_box=(700, 80, 1280, 850),
                frames_path="right.npz")  # independent visual run

Times are milliseconds relative to start (perf_counter seconds). Positive
distance shrinks the window in physical pixels. Validity refers to the input
and observation run only. Compare actual pixels and application state separately.
"""
from __future__ import annotations

import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

if __package__:
    from .fluency_capture import _grid
else:
    from fluency_capture import _grid

# WM_NCHITTEST result and inward unit vector.
EDGES = {"left": (10, 1, 0), "right": (11, -1, 0), "top": (12, 0, 1),
         "topleft": (13, 1, 1), "topright": (14, -1, 1), "bottom": (15, 0, -1),
         "bottomleft": (16, 1, -1), "bottomright": (17, -1, -1)}


def _path(edge, distance, steps, return_to_start):
    if edge not in EDGES or not distance or steps < 1 or (return_to_start and steps % 2):
        raise ValueError("Expected a border, nonzero distance and even steps for a round trip")
    _, dx, dy = EDGES[edge]
    n = steps // 2 if return_to_start else steps
    offsets = [round(distance * i / n) for i in range(1, n + 1)]
    if return_to_start:
        offsets += offsets[-2::-1] + [0]
    return [(dx * i, dy * i) for i in offsets]


def _stats(samples):
    if not samples:
        return dict(n=0, p50_ms=None, p95_ms=None, max_ms=None)
    p50, p95 = np.percentile(samples, [50, 95])
    return dict(n=len(samples), p50_ms=float(p50), p95_ms=float(p95), max_ms=max(samples))


def _dimensions(box):
    l, t, r, b = box
    return r - l, b - t


def summarize_drag(record):
    """Count changes through the last input, retaining the full raw tail."""
    start, end = record["press_ms"], record["release_ms"]
    reasons = record["reasons"]
    moves = record["moves_ms"]
    if len(moves) != record["steps"]:
        reasons.append("incomplete-input")
    last = moves[-1] if moves else start
    before = record["before"]
    prior = _dimensions(before)
    previous_ms = -1
    axis = EDGES[record["edge"]][1:]
    changes = []
    for t, w, h in record["sizes"]:
        if t < previous_ms or w <= 0 or h <= 0:
            reasons.append("invalid-size-sample")
            break
        previous_ms = t
        if start <= t <= last and (w, h) != prior:
            if (not axis[0] and w != prior[0]) or (not axis[1] and h != prior[1]):
                reasons.append("unexpected-resize-axis")
                break
            prior = w, h
            changes.append(t)
    if not changes:
        reasons.append("no-size-change")
    if record["return_to_start"] or record["escape"]:
        if tuple(record["after"]) != tuple(before):
            reasons.append("did-not-return")
    first = changes[0] if changes else last
    gaps = [v - u for u, v in zip(changes, changes[1:])]
    pings = record["pings"]
    if any(not ok for _, _, ok in pings):
        reasons.append("ping-timeout")
    continuous = [d for t, d, ok in pings if first <= t <= last and ok]
    if record["capture_box"] is None and not continuous:
        reasons.append("missing-continuous-pings")
    summary = dict(size_interval=_stats(gaps),
                   first_size_ms=first-start if changes else None,
                   ping=_stats(continuous),
                   first_ping=_stats([d for t, d, ok in pings if start <= t < first and ok]),
                   hold_ping=_stats([d for t, d, ok in pings if last < t < end and ok]),
                   release_ping=_stats([d for t, d, ok in pings if t >= end and ok]))
    record.update(valid=not reasons, changes=len(changes), gaps_ms=gaps, summary=summary)


def _collect(fw, hwnd, record, path, frames_path):
    """Sample sizes independently from the potentially blocking heartbeat."""
    now = time.perf_counter
    stop = threading.Event()
    ready = threading.Event()
    frames, times, visibility = [], [], []
    capture_box = record["capture_box"]
    x, y = record["point"]
    start = record["start"] = now()

    def stamp():
        return (now() - start) * 1000

    def geometry():
        while not stop.is_set():
            w, h = _dimensions(fw.client_box(hwnd))
            record["sizes"].append([stamp(), w, h])
            stop.wait(.006)

    def heartbeat():
        ready.set()
        while not stop.is_set():
            t = stamp()
            ok = fw.ping_window(hwnd)
            record["pings"].append([t, stamp() - t, ok])
            stop.wait(.008)

    def screen():
        # Bound live sample memory for large ROIs. Allow space for stacking
        # the images after input stops. Missing frames are reported below.
        w, h = _dimensions(capture_box)
        budget = max(1, (512 << 20) // (3*w*h))
        seconds = .2 + record["steps"]/record["hz"] + record["hold"] + record["tail"]
        interval = max(.007, seconds / budget)
        with _grid(capture_box, size=None) as (frame, _):
            while not stop.is_set():
                begin = now()
                frames.append(frame())
                times.append(stamp())
                visibility.append(fw.resize_visibility(hwnd, capture_box))
                ready.set()
                stop.wait(max(0., interval - (now() - begin)))

    def guard(dragging=False):
        foreground = fw.user32.GetForegroundWindow()
        if fw._pid(hwnd) != record["pid"]:
            raise RuntimeError("lost-window")
        capture, modal = fw.resize_owner(hwnd)
        if capture not in (None, hwnd) or modal not in (None, hwnd):
            raise RuntimeError("capture-owner-mismatch")
        owned = capture == hwnd or modal == hwnd
        if dragging and owned:
            record["owner_seen"] = True
        # During the native modal loop the foreground HWND may transiently
        # disappear. Only keep moving while the original HWND owns the drag.
        if foreground != hwnd:
            if not (dragging and owned):
                raise RuntimeError("lost-foreground")
            record.setdefault("modal_foreground_gaps", []).append([stamp(), foreground])
        return owned

    with ThreadPoolExecutor(max_workers=2) as pool:
        sample = pool.submit(screen if capture_box is not None else heartbeat)
        sizes = pool.submit(geometry)
        try:
            if not ready.wait(3):
                raise TimeoutError("observer-start-timeout")
            time.sleep(.10)
            guard()
            fw.move_checked(x, y)
            record["press_ms"] = stamp()
            fw.press_resize(hwnd, (x, y))
            try:
                time.sleep(.06)
                origin = now()
                for k, (dx, dy) in enumerate(path):
                    time.sleep(max(0., origin + k / record["hz"] - now()))
                    guard(dragging=True)
                    fw.move_checked(x + dx, y + dy)
                    record["moves_ms"].append(stamp())
                time.sleep(record["hold"])
                if record["escape"]:
                    # Modal capture lets us continue pointer motion only.
                    # Esc also needs the exact foreground HWND at dispatch.
                    if not guard():
                        raise RuntimeError("lost-resize-before-escape")
                    fw.key(27)
                else:
                    guard(dragging=True)
            finally:
                record["release_ms"] = stamp()
                fw.release_resize()
            time.sleep(record["tail"])
            guard()
        except (RuntimeError, OSError) as exc:
            record["reasons"].append(str(exc))
        finally:
            stop.set()
    for observation in (sizes, sample):
        try:
            observation.result()
        except (OSError, RuntimeError) as exc:
            record["reasons"].append(str(exc))
    if not record["owner_seen"]:
        record["reasons"].append("resize-owner-unconfirmed")
    if capture_box is not None and not frames:
        record["reasons"].append("no-screen-samples")
    if frames:
        np.savez_compressed(frames_path, frames=frames, times_ms=times)
        record.update(frame_count=len(frames), sample_gap=_stats(np.diff(times).tolist()),
                      frames_path=str(frames_path))
        record["visibility_issues"] = [[i, value] for i, value in enumerate(visibility) if value]
        if record["visibility_issues"]:
            record["reasons"].append("frame-visibility-uncertain")
        if times[0] >= record["press_ms"]:
            record["reasons"].append("missing-reference")
        if sum(record["press_ms"] <= t < record["release_ms"] for t in times) < 2:
            record["reasons"].append("missing-drag-frames")
        if sum(t >= record["release_ms"] for t in times) < 3:
            record["reasons"].append("missing-release-frames")


def drag_resize(hwnd, edge="bottom", *, distance=180, steps=60, hz=30, hold=.32, tail=.68,
                return_to_start=True, escape=False, capture_box=None, frames_path=None):
    """Drive the foreground HWND, with a separate recording run for pixels."""
    if __package__:
        from . import fluency_win32 as fw
    else:
        import fluency_win32 as fw

    path = _path(edge, distance, steps, return_to_start)
    if not all(math.isfinite(i) and i >= 0 for i in (hz, hold, tail)) or not hz:
        raise ValueError("Invalid drag cadence")
    if (capture_box is None) != (frames_path is None):
        raise ValueError("Provide both capture_box and frames_path, or neither")
    if capture_box is not None:
        if min(_dimensions(capture_box)) <= 0 or Path(frames_path).suffix != ".npz":
            raise ValueError("Expected a positive physical capture region and .npz destination")
        if Path(frames_path).exists():
            raise FileExistsError(frames_path)
    record = dict(hwnd=hwnd, pid=fw._pid(hwnd), edge=edge, distance=distance,
                  steps=steps, hz=hz, hold=hold, tail=tail, return_to_start=return_to_start,
                  escape=escape, capture_box=capture_box, reasons=[], valid=False,
                  owner_seen=False, moves_ms=[], sizes=[], pings=[], press_ms=0, release_ms=0)
    try:
        fw._require_foreground(hwnd, record["pid"])
        fw.focus(hwnd)
        record.update(before=fw.client_box(hwnd), dpi=fw.user32.GetDpiForWindow(hwnd))
        if capture_box is not None:
            reason = fw.resize_visibility(hwnd, capture_box)
            if reason:
                raise RuntimeError(reason)
        hit, dx, dy = EDGES[edge]
        record["point"] = fw.resize_border(hwnd, dx, dy, hit)
        fw.move_checked(*record["point"])
        _collect(fw, hwnd, record, path, frames_path)
        record["after"] = fw.client_box(hwnd)
        summarize_drag(record)
    except (OSError, RuntimeError) as exc:
        record["reasons"].append(str(exc))
    return record


def visible_times(frames, times_ms, press_ms, release_ms, *, target):
    """First visible departure and final match in a calibrated, static ROI.

    Supply the independent same-size reference image or the initial frame for
    a round trip. Exclude rotating text and clocks from the ROI. A stationary
    old frame cannot prove recovery. Times are observation bounds only.
    """
    result = dict(first_ms=None, settled_ms=None)
    if len(frames) != len(times_ms) or len(frames) == 0:
        return result
    initial = frames[0]
    if times_ms[0] >= press_ms or initial.shape != target.shape:
        return result
    # As in fluency_capture._measure, require a visible >14 level difference
    # in multiple pixels. Two successive changes suppress single-sample noise.
    cutoff = max(3, initial.shape[0] * initial.shape[1] * .001)
    streak, stable = 0, 0
    for index, (frame, t) in enumerate(zip(frames, times_ms)):
        if t < press_ms:
            continue
        if t < release_ms and result["first_ms"] is None:
            diff = np.max(np.abs(np.subtract(frame, initial, dtype=np.int16)), axis=2)
            streak = streak + 1 if np.count_nonzero(diff > 14) > cutoff else 0
            if streak >= 2:
                result["first_ms"] = float(times_ms[index-1] - press_ms)
        if t >= release_ms:
            stable = stable + 1 if np.array_equal(frame, target) else 0
    if stable >= 3 and result["first_ms"] is not None:
        result["settled_ms"] = float(times_ms[-stable] - release_ms)
    return result


def _patch(image, box):
    if box is None:
        return None
    x, y, r, b = box
    if 0 <= x < r <= image.shape[1] and 0 <= y < b <= image.shape[0]:
        return image[y:b, x:r]
    return None


def _match_axis(frames, box, axis, radius):
    """Exact native-resolution template search along the selected edge normal."""
    if axis == "x":
        x, y, r, b = box
        box = y, x, b, r
    elif axis != "y":
        raise ValueError("Expected axis x or y")
    x, y, r, b = box
    lo = max(0, y-radius)
    for i, frame in enumerate(frames):
        image = frame.swapaxes(0, 1) if axis == "x" else frame
        if i == 0:
            ref = _patch(image, box)
            if ref is None or not np.ptp(ref, axis=(0, 1)).any():
                raise ValueError("Choose a nonuniform, fully visible template")
            pattern = ref.tobytes()
            stride = ref[0].nbytes
        data = image[lo:b+radius, x:r].tobytes()
        hits = []
        start = 0
        while (pos := data.find(pattern, start)) >= 0:
            start = pos + 1
            if pos % stride == 0:
                hits.append(lo + pos // stride - y)
        if i == 0 and hits != [0]:
            raise ValueError("Reference template is not unique")
        yield hits


def track_anchor(frames, glyph, edge, *, axis, radius, tolerance=1):
    """Check glyph/overlay against a *same-frame* border or stable anchor.

    Boxes are (left, top, right, bottom) in the first native BGR frame. Use
    distinct templates moving along one axis. Nonmatches are unknown, not zero.
    """
    result = dict(doubled=[], misaligned=[], unknown=[], offsets=[], judged=0)
    glyphs = _match_axis(frames, glyph, axis, radius)
    edges = _match_axis(frames, edge, axis, radius)
    for i, (hits, border) in enumerate(zip(glyphs, edges)):
        result["offsets"].append([hits, border])
        if not i:
            continue
        if not hits or len(border) != 1:
            result["unknown"].append(i)
        else:
            result["judged"] += 1
            if len(hits) > 1:
                result["doubled"].append(i)
            elif abs(hits[0] - border[0]) > tolerance:
                result["misaligned"].append(i)
    return result


def content_report(frames, boxes, *, bands=5, min_correlation=.6):
    """Screen for large changes in calibrated waveform regions, not isolated pixels.

    Pass one same-frame ROI per image, or None for unlocatable/occluded
    content. The first ROI must contain the expected signal. Inspect candidate
    frames manually before attributing a discontinuity to the application.
    """
    if not len(frames) or len(frames) != len(boxes):
        raise ValueError("Expected a calibration frame and a box for every frame")
    result = dict(blank=[], foreign=[], unknown=[], judged=0, min_correlation=[])
    for i, (frame, box) in enumerate(zip(frames, boxes)):
        image = _patch(frame, box)
        if image is None or image.shape[0] < bands or image.shape[1] < 2:
            if not i:
                raise ValueError("Expected a visible calibration ROI")
            result["unknown"].append(i)
            continue
        if not i:
            # Modal background estimated separately from each theme's ROI.
            bg = np.median(image[::2, ::2], axis=(0, 1))
        contrast = np.max(np.abs(image.astype(np.float32) - bg), axis=2)
        # Similarity threshold follows _measure. A 95% loss of expected ink
        # is a blank candidate; a non-background replacement is separate.
        ink = np.mean(contrast > 14)
        xs = np.linspace(0, 1, image.shape[1])
        projection = np.array([np.interp(np.linspace(0, 1, 128), xs, row.mean(axis=0))
                               for row in np.array_split(contrast, bands, axis=0)])
        centered = projection - projection.mean(axis=1, keepdims=True)
        lengths = np.linalg.norm(centered, axis=1)
        if not i:
            if not ink or not np.all(lengths):
                raise ValueError("Calibration must show content in each band")
            base_ink = ink
            baseline = centered / lengths[:, None]
            continue
        result["judged"] += 1
        if ink < .05 * base_ink:
            result["blank"].append(i)
            continue
        r = float(np.min((baseline * centered).sum(axis=1) / np.maximum(lengths, 1e-9)))
        result["min_correlation"].append([i, r])
        if r < min_correlation:
            result["foreign"].append(i)
    return result
