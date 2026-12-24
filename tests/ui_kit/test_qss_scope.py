"""Guard fragment ownership, cascade order and widget-local QSS overrides."""
import ast
from collections import defaultdict
import re

import pytest

from tests.ui_kit._qss_parse import (
    PACKAGE_ROOT,
    extract_qss_object_names,
    iter_located_qss_rules,
    iter_style_fragments,
    split_selector_list,
)
from tests.ui_kit.test_qss_duplicate_selectors import ALLOWED_DUPLICATE_SELECTORS


SHARED_DOMAINS = {"base", "controls"}
# Namespaces are deliberately limited to existing component families.
DOMAIN_IDS = {
    "analyzer": re.compile(
        r"(?:autoAttachFiles|centralTray|channel(?:Card|Config(?:Apply|Combo|Save)|InsertLine|Search|Tree)"
        r"|file(?:Area|InsertLine|Row|Scroll|TreeInsertLine)|import(?:Notice|ProgressBar)"
        r"|computeProgress|mode(?:ActiveDot|Segment|Zone)|pane(?:Count|Header)|peekOverlay|plotRiskLabel"
        r"|recentOpen|sidePanelStrip|surface(?:HelpButton|StatusBar|TopBar|VersionButton)"
        r"|toast|toolbar|view(?:Overflow|SectionAnchor|Split|Tab))"
    ),
    "batch": re.compile(r"Batch|batchPreviewWarnings$"),
    "charts": re.compile(
        r"ChartOptionsDialog$|DrawerSurface$|SheetSurface$|TickDensitySurface$|chart|cursor(?:Display|Pill)"
        r"|frf(?:Legend|OutputPanel$)"
        r"|markup(?:CloseButton|EditorToolbar|StyleButton)|pgContextMenu$|plot(?:CollapsedRail|SplitDivider)"
        r"|slice(?:DirToggle|Hint|Panel)|tickDensity|timeAxisProvenanceChip$|timeDomainPage$"
        r"|timeViewBottomDock$|xaxisDropHighlight$"
    ),
    "cockpit": re.compile(
        r"batchEventSelect$|cockpit|filterChip$|health(?:Chip|Strip|Summary)|left(?:BatchBar|Pane)"
        r"|live(?:Card|Focus|MonitorSummary|SignalCard)|measurement|review(?:FileName|Preflight|Title)"
        r"|right(?:Metric|PanelPage|VerdictBanner)"
    ),
    "dialogs": re.compile(
        r"ChannelEditorDialog$|DbReferenceDefaultsDialog$|Dbc(?:Choice|Library)|DrawerSurface$|appMessage"
        r"|channel(?:ConfigHtml|ConfigManagerHtml$|Editor|ExportList$|Expr)|dbReferenceDialog|heatmap(?:Selection(?:Action|Context|Dialog|Messages|Note|Table)|Snapshot)"
        r"|tableLayout"
    ),
    "inspector": re.compile(
        r"axis(?:AutoCell|Header|ManualRangePage|Range|Row|SettingsGroup|UnitLine)|dbReference(?!Dialog)"
        r"|(?:fft(?:Time)?|frf|order)(?:Contextual|EffectiveFacts|Facts|ParamsCard|Signal|DelayRetention|DisplayCard"
        r"|Flow|InputDot|OutputDot|SisoBadge|SystemFlow)|inspector|paramsSectionBody|presetRecommendBadge"
        r"|time(?:DomainSettingsCard|RangeFilterCard|RangeToggleRow|Xaxis)|xaxisDropHint"
    ),
    "ultraview": re.compile(r"ultraView"),
}
DOMAIN_ANCHORS = {
    "analyzer": re.compile(r"^(?:FileNavigator|Toolbar)\b"),
    "charts": re.compile(r"^(?:ChartStack|StatsStrip)\b"),
    "dialogs": re.compile(r'\[popupStyle="channel-config"\]'),
    "inspector": re.compile(r'^Inspector\b|\[role="preset-(?:load|save)"\]'),
    "ultraview": re.compile(r'\[chrome="ultraview"\]'),
}

