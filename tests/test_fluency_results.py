"""Offline validation of the 23-step paired Windows foreground measurements."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from tools.fluency_results import summarize


def _runs(pairs=10, candidate=100):
    return [
        {
            "run_id": f"{pair}-{variant}", "pair": pair, "variant": variant,
            "clock": "perf_counter", "status": "ok", "exit_code": 0,
            "steps": [
                {"step": step, "ms": 200 if variant == "A" else candidate,
                 "valid": True, "clock": "perf_counter", "first_ms": 42,
                 "ping_ms": [1, 2]}
                for step in range(1, 24)
            ],
        }
        for pair in range(1, pairs + 1)
        for variant in ("AB" if pair % 2 else "BA")
    ]


def test_pair_medians_are_medians_of_complete_totals():
    runs = _runs()
    # Every B run pays 46 ms on a different step. Sum-of-medians hides it.
    for row in runs:
        if row["variant"] == "B":
            row["steps"][row["pair"]]["ms"] += 46
    report = summarize(runs)
    assert report["B"]["median_ms"] == 2346
    assert report["improvement_pct"] == pytest.approx(49)
    assert report["status"] == "failed"
    boundary = summarize(_runs())
    assert boundary["status"] == "passed"
    assert boundary["improvement_pct"] == 50
    assert boundary["feedback_status"] == "unverified"  # only 10 of each dialog


@pytest.mark.parametrize("bad", [
    "missing", "duplicate", "order", "clock", "invalid", "crash", "timeout",
    "unverified", "duplicate_run", "wrong_variant", "zero", "nonfinite",
])
def test_invalid_pair_cannot_pass(bad):
    runs = _runs()
    row = runs[1]
    steps = row["steps"]
    if bad == "missing":
        steps.pop()
    elif bad == "duplicate":
        steps[2]["step"] = 2
    elif bad == "order":
        steps.reverse()
    elif bad == "clock":
        steps[1]["clock"] = "other"
    elif bad == "invalid":
        steps[13]["valid"] = False
    elif bad == "crash":
        row["exit_code"] = 3221225477
    elif bad == "timeout":
        steps[1]["ms"] = 10500
    elif bad == "unverified":
        row["status"] = "unverified"
    elif bad == "duplicate_run":
        row["run_id"] = runs[0]["run_id"]
    elif bad == "wrong_variant":
        row["variant"] = "A"
    else:
        steps[0]["ms"] = 0 if bad == "zero" else float("nan")
    result = summarize(runs)
    assert result["status"] != "passed"
    assert result["issues"]
    assert len(result["pairs"]) == 9
    if bad in ("crash", "timeout"):
        assert result["status"] == "failed"


def test_feedback_regression_and_ping_are_separate_gates():
    runs = _runs(20, candidate=80)
    for row in runs:
        if row["variant"] == "B":
            row["steps"][21].update(ms=235, first_ms=110, ping_ms=[100, 251])
    result = summarize(runs)
    assert result["status"] == "passed"
    assert result["regression_status"] == "failed"
    assert result["feedback_status"] == "failed"
    assert result["ping_status"] == "failed"
    assert result["B"]["median_over_100"] == 1


def test_nearest_rank_at_20_valid_observations():
    runs = _runs(20, candidate=120)
    b = [r for r in runs if r["variant"] == "B"]
    b[-1]["steps"][-1]["first_ms"] = 110
    assert summarize(runs)["feedback_status"] == "passed"
    b[0]["steps"][-1]["first_ms"] = None
    assert summarize(runs)["feedback_status"] == "unverified"


def test_cli_emits_diagnostics_but_not_a_verdict_for_one_pair(tmp_path):
    paths = []
    for row in _runs(1):
        path = tmp_path / f"{row['run_id']}.json"
        path.write_text(json.dumps(row), encoding="utf-8-sig")
        paths.append(path)
    tool = Path(__file__).parents[1] / "tools" / "fluency_results.py"
    result = json.loads(subprocess.check_output([sys.executable, tool, *paths]))
    assert result["status"] == "unverified"
    assert result["improvement_pct"] == 50


def test_runs_must_form_consecutive_ab_ba_pairs():
    runs = _runs()
    # Grouping by pair number alone would hide an interleaved measurement.
    runs[1], runs[2] = runs[2], runs[1]
    assert summarize(runs)["status"] == "unverified"


def test_ping_threshold_is_strict_and_missing_samples_cannot_mask_stalls():
    runs = _runs()
    for row in runs:
        row["steps"][0]["ping_ms"] = [110, 110] if row["variant"] == "A" else [250]
    assert summarize(runs)["ping_status"] == "passed"
    runs[0]["steps"][0]["ping_ms"] = []
    assert summarize(runs)["ping_status"] == "unverified"
    runs[1]["steps"][0]["ping_ms"] = [251]
    assert summarize(runs)["ping_status"] == "failed"


def test_external_samples_report_diagnostic_times_without_formal_pass():
    runs = _runs(1)
    for row in runs:
        row["status"] = "unverified"
        row["case"] = "full"
        row["project"] = "fixture"
        for step in row["steps"]:
            step["valid"] = False
    runs[1]["steps"][13]["ms"] = None  # unchanged FFT display
    result = summarize(runs)
    assert result["status"] == "unverified"
    assert not result["pairs"]
    comparison = result["external_observations"][0]
    assert comparison["steps"] == [s for s in range(1, 24) if s != 14]
    assert comparison["A_ms"] == 4400 and comparison["B_ms"] == 2200
    assert "improvement_pct" not in comparison
    runs[1]["exit_code"] = 3221225477
    assert not summarize(runs)["external_observations"]


def test_explicit_timeout_cannot_be_counted_even_when_frame_is_visible():
    runs = _runs()
    runs[1]["steps"][0]["timeouts"] = 1
    assert summarize(runs)["status"] == "failed"


@pytest.mark.parametrize("key,new", [
    ("dpi", 144), ("box", [0, 0, 900, 500]), ("project", "other"),
])
def test_different_display_or_project_excludes_pair(key, new):
    runs = _runs(1)
    for run in runs:
        run.update(dpi=192, box=[0, 0, 1800, 1000], project="fixture", case="full")
    runs[1][key] = new
    assert not summarize(runs)["pairs"]
    for run in runs:
        run["status"] = "unverified"
    assert not summarize(runs)["external_observations"]
