"""Which sources may draw their raw records as sample points.

Spec ``docs/analyzer/specs/2026-12-04-native-sample-points-and-cursor-readout-spec.md``
§3: this is the single gate. The renderer reads the resulting boolean from
``appearance_meta["sample_points"]`` and never inspects formats itself.

A source joins ``SAMPLE_POINT_SOURCES`` only when its reader produces a
native store that satisfies the display-binding contract (aligned
``display_x`` / ``display_y`` / ``record_indices``, ``-1`` gap placeholders,
invalid samples already NaN) and it has its own fake-point / cross-gap
regression tests. No Qt import here.
"""
from __future__ import annotations

SAMPLE_POINT_SOURCES = frozenset({("mdf", "native")})


def sample_points_supported(file_data) -> bool:
    meta = getattr(file_data, "source_metadata", None) or {}
    if not isinstance(meta, dict):
        return False
    return (meta.get("source_kind"), meta.get("layout")) in SAMPLE_POINT_SOURCES