# Exact legacy exceptions with the boundary check that protects their consumers.
UNSCOPED = {
    ("analyzer/channel_tree.qss", "QHeaderView::section"): (
        "Legacy global header chrome also styles nested tables", "test_surface_layering"
    ),
}
# Referencing an owned ID from another domain needs an exact selector and owner.
CROSS_DOMAIN_IDS = {
    "searchFieldIconButton": ("controls/search.qss", "dialogs/channel_config.qss", {
        "QDialog#channelConfigManagerHtml QToolButton#searchFieldIconButton" + state
        for state in ("", ":hover", ":pressed", ":disabled")
    }, "Neutralize dialog-wide button chrome", "test_channel_config_manager"),
    "DrawerSurface": ("charts/popovers.qss", "dialogs/channel_editor.qss", {
        "QDialog#DrawerSurface #ChannelEditorDialog",
    }, "Channel editor mounts in the shared drawer shell", "test_surface_layering"),
    "surfaceStatusBar": ("analyzer/status_bar.qss", "charts/hints.qss", {
        "QStatusBar#surfaceStatusBar QFrame#chartHintBar",
    }, "Chart hints can dock in the status bar", "test_surface_layering"),
    "chartHintBar": ("charts/hints.qss", "analyzer/workspace.qss", {
        "QFrame#chartHintBar",
    }, "Workspace seam changes the edge of the chart hint bar", "test_surface_layering"),
    "ultraViewPage": ("ultraview/page.qss", "charts/hints.qss", {
        "QWidget#ultraViewPage QFrame#chartHintBar QLabel#chartHintContext",
        "QWidget#ultraViewPage QFrame#chartHintBar QLabel#chartHintDiscovery",
    }, "UltraView hosts shared hint rows", "test_ultraview_chrome"),
}

# Descendant matches can reach child dialogs, SearchField icons or nested tabs.
DIALOG_DESCENDANTS = {
    "batch/footer.qss": ({"QDialog#BatchPreviewDialog QPushButton"}, "test_batch_compact_contract"),
    # Only the defaults table's headers and per-row delete actions share chrome.
    "dialogs/db_reference_defaults.qss": ({
        "QDialog#DbReferenceDefaultsDialog QTableWidget#dbReferenceDialogTable " + target
        for target in ("QHeaderView::section", 'QPushButton[role="danger"]',
                       'QPushButton[role="danger"]:hover')
    }, "test_db_reference_controls"),
    "dialogs/message.qss": ({
        f'QDialog#appMessageDialog QPushButton[messageBoxRole="{role}"]{state}'
        for role in ("neutral", "primary", "warning", "danger") for state in ("", ":hover")
    }, "test_message_box_buttons"),
    "charts/popovers.qss": ({
        f"QDialog#ChartOptionsDialog {child}" for child in (
            "QTabBar", "QTabWidget::pane", "QTabBar::tab", "QTabBar::tab:selected",
        )
    }, "test_chart_stack"),
    "dialogs/channel_config.qss": ({
        f"QDialog#channelConfigManagerHtml {button}{state}"
        for button in ("QPushButton", "QToolButton")
        for state in ("", ":hover", ":disabled", '[role="primary"]', '[role="primary"]:hover')
    } | {
        f"QDialog#channelConfigHtml{dialog}Dialog QPushButton{state}"
        for dialog in ("Rename", "Import", "Discard") for state in ("", '[role="primary"]')
    } | {
        f"QDialog#channelConfigHtml{dialog}Dialog {control}{state}"
        for dialog, control in (("Rename", "QLineEdit"), ("Import", "QComboBox"))
        for state in ("", ":focus")
    }, "test_channel_config_manager"),
    "dialogs/channel_editor.qss": ({
        '#ChannelEditorDialog QGroupBox',
        '#ChannelEditorDialog QGroupBox::title',
        '#ChannelEditorDialog QPushButton[role="create"]',
        '#ChannelEditorDialog QPushButton[role="create"]:hover',
        '#ChannelEditorDialog QPushButton[role="danger"]',
        '#ChannelEditorDialog QPushButton[role="danger"]:hover',
    }, "test_channel_editor"),
}


def _wide_dialog_target(selector, dialog_ids):
    # A named container in the middle doesn't narrow the final target to an ID.
    # Keep attribute values (including spaces, > and #) out of this decision.
    chain = re.split(r"[\s>+~]+", re.sub(r"\[[^]]*\]", "[]", selector))
    if len(chain) < 2 or "#" in chain[-1]:
        return False
    for ancestor in chain[:-1]:
        if re.match(r"QDialog\b", ancestor):
            return True
        for name in re.findall(r"#([\w-]+)", ancestor):
            if name in dialog_ids or name.endswith("Dialog"):
                return True
    return False


