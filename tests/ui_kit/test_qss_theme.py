"""Exercise color substitution through startup, widget paint and icon caches."""
import json
from pathlib import Path
import re
import subprocess
import sys
from types import MappingProxyType

from mf4_analyzer.ui_kit.control_style import CONTROL_QSS_TOKENS, CONTROL_THEME_COLORS
from mf4_analyzer.ui_kit.themes.import_feedback import IMPORT_FEEDBACK_COLORS


REPO = Path(__file__).resolve().parents[2]
_PROBE = r'''
import hashlib
import json
from pathlib import Path
import runpy
import sys
from types import MappingProxyType, ModuleType

mode, cache = sys.argv[1:]
kit = Path('mf4_analyzer/ui_kit/themes')
# Install a per-process test group before any ui_kit or widget module reads it.
if mode in ('badge', 'accent', 'primary'):
    filename, group, key, value = {
        'badge': ('import_feedback', 'IMPORT_FEEDBACK_COLORS', 'IMPORT_BADGE_WARN_INK', '#c31db6'),
        'accent': ('precision_light', 'CONTROL_COLORS', 'CONTROL_ACCENT', '#15826a'),
        'primary': ('precision_light', 'CONTROL_ROLE_COLORS', 'CONTROL_PRIMARY_BORDER', '#15826a'),
    }[mode]
    name = 'mf4_analyzer.ui_kit.themes.' + filename
    module = ModuleType(name)
    theme_values = runpy.run_path(str(kit / (filename + '.py')), run_name=name)
    module.__dict__.update({k: v for k, v in theme_values.items() if not k.startswith('__')})
    setattr(module, group, MappingProxyType({**getattr(module, group), key: value}))
    sys.modules[name] = module

from PyQt5.QtCore import QSize
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import QApplication, QPushButton, QToolButton, QVBoxLayout, QWidget
from mf4_analyzer.io.import_diagnostics import make_import_issue, set_import_diagnostics
from mf4_analyzer.ui.drawers.batch.method_buttons import _GroupingCard
from mf4_analyzer.ui.file_navigator import FileNavigator, _dbc_chip_icon
from mf4_analyzer.ui.widgets.import_notice import ImportNoticeCard
from mf4_analyzer.ui_kit import icons, stylesheet
from mf4_analyzer.ui_kit.control_style import set_control_role
from mf4_analyzer.ui_kit.layout_diagnostics import qss_identity
from tests.ui.test_file_navigator import FakeFd

cache = Path(cache)
cache.mkdir(exist_ok=True)
if mode == 'read-only':
    def cache_directory():
        raise PermissionError('read-only test cache')
else:
    def cache_directory():
        return cache
icons._icon_cache_dir = cache_directory
app = QApplication([])
app.setStyle('Fusion')
stylesheet.load_stylesheet(app)
paths = icons.ensure_icon_cache()

host = QWidget()
host.resize(720, 580)
layout = QVBoxLayout(host)
nav = FileNavigator(host)
layout.addWidget(nav, 1)
fd = FakeFd('source.mf4')
fd.source_metadata = {}
set_import_diagnostics(fd.source_metadata, [make_import_issue('single_sample', '单点通道', count=2)])
nav.add_file('source', fd)
row = nav.file_row_for('source')
badge = row.findChild(QToolButton, 'fileRowImportDetails')
assert badge.property('importState') == 'warn'
primary = QPushButton('打开', host)
set_control_role(primary, 'primary')
layout.addWidget(primary)
painted = _GroupingCard('分组', 'none', host)
painted.setChecked(True)
layout.addWidget(painted)
notice = ImportNoticeCard(host)
notice.set_reduced_motion(True)
host.show()
app.processEvents()
notice.show_notice(row.import_notice(), badge)
notice._hold.stop()
app.processEvents()

def image_info(image, key):
    result = set()
    digest = hashlib.sha256()
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            digest.update(color.rgba().to_bytes(4, 'little'))
            if color.alpha() == 255:
                result.add(color.name())
    return {'sha': digest.hexdigest(), 'size': [image.width(), image.height()],
            'expected_ink': QColor(key).name() in result}

dbc, dbc_size = _dbc_chip_icon('strong', True)
primary_ink = '#15826a' if mode == 'primary' else '#1769e0'
painted_ink = '#15826a' if mode == 'accent' else '#1769e0'
badge_ink = '#c31db6' if mode == 'badge' else '#956b37'
print(json.dumps({
    'badge': image_info(badge.icon().pixmap(QSize(24, 24)).toImage(), badge_ink),
    'notice': image_info(notice.grab().toImage(), '#b45309'),
    'dbc': image_info(dbc.pixmap(dbc_size * 2).toImage(), '#15803d'),
    'primary': image_info(primary.grab().toImage(), primary_ink),
    'painted': image_info(painted.grab().toImage(), painted_ink),
    'theme': qss_identity()['qss_theme_sha256'],
    'sheet': hashlib.sha256(app.styleSheet().encode()).hexdigest(),
    'paths': paths,
    'cache_mtimes': {p.name: p.stat().st_mtime_ns for p in cache.glob('*.png')},
}))
notice.dismiss()
host.close()
'''


