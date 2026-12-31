"""Graphite display mapping for data colors (spec §3.4, plan T6b)."""
from __future__ import annotations

import itertools
import json
import math
import os
from pathlib import Path
import random
import subprocess
import sys

import pytest

from mf4_analyzer._palette import FILE_PALETTES
from mf4_analyzer.data_display_color import (
    display_color, file_palette_pairs, oklab, parse_hex,
)
from scripts.report_graphite_data_colors import (
    PLOT_BG, all_defaults, build_report, contrast, distance, palette_metrics,
)

REPO = Path(__file__).resolve().parents[1]


def _sample(n=400, seed=7):
    rng = random.Random(seed)
    return [f"#{rng.randrange(1 << 24):06x}" for _ in range(n)]


def test_precision_light_is_the_identity_even_for_odd_inputs():
    for color in [*all_defaults(), "#2563EB", "#abc", "red", "", "not a color"]:
        assert display_color("precision_light", color) is color


def test_graphite_returns_lowercase_hex_and_keeps_non_hex_inputs():
    assert display_color("graphite", "#2563EB") == display_color("graphite", "#2563eb")
    assert display_color("graphite", "#abc") == display_color("graphite", "#aabbcc")
    for value in ("red", "", "#12345", "rgb(1,2,3)"):
        assert display_color("graphite", value) == value
    for color in _sample():
        assert parse_hex(display_color("graphite", color)) is not None


def test_unknown_theme_raises():
    with pytest.raises(ValueError):
        display_color("graphite-v2", "#2563eb")


def test_cache_is_isolated_per_theme():
    color = "#2563eb"
    dark = display_color("graphite", color)
    assert display_color("precision_light", color) == color != dark
    assert display_color("graphite", color) == dark


def test_lightness_is_monotone_and_greys_stay_neutral_and_ordered():
    shown = [display_color("graphite", g) for g in ("#000000", "#555555", "#888888", "#ffffff")]
    lightness = [oklab(parse_hex(c))[0] for c in shown]
    assert lightness == sorted(lightness) and len(set(shown)) == 4
    for color in shown:
        r, g, b = parse_hex(color)
        assert r == g == b
    pairs = itertools.combinations(_sample(150), 2)
    for a, b in pairs:
        la, lb = oklab(parse_hex(a))[0], oklab(parse_hex(b))[0]
        sa, sb = (oklab(parse_hex(display_color("graphite", c)))[0] for c in (a, b))
        if la + 1e-3 < lb:
            assert sa <= sb + 2e-3, (a, b)


def test_hue_is_kept_for_saturated_colors():
    for color in all_defaults():
        _, a, b = oklab(parse_hex(color))
        if math.hypot(a, b) < 0.08:
            continue
        _, a2, b2 = oklab(parse_hex(display_color("graphite", color)))
        delta = abs(math.atan2(b, a) - math.atan2(b2, a2))
        assert min(delta, 2 * math.pi - delta) < 0.12, color


def test_old_hard_clip_collision_is_gone():
    assert display_color("graphite", "#8B5CF6") != display_color("graphite", "#6D28D9")


def test_default_colors_never_merge_and_read_on_the_plot():
    report = build_report()
    assert report["merges"] == []
    assert report["weakest_contrast"][0] >= 4.5
    # T7 captures the formerly close colors on real plots. Keep the
    # calibrated defaults above the numeric screening line.
    assert report["near"] == [], report["near"]
    for palette in FILE_PALETTES:
        assert len({display_color("graphite", color, file_palette_default=True)
                    for color in palette}) == len(set(palette))


def test_palette_calibration_requires_explicit_provenance():
    color = "#1064b1"
    assert display_color("graphite", color, file_palette_default=True) == "#67acf9"
    assert display_color("graphite", color) == "#64aeff"
    assert display_color("precision_light", color, file_palette_default=True) is color


def test_file_palette_search_reproduces_the_installed_defaults():
    from scripts.search_file_palettes import search

    pairs = search()
    assert len(pairs) == len(FILE_PALETTES) == 5
    for row, palette in zip(pairs, FILE_PALETTES):
        assert len(row) == len(palette) == 8
        assert [light for light, _ in row] == palette
        assert tuple(row) == file_palette_pairs(tuple(palette))[:8]


def test_default_palette_meets_ui_polish_targets():
    assert FILE_PALETTES[0][:3] == ["#1064b1", "#cd771e", "#26a681"]
    assert FILE_PALETTES[1][:3] == ["#832f73", "#4e5d0a", "#a878c5"]
    metrics = palette_metrics()
    # Validate the scale and simulation against the approved six-color example.
    six = metrics["precision_light"]["first_three"]["1+2"]
    assert round(100 * six["normal"][0], 1) == 19.6
    assert round(100 * six["cvd"][0], 1) == 10.3
    for theme in ("precision_light", "graphite"):
        data = metrics[theme]
        assert len(data["first_three"]) == 10  # Report all pairs, including best-effort files 3–5.
        assert data["first_three"]["1+2"]["normal"][0] >= .15
        assert data["first_three"]["1+2"]["cvd"][0] >= .08
        assert min(data["first_eight"])[0] >= .10
    assert metrics["precision_light"]["contrast"]["#ffffff"][0] >= 3


def test_paired_palette_keeps_50_slots_distinct_in_both_themes():
    palettes = []
    for original in FILE_PALETTES:
        pairs = file_palette_pairs(tuple(original))
        light, dark = zip(*pairs)
        palettes.append((light, dark))
        for palette in (light, dark):
            assert len(palette) == len(set(palette)) == 128
            assert min(distance(a, b) for a, b in itertools.combinations(palette[:50], 2)) >= 0.045
        assert min(contrast(color, "#ffffff") for color in light[len(original):]) >= 4.5
        for background in (PLOT_BG, "#2d2e31"):
            assert min(contrast(color, background) for color in dark) >= 4.5

        # All default and extension slots use matching hues.
        for light_color, dark_color in pairs:
            _, a1, b1 = oklab(parse_hex(light_color))
            _, a2, b2 = oklab(parse_hex(dark_color))
            delta = abs(math.atan2(b1, a1) - math.atan2(b2, a2))
            assert min(delta, 2 * math.pi - delta) < 0.07

    for theme in (0, 1):
        for column in zip(*(palette[theme][8:50] for palette in palettes)):
            assert len(set(column)) == len(FILE_PALETTES)


def test_module_is_gui_neutral():
    code = ("import sys, json; import mf4_analyzer.data_display_color;"
            "print(json.dumps(sorted(m for m in sys.modules if m.startswith(('PyQt5','mf4_analyzer.ui')))))")
    env = dict(os.environ, PYTHONPATH=str(REPO))
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO, env=env,
                         capture_output=True, text=True, check=True, timeout=60)
    assert json.loads(out.stdout.strip().splitlines()[-1]) == []