def fragment_scope_errors(parts):
    parts = list(parts)
    # Match #id even when QDialog is only declared in another fragment.
    dialog_ids = {
        name for part in parts for _, group, _ in iter_located_qss_rules(part.text)
        for name in re.findall(r"\bQDialog#([\w-]+)", group)
    }
    errors = []
    ids = defaultdict(lambda: defaultdict(list))
    scopes = set()
    wide = set()
    for part in parts:
        domain = part.path.split("/")[0]
        for line, group, _body in iter_located_qss_rules(part.text):
            location = f"{part.path}:{line}"
            for selector in split_selector_list(group):
                names = extract_qss_object_names(selector)
                is_cross_domain_exception = False
                for name in sorted(names):
                    ids[name][domain].append((part.path, location, selector))
                    exception = CROSS_DOMAIN_IDS.get(name)
                    if exception and part.path == exception[1] and selector in exception[2]:
                        is_cross_domain_exception = True
                if domain not in SHARED_DOMAINS:
                    anchor = DOMAIN_ANCHORS.get(domain)
                    has_owned_id = any(DOMAIN_IDS[domain].match(name) for name in names)
                    if not (has_owned_id or is_cross_domain_exception or (anchor and anchor.search(selector))):
                        scopes.add((part.path, selector))
                        if (part.path, selector) not in UNSCOPED:
                            errors.append(f"{location}: selector {selector!r} has no {domain} anchor")
                if _wide_dialog_target(selector, dialog_ids):
                    wide.add((part.path, selector))
                    allowed, _test = DIALOG_DESCENDANTS.get(part.path, (set(), ""))
                    if selector not in allowed:
                        errors.append(f"{location}: {selector!r} can match nested dialog controls")
    for name, owners in ids.items():
        if len(owners) < 2:
            continue
        exception = CROSS_DOMAIN_IDS.get(name)
        if exception:
            owner, client, allowed, _reason, _test = exception
            owner_domain = owner.split("/")[0]
            owner_entries = owners.get(owner_domain, [])
            owner_location = owner_entries[0][1] if owner_entries else owner
            for domain, entries in owners.items():
                if domain == owner_domain:
                    continue
                for path, location, selector in entries:
                    if path != client or selector not in allowed:
                        errors.append(f"{location}: {selector!r} crosses #{name} owned at {owner_location}")
        else:
            details = ", ".join(f"{hits[0][1]} ({hits[0][2]})" for hits in owners.values())
            errors.append(f"#{name} spans domains at {details}")
    errors.extend(f"stale unscoped exception {key!r}" for key in UNSCOPED.keys() - scopes)
    for path, (allowed, _test) in DIALOG_DESCENDANTS.items():
        errors.extend(f"stale nested-dialog exception {path}: {sel!r}" for sel in allowed if (path, sel) not in wide)
    for name, (_owner, client, allowed, _reason, _test) in CROSS_DOMAIN_IDS.items():
        domain = client.split("/")[0]
        live = {sel for path, _, sel in ids[name][domain] if path == client}
        errors.extend(f"stale cross-domain exception {client}: {sel!r}" for sel in allowed - live)
    return errors


def excessive_duplicate_selectors(parts):
    locations = defaultdict(list)
    for part in parts:
        for line, group, _body in iter_located_qss_rules(part.text):
            for selector in split_selector_list(group):
                locations[selector].append(f"{part.path}:{line}")
    return [
        f"{selector}: {', '.join(hits)}"
        for selector, hits in locations.items()
        if len(hits) > DUPLICATE_LIMITS.get(selector, 2 if selector in ALLOWED_DUPLICATE_SELECTORS else 1)
    ]


DUPLICATE_LIMITS = {"QFrame#ultraViewUnplacedTray": 3, "QFrame#ultraViewCompareRail": 3}


def test_business_fragments_have_owned_anchors():
    errors = fragment_scope_errors(iter_style_fragments())
    assert not errors, "\n".join(errors)


def test_existing_duplicate_selectors_may_not_gain_an_occurrence():
    errors = excessive_duplicate_selectors(iter_style_fragments())
    assert not errors, "\n".join(errors)


