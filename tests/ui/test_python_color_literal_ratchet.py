"""Python color literals in GUI code — shrink-only ratchet (graphite plan T4).

The graphite theme can only recolor what reads a theme key. This test freezes,
per file under ``mf4_analyzer/ui``, ``ui_kit`` and ``acquisition_ui``, how
many literal colors remain in Python: ``#RGB``/``#RRGGBB``/``#AARRGGBB`` and
``rgb(``/``rgba(`` text in string constants (docstrings excluded), named
colors used as QSS values or ``QColor("white")``, ``QColor(r, g, b[, a])``
with literal channels, ``Qt.white``-style global colors, and RGB tuples bound
to color-named symbols. ``transparent`` and alpha-0 colors are not colors.

Spec ``docs/analyzer/specs/2026-12-13-graphite-dark-theme-spec.md`` §3.6;
plan §T4. Theme definitions (``ui_kit/themes``) are not scanned. Data color
tables, compatibility parse tables and the §5 first-phase exceptions are
registered **by symbol** in ``EXEMPT`` (never a whole mixed file). Drawing,
copy and cache sites were moved onto theme keys in plan T6; none are left.

THE COUNTS MAY ONLY SHRINK. Move a literal onto a theme key in
``mf4_analyzer/ui_kit/themes`` and lower (or delete) the file's entry in the
same change; never raise a number.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCAN_ROOTS = ("mf4_analyzer/ui", "mf4_analyzer/ui_kit", "mf4_analyzer/acquisition_ui")
SKIP_PARTS = ("ui_kit/themes/",)

_HEX = re.compile(
    r"(?<![0-9A-Za-z_&])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3})(?![0-9A-Za-z_-])"
)
_RGBA_TEXT = re.compile(r"\brgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([\d.]+)\s*)?\)")
_NAMES = "white|black|red|green|blue|gray|grey|yellow|orange"
_QSS_NAMED = re.compile(
    rf"(?:^|[;{{\s])(?:color|background(?:-color)?|border(?:-[a-z]+)?|selection-[a-z-]+)"
    rf"\s*:[^;{{}}]*\b({_NAMES})\b",
    re.I,
)
_QT_GLOBAL = {
    "white", "black", "red", "green", "blue", "gray", "darkGray", "lightGray", "yellow",
    "cyan", "magenta", "darkBlue", "darkRed", "darkGreen", "darkCyan", "darkMagenta",
    "darkYellow",
}
_COLOR_SYMBOL = re.compile(r"COLOR|RGB|INK|FILL|BORDER|STICKY|HATCH|SWATCH|BG|TINT|SHADOW|GLOW", re.I)

# (file, symbol) -> why the literals there are not theme colors. Symbols are
# the enclosing top-level name or dotted ``Class.method`` path.
EXEMPT = {
    # Compatibility parse tables: matplotlib/Tableau names resolved for old projects.
    ("mf4_analyzer/ui/_color_utils.py", "_TABLEAU_COLORS"): "compat",
    ("mf4_analyzer/ui/_color_utils.py", "_BASE_COLORS"): "compat",
    ("mf4_analyzer/ui/_color_utils.py", "_XKCD_COMPAT_COLORS"): "compat",
    ("mf4_analyzer/ui/_color_utils.py", "_matplotlib_string_to_hex"): "compat",
    ("mf4_analyzer/ui/_color_utils.py", "_CYCLE_COLORS"): "compat",
    # Curve-colour fallbacks: data identity, the same in every theme.
    ("mf4_analyzer/ui/_color_utils.py", "RECORD_CURVE_FALLBACK_COLOR"): "data",
    ("mf4_analyzer/ui/_color_utils.py", "FFT_CURVE_FALLBACK_COLOR"): "data",
    ("mf4_analyzer/ui/_color_utils.py", "PLACEHOLDER_CURVE_COLOR"): "data",
    ("mf4_analyzer/ui/_color_utils.py", "CURVE_PICKER_DEFAULT_COLOR"): "data",
    ("mf4_analyzer/ui/_color_utils.py", "UNKNOWN_CURVE_COLOR"): "data",
    ("mf4_analyzer/ui/_color_utils.py", "CURVE_FALLBACK_COLOR"): "data",
    ("mf4_analyzer/ui/_color_utils.py", "REMARK_FALLBACK_COLOR"): "data",
    ("mf4_analyzer/ui/_color_utils.py", "FRF_RESPONSE_COLOR"): "data",
    ("mf4_analyzer/ui/_color_utils.py", "FRF_COHERENCE_COLOR"): "data",
    # Qt-free readout model: a row without a channel colour falls back to ink
    # that the readout then maps like any stored colour (T6b).
    ("mf4_analyzer/ui/cursor_display_model.py", "CursorDisplayChannel.color"): "data",
    ("mf4_analyzer/ui/cursor_display_model.py", "FrequencyCursorChannel.color"): "data",
    ("mf4_analyzer/ui/cursor_display_model.py", "cursor_display_channel_from_dual_row"): "data",
    # Cockpit live-card trace identity; painted through display_data_color.
    ("mf4_analyzer/acquisition_ui/widgets/live_cards.py", "_CARD_TRACE_COLORS"): "data",
    # Grouping preview: sample series colours that illustrate data, not chrome.
    ("mf4_analyzer/ui/drawers/batch/method_buttons.py", "_GroupingCard._COLORS"): "data",
    # Markup number badge: white digits on the user's chosen fill (user-drawn content).
    ("mf4_analyzer/ui/markup/editor.py", "MarkupEditor.add_number_item"): "data",
    # Data colors: curve/axis-group identity and user-drawn content.
    ("mf4_analyzer/ui/axis_group_palette.py", "_AXIS_GROUP_COLORS"): "data",
    ("mf4_analyzer/ui/view_state.py", "_PALETTE"): "data",
    ("mf4_analyzer/ui_kit/ultraview_style.py", "_CATEGORY_COLORS"): "data",
    ("mf4_analyzer/ui/chart_stack/ultraview/author_style.py", "_INK_LIGHT"): "data",
    ("mf4_analyzer/ui/chart_stack/ultraview/author_style.py", "_INK_DARK"): "data",
    ("mf4_analyzer/ui/chart_stack/ultraview/author_style.py", "_STICKY_LIGHT"): "data",
    ("mf4_analyzer/ui/chart_stack/ultraview/author_style.py", "_STICKY_DARK"): "data",
    ("mf4_analyzer/ui/chart_stack/ultraview/author_style.py", "TRANSPARENT_SWATCH_RGB"): "data",
    ("mf4_analyzer/ui/chart_stack/ultraview/author_style.py", "TRANSPARENT_SWATCH_BORDER"): "data",
    ("mf4_analyzer/ui/chart_stack/ultraview/author_style.py", "TRANSPARENT_SWATCH_HATCH"): "data",
    ("mf4_analyzer/ui/markup/toolbar.py", "_PALETTE"): "data",
    ("mf4_analyzer/ui/markup/editor.py", "MarkupEditor.__init__"): "data",
    ("mf4_analyzer/ui/markup/serialization.py", "deserialize_item"): "data",
    # Spec §5: startup splash and the quick-reference panel stay light in phase one.
    ("mf4_analyzer/ui/startup_splash.py", "StartupSplash._paint_card"): "spec5",
    ("mf4_analyzer/ui/startup_splash.py", "StartupSplash._paint_tips"): "spec5",
    **{("mf4_analyzer/ui/quickref.py", s): "spec5" for s in (
        "_MODE_TIME", "_MODE_FFT", "_MODE_FFT_TIME", "_MODE_FRF", "_MODE_ORDER",
        "_MODE_ULTRAVIEW",
    )},
    **{("mf4_analyzer/ui/quickref_panel.py", s): "spec5" for s in (
        "_TRAY", "_CARD", "_SUB", "_DIVIDER", "_HAIRLINE", "_INK", "_INK2", "_INK3",
        "_ICON", "_ACCENT", "_ACCENT_WASH", "_SOON_BG", "_SOON_FG", "_CHIP_BORDER", "_qss",
    )},
}


FROZEN_LITERALS: dict[str, int] = {}


def _owners(tree):
    owner = {}

    def visit(node, path):
        for child in ast.iter_child_nodes(node):
            sub = path
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                sub = path + [child.name]
            elif isinstance(child, (ast.Assign, ast.AnnAssign)) and (
                not path or isinstance(node, ast.ClassDef)
            ):
                # Module constants are named alone, class attributes as Class.NAME.
                target = child.targets[0] if isinstance(child, ast.Assign) else child.target
                sub = path + [getattr(target, "id", getattr(target, "attr", "?"))]
            owner[id(child)] = ".".join(sub) or "<module>"
            visit(child, sub)

    visit(tree, [])
    return owner


def _docstring_ids(tree):
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            first = node.body[0] if node.body else None
            if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                    and isinstance(first.value.value, str)):
                found.add(id(first.value))
    return found


def literal_hits(source: str):
    """Yield ``(symbol, kind, text, line)`` for each literal color in ``source``."""
    tree = ast.parse(source)
    owner = _owners(tree)
    docs = _docstring_ids(tree)
    for node in ast.walk(tree):
        symbol = owner.get(id(node), "<module>")
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            for match in _HEX.finditer(node.value):
                yield symbol, "hex", match.group(0), node.lineno
            for match in _RGBA_TEXT.finditer(node.value):
                if match.group(4) is None or float(match.group(4)) > 0:
                    yield symbol, "rgba", match.group(0), node.lineno
            for match in _QSS_NAMED.finditer(node.value):
                yield symbol, "qss_named", match.group(1), node.lineno
        elif isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            args = node.args
            if (name in ("QColor", "fromRgb") and len(args) >= 3
                    and all(isinstance(a, ast.Constant) and isinstance(a.value, (int, float))
                            for a in args[:3])):
                alpha = args[3].value if len(args) > 3 and isinstance(args[3], ast.Constant) else 255
                if alpha != 0:
                    yield symbol, "qcolor_rgb", ast.unparse(node), node.lineno
            if (name == "QColor" and len(args) == 1 and isinstance(args[0], ast.Constant)
                    and isinstance(args[0].value, str) and re.fullmatch(_NAMES, args[0].value, re.I)):
                yield symbol, "qcolor_named", args[0].value, node.lineno
        elif (isinstance(node, ast.Attribute) and node.attr in _QT_GLOBAL
              and isinstance(node.value, ast.Name) and node.value.id == "Qt"):
            yield symbol, "qt_named", f"Qt.{node.attr}", node.lineno
        elif (isinstance(node, ast.Tuple) and len(node.elts) in (3, 4)
              and _COLOR_SYMBOL.search(symbol.rsplit(".", 1)[-1])
              and all(isinstance(e, ast.Constant) and type(e.value) is int and 0 <= e.value <= 255
                      for e in node.elts)
              and not (len(node.elts) == 4 and node.elts[3].value == 0)):
            yield symbol, "rgb_tuple", ast.unparse(node), node.lineno


def python_files():
    for root in SCAN_ROOTS:
        for path in sorted((REPO / root).rglob("*.py")):
            rel = path.relative_to(REPO).as_posix()
            if not any(part in rel for part in SKIP_PARTS):
                yield rel, path


def counted_hits():
    """Per file, the literal hits that are not registered exemptions."""
    out = {}
    for rel, path in python_files():
        hits = [h for h in literal_hits(path.read_text(encoding="utf-8"))
                if (rel, h[0]) not in EXEMPT]
        if hits:
            out[rel] = hits
    return out


def test_python_color_literals_may_only_shrink():
    counts = {rel: len(hits) for rel, hits in counted_hits().items()}
    grew = {rel: (FROZEN_LITERALS.get(rel, 0), n) for rel, n in counts.items()
            if n > FROZEN_LITERALS.get(rel, 0)}
    assert not grew, (
        "Python color literals grew (frozen, now); read a theme key from "
        f"mf4_analyzer.ui_kit.themes.active instead: {grew}"
    )
    shrank = {rel: (n, counts.get(rel, 0)) for rel, n in FROZEN_LITERALS.items()
              if counts.get(rel, 0) < n}
    assert not shrank, f"literals shrank; lower or delete these FROZEN_LITERALS entries: {shrank}"


def test_exemptions_still_name_real_code():
    """A stale exemption would silently cover whatever reuses the name."""
    for (rel, symbol), why in EXEMPT.items():
        assert why in {"compat", "data", "spec5"}, (rel, symbol, why)
        hits = [h for h in literal_hits((REPO / rel).read_text(encoding="utf-8")) if h[0] == symbol]
        assert hits, f"{rel}:{symbol} is exempt but carries no literal colors"


def test_scanner_sees_each_form_and_skips_non_colors():
    source = '''
"""Doc #123456 is ignored."""
A = "#1769e0"
B = "border: 1px solid rgba(1, 2, 3, 0.5); color: white;"
C = "background: transparent; color: rgba(0, 0, 0, 0);"
INK_RGB = (24, 48, 57)
CLEAR_RGBA = (0, 0, 0, 0)
MARGINS = (18, 14, 18, 12)
def paint(p):
    p.setPen(QColor(1, 2, 3))
    p.setBrush(QColor(0, 0, 0, 0))
    p.fillRect(0, 0, 1, 1, Qt.white)
    p.setPen(QColor("black"))
    name = "#fileRow"
'''
    kinds = sorted(kind for _s, kind, _t, _l in literal_hits(source))
    assert kinds == ["hex", "qcolor_named", "qcolor_rgb", "qss_named", "qt_named",
                     "rgb_tuple", "rgba"]
