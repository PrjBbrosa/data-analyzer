"""Compile the portable launcher core and check it against the Python contract."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

from mf4_analyzer import theme_choice
from mf4_analyzer.startup_launch_policy import PASSTHROUGH_FLAGS, should_present_native_panel
from mf4_analyzer.startup_visual_contract import tip_batch_for_date, tip_index_for_elapsed

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "native" / "startup_launcher"
SOURCES = [
    CORE / "tests" / "test_core.cc",
    CORE / "tip_clock.cc",
    CORE / "json_value.cc",
    CORE / "protocol.cc",
    CORE / "session_machine.cc",
    CORE / "launch_dispatch.cc",
]


def _portable_compiler(tmp_path: Path) -> str | None:
    """First of clang++, g++, c++ that can compile an empty program."""

    source = tmp_path / "empty.cc"
    source.write_text("int main(){return 0;}\n", encoding="utf-8")
    binary = tmp_path / "empty_probe"
    for name in ("clang++", "g++", "c++"):
        compiler = shutil.which(name)
        if compiler is None:
            continue
        probe = subprocess.run(
            [compiler, "-std=c++17", str(source), "-o", str(binary)],
            cwd=tmp_path,
            text=True,
            capture_output=True,
            check=False,
        )
        if probe.returncode == 0 and binary.is_file():
            return compiler
    return None


def test_native_core_matches_python_tip_and_dispatch(tmp_path, monkeypatch):
    compiler = _portable_compiler(tmp_path)
    if compiler is None:
        pytest.skip("no portable C++ compiler can build an empty program")
    tips = []
    for initial, elapsed in (
        (0, 0),
        (0, 4999),
        (0, 5000),
        (0, 9999),
        (0, 10000),
        (0, 12000),
        (19, 5000),
        (3, 26000),
    ):
        tips.append(
            {
                "initial": initial,
                "elapsed": elapsed,
                "expect": tip_index_for_elapsed(initial, elapsed),
            }
        )
    batches = []
    # Two leap cycles around a new year, plus the 2000 and 2100 century rules.
    for first, days in ((date(2024, 1, 1), 1500), (date(2000, 2, 20), 20), (date(2100, 2, 20), 20)):
        for offset in range(days):
            day = first + timedelta(days=offset)
            batches.append(
                {
                    "year": day.year,
                    "month": day.month,
                    "day": day.day,
                    "count": 4,
                    "expect": tip_batch_for_date(day, batch_count=4),
                }
            )
    panel_inputs = [
        ([], {}),
        (["--help"], {}),
        (["-h"], {}),
        (["data.mf4"], {}),
        ([], {"TRACELAB_STARTUP_SPLASH": "0", "TRACELAB_STARTUP_BACKEND": "native"}),
        ([], {"TRACELAB_STARTUP_BACKEND": "qt"}),
        ([], {"TRACELAB_STARTUP_BACKEND": "none"}),
        ([], {"TRACELAB_STARTUP_BACKEND": "native"}),
        (["--not-a-real-option"], {"TRACELAB_STARTUP_BACKEND": "native"}),
        ([], {"QT_QPA_PLATFORM": "offscreen"}),
        ([], {"TRACELAB_LAYOUT_PROBE": "1"}),
        (["--startup-splash-child", "x"], {}),
        (["file.mf4", "--help"], {}),
        ([], {"TRACELAB_STARTUP_SPLASH": "0\n"}),
        ([], {"TRACELAB_STARTUP_SPLASH": " 1 "}),
        ([], {"tracelab_startup_splash": "0"}),
        ([], {"TRACELAB_STARTUP_SPLASH": "1", "tracelab_startup_splash": "0"}),
    ]
    for flag in PASSTHROUGH_FLAGS:
        panel_inputs.append(([flag], {}))
    panels = []
    for argv, env in panel_inputs:
        panels.append(
            {
                "argv": argv,
                "env": env,
                "expect": should_present_native_panel(list(argv), dict(env)),
            }
        )
    themes = []
    monkeypatch.setattr(theme_choice, "_startup", None)
    for override in (None, "", "graphite", "precision_light", "nope", " graphite "):
        for saved in ("", "graphite", "precision_light", "nope"):
            monkeypatch.delenv(theme_choice.ENV_VAR, raising=False)
            if override is not None:
                monkeypatch.setenv(theme_choice.ENV_VAR, override)
            theme_choice.select_theme(saved)
            themes.append(
                {
                    "env": {} if override is None else {theme_choice.ENV_VAR: override},
                    "saved": saved,
                    "expect": theme_choice.startup_theme_name(),
                }
            )
    fixture = tmp_path / "fixture.json"
    fixture.write_text(
        json.dumps({"tips": tips, "batches": batches, "panels": panels, "themes": themes}),
        encoding="utf-8",
    )
    binary = tmp_path / "launcher_core_test"
    compile_cmd = [
        compiler,
        "-std=c++17",
        "-I",
        str(CORE),
        "-o",
        str(binary),
        *[str(path) for path in SOURCES],
    ]
    compiled = subprocess.run(compile_cmd, cwd=ROOT, text=True, capture_output=True, check=False)
    assert compiled.returncode == 0, compiled.stderr
    ran = subprocess.run(
        [str(binary), str(fixture)],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    assert ran.returncode == 0, ran.stderr
    assert "ok" in ran.stdout