def cascade_order_errors(parts):
    order = {part.path: index for index, part in enumerate(parts)}
    return [f'{before} must precede {after}' for before, after in (
        ('inspector/actions.qss', 'controls/segmented_choice.qss'),
        ('ultraview/page.qss', 'ultraview/islands.qss'),
        ('controls/search.qss', 'dialogs/channel_config.qss'),
    ) if before not in order or after not in order or order[before] >= order[after]]


def test_manifest_honors_cascade_dependencies():
    parts = list(iter_style_fragments())
    assert not cascade_order_errors(parts)
    assert any('inspector/actions.qss must precede controls/segmented_choice.qss' in error
               for error in cascade_order_errors(reversed(parts)))


def _with_appended_rule(parts, path, rule):
    return [part._replace(text=part.text + '\n' + rule + '\n') if part.path == path else part
            for part in parts]


@pytest.mark.parametrize('rule', [
    'QToolButton {}',
    'QWidget#BatchMethodGroup QPushButton[batchMethod], QPushButton[role="primary"] {}',
])
def test_bare_business_selector_and_out_of_scope_comma_branch_are_rejected(rule):
    parts = _with_appended_rule(iter_style_fragments(), 'batch/methods.qss', rule)
    assert any('batch/methods.qss:' in error and 'no batch anchor' in error
               for error in fragment_scope_errors(parts))


def test_existing_cross_domain_id_cannot_gain_a_new_selector():
    parts = _with_appended_rule(iter_style_fragments(), 'dialogs/channel_config.qss',
                                'QToolButton#searchFieldIconButton:checked {}')
    errors = fragment_scope_errors(parts)
    assert any('dialogs/channel_config.qss:' in error and 'controls/search.qss:' in error
               and 'QToolButton#searchFieldIconButton:checked' in error for error in errors)


def test_existing_duplicate_cannot_gain_an_occurrence():
    parts = _with_appended_rule(iter_style_fragments(), 'ultraview/islands.qss',
                                'QFrame#ultraViewUnplacedTray {}')
    errors = excessive_duplicate_selectors(parts)
    assert any('QFrame#ultraViewUnplacedTray' in error and 'ultraview/page.qss:' in error
               and 'ultraview/islands.qss:' in error for error in errors)


class _LocalStyles(ast.NodeVisitor):
    def __init__(self):
        self.scope = []
        self.calls = defaultdict(list)

    def _visit_scope(self, node):
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_ClassDef = visit_FunctionDef = visit_AsyncFunctionDef = _visit_scope

    def visit_Call(self, node):
        # ``set_themed_style(widget, template)`` installs the same widget-local
        # sheet, rebuilt on theme changes; it counts against the same owner.
        if isinstance(node.func, ast.Name) and node.func.id == 'set_themed_style' and node.args:
            value = node.args[1] if len(node.args) > 1 else None
            if not (isinstance(value, ast.Constant) and value.value == ''):
                scope = '.'.join(self.scope) or '<module>'
                self.calls[(scope, ast.unparse(node.args[0]))].append(node.lineno)
        elif isinstance(node.func, ast.Attribute) and node.func.attr == 'setStyleSheet':
            value = node.args[0] if node.args else None
            scope = '.'.join(self.scope) or '<module>'
            # Qt resets are not local overrides. Application installation has
            # its own test asserting a single install after successful rendering.
            if not (isinstance(value, ast.Constant) and value.value == ''):
                target = ast.unparse(node.func.value)
                self.calls[(scope, target)].append(node.lineno)
        self.generic_visit(node)


def _local_style_calls(text):
    visitors = _LocalStyles()
    visitors.visit(ast.parse(text))
    return visitors.calls


def _excess_local_styles(path, text, allowed):
    return [f'{path}:{line}: {scope}: {target}.setStyleSheet can override application QSS'
            for (scope, target), hits in _local_style_calls(text).items()
            for line in hits[allowed.get((scope, target), 0):]]


