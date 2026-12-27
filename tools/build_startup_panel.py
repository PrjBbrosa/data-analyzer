"""Render the startup panel backgrounds: pale spectrum folds under liquid glass.

Both startup panels (Qt and the Windows launcher) only blit these images, so
nothing here runs in the app. Text, icon and progress are drawn on top at run
time. Positions shared with that text come from ``startup_visual_contract``.

Usage:
    .venv/bin/python tools/build_startup_panel.py [--output-dir DIR]
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mf4_analyzer.app_meta import startup_panel_path
from mf4_analyzer.startup_visual_contract import (
    CARD_HEIGHT,
    CARD_WIDTH,
    PANEL_ART_SCALE,
    VERSION_CHIP,
)

S = PANEL_ART_SCALE
WIDTH, HEIGHT = CARD_WIDTH * S, CARD_HEIGHT * S
X, Y = np.meshgrid(
    (np.arange(WIDTH, dtype=np.float32) + 0.5) / S,
    (np.arange(HEIGHT, dtype=np.float32) + 0.5) / S,
)

# x, y, width, height, corner radius. Holds the status line, tips and credit.
TEXT_GLASS = (12.0, 280.0, 616.0, 180.0, 25.0)

# (spectrum row, baseline y, height factor), back to front.
FOLDS = ((15, 206.0, 0.98), (8, 226.0, 0.86), (0, 250.0, 0.72))


@dataclass(frozen=True)
class Look:
    sky: tuple[str, str]
    # center x, center y, radius, color, strength
    glow: tuple[tuple[float, float, float, str, float], ...]
    # crest and depth color of each fold
    folds: tuple[tuple[str, str], ...]
    shadow: str
    fold_shadow: float
    side_light: float
    crest_light: float
    glass_tint: str
    glass_tint_amount: float
    glass_shadow: float
    highlight: float


LOOKS = {
    "precision_light": Look(
        sky=("#eaf4fa", "#fafcfd"),
        glow=((130, 40, 210, "#ffffff", 0.8), (560, 60, 220, "#d3e9f5", 0.6)),
        folds=(("#a9d3ec", "#dceef7"), ("#c3e2f1", "#e6f3f9"), ("#dbeff6", "#cfe6f3")),
        shadow="#2c6c94",
        fold_shadow=0.09,
        side_light=0.12,
        crest_light=0.10,
        glass_tint="#ffffff",
        glass_tint_amount=0.42,
        glass_shadow=0.55,
        highlight=0.80,
    ),
    "graphite": Look(
        sky=("#272b30", "#2b3035"),
        glow=((130, 40, 210, "#363c42", 0.7), (560, 60, 220, "#26343b", 0.6)),
        folds=(("#3b6472", "#2c3f48"), ("#335260", "#29383f"), ("#2d444f", "#2b3e47")),
        shadow="#050a0d",
        fold_shadow=0.21,
        side_light=0.22,
        crest_light=0.05,
        glass_tint="#22282d",
        glass_tint_amount=0.42,
        glass_shadow=1.10,
        highlight=0.36,
    ),
}


def _linear(color: str) -> np.ndarray:
    c = np.array([int(color[i:i + 2], 16) for i in (1, 3, 5)], np.float32) / 255
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4).astype(np.float32)


def _encode(linear: np.ndarray) -> np.ndarray:
    c = np.clip(linear, 0, 1)
    c = np.where(c <= 0.0031308, c * 12.92, 1.055 * np.maximum(c, 1e-7) ** (1 / 2.4) - 0.055)
    return (np.clip(c, 0, 1) * 255 + 0.5).astype("u1")


def _step(a: float, b: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def _mix(a: np.ndarray, b: np.ndarray, t: np.ndarray) -> np.ndarray:
    return a * (1 - t[..., None]) + b * t[..., None]


def _blur(image: np.ndarray, radius: float) -> np.ndarray:
    """Three box passes per axis; close to a Gaussian. ``radius`` is in card px."""

    r = max(1, int(radius * S))
    for _ in range(3):
        for axis in (0, 1):
            pad = [(0, 0)] * image.ndim
            pad[axis] = (r + 1, r)
            total = np.cumsum(np.pad(image, pad, "edge"), axis, dtype=np.float64)
            n = image.shape[axis]
            high = np.take(total, range(2 * r + 1, 2 * r + 1 + n), axis)
            low = np.take(total, range(n), axis)
            image = ((high - low) / (2 * r + 1)).astype(np.float32)
    return image


def _ridge(row: int) -> np.ndarray:
    """Three-peak spectrum outline over the card width, in card px."""

    i = (X[0] - 40.0 - row * 5.7) / 4.3
    peaks = (
        56.0 * np.exp(-(((i - 34.0 - row * 0.4) / 7.0) ** 2))
        + 90.0 * np.exp(-(((i - 67.0 + row * 0.55) / 8.0) ** 2))
        + 23.0 * np.exp(-(((i - 91.0) / 6.0) ** 2))
    )
    return peaks * (0.50 + row * 0.035)


def backdrop(look: Look) -> np.ndarray:
    top, bottom = map(_linear, look.sky)
    image = _mix(np.broadcast_to(top, (HEIGHT, WIDTH, 3)), bottom, _step(0, 230, Y + 0.1 * (X - 320)))
    for cx, cy, radius, color, strength in look.glow:
        falloff = np.exp(-(((X - cx) / radius) ** 2 + ((Y - cy) / (radius * 0.75)) ** 2))
        image = _mix(image, _linear(color), strength * falloff)
    for index, ((row, base, gain), (crest, depth)) in enumerate(zip(FOLDS, look.folds)):
        outline = base - _ridge(row) * gain - 5.0 * np.sin(X[0] / 120 + index * 1.3)
        slope = np.gradient(outline) * S
        below = Y - outline[None, :]
        distance = below / np.sqrt(1 + slope**2)[None, :]
        shade = look.fold_shadow * np.exp(-np.clip(-distance, 0, None) / 14) * (distance < 0)
        image = image * (1 - shade[..., None] * (1 - _linear(look.shadow)))
        # Shade by plain depth and a softened slope. The sharp slope flips sign
        # at a peak and would leave a bright vertical streak under it.
        soft_slope = _blur(np.repeat(slope[None, :].astype(np.float32), 3, 0), 16)[1]
        light = 0.5 - 0.5 * np.clip(soft_slope / 1.1, -1, 1)
        depth_t = _step(0, 110 + 15 * index, below)
        body = _mix(np.broadcast_to(_linear(crest), image.shape), _linear(depth), depth_t)
        side = look.side_light * (light - 0.5) * np.exp(-np.clip(below, 0, None) / 26)
        rim = look.crest_light * np.exp(-np.clip(distance, 0, None) / 0.8) * (0.35 + 0.65 * light)
        body = body * (1 + side[..., None]) + rim[..., None]
        image = _mix(image, body, np.clip(distance * S + 0.5, 0, 1))
    return image.astype(np.float32)


def _rounded_rect(x: float, y: float, w: float, h: float, r: float) -> np.ndarray:
    """Signed distance to a rounded rect with slightly squared corners."""

    p = 2.6
    qx = np.abs(X - (x + w / 2)) - (w / 2 - r)
    qy = np.abs(Y - (y + h / 2)) - (h / 2 - r)
    ax, ay = np.maximum(qx, 0), np.maximum(qy, 0)
    corner = np.where((ax > 0) & (ay > 0), (ax**p + ay**p + 1e-12) ** (1 / p), ax + ay)
    return corner + np.minimum(np.maximum(qx, qy), 0) - r


def _sample(channel: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    u = np.clip(x * S - 0.5, 0, WIDTH - 1.01)
    v = np.clip(y * S - 0.5, 0, HEIGHT - 1.01)
    i, j = u.astype(int), v.astype(int)
    a, b = u - i, v - j
    upper = channel[j, i] * (1 - a) + channel[j, i + 1] * a
    lower = channel[j + 1, i] * (1 - a) + channel[j + 1, i + 1] * a
    return upper * (1 - b) + lower * b


def glass(
    image: np.ndarray,
    look: Look,
    rect: tuple[float, float, float, float, float],
    *,
    bevel: float,
    refraction: float,
    frost: float,
    tint: float,
    shadow: float,
) -> np.ndarray:
    """Lay one raised glass plate over ``image``."""

    d = _rounded_rect(*rect)
    gy, gx = np.gradient(d, 1 / S)
    norm = np.sqrt(gx**2 + gy**2) + 1e-6
    nx, ny = gx / norm, gy / norm
    cast = _blur((np.roll(d, 7 * S, 0) < 0).astype(np.float32), 7) * 0.26 * shadow
    below = image * (1 - cast[..., None] * (1 - _linear(look.shadow)))

    # The bevel bends what is behind it, a little more for blue than for red.
    t = np.clip(-d / bevel, 0, 1)
    slope = (1 - t) ** 3 / (1 - (1 - t) ** 4 + 1e-3) ** 0.75
    bend = refraction * np.clip(slope, 0, 2.2)
    soft = _blur(image, frost)
    inside = np.stack(
        [
            _sample(soft[..., c], X - nx * bend * k, Y - ny * bend * k)
            for c, k in enumerate((0.92, 1.0, 1.08))
        ],
        axis=-1,
    )
    inside = _mix(inside, _linear(look.glass_tint), tint * (0.55 + 0.45 * _step(0, bevel, -d)))

    # Light from the upper left: bright rim there, a weaker one opposite.
    facing = nx * -0.55 + ny * -0.83
    lit, away = np.clip(facing, 0, 1), np.clip(-facing, 0, 1)
    depth = np.clip(-d, 0, None)
    rim = np.exp(-(((-d - 0.6) / 0.45) ** 2)) * (0.08 + 0.95 * lit**1.5 + 0.62 * away**2.2)
    sheen = np.exp(-depth / 5.5) * (0.20 * lit + 0.12 * away)
    groove = np.exp(-np.clip(-d - 1.6, 0, None) / 2.6) * 0.10 * look.glass_shadow
    inside = inside * (1 - groove[..., None]) + ((rim + sheen) * look.highlight)[..., None]
    return _mix(below, inside, np.clip(0.5 - d * S, 0, 1)).astype(np.float32)


def render(theme: str) -> np.ndarray:
    look = LOOKS[theme]
    image = backdrop(look)
    image = glass(
        image, look, TEXT_GLASS,
        bevel=26, refraction=44, frost=6, tint=look.glass_tint_amount, shadow=look.glass_shadow,
    )
    chip = (*VERSION_CHIP, VERSION_CHIP[3] / 2)
    image = glass(
        image, look, chip,
        bevel=11, refraction=15, frost=1.6, tint=0.28, shadow=look.glass_shadow * 0.7,
    )
    return _encode(image)


def main() -> None:
    from PIL import Image

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    for theme in LOOKS:
        path = startup_panel_path(theme)
        if args.output_dir:
            path = args.output_dir / path.name
        Image.fromarray(render(theme)).save(path, "PNG", optimize=True)
        print(f"{path} {path.stat().st_size / 1024:.0f} KiB")


if __name__ == "__main__":
    main()
