#!/usr/bin/env python3
"""Locate QSS rules and Python references without importing Qt."""
from __future__ import annotations

import argparse
import ast
from pathlib import Path
import re
import sys

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from tests.ui_kit._qss_parse import (  # noqa: E402
    iter_located_qss_rules, iter_style_fragments, split_selector_list,
)

_TOKEN = re.compile(r"\{\{([A-Z0-9_]+)\}\}")
_STATE = re.compile(r'::?[\w-]+|\[[^]]+\]')


def _python_references(words):
    alternatives = "|".join(map(re.escape, sorted(words)))
    pattern = re.compile(rf"(?<![\w-])(?:{alternatives})(?![\w-])")
    for tree in ('mf4_analyzer', 'tests'):
        for path in sorted((REPO / tree).rglob('*.py')):
            for line, text in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
                if pattern.search(text):
                    yield f'{path.relative_to(REPO)}:{line}', text.strip()


def _widget_theme_references(path, field):
    """Follow direct palette reads and one module-level state table in the widget's methods."""
    source = (REPO / path).read_text(encoding='utf-8')
    lines = source.splitlines()
    tree = ast.parse(source)
    tokens = set()
    locations = set()
    tables = {
        target.id: stmt.value for stmt in tree.body
        if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Dict)
        for target in stmt.targets if isinstance(target, ast.Name)
    }
    builders = {stmt.name: stmt for stmt in tree.body if isinstance(stmt, ast.FunctionDef)}
    for method in ast.walk(tree):
        if not isinstance(method, ast.FunctionDef):
            continue
        uses = {node.lineno for node in ast.walk(method)
                if isinstance(node, ast.Attribute) and node.attr == field
                and isinstance(node.value, ast.Name) and node.value.id == 'self'}
        if not uses:
            continue
        locations.update(uses)
        for access in ast.walk(method):
            if isinstance(access, ast.Subscript) and isinstance(access.value, ast.Name):
                expr = tables.get(access.value.id, access)
            elif isinstance(access, ast.Call) and isinstance(access.func, ast.Name):
                expr = builders.get(access.func.id)
                if expr is None:
                    continue
            else:
                continue
            for read in ast.walk(expr):
                if not (isinstance(read, ast.Subscript) and isinstance(read.slice, ast.Constant)
                        and isinstance(read.slice.value, str) and read.slice.value.isupper()):
                    continue
                tokens.add(read.slice.value)
                locations.update((method.lineno, access.lineno, read.lineno))
    return tokens, {f'{path}:{line}': lines[line - 1].strip() for line in locations}


def _value_sources(tokens):
    kit = REPO / 'mf4_analyzer/ui_kit'
    files = [kit / name for name in ('control_style.py', 'ultraview_style.py', 'icons.py')]
    files.extend(sorted((kit / 'themes').glob('*.py')))
    pattern = re.compile(r'[\"\'](' + '|'.join(map(re.escape, sorted(tokens))) + r')[\"\']\s*[:,]')
    for path in files:
        for line, text in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
            if pattern.search(text):
                yield f'{path.relative_to(REPO)}:{line}', text.strip()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('query', help='objectName, selector text, or template key')
    query = parser.parse_args(argv).query.strip()
    if not query:
        parser.error('query cannot be empty')
    name = query.removeprefix('#')
    word = re.fullmatch(r'[\w-]+', name)
    # A bare word may be a widget type or an objectName. An explicit # is ID-only.
    prefix = '#' if query.startswith('#') else r'(?:^|[\s>+~#])'
    word_match = re.compile(rf'{prefix}{re.escape(name)}(?![\w-])') if word else None
    tokens = set()
    ids = set(re.findall(r'#([\w-]+)', query))
    owner_ids = {name} if word else ids.copy()
    found = False
    for index, part in enumerate(iter_style_fragments(), 1):
        for line, group, body in iter_located_qss_rules(part.text):
            keys = set(_TOKEN.findall(body))
            selectors = split_selector_list(group)
            for selector in selectors:
                matches = (not query.startswith('#') and name in keys) or (
                    word_match.search(re.sub(r"\[[^]]*\]", "", selector)) if word_match else query in selector
                )
                if not matches:
                    continue
                found = True
                states = ', '.join(_STATE.findall(selector)) or 'rest'
                print(f'{index:02d} {part.path}:{line}  {selector}  [{states}]')
                print(f'    {" ".join(body.split())}')
                tokens.update(keys)
                ids.update(re.findall(r'#([\w-]+)', selector))
    if word and name.isupper():
        tokens.add(name)
    # Every QPushButton(...) in the tree would bury the rules. Type queries stop at QSS and values.
    widget_type = bool(word) and not query.startswith('#') and re.fullmatch(r'Q[A-Z]\w*', name)
    words = {name} if word and not name.isupper() else ids | tokens
    references = dict(_python_references(words)) if words and not widget_type else {}
    if owner_ids:
        assignment = re.compile(r"""\bself\.(\w+)\.setObjectName\(\s*["']([\w-]+)["']\s*\)""")
        owners = {
            (loc.rsplit(':', 1)[0], match.group(1)) for loc, text in references.items()
            if (match := assignment.search(text)) and match.group(2) in owner_ids
        }
        for path, field in owners:
            palette_keys, uses = _widget_theme_references(path, field)
            tokens.update(palette_keys)
            references.update(uses)
    if tokens:
        for location, text in _value_sources(tokens):
            found = True
            print(f'value {location}  {text}')
    for location, text in sorted(references.items()):
        found = True
        print(f'python {location}  {text}')
    if widget_type:
        print(f'控件类型查询不列 Python 构造点；需要时用 rg -n "{name}\\(" mf4_analyzer。')
    print('静态引用仅供定位。动态拼接需核对，最终样式取决于 Qt 匹配和级联。')
    return 0 if found else 1


if __name__ == '__main__':
    raise SystemExit(main())
