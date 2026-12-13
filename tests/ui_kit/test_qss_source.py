"""The application and offline tools share one strict QSS source."""
from pathlib import Path

import pytest

from mf4_analyzer.ui_kit import qss_source, stylesheet
from mf4_analyzer.ui_kit.icons import QSS_ICON_KEYS


def test_application_template_is_readable():
    assert 'QMainWindow' in qss_source.read_qss_template()


@pytest.mark.parametrize('key', ['CONTROL_ACENT', 'ICON_COMBO_DWON_REST'])
def test_unknown_key_aborts_before_install(monkeypatch, key):
    monkeypatch.setattr(stylesheet, 'read_qss_template', lambda *_theme: '{{' + key + '}}')
    monkeypatch.setattr(stylesheet, 'ensure_icon_cache', dict)
    with pytest.raises(qss_source.QssSourceError, match=key):
        stylesheet.load_stylesheet(None)


def test_mapping_collision_aborts_even_if_values_agree():
    with pytest.raises(qss_source.QssSourceError, match='duplicate.*CONTROL_ACCENT'):
        stylesheet.render_application_qss('{{CONTROL_ACCENT}}', {'CONTROL_ACCENT': '#1769E0'})


def test_all_registered_icons_resolve():
    icon_paths = {key: '/fixed/' + key + '.png' for key in QSS_ICON_KEYS}
    rendered = stylesheet.render_application_qss(qss_source.read_qss_template(), icon_paths)
    assert '{{' not in rendered and '}}' not in rendered


def test_read_error_reports_logical_source(tmp_path):
    path = tmp_path / 'missing.qss'
    with pytest.raises(qss_source.QssSourceError, match='missing.qss') as error:
        qss_source._read_fragment(path, 'missing.qss')
    assert str(tmp_path) not in str(error.value)


def test_bad_encoding_reports_logical_source(tmp_path):
    path = tmp_path / 'bad.qss'
    path.write_bytes(b'\xff')
    with pytest.raises(qss_source.QssSourceError, match='bad.qss.*UTF-8'):
        qss_source._read_fragment(Path(path), 'bad.qss')


def test_manifest_matches_source_inventory_and_rule_boundaries():
    from tests.ui_kit._qss_parse import iter_located_qss_rules, iter_qss_rule_blocks

    qss_source.validate_qss_inventory(qss_source._RESOURCE_ROOT)
    parts = list(qss_source.iter_qss_fragments())
    combined = [rule for part in parts for rule in iter_qss_rule_blocks(part.text)]
    assert combined == list(iter_qss_rule_blocks(qss_source.read_qss_template()))
    for part in parts:
        assert list(iter_located_qss_rules(part.text)), part.path
    assert parts[0].first_line == 1
    for left, right in zip(parts, parts[1:]):
        assert left.last_line + 1 == right.first_line


@pytest.mark.parametrize('left,right', [
    ('/* heading\n', 'ends */\nQWidget {}\n'),
    ('QPushButton,\n', 'QToolButton {}\n'),
    ('QWidget {\n', 'color: red; }\n'),
])
def test_equal_join_does_not_make_a_split_rule_or_comment_valid(left, right):
    from tests.ui_kit._qss_parse import iter_located_qss_rules

    assert list(iter_located_qss_rules(left + right))
    with pytest.raises(ValueError):
        list(iter_located_qss_rules(left))


@pytest.mark.parametrize('names,message', [
    (('control.qss', 'control.qss'), 'duplicate'),
    (('../control.qss',), 'invalid'),
    (('/control.qss',), 'invalid'),
    (('missing.qss',), 'missing.qss'),
    (('empty.qss',), 'empty'),
    (('unterminated.qss',), 'final newline'),
])
def test_fragment_validation(names, message, tmp_path):
    for name, value in {'control.qss': 'QWidget {}\n', 'empty.qss': '\n',
                        'unterminated.qss': 'QWidget {}'}.items():
        (tmp_path / name).write_text(value, encoding='utf-8')
    with pytest.raises(qss_source.QssSourceError, match=message):
        list(qss_source.iter_qss_fragments(tmp_path, names))


def test_inventory_rejects_orphans_and_wrong_case(tmp_path):
    (tmp_path / 'Control.qss').write_text('QWidget {}\n', encoding='utf-8')
    (tmp_path / 'orphan.qss').write_text('QWidget {}\n', encoding='utf-8')
    with pytest.raises(qss_source.QssSourceError, match='control.qss.*unlisted.*Control.qss.*orphan.qss'):
        qss_source.validate_qss_inventory(tmp_path, ('control.qss',))


def test_missing_production_fragment_stops_before_icon_preparation(tmp_path, monkeypatch):
    def unexpected_icon_preparation():
        pytest.fail('missing QSS should be detected before preparing icons')

    monkeypatch.setattr(qss_source, '_RESOURCE_ROOT', tmp_path)
    monkeypatch.setattr(stylesheet, 'ensure_icon_cache', unexpected_icon_preparation)
    with pytest.raises(qss_source.QssSourceError, match='base/surfaces.qss'):
        stylesheet.load_stylesheet(None)


def test_manifest_rejects_symlinks_that_leave_the_resource_tree(tmp_path):
    target = tmp_path / 'outside.qss'
    target.write_text('QWidget {}\n', encoding='utf-8')
    root = tmp_path / 'resources'
    root.mkdir()
    try:
        (root / 'link.qss').symlink_to(target)
    except OSError as exc:
        pytest.skip(f'symlinks are unavailable: {exc}')
    with pytest.raises(qss_source.QssSourceError, match='link.qss.*invalid'):
        list(qss_source.iter_qss_fragments(root, ('link.qss',)))
