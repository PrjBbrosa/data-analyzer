"""Report how graphite displays the default data colors (graphite spec §3.4).

Checks the five file palettes (same file different slots, different files same
slot), the View palette and the axis-group colors: exact merges of different
originals (must be none), and OKLab distances below the 0.04 screening line,
which go to real-image review. The distance is a screening line, not a visual
pass. Also reports the paired file colors in both themes and the minima
for the six-color sets, first eight, first fifty and extensions (§11.4).
Prints a Markdown report; ``--json`` prints the raw rows.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mf4_analyzer._palette import FILE_PALETTES  # noqa: E402
from mf4_analyzer.data_display_color import (  # noqa: E402
    _to_linear, _to_srgb, display_color, file_palette_pairs, oklab, parse_hex,
)
from mf4_analyzer.theme_choice import THEME_LABELS  # noqa: E402

SCREENING_LINE = 0.04
PLOT_BG = "#202124"
PANEL_BG = "#2d2e31"

# Machado et al. (2009), severity 1.0, linear sRGB. The minimum CVD
# distance is the worse of the two simulations, with no intermediate rounding.
_CVD = {
    "protanopia": (
        (.152286, 1.052583, -.204868), (.114503, .786281, .099216), (-.003882, -.048116, 1.051998),
    ),
    "deuteranopia": (
        (.367322, .860646, -.227968), (.280085, .672501, .047413), (-.011820, .042940, .968881),
    ),
}


def vision(color):
    """OKLab coordinates in normal, protanopic and deuteranopic vision."""
    rgb = parse_hex(color)
    linear = tuple(map(_to_linear, rgb))
    yield oklab(rgb)
    for matrix in _CVD.values():
        transformed = [sum(a * b for a, b in zip(row, linear)) for row in matrix]
        yield oklab(tuple(_to_srgb(min(1., max(0., c))) for c in transformed))


def _view_palette():
    from mf4_analyzer.ui.view_state import _PALETTE

    return list(_PALETTE)


def _axis_group_palette():
    from mf4_analyzer.ui.axis_group_palette import _AXIS_GROUP_COLORS

    return list(_AXIS_GROUP_COLORS)


def distance(first: str, second: str) -> float:
    return math.dist(oklab(parse_hex(first)), oklab(parse_hex(second)))


def contrast(first: str, second: str) -> float:
    def luminance(color):
        r, g, b = map(_to_linear, parse_hex(color))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _min_distance(colors):
    labs = [(color, oklab(parse_hex(color))) for color in colors]
    return min((math.dist(a, b), ca, cb) for (ca, a), (cb, b) in itertools.combinations(labs, 2))


def _first_three(colors):
    labs = {color: tuple(vision(color)) for color in colors}
    normal = _min_distance(colors)
    simulated = min(
        (math.dist(labs[a][i], labs[b][i]), a, b, model)
        for a, b in itertools.combinations(colors, 2)
        for i, model in enumerate(_CVD, 1)
    )
    return {"normal": normal, "cvd": simulated,
            "meets_target": normal[0] >= .15 and simulated[0] >= .08}


def _hue_delta(pair):
    def hue(color):
        _, a, b = oklab(parse_hex(color))
        return math.atan2(b, a)
    return abs(math.remainder(hue(pair[0]) - hue(pair[1]), math.tau))


def palette_metrics():
    """Use emitted colors, including extension rotation. All distances are raw OKLab."""
    rows = [file_palette_pairs(tuple(palette)) for palette in FILE_PALETTES]
    result = {}
    for i, theme in enumerate(("precision_light", "graphite")):
        colors = [[pair[i] for pair in row] for row in rows]
        backgrounds = (PLOT_BG, PANEL_BG) if i else ("#ffffff",)
        result[theme] = {
            "defaults": [row[:8] for row in colors],
            "first_three": {
                f"{a+1}+{b+1}": _first_three(colors[a][:3] + colors[b][:3])
                for a, b in itertools.combinations(range(len(rows)), 2)
            },
            "first_eight": [_min_distance(row[:8]) for row in colors],
            "first_fifty": [_min_distance(row[:50]) for row in colors],
            "contrast": {
                bg: min((contrast(c, bg), c) for row in colors for c in row)
                for bg in backgrounds
            },
        }
    result["extension_light_contrast"] = min(
        (contrast(c, "#ffffff"), c) for row in rows for c, _ in row[8:]
    )
    result["extension_hue_delta_rad"] = max(
        (_hue_delta(pair), *pair) for row in rows for pair in row[8:]
    )
    return result


def print_palette_metrics(metrics):
    print("## File slots in both themes (UI polish §11.4)\n")
    print("OKLab × 100 for the 6 / 8 colors. CVD is the minimum across both Machado "
          "simulations (protanopia and deuteranopia, severity 1.0). "
          "First 50 uses unscaled OKLab.\n")
    for theme, label in (("precision_light", "Precision Light"), ("graphite", "Graphite")):
        data = metrics[theme]
        print(f"### {label}\n")
        print("| file | slots 1–8 | min 8 | min 50 |\n| --- | --- | --- | --- |")
        for i, row in enumerate(data["defaults"]):
            print(f"| {i+1} | {' '.join(row)} | {100 * data['first_eight'][i][0]:.2f} "
                  f"| {data['first_fifty'][i][0]:.6f} |")
        print("\n| files | min normal | min CVD | simulation | ≥ 15 and ≥ 8 |"
              "\n| --- | --- | --- | --- | --- |")
        for files, entry in data["first_three"].items():
            print(f"| {files} | {100 * entry['normal'][0]:.2f} | {100 * entry['cvd'][0]:.2f} "
                  f"| {entry['cvd'][3]} | {'yes' if entry['meets_target'] else 'no'} |")
        print()
        for bg, (ratio, color) in data["contrast"].items():
            print(f"- Minimum contrast on {bg} is {ratio:.4f} ({color}).")
        print()
    ratio, color = metrics["extension_light_contrast"]
    delta, light, dark = metrics["extension_hue_delta_rad"]
    print(f"- Extension minimum contrast on white is {ratio:.4f} ({color}).")
    print(f"- Largest extension hue change is {delta:.6f} rad ({light} → {dark}).")


def checked_pairs():
    """(group, a, b) for every pair that can meet on one chart."""
    pairs = set()
    for index, palette in enumerate(FILE_PALETTES):
        for a, b in itertools.combinations(palette, 2):
            if a != b:
                pairs.add((f"file {index}", *sorted((a, b))))
    for slot in range(len(FILE_PALETTES[0])):
        column = [palette[slot] for palette in FILE_PALETTES]
        for a, b in itertools.combinations(column, 2):
            if a != b:
                pairs.add((f"slot {slot}", *sorted((a, b))))
    for name, palette in (("view", _view_palette()), ("axis group", _axis_group_palette())):
        for a, b in itertools.combinations(palette, 2):
            if a != b:
                pairs.add((name, *sorted((a, b))))
    return sorted(pairs)


def all_defaults():
    colors = {c for palette in FILE_PALETTES for c in palette}
    return sorted(colors | set(_view_palette()) | set(_axis_group_palette()))


def build_report():
    file_colors = {color for palette in FILE_PALETTES for color in palette}
    file_shown = {color: display_color("graphite", color, file_palette_default=True)
                  for color in sorted(file_colors)}
    other_shown = {color: display_color("graphite", color)
                   for color in sorted(set(_view_palette()) | set(_axis_group_palette()))}
    entries = sorted(set(file_shown.items()) | set(other_shown.items()))
    merges = sorted(
        {(a, b) for (a, drawn_a), (b, drawn_b) in itertools.combinations(entries, 2)
         if a.lower() != b.lower() and drawn_a == drawn_b}
    )
    near = []
    pairs = checked_pairs()
    for group, a, b in pairs:
        shown = other_shown if group in ("view", "axis group") else file_shown
        after = distance(shown[a], shown[b])
        if after < SCREENING_LINE:
            near.append({"group": group, "a": a, "b": b, "shown_a": shown[a], "shown_b": shown[b],
                         "before": round(distance(a, b), 4), "after": round(after, 4)})
    weakest = min((round(contrast(v, PLOT_BG), 2), k, v) for k, v in entries)
    return {"shown": file_shown, "view_and_axis_shown": other_shown, "merges": merges,
            "near": near, "weakest_contrast": weakest, "checked_pairs": len(pairs),
            "file_palettes": palette_metrics()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report = build_report()
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    print(f"# {THEME_LABELS['graphite']} data colors\n\nchecked pairs: {report['checked_pairs']}; "
          f"exact merges of different originals: {len(report['merges'])}; "
          f"weakest contrast on {PLOT_BG}: {report['weakest_contrast']}\n")
    print(f"## Below the {SCREENING_LINE} screening line (real-image review)\n")
    print("| group | a | b | shown a | shown b | before | after |\n| --- | --- | --- | --- | --- | --- | --- |")
    for row in report["near"]:
        print(f"| {row['group']} | {row['a']} | {row['b']} | {row['shown_a']} | {row['shown_b']} "
              f"| {row['before']} | {row['after']} |")
    print()
    print_palette_metrics(report["file_palettes"])
    return 1 if report["merges"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
