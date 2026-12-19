"""Side-by-side diagnostics. Times are relative to actual input, in ms.

'presented' requires an independent display trace with frame IDs. A sampled
GDI bitmap only supports a diagnostic estimate. A queue receipt must be
associated with the same navigation and posted after input became available.
"""

from __future__ import annotations

import math
from statistics import median

import numpy as np


def classifier(source, target, regions, *, empty=()):
    """Make a per-pane classifier from two previously reviewed references."""
    if source.shape != target.shape or not regions:
        raise ValueError("Reference geometry mismatch")

    def blank(a):
        return int(a.max()) - int(a.min()) < 8 and int(a.mean()) > 240

    def changes(a, b):
        return np.count_nonzero(np.max(np.abs(a - b), axis=2) > 16)

    panes = []
    for i, (x, y, r, b) in enumerate(regions):
        if not (0 <= x < r <= source.shape[1] and 0 <= y < b <= source.shape[0]):
            raise ValueError("Pane outside captured area")
        roi = np.s_[y:b, x:r]
        old, new = source[roi].astype(np.int16), target[roi].astype(np.int16)
        if blank(new) and i not in empty:
            raise ValueError("Unexpected blank target reference")
        panes.append((roi, old, new, changes(old, new), "empty" if i in empty else "new"))

    def labels(frame):
        if frame.shape != source.shape:
            raise ValueError("Invalid frame dimensions")
        result = []
        for roi, old, new, delta, expected in panes:
            a = frame[roi].astype(np.int16)
            if delta < 8:
                label = "unknown"
            elif changes(a, new) <= delta * 0.05:
                label = expected
            elif changes(a, old) <= delta * 0.05:
                label = "old"
            else:
                label = "blank" if blank(a) else "unknown"
            result.append(label)
        return result

    return labels


def _ms(x):
    return type(x) in (int, float) and math.isfinite(x) and x >= 0


def evaluate(trace):
    """Evaluate one operation without treating a software poll as a refresh."""
    result = {"status": "unverified", "visible_ms": None, "ready_ms": None}
    outcome = trace.get("outcome", "completed")
    frames = trace["frames"]
    issues, missing = [], []
    if outcome in ("superseded", "cancelled"):
        if not trace.get("released"):
            issues.append("resource_leak")
    elif outcome != "completed":
        issues.append(outcome)
    if trace.get("stale_write"):
        issues.append("stale_write")
    if not trace.get("presented"):
        missing.append("display_trace")
    period = trace["period_ms"]
    if not _ms(period) or period <= 0:
        raise ValueError("Invalid refresh period")
    prev, last_id, gaps = 0, None, []
    size = len(frames[0][2]) if frames else 0
    streak = 0
    saw_target = False
    for time_ms, frame_id, states in frames:
        if not _ms(time_ms) or time_ms < prev:
            raise ValueError("Frames must be time ordered")
        gap = time_ms - prev
        gaps.append(gap)
        if (
            type(frame_id) is not int
            or (last_id is not None and frame_id != last_id + 1)
            or gap > period + 0.01
            or not gap
        ):
            missing.append("frame_gap")
        complete = bool(size) and len(states) == size and all(s in ("new", "empty") for s in states)
        if (
            "blank" in states
            or "wrong" in states
            or ("old" in states and (saw_target or {"new", "empty"}.intersection(states)))
        ):
            issues.append("bad_frame")
        if len(states) != size or set(states) - {"old", "new", "empty", "blank", "wrong"}:
            missing.append("identity")
        if complete and not streak:
            start, bound = time_ms, gap
        saw_target |= complete
        streak = streak + 1 if complete else 0
        prev, last_id = time_ms, frame_id
    if streak >= 3:
        result.update(visible_ms=start, skew_bound_ms=bound)
        if start > 10000:
            issues.append("timeout")
    elif prev >= 10000 and not missing:
        issues.append("timeout")
    else:
        missing.append("stable_frames")
    result["max_gap_ms"] = max(gaps, default=None)
    ack = trace.get("ack") or {}
    times = [ack.get(name) for name in ("unlocked_ms", "queued_ms", "reply_ms")]
    if (
        trace.get("op")
        and ack.get("op") == trace["op"]
        and all(map(_ms, times))
        and times == sorted(times)
        and streak >= 3
    ):
        result["ready_ms"] = max(start, times[-1])
        if result["ready_ms"] > 10000:
            issues.append("timeout")
    else:
        missing.append("queue_receipt")
    gesture = trace.get("gesture")
    if gesture is not None:
        first, last, paint, final = [
            gesture.get(k) for k in ("start_ms", "last_ms", "paint_ms", "settled_ms")
        ]
        if gesture.get("correct") is False:
            issues.append("misdirected_input")
        elif (
            gesture.get("correct") is True
            and all(map(_ms, (first, last, paint, final)))
            and streak >= 3
            and start <= first <= paint <= final
            and first <= last <= final
            and gesture.get("action") in ("wheel", "drag", "cursor")
            and gesture.get("side") in ("A1", "B1", "A2", "B2")
        ):
            result.update(offset_ms=first - start, response_ms=paint - first, final_ms=final - last)
            if final - last > 80:
                issues.append("late_settle")
        else:
            missing.append("gesture")
    if issues:
        result["status"] = "failed"
    elif outcome != "completed":
        result["status"] = "excluded"
    elif not missing:
        result["status"] = "observed"
    return dict(result, failures=sorted(set(issues)), missing=sorted(set(missing)))


