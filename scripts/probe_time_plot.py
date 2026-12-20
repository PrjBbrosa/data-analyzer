"""Replay the time plot matrix against the checkout on PYTHONPATH.

Run from each tree with the same interpreter and probe/test files. Use
--compare before.json on the second run. A zero exit means the observations
were collected and matched. Read T8 consistency separately: two identical
observations may both expose a pre-existing defect. Do not use these times as
benchmarks: hashing the arrays is synchronous.
"""
from __future__ import annotations

import argparse
from dataclasses import fields, is_dataclass
from functools import wraps
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

import numpy as np
import pytest


CASES = {
    "T1": ["time_plot_baseline::split_speed_sources_and_replacement"],
    "T2": [
        "time_xaxis",
        "main_window_smoke::custom_xaxis_uses_each_sources_unequal_length_x",
        "main_window_smoke::custom_xaxis_axis_title_includes_source_unit",
        "main_window_smoke::custom_xaxis_slots_keep_workspace_order_and_overlay_skips_placeholders",
        "main_window_smoke::custom_xaxis_empty_unit_cohort_does_not_fall_back_to_first_provider",
        "main_window_smoke::exact_source_custom_x_never_substitutes_same_name_provider",
        "native_signal_consumers::equal_length_time_shift_is_not_custom_x_sync",
    ],
    "T3": [
        "wwt_record_only_plot",
        "time_curve_bindings::hidden_record_only_binding_is_skipped_without_issue_or_claim",
        "time_curve_bindings::unclaimed_checked_channel_appends_time_y",
    ],
    "T4": [
        "time_filter_overlay::filter_off_by_default_no_overlay",
        "time_filter_overlay::filtered_trace_appended_and_attenuated",
        "time_filter_overlay::live_uncheck_show_original_hides_without_replot",
        "time_filter_overlay::receive_jittered_mf4_filters_at_its_mean_rate",
        "time_filter_overlay::valid_segment_and_filter_toggle_do_not_keep_a_stale_companion",
        "native_signal_consumers::invalid_thousand_spike_does_not_enter_the_time_filter",
    ],
    "T5": [
        "main_window_smoke::time_plot_uses_inline_diagnostic_when_checked_data_is_empty",
        "main_window_smoke::all_checked_channels_hidden_shows_hint_but_keeps_statistics",
        "main_window_smoke::all_subplots_unchecked_then_rechecked_rebuilds_full_geometry",
        "main_window_smoke::all_custom_x_failures_use_empty_hint_and_card_diagnostic",
        "native_signal_consumers::time_and_custom_x_keep_range_gaps_and_single_points",
    ],
    "T6": [
        "time_view_ownership::reorder_split_keeps_secondary_focus_and_camera",
        "time_view_ownership::split_deletion_preserves_survivors",
        "time_view_ownership::partial_close_transfers_focus_to_fresh_slot",
        "project_session::project_roundtrip_restores_pinned_cursors",
        "project_session::project_roundtrip_restores_time_filter_state",
        "time_section_entry::entry_drops_replaced_view_even_with_same_id",
    ],
    "T7": [
        "time_plot_baseline::progress_during_assembly_cannot_clear_new_token_or_lose_last_view",
        "view_switch_reentrancy::last_switch_wins_when_several_land_in_one_render",
        "view_switch_reentrancy::closing_the_window_drops_a_parked_switch",
        "time_section_entry::entry_progress_and_plot_side_effects",
        "time_section_entry::rapid_section_entry_coalesces_and_drops_hidden_target",
    ],
    "T9": [
        "side_by_side_section_switch::split_time_reuses_both_and_only_rebuilds_changed_side",
        "side_by_side_section_switch::old_request_cannot_unfreeze_next_page",
    ],
    "T10": [
        "pg_timedomain_canvas::imported_can_holds_never_get_measured_cursor_rings",
        "pg_timedomain_canvas::computed_curves_keep_pin_values_without_measured_rings",
        "native_signal_consumers::sample_point_flag_marks_only_native_raw_rows",
        "native_signal_consumers::custom_x_native_rows_never_draw_sample_points",
        "time_plot_sample_truth",
    ],
}


