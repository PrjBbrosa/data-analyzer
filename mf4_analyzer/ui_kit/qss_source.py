"""Read the application QSS without importing Qt or business packages."""
from pathlib import Path, PurePosixPath
from typing import NamedTuple


QSS_RESOURCE = "mf4_analyzer/ui_kit/resources/qss"
_RESOURCE_ROOT = Path(__file__).resolve().parent / "resources" / "qss"
QSS_MANIFEST = (
    "base/surfaces.qss",
    "controls/inputs.qss",
    "controls/search.qss",
    "controls/input_subcontrols.qss",
    "dialogs/channel_config_popup.qss",
    "controls/checks.qss",
    "batch/parameters.qss",
    "batch/file_manager.qss",
    "batch/chart_statistics.qss",
    "batch/footer.qss",
    "batch/preview.qss",
    "batch/presets.qss",
    "batch/method_row.qss",
    "batch/pipeline.qss",
    "batch/results.qss",
    # Keep the existing indicator position after Batch chart statistics.
    "controls/check_indicators.qss",
    "controls/buttons.qss",
    "controls/tab_scrollers.qss",
    "charts/navigation_button.qss",
    "analyzer/file_attachment.qss",
    "controls/button_roles.qss",
    "controls/message_box.qss",
    "dialogs/message.qss",
    "controls/tool_buttons.qss",
    "analyzer/channel_config_rail.qss",
    "analyzer/toolbar.qss",
    "batch/methods.qss",
    "cockpit/toolbar.qss",
    "cockpit/health.qss",
    "cockpit/measurements.qss",
    "cockpit/live_monitor.qss",
    "cockpit/verdict.qss",
    "analyzer/file_rows.qss",
    "analyzer/channel_tree.qss",
    "inspector/panel.qss",
    "inspector/db_reference.qss",
    "dialogs/db_reference_defaults.qss",
    "inspector/presets.qss",
    "analyzer/toast.qss",
    "analyzer/import_notice.qss",
    "dialogs/dbc_choice.qss",
    "dialogs/table_layout.qss",
    "dialogs/heatmap_selection.qss",
    "analyzer/file_dbc.qss",
    "inspector/actions.qss",
    "charts/cards.qss",
    "charts/toolbar.qss",
    "charts/markup_toolbar.qss",
    "charts/cursor.qss",
    "charts/stats_strip.qss",
    "charts/popovers.qss",
    "charts/frf_legend.qss",
    "dialogs/channel_editor.qss",
    "controls/menus.qss",
    "charts/context_menu.qss",
    "ultraview/context_menu.qss",
    "analyzer/status_bar.qss",
    "inspector/help.qss",
    "charts/toolbar_choices.qss",
    "analyzer/view_tabs.qss",
    "charts/hints.qss",
    "analyzer/workspace.qss",
    "cockpit/review.qss",
    # Keep the local SearchField exception after its dialog-wide buttons.
    "dialogs/channel_config.qss",
    # Must follow Inspector choice buttons to preserve the shared signature.
    "controls/segmented_choice.qss",
    "ultraview/page.qss",
    # Must follow the UltraView page base for the island and overlay layers.
    "ultraview/islands.qss",
    "analyzer/recent_open.qss",
)

QSS_THEME_OVERLAYS = {
    # theme id -> ((anchor fragment, overlay fragment), ...). An overlay adds
    # rules only that theme needs and follows its anchor in the cascade, so the
    # default sheet carries no extra bytes. Overlays may set colors only.
    "graphite": (
        ("analyzer/toolbar.qss", "themes/graphite/toolbar_open.qss"),
        ("controls/input_subcontrols.qss", "themes/graphite/combo_item_selection.qss"),
    ),
}


def qss_manifest(theme=None):
    """Return the cascade order for ``theme``: the base list plus its overlays."""
    overlays = QSS_THEME_OVERLAYS.get(theme, ())
    order = []
    for name in QSS_MANIFEST:
        order.append(name)
        order.extend(overlay for anchor, overlay in overlays if anchor == name)
    if len(order) != len(QSS_MANIFEST) + len(overlays):
        raise QssSourceError(f"{QSS_RESOURCE}: overlay anchor missing for theme {theme!r}")
    return tuple(order)