def _run_probe(mode, cache):
    result = subprocess.run(
        [sys.executable, '-c', _PROBE, mode, str(cache)], cwd=REPO,
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    return json.loads(result.stdout.splitlines()[-1])


def test_theme_color_groups_are_read_only_have_valid_colors_and_keep_layout_separate():
    assert all(re.fullmatch(r'#[0-9a-fA-F]{6}', value) for value in CONTROL_THEME_COLORS.values())
    assert set(IMPORT_FEEDBACK_COLORS) <= set(CONTROL_THEME_COLORS)
    assert 'CONTROL_H_BASE' not in CONTROL_THEME_COLORS
    assert CONTROL_QSS_TOKENS['CONTROL_H_BASE'] == '32px'
    assert isinstance(CONTROL_THEME_COLORS, MappingProxyType)
    assert isinstance(IMPORT_FEEDBACK_COLORS, MappingProxyType)


def test_import_badge_only_and_shared_accent_use_the_same_theme_as_the_widgets(tmp_path):
    default = _run_probe('default', tmp_path)
    warm = _run_probe('default', tmp_path)
    badge = _run_probe('badge', tmp_path)
    accent = _run_probe('accent', tmp_path)
    primary = _run_probe('primary', tmp_path)
    read_only = _run_probe('read-only', tmp_path)
    assert default == warm
    assert badge['badge']['expected_ink'] and default['badge']['expected_ink']
    assert badge['badge']['sha'] != default['badge']['sha']
    for widget in ('notice', 'dbc', 'primary', 'painted'):
        assert badge[widget] == default[widget]
    assert badge['sheet'] == default['sheet']
    assert badge['theme'] != default['theme']
    assert badge['cache_mtimes'] == default['cache_mtimes']
    assert accent['theme'] != default['theme'] and accent['sheet'] != default['sheet']
    assert accent['painted']['sha'] != default['painted']['sha']
    assert accent['painted']['expected_ink'] and default['painted']['expected_ink']
    # Roles are split: the shared accent no longer recolors the primary action,
    # and the primary border recolors only the primary action (spec §3.2 T2.5).
    assert accent['primary'] == default['primary']
    assert primary['theme'] != default['theme'] and primary['sheet'] != default['sheet']
    assert primary['primary']['sha'] != default['primary']['sha']
    assert primary['primary']['expected_ink']
    for widget in ('badge', 'notice', 'dbc', 'painted'):
        assert primary[widget] == default[widget]
    assert primary['paths'] == default['paths']
    for widget in ('badge', 'notice', 'dbc', 'primary', 'painted'):
        assert accent[widget]['size'] == badge[widget]['size'] == default[widget]['size']
    changed = {key for key, path in accent['paths'].items() if path != default['paths'][key]}
    assert changed == {'ICON_SPIN_UP_HOVER', 'ICON_SPIN_DOWN_HOVER', 'ICON_COMBO_DOWN_HOVER'}
    assert all('15826a' in Path(accent['paths'][key]).name for key in changed)
    assert all('/resources/qss_icons/' in path for path in read_only['paths'].values())
    assert read_only['cache_mtimes'] == accent['cache_mtimes']


def test_qss_query_locates_the_import_badge_from_a_qt_free_python():
    result = subprocess.run(
        [sys.executable, '-S', str(REPO / 'scripts/inspect_qss.py'), 'fileRowImportDetails'],
        cwd=REPO, check=True, capture_output=True, text=True, timeout=20,
    )
    assert 'analyzer/file_rows.qss:' in result.stdout and '[flash="true"]' in result.stdout
    assert 'themes/import_feedback.py:' in result.stdout.replace('\\', '/')
    assert 'self._btn_import_details = QToolButton' in result.stdout
    assert 'tests/ui_kit/test_qss_theme.py:' in result.stdout
    assert re.search(r'value .*themes/import_feedback\.py:\d+\s+"IMPORT_BADGE_WARN_INK"', result.stdout)
    assert 'def _refresh_import_state(' in result.stdout
    assert '_import_badge()[notice.tone]' in result.stdout


def test_qss_query_finds_bare_widget_types():
    result = subprocess.run(
        [sys.executable, '-S', str(REPO / 'scripts/inspect_qss.py'), 'QPushButton'],
        cwd=REPO, check=True, capture_output=True, text=True, timeout=20,
    )
    rules = [line for line in result.stdout.splitlines() if re.match(r'^\d+ ', line)]
    assert any('controls/buttons.qss:' in line and '  QPushButton  [rest]' in line for line in rules)
    assert any('batch/methods.qss:' in line and 'QPushButton[batchMethod]:pressed' in line for line in rules)
    assert not any('  QToolButton  ' in line for line in rules)
    # Constructor sites for a Qt type are noise here: the query stays on rules and values.
    assert not any(line.startswith('python ') for line in result.stdout.splitlines())