def _rank(values, p=95):
    return sorted(values)[math.ceil(len(values) * p / 100) - 1] if values else None


def compare(rows, *, visible_limit=100):
    """One direction, fixture, focus and machine only. Never a release verdict."""
    failures = set()
    result = {}
    keys = []
    ids = set()
    attempts = [(s["pair"], s["variant"], s["cycle"]) for s in rows if s["status"] != "excluded"]
    order = list(dict.fromkeys(pair for pair, _, _ in attempts))
    qual = attempts == [
        (pair, version, cycle)
        for index, pair in enumerate(order)
        for version in ("AB" if index % 2 == 0 else "BA")
        for cycle in range(4)
    ]
    for version in "AB":
        samples = [s for s in rows if s["variant"] == version and s["status"] != "excluded"]
        if len({s.get("exe") for s in samples}) != 1:
            qual = False
        slots = {(s["pair"], s["cycle"]) for s in samples}
        keys.append(slots)
        pairs = {p for p, _ in slots}
        if (
            len(pairs) < 5
            or len(slots) != len(samples)
            or slots != {(p, n) for p in pairs for n in range(4)}
        ):
            qual = False
        for s in samples:
            if (
                s["status"] != "observed"
                or not s["op"]
                or s["op"] in ids
                or not s["ping_ms"]
                or not all(map(_ms, s["ping_ms"]))
            ):
                qual = False
            if version == "B" and s["status"] == "failed":
                failures.add("failed_operation")
            ids.add(s["op"])
        stats = {"n": len(samples)}
        for key in ("visible", "ready", "feedback", "response", "final"):
            values = [s[key + "_ms"] for s in samples if _ms(s.get(key + "_ms"))]
            stats[key + "_p95"] = _rank(values) if len(values) >= 20 else None
            stats[key + "_max"] = max(values, default=None)
            stats[key + "_median"] = median(values) if values else None
            if len(values) != len(samples) and (
                key in ("visible", "ready", "feedback") or any(s.get("gesture") for s in samples)
            ):
                qual = False
        pings = [[ms for ms in s["ping_ms"] if _ms(ms)] for s in samples]
        all_pings = [ms for seq in pings for ms in seq]
        stats.update(
            ping_p95=_rank(all_pings),
            ping_p99=_rank(all_pings, 99),
            ping_max=max(all_pings, default=None),
        )
        if all_pings:
            stats["over100"] = median(sum(ms > 100 for ms in seq) for seq in pings)
            stats["peak"] = median(max(seq, default=0) for seq in pings)
            stats["excess"] = median(sum(max(0, ms - 100) for ms in seq) for seq in pings)
        result[version] = stats
    a, b = result["A"], result["B"]
    for metric, limit in (
        ("visible_p95", visible_limit),
        ("ready_p95", 150),
        ("feedback_p95", 50),
        ("response_p95", 50),
        ("final_max", 80),
        ("ping_max", 250),
    ):
        if b.get(metric) is not None and b[metric] > limit:
            failures.add(metric)
    if a.get("peak") is not None and b.get("peak") is not None:
        if b["over100"] * 2 > a["over100"]:
            failures.add("stall_count")
        for key in ("peak", "excess"):
            if b[key] > max(a[key] * 1.1, a[key] + 30):
                failures.add("stall_regression")
    key = "visible_p95" if min(a["n"], b["n"]) >= 20 else "visible_median"
    if a[key] is not None and b[key] is not None and b[key] > max(a[key] * 1.1, a[key] + 30):
        failures.add("visible_regression")
    return dict(result, qualified=qual and keys[0] == keys[1], failures=sorted(failures))