def all_qss_fragments():
    """Every fragment any theme reads; the inventory and frozen build hold all."""
    return QSS_MANIFEST + tuple(
        overlay for pairs in QSS_THEME_OVERLAYS.values() for _anchor, overlay in pairs
    )


class QssFragment(NamedTuple):
    path: str
    first_line: int
    last_line: int  # inclusive, in the concatenated template
    text: str


class QssSourceError(RuntimeError):
    """An application stylesheet resource or substitution is invalid."""


def _read_fragment(path: Path, logical_path: str) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise QssSourceError(f"{logical_path}: invalid UTF-8 at byte {exc.start}") from exc
    except OSError as exc:
        raise QssSourceError(f"{logical_path}: {exc.strerror or type(exc).__name__}") from exc


def iter_qss_fragments(root=None, manifest=None):
    """Yield the UTF-8 fragments in cascade order, with their source ranges."""
    root = (_RESOURCE_ROOT if root is None else Path(root)).resolve()
    manifest = QSS_MANIFEST if manifest is None else manifest
    seen = set()
    first_line = 1
    if not manifest:
        raise QssSourceError(f"{QSS_RESOURCE}: empty fragment manifest")
    for name in manifest:
        logical = PurePosixPath(name)
        path = root / logical
        if (logical.as_posix() != name or "\\" in name or ":" in name
                or ".." in logical.parts or logical.suffix != ".qss"
                or not path.resolve().is_relative_to(root)):
            raise QssSourceError(f"{name}: invalid QSS fragment path")
        if name.casefold() in seen:
            raise QssSourceError(f"{name}: duplicate QSS fragment")
        seen.add(name.casefold())
        text = _read_fragment(path, name)
        if not text.strip():
            raise QssSourceError(f"{name}: empty QSS fragment")
        if not text.endswith("\n"):
            raise QssSourceError(f"{name}: missing final newline")
        line_count = text.count("\n")
        yield QssFragment(name, first_line, first_line + line_count - 1, text)
        first_line += line_count


def read_qss_template(theme=None) -> str:
    """Concatenate the sheet for ``theme``; ``None`` is the base (default) sheet."""
    return "".join(fragment.text for fragment in iter_qss_fragments(manifest=qss_manifest(theme)))


def locate_qss_token(token: str) -> str:
    marker = "{{" + token + "}}"
    for fragment in iter_qss_fragments(manifest=all_qss_fragments()):
        offset = fragment.text.find(marker)
        if offset >= 0:
            line = fragment.text.count("\n", 0, offset) + 1
            return f"{fragment.path}:{line}"
    return QSS_RESOURCE


def merge_qss_values(*groups):
    """Combine independent substitution groups without silent overrides."""
    values = {}
    for group in groups:
        for key, value in group.items():
            if key in values:
                raise QssSourceError(f"{locate_qss_token(key)}: duplicate token {key}")
            values[key] = value
    return values


def validate_qss_inventory(root: Path, manifest=None) -> None:
    """Check exact names (including case) in the source or frozen data tree."""
    manifest = all_qss_fragments() if manifest is None else manifest
    actual = {
        path.relative_to(root).as_posix() for path in root.rglob("*")
        if path.is_file() and path.suffix.lower() == ".qss"
    }
    missing = set(manifest) - actual
    extra = actual - set(manifest)
    if missing or extra:
        raise QssSourceError(f"{QSS_RESOURCE}: missing {sorted(missing)}, unlisted {sorted(extra)}")
    for _fragment in iter_qss_fragments(root, manifest):
        pass


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=validate_qss_inventory.__doc__)
    parser.add_argument("--resource-dir", type=Path, default=_RESOURCE_ROOT)
    args = parser.parse_args()
    try:
        validate_qss_inventory(args.resource_dir)
    except QssSourceError as exc:
        parser.exit(1, f"{exc}\n")
