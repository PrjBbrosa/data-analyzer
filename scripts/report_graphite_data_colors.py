"""Report how graphite displays the default data colors (graphite spec §3.4).

Checks the five file palettes (same file different slots, different files same
slot), the View palette and the axis-group colors: exact merges of different
originals (must be none), and OKLab distances below the 0.04 screening line,
which go to real-image review. The distance is a screening line, not a visual
pass. Prints a Markdown report; ``--json`` prints the raw rows.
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
from mf4_analyzer.data_display_color import display_color, oklab, parse_hex  # noqa: E402
from mf4_analyzer.theme_choice import THEME_LABELS  # noqa: E402

SCREENING_LINE = 0.04
PLOT_BG = "#202124"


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
        def lin(c):
            return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
        r, g, b = parse_hex(color)
        return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)

    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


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
            "near": near, "weakest_contrast": weakest, "checked_pairs": len(pairs)}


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
    return 1 if report["merges"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