# Local chrome inventory. Count each receiver in its owning function so an
# unrelated removal cannot offset a new override elsewhere.
LOCAL_STYLES = {
    'acquisition_ui/review_modal.py': {
        ('ReviewModal._build_ui', 'banner'): 1,
    },
    'acquisition_ui/widgets/escalation_bar.py': {
        ('EscalationBar._apply_level_style', 'self'): 1,
        ('EscalationBar._apply_level_style', 'self._dot'): 1,
        ('EscalationBar._apply_level_style', 'self._message'): 1,
    },
    'acquisition_ui/widgets/health_popover.py': {
        ('HealthPopover.__init__', 'self._note'): 1,
        ('HealthPopover.set_rows', 'led'): 1,
    },
    'acquisition_ui/widgets/health_strip.py': {
        ('HealthChip.set_level', 'self._led'): 1,
        ('PreflightPill._set_led', 'self._led'): 1,
    },
    # Runtime signal swatches and checklist presentation.
    'acquisition_ui/widgets/live_cards.py': {
        ('LiveSignalCard._apply_trace_color', 'self._swatch_label'): 1,
        ('LiveCardGrid._build_disconnected_canvas', 'self._checklist_frame'): 1,
        ('LiveCardGrid.set_connection_checklist', 'led'): 1,
        ('LiveCardGrid.set_connection_checklist', 'value'): 1,
    },
    'batch_render_qt/_builder.py': {
        ('_SceneBuilder._new_widget', 'widget'): 1,
    },
    'ui/analysis_section_page.py': {
        ('AnalysisSectionPage.__init__', 'self._prepare_banner'): 1,
        ('AnalysisSectionPage.__init__', 'self._compare_row'): 1,
    },
    'ui/chart_stack/cards.py': {
        ('_TimePlotDiagnosticsPill.__init__', 'self'): 1,
        ('_ChartCard.set_focus_marker', 'bar'): 1,
        ('_ChartChoiceMotionMixin._apply_choice_motion_chrome', 'toolbar'): 1,
    },
    'ui/chart_stack/cursor_pill.py': {
        ('_CursorDisplayModeControl.__init__', 'self'): 1,
        ('CursorPill.__init__', 'self._pin_btn'): 1,
        ('CursorPill.__init__', 'self._close_btn'): 1,
    },
    'ui/chart_stack/stack.py': {
        ('ChartStack.attach_view_tabbar', 'host'): 1,
    },
    'ui/chart_stack/toolbar.py': {
        ('ToolbarScrollHost.__init__', 'self'): 1,
    },
    'ui/chart_stack/ultraview/author_chrome.py': {
        ('ToolFlyoutSurface.__init__', 'self._scroll'): 1,
        ('PointerPopover.set_mode', 'mark'): 1,
        ('StickyPopover._build_palette', 'button'): 1,
        ('_ShapeCellButton.__init__', 'self'): 1,
        ('_CatalogRow.__init__', 'self'): 1,
        ('ShapePopover._build_cells', 'divider'): 1,
        ('_ConnectorCellButton.__init__', 'self'): 1,
        ('_DrawPresetButton.__init__', 'self'): 1,
        ('_DrawSessionButton.__init__', 'self'): 1,
        ('DrawPopover._build_rows', 'divider'): 1,
        ('DrawPopover._build_rows', 'button'): 1,
        ('_PreviewChoiceButton.__init__', 'self'): 1,
        ('_SwatchChip.__init__', 'self'): 1,
    },
    'ui/chart_stack/ultraview/author_widgets.py': {
        ('StickyNoteWidget._apply_palette', 'self'): 1,
        ('BoardTextEditor._apply_style', 'self'): 1,
    },
    'ui/chart_stack/ultraview/tool_rail.py': {
        ('_prepare_rail_pass_through', 'widget'): 1,
        ('ToolRail._add_rail_divider', 'divider'): 1,
    },
    'ui/drawers/batch/analysis_panel.py': {
        ('AnalysisPanel.__init__', 'self._params_title'): 1,
    },
    'ui/drawers/batch/method_buttons.py': {
        ('MethodButtonGroup._apply_motion_chrome', 'self'): 1,
    },
    'ui/drawers/batch/output_panel.py': {
        ('OutputPanel.__init__', 'self'): 1,
        ('OutputPanel.__init__', 'self._btn_restore_defaults'): 1,
        ('OutputPanel.__init__', 'self._btn_output_settings'): 1,
        ('OutputPanel.__init__', 'self._output_summary'): 1,
        ('OutputPanel.__init__', 'self._data_only_note'): 1,
        ('OutputPanel.__init__', 'self._xlsx_warning'): 1,
        ('OutputPanel.__init__', 'self._output_settings'): 1,
        ('OutputPanel.__init__', 'self._output_preview'): 1,
        ('OutputPanel._build_render_style_row', 'self._render_style_summary'): 1,
        ('OutputPanel._build_render_style_row', 'self._btn_render_style'): 1,
        ('OutputPanel._flatten_axis_group_chrome', 'axis_group'): 1,
    },
    'ui/drawers/batch/preview_dialog.py': {
        ('BatchPreviewDialog.__init__', 'self._image'): 1,
    },
    'ui/drawers/batch/sheet.py': {
        ('BatchSheet.__init__', 'self._handoff_notice'): 1,
        ('BatchSheet.__init__.scrolling_pane', 'scroll'): 1,
    },
    'ui/drawers/batch/signal_picker.py': {
        ('SignalPickerPopup.__init__', 'self._overflow_label'): 1,
        ('SignalPickerPopup.__init__', 'self._arrow_button'): 1,
        ('SignalPickerPopup.__init__', 'self._popup'): 1,
        ('SignalPickerPopup.__init__', 'self._surface'): 1,
        ('SignalPickerPopup.__init__', 'self._list'): 1,
        ('SignalPickerPopup.__init__', 'self._empty_label'): 1,
        ('SignalPickerPopup.__init__', 'self._notice'): 1,
        ('SignalPickerPopup.__init__', 'self._foot'): 1,
        ('SignalPickerPopup._apply_trigger_style', 'self._trigger'): 3,
        ('SignalPickerPopup._set_summary_placeholder', 'self._summary_label'): 1,
    },
    'ui/expression_help.py': {
        ('ReferenceHelpPopup.__init__', 'self'): 1,
    },
    'ui/inspector_sections/_helpers.py': {
        ('_configure_form', 'parent'): 1,
    },
    'ui/inspector_sections/collapsible.py': {
        ('_CollapsibleParamSection.__init__', 'self.btn_collapser'): 1,
        ('_CollapsibleParamSection.__init__', 'self._summary'): 1,
    },
    'ui/inspector_sections/persistent_top.py': {
        ('PersistentTop.__init__', 'self.btn_range_max'): 1,
    },
    'ui/inspector_sections/presets.py': {
        ('_PresetHoverCard.__init__', 'self'): 1,
    },
    'ui/inspector_sections/time_filter.py': {
        ('FilterPanel.__init__', 'self'): 1,
        ('FilterPanel.__init__', 'self._title_label'): 1,
        ('FilterPanel.__init__', 'c'): 1,
        ('FilterPanel.__init__', 'w'): 1,
    },
    'ui/main_window/window.py': {
        ('MainWindow._set_status_hint_text_visible', 'label'): 1,
    },
    'ui/markup/thumbnail.py': {
        ('CopyThumbnail.__init__', 'self'): 1,
    },
    'ui/markup/toolbar.py': {
        ('build_toolbar', 'style_menu'): 1,
        ('build_toolbar', 'done_btn'): 1,
        ('build_style_panel', 'panel'): 1,
        ('build_style_panel', 'button'): 2,
    },
    'ui/pg_canvas/context_menu.py': {
        ('_PgContextInlinePanel.__init__', 'self'): 1,
        ('_PgContextInlinePanel._build_range_row', 'dash'): 1,
        ('_PgCustomActionButton.__init__', 'self'): 1,
        ('_PgCustomActionButton._expand_action_list', 'card'): 1,
        ('_add_mouse_mode_toggle_row', 'row'): 1,
    },
    'ui/pg_canvas/pinned_cursor_overlay.py': {
        ('PinnedAxisLabel._sync_chrome', 'self._caption'): 1,
        ('PinnedAxisLabel._sync_member_chrome', 'button'): 1,
    },
    'ui/quickref_panel.py': {
        ('_GroupCard._build_row', 'bar'): 1,
        ('QuickRefPanel.__init__', 'self'): 1,
    },
    'ui/toolbar.py': {
        ('_make_sep', 'sep'): 1,
        ('Toolbar._apply_motion_chrome', 'host'): 1,
    },
    'ui/widgets/expression_check_tip.py': {
        ('ExpressionCheckTip.__init__', 'self.body_label'): 1,
        ('ExpressionCheckTip.show_message', 'self.title_label'): 1,
    },
    # Private popup shell and viewport chrome.
    'ui_kit/combo_popup_shell.py': {
        ('_apply_shell', 'window'): 1,
        ('_apply_view_chrome', 'view'): 1,
        ('_apply_view_chrome', 'viewport'): 1,
    },
    'ui_kit/glass_tooltip.py': {
        ('_GlassTooltipPopup.__init__', 'self._scroll'): 1,
        ('_GlassTooltipPopup._set_emphasized', 'self._label'): 1,
    },
    'ui_kit/menu_button.py': {
        ('attach_menu', 'button'): 1,
    },
    'ui_kit/stylesheet.py': {
        ('apply_stylesheet', 'app'): 1,
    },
    # Application-level rollback after a failed Windows theme switch, not a
    # widget override: it puts back the sheet apply_stylesheet had installed.
    'ui_kit/theme_runtime.py': {
        ('switch_theme', 'app'): 1,
    },
    # The one applier behind set_themed_style; each owner's call is counted
    # at its own set_themed_style site above, never here.
    'ui_kit/theme_paint.py': {
        ('refresh_themed_style', 'widget'): 1,
    },
    'ui_kit/widgets/segmented_choice.py': {
        ('SegmentedChoice._apply_motion_chrome', 'self'): 1,
    },
    # Motion uses a painted plate under the selected control.
    'ui_kit/widgets/selection_indicator.py': {
        ('_SelectionPlate.__init__', 'self'): 1,
    },
}


