"""Rebuild the paired Precision Light / Graphite file palettes (UI polish §11.4).

JSON output is indexed by file, slot and theme. The search operates on
quantized colors, independently of the installed defaults and extension.
After updating the tables, run report_graphite_data_colors.py to check
all minima including the installed, per-file rotation of the extension.
"""
from __future__ import annotations

import itertools
import json
import math
from pathlib import Path
import random
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mf4_analyzer.data_display_color import (  # noqa: E402
    _from_oklab, _in_gamut, oklab, parse_hex, to_hex,
)
from scripts.report_graphite_data_colors import PANEL_BG, contrast, vision  # noqa: E402

FIXED = (
    ("#1064b1", "#cd771e", "#26a681"),
    ("#832f73", "#4e5d0a", "#a878c5"),
)
DARK_OPTIONS = 250
TARGET = (.15, .08)  # normal and simulated vision, in raw OKLab


def candidates(rng, fixed=None):
    """Sample muted OKLCH pairs with shared hue, rejecting out-of-gamut RGB."""
    count = 0
    while count < (DARK_OPTIONS if fixed else 24000):
        if fixed:
            light = fixed
        else:
            hue = rng.uniform(0, math.tau)
            chroma = rng.uniform(.07, .16)
            rgb = _from_oklab(rng.uniform(.32, .69), chroma * math.cos(hue), chroma * math.sin(hue))
            if not _in_gamut(rgb):
                continue
            light = to_hex(rgb)
            if contrast(light, "#ffffff") < 3:
                continue
        _, a, b = oklab(parse_hex(light))
        scale = rng.uniform(.08, .16) / math.hypot(a, b)
        rgb = _from_oklab(rng.uniform(.646, .96), scale * a, scale * b)
        if not _in_gamut(rgb):
            continue
        dark = to_hex(rgb)
        if contrast(dark, PANEL_BG) < 4.5:
            continue
        count += 1
        yield light, dark


def _separation(distances):
    """Worst fraction of the two design goals. At least 1 meets both."""
    return (distances / TARGET).min(axis=-1)


def _normal_cvd(distances):
    return np.stack((distances[..., 0], distances[..., 1:].min(axis=-1)), axis=-1)


def _calibrate_six(rng, dark):
    # One block per fixed color. Precompute only distances to earlier blocks.
    scores = []
    for start in range(DARK_OPTIONS, len(dark), DARK_OPTIONS):
        delta = dark[:start, None] - dark[None, start:start + DARK_OPTIONS]
        scores.append(_separation(_normal_cvd(np.linalg.norm(delta, axis=-1))))

    def trial():
        chosen = [rng.randrange(DARK_OPTIONS)]
        worst = math.inf
        for index, block in enumerate(scores, 1):
            score = block[chosen].min(axis=0)
            # Explore close alternatives but rank each result without jitter.
            jitter = rng.choices([0., .04, .15], k=DARK_OPTIONS)
            slot = np.argmax(score + jitter)
            chosen.append(index * DARK_OPTIONS + slot)
            worst = min(worst, score[slot])
        return worst, chosen

    best, chosen = max(trial() for _ in range(750))
    if best < 1:
        raise ValueError("Graphite calibration misses the required first-six targets")
    return chosen


def search():
    rng = random.Random(829)
    fixed = [pair for color in itertools.chain(*FIXED) for pair in candidates(rng, color)]
    pairs = fixed + list(candidates(rng))
    # Axes: candidate × theme × vision × OKLab component.
    labs = np.array([[list(vision(c)) for c in pair] for pair in pairs])
    initial = _calibrate_six(rng, labs[:len(fixed), 1])
    rows = [[] for _ in range(5)]
    light = {}
    both = {}

    def nearest(cache, indices):
        return np.minimum.reduce([cache[k][len(fixed):] for k in indices])

    def choose(i, j):
        if i < 2 and j < 3:
            return initial[i * 3 + j]
        prior = [k for row in rows for k in row]
        same = rows[i]
        global_min = nearest(both, prior)
        local = nearest(both, same) if same else np.full_like(global_min, np.inf)
        valid = (global_min[:, 0] >= .045) & (local[:, 0] >= .1)
        if j < 3:
            # Files 3+ are best effort. Balance the two themes and favor
            # completing a six-color set that still meets both targets.
            day = nearest(light, prior)
            score = _separation(global_min) + .8 * np.minimum(1, _separation(local))
            score += _separation(day)
            for row in rows[:i]:
                if all(np.all(light[k][row] >= TARGET) for k in same):
                    score += .7 * np.all(nearest(light, row) >= TARGET, axis=1)
            valid &= np.all(global_min >= (.08, .04), axis=1) & np.all(day >= (.1, .05), axis=1)
        else:
            score = local[:, 0] + .45 * local[:, 1] + .5 * global_min[:, 0]
        if not valid.any():
            raise ValueError(f"No eligible candidate for file {i+1}, slot {j+1}")
        return len(fixed) + np.argmax(np.where(valid, score, -1))

    # Allocate the first three in every file before filling remaining slots.
    for slots in (range(3), range(3, 8)):
        for i, j in itertools.product(range(5), slots):
            k = choose(i, j)
            rows[i].append(k)
            distances = np.linalg.norm(labs - labs[k], axis=-1)
            light[k] = _normal_cvd(distances[:, 0])
            both[k] = _normal_cvd(distances.min(axis=1))
    return [[pairs[k] for k in row] for row in rows]


if __name__ == "__main__":
    print(json.dumps(search()))
