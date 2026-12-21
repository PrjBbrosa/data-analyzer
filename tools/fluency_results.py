"""Summarize one Windows fluency scenario, supplied in measurement order.

Usage: python tools/fluency_results.py A1.json B1.json B2.json A2.json ...
The status covers paired 23-step waits only. Feedback, UI-message stalls and
regressions have independent verdicts. Continuous motion needs a separate probe.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from statistics import median

_ACTIONS = {
    "view": (1, 2, 3, 4, 5, 6), "checkbox": (7, 8, 9, 10), "layout": (11, 12),
    "section": (13, 18, 19, 20, 21), "fft": (14, 15), "units": (16, 17),
    "options": (22,), "batch": (23,),
}


def _number(x):
    return type(x) in (int, float) and math.isfinite(x) and x >= 0


def _error(run):
    if run.get("status") != "ok":
        return f"status={run.get('status')}"
    if run.get("error"):
        return "driver error"
    if type(run.get("exit_code")) is not int or run["exit_code"] != 0:
        return f"exit_code={run.get('exit_code')}"
    if run.get("clock") != "perf_counter":
        return "missing or wrong clock"
    steps = run.get("steps")
    if not isinstance(steps, list) or len(steps) != 23:
        return "expected 23 steps"
    for n, s in enumerate(steps, 1):
        if not isinstance(s, dict) or type(s.get("step")) is not int or s["step"] != n:
            return f"wrong step at {n}"
        if s.get("clock") != run["clock"] or s.get("valid") is not True:
            return f"missing confirmation or wrong clock at {n}"
        if s.get("timeouts") or not _number(s.get("ms")) or not 0 < s["ms"] <= 10000:
            return f"invalid time or timeout at {n}"
        first = s.get("first_ms")
        if first is not None and (not _number(first) or first > s["ms"]):
            return f"invalid first feedback at {n}"
        if not isinstance(s.get("ping_ms"), list) or not all(map(_number, s["ping_ms"])):
            return f"invalid ping data at {n}"
    return None


def _stats(values):
    ordered = sorted(x for x in values if x is not None)
    n = len(ordered)
    return {
        "n": n,
        "median_ms": median(ordered) if n else None,
        "max_ms": ordered[-1] if n else None,
        "p95_ms": ordered[math.ceil(0.95 * n) - 1] if n >= 20 else None,
    }


def _variant(rows):
    totals = [sum(s["ms"] for s in row) for row in rows]
    pings = [[p for s in row for p in s["ping_ms"]] for row in rows]
    stalls = [sum(p > 100 for p in row) for row in pings]
    actions = {}
    for name, indices in _ACTIONS.items():
        steps = [row[i - 1] for row in rows for i in indices]
        actions[name] = {
            **_stats(s["ms"] for s in steps),
            "feedback": _stats(s.get("first_ms") for s in steps),
        }
    return {
        **_stats(totals), "totals_ms": totals, "by_action": actions,
        "by_step": {str(i): _stats(s["ms"] for s in col)
                    for i, col in enumerate(zip(*rows), 1)},
        "over_100": stalls, "median_over_100": median(stalls) if rows else None,
        "over_250": [sum(p > 250 for p in row) for row in pings],
        "max_ping_ms": max((p for row in pings for p in row), default=None),
    }


def _same_scene(a, b):
    return all(a.get(key) == b.get(key) for key in ("project", "dpi", "box", "case"))


def _external_observations(runs):
    """Compare visible changes only. A missing frame never counts as zero."""
    groups = {}
    for run in runs:
        if run.get("case") == "full" and type(run.get("pair")) is int:
            groups.setdefault(run["pair"], []).append(run)
    for pair, rows in groups.items():
        if len(rows) != 2 or {r.get("variant") for r in rows} != {"A", "B"}:
            continue
        a, b = sorted(rows, key=lambda r: r["variant"])
        if not a.get("project") or not _same_scene(a, b):
            continue
        if any(r.get("status") != "unverified" or r.get("exit_code") != 0
               or r.get("error") or r.get("clock") != "perf_counter"
               or [s.get("step") for s in r.get("steps", [])] != list(range(1, 24))
               for r in rows):
            continue
        comparable = [(x, y) for x, y in zip(a["steps"], b["steps"])
                      if all(s.get("clock") == "perf_counter" and not s.get("timeouts")
                             and _number(s.get("ms")) and 0 < s["ms"] <= 10000
                             for s in (x, y))]
        if comparable:
            yield {"pair": pair, "steps": [x["step"] for x, _ in comparable],
                   "A_ms": sum(x["ms"] for x, _ in comparable),
                   "B_ms": sum(y["ms"] for _, y in comparable)}


def summarize(runs: list[dict]) -> dict:
    """Exclude both sides of a broken pair and preserve its failure evidence."""
    issues, seen, grouped = [], set(), {}
    failed = False
    previous = None
    for run in runs:
        rid, pair = run.get("run_id"), run.get("pair")
        error = _error(run)
        if (not isinstance(rid, str) or not rid or rid in seen
                or type(pair) is not int or run.get("variant") not in ("A", "B")):
            error = "invalid or duplicate identity"
        if isinstance(rid, str):
            seen.add(rid)
        if error:
            issues.append({"run_id": rid, "reason": error})
            if run.get("status") != "unverified" or run.get("exit_code") not in (0, None):
                failed = True
        if type(pair) is int:
            if pair in grouped and previous != pair:
                issues.append({"pair": pair, "reason": "nonconsecutive pair"})
                grouped[pair].append(None)
            grouped.setdefault(pair, []).append(None if error else run)
        previous = pair

    pairs, a_rows, b_rows = [], [], []
    for index, (number, group) in enumerate(grouped.items()):
        if None in group:
            continue
        expected = "BA" if index % 2 else "AB"
        if "".join(r["variant"] for r in group) != expected:
            issues.append({"pair": number, "reason": f"expected {expected}"})
            continue
        a, b = sorted(group, key=lambda r: r["variant"])
        if not _same_scene(a, b):
            issues.append({"pair": number, "reason": "scene or display mismatch"})
            continue
        a_rows.append(a["steps"])
        b_rows.append(b["steps"])
        pairs.append({
            "pair": number, "A": a["run_id"], "B": b["run_id"],
            "saved_ms": sum(x["ms"] - y["ms"] for x, y in zip(a["steps"], b["steps"])),
        })

    a, b = _variant(a_rows), _variant(b_rows)
    enough = len(pairs) >= 10 and not issues
    verdict = "passed" if enough else "unverified"
    status = "failed" if failed else verdict
    feedback = ping = regression = verdict
    pct = None
    if pairs:
        pct = 100 * (1 - b["median_ms"] / a["median_ms"])
        if enough and 2 * b["median_ms"] > a["median_ms"]:
            status = "failed"
        if any(b["over_250"]):
            ping = "failed"
        elif any(not s["ping_ms"] for row in a_rows + b_rows for s in row):
            ping = "unverified"
        elif enough and 2 * b["median_over_100"] > a["median_over_100"]:
            ping = "failed"
        for name, new in b["by_action"].items():
            old = a["by_action"][name]
            first = new["feedback"]["p95_ms"]
            if enough and first is not None and first > 100:
                feedback = "failed"
            elif first is None or new["feedback"]["n"] != new["n"]:
                if feedback != "failed":
                    feedback = "unverified"
            key = "p95_ms" if new["p95_ms"] is not None else "median_ms"
            if enough and new[key] > max(old[key] * 1.1, old[key] + 30):
                regression = "failed"
    return {
        "status": status, "feedback_status": feedback, "ping_status": ping,
        "regression_status": regression, "improvement_pct": pct,
        "pairs": pairs, "issues": issues, "A": a, "B": b,
        "external_observations": list(_external_observations(runs)),
    }


def summarize_resize(runs):
    """Keep the raw per-round evidence independent of the 23-step verdict."""
    groups = {}
    issues = []
    for run in runs:
        drag = run.get("drag", {})
        if (not drag.get("valid") or run.get("exit_code") != 0
                or run.get("error") or run.get("clock") != "perf_counter"):
            issues.append(dict(run_id=run.get("run_id"), reasons=drag.get("reasons"),
                               error=run.get("error"), exit_code=run.get("exit_code")))
            continue
        scene = {key: run.get(key) for key in ("variant", "case", "project", "theme", "exe")}
        for key in ("edge", "distance", "steps", "hz", "hold", "tail", "return_to_start",
                    "escape", "dpi", "before", "capture_box"):
            scene[key] = drag[key]
        group = groups.setdefault(json.dumps(scene), dict(scene=scene, rounds=[]))
        timing = drag["capture_box"] is None
        group["rounds"].append(dict(
            run_id=run["run_id"], pair=run.get("pair"), changes=drag["changes"],
            timing=drag["summary"] if timing else None,
            interval_p95_ms=drag["summary"]["size_interval"]["p95_ms"] if timing else None,
            ping_p95_ms=drag["summary"]["ping"]["p95_ms"] if timing else None,
            sample_max_ms=drag.get("sample_gap", {}).get("max_ms"),
        ))
    for group in groups.values():
        group["medians"] = {}
        for key in ("changes", "interval_p95_ms", "ping_p95_ms", "sample_max_ms"):
            values = [row[key] for row in group["rounds"]]
            group["medians"][key] = None if None in values else median(values)
    return dict(status="unverified", groups=list(groups.values()), issues=issues)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path)
    paths = parser.parse_args().paths
    runs = [json.loads(p.read_text(encoding="utf-8-sig")) for p in paths]
    resize = [r.get("case") in ("resize", "resize-empty", "resize-fft") for r in runs]
    if any(resize) and not all(resize):
        parser.error("Summarize resize and 23-step runs separately")
    results = summarize_resize(runs) if all(resize) else summarize(runs)
    print(json.dumps(results, indent=2, allow_nan=False))