def test_widget_local_qss_is_a_per_owner_ratchet():
    errors = []
    for path in PACKAGE_ROOT.rglob('*.py'):
        text = path.read_text(encoding='utf-8')
        if 'setStyleSheet' not in text and 'set_themed_style' not in text:
            continue
        name = path.relative_to(PACKAGE_ROOT).as_posix()
        allowed = LOCAL_STYLES.get(name, {})
        errors.extend(_excess_local_styles(name, text, allowed))
    for name, allowed in LOCAL_STYLES.items():
        path = PACKAGE_ROOT / name
        calls = _local_style_calls(path.read_text(encoding="utf-8")) if path.is_file() else {}
        errors.extend(f"{name}: shrink stale QSS allowance for {key}" for key, limit in allowed.items()
                      if len(calls.get(key, ())) < limit)
    assert not errors, '\n'.join(errors)


def test_local_static_override_cannot_hide_behind_a_reset_or_another_owner():
    text = '''
def build(button):
    button.setStyleSheet("")
    button.setStyleSheet("color: red;")
'''
    errors = _excess_local_styles('some_widget.py', text, {('other', 'button'): 1})
    assert errors == ['some_widget.py:4: build: button.setStyleSheet can override application QSS']
    assert not _excess_local_styles('some_widget.py', text, {('build', 'button'): 1})


