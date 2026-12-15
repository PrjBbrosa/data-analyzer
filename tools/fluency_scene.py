"""Create the seven-channel Windows fluency fixture, without opening Qt.

Run once per comparison: python tools/fluency_scene.py DIR
Share the generated pair between builds. The project uses a relative link
first and records the generating directory as the normal absolute fallback.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np


_FS = 10_000
_COUNT = 100_000
_CHANNELS = [f"channel{i}" for i in range(7)]
_KEYS = [["f0", name] for name in _CHANNELS]


def _write_samples(stream):
    time = np.arange(_COUNT) / _FS
    rpm = np.linspace(600, 3000, _COUNT)
    phase = 2 * np.pi * np.cumsum(rpm / 60) / _FS
    rng = np.random.default_rng(7)
    signals = [
        np.sin(order * phase) + 0.12 * np.sin(order * phase * 3)
        + 0.01 * rng.standard_normal(_COUNT)
        for order in range(1, 7)
    ]
    np.savetxt(
        stream, np.column_stack([time, *signals, rpm]),
        header=",".join(["Time", *_CHANNELS]), comments="", delimiter=",", fmt="%.6f",
    )


def _time_view(index, view_id, channels, xlim):
    return {
        "name": f"View {index}", "tab_color": "#2d7ff9", "view_id": view_id,
        "attached_file_ids": ["f0"], "checked": _KEYS[:channels],
        "plot_mode": "subplot", "cursor_mode": "single", "xlim": xlim,
        "axis_opts": {
            "range_filter": {"enabled": False, "start": 0, "end": (_COUNT - 1) / _FS},
            "x_axis": {"mode": "time", "resolver": None, "fid": None, "channel": None, "label": ""},
            "tick_density": {"x": 20, "y": 15},
        },
        "time_filter": {
            "enabled": False, "show_original": True, "show_filtered": True,
            "spec": {"kind": "low", "order": 4, "cutoff": 100.0,
                     "cutoff_lo": 100.0, "cutoff_hi": 2000.0},
        },
    }


def _analysis_view(view_id, scope_id, params, **sources):
    pane = {
        **sources, "cursor_mode": "off", "viewport_origin": {"x": "auto", "y": "auto"},
        "pinned_cursors": {
            "payload_version": 1, "scope_id": scope_id, "next_ordinal": 1, "records": [],
        },
    }
    return {"active": 0, "views": [{
        "schema": 12, "name": "View 1", "tab_color": "#2d7ff9", "view_id": view_id,
        "attached_file_ids": ["f0"], "panes": [pane], "params": params,
        "compare": {"x_linked": True, "levels_locked": True}, "preset_baseline": None,
    }]}


def _project(csv_path):
    # Pin the benchmark's input parameters and IDs independently of the current
    # application defaults. Persist only intent, never cached analysis results.
    spectral = {"window": "hanning", "nfft": None, "nfft_mode": "auto"}
    axes = {"x_auto": True, "x_min": 0.0, "x_max": 0.0,
            "y_auto": True, "y_min": 0.0, "y_max": 0.0}
    amplitude = {"db_reference_mode": "auto", "db_reference": 1.0, "weighting": "None"}
    heatmap = {
        **spectral, **axes, **amplitude, "fs": float(_FS),
        "nfft_preview": 4096, "nfft_effective": None, "z_auto": False,
    }
    return {
        "schema_version": 4, "active_file": "f0", "current_mode": "time",
        "files": [{
            "fid": "f0", "path_abs": str(csv_path), "path_rel": csv_path.name,
            "fs": float(_FS), "time_source": "column", "time_axis_provenance": None,
            "dbc_refs": [], "channel_order": _CHANNELS,
        }],
        "views": [
            _time_view(1, "0a5208c3-7994-4d8a-aaa0-d96eff141044", 7, [0, (_COUNT - 1) / _FS]),
            _time_view(2, "3a285258-2d66-4b05-a422-a77275c59e06", 3, [2, 5]),
        ],
        "view_manager": {"active": 0, "split_pairs": {}},
        "analysis_views": {
            "fft": _analysis_view(
                "94cb0d2d-2ab8-4628-8e8b-5b2afacaf11e",
                "0e3d69f1-7516-4881-8035-d08ec5db56fa",
                {**spectral, **axes, **amplitude, "t_win_s": 1.5, "nfft_effective": None,
                 "avg_mode": "单帧", "avg_overlap": 50, "overlap": 0.5,
                 "autoscale": True, "remark": False, "amp_y": "Linear"},
                sources=_KEYS[:4],
            ),
            "fft_time": _analysis_view(
                "1f7cf855-987a-4589-ac48-711918874b42",
                "ac23a10f-9ed5-451f-9e6a-0bfef3db5062",
                {**heatmap, "t_win_s": 1.5, "overlap": 0.8, "remove_mean": True,
                 "signal": None, "amplitude_mode": "amplitude_db", "freq_auto": True,
                 "freq_min": 0.0, "freq_max": 0.0, "dynamic": "70 dB",
                 "cmap": "tracelab.head-style.v1", "z_floor": -70.0, "z_ceiling": -20.0},
                sources=_KEYS[:1],
            ),
            "frf": _analysis_view(
                "fb0e3f6b-1d3c-48b1-a22d-110af5e33833",
                "353f954c-c02c-4e4d-b83a-beb7a9fb74af",
                {**spectral, "estimator": "h1", "t_win_s": 2.0, "overlap": 0.5,
                 "periodic_window": True, "detrend": "constant", "align_then_compute": False,
                 "magnitude_scale": "db", "frequency_scale": "log", "phase_mode": "unwrapped",
                 "coherence_threshold": 0.8, "fade_low_coherence": True},
                sources=[], input_source=_KEYS[0], output_source=_KEYS[1],
            ),
            "order": _analysis_view(
                "69f54843-b9ed-4ff6-9cf3-d33e3cebb6c6",
                "80cbbcbb-fa6f-42ae-9a89-4596f2c11140",
                {**heatmap, "max_order": 20, "order_res": 0.1, "time_res": 0.05,
                 "rpm_factor": 1.0, "rpm_mode": "channel", "manual_rpm": 1000.0,
                 "samples_per_rev": 256, "amplitude_mode": "Amplitude dB", "y_max": 20.0,
                 "z_floor": -50.0, "z_ceiling": -10.0},
                sources=_KEYS[:1], rpm_source=_KEYS[6],
            ),
        },
        "filter": None,
    }


def generate_scene(directory: str | Path) -> dict[str, str]:
    """Write both inputs exclusively and return their SHA-256 digests."""
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    csv = directory / "ramp.csv"
    project = directory / "ramp.tlproj"
    created = []
    complete = False
    try:
        with csv.open("x", encoding="ascii", newline="") as data:
            created.append(csv)
            with project.open("x", encoding="utf-8", newline="") as document:
                created.append(project)
                _write_samples(data)
                json.dump(_project(csv), document, ensure_ascii=False)
        complete = True
    finally:
        if not complete:
            for path in created:
                path.unlink(missing_ok=True)
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in created}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, metavar="DIR")
    args = parser.parse_args()
    try:
        hashes = generate_scene(args.directory)
    except OSError as error:
        parser.error(str(error))
    print(json.dumps(hashes, sort_keys=True))


if __name__ == "__main__":
    main()
