"""Build TraceLab app icons from the source SVG.

Renders ``assets/icons/tracelab.svg`` at multiple resolutions via QtSvg,
then packages into:

- ``assets/icons/tracelab.ico``   Windows multi-resolution (16/32/48/64/128/256)
- ``assets/icons/tracelab.icns``  macOS multi-resolution (macOS only; needs ``iconutil``)
- ``assets/icons/tracelab_{N}.png``  intermediate PNGs (kept; runtime ``QIcon`` loads these)

The dark-theme set is a render, not a vector. ``--graphite`` compiles
``tools/app_icon_graphite.cpp`` with clang++ and writes
``tracelab_graphite_{N}.png`` and ``tracelab_graphite.ico`` instead.

Usage:
    .venv/bin/python tools/build_icons.py [--graphite]
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ASSETS = REPO / "assets" / "icons"
SVG = ASSETS / "tracelab.svg"

PNG_SIZES = (16, 32, 48, 64, 128, 256, 512, 1024)
ICO_SIZES = (16, 32, 48, 64, 128, 256)

GRAPHITE_SOURCE = REPO / "tools" / "app_icon_graphite.cpp"
# (render size, samples per pixel, extra args, output sizes). Every output is
# an exact box reduction of its render. Small icons use a wider wave.
GRAPHITE_RENDERS = (
    (512, 320, (), (512, 256, 128)),
    (192, 512, ("small",), (64, 48, 32, 16)),
)


def render_pngs() -> None:
    from PyQt5.QtCore import Qt
    from PyQt5.QtGui import QGuiApplication, QImage, QPainter
    from PyQt5.QtSvg import QSvgRenderer

    QGuiApplication.instance() or QGuiApplication(sys.argv)

    renderer = QSvgRenderer(str(SVG))
    if not renderer.isValid():
        raise RuntimeError(f"SVG failed to load: {SVG}")

    for size in PNG_SIZES:
        img = QImage(size, size, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        painter = QPainter(img)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        renderer.render(painter)
        painter.end()
        out = ASSETS / f"tracelab_{size}.png"
        img.save(str(out), "PNG")
        print(f"  PNG  {out.relative_to(REPO)}")


def build_ico() -> None:
    from PIL import Image

    # Pillow's ICO save uses the source image's resolution as the ceiling.
    # Feed it the largest PNG so it can produce every requested size via LANCZOS downsampling.
    src = Image.open(ASSETS / "tracelab_256.png").convert("RGBA")
    out = ASSETS / "tracelab.ico"
    src.save(str(out), format="ICO", sizes=[(s, s) for s in ICO_SIZES])
    print(f"  ICO  {out.relative_to(REPO)} ({len(ICO_SIZES)} resolutions)")


def build_icns() -> None:
    if sys.platform != "darwin":
        print("  ICNS skipped (requires macOS iconutil)")
        return
    if shutil.which("iconutil") is None:
        print("  ICNS skipped (iconutil not found)")
        return

    iconset = ASSETS / "tracelab.iconset"
    if iconset.exists():
        shutil.rmtree(iconset)
    iconset.mkdir()

    # Mapping: (source PNG size, iconset filename) — iconutil requires this exact naming
    mapping = [
        (16, "icon_16x16.png"),
        (32, "icon_16x16@2x.png"),
        (32, "icon_32x32.png"),
        (64, "icon_32x32@2x.png"),
        (128, "icon_128x128.png"),
        (256, "icon_128x128@2x.png"),
        (256, "icon_256x256.png"),
        (512, "icon_256x256@2x.png"),
        (512, "icon_512x512.png"),
        (1024, "icon_512x512@2x.png"),
    ]
    for src_size, dest_name in mapping:
        shutil.copy(ASSETS / f"tracelab_{src_size}.png", iconset / dest_name)

    out = ASSETS / "tracelab.icns"
    subprocess.run(
        ["iconutil", "-c", "icns", "-o", str(out), str(iconset)],
        check=True,
    )
    shutil.rmtree(iconset)
    print(f"  ICNS {out.relative_to(REPO)}")


def _graphite_image(raw: bytes, size: int, out: int):
    """Premultiplied linear floats to a straight-alpha sRGB image."""
    import numpy as np
    from PIL import Image

    factor = size // out
    pixels = np.frombuffer(raw, "<f4").reshape(size, size, 4)
    color = pixels[..., :3]
    # Soft shoulder, so highlights on the glaze roll off instead of clipping.
    color = np.where(color < 0.7, color, 0.7 + 0.3 * np.tanh((color - 0.7) / 0.3))
    pixels = np.dstack([color, pixels[..., 3]])
    pixels = pixels.reshape(out, factor, out, factor, 4).mean((1, 3))
    alpha = np.clip(pixels[..., 3:], 0, 1)
    color = np.clip(pixels[..., :3] / np.maximum(alpha, 1e-4), 0, 1)
    srgb = np.where(color <= 0.0031308, color * 12.92, 1.055 * color ** (1 / 2.4) - 0.055)
    return Image.fromarray((np.dstack([srgb, alpha]) * 255 + 0.5).astype("u1"))


def build_graphite() -> None:
    images = {}
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / "app_icon_graphite"
        subprocess.run(
            ["clang++", "-std=c++17", "-O3", "-ffast-math", str(GRAPHITE_SOURCE), "-o", str(binary)],
            check=True,
        )
        raw = Path(tmp) / "icon.raw"
        for size, samples, extra, outputs in GRAPHITE_RENDERS:
            subprocess.run([str(binary), str(size), str(samples), str(raw), *extra], check=True)
            for out in outputs:
                images[out] = _graphite_image(raw.read_bytes(), size, out)
    for size, image in sorted(images.items()):
        path = ASSETS / f"tracelab_graphite_{size}.png"
        image.save(path, "PNG", optimize=True)
        print(f"  PNG  {path.relative_to(REPO)}")
    # Hand Pillow every size, so it does not shrink the large drawing for the
    # small entries.
    path = ASSETS / "tracelab_graphite.ico"
    largest, *rest = sorted(ICO_SIZES, reverse=True)
    images[largest].save(path, format="ICO", sizes=[(s, s) for s in ICO_SIZES],
                         append_images=[images[s] for s in rest])
    print(f"  ICO  {path.relative_to(REPO)} ({len(ICO_SIZES)} resolutions)")


def main() -> None:
    if "--graphite" in sys.argv[1:]:
        print("Rendering the graphite set...")
        build_graphite()
        return
    if not SVG.exists():
        raise SystemExit(f"Missing source SVG: {SVG}")
    ASSETS.mkdir(parents=True, exist_ok=True)

    print("Rendering PNGs from SVG...")
    render_pngs()
    print("Building .ico...")
    build_ico()
    print("Building .icns...")
    build_icns()
    print("\nDone.")


if __name__ == "__main__":
    main()