def test_private_combo_shell_and_dynamic_plot_swatch_have_local_owners():
    for name in ('ui_kit/combo_popup_shell.py', 'acquisition_ui/widgets/live_cards.py'):
        allowed = LOCAL_STYLES[name]
        assert allowed
        assert not _excess_local_styles(name, (PACKAGE_ROOT / name).read_text(encoding='utf-8'), allowed)


@pytest.mark.parametrize("selector", [
    "#channelConfigManagerHtml QLineEdit",
    "QDialog#channelConfigManagerHtml > QToolButton",
    "#channelConfigManagerHtml>QWidget>QToolButton:hover",
    "QDialog#channelConfigManagerHtml QFrame#channelConfigHtmlHeader QLineEdit",
    '#channelConfigManagerHtml[active="true"] QWidget > QPushButton[role="primary"]',
    "QDialog#channelConfigManagerHtml QLineEdit#channelConfigHtmlConfigSearch, "
    "#channelConfigManagerHtml QLineEdit",
])
def test_dialog_descendants_cannot_bypass_nested_control_guard(selector):
    parts = _with_appended_rule(iter_style_fragments(), "dialogs/channel_config.qss",
                                selector + " { min-height: 55px; }")
    assert any("dialogs/channel_config.qss:" in error and "nested dialog controls" in error
               for error in fragment_scope_errors(parts))


def test_dialog_descendant_with_an_explicit_target_stays_scoped():
    parts = _with_appended_rule(iter_style_fragments(), "dialogs/channel_config.qss",
                                "#channelConfigManagerHtml > QWidget QLineEdit#channelConfigHtmlConfigSearch:focus {}")
    assert not fragment_scope_errors(parts)
