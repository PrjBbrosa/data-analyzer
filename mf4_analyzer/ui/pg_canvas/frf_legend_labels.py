"""Text shared by the FRF output panel and its static picture legend."""
from __future__ import annotations

from collections import Counter, defaultdict
from os.path import commonprefix
import re

from PyQt5.QtCore import Qt


# Only compress a recognized side + qualified signal + storage suffix.
# Arbitrary channel names (including paths) must survive unchanged.
_SIDE_SIGNAL = re.compile(
    r"(?:\w+_)?(?P<side>[A-Za-z]side)_V\d+(?:_\d+)*\."
    r"(?:[A-Za-z0-9]+_)+(?P<signal>[A-Za-z][A-Za-z0-9]*)_"
    r"(?P<suffix>[a-zA-Z]{1,4}\d+)(?P<source>\s*\[\d+\])?"
)


def _short(label: str, *, suffix=False) -> str:
    match = _SIDE_SIGNAL.fullmatch(label)
    if not match:
        return label
    tag = "_" + match["suffix"] if suffix else ""
    return f'{match["side"]} · {match["signal"]}{tag}{match["source"] or ""}'


def _fit(metrics, text, width):
    return metrics.elidedText(text, Qt.ElideMiddle, max(0, int(width)))


def output_names(rows, metrics, width) -> tuple[str, ...]:
    """Disambiguate the entire accepted group before hiding any picture rows."""
    labels = [row.chip_text or str(row.key[1]) for row in rows]
    short = [_short(label) for label in labels]
    counts = Counter(short)
    names = [
        _fit(metrics, _short(label, suffix=True) if counts[name] > 1 else name, width)
        for label, name in zip(labels, short)
    ]
    # A middle ellipsis may have erased the one differing token. Start the
    # colliding labels at that token instead of guessing a signal alias.
    groups = defaultdict(list)
    for i, name in enumerate(names):
        groups[name].append(i)
    for indices in groups.values():
        if len(indices) < 2:
            continue
        values = [labels[i] for i in indices]
        prefix = commonprefix(values)
        if prefix and prefix not in values:
            start = max(prefix.rfind(d) for d in "_./ ") + 1
            for i in indices:
                names[i] = _fit(metrics, "…" + labels[i][start:], width)

    if len(set(names)) != len(names):
        # Number the whole result so a literal "1 · ..." label cannot
        # collide with a generated one. Ordinals are never channel keys.
        for i, name in enumerate(names):
            prefix = f"{i + 1} · "
            names[i] = prefix + _fit(metrics, name, width - metrics.horizontalAdvance(prefix))
    return tuple(names)


def full_input(rows, input_text: str) -> str:
    if not rows or not rows[0].input_label:
        return input_text
    row = rows[0]
    unit = f" [{row.input_unit}]" if row.input_unit else ""
    return f"输入 X  {row.input_label}{unit}"


def input_caption(rows, input_text, metrics, width) -> str:
    if not rows or not rows[0].input_label:
        return _fit(metrics, input_text, width)
    row = rows[0]
    unit = f" [{row.input_unit}]" if row.input_unit else ""
    return _fit(metrics, f"输入 X  {_short(row.input_label)}{unit}", width)


def pair_details(row) -> str:
    """Only remove the exact pair heading emitted by _frf_pair_detail."""
    if row.tooltip == row.label:
        return ""
    return row.tooltip.removeprefix(row.label + "\n")