def normalize(value):
    """Keep identities, order and dtype. Ignore NaN payload bits, never positions."""
    if isinstance(value, np.ndarray):
        array = np.ascontiguousarray(value)
        if array.dtype.hasobject:
            raise TypeError("object arrays are not byte-comparable")
        if array.dtype.kind == "f" and np.isnan(array).any():
            array = array.copy()
            array[np.isnan(array)] = np.nan
        return {"dtype": array.dtype.str, "shape": list(array.shape),
                "sha256": hashlib.sha256(array.tobytes()).hexdigest()}
    if hasattr(value, "record_indices") and hasattr(value, "display_x"):
        binding = {key: getattr(value, key) for key in (
            "source_fid", "channel", "display_time", "display_x", "display_y",
            "record_indices", "_input_indices", "point_marker", "has_break", "acquisition_time",
        )}
        binding["validity"] = getattr(value.series, "validity", None)
        return normalize(binding)
    if is_dataclass(value):
        return {f.name: normalize(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, dict):
        return {k: normalize(v) for k, v in value.items()}
    if isinstance(value, set):
        return normalize(sorted(value))
    if isinstance(value, (tuple, list)):
        return [normalize(v) for v in value]
    if isinstance(value, np.generic):
        return value.item()
    return value


def differences(before, after, path=""):
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(before.keys() | after.keys()):
            child = f"{path}/{key}"
            if key in before and key in after:
                yield from differences(before[key], after[key], child)
            else:
                yield child
    elif isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        for idx, pair in enumerate(zip(before, after)):
            yield from differences(*pair, f"{path}/{idx}")
    elif type(before) is not type(after) or before != after:
        yield path


class Recorder:
    def __init__(self):
        self.results = {}
        self.passed = set()

    def pytest_runtest_logreport(self, report):
        if report.when == "call" and report.passed:
            self.passed.add(report.nodeid)
            for label, observation in report.user_properties:
                if label == "T10":
                    self.results[report.nodeid].append({"sampling": normalize(observation)})

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_runtest_protocol(self, item):
        from mf4_analyzer.signal import filters
        from mf4_analyzer.ui.main_window import MainWindow
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

        trace = self.results[item.nodeid] = []

        def observe(owner, name):
            original = getattr(owner, name)

            @wraps(original)
            def record(*args, **kwargs):
                event = {"call": name}
                trace.append(event)
                if name == "apply":
                    event["input"] = normalize((args, kwargs))
                if name == "_begin_compute_progress":
                    event["pump"] = kwargs.get("process_events", True)
                result = original(*args, **kwargs)
                if name == "_build_time_plot_data":
                    event["result"] = normalize(result)
                elif name == "try_apply_selection_delta":
                    event["applied"] = result["applied"]
                elif name == "plot_channels":
                    event["xlabel"] = kwargs.get("xlabel")
                    event["cursor"] = normalize(kwargs.get("x_axis_context"))
                return result

            patch.setattr(owner, name, record)

        with pytest.MonkeyPatch.context() as patch:
            for method in ("_begin_compute_progress", "_finish_compute_progress",
                           "_build_time_plot_data"):
                observe(MainWindow, method)
            for method in ("try_apply_selection_delta", "plot_channels", "settle_view_restore"):
                observe(TimeDomainCanvasPG, method)
            observe(filters, "apply")
            return (yield)


def collect():
    import mf4_analyzer

    if Path(mf4_analyzer.__file__).resolve().parent != Path("mf4_analyzer").resolve():
        raise RuntimeError("PYTHONPATH does not point to the measured tree")
    nodes = {}
    for scenario, cases in CASES.items():
        for case in cases:
            file, sep, test = case.partition("::")
            node = f"tests/ui/test_{file}.py" + (f"::test_{test}" if sep else "")
            nodes[node] = scenario
    recorder = Recorder()
    status = pytest.main(["-q", "--tb=short", *nodes], plugins=[recorder])
    if status or recorder.passed != recorder.results.keys():
        raise RuntimeError(f"incomplete matrix, pytest exit {status}")
    scenarios = {key: {} for key in CASES}
    for node, trace in recorder.results.items():
        case = node.split("[")[0]
        group = nodes.get(case) or nodes[case.split("::")[0]]
        scenarios[group][node] = trace
    if any(not any(group.values()) for group in scenarios.values()):
        raise RuntimeError("empty scenario")
    observed = {event["sampling"]["case"] for trace in scenarios["T10"].values()
                for event in trace if "sampling" in event}
    if observed != {"computed_shift", "custom_statistics"}:
        raise RuntimeError(f"missing T10 observations: {observed}")
    return scenarios


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json-out", type=Path, required=True)
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        scenarios = collect()
        import mf4_analyzer
        from PyQt5.QtWidgets import QApplication
        data = {"module": mf4_analyzer.__file__, "platform": QApplication.platformName(),
                "interpreter": sys.executable, "scenarios": scenarios}
        args.json_out.write_text(json.dumps(data, allow_nan=False), encoding="utf-8")
        return

    start = time.monotonic()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    with TemporaryDirectory() as tmp:
        data = {}
        for script, options in ((Path(__file__), ["--worker"]),
                                (Path(__file__).with_name("probe_time_axis_consistency.py"), [])):
            out = Path(tmp) / (script.stem + ".json")
            subprocess.run([sys.executable, str(script), *options, "--json-out", str(out)],
                           timeout=180, check=True)
            part = json.loads(out.read_text(encoding="utf-8"))
            if not part["scenarios"]:
                raise RuntimeError(f"empty {script.name} output")
            if not data:
                data = part
            else:
                data["scenarios"]["T8"] = part["scenarios"]
                data["axis_metadata"] = part["metadata"]
    data["axis_violations"] = {
        case: {frame: obs["violations"] for frame, obs in details["frames"].items()
               if obs and obs["violations"]}
        for case, details in data["scenarios"]["T8"].items()
        if any(obs and obs["violations"] for obs in details["frames"].values())
    }
    data["sampling"] = [event["sampling"] for trace in data["scenarios"]["T10"].values()
                        for event in trace if "sampling" in event]
    print("T8 issues", data["axis_violations"])
    print("T10 observations", data["sampling"])
    data["elapsed_s"] = time.monotonic() - start
    if args.compare:
        baseline = json.loads(args.compare.read_text(encoding="utf-8"))
        data["differences"] = list(differences(baseline["scenarios"], data["scenarios"]))
        if data["platform"] != baseline["platform"]:
            data["differences"].append("/platform")
    args.json_out.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False),
                             encoding="utf-8")
    if data.get("differences"):
        raise SystemExit(f"observations differ: {data['differences'][:10]}")
    print(f"Collected T1–T10 in {data['elapsed_s']:.2f}s. Inspect T8 and T10 for baseline defects.")


if __name__ == "__main__":
    main()
