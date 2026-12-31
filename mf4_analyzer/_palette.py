"""Per-file color palette constants.

Lives at the package root because both the io layer
(`FileData.get_color_palette`) and the ui layer (canvases/widgets)
need it. Keeping it under `ui/` would create an io -> ui import,
violating the dependency rules in the design spec.
"""

# See scripts/search_file_palettes.py for the paired Graphite calibration.
FILE_PALETTES = [
    ['#1064b1', '#cd771e', '#26a681', '#4e4202', '#a54170', '#147611', '#652651', '#4c8ab0'],
    ['#832f73', '#4e5d0a', '#a878c5', '#879514', '#033c5c', '#af4e00', '#12929d', '#542c04'],
    ['#60110d', '#37236c', '#287f86', '#a8940f', '#735e0c', '#853d8c', '#044227', '#2d9235'],
    ['#b64351', '#055042', '#6a6fcf', '#b78d57', '#24a1a1', '#1e3073', '#6a7608', '#704471'],
    ['#979358', '#896815', '#5c034b', '#0f536d', '#127b60', '#655cae', '#0f4d07', '#873026'],
]

__all__ = ['FILE_PALETTES']
